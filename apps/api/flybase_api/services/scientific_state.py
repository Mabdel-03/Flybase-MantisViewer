"""Scientific state manager — persistent memory for the Flybase co-scientist.

Phase 1:
- Session management (one per dataset+user)
- Finding storage and retrieval
- Hypothesis management (stored in session JSONB state)
- Rule-based analysis recommendations
- Compact context builder for LLM prompt injection (< 500 tokens)

Phase 2:
- Evidence graph (SQL edges between biological entities)
- Deterministic contradiction detection (rule-based, no LLM)
- Hypothesis auto-update (clamped additive confidence with status thresholds)

Phase 3:
- Literature grounding (FlyBase API lookups for findings)
- Automated experimental design (deterministic scaffolding from hypotheses)
- Cross-dataset knowledge transfer (compare findings across project datasets)

Experiment Memory (Phase 4):
- Records every assistant turn: question → tools_called → conclusions → evidence
- Builds a persistent experiment journal per dataset
- Enables the assistant to reference past experiments and avoid redundant work

Scientific State (Phase 5):
- Heuristic auto-detection of effective cell-type, sample, and condition columns
- Human-friendly dataset descriptions (no implementation details exposed)
- Capability planner: what analyses ARE possible given the dataset's limitations
- All query tools use the same resolved columns transparently
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, select

from flybase_shared.ids import new_id

from ..models.db_models import (
    AnalysisRun,
    Dataset,
    EvidenceEdge,
    Finding,
    ScientificSession,
)

logger = logging.getLogger(__name__)

FLYBASE_API_URL = "https://api.flybase.org/api/v1.0"

# ---------------------------------------------------------------------------
# Scientific State — auto-detected dataset understanding
# ---------------------------------------------------------------------------

# Priority-ordered column name patterns for heuristic auto-detection.
# Each tuple is (human_label, match_patterns).  The first matching column
# that actually has useful values (>1 unique non-null, not all "Unknown")
# becomes the effective column for that category.
_CELL_TYPE_PATTERNS: list[tuple[str, list[str]]] = [
    ("cell type annotation", ["cell_type", "celltype", "cell_type_v2", "annotation", "cell_annotation"]),
    ("transferred label", ["transf_annotation", "transfer_annotation", "predicted_annotation", "predicted_cell_type", "predicted_label", "label_transfer"]),
    ("cluster identity", ["cluster", "clusters", "seurat_clusters", "louvain"]),
]
_SAMPLE_PATTERNS: list[tuple[str, list[str]]] = [
    ("sample identifier", ["sample_id", "sample", "sample_name", "replicate_id", "replicate"]),
    ("donor identifier", ["donor_id", "donor", "patient_id", "patient", "subject_id", "subject", "individual"]),
    ("batch identifier", ["batch", "batch_id", "library_id", "library", "sequencing_run"]),
]
_CONDITION_PATTERNS: list[tuple[str, list[str]]] = [
    ("condition", ["condition", "treatment", "group", "experimental_condition"]),
    ("genotype", ["genotype", "genetic_background", "strain", "line"]),
    ("tissue source", ["tissue", "tissue_type", "origin", "source", "dissection"]),
    ("developmental stage", ["age", "stage", "timepoint", "developmental_stage", "days"]),
]


def _column_values_are_useful(field: dict) -> bool:
    """A column is useful if it has >1 unique non-null value and isn't all 'Unknown'/'Unlabeled'."""
    values = field.get("values", [])
    if not values or len(values) <= 1:
        return field.get("unique_count", 0) > 1
    # Check if all values are placeholder strings
    non_placeholder = [
        v for v in values
        if str(v).lower() not in {"unknown", "unlabeled", "unassigned", "nan", "none", "null", ""}
    ]
    return len(non_placeholder) > 0


def _find_effective_column(
    obs_fields: list[dict],
    patterns: list[tuple[str, list[str]]],
    *,
    skip_columns: set[str] | None = None,
) -> tuple[str, str]:
    """Find the best column matching the patterns, returning (column_name, human_label).

    Tries each pattern group in order.  Within a group, tries exact matches first,
    then substring matches.  Skips columns listed in ``skip_columns`` (for when
    cell_type and condition columns shouldn't overlap).
    """
    skip = skip_columns or set()
    field_names = [f["name"] for f in obs_fields]
    field_by_name = {f["name"]: f for f in obs_fields}
    lower_map = {n.lower(): n for n in field_names}

    for _label, candidates in patterns:
        # Exact matches first
        for candidate in candidates:
            name = lower_map.get(candidate.lower())
            if name and name not in skip:
                field = field_by_name[name]
                if _column_values_are_useful(field):
                    return name, _label
        # Substring matches: any obs column whose name contains a candidate
        for candidate in candidates:
            for name in field_names:
                if name in skip:
                    continue
                if candidate.lower() in name.lower():
                    field = field_by_name[name]
                    if _column_values_are_useful(field):
                        return name, _label

    # Last resort: first categorical column with useful values that's not skipped
    for field in obs_fields:
        if field["name"] in skip:
            continue
        if field.get("kind") in ("categorical", "string") and _column_values_are_useful(field):
            return field["name"], "categorical metadata"

    return "", ""


def _find_condition_column(
    obs_fields: list[dict],
    skip: set[str],
) -> tuple[str, str]:
    """Find the best condition/treatment column with 2-10 unique values."""
    # Try named patterns first
    for _label, candidates in _CONDITION_PATTERNS:
        for candidate in candidates:
            for field in obs_fields:
                if field["name"] in skip:
                    continue
                if field["name"].lower() == candidate.lower() or candidate.lower() in field["name"].lower():
                    if _column_values_are_useful(field) and 2 <= field.get("unique_count", 0) <= 15:
                        return field["name"], _label

    # Fallback: any categorical column with 2-10 values
    for field in obs_fields:
        if field["name"] in skip:
            continue
        if field.get("kind") in ("categorical", "string") and 2 <= field.get("unique_count", 0) <= 10:
            return field["name"], "grouping variable"

    return "", ""


