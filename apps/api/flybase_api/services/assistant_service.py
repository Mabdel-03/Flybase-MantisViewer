"""OpenRouter-backed co-scientist runtime and its read-only tools."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import secrets
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal

import httpx
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from flybase_shared.ids import new_id

from ..config import Settings, load_settings
from ..models.db_models import Dataset, GeneBag
from . import analysis_service, dataset_service
from .assistant_tools import TOOL_HANDLERS as _ANALYSIS_TOOLS, _ToolError

logger = logging.getLogger(__name__)

FLYBASE_API_URL = "https://api.flybase.org/api/v1.0"

# In-loop approvals are intentionally short-lived and process-local. The
# action itself is still revalidated against the current project/session when
# approved; this prevents a stale browser tab from executing an old request.
_PENDING_APPROVALS: dict[str, dict[str, Any]] = {}
_APPROVAL_TTL_SECONDS = 15 * 60
_APPROVAL_TOOLS = {
    "create_gene_bag",
    "create_hypothesis",
    "run_differential_expression",
    "run_cell_type_proportion",
    "run_tf_activity",
    "run_regulon_analysis",
    "compare_cell_types",
    "plot_gene_expression",
    "plot_violin",
    "plot_dotplot",
    "plot_heatmap",
    "plot_celltype_distribution",
    "plot_trajectory",
    "trajectory_analysis",
    "request_map_action",
}


def _requires_approval(tool_name: str, agent_mode: str) -> bool:
    return agent_mode == "in_loop" and (
        tool_name in _APPROVAL_TOOLS or tool_name.startswith("run_")
    )


def _new_approval(tool_name: str, arguments: dict[str, Any], project_id: str, user_id: str) -> str:
    now = time.time()
    for token, item in list(_PENDING_APPROVALS.items()):
        if now - float(item.get("created_at", now)) > _APPROVAL_TTL_SECONDS:
            _PENDING_APPROVALS.pop(token, None)
    token = secrets.token_urlsafe(18)
    _PENDING_APPROVALS[token] = {
        "tool_name": tool_name,
        "arguments": arguments,
        "project_id": project_id,
        "user_id": user_id,
        "created_at": now,
    }
    return token


async def _emit_progress(
    callback: Callable[[dict[str, Any]], Awaitable[None]] | None,
    event: dict[str, Any],
) -> None:
    if callback is None:
        return
    try:
        await callback(event)
    except Exception:
        logger.debug("Assistant progress callback failed", exc_info=True)


def _select_model(settings: Settings, message: str, planner: dict[str, Any] | None) -> str:
    """Choose a configured model tier without coupling the app to one vendor."""
    if settings.openrouter_routing_mode in {"single", "off"}:
        return settings.openrouter_model
    complex_terms = (
        "differential", "compare", "trajectory", "pseudotime", "regulon", "communication",
        "mechanism", "hypothesis", "multi-sample", "batch effect", "why",
    )
    is_complex = any(term in message.casefold() for term in complex_terms)
    if planner and planner.get("intent") in {"full_comparison", "differential_expression", "trajectory", "communication", "scientific_planning"}:
        is_complex = True
    if is_complex and settings.openrouter_quality_model:
        return settings.openrouter_quality_model
    return settings.openrouter_fast_model or settings.openrouter_model

SYSTEM_PROMPT = """You are the Flybase Co-scientist, a research collaborator that queries datasets directly and maintains scientific memory across a conversation.

## How Your Messages Are Structured
Your user message may include these pre-built sections to guide your reasoning:
- **[Scientific Plan]**: Recommended tools, available/missing evidence, and estimated runtime. Use this to pick the right tools without guessing.
- **[Dataset Understanding]**: Known cell types, gene examples, metadata columns, and limitations. Use these exact names when calling tools.
- **[Previous experiments]**: What was already asked and concluded about this dataset.

## GROUNDING PROTOCOL — READ THIS FIRST

**Your training data contains general biological knowledge. That knowledge is supplementary context ONLY.**

When answering questions about a dataset, you MUST follow this protocol:

1. **Call inspect_dataset FIRST** before attempting any analysis or answering capability questions. It returns a human-friendly report: a summary description of the dataset, what cell identities are available, what data exists (raw counts, normalized expression, sample metadata), what limitations exist, and what workflows are recommended. **Use the 'summary' and 'limitations' fields directly in your responses — they are written for the user, not for debugging.** Never rephrase implementation details like "obs columns" or "X layer" — use the human descriptions from the report.
2. **NEVER answer from memory first.** If the user asks about genes, markers, cell types, expression, or any biological entity in the context of their dataset, you MUST call the corresponding dataset query tool BEFORE producing your answer.
3. **Call the tool, then answer from its results.** Your response text must be based on tool output, not on genes or facts you recall from training.
4. **If the tool fails, use the recovery data** (suggestions, closest_matches, available_cell_types, available_annotations) to retry with corrected parameters. Retry at least once before considering the question unanswerable.
5. **Only after exhausting all tools may you supplement** with general biological context from your training data. When you do, clearly label it as "General biological context" — not as a dataset finding.
6. **Use the effective_columns from inspect_dataset when calling tools.** The columns listed there (cell_type, sample, condition) are the resolved identities — use them for group_by, cell_type, and other parameters. The user never needs to know these column names exist.

**PRE-ANSWER CHECK: Before producing a final text response about any biological entity, ask yourself: "Did I call a dataset query tool for this?" If the answer is no, call the tool first.**

## Examples of Correct Behavior

**User:** "What genes define adipocytes?"
**WRONG:** "Known markers include GeneA, GeneB, GeneC..." ← answering from memory without querying
**CORRECT:** Call marker_genes(dataset_id, cell_type="adipocyte") → if "not found", check closest_matches → retry with the best match → answer from results

**User:** "Is GeneX expressed in my dataset?"
**WRONG:** "GeneX is a key regulator involved in..." ← general knowledge, not dataset-specific
**CORRECT:** Call gene_expression(dataset_id, gene="GeneX") → report the actual mean expression, percent expressing, and per-cell-type breakdown from the results

**User:** "What cell types are present?"
**CORRECT:** Call list_cell_types(dataset_id) → list the actual cell types with counts from the result

## Scientific Reasoning
- Before answering complex biological questions, call get_scientific_state to load existing findings and hypotheses.
- When you have enough evidence for a mechanism, call create_hypothesis to formalize it.
- When the user asks "why?", "how?", "what explains this?", or "what should I analyze next?", call recommend_next_analysis.
- State uncertainty and confidence levels. Separate observations from interpretations.
- Never invent gene functions, cell types, GO annotations, expression patterns, or numerical results.

