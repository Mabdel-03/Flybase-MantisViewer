"""Scientific reasoning layer — tool registry, planner, and dataset understanding.

This module sits *between* the user's question and the LLM's tool calls.
It maps intents to tool combinations, plans evidence gathering, and caches
dataset understanding so the LLM always knows what it's working with.

Design principle: deterministic, not LLM-based. No API calls. No prompts.
Just pattern matching, rule-based planning, and in-memory caching.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlmodel import Session

from flybase_shared.ids import new_id

from ..models.db_models import Dataset

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 1. Tool Registry — intent → tool combination mapping
# ---------------------------------------------------------------------------

# Each entry maps user intent patterns to recommended tool combinations.
# The `keywords` are matched case-insensitively against the user's question.
# The `tools` list gives the preferred call order.

TOOL_REGISTRY: list[dict[str, Any]] = [
    {
        "id": "dataset_readiness",
        "keywords": ["quality", "qc", "readiness", "replicate", "batch effect", "raw data", "can i analyze"],
        "tools": ["inspect_dataset", "dataset_quality_audit"],
        "description": "Audit whether the dataset supports the requested analysis",
        "plan": "Inspect the registered matrix and metadata, identify replication and confounding, then report what is statistically supportable.",
    },
    {
        "id": "cell_type_markers",
        "keywords": ["marker", "markers", "define", "characterize", "signature", "what genes"],
        "tools": ["list_cell_types", "marker_genes"],
        "description": "Find marker genes for a cell type",
        "plan": "First list cell types to confirm the name, then query markers for the target cell type.",
    },
    {
        "id": "differential_expression",
        "keywords": ["differentially expressed", "upregulated", "downregulated", "compare", "between", "vs", "versus", "mutant", "treatment"],
        "tools": ["run_differential_expression", "run_cell_type_proportion"],
        "description": "Compare gene expression between groups",
        "plan": "Run DEG to find transcriptional changes, then proportion to check cell-type composition shifts.",
    },
    {
        "id": "gene_lookup",
        "keywords": ["express", "expression", "expressed", "level of", "how much"],
        "tools": ["gene_expression"],
        "description": "Check expression of specific genes",
        "plan": "Query gene_expression with the gene symbol and group_by='cell_type' for per-type breakdown.",
    },
    {
        "id": "tf_investigation",
        "keywords": ["transcription factor", "tf", "regulator", "activator", "repressor"],
        "tools": ["tf_expression", "run_tf_activity", "analysis_results"],
        "description": "Investigate transcription factor activity",
        "plan": "First check TF expression, then run TF activity inference if enough data.",
    },
    {
        "id": "pathway_analysis",
        "keywords": ["pathway", "signaling", "notch", "wnt", "hedgehog", "jak", "stat", "hippo", "egfr"],
        "tools": ["pathway_activity", "analysis_results", "gene_expression"],
        "description": "Analyze pathway activity",
        "plan": "Check pathway availability, then query expression of key pathway genes.",
    },
    {
        "id": "cell_type_distribution",
        "keywords": ["cell type", "celltype", "cluster", "annotation", "population", "proportion", "distribution", "how many"],
        "tools": ["list_cell_types", "plot_celltype_distribution"],
        "description": "Explore cell type composition",
        "plan": "List all cell types with counts, then generate a distribution plot.",
    },
    {
        "id": "coexpression_check",
        "keywords": ["coexpress", "correlat", "together", "co-expression"],
        "tools": ["coexpression", "gene_expression"],
        "description": "Check if genes are coexpressed",
        "plan": "Compute Pearson correlation between genes, then check individual expression.",
    },
    {
        "id": "scientific_planning",
        "keywords": ["why", "how", "explain", "mechanism", "understand", "investigate", "design experiment", "plan"],
        "tools": ["get_scientific_state", "recommend_next_analysis", "list_cell_types"],
        "description": "Plan a scientific investigation",
        "plan": "Load existing findings, identify evidence gaps, recommend analyses, then execute.",
    },
    {
        "id": "full_comparison",
        "keywords": ["compare cell type", "compare cluster", "stem cell", "progenitor", "differentiat"],
        "tools": ["compare_cell_types"],
        "description": "Comprehensive cell-type comparison",
        "plan": "Run DEG + proportion + TF activity in one orchestrated workflow.",
    },
    {
        "id": "visualization",
        "keywords": ["show", "plot", "visualize", "graph", "chart", "umap", "colored by"],
        "tools": ["plot_gene_expression", "plot_celltype_distribution"],
        "description": "Visualize data on the UMAP or as static plots",
        "plan": "Color the UMAP by the requested feature and generate a static plot image.",
    },
    {
        "id": "communication",
        "keywords": ["cell-cell communication", "communication", "ligand receptor", "sender", "receiver", "secretion"],
        "tools": ["ligand_expression", "cell_cell_communication"],
        "description": "Evaluate candidate ligand-receptor communication",
        "plan": "Measure ligand and receptor expression, separate candidate potential from demonstrated signaling, and identify missing replication or spatial evidence.",
    },
    {
        "id": "trajectory",
        "keywords": ["trajectory", "pseudotime", "differentiate", "lineage", "developmental path"],
        "tools": ["trajectory_analysis", "plot_trajectory"],
        "description": "Evaluate trajectory evidence",
        "plan": "Check for validated trajectory artifacts and required lineage/root metadata before interpreting a developmental path.",
    },
]


def match_intent(question: str) -> dict[str, Any]:
    """Match a user question to the best tool registry entry.

    Returns the best match or a default entry for generic exploration.
    """
    lowered = question.lower()
    best: dict[str, Any] | None = None
    best_score = 0

    for entry in TOOL_REGISTRY:
        score = 0
        for kw in entry["keywords"]:
            if kw in lowered:
                # Longer keyword matches score higher
                score += len(kw)
        if score > best_score:
            best_score = score
            best = entry

    if best and best_score > 0:
        return best

    # Default: generic exploration
    return {
        "id": "generic_exploration",
        "keywords": [],
        "tools": ["list_cell_types", "inspect_dataset"],
        "description": "Explore the dataset",
        "plan": "Start by listing cell types and inspecting the dataset profile.",
    }


# ---------------------------------------------------------------------------
# 2. Scientific Planner — question → structured plan
# ---------------------------------------------------------------------------


def plan_investigation(
    session: Session,
    question: str,
    dataset_id: str,
    project_id: str,
    user_id: str,
) -> dict[str, Any]:
    """Build a structured scientific plan for the user's question.

    Returns:
        goal, required_evidence, available_evidence, missing_evidence,
        recommended_tools, estimated_runtime, plan_id
    """
    from .scientific_state import recommend_next_analyses, list_findings

    intent = match_intent(question)
    recommendations = recommend_next_analyses(session, dataset_id, project_id)
    findings = list_findings(session, dataset_id, project_id, limit=10)

    # Required evidence based on intent
    required: list[str] = []
    if intent["id"] == "dataset_readiness":
        required = ["dataset_profile", "dataset_readiness"]
    elif intent["id"] in ("cell_type_markers", "cell_type_distribution", "gene_lookup"):
        required = ["cell_type_list", "cell_type_markers"]
    elif intent["id"] in ("differential_expression", "full_comparison"):
        required = ["deg", "cell_type_proportion"]
    elif intent["id"] == "tf_investigation":
        required = ["tf_expression", "tf_activity"]
    elif intent["id"] in ("pathway_analysis", "scientific_planning"):
        required = ["pathway_data", "deg", "tf_activity"]
    elif intent["id"] == "communication":
        required = ["ligand_expression", "receptor_expression"]
    elif intent["id"] == "trajectory":
        required = ["trajectory_artifact"]
    else:
        required = ["cell_type_list"]

    # Available evidence
    available: list[str] = [r["analysis"] for r in recommendations if r["status"] == "completed"]
    if findings:
        available.insert(0, f"{len(findings)}_findings")

    # Missing evidence
    missing = [r for r in required if r not in available]

    # Recommended next tools
    recommended = intent["tools"]
    completed_analyses = [r["analysis"] for r in recommendations if r["status"] == "completed"]
    # Prefer tools that haven't been run yet
    if completed_analyses:
        recommended = [t for t in recommended if t not in ("run_differential_expression", "run_cell_type_proportion", "run_tf_activity", "run_regulon_analysis") or t not in [_map_analysis_type(c) for c in completed_analyses]]

    # Estimate runtime
    runtime_minutes = _estimate_runtime(intent["id"])

    return {
        "plan_id": new_id("plan"),
        "goal": f"{intent['description']}: {question[:120]}",
        "intent": intent["id"],
        "strategy": intent["plan"],
        "required_evidence": required,
        "available_evidence": available if available else ["none_yet"],
        "missing_evidence": missing if missing else [],
        "recommended_tools": recommended,
        "estimated_runtime_minutes": runtime_minutes,
        "status": "ready" if not missing else "missing_evidence",
        "existing_findings_count": len(findings),
    }


def _map_analysis_type(analysis_type: str) -> str:
    """Map completion analysis type to tool name."""
    mapping = {
        "deg": "run_differential_expression",
        "cell_type_proportion": "run_cell_type_proportion",
        "tf_activity": "run_tf_activity",
        "regulon": "run_regulon_analysis",
    }
    return mapping.get(analysis_type, analysis_type)


def _estimate_runtime(intent_id: str) -> int:
    """Estimate runtime in minutes for an intent."""
    estimates = {
        "cell_type_markers": 1,
        "gene_lookup": 1,
        "coexpression_check": 1,
        "cell_type_distribution": 1,
        "differential_expression": 5,
        "tf_investigation": 8,
        "pathway_analysis": 5,
        "full_comparison": 10,
        "scientific_planning": 3,
        "visualization": 1,
        "generic_exploration": 1,
    }
    return estimates.get(intent_id, 2)


# ---------------------------------------------------------------------------
# 3. Dataset Understanding Agent — pre-flight inspection + cache
# ---------------------------------------------------------------------------

# In-memory cache: dataset_id → understanding dict
# Lives for the process lifetime; resets on API restart.
_dataset_understanding_cache: dict[str, dict[str, Any]] = {}


def understand_dataset(
    session: Session,
    dataset_id: str,
    project_id: str,
    *,
    refresh: bool = False,
) -> dict[str, Any]:
    """Run pre-flight dataset inspection and cache the results.

    Called before the LLM answers any question about a dataset.
    Returns structured understanding: cell types, genes, annotations, limitations.
    """
    if not refresh and dataset_id in _dataset_understanding_cache:
        return _dataset_understanding_cache[dataset_id]

    understanding: dict[str, Any] = {
        "dataset_id": dataset_id,
        "inspected_at": datetime.now(timezone.utc).isoformat(),
        "cell_types": [],
        "cell_type_count": 0,
        "gene_examples": [],
        "gene_count": 0,
        "metadata_columns": [],
        "embedding_available": False,
        "completed_analyses": [],
        "limitations": [],
        "ready": False,
    }

    try:
        dataset = session.get(Dataset, dataset_id)
        if not dataset or dataset.project_id != project_id:
            understanding["limitations"].append("Dataset not found or not in this project")
            _dataset_understanding_cache[dataset_id] = understanding
            return understanding

        from . import dataset_service

        profile = dataset_service.ensure_analysis_profile(session, dataset)

        # Cell types
        ct_values = profile.get("cell_type_values", [])
        understanding["cell_types"] = ct_values[:50]
        understanding["cell_type_count"] = len(ct_values)

        # Cell type key
        ct_key = next(iter(profile.get("cell_type_key_candidates", [])), "cell_type")
        understanding["cell_type_key"] = ct_key

        # Sample key
        sample_key = next(iter(profile.get("sample_key_candidates", [])), "sample_id")
        understanding["sample_key"] = sample_key

        # Metadata columns
        understanding["metadata_columns"] = getattr(dataset, "obs_columns", None) or []

        # Genes
        from .dataset_service import _resolve_data_path

        raw_h5ad_path = dataset.analysis_h5ad_artifact_id or dataset.viewer_h5ad_artifact_id
        h5ad_path = _resolve_data_path(raw_h5ad_path) if raw_h5ad_path else None
        if h5ad_path and Path(h5ad_path).is_file():
            try:
                import scanpy as sc

                adata = sc.read(h5ad_path, backed="r")
                n_genes = adata.n_vars
                understanding["gene_count"] = n_genes
                understanding["embedding_available"] = bool(adata.obsm and "X_umap" in adata.obsm)

                # Sample genes from across the index
                if n_genes <= 100:
                    understanding["gene_examples"] = [str(g) for g in adata.var_names[:100]]
                else:
                    step = max(1, n_genes // 100)
                    indices = list(range(0, n_genes, step))[:100]
                    understanding["gene_examples"] = [str(adata.var_names[i]) for i in indices]
            except Exception as exc:
                understanding["limitations"].append(f"Could not read gene list: {exc}")

        # Check cell counts
        understanding["n_obs"] = dataset.n_obs or profile.get("n_obs", 0)
        understanding["n_vars"] = dataset.n_vars or profile.get("n_vars", 0)

        # Completed analyses
        from sqlmodel import select as sql_select

        from ..models.db_models import AnalysisRun

        completed = session.exec(
            sql_select(AnalysisRun).where(
                AnalysisRun.dataset_id == dataset_id,
                AnalysisRun.project_id == project_id,
                AnalysisRun.status == "succeeded",
            )
        ).all()
        understanding["completed_analyses"] = [
            {"type": r.analysis_type, "name": r.name, "run_id": r.analysis_run_id}
            for r in completed[:10]
        ]

        # Identify limitations
        if not understanding["gene_examples"]:
            understanding["limitations"].append("No gene-level data accessible — expression queries will fail")
        if not understanding["cell_types"]:
            understanding["limitations"].append("No cell-type annotations — run processing pipeline first")
        if not understanding["embedding_available"]:
            understanding["limitations"].append("No UMAP embedding — visualization limited")
        if understanding["n_obs"] and understanding["n_obs"] > 100_000:
            understanding["limitations"].append(f"Large dataset ({understanding['n_obs']:,} cells) — queries may be slower")

        understanding["ready"] = len(understanding["limitations"]) == 0

    except Exception as exc:
        understanding["limitations"].append(f"Inspection failed: {exc}")

    _dataset_understanding_cache[dataset_id] = understanding
    return understanding


def format_understanding_for_llm(understanding: dict[str, Any]) -> str:
    """Convert the understanding dict into a compact string for LLM context injection."""
    parts: list[str] = ["[Dataset Understanding]"]

    if understanding.get("cell_types"):
        parts.append(f"Cell types ({understanding['cell_type_count']}): {', '.join(str(c) for c in understanding['cell_types'][:20])}")
    else:
        parts.append("Cell types: none available")

    if understanding.get("gene_examples"):
        parts.append(f"Gene examples: {', '.join(str(g) for g in understanding['gene_examples'][:20])}")

    if understanding.get("metadata_columns"):
        parts.append(f"Metadata: {', '.join(str(c) for c in understanding['metadata_columns'][:10])}")

    if understanding.get("completed_analyses"):
        completed = [f"{a['type']}" for a in understanding["completed_analyses"]]
        parts.append(f"Completed analyses: {', '.join(completed)}")

    if understanding.get("limitations"):
        parts.append(f"Limitations: {'; '.join(understanding['limitations'])}")

    return "\n".join(parts)


def clear_dataset_cache(dataset_id: str | None = None) -> None:
    """Clear the in-memory dataset understanding cache."""
    global _dataset_understanding_cache
    if dataset_id:
        _dataset_understanding_cache.pop(dataset_id, None)
    else:
        _dataset_understanding_cache.clear()