def _human_description_for_cell_types(cell_type_values: list[str], label: str, n_cells: int) -> str:
    """Produce a natural-language description of the cell type annotation."""
    n_types = len(cell_type_values)
    if n_types == 0:
        return f"{n_cells:,} cells with no detected cell-type annotation"
    if label == "transferred label":
        return f"{n_cells:,} cells across {n_types} predicted cell populations obtained by label transfer"
    if label == "cluster identity":
        return f"{n_cells:,} cells grouped into {n_types} computational clusters"
    if label == "cell type annotation":
        return f"{n_cells:,} cells spanning {n_types} annotated cell types"
    return f"{n_cells:,} cells across {n_types} {label} categories"


def compute_scientific_state(
    dataset: Dataset,
    profile: dict[str, Any],
) -> dict[str, Any]:
    """Compute the scientific understanding of a dataset.

    Returns a dict that ALL downstream tools and the LLM can consume:
    - Effective column names (cell type, sample, condition)
    - Human-friendly descriptions (no implementation details)
    - Capability assessment (what CAN be done, what CAN'T, and why)
    - Recommended workflows based on available data

    Cheap to call repeatedly — no H5AD I/O, just list/dict operations.
    """
    obs_fields: list[dict] = profile.get("obs_fields", [])
    count_sources = profile.get("valid_count_sources", [])
    has_raw = bool(count_sources)
    has_normalized = any(
        s["name"] == "X"
        for s in profile.get("count_sources", [])
    )  # If there are cells, X almost certainly exists
    n_cells = int(profile.get("n_obs", 0) or 0)
    n_genes = int(profile.get("n_vars", 0) or 0)

    # --- Effective columns ---
    celltype_col, celltype_label = _find_effective_column(obs_fields, _CELL_TYPE_PATTERNS)
    skip_for_sample = {celltype_col} if celltype_col else set()
    sample_col, sample_label = _find_effective_column(obs_fields, _SAMPLE_PATTERNS, skip_columns=skip_for_sample)
    skip_for_condition = {celltype_col, sample_col}
    condition_col, condition_label = _find_condition_column(obs_fields, skip_for_condition)

    # Cell type values
    cell_type_values: list[str] = []
    if celltype_col:
        cell_field = next((f for f in obs_fields if f["name"] == celltype_col), None)
        if cell_field:
            cell_type_values = cell_field.get("values", [])

    # --- Human description ---
    human_desc = _human_description_for_cell_types(cell_type_values, celltype_label, n_cells)
    if sample_col:
        human_desc += f". Sample/donor information in '{sample_col}'"
    if condition_col:
        condition_field = next((f for f in obs_fields if f["name"] == condition_col), None)
        if condition_field:
            cond_vals = condition_field.get("values", [])[:8]
            human_desc += f". {condition_label}: {', '.join(str(v) for v in cond_vals)}"

    # --- Limitations ---
    limitations: list[dict[str, str]] = []
    if not has_raw:
        limitations.append({
            "type": "no_raw_counts",
            "message": "No raw integer counts are available in this H5AD. Pseudobulk differential expression requires raw counts for statistical modeling.",
            "impact": "run_differential_expression will fail preflight.",
        })
    if not sample_col:
        limitations.append({
            "type": "no_sample_column",
            "message": "No sample, donor, or batch identifier column was detected. Biological replicate information is required for pseudobulk analysis.",
            "impact": "Analyses requiring sample grouping (DEG, proportion) use per-cell methods which lack biological replication.",
        })
    if not celltype_col:
        limitations.append({
            "type": "no_cell_type_column",
            "message": "No cell type annotation column was found in the dataset.",
            "impact": "Cell-type-specific queries are unavailable.",
        })

    # --- Recommended workflows ---
    recommended: list[dict[str, Any]] = []
    if celltype_col:
        recommended.append({
            "workflow": "explore_cell_types",
            "label": "Explore cell populations",
            "tools": ["list_cell_types", "marker_genes", "gene_expression"],
            "description": f"List the {len(cell_type_values)} cell populations, find their marker genes, and explore expression patterns.",
        })
        if cell_type_values:
            recommended.append({
                "workflow": "compare_populations",
                "label": f"Compare {cell_type_values[0] if len(cell_type_values) == 1 else 'cell populations'}",
                "tools": ["gene_expression", "coexpression"],
                "description": f"Compare gene expression between cell populations. Use gene_expression with group_by='{celltype_col}'.",
            })
    if has_raw and sample_col:
        recommended.insert(0, {
            "workflow": "differential_expression",
            "label": "Differential expression (pseudobulk)",
            "tools": ["run_differential_expression", "compare_cell_types"],
            "description": f"Full pseudobulk DE is available. Use run_differential_expression with group_by='{condition_col or sample_col}'.",
        })
    elif has_raw and not sample_col:
        recommended.append({
            "workflow": "per_cell_de",
            "label": "Per-cell differential expression (limited)",
            "tools": ["run_differential_expression"],
            "description": "Per-cell DE (Wilcoxon) is available but lacks biological replication. Results are exploratory.",
        })
    if not has_raw:
        recommended.append({
            "workflow": "expression_analysis",
            "label": "Expression pattern analysis",
            "tools": ["gene_expression", "coexpression", "similar_expression", "plot_dotplot", "plot_violin"],
            "description": "Explore gene expression patterns, coexpression, and generate dot plots/violin plots. No differential statistics, but rich visualization.",
        })

    return {
        "effective_celltype_column": celltype_col,
        "effective_celltype_label": celltype_label,
        "effective_sample_column": sample_col,
        "effective_sample_label": sample_label,
        "effective_condition_column": condition_col,
        "effective_condition_label": condition_label,
        "n_cells": n_cells,
        "n_genes": n_genes,
        "has_raw_counts": has_raw,
        "count_sources": count_sources,
        "has_normalized": has_normalized,
        "cell_type_values": cell_type_values,
        "human_description": human_desc,
        "limitations": limitations,
        "recommended_workflows": recommended,
    }