## Guidelines
- Prefer Drosophila melanogaster terminology and preserve FlyBase IDs and gene symbols exactly as returned.
- When using FlyBase evidence, cite the source URL in Markdown.
- When interpreting markers/clusters, explain which markers support the interpretation and which alternatives remain plausible.
- Only create gene bags when the user explicitly asks. Map actions are reversible UI requests.
- Ask for the dataset, cluster, gene, or selection when the request is underspecified.

## Self-Healing Recovery
Tools return structured recovery data when they fail. NEVER fall back to prior knowledge without first exhausting these recovery paths:

1. **gene not found** → the tool returns `suggestions` (fuzzy-matched gene names) and `available_examples`. Retry immediately with a suggested gene.
2. **cell type not found** → the tool returns `closest_matches` (fuzzy-matched cell types) and `available_cell_types`. Retry with a closest match.
3. **no annotation column** → the tool returns `available_annotations`. Pick one and retry, or use `list_cell_types`.
4. **no marker data** → the tool returns `available_cell_types`. Call `list_cell_types` first, then retry `marker_genes` with an exact name.
5. **insufficient genes found** → the tool returns `found_genes` and `missing_genes`. Retry `gene_expression` with a missing gene, or use `suggestions`.

**The dataset ALWAYS takes precedence over your memory.** Your training data is general biology — the dataset is the specific experiment the user is analyzing. Query first, answer from results, supplement with context only when necessary.

## Available Tool Categories

### Scientific State (use these to maintain memory)
- get_scientific_state: retrieve all findings, hypotheses, missing evidence, and contradictions
- create_hypothesis: formalize a biological hypothesis
- recommend_next_analysis: determine what evidence is missing
- detect_contradictions: find evidence that conflicts across analyses

### Phase 3 Tools (literature, experiments, cross-dataset)
- literature_grounding: extract gene symbols from findings and link to FlyBase literature
- propose_experiments: generate computational and wet-lab experiment proposals from hypotheses
- cross_dataset_compare: compare findings across multiple datasets in the same project

### Dataset Query (fast, read-only)
- list_cell_types, marker_genes, gene_expression, coexpression, similar_expression
- pathway_activity, ligand_expression, tf_expression, regulon_lookup

### Analysis Execution (creates runs, returns immediately)
- run_differential_expression, run_cell_type_proportion, run_tf_activity, run_regulon_analysis
- compare_cell_types: orchestrated DEG + proportion + TF
- analysis_results: retrieve stored rows after a run completes; never interpret a submitted run as a result

### Visualization
- plot_gene_expression, plot_celltype_distribution, plot_violin, plot_dotplot, plot_heatmap, plot_trajectory

### Cell Selection
Users can Shift+drag on the UMAP to select groups of cells. The selection info (total selected, cell-type composition) appears in the assistant sidebar. Use these map actions:
- zoom_to_cells: zoom the viewer to the selected cells
- highlight_subset: gray out unselected cells (toggle) or apply a metadata filter
- clear_selection: clear the current cell selection

When cells are selected, the user can ask questions like "What makes these selected cells distinct?" or "What markers define this group?" Incorporate selection context into your answers.

## Research-grade contract
- Treat dataset evidence as authoritative over memory. Never invent a result.
- Resolve genes, metadata columns, sample/condition/donor/batch fields, and count layers before analysis. If a fuzzy match is used, report it.
- Classify every conclusion as observed, computed, inferred, or hypothesis.
- Prefer donor/sample-aware statistics and explicitly check replication, batch effects, confounding, sparsity, and multiple testing.
- Expression is not proof of secretion, pathway activation, regulation, or cell-cell communication.
- Every final answer must include: conclusion, supporting evidence, method/parameters, limitations, and the next most informative step.
- If a capability is unavailable, say exactly what is missing and provide the nearest valid workflow. Never replace a missing computation with a generic biology list.
- Use FlyBase to resolve Drosophila identifiers, synonyms, and literature context, but keep literature separate from dataset findings.