# ---------------------------------------------------------------------------
# Session management
# ---------------------------------------------------------------------------


def ensure_session(
    session: Session,
    *,
    dataset_id: str,
    project_id: str,
    user_id: str,
) -> ScientificSession:
    """Get or create a scientific session for this dataset+user combo."""
    existing = session.exec(
        select(ScientificSession).where(
            ScientificSession.dataset_id == dataset_id,
            ScientificSession.user_id == user_id,
        )
    ).first()
    if existing:
        existing.updated_at = datetime.now(timezone.utc)
        session.add(existing)
        session.commit()
        session.refresh(existing)
        return existing

    sci = ScientificSession(
        id=new_id("sci_session"),
        dataset_id=dataset_id,
        project_id=project_id,
        user_id=user_id,
        state={
            "hypotheses": [],
            "open_questions": [],
            "recommendations": [],
            "analysis_count": 0,
        },
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    session.add(sci)
    session.commit()
    session.refresh(sci)
    return sci


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------


def add_finding(
    session: Session,
    *,
    dataset_id: str,
    project_id: str,
    category: str,
    entity: str,
    direction: str = "",
    confidence: float = 0.5,
    evidence: dict[str, Any] | None = None,
    source_analysis_id: str | None = None,
    source: str = "auto",
) -> Finding:
    """Store a structured scientific finding."""
    finding = Finding(
        id=new_id("finding"),
        dataset_id=dataset_id,
        project_id=project_id,
        source_analysis_id=source_analysis_id,
        category=category,
        entity=entity,
        direction=direction,
        confidence=confidence,
        evidence=evidence or {},
        source=source,
        created_at=datetime.now(timezone.utc),
    )
    session.add(finding)
    session.commit()
    session.refresh(finding)
    return finding


def list_findings(
    session: Session,
    dataset_id: str,
    project_id: str,
    *,
    category: str | None = None,
    limit: int = 50,
) -> list[Finding]:
    """List findings for a dataset, optionally filtered by category."""
    stmt = select(Finding).where(
        Finding.dataset_id == dataset_id,
        Finding.project_id == project_id,
    )
    if category:
        stmt = stmt.where(Finding.category == category)
    stmt = stmt.order_by(Finding.created_at.desc()).limit(limit)
    return list(session.exec(stmt).all())


def extract_findings_from_analysis(
    session: Session,
    analysis_run: AnalysisRun,
    project_id: str,
) -> list[Finding]:
    """Extract structured findings from a completed analysis run using simple heuristics."""
    # Skip if findings already exist for this analysis run
    existing = session.exec(
        select(Finding).where(Finding.source_analysis_id == analysis_run.analysis_run_id)
    ).first()
    if existing:
        return []

    findings: list[Finding] = []
    dataset_id = analysis_run.dataset_id
    analysis_type = analysis_run.analysis_type
    summary = analysis_run.result_summary or {}

    if not summary:
        return findings

    # DEG findings
    if analysis_type == "deg":
        n_genes = summary.get("n_significant_genes", 0)
        top_genes = summary.get("top_genes", [])
        if n_genes > 0 and top_genes:
            add_finding(
                session, dataset_id=dataset_id, project_id=project_id,
                category="gene",
                entity=f"DEG: {n_genes} significant genes",
                direction="differential",
                confidence=min(0.9, 0.5 + n_genes / 1000),
                evidence={"gene_count": n_genes, "top_genes": top_genes[:10]},
                source_analysis_id=analysis_run.analysis_run_id,
            )

    # Cell type proportion findings
    elif analysis_type == "cell_type_proportion":
        changed = summary.get("changed_cell_types", [])
        for ct in changed[:5]:
            add_finding(
                session, dataset_id=dataset_id, project_id=project_id,
                category="proportion",
                entity=str(ct.get("cell_type", "")),
                direction=str(ct.get("direction", "changed")),
                confidence=float(ct.get("fdr", 0.5)),
                evidence=ct,
                source_analysis_id=analysis_run.analysis_run_id,
            )

    # TF activity findings
    elif analysis_type == "tf_activity":
        top_tfs = summary.get("top_tfs", [])
        for tf in top_tfs[:5]:
            add_finding(
                session, dataset_id=dataset_id, project_id=project_id,
                category="tf",
                entity=str(tf.get("tf", "")),
                direction=str(tf.get("direction", "active")),
                confidence=float(tf.get("score", 0.5)),
                evidence=tf,
                source_analysis_id=analysis_run.analysis_run_id,
            )

    # Regulon findings
    elif analysis_type == "regulon":
        top_regulons = summary.get("top_regulons", [])
        for reg in top_regulons[:5]:
            add_finding(
                session, dataset_id=dataset_id, project_id=project_id,
                category="regulon",
                entity=str(reg.get("regulon", "")),
                direction=str(reg.get("direction", "active")),
                confidence=float(reg.get("score", 0.5)),
                evidence=reg,
                source_analysis_id=analysis_run.analysis_run_id,
            )

    # Update session analysis count
    sci = session.exec(
        select(ScientificSession).where(
            ScientificSession.dataset_id == dataset_id,
            ScientificSession.project_id == project_id,
        )
    ).first()
    if sci:
        state = sci.state or {}
        state["analysis_count"] = (state.get("analysis_count", 0) + 1)
        sci.state = state
        sci.updated_at = datetime.now(timezone.utc)
        session.add(sci)
        session.commit()

    # Auto-run contradiction detection and hypothesis confidence update after new findings
    if findings:
        try:
            _auto_reevaluate(session, dataset_id, project_id)
        except Exception:
            logger.warning("Auto-reevaluate after findings extraction failed — findings were persisted", exc_info=True)

    return findings


# ---------------------------------------------------------------------------
# Hypothesis management
# ---------------------------------------------------------------------------


def create_hypothesis(
    session: Session,
    *,
    dataset_id: str,
    project_id: str,
    user_id: str,
    statement: str,
    supporting_finding_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Create a new hypothesis in the scientific session state."""
    sci = ensure_session(session, dataset_id=dataset_id, project_id=project_id, user_id=user_id)
    state = sci.state or {}

    hypothesis = {
        "id": new_id("hypothesis"),
        "statement": statement,
        "status": "proposed",
        "confidence": 0.5,
        "supporting_finding_ids": supporting_finding_ids or [],
        "contradicting_finding_ids": [],
        "suggested_next_steps": [],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    hypotheses = list(state.get("hypotheses", []))
    hypotheses.append(hypothesis)
    state["hypotheses"] = hypotheses
    sci.state = state
    sci.updated_at = datetime.now(timezone.utc)
    session.add(sci)
    session.commit()

    return hypothesis


def list_hypotheses(
    session: Session,
    dataset_id: str,
    project_id: str,
    user_id: str,
) -> list[dict[str, Any]]:
    """Return all hypotheses for this session."""
    sci = ensure_session(session, dataset_id=dataset_id, project_id=project_id, user_id=user_id)
    return list((sci.state or {}).get("hypotheses", []))


# ---------------------------------------------------------------------------
# Recommendation engine (rule-based for MVP)
# ---------------------------------------------------------------------------


def recommend_next_analyses(
    session: Session,
    dataset_id: str,
    project_id: str,
) -> list[dict[str, Any]]:
    """Rule-based: compare completed analyses against available capabilities."""
    from sqlalchemy import func
    from sqlmodel import select as sql_select

    # Check what's been completed
    completed = session.exec(
        sql_select(AnalysisRun.analysis_type, func.count(AnalysisRun.analysis_run_id))
        .where(
            AnalysisRun.dataset_id == dataset_id,
            AnalysisRun.project_id == project_id,
            AnalysisRun.status == "succeeded",
        )
        .group_by(AnalysisRun.analysis_type)
    ).all()

    completed_types = {row[0] for row in completed}

    # Desired analysis order
    desired = [
        {"type": "cell_type_proportion", "label": "Cell Type Proportion", "reason": "Shows which cell types changed in abundance", "priority": 1},
        {"type": "deg", "label": "Differential Expression", "reason": "Identifies transcriptional changes per cell type", "priority": 2},
        {"type": "tf_activity", "label": "TF Activity", "reason": "Reveals which transcription factors drive changes", "priority": 3},
        {"type": "regulon", "label": "Regulon Analysis", "reason": "Discovers regulatory network rewiring", "priority": 4},
    ]

    recommendations = []
    for d in desired:
        if d["type"] not in completed_types:
            recommendations.append({
                "analysis": d["type"],
                "label": d["label"],
                "reason": d["reason"],
                "priority": d["priority"],
                "status": "recommended",
            })
        else:
            recommendations.append({
                "analysis": d["type"],
                "label": d["label"],
                "reason": d["reason"],
                "priority": d["priority"],
                "status": "completed",
            })

    return recommendations


# ---------------------------------------------------------------------------
# Evidence graph
# ---------------------------------------------------------------------------


def add_evidence_edge(
    session: Session,
    *,
    dataset_id: str,
    project_id: str,
    source_type: str,
    source_id: str,
    relationship: str,
    target_type: str,
    target_id: str,
    confidence: float = 0.5,
    evidence: dict[str, Any] | None = None,
) -> EvidenceEdge:
    """Add a relationship edge to the evidence graph."""
    edge = EvidenceEdge(
        id=new_id("ev_edge"),
        dataset_id=dataset_id,
        project_id=project_id,
        source_type=source_type,
        source_id=source_id,
        relationship=relationship,
        target_type=target_type,
        target_id=target_id,
        confidence=confidence,
        evidence=evidence or {},
        created_at=datetime.now(timezone.utc),
    )
    session.add(edge)
    session.commit()
    session.refresh(edge)
    return edge


def list_evidence_edges(
    session: Session,
    dataset_id: str,
    project_id: str,
    *,
    source_type: str | None = None,
    relationship: str | None = None,
    limit: int = 100,
) -> list[EvidenceEdge]:
    """List evidence edges, optionally filtered."""
    stmt = select(EvidenceEdge).where(
        EvidenceEdge.dataset_id == dataset_id,
        EvidenceEdge.project_id == project_id,
    )
    if source_type:
        stmt = stmt.where(EvidenceEdge.source_type == source_type)
    if relationship:
        stmt = stmt.where(EvidenceEdge.relationship == relationship)
    stmt = stmt.order_by(EvidenceEdge.created_at.desc()).limit(limit)
    return list(session.exec(stmt).all())


# ---------------------------------------------------------------------------
# Contradiction detection (deterministic, rule-based)
# ---------------------------------------------------------------------------

# Direction polarity: which directions imply positive/negative functional state
_POSITIVE_DIRECTIONS = {"upregulated", "increased", "active", "up", "higher", "enriched"}
_NEGATIVE_DIRECTIONS = {"downregulated", "decreased", "inactive", "down", "lower", "reduced", "depleted"}


def _direction_polarity(direction: str) -> int:
    """Return 1 for positive, -1 for negative, 0 for neutral/unknown."""
    d = direction.lower().strip()
    if d in _POSITIVE_DIRECTIONS:
        return 1
    if d in _NEGATIVE_DIRECTIONS:
        return -1
    return 0


def detect_contradictions(
    session: Session,
    dataset_id: str,
    project_id: str,
) -> list[dict[str, Any]]:
    """Detect contradictions among findings using purely deterministic rules.

    Rules:
    1. Direct conflict: same entity, same category, opposite directions
    2. Cross-modal conflict: same entity name, different categories, opposing polarities
    """
    findings = list_findings(session, dataset_id, project_id, limit=100)
    if len(findings) < 2:
        return []

    contradictions: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()

    for i in range(len(findings)):
        fi = findings[i]
        pol_i = _direction_polarity(fi.direction)
        if pol_i == 0:
            continue

        for j in range(i + 1, len(findings)):
            fj = findings[j]
            pol_j = _direction_polarity(fj.direction)
            if pol_j == 0:
                continue

            # Skip if same polarity (no conflict)
            if pol_i == pol_j:
                continue

            pair_key = (min(fi.id, fj.id), max(fi.id, fj.id))
            if pair_key in seen_pairs:
                continue

            # Rule 1: Direct conflict — same entity + same category
            if _entity_match(fi.entity, fj.entity) and fi.category == fj.category:
                seen_pairs.add(pair_key)
                contradictions.append({
                    "type": "direct_conflict",
                    "entity": fi.entity,
                    "category": fi.category,
                    "finding_a": {
                        "id": fi.id,
                        "direction": fi.direction,
                        "confidence": fi.confidence,
                        "source": fi.source_analysis_id,
                    },
                    "finding_b": {
                        "id": fj.id,
                        "direction": fj.direction,
                        "confidence": fj.confidence,
                        "source": fj.source_analysis_id,
                    },
                    "explanation": (
                        f"The same {fi.category} entity '{fi.entity}' is reported as both "
                        f"'{fi.direction}' and '{fj.direction}'. "
                        f"This may indicate post-transcriptional regulation, sample heterogeneity, "
                        f"or differing analysis thresholds."
                    ),
                    "severity": "high",
                    "recommendation": "Review the individual analysis parameters and consider validating with orthogonal methods.",
                })

            # Rule 2: Cross-modal conflict — same entity, different categories
            elif _entity_match(fi.entity, fj.entity) and fi.category != fj.category:
                seen_pairs.add(pair_key)
                contradictions.append({
                    "type": "cross_modal_conflict",
                    "entity": fi.entity,
                    "category_a": fi.category,
                    "category_b": fj.category,
                    "finding_a": {
                        "id": fi.id,
                        "category": fi.category,
                        "direction": fi.direction,
                        "confidence": fi.confidence,
                    },
                    "finding_b": {
                        "id": fj.id,
                        "category": fj.category,
                        "direction": fj.direction,
                        "confidence": fj.confidence,
                    },
                    "explanation": (
                        f"'{fi.entity}' appears {fi.direction} by {fi.category} analysis "
                        f"but {fj.direction} by {fj.category} analysis. "
                        f"Cross-modal conflicts can arise from post-transcriptional regulation, "
                        f"different analytical assumptions, or true biological decoupling."
                    ),
                    "severity": "medium",
                    "recommendation": "Consider whether the analyses measure different aspects of the same biology (e.g., gene expression vs protein-level activity).",
                })

    return contradictions


def _entity_match(a: str, b: str) -> bool:
    """Check if two entity strings likely refer to the same biological entity."""
    a_lower = a.lower().strip()
    b_lower = b.lower().strip()
    if a_lower == b_lower:
        return True
    # One contains the other; require the shorter string to be at least 4 chars
    # to avoid false positives on short codes (e.g. "ISC" matching "disc")
    shorter = a_lower if len(a_lower) < len(b_lower) else b_lower
    if len(shorter) >= 4 and (a_lower in b_lower or b_lower in a_lower):
        return True
    return False


# ---------------------------------------------------------------------------
# Hypothesis auto-update (clamped additive confidence model)
# ---------------------------------------------------------------------------


def recalculate_hypothesis_confidence(
    session: Session,
    *,
    dataset_id: str,
    project_id: str,
    user_id: str,
) -> list[dict[str, Any]]:
    """Re-evaluate all hypotheses for a session using a clamped additive model.

    Score = 0.5 + Σ(supporting_confidence × 0.2) - Σ(contradicting_confidence × 0.2)
    Clamped to [0.0, 1.0].

    Status thresholds:
    - supported:  score > 0.75
    - contradicted: score < 0.25
    - proposed: otherwise
    """
    sci = session.exec(
        select(ScientificSession).where(
            ScientificSession.dataset_id == dataset_id,
            ScientificSession.user_id == user_id,
        )
    ).first()
    if not sci:
        return []

    state = sci.state or {}
    hypotheses = list(state.get("hypotheses", []))
    if not hypotheses:
        return []

    # Load all findings for this dataset for confidence lookup
    findings_map: dict[str, Finding] = {}
    for f in list_findings(session, dataset_id, project_id, limit=200):
        findings_map[f.id] = f

    # Load contradictions to find contradicting findings
    contradictions = detect_contradictions(session, dataset_id, project_id)
    contradicting_ids: set[str] = set()
    for c in contradictions:
        if "finding_a" in c:
            contradicting_ids.add(str(c["finding_a"]["id"]))
        if "finding_b" in c:
            contradicting_ids.add(str(c["finding_b"]["id"]))

    updated: list[dict[str, Any]] = []
    for hypothesis in hypotheses:
        score = 0.5
        supporting_ids = set(hypothesis.get("supporting_finding_ids", []) or [])
        new_contradicting: list[str] = []

        for fid in supporting_ids:
            finding = findings_map.get(fid)
            if finding:
                score += finding.confidence * 0.2
                if fid in contradicting_ids:
                    score -= finding.confidence * 0.2
                    new_contradicting.append(fid)

        # Also check for contradictions that involve supporting findings
        if new_contradicting:
            hypothesis["contradicting_finding_ids"] = list(set(
                hypothesis.get("contradicting_finding_ids", []) + new_contradicting
            ))

        score = max(0.0, min(1.0, score))
        hypothesis["confidence"] = round(score, 3)

        if score > 0.75:
            hypothesis["status"] = "supported"
        elif score < 0.25:
            hypothesis["status"] = "contradicted"
        else:
            # Don't downgrade a supported hypothesis to proposed — it may have lost a few points
            if hypothesis.get("status") != "supported":
                hypothesis["status"] = "proposed"

        updated.append(hypothesis)

    state["hypotheses"] = updated
    sci.state = state
    sci.updated_at = datetime.now(timezone.utc)
    session.add(sci)
    session.commit()

    return updated


def _auto_reevaluate(session: Session, dataset_id: str, project_id: str) -> None:
    """After new findings arrive, auto-detect contradictions and update hypotheses.

    This is called from extract_findings_from_analysis and is best-effort.
    """
    # Get the user_id from any existing session
    sci = session.exec(
        select(ScientificSession).where(
            ScientificSession.dataset_id == dataset_id,
            ScientificSession.project_id == project_id,
        )
    ).first()
    if not sci:
        return

    recalculate_hypothesis_confidence(
        session,
        dataset_id=dataset_id,
        project_id=project_id,
        user_id=sci.user_id,
    )


# ---------------------------------------------------------------------------
# Context builder (compact, < 500 tokens)
# ---------------------------------------------------------------------------


def build_context(
    session: Session,
    dataset_id: str,
    project_id: str,
    user_id: str,
) -> str:
    """Build a compact scientific context string for LLM prompt injection."""
    sci = session.exec(
        select(ScientificSession).where(
            ScientificSession.dataset_id == dataset_id,
            ScientificSession.user_id == user_id,
        )
    ).first()

    if not sci:
        return ""

    state = sci.state or {}
    findings = list_findings(session, dataset_id, project_id, limit=10)
    hypotheses = state.get("hypotheses", [])

    parts: list[str] = ["Scientific Context:"]

    # Dataset summary
    dataset = session.get(Dataset, dataset_id)
    if dataset:
        parts.append(f"Dataset: {dataset.name} ({dataset.organism}, {dataset.n_obs:,} cells)")

    # Analyses completed
    completed_count = state.get("analysis_count", 0)
    if completed_count:
        parts.append(f"Analyses completed: {completed_count}")

    # Key findings (top 5, most recent)
    if findings:
        parts.append("Recent findings:")
        for f in findings[:5]:
            dir_str = f" ({f.direction})" if f.direction else ""
            parts.append(f"- [{f.category}] {f.entity}{dir_str} (confidence: {f.confidence:.2f})")

    # Active hypotheses
    active_hyps = [h for h in hypotheses if h.get("status") != "resolved"]
    if active_hyps:
        parts.append("Active hypotheses:")
        for h in active_hyps[:3]:
            parts.append(f"- {h['statement']} (status: {h['status']}, confidence: {h.get('confidence', 0):.2f})")

    # Missing evidence
    recommendations = recommend_next_analyses(session, dataset_id, project_id)
    missing = [r for r in recommendations if r["status"] == "recommended"]
    if missing:
        parts.append("Missing evidence: " + ", ".join(r["analysis"] for r in missing[:3]))

    # Contradictions (only flag if they exist)
    try:
        contradictions = detect_contradictions(session, dataset_id, project_id)
        if contradictions:
            parts.append(f"Contradictions detected: {len(contradictions)}. Call detect_contradictions for details.")
    except Exception:
        pass

    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Full state dump (for the get_scientific_state tool)
# ---------------------------------------------------------------------------


def get_state(
    session: Session,
    dataset_id: str,
    project_id: str,
    user_id: str,
) -> dict[str, Any]:
    """Return the full scientific state for this dataset."""
    sci = ensure_session(session, dataset_id=dataset_id, project_id=project_id, user_id=user_id)
    findings = list_findings(session, dataset_id, project_id, limit=30)
    hypotheses = list_hypotheses(session, dataset_id, project_id, user_id)
    recommendations = recommend_next_analyses(session, dataset_id, project_id)

    # Group findings by category
    by_category: dict[str, list[dict[str, Any]]] = {}
    for f in findings:
        by_category.setdefault(f.category, []).append({
            "id": f.id,
            "entity": f.entity,
            "direction": f.direction,
            "confidence": f.confidence,
            "evidence": f.evidence,
            "source_analysis_id": f.source_analysis_id,
        })

    # Contradictions
    contradictions: list[dict[str, Any]] = []
    try:
        contradictions = detect_contradictions(session, dataset_id, project_id)
    except Exception:
        pass

    return {
        "dataset_id": dataset_id,
        "analysis_count": (sci.state or {}).get("analysis_count", 0),
        "findings": by_category,
        "hypotheses": hypotheses,
        "contradictions": contradictions,
        "open_questions": (sci.state or {}).get("open_questions", []),
        "recommendations": recommendations,
        "missing_evidence": [r for r in recommendations if r["status"] == "recommended"],
    }


# ---------------------------------------------------------------------------
# Phase 3: Literature grounding
# ---------------------------------------------------------------------------


def ground_findings(
    session: Session,
    dataset_id: str,
    project_id: str,
    *,
    finding_ids: list[str] | None = None,
    max_genes: int = 10,
) -> dict[str, Any]:
    """Relate findings to FlyBase literature by looking up gene entities.

    Extracts gene symbols from findings and queries the FlyBase API for
    automated gene summaries. Returns structured literature references.
    """
    findings = list_findings(session, dataset_id, project_id, limit=50)

    # Filter to requested findings if specified
    if finding_ids:
        id_set = set(finding_ids)
        findings = [f for f in findings if f.id in id_set]

    if not findings:
        return {"status": "no_findings", "grounded": [], "message": "No findings available to ground in literature."}

    # Collect candidate gene symbols from findings
    gene_symbols: list[str] = []
    seen: set[str] = set()
    for f in findings:
        # Check evidence for gene lists
        for key in ("top_genes", "genes", "gene"):
            genes = f.evidence.get(key)
            if isinstance(genes, list):
                for g in genes[:5]:
                    g_str = str(g).strip()
                    if g_str and g_str not in seen and len(g_str) >= 2:
                        gene_symbols.append(g_str)
                        seen.add(g_str)
        # Check if the entity itself looks like a gene symbol
        entity = f.entity.strip()
        if entity and entity not in seen and len(entity) >= 2 and " " not in entity:
            # Entities like "Su(H)", "E(spl)", "Notch" look like gene symbols
            if entity[0].isupper() or "(" in entity:
                gene_symbols.append(entity)
                seen.add(entity)

    gene_symbols = gene_symbols[:max_genes]

    if not gene_symbols:
        return {
            "status": "no_genes",
            "grounded": [],
            "message": "No gene symbols found in the selected findings.",
            "finding_count": len(findings),
        }

    # Build FlyBase lookup URLs and structured references
    grounded: list[dict[str, Any]] = []
    for symbol in gene_symbols:
        grounded.append({
            "gene_symbol": symbol,
            "flybase_search_url": f"https://flybase.org/search/{symbol}",
            "flybase_report_url": f"https://flybase.org/reports/{symbol}",
            "flybase_api_summary_url": f"{FLYBASE_API_URL}/gene/summaries/auto/{symbol}",
            "note": f"FlyBase lookup available for {symbol}. Use lookup_flybase_gene with an FBgn ID for full automated summary.",
        })

    return {
        "status": "grounded",
        "gene_count": len(gene_symbols),
        "finding_count": len(findings),
        "grounded": grounded,
        "message": f"Found {len(gene_symbols)} gene(s) across {len(findings)} findings. Each has FlyBase search and report links.",
        "suggestion": "To get automated gene summaries, convert symbols to FBgn IDs and use lookup_flybase_gene.",
    }


# ---------------------------------------------------------------------------
# Phase 3: Automated experimental design
# ---------------------------------------------------------------------------

# Mapping from missing analysis types to validation experiments
_EXPERIMENT_MAP: dict[str, list[dict[str, str]]] = {
    "deg": [
        {"type": "computational", "experiment": "Run differential expression on the specific cell-type comparison", "expected": "Identify transcriptional signatures that distinguish conditions"},
        {"type": "wet_lab", "experiment": "qPCR validation of top DEG hits in sorted cell populations", "expected": "Confirm RNA-level changes in candidate genes"},
    ],
    "cell_type_proportion": [
        {"type": "computational", "experiment": "Run cell-type proportion analysis with appropriate covariates", "expected": "Quantify cell population shifts between conditions"},
        {"type": "wet_lab", "experiment": "FACS or immunofluorescence quantification of target cell populations", "expected": "Orthogonal validation of cell-type abundance changes"},
    ],
    "tf_activity": [
        {"type": "computational", "experiment": "Run TF activity inference and compare regulon scores", "expected": "Identify transcription factors driving transcriptional changes"},
        {"type": "wet_lab", "experiment": "ChIP-seq or CUT&RUN for candidate TFs in the relevant cell type", "expected": "Confirm TF binding at target gene promoters"},
    ],
    "regulon": [
        {"type": "computational", "experiment": "Build and score regulons; compare network rewiring between conditions", "expected": "Discover regulatory network changes"},
        {"type": "wet_lab", "experiment": "RNAi knockdown of key regulon TFs followed by scRNA-seq", "expected": "Test causal role of regulatory programs"},
    ],
}


def propose_experiments(
    session: Session,
    dataset_id: str,
    project_id: str,
    user_id: str,
    *,
    hypothesis_id: str | None = None,
) -> dict[str, Any]:
    """Generate structured experiment proposals based on hypotheses and missing evidence.

    Deterministic scaffolding: maps each missing analysis type to computational
    and wet-lab validation experiments with expected outcomes.
    """
    hypotheses = list_hypotheses(session, dataset_id, project_id, user_id)
    if hypothesis_id:
        hypotheses = [h for h in hypotheses if h.get("id") == hypothesis_id]
    else:
        hypotheses = [h for h in hypotheses if h.get("status") != "resolved"]

    recommendations = recommend_next_analyses(session, dataset_id, project_id)
    missing_analyses = [r["analysis"] for r in recommendations if r["status"] == "recommended"]
    completed_analyses = [r["analysis"] for r in recommendations if r["status"] == "completed"]

    proposals: list[dict[str, Any]] = []

    # Proposals from missing evidence
    for analysis_type in missing_analyses:
        experiments = _EXPERIMENT_MAP.get(analysis_type, [])
        for exp in experiments:
            proposals.append({
                "source": "missing_evidence",
                "analysis_type": analysis_type,
                "experiment_type": exp["type"],
                "proposal": exp["experiment"],
                "expected_outcome": exp["expected"],
                "priority": "high" if analysis_type == missing_analyses[0] else "medium",
            })

    # Proposals from active hypotheses
    for hypothesis in hypotheses:
        status = hypothesis.get("status", "proposed")
        confidence = hypothesis.get("confidence", 0.5)
        statement = hypothesis.get("statement", "")

        if status == "supported" and confidence > 0.75:
            proposals.append({
                "source": "hypothesis",
                "hypothesis_id": hypothesis.get("id"),
                "hypothesis": statement,
                "experiment_type": "validation",
                "proposal": f"Orthogonal validation of: {statement}",
                "expected_outcome": "Confirm mechanism with independent method (e.g., genetic perturbation + scRNA-seq)",
                "priority": "high",
            })
        elif status == "contradicted":
            proposals.append({
                "source": "hypothesis",
                "hypothesis_id": hypothesis.get("id"),
                "hypothesis": statement,
                "experiment_type": "resolution",
                "proposal": f"Resolve contradictions for: {statement}",
                "expected_outcome": "Run orthogonal analyses (e.g., protein-level assay) to disambiguate conflicting evidence",
                "priority": "high",
            })

    if not proposals:
        return {
            "status": "no_proposals",
            "proposals": [],
            "hypothesis_count": len(hypotheses),
            "completed_analyses": completed_analyses,
            "missing_analyses": missing_analyses,
            "message": "All evidence is consistent and hypotheses are supported. No new experiments needed.",
        }

    return {
        "status": "proposals_generated",
        "proposal_count": len(proposals),
        "proposals": proposals,
        "hypothesis_count": len(hypotheses),
        "completed_analyses": completed_analyses,
        "missing_analyses": missing_analyses,
        "summary": f"Generated {len(proposals)} experiment proposal(s) based on {len(hypotheses)} hypothesis(es) and {len(missing_analyses)} missing analysis type(s).",
    }


# ---------------------------------------------------------------------------
# Phase 3: Cross-dataset knowledge transfer
# ---------------------------------------------------------------------------


def compare_cross_dataset(
    session: Session,
    project_id: str,
    *,
    dataset_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Compare findings across multiple datasets in the same project.

    Groups findings by entity keyword and flags overlaps (same entity observed
    in multiple datasets) and divergences (entity only in one dataset).
    """
    from sqlmodel import select as sql_select

    # Determine which datasets to compare
    if dataset_ids:
        datasets = [
            d for d in session.exec(
                sql_select(Dataset).where(
                    Dataset.project_id == project_id,
                    Dataset.status != "archived",
                    Dataset.dataset_id.in_(dataset_ids),
                )
            ).all()
        ]
    else:
        datasets = list(session.exec(
            sql_select(Dataset).where(
                Dataset.project_id == project_id,
                Dataset.status != "archived",
            )
        ).all())

    if len(datasets) < 2:
        return {
            "status": "insufficient_datasets",
            "dataset_count": len(datasets),
            "overlaps": [],
            "divergences": [],
            "message": "Need at least 2 datasets in the project for cross-dataset comparison.",
        }

    # Collect findings per dataset
    ds_findings: dict[str, list[Finding]] = {}
    for ds in datasets:
        ds_findings[ds.dataset_id] = list_findings(session, ds.dataset_id, project_id, limit=50)

    # Group findings by entity across datasets
    entity_map: dict[str, list[tuple[str, Finding]]] = {}  # entity → [(dataset_id, finding)]
    for ds_id, findings in ds_findings.items():
        for f in findings:
            key = f.entity.lower().strip()
            entity_map.setdefault(key, []).append((ds_id, f))

    overlaps: list[dict[str, Any]] = []
    divergences: list[dict[str, Any]] = []

    for entity, entries in entity_map.items():
        ds_ids_involved = {e[0] for e in entries}
        if len(ds_ids_involved) >= 2:
            # Overlap: entity appears in multiple datasets
            ds_names = []
            for ds in datasets:
                if ds.dataset_id in ds_ids_involved:
                    ds_names.append(ds.name)
            directions = list({str(e[1].direction) for e in entries if e[1].direction})
            overlaps.append({
                "entity": entity,
                "dataset_count": len(ds_ids_involved),
                "datasets": ds_names,
                "categories": list({str(e[1].category) for e in entries}),
                "directions": directions,
                "consensus": "consistent" if len(directions) <= 1 else "mixed",
                "confidence": round(sum(e[1].confidence for e in entries) / len(entries), 3),
            })
        elif len(ds_ids_involved) == 1:
            # Divergence: entity unique to one dataset
            ds_id = next(iter(ds_ids_involved))
            ds_name = next((d.name for d in datasets if d.dataset_id == ds_id), ds_id)
            divergences.append({
                "entity": entity,
                "dataset": ds_name,
                "category": str(entries[0][1].category),
                "direction": str(entries[0][1].direction),
            })

    # Sort: most overlapping first
    overlaps.sort(key=lambda x: x["dataset_count"], reverse=True)

    return {
        "status": "compared",
        "dataset_count": len(datasets),
        "dataset_names": [d.name for d in datasets],
        "overlap_count": len(overlaps),
        "divergence_count": len(divergences),
        "overlaps": overlaps[:20],
        "divergences": divergences[:20],
        "summary": (
            f"Compared {len(datasets)} datasets: found {len(overlaps)} overlapping finding(s) "
            f"and {len(divergences)} dataset-specific finding(s)."
        ),
    }


# ---------------------------------------------------------------------------
# Experiment Memory — persistent turn-by-turn journal
# ---------------------------------------------------------------------------


def record_experiment(
    session: Session,
    *,
    dataset_id: str,
    project_id: str,
    user_id: str,
    question: str,
    tools_called: list[str],
    conclusions: str,
    evidence_summary: dict[str, Any] | None = None,
    critic_warnings: list[dict[str, Any]] | None = None,
    planner_intent: str = "",
) -> dict[str, Any]:
    """Record an experiment turn in the scientific session's journal.

    Stores: what was asked, what tools were used, what was concluded,
    and any evidence extracted from the turn.
    """
    sci = ensure_session(session, dataset_id=dataset_id, project_id=project_id, user_id=user_id)
    state = sci.state or {}

    entry = {
        "id": new_id("experiment"),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "question": question[:500],
        "planner_intent": planner_intent,
        "tools_called": tools_called,
        "conclusions": conclusions[:2000],
        "evidence_summary": evidence_summary or {},
        "critic_warnings": len(critic_warnings) if critic_warnings else 0,
    }

    journal = list(state.get("experiment_journal", []))
    journal.append(entry)

    # Keep only the last 50 experiments
    if len(journal) > 50:
        journal = journal[-50:]

    state["experiment_journal"] = journal
    state["experiment_count"] = len(journal)
    sci.state = state
    sci.updated_at = datetime.now(timezone.utc)
    session.add(sci)
    session.commit()

    return entry


def list_experiments(
    session: Session,
    dataset_id: str,
    project_id: str,
    user_id: str,
    *,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Return the experiment journal for this dataset."""
    sci = ensure_session(session, dataset_id=dataset_id, project_id=project_id, user_id=user_id)
    state = sci.state or {}
    journal = list(state.get("experiment_journal", []))
    return journal[-limit:]


def format_experiment_context(session: Session, dataset_id: str, project_id: str, user_id: str) -> str:
    """Build a compact experiment memory summary for LLM context injection."""
    experiments = list_experiments(session, dataset_id, project_id, user_id, limit=5)
    if not experiments:
        return ""

    parts: list[str] = ["[Previous experiments on this dataset]"]
    for e in experiments[-3:]:  # Last 3 only for context brevity
        question = e.get("question", "")[:80]
        tools = ", ".join(e.get("tools_called", [])[:4])
        conclusions = (e.get("conclusions", "") or "")[:120]
        parts.append(f"- Q: {question}")
        parts.append(f"  Tools: {tools}")
        if conclusions:
            parts.append(f"  Conclusion: {conclusions}")

    parts.append(f"({len(experiments)} total experiments recorded)")
    return "\n".join(parts)