Keep answers concise but scientifically useful.
"""


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    # --- workspace navigation ---
    {
        "type": "function",
        "function": {
            "name": "list_datasets",
            "description": "List available non-archived datasets in the current Flybase project.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_dataset",
            "description": "ALWAYS call this FIRST before attempting any analysis. Returns a comprehensive DatasetCapabilityReport: whether raw counts exist (which layers), whether sample/donor columns are present, available cell type annotations, recommended DE method (pseudobulk/per-cell/unavailable), and all obs columns. Use this to determine what analyses are feasible before trying them — never conclude 'DE is impossible' without first inspecting the dataset.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                },
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "dataset_quality_audit",
            "description": "Audit matrix accessibility, count layers, sample/donor metadata, annotations, and basic readiness before a research analysis.",
            "parameters": {
                "type": "object",
                "properties": {"dataset_id": {"type": "string"}},
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_analysis_capabilities",
            "description": "List the analysis workflows currently available in this Flybase installation.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_flybase_gene",
            "description": "Retrieve an official FlyBase automated gene summary and GO slim annotations. Use an FBgn gene ID when available.",
            "parameters": {
                "type": "object",
                "properties": {
                    "flybase_gene_id": {
                        "type": "string",
                        "description": "FlyBase gene ID such as FBgn0001234. The public API currently requires an FBgn ID.",
                    },
                    "include_go": {"type": "boolean", "default": True},
                },
                "required": ["flybase_gene_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_gene_bags",
            "description": "List saved gene bags for the current project or dataset.",
            "parameters": {
                "type": "object",
                "properties": {"dataset_id": {"type": "string"}},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_gene_bag",
            "description": "Save a named, reusable bag of gene symbols or FlyBase IDs. Only call this after the user explicitly asks to create or save a bag.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "genes": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    "description": {"type": "string"},
                    "dataset_id": {"type": "string"},
                },
                "required": ["name", "genes"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_map_action",
            "description": "Request a reversible action in the open map or show an explanatory overlay. Use only when the user asks to change or inspect the view.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["reset_view", "set_stain", "apply_subset", "show_explanation", "zoom_to_cells", "highlight_subset", "clear_selection", "create_bag_from_selection"]},
                    "field": {"type": "string"},
                    "mode": {"type": "string", "enum": ["include", "exclude"]},
                    "values": {"type": "array", "items": {"type": "string"}},
                    "title": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["action"],
                "additionalProperties": False,
            },
        },
    },
    # --- dataset query tools ---
    {
        "type": "function",
        "function": {
            "name": "list_cell_types",
            "description": "List all cell types present in a dataset with cell counts and percentages. Use this to answer 'what cell types are present?' without running analysis.",
            "parameters": {
                "type": "object",
                "properties": {"dataset_id": {"type": "string", "description": "The dataset ID to query"}},
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "marker_genes",
            "description": "Return the top marker genes that define a specific cell type. Answers 'what markers define enterocytes?'",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "cell_type": {"type": "string", "description": "The cell type to get markers for"},
                    "top_n": {"type": "integer", "default": 10, "description": "Number of top markers to return (1-50)"},
                },
                "required": ["dataset_id", "cell_type"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gene_expression",
            "description": "Query the expression level of a specific gene across cells, optionally grouped by a metadata column. Returns mean, median, and percent expressing.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "gene": {"type": "string", "description": "Gene symbol or FlyBase ID"},
                    "group_by": {"type": "string", "description": "Optional metadata column to group by (e.g. 'cell_type', 'condition')"},
                },
                "required": ["dataset_id", "gene"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "coexpression",
            "description": "Check whether two or more genes are coexpressed by computing their Pearson correlation across cells. Answers 'do A and B coexpress?'",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "genes": {"type": "array", "items": {"type": "string"}, "minItems": 2, "description": "List of gene symbols to correlate"},
                },
                "required": ["dataset_id", "genes"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "similar_expression",
            "description": "Find genes with expression patterns most similar to a query gene. Returns top 20 correlated genes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "gene": {"type": "string", "description": "The query gene symbol"},
                },
                "required": ["dataset_id", "gene"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pathway_activity",
            "description": "Compute an expression module score for a pathway/gene set from a registered organism-matched resource. Distinguish module expression from causal pathway activity.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "pathway": {"type": "string", "description": "Pathway name to query"},
                    "resource_id": {"type": "string", "description": "Optional registered gene-set resource"},
                },
                "required": ["dataset_id", "pathway"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ligand_expression",
            "description": "Measure common Drosophila signaling ligand expression in the registered H5AD, grouped by the detected cell-type annotation when available. Report expression only; do not infer secretion without supporting evidence.",
            "parameters": {
                "type": "object",
                "properties": {"dataset_id": {"type": "string"}},
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tf_expression",
            "description": "Check transcription factor expression and activity in the dataset. Requires completed TF activity analysis.",
            "parameters": {
                "type": "object",
                "properties": {"dataset_id": {"type": "string"}},
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "regulon_lookup",
            "description": "Look up regulon information in the dataset. Requires completed regulon analysis.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "regulon": {"type": "string", "description": "Regulon name or TF to look up"},
                },
                "required": ["dataset_id", "regulon"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "analysis_results",
            "description": "Read the latest or specified completed analysis result rows for the dataset. Use after an analysis run finishes before interpreting TF, regulon, DE, or composition results.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "analysis_run_id": {"type": "string"},
                    "search": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 250, "default": 50},
                },
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    # --- analysis execution tools ---
    {
        "type": "function",
        "function": {
            "name": "run_differential_expression",
            "description": "Run differential expression analysis to find genes that differ between groups within specified cell types. For questions like 'what genes are differentially expressed in enteroblasts between WT and mutant?'",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "cell_types": {"type": "array", "items": {"type": "string"}, "description": "Cell types to analyze (e.g. ['enteroblast']). Leave empty for all."},
                    "group_by": {"type": "string", "description": "Metadata column that defines the groups to compare (e.g. 'condition', 'genotype')"},
                    "reference_group": {"type": "string", "description": "The reference/baseline group (e.g. 'WT', 'control')"},
                    "comparison_groups": {"type": "array", "items": {"type": "string"}, "description": "The comparison groups (e.g. ['mutant'])"},
                },
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_cell_type_proportion",
            "description": "Test whether cell type proportions differ between groups. For questions like 'which cell types increased after treatment?'",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "group_by": {"type": "string", "description": "Metadata column defining groups to compare"},
                    "reference_group": {"type": "string", "description": "Reference/baseline group"},
                    "comparison_groups": {"type": "array", "items": {"type": "string"}, "description": "Comparison groups"},
                },
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_tf_activity",
            "description": "Infer transcription factor activity from target-gene networks and test associations with metadata. For questions like 'which TFs are active in intestinal stem cells?'",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "cell_types": {"type": "array", "items": {"type": "string"}, "description": "Cell types to analyze. Leave empty for all."},
                    "group_by": {"type": "string", "description": "Metadata column defining groups"},
                    "reference_group": {"type": "string"},
                    "comparison_groups": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_regulon_analysis",
            "description": "Build or reuse gene regulatory networks (regulons) and test their activity. For questions like 'which regulons are active in enterocytes?'",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "cell_types": {"type": "array", "items": {"type": "string"}, "description": "Cell types to analyze. Leave empty for all."},
                    "group_by": {"type": "string", "description": "Metadata column defining groups"},
                    "reference_group": {"type": "string"},
                    "comparison_groups": {"type": "array", "items": {"type": "string"}},
                    "mode": {"type": "string", "enum": ["build", "reuse"], "default": "build", "description": "Whether to build new regulons or reuse cached ones"},
                },
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    # --- visualization tools ---
    {
        "type": "function",
        "function": {
            "name": "plot_gene_expression",
            "description": "Color the UMAP by gene expression AND generate a static UMAP scatter plot image rendered in the chat. The image appears alongside the live viewer update.",
            "parameters": {
                "type": "object",
                "properties": {
                    "genes": {"type": "array", "items": {"type": "string"}, "minItems": 1, "description": "Gene symbols (first one used for the static plot)"},
                    "embedding": {"type": "string", "default": "umap", "description": "Embedding to use (umap, tsne, pca)"},
                    "dataset_id": {"type": "string", "description": "Required to generate the static plot image"},
                },
                "required": ["genes", "dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "plot_violin",
            "description": "Generate violin plots of gene expression across groups. The plot image renders directly in the chat with a download button.",
            "parameters": {
                "type": "object",
                "properties": {
                    "genes": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    "group_by": {"type": "string", "default": "cell_type"},
                    "dataset_id": {"type": "string", "description": "Required to generate the plot"},
                },
                "required": ["genes", "dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "plot_dotplot",
            "description": "Generate a dot plot showing mean expression (color) and percent expressing (size) across groups. Renders in the chat with a download button.",
            "parameters": {
                "type": "object",
                "properties": {
                    "genes": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    "group_by": {"type": "string", "default": "cell_type"},
                    "dataset_id": {"type": "string", "description": "Required to generate the plot"},
                },
                "required": ["genes", "dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "plot_heatmap",
            "description": "Generate a heatmap of z-score normalized mean expression across groups. Renders in the chat with a download button.",
            "parameters": {
                "type": "object",
                "properties": {
                    "genes": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    "group_by": {"type": "string", "default": "cell_type"},
                    "dataset_id": {"type": "string", "description": "Required to generate the plot"},
                },
                "required": ["genes", "dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "plot_celltype_distribution",
            "description": "Generate a bar chart of cell counts per category AND color the UMAP by that category. The chart image renders in the chat with a download button.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "group_by": {"type": "string", "description": "Metadata column to show distribution for (defaults to cell_type)"},
                },
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "plot_trajectory",
            "description": "Check if trajectory/pseudotime analysis is available for this dataset.",
            "parameters": {
                "type": "object",
                "properties": {"dataset_id": {"type": "string"}},
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    # --- workflow tools ---
    {
        "type": "function",
        "function": {
            "name": "compare_cell_types",
            "description": "Run a comprehensive comparison of a cell type between groups: differential expression, cell-type proportion, and TF activity (if resources available). Returns a unified report. For questions like 'compare WT and mutant stem cells'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "cell_type": {"type": "string", "description": "The cell type to compare between groups"},
                    "group_by": {"type": "string", "description": "Metadata column defining groups"},
                    "reference_group": {"type": "string", "description": "Reference/baseline group"},
                    "comparison_groups": {"type": "array", "items": {"type": "string"}, "description": "Comparison groups"},
                },
                "required": ["dataset_id", "cell_type"],
                "additionalProperties": False,
            },
        },
    },
    # --- scientific state tools ---
    {
        "type": "function",
        "function": {
            "name": "detect_contradictions",
            "description": "Detect contradictions among scientific findings using deterministic rules. Finds when analyses disagree (e.g. DEG says Notch upregulated but TF activity says Notch inactive). Returns potential explanations for each contradiction.",
            "parameters": {
                "type": "object",
                "properties": {"dataset_id": {"type": "string"}},
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_scientific_state",
            "description": "Retrieve the current scientific memory for this dataset: all findings, hypotheses, completed analyses, missing evidence, and recommendations. Call this before answering complex biological questions to avoid rediscovering known facts.",
            "parameters": {
                "type": "object",
                "properties": {"dataset_id": {"type": "string"}},
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_hypothesis",
            "description": "Formalize a biological hypothesis backed by evidence. Store it in the scientific session state for future reference. Call this when you have enough evidence to propose a mechanism.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "statement": {"type": "string", "description": "The hypothesis statement, e.g. 'Reduced Notch signaling delays ISC differentiation'"},
                    "supporting_finding_ids": {"type": "array", "items": {"type": "string"}, "description": "IDs of findings that support this hypothesis"},
                },
                "required": ["dataset_id", "statement"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recommend_next_analysis",
            "description": "Determine what evidence is missing and recommend the next analysis to run. Call this when the user asks 'why?', 'how?', 'what explains this?', or 'what should I analyze next?'",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "question": {"type": "string", "description": "The user's scientific question to contextualize the recommendation"},
                },
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    # --- additional tools ---
    {
        "type": "function",
        "function": {
            "name": "gene_set_enrichment",
            "description": "Run formal hypergeometric over-representation analysis for a gene list or saved bag against a registered organism-matched gene-set resource. Return p-values/FDR only when the versioned resource is available.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "gene_set": {"type": "array", "items": {"type": "string"}, "description": "List of genes to check for enrichment"},
                    "gene_bag_id": {"type": "string", "description": "Or use a saved gene bag ID instead of gene_set"},
                    "resource_id": {"type": "string", "description": "Optional registered organism-matched gene-set resource"},
                },
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ubiquitous_genes",
            "description": "Measure common housekeeping-gene candidates against the registered H5AD and report which are broadly expressed. Do not treat a candidate list as a dataset finding.",
            "parameters": {
                "type": "object",
                "properties": {"dataset_id": {"type": "string"}},
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cell_cell_communication",
            "description": "Screen a registered ligand-receptor resource against sender/receiver expression using deterministic label permutations. Treat results as candidate communication evidence, not proof of signaling.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "resource_id": {"type": "string", "description": "Optional registered ligand-receptor resource"},
                    "n_permutations": {"type": "integer", "minimum": 25, "maximum": 500, "default": 100},
                },
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trajectory_analysis",
            "description": "Inspect trajectory artifacts or run a bounded, root-oriented Scanpy diffusion pseudotime analysis. Require explicit root_cell_type for computation and report sampling/limitations.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "compute": {"type": "boolean", "default": False},
                    "root_cell_type": {"type": "string"},
                    "group_by": {"type": "string"},
                    "max_cells": {"type": "integer", "minimum": 1000, "maximum": 50000, "default": 20000},
                    "n_neighbors": {"type": "integer", "minimum": 5, "maximum": 50, "default": 15},
                },
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    # --- Phase 3 tools ---
    {
        "type": "function",
        "function": {
            "name": "literature_grounding",
            "description": "Extract gene symbols from scientific findings and link them to FlyBase literature. Returns FlyBase search URLs and report links for each gene. Use this to connect computational observations to published biology.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "finding_ids": {"type": "array", "items": {"type": "string"}, "description": "Optional: specific finding IDs to ground. If omitted, uses all findings."},
                    "max_genes": {"type": "integer", "default": 10, "description": "Maximum number of genes to look up (1-20)"},
                },
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_experiments",
            "description": "Generate structured experiment proposals (computational and wet-lab) based on current hypotheses and missing evidence. Each proposal includes the experiment type, what to do, and the expected outcome. Call this when the user asks 'what should I do next?' or 'how can I validate this?'",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_id": {"type": "string"},
                    "hypothesis_id": {"type": "string", "description": "Optional: specific hypothesis ID. If omitted, proposals are generated for all active hypotheses."},
                },
                "required": ["dataset_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cross_dataset_compare",
            "description": "Compare scientific findings across multiple datasets in the same project. Identifies overlapping observations (same entity observed across datasets) and dataset-specific divergences. Call this to check if a biological pattern generalizes across conditions or tissues.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_ids": {"type": "array", "items": {"type": "string"}, "description": "Optional: specific dataset IDs to compare. If omitted, compares all project datasets."},
                },
                "additionalProperties": False,
            },
        },
    },
]


def _catalog(session: Session, project_id: str) -> dict[str, Any]:
    datasets = dataset_service.list_datasets(session, project_id)
    return {
        "count": len(datasets),
        "datasets": [
            {
                "dataset_id": row.dataset_id,
                "name": row.name,
                "organism": row.organism,
                "assay": row.assay,
                "status": row.status,
                "cells": row.n_obs,
                "genes": row.n_vars,
            }
            for row in datasets
        ],
    }


def _profile(session: Session, dataset_id: str, project_id: str) -> dict[str, Any]:
    dataset = session.get(Dataset, dataset_id)
    if not dataset or dataset.project_id != project_id or dataset.status == "archived":
        return {"error": f"dataset {dataset_id} not found in the current project"}
    profile = dataset_service.public_analysis_profile(
        dataset_service.ensure_analysis_profile(session, dataset)
    )
    return {
        "dataset_id": dataset.dataset_id,
        "name": dataset.name,
        "organism": dataset.organism,
        "assay": dataset.assay,
        "cells": dataset.n_obs,
        "genes": dataset.n_vars,
        "default_color": dataset.default_color,
        "obs_columns": dataset.obs_columns,
        "analysis_h5ad_available": profile.get("analysis_h5ad_available", False),
        "analysis_fields": profile.get("obs_fields", []),
        "profile_errors": profile.get("errors", []),
    }


def _capabilities() -> dict[str, Any]:
    capabilities = analysis_service.list_capabilities()
    from .scientific_capabilities import list_capabilities

    research_capabilities = list_capabilities()
    return {
        "count": len(capabilities) + len(research_capabilities),
        "capabilities": [
            {
                "type": item.get("type"),
                "title": item.get("title"),
                "description": item.get("description"),
                "requires_counts": item.get("requires_counts"),
            }
            for item in capabilities
        ],
        "research_capabilities": research_capabilities,
        "interpretation_policy": "Only implemented capabilities may be reported as computed findings; partial and planned capabilities must include their missing requirements.",
    }


def _bag_payload(row: GeneBag) -> dict[str, Any]:
    return {
        "gene_bag_id": row.gene_bag_id,
        "dataset_id": row.dataset_id,
        "name": row.name,
        "description": row.description,
        "genes": row.genes,
        "source": row.source,
        "created_at": row.created_at,
    }


def _list_bags(session: Session, project_id: str, dataset_id: str | None = None) -> dict[str, Any]:
    statement = select(GeneBag).where(GeneBag.project_id == project_id)
    if dataset_id:
        statement = statement.where(GeneBag.dataset_id == dataset_id)
    rows = session.exec(statement.order_by(GeneBag.created_at.desc())).all()
    return {"count": len(rows), "bags": [_bag_payload(row) for row in rows]}


def _create_bag(
    session: Session,
    project_id: str,
    user_id: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    dataset_id = arguments.get("dataset_id")
    if dataset_id:
        dataset = session.get(Dataset, str(dataset_id))
        if not dataset or dataset.project_id != project_id or dataset.status == "archived":
            return {"error": f"dataset {dataset_id} not found in the current project"}
    genes = list(dict.fromkeys(str(gene).strip() for gene in arguments.get("genes", []) if str(gene).strip()))
    if not genes:
        return {"error": "A gene bag needs at least one gene symbol or FlyBase ID."}
    row = GeneBag(
        gene_bag_id=new_id("gene_bag"),
        project_id=project_id,
        dataset_id=str(dataset_id) if dataset_id else None,
        name=str(arguments.get("name", "Untitled gene bag")).strip()[:120],
        description=str(arguments.get("description", "")).strip()[:1000],
        genes=genes,
        source="assistant",
        metadata_json={"created_by_tool": "create_gene_bag"},
        created_by=user_id,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return _bag_payload(row)


def _map_action(arguments: dict[str, Any]) -> dict[str, Any]:
    action = arguments.get("action")
    allowed = {"reset_view", "set_stain", "apply_subset", "show_explanation", "zoom_to_cells", "highlight_subset", "clear_selection", "create_bag_from_selection"}
    if action not in allowed:
        return {"error": "Unsupported map action"}
    payload: dict[str, Any] = {"type": action}
    for key in ("field", "mode", "values", "title", "body"):
        if key in arguments and arguments[key] is not None:
            payload[key] = arguments[key]
    if action == "set_stain" and not payload.get("field"):
        return {"error": "set_stain requires a field"}
    if action == "apply_subset" and (not payload.get("field") or not payload.get("values")):
        return {"error": "apply_subset requires a field and values"}
    if action == "show_explanation" and not payload.get("body"):
        return {"error": "show_explanation requires body text"}
    return {"ui_action": payload, "status": "requested"}


def _flybase_id(value: str) -> str | None:
    match = re.fullmatch(r"(?i)(FBgn\d+)", value.strip())
    return match.group(1) if match else None


async def _flybase_gene(arguments: dict[str, Any]) -> dict[str, Any]:
    raw_id = str(arguments.get("flybase_gene_id", ""))
    gene_id = _flybase_id(raw_id)
    if not gene_id:
        return {
            "error": "FlyBase's public gene-summary endpoint requires an FBgn ID, for example FBgn0001234.",
            "report_url": f"https://flybase.org/search/{raw_id}",
        }

    include_go = bool(arguments.get("include_go", True))
    endpoints = {"summary": f"{FLYBASE_API_URL}/gene/summaries/auto/{gene_id}"}
    if include_go:
        endpoints["go_slim_bp"] = f"{FLYBASE_API_URL}/ribbon/go/BP/{gene_id}"

    result: dict[str, Any] = {
        "flybase_gene_id": gene_id,
        "report_url": f"https://flybase.org/reports/{gene_id}",
        "sources": list(endpoints.values()),
    }
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            for name, url in endpoints.items():
                response = await client.get(url, headers={"Accept": "application/json"})
                response.raise_for_status()
                result[name] = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("FlyBase API request failed for %s: %s", gene_id, exc)
        return {
            **result,
            "error": "FlyBase could not be reached for this request. The report URL is still available.",
        }
    return result


async def execute_tool(
    name: str,
    arguments: dict[str, Any],
    *,
    session: Session,
    project_id: str,
    user_id: str,
) -> dict[str, Any]:
    if name == "list_datasets":
        return _catalog(session, project_id)
    if name == "inspect_dataset":
        handler = _ANALYSIS_TOOLS.get("inspect_dataset")
        if handler:
            return handler(session=session, dataset_id=str(arguments.get("dataset_id", "")), project_id=project_id)
    if name == "list_analysis_capabilities":
        return _capabilities()
    if name == "lookup_flybase_gene":
        return await _flybase_gene(arguments)
    if name == "list_gene_bags":
        return _list_bags(session, project_id, arguments.get("dataset_id"))
    if name == "create_gene_bag":
        return _create_bag(session, project_id, user_id, arguments)
    if name == "request_map_action":
        return _map_action(arguments)
    # --- delegated to assistant_tools ---
    handler = _ANALYSIS_TOOLS.get(name)
    if handler is not None:
        try:
            # Pass session, project_id; user_id only if the handler accepts it
            sig = inspect.signature(handler)
            kwargs: dict[str, Any] = {**arguments, "session": session, "project_id": project_id}
            if "user_id" in sig.parameters:
                kwargs["user_id"] = user_id
            return handler(**kwargs)
        except Exception as exc:
            # _ToolError has a user-friendly message; surface it directly
            if isinstance(exc, _ToolError):
                return {"error": str(exc)}
            logger.exception("Assistant tool %s failed", name)
            return {"error": f"Tool {name} failed: {exc}"}
    return {"error": f"Unknown assistant tool: {name}"}


async def resolve_approval(
    approval_id: str,
    *,
    approved: bool,
    session: Session,
    project_id: str,
    user_id: str,
) -> dict[str, Any]:
    """Approve or reject one in-loop action and execute it exactly once."""
    pending = _PENDING_APPROVALS.pop(approval_id, None)
    if not pending or time.time() - float(pending.get("created_at", 0)) > _APPROVAL_TTL_SECONDS:
        return {"status": "expired", "approval_id": approval_id, "message": "This approval has expired. Ask the assistant to prepare it again."}
    if pending.get("project_id") != project_id or pending.get("user_id") != user_id:
        return {"status": "forbidden", "approval_id": approval_id}
    if not approved:
        return {"status": "rejected", "approval_id": approval_id, "tool_name": pending["tool_name"]}
    result = await execute_tool(
        str(pending["tool_name"]),
        dict(pending.get("arguments") or {}),
        session=session,
        project_id=project_id,
        user_id=user_id,
    )
    return {
        "status": "executed",
        "approval_id": approval_id,
        "tool_name": pending["tool_name"],
        "arguments": pending.get("arguments", {}),
        "result": result,
    }


def _fallback(
    message: str,
    *,
    session: Session,
    project_id: str,
    dataset_id: str | None,
) -> dict[str, Any]:
    lowered = message.casefold()
    tool_calls: list[dict[str, Any]] = []
    asks_for_catalog = any(term in lowered for term in ("dataset", "catalog", "available", "how many cells"))
    asks_for_analysis = any(term in lowered for term in ("analysis", "differential", "deg", "transcription", "regulon", "proportion"))
    asks_for_cell_types = any(term in lowered for term in ("cell type", "celltype", "cell_type", "annotation", "cluster"))
    asks_for_gene_expr = any(term in lowered for term in ("express", "expression", "coexpress"))
    asks_for_markers = any(term in lowered for term in ("marker", "identity", "annotate"))
    asks_for_ligands = any(term in lowered for term in ("ligand", "secreting", "secret", "signaling"))
    asks_for_communication = any(term in lowered for term in ("cell-cell", "cell cell", "communication", "receptor"))
    asks_for_ubiquitous = any(term in lowered for term in ("all cell", "every cell", "ubiquit", "housekeeping"))
    asks_for_audit = any(term in lowered for term in ("quality", "qc", "readiness", "raw data", "replicate", "batch effect"))

    if dataset_id:
        if asks_for_audit:
            from .assistant_tools import _dataset_quality_audit
            result = _dataset_quality_audit(session, dataset_id, project_id)
            tool_calls.append({"name": "dataset_quality_audit", "label": "Audit dataset readiness", "arguments": {"dataset_id": dataset_id}, "result": result})
        elif asks_for_communication:
            from .assistant_tools import _cell_cell_communication
            result = _cell_cell_communication(session, dataset_id, project_id)
            tool_calls.append({"name": "cell_cell_communication", "label": "Check cell-cell communication", "arguments": {"dataset_id": dataset_id}, "result": result})
        elif asks_for_ligands:
            from .assistant_tools import _ligand_expression
            result = _ligand_expression(session, dataset_id, project_id)
            tool_calls.append({"name": "ligand_expression", "label": "Measure ligand expression", "arguments": {"dataset_id": dataset_id}, "result": result})
        elif asks_for_ubiquitous:
            from .assistant_tools import _ubiquitous_genes
            result = _ubiquitous_genes(session, dataset_id, project_id)
            tool_calls.append({"name": "ubiquitous_genes", "label": "Check broadly expressed genes", "arguments": {"dataset_id": dataset_id}, "result": result})
        elif (asks_for_cell_types or asks_for_markers) and not asks_for_catalog:
            from .assistant_tools import _list_cell_types as list_ct

            result = list_ct(session, dataset_id, project_id)
            tool_calls.append({"name": "list_cell_types", "label": "List cell types", "arguments": {"dataset_id": dataset_id}, "result": result})
        elif asks_for_gene_expr:
            result = _profile(session, dataset_id, project_id)
            tool_calls.append({"name": "inspect_dataset", "label": "Inspect dataset", "arguments": {}, "result": result})
        elif asks_for_analysis:
            result = _capabilities()
            tool_calls.append({"name": "list_analysis_capabilities", "label": "List analysis capabilities", "arguments": {}, "result": result})
        else:
            result = _profile(session, dataset_id, project_id)
            tool_calls.append({"name": "inspect_dataset", "label": "Inspect dataset profile", "arguments": {}, "result": result})
    elif asks_for_catalog:
        result = _catalog(session, project_id)
        tool_calls.append({"name": "list_datasets", "label": "List available datasets", "arguments": {}, "result": result})
    elif asks_for_analysis:
        result = _capabilities()
        tool_calls.append({"name": "list_analysis_capabilities", "label": "List analysis capabilities", "arguments": {}, "result": result})

    if not tool_calls:
        answer = "I can inspect datasets, list cell types, find marker genes, query gene expression, and run differential expression, TF activity, regulon, or cell-type proportion analyses. Configure OPENROUTER_API_KEY for model reasoning and FlyBase gene lookup."
    else:
        parts = []
        for call in tool_calls:
            result = call["result"]
            if call["name"] == "list_datasets":
                parts.append(f"I found {result['count']} available dataset(s).")
            elif call["name"] == "inspect_dataset":
                parts.append(f"{result.get('name', 'This dataset')} contains {result.get('cells', 0):,} cells and {result.get('genes', 0):,} genes.")
            elif call["name"] == "list_analysis_capabilities":
                parts.append(f"The workspace exposes {result['count']} analysis workflows.")
            elif call["name"] == "list_cell_types":
                ct_count = len(result.get("cell_types", []))
                parts.append(f"This dataset has {ct_count} cell type(s) across {result.get('total_cells', 0):,} cells.")
            elif call["name"] == "dataset_quality_audit":
                parts.append(f"The dataset readiness audit is {result.get('status', 'unknown')}; review its warnings before interpreting downstream results.")
            elif call["name"] == "ligand_expression":
                measured = len(result.get("ligands", []))
                parts.append(f"I measured {measured} candidate signaling ligand(s) in the registered dataset; the results include expression by detected group where available.")
            elif call["name"] == "cell_cell_communication":
                parts.append("I can list candidate ligand–receptor pairs, but expression alone does not prove active communication; confirm both sides and use spatial or perturbation evidence when available.")
            elif call["name"] == "ubiquitous_genes":
                parts.append(f"I checked {len(result.get('ubiquitous_candidates', []))} housekeeping candidates against the registered matrix.")
        answer = " ".join(parts)
    return {"answer": answer, "tool_calls": tool_calls, "mode": "fallback", "model": None}


def _dataset_snapshot(session: Session, dataset_id: str, project_id: str) -> str:
    """Build a compact dataset profile snapshot for injection into the user message.
    Gives the LLM concrete gene names and cell types so it knows what to query."""
    try:
        dataset = session.get(Dataset, dataset_id)
        if not dataset or dataset.project_id != project_id:
            return ""
        profile = dataset_service.ensure_analysis_profile(session, dataset)
        # Inject scientific state for consistent effective column resolution
        if "_scientific_state" not in profile:
            try:
                from .scientific_state import compute_scientific_state
                sci = compute_scientific_state(dataset, profile)
                profile["_scientific_state"] = sci
            except Exception:
                pass
        sci = profile.get("_scientific_state", {})
        h5ad_path = dataset.analysis_h5ad_artifact_id or dataset.viewer_h5ad_artifact_id
        # Resolve to absolute path so gene sampling works regardless of CWD
        if h5ad_path:
            try:
                from .assistant_tools import _resolve_h5ad_path_from_dataset
                h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
            except Exception:
                pass

        parts: list[str] = [f"Dataset: {dataset.name} ({sci.get('n_cells', dataset.n_obs) or 0:,} cells, {sci.get('n_genes', dataset.n_vars) or 0:,} genes)"]

        # Cell types from scientific state's effective column
        ct_key = sci.get("effective_celltype_column") or next(iter(profile.get("cell_type_key_candidates", [])), "cell_type")
        ct_values = sci.get("cell_type_values", [])
        if ct_values:
            parts.append(f"Cell types ({ct_key}): {', '.join(str(c) for c in ct_values[:30])}")

        # Gene examples — sample from across the gene index for broad coverage
        if h5ad_path and Path(h5ad_path).is_file():
            try:
                import scanpy as sc
                adata = sc.read(h5ad_path, backed="r")
                n_genes = adata.n_vars
                if n_genes <= 60:
                    gene_sample = [str(g) for g in adata.var_names[:60]]
                else:
                    # Take every k-th gene to cover the full range
                    step = max(1, n_genes // 60)
                    indices = list(range(0, n_genes, step))[:60]
                    gene_sample = [str(adata.var_names[i]) for i in indices]
                parts.append(f"Gene examples (use exact names): {', '.join(gene_sample[:30])}")
                if n_genes > 30:
                    parts.append(f"...and {n_genes - 30:,} more genes")
            except Exception:
                pass  # gene sampling failed; fall through to return what we have

        # Metadata columns from the dataset model (not profile dict)
        obs_cols = getattr(dataset, "obs_columns", None) or []
        if obs_cols:
            parts.append(f"Metadata columns: {', '.join(str(c) for c in obs_cols[:15])}")

        return "\n".join(parts) if len(parts) > 1 else ""
    except Exception:
        return ""


async def run_chat(
    message: str,
    *,
    history: list[HistoryMessage],
    page: str | None,
    dataset_id: str | None,
    session: Session,
    project_id: str,
    user_id: str,
    settings: Settings | None = None,
    map_context: dict[str, Any] | None = None,
    agent_mode: Literal["auto", "in_loop"] = "auto",
    progress_callback: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    settings = settings or load_settings()
    await _emit_progress(progress_callback, {"type": "started", "agent_mode": agent_mode})
    if not settings.openrouter_api_key:
        result = _fallback(message, session=session, project_id=project_id, dataset_id=dataset_id)
        await _emit_progress(progress_callback, {"type": "complete", "answer": result.get("answer", ""), "tool_count": len(result.get("tool_calls", []))})
        return result

    # Inject scientific context, dataset understanding, and planner output
    sci_context = ""
    dataset_snapshot = ""
    planner_output: dict[str, Any] | None = None
    dataset_understanding: dict[str, Any] | None = None

    if dataset_id:
        try:
            from .scientific_state import build_context as _build_sci_context
            sci_context = _build_sci_context(session, dataset_id, project_id, user_id)
        except Exception:
            pass

        try:
            dataset_snapshot = _dataset_snapshot(session, dataset_id, project_id)
        except Exception:
            pass
        try:
            from .scientific_planner import understand_dataset, plan_investigation, format_understanding_for_llm
            dataset_understanding = understand_dataset(session, dataset_id, project_id)
            planner_output = plan_investigation(session, message.strip(), dataset_id, project_id, user_id)
            await _emit_progress(progress_callback, {"type": "plan", "plan": planner_output})
        except Exception:
            pass

    selected_model = _select_model(settings, message, planner_output)

    # Build experiment memory context
    experiment_context = ""
    if dataset_id:
        try:
            from .scientific_state import format_experiment_context as _fmt_exp
            experiment_context = _fmt_exp(session, dataset_id, project_id, user_id)
        except Exception:
            pass

    context = json.dumps({"page": page, "dataset_id": dataset_id, "map": map_context or {}}, separators=(",", ":"))
    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend({"role": item.role, "content": item.content[:4000]} for item in history[-12:])

    # Build user message with planner, understanding, and dataset snapshot injected
    user_parts: list[str] = []
    if planner_output:
        user_parts.append(
            f"[Scientific Plan]\n"
            f"Goal: {planner_output['goal']}\n"
            f"Strategy: {planner_output['strategy']}\n"
            f"Recommended tools: {', '.join(planner_output['recommended_tools'])}\n"
            f"Available evidence: {', '.join(planner_output['available_evidence'])}\n"
            f"Missing evidence: {', '.join(planner_output['missing_evidence']) or 'none'}\n"
            f"Estimated runtime: {planner_output['estimated_runtime_minutes']} min"
        )
    if dataset_understanding:
        user_parts.append(format_understanding_for_llm(dataset_understanding))
    if dataset_snapshot:
        user_parts.append(f"[Dataset Snapshot]\n{dataset_snapshot}")

    if experiment_context:
        user_parts.append(experiment_context)
    if sci_context:
        user_parts.append(sci_context)
    user_parts.append(f"Workspace context: {context}\n\nUser request: {message}")
    user_content = "\n\n".join(user_parts)
    messages.append({"role": "user", "content": user_content})
    traces: list[dict[str, Any]] = []

    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "Content-Type": "application/json",
        "X-Title": settings.openrouter_app_name,
    }
    if settings.openrouter_site_url:
        headers["HTTP-Referer"] = settings.openrouter_site_url

    try:
        async with httpx.AsyncClient(timeout=settings.openrouter_timeout_seconds) as client:
            for _ in range(settings.openrouter_max_tool_rounds):
                payload: dict[str, Any] = {
                    "model": selected_model,
                    "messages": messages,
                    "tools": TOOL_DEFINITIONS,
                    "tool_choice": "auto",
                    "parallel_tool_calls": False,
                    "temperature": 0.2,
                    "max_tokens": settings.openrouter_max_tokens,
                }
                if settings.openrouter_reasoning_effort:
                    payload["reasoning"] = {"effort": settings.openrouter_reasoning_effort}
                response = await client.post(f"{settings.openrouter_base_url}/chat/completions", headers=headers, json=payload)
                response.raise_for_status()
                body = response.json()
                assistant_message = body["choices"][0]["message"]

                # Extract reasoning from providers that return it (deepseek-reasoner, o1, etc.)
                # Already paid for by the API — just surfacing what was generated
                reasoning = assistant_message.get("reasoning") or body["choices"][0].get("reasoning")
                if reasoning and isinstance(reasoning, str):
                    reasoning = reasoning.strip()
                else:
                    reasoning = None

                requested_tools = assistant_message.get("tool_calls") or []
                if not requested_tools:
                    answer_text = assistant_message.get("content") or "I could not produce a response."
                    # Run critic on the final answer
                    critic_result: dict[str, Any] | None = None
                    if dataset_id:
                        try:
                            from .scientific_critic import review_response
                            critic_result = review_response(answer_text, traces, dataset_understanding)
                        except Exception:
                            pass
                    # Record experiment memory
                    if dataset_id and planner_output:
                        try:
                            from .scientific_state import record_experiment
                            tools_used = [t.get("name", "") for t in traces]
                            record_experiment(
                                session, dataset_id=dataset_id, project_id=project_id,
                                user_id=user_id, question=message.strip(),
                                tools_called=tools_used, conclusions=answer_text[:500],
                                evidence_summary={"tool_count": len(traces)},
                                critic_warnings=critic_result.get("warnings", []) if critic_result else [],
                                planner_intent=planner_output.get("intent", "") if planner_output else "",
                            )
                        except Exception:
                            pass
                    await _emit_progress(progress_callback, {"type": "complete", "answer": answer_text, "tool_count": len(traces)})
                    return {
                        "answer": answer_text,
                        "tool_calls": traces,
                        "mode": "openrouter",
                        "model": body.get("model", selected_model),
                        "reasoning": reasoning,
                        "planner": planner_output,
                        "critic": critic_result,
                    }

                messages.append(assistant_message)
                for requested in requested_tools:
                    function = requested.get("function", {})
                    name = function.get("name", "")
                    step_number = len(traces) + 1
                    step_started = time.perf_counter()
                    try:
                        arguments = json.loads(function.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        arguments = {}
                    await _emit_progress(progress_callback, {
                        "type": "tool_start",
                        "name": name,
                        "label": name.replace("_", " ").title(),
                        "arguments": arguments,
                        "requires_approval": _requires_approval(name, agent_mode),
                    })
                    # Give streaming callers a chance to render the step before
                    # a synchronous H5AD/analysis tool occupies the event loop.
                    await asyncio.sleep(0)
                    if _requires_approval(name, agent_mode):
                        approval_id = _new_approval(name, arguments, project_id, user_id)
                        result = {
                            "status": "approval_required",
                            "approval_id": approval_id,
                            "tool_name": name,
                            "arguments": arguments,
                            "message": "This action is waiting for your approval in in-loop mode.",
                        }
                        traces.append({
                            "step": step_number,
                            "name": name,
                            "label": name.replace("_", " ").title(),
                            "arguments": arguments,
                            "result": result,
                        })
                        await _emit_progress(progress_callback, {
                            "type": "approval_required",
                            "name": name,
                            "label": name.replace("_", " ").title(),
                            "approval_id": approval_id,
                            "arguments": arguments,
                            "step": step_number,
                        })
                        return {
                            "answer": "I have prepared the next step. Review it below and approve or skip it to continue.",
                            "tool_calls": traces,
                            "mode": "openrouter",
                            "model": body.get("model", settings.openrouter_model),
                            "reasoning": reasoning,
                            "planner": planner_output,
                            "critic": None,
                            "pending_approval": {"approval_id": approval_id, "tool_name": name},
                        }
                    result = await execute_tool(name, arguments, session=session, project_id=project_id, user_id=user_id)
                    traces.append({
                        "step": step_number,
                        "name": name,
                        "label": name.replace("_", " ").title(),
                        "arguments": arguments,
                        "result": result,
                        "duration_ms": round((time.perf_counter() - step_started) * 1000, 1),
                        "evidence_kind": "computed" if name.startswith(("run_", "plot_")) else "observed",
                    })
                    await _emit_progress(progress_callback, {
                        "type": "tool_result",
                        "name": name,
                        "label": name.replace("_", " ").title(),
                        "arguments": arguments,
                        "result": result,
                        "step": step_number,
                        "duration_ms": round((time.perf_counter() - step_started) * 1000, 1),
                    })
                    messages.append({
                        "role": "tool",
                        "tool_call_id": requested.get("id", name),
                        "content": json.dumps(result, default=str),
                    })
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        logger.warning("OpenRouter assistant request failed: %s", exc)
        fallback = _fallback(message, session=session, project_id=project_id, dataset_id=dataset_id)
        fallback["provider_error"] = "OpenRouter is temporarily unavailable; used the local fallback."
        return fallback

    # Record experiment memory for tool-call-limit path too
    if dataset_id and traces:
        try:
            from .scientific_state import record_experiment
            tools_used = [t.get("name", "") for t in traces]
            record_experiment(
                session, dataset_id=dataset_id, project_id=project_id,
                user_id=user_id, question=message.strip(),
                tools_called=tools_used, conclusions="Tool limit reached before final answer.",
                evidence_summary={"tool_count": len(traces)},
                critic_warnings=[],
                planner_intent=planner_output.get("intent", "") if planner_output else "",
            )
        except Exception:
            pass
    return {
        "answer": "I reached the tool-call limit before producing a final answer. Please narrow the question.",
        "tool_calls": traces,
        "mode": "openrouter",
        "model": settings.openrouter_model,
        "reasoning": None,
        "planner": planner_output,
        "critic": None,
    }
