"""Analysis, query, visualization, and workflow tools for the Flybase assistant.

These tools are called by the OpenRouter LLM through ``assistant_service.execute_tool``.
Each returns a dict suitable for both LLM consumption and UI rendering.
"""

from __future__ import annotations

import json
import logging
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from sqlmodel import Session

from flybase_analysis_sdk.models import (
    AnalysisRunSpec,
    AnalysisType,
    ContrastSpec,
    DataMapping,
    DEGOptions,
    FieldRef,
    ModelSpec,
    ProportionOptions,
    RegulonOptions,
    TFOptions,
)

from ..models.db_models import Dataset
from . import analysis_service, dataset_service

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _resolve_dataset(session: Session, dataset_id: str, project_id: str) -> Dataset:
    """Return the dataset or raise a friendly error dict that the LLM can read."""
    dataset = session.get(Dataset, dataset_id)
    if not dataset or dataset.project_id != project_id or dataset.status == "archived":
        raise _ToolError(f"dataset {dataset_id} not found in the current project")
    return dataset


class _ToolError(Exception):
    """Signals a user-facing tool error (bad arguments, missing data, etc.)."""


def _resolve_h5ad_path_from_dataset(dataset: Dataset) -> str | None:
    """Resolve the best available H5AD path for a dataset to an absolute, existing file.

    Uses the same two-candidate resolution as viewer_service._resolve_artifact_path:
    data_root-relative first, then data_root.parent-relative (handles paths stored
    with ``data/`` prefix).  Falls back to the raw path if nothing exists.
    """
    raw = dataset.analysis_h5ad_artifact_id or dataset.viewer_h5ad_artifact_id
    if not raw:
        return None
    p = Path(raw)
    if p.is_absolute():
        return str(p.resolve()) if p.exists() else raw
    try:
        from ..config import load_settings
        dr = load_settings().data_root
        resolved = (dr / p).resolve()
        if resolved.exists():
            return str(resolved)
        resolved = (dr.parent / p).resolve()
        if resolved.exists():
            return str(resolved)
    except Exception:
        pass
    return raw


def _resolve_registered_path(raw: str) -> Path:
    """Resolve a dataset-owned relative path using the configured data root."""
    path = Path(raw)
    if path.is_absolute():
        return path.resolve()
    try:
        from ..config import load_settings

        data_root = load_settings().data_root
        for candidate in ((data_root / path), (data_root.parent / path)):
            candidate = candidate.resolve()
            if candidate.exists():
                return candidate
    except Exception:
        pass
    return path.resolve()


def _fuzzy_match(query: str, candidates: list[str], top_n: int = 8) -> list[str]:
    """Return candidates that are close to *query* (case-insensitive substring)."""
    q = query.strip().lower()
    if not q:
        return []
    scored: list[tuple[int, str]] = []
    for c in candidates:
        cs = str(c).strip()
        cl = cs.lower()
        if cl == q:
            scored.append((0, cs))  # exact match — highest priority
        elif q in cl:
            scored.append((1, cs))  # query is substring of candidate
        elif cl in q:
            scored.append((2, cs))  # candidate is substring of query
    scored.sort(key=lambda x: (x[0], len(x[1])))
    return [s for _, s in scored[:top_n]]


def _fuzzy_match(query: str, candidates: list[str], top_n: int = 8) -> list[str]:
    """Return useful matches for imperfect human-entered names."""
    q = query.strip().lower()
    if not q:
        return []
    q_norm = re.sub(r"[^a-z0-9]+", "", q)
    scored: list[tuple[float, str]] = []
    for candidate in candidates:
        value = str(candidate).strip()
        normalized = value.lower()
        value_norm = re.sub(r"[^a-z0-9]+", "", normalized)
        if normalized == q or value_norm == q_norm:
            score = 1.0
        elif q in normalized or (q_norm and q_norm in value_norm):
            score = 0.92
        elif normalized in q or (value_norm and value_norm in q_norm):
            score = 0.88
        else:
            score = SequenceMatcher(None, q_norm or q, value_norm or normalized).ratio()
        scored.append((score, value))
    scored.sort(key=lambda item: (-item[0], len(item[1]), item[1].lower()))
    return [value for score, value in scored[:top_n] if score >= 0.45]


def _best_match(query: str, candidates: list[str], threshold: float = 0.78) -> tuple[str | None, float]:
    """Return a high-confidence candidate and its confidence, if available."""
    matches = _fuzzy_match(query, candidates, top_n=1)
    if not matches:
        return None, 0.0
    candidate = matches[0]
    q_norm = re.sub(r"[^a-z0-9]+", "", query.lower())
    c_norm = re.sub(r"[^a-z0-9]+", "", candidate.lower())
    confidence = 1.0 if q_norm == c_norm else SequenceMatcher(None, q_norm, c_norm).ratio()
    return (candidate, confidence) if confidence >= threshold else (None, confidence)


def _resolve_obs_column(
    profile: dict[str, Any], requested: str | None, preferred: str | None = None
) -> tuple[str | None, str | None]:
    """Resolve an obs column, returning ``(actual_name, recovery_note)``."""
    fields = [str(field.get("name")) for field in profile.get("obs_fields", []) if field.get("name")]
    if not fields:
        return None, None
    requested = (requested or "").strip()
    if not requested and preferred and preferred in fields:
        return preferred, None
    if requested:
        exact = next((field for field in fields if field.lower() == requested.lower()), None)
        if exact:
            return exact, None
        match, _confidence = _best_match(requested, fields)
        if match:
            return match, f"I interpreted {requested!r} as the dataset column {match!r}."
        return None, f"Could not confidently match {requested!r} to an annotation column."
    return fields[0], f"No grouping column was supplied; using {fields[0]!r}."


def _profile_for(session: Session, dataset: Dataset) -> dict[str, Any]:
    """Return the analysis profile, with scientific state injected for downstream tools."""
    profile = dataset_service.ensure_analysis_profile(session, dataset)
    # Inject scientific state so all tools (_auto_detect, _list_cell_types, etc.)
    # use the same resolved effective columns without rediscovering them.
    if "_scientific_state" not in profile:
        try:
            from .scientific_state import compute_scientific_state
            sci = compute_scientific_state(dataset, profile)
            profile["_scientific_state"] = sci
        except Exception:
            pass
    return profile


def _auto_detect(profile: dict[str, Any]) -> tuple[str, str, str | None]:
    """Return (sample_key, cell_type_key, count_source) — now uses scientific state.

    Falls back gracefully when scientific state hasn't been computed yet
    (e.g. during profile bootstrapping before the Dataset object is available).
    """
    sci = profile.get("_scientific_state")
    if sci:
        cell_type = sci.get("effective_celltype_column") or "cell_type"
        sample = sci.get("effective_sample_column") or "sample_id"
        counts = next(iter(sci.get("count_sources", [])), None) or next(iter(profile.get("valid_count_sources", [])), None)
        return sample, cell_type, counts
    # Pre-scientific-state fallback
    sample = next(iter(profile.get("sample_key_candidates", [])), "sample_id")
    cell_type = next(iter(profile.get("cell_type_key_candidates", [])), "cell_type")
    counts = next(iter(profile.get("valid_count_sources", [])), None)
    return sample, cell_type, counts


def _default_group_by(profile: dict[str, Any]) -> str:
    """Prefer condition/genotype/treatment over sample IDs for comparisons."""
    sci = profile.get("_scientific_state", {})
    candidates = [
        sci.get("effective_condition_column"),
        *sci.get("condition_column_candidates", []),
        *profile.get("condition_key_candidates", []),
    ]
    fields = {str(field.get("name")) for field in profile.get("obs_fields", []) if field.get("name")}
    for candidate in candidates:
        if candidate and candidate in fields:
            return str(candidate)
    sample_key, _cell_type_key, _count_source = _auto_detect(profile)
    return sample_key


def _build_spec(
    session: Session,
    dataset_id: str,
    analysis_type: str,
    profile: dict[str, Any],
    *,
    group_by: str,
    reference_group: str | None = None,
    comparison_groups: list[str] | None = None,
    cell_types: list[str] | None = None,
    name: str | None = None,
) -> AnalysisRunSpec:
    """Build a minimal but valid AnalysisRunSpec for assistant-driven runs."""
    sample_key, cell_type_key, count_source = _auto_detect(profile)

    mapping = DataMapping(
        sample_key=sample_key,
        cell_type_key=cell_type_key,
        count_source=count_source,
    )

    variable = FieldRef(source="obs", column=group_by)
    contrast = None
    if reference_group and comparison_groups:
        contrast = ContrastSpec(
            reference=reference_group,
            levels=comparison_groups,
        )
    elif comparison_groups and not reference_group:
        raise _ToolError(
            "When comparison_groups are specified, reference_group must also be provided. "
            "The reference is the baseline group (e.g. 'WT', 'control')."
        )

    model = ModelSpec(
        variable=variable,
        contrast=contrast,
        selected_cell_types=list(cell_types or []) or profile.get("cell_type_values", [])[:20],
    )

    at = AnalysisType(analysis_type)
    if at == AnalysisType.DEG:
        options = DEGOptions()
    elif at == AnalysisType.CELL_TYPE_PROPORTION:
        options = ProportionOptions()
    elif at == AnalysisType.TF_ACTIVITY:
        # TF needs a resource - try to auto-select one
        from sqlmodel import select

        from ..models.db_models import AnalysisResource

        resource = session.exec(
            select(AnalysisResource).where(
                AnalysisResource.kind == "tf_network",
                AnalysisResource.status == "available",
            )
        ).first()
        if resource:
            options = TFOptions(resource_id=resource.analysis_resource_id)
        else:
            options = TFOptions()
    elif at == AnalysisType.REGULON:
        options = RegulonOptions(mode="build")
    else:
        raise _ToolError(f"Unknown analysis type: {analysis_type}")

    return AnalysisRunSpec(
        dataset_id=dataset_id,
        analysis_type=at,
        name=name,
        mapping=mapping,
        model=model,
        options=options,
    )


# ---------------------------------------------------------------------------
# Dataset capability inspection
# ---------------------------------------------------------------------------


def _inspect_dataset(session: Session, dataset_id: str, project_id: str) -> dict[str, Any]:
    """Return a human-friendly DatasetCapabilityReport.

    Uses the ScientificState to produce natural-language descriptions of what
    the dataset contains and what can be done with it — not implementation details.
    The agent should call this FIRST before attempting any analysis.
    """
    dataset = _resolve_dataset(session, dataset_id, project_id)
    profile = _profile_for(session, dataset)
    sci = profile.get("_scientific_state", {})
    h5ad_path = _resolve_h5ad_path_from_dataset(dataset)

    # --- H5AD file status ---
    h5ad_status = "accessible"
    h5ad_errors: list[str] = []
    if not h5ad_path or not Path(h5ad_path).is_file():
        h5ad_status = "not_found"
        h5ad_errors.append(
            f"H5AD file not accessible. Use the dataset ID ({dataset_id}) for queries "
            f"that read from the registered analysis H5AD."
        )

    # --- Build the human-friendly report ---
    report: dict[str, Any] = {
        "dataset_id": dataset_id,
        "dataset_name": dataset.name,
        "organism": dataset.organism,
        "assay": dataset.assay,
        "summary": sci.get("human_description", f"{dataset.n_obs or '?'} cells"),
        "n_cells": sci.get("n_cells", 0) or dataset.n_obs or 0,
        "n_genes": sci.get("n_genes", 0) or dataset.n_vars or 0,
        "h5ad_status": h5ad_status,
        "h5ad_errors": h5ad_errors if h5ad_errors else None,
        # Cell identities — use the scientific state's effective column
        "cell_identities": {
            "column": sci.get("effective_celltype_column"),
            "label": sci.get("effective_celltype_label", "cell type"),
            "n_populations": len(sci.get("cell_type_values", [])),
            "examples": (sci.get("cell_type_values", []) or [])[:20],
            "note": (
                f"Uses the '{sci.get('effective_celltype_column')}' column as the effective cell identity. "
                if sci.get("effective_celltype_column") else ""
            ),
        },
        # What's available for analysis
        "data_available": {
            "raw_counts": sci.get("has_raw_counts", False),
            "raw_count_sources": sci.get("count_sources", []),
            "normalized_expression": sci.get("has_normalized", False),
            "sample_metadata": bool(sci.get("effective_sample_column")),
            "sample_column": sci.get("effective_sample_column"),
            "condition_column": sci.get("effective_condition_column"),
        },
        # What you CAN'T do
        "limitations": sci.get("limitations", []),
        # What you CAN do (in priority order)
        "recommended_workflows": sci.get("recommended_workflows", []),
        # Quick-reference for the agent
        "effective_columns": {
            "cell_type": sci.get("effective_celltype_column"),
            "sample": sci.get("effective_sample_column"),
            "condition": sci.get("effective_condition_column"),
        },
        "completed_analyses": _list_completed_analyses(session, dataset_id, project_id),
    }

    # Add a natural-language suggestion
    limitations = sci.get("limitations", [])
    recommended = sci.get("recommended_workflows", [])
    if limitations:
        limit_msgs = [l["message"] for l in limitations]
        report["suggestion"] = ". ".join(limit_msgs)
        if recommended:
            first_rec = recommended[0]
            report["suggestion"] += f" We can still {first_rec['description'].lower()}"
    elif recommended:
        first_rec = recommended[0]
        report["suggestion"] = first_rec["description"]

    return report


# ---------------------------------------------------------------------------
# Dataset query tools
# ---------------------------------------------------------------------------


def _list_cell_types(session: Session, dataset_id: str, project_id: str) -> dict[str, Any]:
    """Return cell types, counts, and percentages from the analysis profile."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    profile = _profile_for(session, dataset)
    _, cell_type_key, _ = _auto_detect(profile)

    cell_type_field = next(
        (f for f in profile.get("obs_fields", []) if f["name"] == cell_type_key), None
    )
    if not cell_type_field:
        obs_names = sorted(f["name"] for f in profile.get("obs_fields", []))
        return {
            "error": "No cell-type column detected in this dataset",
            "reason": "annotation_missing",
            "cell_types": [],
            "available_annotations": obs_names,
            "cell_type_key_attempted": cell_type_key,
            "suggestion": f"Use one of the available_annotations as the cell_type_key for other queries, or run a processing pipeline to add cell-type annotations.",
        }

    # Count cells per type from the values list (first 100) and unique_count
    total_cells = profile.get("n_obs", 0)
    cell_types = cell_type_field.get("values", [])

    # Try to get counts from h5ad if available
    counts = {}
    h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
    if h5ad_path and Path(h5ad_path).is_file():
        try:
            from flybase_analysis_sdk.profiling import read_obs_frame

            obs = read_obs_frame(h5ad_path, [cell_type_key])
            value_counts = obs[cell_type_key].value_counts()
            counts = {str(k): int(v) for k, v in value_counts.items()}
        except Exception as exc:
            logger.warning("Could not read cell type counts from h5ad: %s", exc)

    result = []
    for ct in cell_types:
        count = counts.get(ct, 0)
        result.append(
            {
                "cell_type": ct,
                "cell_count": count,
                "percentage": round(count / max(total_cells, 1) * 100, 1),
            }
        )

    if not result and cell_type_field.get("unique_count"):
        result.append(
            {
                "cell_type": "(multiple)",
                "cell_count": total_cells,
                "percentage": 100.0,
                "unique_types": cell_type_field["unique_count"],
                "note": "Too many cell types to list; use marker_genes or subset queries",
            }
        )

    return {"cell_types": result, "total_cells": total_cells, "cell_type_key": cell_type_key}


def _dataset_quality_audit(session: Session, dataset_id: str, project_id: str) -> dict[str, Any]:
    """Audit data readiness before interpretation or statistical testing."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    profile = _profile_for(session, dataset)
    sci = profile.get("_scientific_state", {})
    h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
    observations: dict[str, Any] = {
        "n_cells": sci.get("n_cells", dataset.n_obs or 0),
        "n_genes": sci.get("n_genes", dataset.n_vars or 0),
        "cell_type_column": sci.get("effective_celltype_column"),
        "sample_column": sci.get("effective_sample_column"),
        "condition_column": sci.get("effective_condition_column"),
        "count_sources": profile.get("valid_count_sources", []),
        "annotation_columns": [field.get("name") for field in profile.get("obs_fields", []) if field.get("name")],
        "h5ad_accessible": bool(h5ad_path and Path(h5ad_path).is_file()),
    }
    warnings: list[dict[str, str]] = []
    recommendations: list[str] = []
    if not observations["h5ad_accessible"]:
        warnings.append({"severity": "high", "code": "matrix_missing", "message": "The registered H5AD is not accessible; matrix-backed queries and plots cannot run."})
    if not observations["sample_column"]:
        warnings.append({"severity": "high", "code": "replicate_missing", "message": "No sample/donor column was detected; inferential comparisons cannot be made reliably."})
        recommendations.append("Add sample or donor metadata before condition-level differential analysis.")
    if not observations["cell_type_column"]:
        warnings.append({"severity": "medium", "code": "annotation_missing", "message": "No confident cell-type annotation column was detected."})
        recommendations.append("Run clustering and marker/reference-based annotation before cell-type comparisons.")
    if not observations["count_sources"]:
        warnings.append({"severity": "medium", "code": "counts_missing", "message": "Raw counts were not identified; count-based DE and some QC methods may be unavailable."})
    if observations["n_cells"] and observations["n_cells"] < 500:
        warnings.append({"severity": "medium", "code": "small_dataset", "message": "The dataset is small; cluster-level and rare-population estimates may be unstable."})
    if not warnings:
        recommendations.append("Dataset passes the basic readiness audit; proceed with a method-specific preflight.")
    return {
        "status": "ready" if not any(item["severity"] == "high" for item in warnings) else "needs_attention",
        "dataset_id": dataset_id,
        "observations": observations,
        "warnings": warnings,
        "recommendations": recommendations,
        "method_note": "This is a readiness audit, not a substitute for method-specific QC or statistical validation.",
    }


def _marker_genes(
    session: Session,
    dataset_id: str,
    cell_type: str,
    top_n: int = 10,
    project_id: str = "",
) -> dict[str, Any]:
    """Return top marker genes for a cell type from the dataset's marker file or h5ad."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    top_n = min(max(int(top_n), 1), 50)

    # Check if a marker file is registered via sidecar
    sidecar = dataset.sidecar_artifact_id
    sidecar_path = _resolve_registered_path(sidecar) if sidecar else None
    if sidecar_path and sidecar_path.is_dir():
        marker_path = sidecar_path / "markers.tsv"
        if marker_path.is_file():
            try:
                import pandas as pd

                markers = pd.read_csv(marker_path, sep="\t")
                ct_col = next(
                    (c for c in ["cell_type", "cluster", "group"] if c in markers.columns), None
                )
                if ct_col:
                    requested_cell_type = str(cell_type)
                    marker_groups = sorted(markers[ct_col].dropna().astype(str).unique().tolist())
                    resolved_cell_type, confidence = _best_match(cell_type, marker_groups)
                    if resolved_cell_type:
                        cell_type = resolved_cell_type
                    ct_markers = markers[markers[ct_col].astype(str) == str(cell_type)]
                    gene_col = next(
                        (c for c in ["gene", "feature", "symbol"] if c in markers.columns),
                        markers.columns[0],
                    )
                    score_col = next(
                        (
                            c
                            for c in [
                                "logfoldchanges",
                                "log2fc",
                                "scores",
                                "avg_log2FC",
                                "pvals_adj",
                            ]
                            if c in markers.columns
                        ),
                        None,
                    )
                    rows = ct_markers.head(top_n)
                    result = {
                        "cell_type": cell_type,
                        "markers": [
                            {
                                "gene": str(row[gene_col]),
                                **(
                                    {"score": float(row[score_col])}
                                    if score_col and score_col in rows.columns
                                    else {}
                                ),
                            }
                            for _, row in rows.iterrows()
                        ],
                        "source": "markers.tsv (sidecar)",
                    }
                    if resolved_cell_type and resolved_cell_type != requested_cell_type:
                        result["resolution_note"] = f"Matched the requested cell type using {confidence:.0%} similarity."
                    return result
            except Exception as exc:
                logger.warning("Could not read markers from sidecar: %s", exc)

    # Fallback: compute simple top-N from h5ad using sparse operations
    h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
    if h5ad_path and Path(h5ad_path).is_file():
        try:
            import numpy as np
            import scanpy as sc

            adata = sc.read(h5ad_path, backed="r")
            _, cell_type_key, _ = _auto_detect(_profile_for(session, dataset))
            if cell_type_key not in adata.obs:
                available_cols = sorted(adata.obs.columns.tolist())
                return {
                    "error": f"cell-type key {cell_type_key!r} not found in obs columns",
                    "reason": "cell_type_key_not_found",
                    "cell_type": cell_type,
                    "available_annotations": available_cols,
                    "suggestion": f"Use one of the available annotation columns as the cell_type_key, or use 'list_cell_types' to explore.",
                }

            all_cts = sorted(adata.obs[cell_type_key].astype(str).unique().tolist())
            requested_cell_type = str(cell_type)
            resolved_cell_type, confidence = _best_match(requested_cell_type, all_cts)
            if resolved_cell_type:
                cell_type = resolved_cell_type
            mask = adata.obs[cell_type_key].astype(str).values == str(cell_type)
            if not mask.any():
                return {
                    "error": f"cell type {cell_type!r} not found",
                    "reason": "cell_type_not_found",
                    "cell_type": cell_type,
                    "closest_matches": _fuzzy_match(cell_type, all_cts),
                    "available_cell_types": all_cts[:50],
                    "cell_type_key": cell_type_key,
                    "suggestion": "Retry marker_genes with one of the closest_matches above.",
                }

            # Use chunked sparse access to avoid loading full dense matrix
            n_vars = adata.n_vars
            chunk_size = 2000
            ct_sums = np.zeros(n_vars)
            ct_counts = np.zeros(n_vars)
            other_sums = np.zeros(n_vars)
            other_counts = np.zeros(n_vars)
            ct_mask_idx = np.where(mask)[0]
            other_mask_idx = np.where(~mask)[0]

            for start in range(0, n_vars, chunk_size):
                end = min(start + chunk_size, n_vars)
                ct_chunk = np.asarray(adata[ct_mask_idx, start:end].X.sum(axis=0)).ravel()
                other_chunk = np.asarray(adata[other_mask_idx, start:end].X.sum(axis=0)).ravel()
                ct_sums[start:end] = ct_chunk
                other_sums[start:end] = other_chunk
                ct_counts[start:end] = len(ct_mask_idx)
                other_counts[start:end] = len(other_mask_idx)

            ct_mean = ct_sums / np.maximum(ct_counts, 1)
            other_mean = other_sums / np.maximum(other_counts, 1)
            log2fc = np.log2(np.maximum(ct_mean, 1e-6) / np.maximum(other_mean, 1e-6))
            top_idx = np.argsort(log2fc)[-top_n:][::-1]
            return {
                "cell_type": cell_type,
                "markers": [
                    {"gene": str(adata.var_names[i]), "log2fc": round(float(log2fc[i]), 3)}
                    for i in top_idx
                ],
                "source": "h5ad (mean expression fold-change, sparse)",
                **(
                    {"resolution_note": f"Matched {requested_cell_type!r} to {cell_type!r} ({confidence:.0%} similarity)."}
                    if cell_type != requested_cell_type
                    else {}
                ),
            }
        except Exception as exc:
            logger.warning("Could not compute markers from h5ad: %s", exc)

    # Try to list available cell types even in the final fallback
    available_cts: list[str] = []
    try:
        h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
        if h5ad_path and Path(h5ad_path).is_file():
            import scanpy as sc
            adata = sc.read(h5ad_path, backed="r")
            _, ct_key, _ = _auto_detect(_profile_for(session, dataset))
            if ct_key in adata.obs:
                available_cts = sorted(adata.obs[ct_key].astype(str).unique().tolist())
    except Exception:
        pass
    return {
        "error": "No marker data available for this dataset",
        "reason": "marker_table_missing",
        "cell_type": cell_type,
        "closest_matches": _fuzzy_match(cell_type, available_cts) if available_cts else [],
        "available_cell_types": available_cts[:50] if available_cts else [],
        "suggestion": "Use 'list_cell_types' to see all cell types in this dataset, then retry marker_genes with an exact name.",
    }


def _gene_expression(
    session: Session,
    dataset_id: str,
    gene: str,
    group_by: str = "",
    project_id: str = "",
) -> dict[str, Any]:
    """Return expression statistics for a gene, optionally grouped."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
    if not h5ad_path or not Path(h5ad_path).is_file():
        return {"error": "No H5AD available for expression queries"}

    try:
        import numpy as np
        import scanpy as sc

        adata = sc.read(h5ad_path, backed="r")
        gene_names = [str(g) for g in adata.var_names]
        requested_gene = str(gene)
        if gene not in gene_names:
            # Try case-insensitive
            lower_map = {g.lower(): g for g in gene_names if isinstance(g, str)}
            if gene.lower() in lower_map:
                gene = lower_map[gene.lower()]
            else:
                resolved_gene, confidence = _best_match(gene, gene_names, threshold=0.82)
                if resolved_gene:
                    gene = resolved_gene
                else:
                    return {
                        "error": f"Gene {gene!r} not found",
                        "reason": "gene_not_found",
                        "suggestions": _fuzzy_match(gene, gene_names),
                        "available_examples": gene_names[:20],
                        "suggestion": f"Retry gene_expression with one of the suggested genes above, or use 'list_cell_types' / 'marker_genes' to find relevant genes.",
                    }
        profile = _profile_for(session, dataset)
        _sample_key, default_cell_type_key, _count_source = _auto_detect(profile)
        group_column, group_note = (
            _resolve_obs_column(profile, group_by, default_cell_type_key) if group_by else (None, None)
        )
        if group_by and not group_column:
            return {
                "error": group_note or f"Grouping column {group_by!r} was not found",
                "reason": "group_by_not_found",
                "available_annotations": [field.get("name") for field in profile.get("obs_fields", [])],
                "suggestions": _fuzzy_match(group_by, [field.get("name") for field in profile.get("obs_fields", [])]),
            }

        gene_idx = gene_names.index(gene)
        # Single-column access is memory-safe even in backed mode
        col = adata[:, gene_idx].X
        try:
            expr = np.asarray(col.toarray()).ravel()
        except AttributeError:
            expr = np.asarray(col).ravel()

        result: dict[str, Any] = {
            "gene": gene,
            "mean_expression": round(float(np.mean(expr)), 4),
            "median_expression": round(float(np.median(expr)), 4),
            "pct_expressing": round(float((expr > 0).mean()) * 100, 1),
            "max_expression": round(float(np.max(expr)), 4),
        }
        if gene != requested_gene:
            result["resolution_note"] = f"Matched {requested_gene!r} to dataset gene {gene!r}."

        if group_column and group_column in adata.obs:
            groups = adata.obs[group_column].astype(str)
            unique = sorted(groups.unique())
            by_group = []
            for grp in unique:
                mask = groups == grp
                grp_expr = expr[mask]
                by_group.append(
                    {
                        "group": grp,
                        "mean": round(float(np.mean(grp_expr)), 4),
                        "pct": round(float((grp_expr > 0).mean()) * 100, 1),
                    }
                )
            result["by_group"] = by_group
            result["group_by"] = group_column
            if group_note:
                result["grouping_note"] = group_note

        return result
    except Exception as exc:
        logger.warning("Gene expression query failed: %s", exc)
        return {"error": f"Could not query gene expression: {exc}", "reason": "internal_error"}


def _coexpression(
    session: Session, dataset_id: str, genes: list[str], project_id: str = ""
) -> dict[str, Any]:
    """Return Pearson correlation between genes across cells."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
    if not h5ad_path or not Path(h5ad_path).is_file():
        return {"error": "No H5AD available for coexpression queries"}

    gene_list = [str(g).strip() for g in genes if str(g).strip()]
    if len(gene_list) < 2:
        return {"error": "At least two genes are required for coexpression", "reason": "too_few_genes"}

    try:
        import numpy as np
        import scanpy as sc

        adata = sc.read(h5ad_path, backed="r")
        gene_names = [str(g) for g in adata.var_names]

        indices = []
        for g in gene_list:
            if g in gene_names:
                indices.append(gene_names.index(g))
            else:
                lower_map = {gn.lower(): gn for gn in gene_names if isinstance(gn, str)}
                if g.lower() in lower_map:
                    indices.append(gene_names.index(lower_map[g.lower()]))

        if len(indices) < 2:
            found_genes = [gene_list[i] for i in range(len(gene_list)) if gene_list[i].lower() in (gn.lower() for gn in gene_names) or gene_list[i] in gene_names]
            missing_genes = [g for g in gene_list if g not in found_genes]
            return {
                "error": f"Fewer than two genes found in the dataset (found: {len(found_genes)}, needed: 2+)",
                "reason": "insufficient_genes_found",
                "found_genes": found_genes,
                "missing_genes": missing_genes,
                "suggestions": _fuzzy_match(gene_list[0], gene_names) if missing_genes else [],
                "available_examples": gene_names[:20],
                "suggestion": "Retry with genes from the 'suggestions' or 'available_examples' lists.",
            }

        # Sample for performance
        n_cells = adata.n_obs
        sample_n = min(n_cells, 5000)
        if n_cells > sample_n:
            rng = np.random.default_rng(42)
            cell_idx = rng.choice(n_cells, sample_n, replace=False)
        else:
            cell_idx = np.arange(n_cells)

        expr = np.asarray(adata[cell_idx, indices].X.toarray() if hasattr(adata[:, indices].X, "toarray") else adata[cell_idx, indices].X)
        # Ensure 2D for corrcoef
        if expr.ndim == 1:
            expr = expr.reshape(-1, 1)
        corr = np.corrcoef(expr.T)

        pairs = []
        for i in range(len(indices)):
            for j in range(i + 1, len(indices)):
                pairs.append(
                    {
                        "gene_a": gene_list[i] if i < len(gene_list) else str(adata.var_names[indices[i]]),
                        "gene_b": gene_list[j] if j < len(gene_list) else str(adata.var_names[indices[j]]),
                        "pearson_r": round(float(corr[i, j]), 4),
                    }
                )

        pairs.sort(key=lambda x: abs(x["pearson_r"]), reverse=True)
        return {"pairs": pairs[:20]}
    except Exception as exc:
        logger.warning("Coexpression query failed: %s", exc)
        return {"error": f"Could not compute coexpression: {exc}", "reason": "internal_error"}


def _similar_expression(
    session: Session, dataset_id: str, gene: str, project_id: str = ""
) -> dict[str, Any]:
    """Find genes with similar expression patterns to the given gene."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
    if not h5ad_path or not Path(h5ad_path).is_file():
        return {"error": "No H5AD available"}

    try:
        import numpy as np
        import scanpy as sc

        adata = sc.read(h5ad_path, backed="r")
        gene_names = [str(g) for g in adata.var_names]
        if gene not in gene_names:
            lower_map = {g.lower(): g for g in gene_names if isinstance(g, str)}
            if gene.lower() in lower_map:
                gene = lower_map[gene.lower()]
            else:
                return {
                    "error": f"Gene {gene!r} not found",
                    "reason": "gene_not_found",
                    "suggestions": _fuzzy_match(gene, gene_names),
                    "available_examples": gene_names[:20],
                    "suggestion": "Retry similar_expression with one of the suggested genes above.",
                }

        gene_idx = gene_names.index(gene)
        n_cells = adata.n_obs
        sample_n = min(n_cells, 5000)
        if n_cells > sample_n:
            rng = np.random.default_rng(42)
            cell_idx = rng.choice(n_cells, sample_n, replace=False)
        else:
            cell_idx = np.arange(n_cells)

        target = np.asarray(adata[cell_idx, gene_idx].X.toarray().ravel() if hasattr(adata.X, "toarray") else adata[cell_idx, gene_idx].X).ravel()

        # Build candidate gene list (every k-th gene for speed on large datasets)
        n_genes = adata.n_vars
        if n_genes > 2000:
            step = max(1, n_genes // 2000)
            candidate_idx = [i for i in range(0, n_genes, step) if i != gene_idx]
        else:
            candidate_idx = [i for i in range(n_genes) if i != gene_idx]

        # Read candidate columns in chunks to avoid OOM
        chunk_size = 200
        correlations = []
        for chunk_start in range(0, len(candidate_idx), chunk_size):
            chunk_end = min(chunk_start + chunk_size, len(candidate_idx))
            chunk_indices = [candidate_idx[j] for j in range(chunk_start, chunk_end)]
            chunk_data = np.asarray(adata[cell_idx, chunk_indices].X.toarray() if hasattr(adata.X, "toarray") else adata[cell_idx, chunk_indices].X)
            if chunk_data.ndim == 1:
                chunk_data = chunk_data.reshape(-1, 1)
            for j in range(chunk_data.shape[1]):
                i = chunk_indices[j]
                other = chunk_data[:, j]
                r = np.corrcoef(target, other)[0, 1]
                if not np.isnan(r):
                    correlations.append((str(adata.var_names[i]), float(r)))

        correlations.sort(key=lambda x: abs(x[1]), reverse=True)
        return {
            "query_gene": gene,
            "similar_genes": [
                {"gene": g, "pearson_r": round(r, 4)} for g, r in correlations[:20]
            ],
        }
    except Exception as exc:
        logger.warning("Similar expression query failed: %s", exc)
        return {"error": f"Could not find similar genes: {exc}", "reason": "internal_error"}


def _pathway_activity(
    session: Session,
    dataset_id: str,
    pathway: str,
    project_id: str = "",
    resource_id: str = "",
) -> dict[str, Any]:
    """Compute an expression-based module score for a registered gene set."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
    if not h5ad_path or not Path(h5ad_path).is_file():
        return {"status": "not_available", "error": "The registered H5AD is not accessible."}
    from .scientific_resources import load_gene_sets

    gene_sets, resource = load_gene_sets(session, dataset, project_id, resource_id=resource_id)
    if not gene_sets:
        return {"status": "resource_required", "pathway": pathway, "resource": resource, "required_resource_kind": "gene_sets"}
    pathway_name, confidence = _best_match(pathway, list(gene_sets), threshold=0.65)
    if not pathway_name:
        return {"status": "not_found", "pathway": pathway, "closest_matches": _fuzzy_match(pathway, list(gene_sets)), "resource": resource}
    try:
        import numpy as np
        import scanpy as sc

        adata = sc.read(h5ad_path, backed="r")
        gene_index = {str(name).casefold(): index for index, name in enumerate(adata.var_names)}
        requested = sorted(gene_sets[pathway_name])
        found = [gene_index[gene.casefold()] for gene in requested if gene.casefold() in gene_index]
        missing = [gene for gene in requested if gene.casefold() not in gene_index]
        if not found:
            return {"status": "not_found", "pathway": pathway_name, "missing_genes": missing, "resource": resource}
        columns = []
        for gene in found:
            values = adata[:, gene_index[gene.casefold()]].X
            values = np.asarray(values.toarray()).ravel() if hasattr(values, "toarray") else np.asarray(values).ravel()
            columns.append(values.astype(float))
        matrix = np.vstack(columns).T
        score = matrix.mean(axis=1)
        profile = _profile_for(session, dataset)
        _sample_key, default_cell_type, _count_source = _auto_detect(profile)
        group_by, grouping_note = _resolve_obs_column(profile, default_cell_type)
        by_group = []
        if group_by and group_by in adata.obs:
            labels = adata.obs[group_by].astype(str).to_numpy()
            for group in sorted(set(labels)):
                values = score[labels == group]
                by_group.append({"group": group, "cells": int(len(values)), "mean_score": round(float(values.mean()), 5), "pct_above_zero": round(float((values > 0).mean() * 100), 2)})
            by_group.sort(key=lambda row: (-row["mean_score"], row["group"]))
        return {
            "status": "computed",
            "pathway": pathway_name,
            "resolution_note": f"Matched {pathway!r} to {pathway_name!r} ({confidence:.0%} similarity)." if pathway_name != pathway else None,
            "genes_used": found,
            "missing_genes": missing,
            "group_by": group_by,
            "grouping_note": grouping_note,
            "overall_mean_score": round(float(score.mean()), 5),
            "by_group": by_group,
            "resource": resource,
            "method": "mean expression module score across resource-defined genes",
            "limitations": ["This is an expression module score, not causal pathway activation.", "Use donor-aware differential testing or TF/regulon activity for inferential pathway claims."],
        }
    except Exception as exc:
        logger.exception("Pathway module scoring failed")
        return {"status": "failed", "error": f"Could not score pathway: {exc}", "resource": resource}


def _ligand_expression(session: Session, dataset_id: str, project_id: str = "") -> dict[str, Any]:
    """Measure common ligand expression instead of returning an unverified list."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
    ligands = [
        "wg", "hh", "dpp", "egr", "upd1", "upd2", "upd3", "os", "spi", "grk", "vn", "argos",
        "rho", "Notch", "Delta", "Ser", "scw", "gbb", "sax", "tkv", "put", "wit", "tk",
        "EGFR", "tor", "InR", "Pvr", "htl", "btl", "fz", "fz2",
    ]
    if not h5ad_path or not Path(h5ad_path).is_file():
        return {"status": "not_available", "ligands_checked": ligands, "note": "The registered H5AD is not accessible."}
    try:
        import numpy as np
        import scanpy as sc

        adata = sc.read(h5ad_path, backed="r")
        gene_names = [str(name) for name in adata.var_names]
        lower_map = {name.lower(): name for name in gene_names}
        profile = _profile_for(session, dataset)
        _sample_key, default_cell_type, _count_source = _auto_detect(profile)
        group_by, group_note = _resolve_obs_column(profile, default_cell_type)
        groups = adata.obs[group_by].astype(str) if group_by and group_by in adata.obs else None
        found: list[dict[str, Any]] = []
        missing: list[str] = []
        for requested in ligands:
            canonical = lower_map.get(requested.lower())
            if not canonical:
                missing.append(requested)
                continue
            idx = gene_names.index(canonical)
            values = adata[:, idx].X
            values = np.asarray(values.toarray()).ravel() if hasattr(values, "toarray") else np.asarray(values).ravel()
            item: dict[str, Any] = {
                "gene": canonical,
                "mean_expression": round(float(values.mean()), 4),
                "pct_expressing": round(float((values > 0).mean() * 100), 1),
            }
            if groups is not None:
                by_group = []
                for group in sorted(groups.unique()):
                    mask = groups == group
                    group_values = values[mask.to_numpy()]
                    by_group.append({"group": group, "mean": round(float(group_values.mean()), 4), "pct": round(float((group_values > 0).mean() * 100), 1)})
                item["by_group"] = sorted(by_group, key=lambda row: (-row["mean"], -row["pct"]))[:8]
            found.append(item)
        found.sort(key=lambda row: (-row["pct_expressing"], -row["mean_expression"], row["gene"]))
        return {
            "status": "computed",
            "group_by": group_by,
            "grouping_note": group_note,
            "ligands": found,
            "missing_from_dataset": missing,
            "note": "These are expression measurements, not proof of secretion or signaling. Pair with receptor expression and spatial/experimental evidence.",
        }
    except Exception as exc:
        logger.warning("Ligand expression query failed: %s", exc)
        return {"status": "failed", "error": f"Could not measure ligand expression: {exc}", "ligands_checked": ligands}


def _tf_expression(session: Session, dataset_id: str, project_id: str = "") -> dict[str, Any]:
    """Measure TF expression for TFs present in the registered network resource."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
    if not h5ad_path or not Path(h5ad_path).is_file():
        return {"status": "not_available", "error": "The registered H5AD is not accessible."}
    from sqlmodel import select
    from ..models.db_models import AnalysisResource

    resources = session.exec(select(AnalysisResource).where(
        AnalysisResource.kind == "tf_network",
        AnalysisResource.status == "available",
        (AnalysisResource.project_id == None) | (AnalysisResource.project_id == project_id),  # noqa: E711
    ).order_by(AnalysisResource.created_at.desc())).all()
    if not resources:
        return {"status": "resource_required", "required_resource_kind": "tf_network", "message": "Register an organism-matched TF network before querying TF expression."}
    from .scientific_resources import organism_matches

    resource = next((row for row in resources if organism_matches(row.organism, dataset.organism)), resources[0])
    try:
        import pandas as pd
        import scanpy as sc

        edges = pd.read_csv(resource.path, sep=None, engine="python")
        source_col = next((column for column in ("source", "tf", "regulator") if column in edges.columns), None)
        if not source_col:
            return {"status": "failed", "error": "Registered TF resource has no source/tf/regulator column.", "resource": resource.name}
        tf_genes = list(dict.fromkeys(str(value).strip() for value in edges[source_col].dropna().tolist() if str(value).strip()))[:250]
        adata = sc.read(h5ad_path, backed="r")
        gene_index = {str(name).casefold(): index for index, name in enumerate(adata.var_names)}
        profile = _profile_for(session, dataset)
        _sample_key, default_cell_type, _count_source = _auto_detect(profile)
        group_by, grouping_note = _resolve_obs_column(profile, default_cell_type)
        labels = adata.obs[group_by].astype(str).to_numpy() if group_by and group_by in adata.obs else None
        rows = []
        for tf in tf_genes:
            idx = gene_index.get(tf.casefold())
            if idx is None:
                continue
            values = adata[:, idx].X
            values = values.toarray().ravel() if hasattr(values, "toarray") else values
            values = values.astype(float)
            row: dict[str, Any] = {"tf": str(adata.var_names[idx]), "mean_expression": round(float(values.mean()), 5), "pct_expressing": round(float((values > 0).mean() * 100), 2)}
            if labels is not None:
                row["top_groups"] = sorted(
                    [{"group": group, "mean": round(float(values[labels == group].mean()), 5), "pct": round(float((values[labels == group] > 0).mean() * 100), 2)} for group in sorted(set(labels))],
                    key=lambda item: (-item["mean"], -item["pct"], item["group"]),
                )[:5]
            rows.append(row)
        rows.sort(key=lambda row: (-row["pct_expressing"], -row["mean_expression"], row["tf"]))
        return {"status": "computed", "group_by": group_by, "grouping_note": grouping_note, "tfs": rows[:100], "resource": {"name": resource.name, "version": resource.version, "sha256": resource.sha256, "analysis_resource_id": resource.analysis_resource_id}, "note": "TF expression is not TF activity; use run_tf_activity for network-based activity inference."}
    except Exception as exc:
        logger.exception("TF expression query failed")
        return {"status": "failed", "error": f"Could not measure TF expression: {exc}"}


def _regulon_lookup(session: Session, dataset_id: str, regulon: str, project_id: str = "") -> dict[str, Any]:
    """Read a computed regulon result instead of returning an unverified label."""
    _resolve_dataset(session, dataset_id, project_id)
    result = _analysis_results(session, dataset_id, search=regulon, limit=100, project_id=project_id)
    if result.get("status") == "not_found":
        return {"status": "not_available", "regulon": regulon, "message": "No completed analysis result is available for this dataset."}
    if result.get("analysis_type") != "regulon":
        return {"status": "not_available", "regulon": regulon, "message": "The latest matching analysis is not a regulon analysis.", "latest_analysis": result.get("analysis_type")}
    return {
        "status": "computed" if result.get("status") == "succeeded" else result.get("status"),
        "regulon": regulon,
        "analysis_run_id": result.get("analysis_run_id"),
        "summary": result.get("summary", {}),
        "results": result.get("results", []),
        "columns": result.get("columns", []),
        "note": "Regulon activity comes from the registered analysis run; inspect its manifest for resource and engine versions.",
    }


def _list_completed_analyses(session: Session, dataset_id: str, project_id: str) -> list[dict[str, Any]]:
    """List completed analysis runs for a dataset."""
    from sqlmodel import select

    from ..models.db_models import AnalysisRun

    rows = session.exec(
        select(AnalysisRun).where(
            AnalysisRun.dataset_id == dataset_id,
            AnalysisRun.project_id == project_id,
            AnalysisRun.status == "succeeded",
        )
    ).all()
    return [
        {
            "analysis_run_id": row.analysis_run_id,
            "analysis_type": row.analysis_type,
            "name": row.name,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows[:10]
    ]


def _analysis_results(
    session: Session,
    dataset_id: str,
    analysis_run_id: str = "",
    search: str = "",
    limit: int = 50,
    project_id: str = "",
) -> dict[str, Any]:
    """Read completed analysis rows so the co-scientist can interpret its own jobs."""
    from sqlmodel import select

    from ..models.db_models import AnalysisRun

    dataset = _resolve_dataset(session, dataset_id, project_id)
    if analysis_run_id:
        run = session.get(AnalysisRun, analysis_run_id)
        if not run or run.dataset_id != dataset.dataset_id or run.project_id != project_id:
            return {"status": "not_found", "error": "analysis run not found for this dataset"}
    else:
        run = session.exec(
            select(AnalysisRun).where(
                AnalysisRun.dataset_id == dataset_id,
                AnalysisRun.project_id == project_id,
            ).order_by(AnalysisRun.created_at.desc())
        ).first()
    if not run:
        return {"status": "not_found", "message": "No analysis runs exist for this dataset."}
    from .analysis_service import result_rows

    payload = result_rows(session, run, search=search, limit=min(max(int(limit), 1), 250))
    return {
        "status": run.status,
        "analysis_run_id": run.analysis_run_id,
        "analysis_type": run.analysis_type,
        "name": run.name,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "summary": run.result_summary,
        "results": payload.get("rows", []),
        "columns": payload.get("columns", []),
        "total": payload.get("total", 0),
        "search": search,
        "interpretation_note": "Rows are stored analysis output. Interpret effect sizes and adjusted p-values with the run specification and replication diagnostics.",
    }


# ---------------------------------------------------------------------------
# Analysis execution tools
# ---------------------------------------------------------------------------


def _run_differential_expression(
    session: Session,
    dataset_id: str,
    cell_types: list[str] | None = None,
    group_by: str = "",
    reference_group: str = "",
    comparison_groups: list[str] | None = None,
    project_id: str = "",
    user_id: str = "",
) -> dict[str, Any]:
    """Create and execute a differential expression analysis run."""
    return _run_analysis(
        session, dataset_id, "deg",
        cell_types=cell_types, group_by=group_by,
        reference_group=reference_group, comparison_groups=comparison_groups,
        project_id=project_id, user_id=user_id,
    )


def _run_cell_type_proportion(
    session: Session,
    dataset_id: str,
    group_by: str = "",
    reference_group: str = "",
    comparison_groups: list[str] | None = None,
    project_id: str = "",
    user_id: str = "",
) -> dict[str, Any]:
    """Create and execute a cell type proportion analysis run."""
    return _run_analysis(
        session, dataset_id, "cell_type_proportion",
        group_by=group_by,
        reference_group=reference_group, comparison_groups=comparison_groups,
        project_id=project_id, user_id=user_id,
    )


def _run_tf_activity(
    session: Session,
    dataset_id: str,
    cell_types: list[str] | None = None,
    group_by: str = "",
    reference_group: str = "",
    comparison_groups: list[str] | None = None,
    project_id: str = "",
    user_id: str = "",
) -> dict[str, Any]:
    """Create and execute a TF activity analysis run."""
    return _run_analysis(
        session, dataset_id, "tf_activity",
        cell_types=cell_types, group_by=group_by,
        reference_group=reference_group, comparison_groups=comparison_groups,
        project_id=project_id, user_id=user_id,
    )


def _run_regulon_analysis(
    session: Session,
    dataset_id: str,
    cell_types: list[str] | None = None,
    group_by: str = "",
    reference_group: str = "",
    comparison_groups: list[str] | None = None,
    mode: str = "build",
    project_id: str = "",
    user_id: str = "",
) -> dict[str, Any]:
    """Create and execute a regulon analysis run."""
    return _run_analysis(
        session, dataset_id, "regulon",
        cell_types=cell_types, group_by=group_by,
        reference_group=reference_group, comparison_groups=comparison_groups,
        project_id=project_id, user_id=user_id,
    )


def _run_analysis(
    session: Session,
    dataset_id: str,
    analysis_type: str,
    *,
    cell_types: list[str] | None = None,
    group_by: str = "",
    reference_group: str = "",
    comparison_groups: list[str] | None = None,
    project_id: str = "",
    user_id: str = "",
) -> dict[str, Any]:
    """Shared logic for all analysis execution tools."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    profile = _profile_for(session, dataset)

    if not group_by:
        # Try to auto-detect a useful group_by from the profile
        group_by = _default_group_by(profile)
    resolved_group_by, group_note = _resolve_obs_column(profile, group_by)
    if not resolved_group_by:
        return {
            "status": "preflight_failed",
            "analysis_type": analysis_type,
            "dataset_id": dataset_id,
            "errors": [{"code": "group_by_not_found", "message": group_note or f"Column {group_by!r} was not found", "field": "group_by"}],
            "available_annotations": [field.get("name") for field in profile.get("obs_fields", [])],
            "suggestions": _fuzzy_match(group_by, [field.get("name") for field in profile.get("obs_fields", [])]),
        }
    group_by = resolved_group_by

    from .analysis_service import preflight as _run_preflight
    from .analysis_service import create_run as _run_create

    try:

        spec = _build_spec(
            session,
            dataset_id,
            analysis_type,
            profile,
            group_by=group_by,
            reference_group=reference_group or None,
            comparison_groups=comparison_groups,
            cell_types=cell_types,
        )

        # Run preflight first to catch errors before creating the run
        report = _run_preflight(session, spec, project_id)
        preflight_errors = [
            {"code": e.code, "message": e.message, "field": e.field}
            for e in report.errors
        ]
        preflight_warnings = [
            {"code": w.code, "message": w.message, "field": w.field}
            for w in report.warnings
        ]

        if not report.valid:
            return {
                "status": "preflight_failed",
                "analysis_type": analysis_type,
                "dataset_id": dataset_id,
                "errors": preflight_errors,
                "warnings": preflight_warnings,
                "summary": report.summary,
                "help": "The analysis specification is invalid. Check the errors and adjust parameters.",
            }

        run = _run_create(
            session,
            spec=spec,
            project_id=project_id,
            user_id=user_id,
            run=True,
        )

        return {
            "status": "submitted",
            "analysis_run_id": run.analysis_run_id,
            "analysis_type": analysis_type,
            "name": run.name,
            "dataset_id": dataset_id,
            "preflight": {
                "valid": True,
                "warnings": preflight_warnings,
                "summary": report.summary,
            },
            "cell_types_analyzed": cell_types or profile.get("cell_type_values", [])[:20],
            "group_by": group_by,
            "grouping_note": group_note,
            "reference": reference_group,
            "comparison": comparison_groups,
            "next": f"Check run status at /api/analysis/runs/{run.analysis_run_id}",
        }
    except json.JSONDecodeError:
        return {
            "status": "failed",
            "error": "Could not build a valid analysis specification. The dataset may be missing required metadata columns.",
            "help": f"Try 'inspect_dataset' to see available columns, then specify group_by explicitly.",
        }
    except _ToolError as exc:
        return {"status": "failed", "error": str(exc)}
    except ValueError as exc:
        return {
            "status": "preflight_failed",
            "error": str(exc),
            "help": "The analysis preflight check failed. Review the errors and try with different parameters.",
        }
    except Exception as exc:
        logger.exception("Analysis run creation failed")
        return {"status": "failed", "error": f"Unexpected error: {exc}"}


# ---------------------------------------------------------------------------
# Visualization tools (map actions + generated plots)
# ---------------------------------------------------------------------------


def _resolve_h5ad_path(dataset: Dataset) -> str:
    """Return the best available h5ad path for a dataset, resolved to an existing file."""
    path = _resolve_h5ad_path_from_dataset(dataset)
    if not path or not Path(path).is_file():
        raise _ToolError(
            f"No H5AD file available for dataset {dataset.dataset_id}. "
            f"Use 'inspect_dataset' to check dataset capabilities."
        )
    return path


def _plot_gene_expression(
    genes: list[str],
    embedding: str = "umap",
    session: Session | None = None,
    dataset_id: str = "",
    project_id: str = "",
) -> dict[str, Any]:
    """Color the UMAP by gene expression and generate a static plot image."""
    gene = genes[0] if genes else ""
    result: dict[str, Any] = {
        "ui_action": {
            "type": "set_stain",
            "field": gene,
            "title": f"Gene expression: {gene}",
            "body": f"Coloring UMAP by {gene} expression on {embedding} embedding.",
        },
        "status": "requested",
    }

    # Generate static plot if we have dataset context
    if session and dataset_id:
        try:
            dataset = _resolve_dataset(session, dataset_id, project_id)
            h5ad_path = _resolve_h5ad_path(dataset)
            from .assistant_plots import generate_umap_expression

            plot = generate_umap_expression(h5ad_path, gene, embedding="X_" + embedding if not embedding.startswith("X_") else embedding)
            result["image_data"] = plot["image_data"]
            result["plot_type"] = plot["plot_type"]
            result["n_cells"] = plot["n_cells"]
        except Exception as exc:
            result["plot_error"] = str(exc)
            logger.warning("Could not generate UMAP plot: %s", exc)

    return result


def _plot_violin(
    genes: list[str],
    group_by: str = "cell_type",
    dataset_id: str = "",
    session: Session | None = None,
    project_id: str = "",
) -> dict[str, Any]:
    """Generate violin plots of gene expression grouped by a metadata column."""
    result: dict[str, Any] = {"status": "requested"}

    if session and dataset_id:
        try:
            dataset = _resolve_dataset(session, dataset_id, project_id)
            h5ad_path = _resolve_h5ad_path(dataset)
            from .assistant_plots import generate_violin_plot

            plot = generate_violin_plot(h5ad_path, genes, group_by=group_by)
            result["image_data"] = plot["image_data"]
            result["plot_type"] = plot["plot_type"]
            result["genes"] = plot["genes"]
            result["ui_action"] = {
                "type": "show_explanation",
                "title": f"Violin plot: {', '.join(plot['genes'][:3])}",
                "body": f"Violin plot for {len(plot['genes'])} gene(s) across {plot['n_groups']} {group_by} groups.",
            }
        except Exception as exc:
            result["plot_error"] = str(exc)
            logger.warning("Could not generate violin plot: %s", exc)

    return result


def _plot_dotplot(
    genes: list[str],
    group_by: str = "cell_type",
    dataset_id: str = "",
    session: Session | None = None,
    project_id: str = "",
) -> dict[str, Any]:
    """Generate a dot plot of gene expression across groups."""
    result: dict[str, Any] = {"status": "requested"}

    if session and dataset_id:
        try:
            dataset = _resolve_dataset(session, dataset_id, project_id)
            h5ad_path = _resolve_h5ad_path(dataset)
            from .assistant_plots import generate_dotplot

            plot = generate_dotplot(h5ad_path, genes, group_by=group_by)
            result["image_data"] = plot["image_data"]
            result["plot_type"] = plot["plot_type"]
            result["genes"] = plot["genes"]
            result["ui_action"] = {
                "type": "show_explanation",
                "title": f"Dot plot: {len(plot['genes'])} gene(s)",
                "body": f"Dot plot across {plot['n_groups']} {group_by} groups.",
            }
        except Exception as exc:
            result["plot_error"] = str(exc)
            logger.warning("Could not generate dot plot: %s", exc)

    return result


def _plot_heatmap(
    genes: list[str],
    group_by: str = "cell_type",
    dataset_id: str = "",
    session: Session | None = None,
    project_id: str = "",
) -> dict[str, Any]:
    """Generate a heatmap of gene expression across groups."""
    result: dict[str, Any] = {"status": "requested"}

    if session and dataset_id:
        try:
            dataset = _resolve_dataset(session, dataset_id, project_id)
            h5ad_path = _resolve_h5ad_path(dataset)
            from .assistant_plots import generate_heatmap

            plot = generate_heatmap(h5ad_path, genes, group_by=group_by)
            result["image_data"] = plot["image_data"]
            result["plot_type"] = plot["plot_type"]
            result["genes"] = plot["genes"]
            result["ui_action"] = {
                "type": "show_explanation",
                "title": f"Heatmap: {len(plot['genes'])} gene(s)",
                "body": f"Heatmap across {plot['n_groups']} {group_by} groups (z-score normalized).",
            }
        except Exception as exc:
            result["plot_error"] = str(exc)
            logger.warning("Could not generate heatmap: %s", exc)

    return result


def _plot_celltype_distribution(
    dataset_id: str = "",
    group_by: str = "",
    session: Session | None = None,
    project_id: str = "",
) -> dict[str, Any]:
    """Generate a bar chart of cell type distribution."""
    result: dict[str, Any] = {
        "ui_action": {
            "type": "set_stain",
            "field": group_by or "cell_type",
            "title": f"Cell distribution by {group_by or 'cell_type'}",
            "body": "Showing cell type categories on the UMAP.",
        },
        "status": "requested",
    }

    if session and dataset_id:
        try:
            dataset = _resolve_dataset(session, dataset_id, project_id)
            h5ad_path = _resolve_h5ad_path(dataset)
            from .assistant_plots import generate_celltype_distribution

            gb = group_by or _auto_detect(_profile_for(session, dataset))[1]
            plot = generate_celltype_distribution(h5ad_path, group_by=gb)
            result["image_data"] = plot["image_data"]
            result["plot_type"] = plot["plot_type"]
            result["n_categories"] = plot["n_categories"]
            result["total_cells"] = plot["total_cells"]
        except Exception as exc:
            result["plot_error"] = str(exc)
            logger.warning("Could not generate distribution plot: %s", exc)

    return result


def _plot_trajectory(dataset_id: str = "") -> dict[str, Any]:
    """Request trajectory visualization."""
    return {
        "note": "Trajectory/pseudotime analysis requires a trajectory to have been computed. "
        "Check available analysis runs for trajectory results.",
        "status": "not_available",
        "suggestion": "Run a processing pipeline with trajectory inference enabled.",
    }


# ---------------------------------------------------------------------------
# Workflow tools
# ---------------------------------------------------------------------------


def _compare_cell_types(
    session: Session,
    dataset_id: str,
    cell_type: str,
    group_by: str = "",
    reference_group: str = "",
    comparison_groups: list[str] | None = None,
    project_id: str = "",
    user_id: str = "",
) -> dict[str, Any]:
    """Run DEG, check resources for TF, and proportion in one orchestrated workflow."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    profile = _profile_for(session, dataset)

    if not group_by:
        group_by = _default_group_by(profile)

    results: dict[str, Any] = {
        "workflow": "compare_cell_types",
        "cell_type": cell_type,
        "dataset_id": dataset_id,
        "group_by": group_by,
        "reference": reference_group,
        "comparison": comparison_groups,
        "steps": {},
    }

    # Step 1: DEG
    deg_result = _run_analysis(
        session, dataset_id, "deg",
        cell_types=[cell_type],
        group_by=group_by,
        reference_group=reference_group,
        comparison_groups=comparison_groups,
        project_id=project_id,
        user_id=user_id,
    )
    results["steps"]["differential_expression"] = deg_result

    # Only continue if DEG didn't fail fatally
    deg_ok = deg_result.get("status") not in {"failed", "error"}

    # Step 2: Cell-type proportion
    if deg_ok:
        prop_result = _run_analysis(
            session, dataset_id, "cell_type_proportion",
            group_by=group_by,
            reference_group=reference_group,
            comparison_groups=comparison_groups,
            project_id=project_id,
            user_id=user_id,
        )
        results["steps"]["cell_type_proportion"] = prop_result
    else:
        results["steps"]["cell_type_proportion"] = {
            "status": "skipped",
            "reason": "DEG preflight failed; skipping proportion to avoid the same error.",
        }

    # Step 3: TF activity if a resource is available
    if deg_ok:
        from sqlmodel import select

        from ..models.db_models import AnalysisResource

        resource = session.exec(
            select(AnalysisResource).where(
                AnalysisResource.kind == "tf_network",
                AnalysisResource.status == "available",
            )
        ).first()
        if resource:
            tf_result = _run_analysis(
                session, dataset_id, "tf_activity",
                cell_types=[cell_type],
                group_by=group_by,
                reference_group=reference_group,
                comparison_groups=comparison_groups,
                project_id=project_id,
                user_id=user_id,
            )
            results["steps"]["tf_activity"] = tf_result
        else:
            results["steps"]["tf_activity"] = {
                "status": "skipped",
                "reason": "No TF network resource registered.",
            }
    else:
        results["steps"]["tf_activity"] = {
            "status": "skipped",
            "reason": "DEG preflight failed; skipping TF activity.",
        }

    # Summarize
    submitted = sum(
        1 for s in results["steps"].values()
        if isinstance(s, dict) and s.get("status") == "submitted"
    )
    results["summary"] = f"Submitted {submitted} analysis run(s) for cell type '{cell_type}'. "
    results["summary"] += "Check individual run statuses for results."

    return results


# ---------------------------------------------------------------------------
# tool dispatch map (imported by assistant_service.execute_tool)
# ---------------------------------------------------------------------------


def _gene_set_enrichment(
    session: Session,
    dataset_id: str,
    gene_set: list[str] | None = None,
    gene_bag_id: str = "",
    resource_id: str = "",
    project_id: str = "",
) -> dict[str, Any]:
    """Run over-representation analysis against a registered gene-set resource."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    genes = list(gene_set or [])
    if gene_bag_id:
        from ..models.db_models import GeneBag

        bag = session.get(GeneBag, gene_bag_id)
        if not bag or bag.project_id != project_id or (bag.dataset_id and bag.dataset_id != dataset_id):
            return {"status": "failed", "error": "gene bag not found for this project/dataset"}
        genes = list(bag.genes)
    requested = {str(gene).strip() for gene in genes if str(gene).strip()}
    if len(requested) < 2:
        return {"status": "failed", "error": "Provide at least two genes or a gene bag.", "reason": "too_few_genes"}
    h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
    if not h5ad_path or not Path(h5ad_path).is_file():
        return {"status": "not_available", "error": "The registered H5AD is not accessible."}
    from .scientific_resources import load_gene_sets

    gene_sets, resource = load_gene_sets(session, dataset, project_id, resource_id=resource_id)
    if not gene_sets:
        return {
            "status": "resource_required",
            "query_genes": sorted(requested),
            "resource": resource,
            "message": "Formal enrichment requires a registered, organism-matched gene-set resource. The input gene set was accepted but no p-values were claimed.",
            "required_resource_kind": "gene_sets",
        }
    try:
        import scanpy as sc

        adata = sc.read(h5ad_path, backed="r")
        canonical = {str(name).casefold(): str(name) for name in adata.var_names}
        query_found = {canonical[gene.casefold()] for gene in requested if gene.casefold() in canonical}
        missing = sorted(gene for gene in requested if gene.casefold() not in canonical)
        universe = {str(name) for name in adata.var_names}
        if not query_found:
            return {"status": "failed", "error": "None of the supplied genes were found in the dataset.", "missing_genes": sorted(requested)}
        from scipy.stats import hypergeom

        rows: list[dict[str, Any]] = []
        for name, values in gene_sets.items():
            members = {canonical[gene.casefold()] for gene in values if gene.casefold() in canonical}
            overlap = sorted(query_found.intersection(members))
            if not overlap or not members:
                continue
            p_value = float(hypergeom.sf(len(overlap) - 1, len(universe), len(members), len(query_found)))
            rows.append({"gene_set": name, "overlap": overlap, "overlap_count": len(overlap), "query_count": len(query_found), "set_size": len(members), "p_value": p_value})
        rows.sort(key=lambda row: (row["p_value"], -row["overlap_count"], row["gene_set"]))
        m = len(rows)
        for rank, row in enumerate(rows, 1):
            row["fdr"] = min(1.0, row["p_value"] * m / rank) if m else 1.0
        return {
            "status": "computed",
            "method": "over-representation analysis; hypergeometric survival function",
            "query_genes": sorted(query_found),
            "missing_genes": missing,
            "universe_size": len(universe),
            "resource": resource,
            "results": rows[:50],
            "multiple_testing": "Benjamini-Hochberg approximation across returned overlapping sets",
            "limitations": ["Enrichment is association, not pathway activity or causal evidence.", "Gene identifier namespace was matched to the dataset var_names; unresolved symbols were excluded."],
        }
    except Exception as exc:
        logger.warning("Gene-set enrichment failed: %s", exc)
        return {"status": "failed", "error": f"Could not compute enrichment: {exc}", "resource": resource}


def _ubiquitous_genes(session: Session, dataset_id: str, project_id: str = "") -> dict[str, Any]:
    """Identify broadly expressed housekeeping candidates in the actual dataset."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
    candidates = ["Act5C", "Act42A", "Act57B", "Act87E", "Gapdh1", "Gapdh2", "RpL32", "RpL13A", "RpS18", "tub", "alphaTub84B", "betaTub56D", "eIF-4E", "eEF1alpha1"]
    if not h5ad_path or not Path(h5ad_path).is_file():
        return {"status": "not_available", "candidate_genes": candidates, "note": "The registered H5AD is not accessible."}
    try:
        import numpy as np
        import scanpy as sc

        adata = sc.read(h5ad_path, backed="r")
        lower_map = {str(name).lower(): (idx, str(name)) for idx, name in enumerate(adata.var_names)}
        values = []
        for candidate in candidates:
            entry = lower_map.get(candidate.lower())
            if not entry:
                continue
            idx, canonical = entry
            column = adata[:, idx].X
            column = np.asarray(column.toarray()).ravel() if hasattr(column, "toarray") else np.asarray(column).ravel()
            values.append({"gene": canonical, "mean_expression": round(float(column.mean()), 4), "pct_expressing": round(float((column > 0).mean() * 100), 1)})
        values.sort(key=lambda row: (-row["pct_expressing"], -row["mean_expression"], row["gene"]))
        return {"status": "computed", "ubiquitous_candidates": values, "missing_from_dataset": [gene for gene in candidates if gene.lower() not in lower_map], "note": "Broad expression is a dataset observation, not a guarantee of technical housekeeping behavior."}
    except Exception as exc:
        logger.warning("Ubiquitous gene query failed: %s", exc)
        return {"status": "failed", "error": f"Could not measure ubiquitous genes: {exc}", "candidate_genes": candidates}


def _cell_cell_communication(
    session: Session,
    dataset_id: str,
    project_id: str = "",
    resource_id: str = "",
    n_permutations: int = 100,
) -> dict[str, Any]:
    """Screen ligand-receptor potential with expression and label permutations."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
    if not h5ad_path or not Path(h5ad_path).is_file():
        return {"status": "not_available", "error": "The registered H5AD is not accessible."}
    from .scientific_resources import load_interactions

    interactions, resource = load_interactions(session, dataset, project_id, resource_id=resource_id)
    if not interactions:
        return {
            "status": "resource_required",
            "resource": resource,
            "required_resource_kind": "ligand_receptor",
            "message": "Formal ligand-receptor screening requires a registered, versioned interaction resource.",
        }
    try:
        import numpy as np
        import scanpy as sc

        adata = sc.read(h5ad_path, backed="r")
        profile = _profile_for(session, dataset)
        _sample_key, default_cell_type, _count_source = _auto_detect(profile)
        group_by, grouping_note = _resolve_obs_column(profile, default_cell_type)
        if not group_by or group_by not in adata.obs:
            return {"status": "failed", "error": "No usable sender/receiver cell-type annotation was detected."}
        labels = adata.obs[group_by].astype(str).to_numpy()
        groups = sorted(set(labels))
        if len(groups) < 2:
            return {"status": "failed", "error": "At least two cell populations are required for communication screening.", "group_by": group_by}
        gene_names = [str(name) for name in adata.var_names]
        gene_index = {name.casefold(): index for index, name in enumerate(gene_names)}
        sample_n = min(len(labels), 20000)
        cell_idx = np.arange(len(labels)) if len(labels) <= sample_n else np.random.default_rng(42).choice(len(labels), sample_n, replace=False)
        labels = labels[cell_idx]
        group_masks = {group: labels == group for group in groups}

        cache: dict[str, np.ndarray] = {}
        for interaction in interactions:
            for gene in (interaction["ligand"], interaction["receptor"]):
                canonical = gene_index.get(gene.casefold())
                if canonical is None or gene in cache:
                    continue
                column = adata[cell_idx, canonical].X
                cache[gene] = np.asarray(column.toarray()).ravel() if hasattr(column, "toarray") else np.asarray(column).ravel()

        candidates: list[dict[str, Any]] = []
        for interaction in interactions:
            ligand, receptor = interaction["ligand"], interaction["receptor"]
            ligand_values, receptor_values = cache.get(ligand), cache.get(receptor)
            if ligand_values is None or receptor_values is None:
                continue
            for sender in groups:
                sender_values = ligand_values[group_masks[sender]]
                sender_mean = float(sender_values.mean()) if len(sender_values) else 0.0
                sender_pct = float((sender_values > 0).mean()) if len(sender_values) else 0.0
                if sender_pct < 0.05:
                    continue
                for receiver in groups:
                    receiver_values = receptor_values[group_masks[receiver]]
                    receiver_mean = float(receiver_values.mean()) if len(receiver_values) else 0.0
                    receiver_pct = float((receiver_values > 0).mean()) if len(receiver_values) else 0.0
                    if receiver_pct < 0.05:
                        continue
                    candidates.append({
                        "ligand": ligand, "receptor": receptor, "sender": sender, "receiver": receiver,
                        "ligand_mean": round(sender_mean, 5), "ligand_pct": round(sender_pct * 100, 2),
                        "receptor_mean": round(receiver_mean, 5), "receptor_pct": round(receiver_pct * 100, 2),
                        "score": float(np.log1p(sender_mean) * np.log1p(receiver_mean)),
                    })
        candidates.sort(key=lambda row: (-row["score"], row["ligand"], row["receptor"], row["sender"], row["receiver"]))
        candidates = candidates[:100]
        rng = np.random.default_rng(42)
        n_permutations = min(max(int(n_permutations), 25), 500)
        for row in candidates[:50]:
            ligand_values, receptor_values = cache[row["ligand"]], cache[row["receptor"]]
            null_scores = []
            sender_size = int(group_masks[row["sender"]].sum())
            receiver_size = int(group_masks[row["receiver"]].sum())
            for _ in range(n_permutations):
                sender_mask = np.zeros(len(labels), dtype=bool)
                sender_mask[rng.choice(len(labels), sender_size, replace=False)] = True
                receiver_mask = np.zeros(len(labels), dtype=bool)
                receiver_mask[rng.choice(len(labels), receiver_size, replace=False)] = True
                null_scores.append(float(np.log1p(ligand_values[sender_mask].mean()) * np.log1p(receptor_values[receiver_mask].mean())))
            row["p_value"] = (1 + sum(null >= row["score"] for null in null_scores)) / (n_permutations + 1)
        candidates.sort(key=lambda row: (row.get("p_value", 1.0), -row["score"]))
        tested = len(candidates[:50])
        for rank, row in enumerate(candidates[:50], 1):
            row["fdr"] = min(1.0, row.get("p_value", 1.0) * tested / rank) if tested else 1.0
        return {
            "status": "computed",
            "group_by": group_by,
            "grouping_note": grouping_note,
            "pairs": candidates[:50],
            "resource": resource,
            "method": f"expression product screen with {n_permutations} label permutations; deterministic seed 42",
            "limitations": ["This is a candidate interaction screen, not proof of physical signaling.", "Permutation labels are cell-level; donor-level replication and spatial evidence are still required for inferential claims."],
        }
    except Exception as exc:
        logger.exception("Cell-cell communication screening failed")
        return {"status": "failed", "error": f"Could not screen ligand-receptor pairs: {exc}", "resource": resource}


def _trajectory_analysis(
    session: Session,
    dataset_id: str,
    project_id: str = "",
    user_id: str = "",
    compute: bool = False,
    root_cell_type: str = "",
    group_by: str = "",
    max_cells: int = 20000,
    n_neighbors: int = 15,
) -> dict[str, Any]:
    """Inspect existing pseudotime artifacts or run bounded DPT with an explicit root."""
    dataset = _resolve_dataset(session, dataset_id, project_id)
    profile = _profile_for(session, dataset)
    sample_key, cell_type_key, _count_source = _auto_detect(profile)
    group_by, grouping_note = _resolve_obs_column(profile, group_by or cell_type_key)
    h5ad_path = _resolve_h5ad_path_from_dataset(dataset)
    if not h5ad_path or not Path(h5ad_path).is_file():
        return {"status": "not_available", "error": "The registered H5AD is not accessible.", "group_by": group_by}
    available_types = [str(value) for value in profile.get("cell_type_values", [])]
    if not available_types:
        try:
            import scanpy as sc
            adata = sc.read(h5ad_path, backed="r")
            if group_by in adata.obs:
                available_types = sorted(adata.obs[group_by].astype(str).unique().tolist())
        except Exception:
            pass
    if not compute:
        trajectory_fields = [
            str(field.get("name")) for field in profile.get("obs_fields", [])
            if any(token in str(field.get("name")).casefold() for token in ("pseudotime", "latent_time", "trajectory", "dpt"))
        ]
        return {
            "status": "artifact_available" if trajectory_fields else "compute_available",
            "group_by": group_by,
            "grouping_note": grouping_note,
            "trajectory_fields": trajectory_fields,
            "available_root_cell_types": available_types[:100],
            "suggestion": "Provide root_cell_type and compute=true to run the bounded DPT backend." if not trajectory_fields else "Use the existing pseudotime field for interpretation or recompute with an explicit root.",
        }
    if not root_cell_type:
        return {"status": "needs_input", "error": "A root_cell_type is required to orient pseudotime.", "available_root_cell_types": available_types[:100], "group_by": group_by}
    root, confidence = _best_match(root_cell_type, available_types, threshold=0.78)
    if not root:
        return {"status": "needs_input", "error": f"Could not match root cell type {root_cell_type!r}.", "closest_matches": _fuzzy_match(root_cell_type, available_types), "available_root_cell_types": available_types[:100]}
    try:
        from .trajectory_service import compute_trajectory
        result = compute_trajectory(
            h5ad_path,
            group_by=str(group_by),
            root_cell_type=root,
            max_cells=min(max(int(max_cells), 1000), 50000),
            n_neighbors=min(max(int(n_neighbors), 5), 50),
        )
        result["dataset_id"] = dataset_id
        result["resolution_note"] = f"Matched requested root {root_cell_type!r} to {root!r} ({confidence:.0%} similarity)." if root != root_cell_type else None
        return result
    except Exception as exc:
        logger.exception("Trajectory inference failed")
        return {"status": "failed", "error": f"Trajectory inference failed: {exc}", "group_by": group_by, "root_cell_type": root}


# ---------------------------------------------------------------------------
# Scientific state tools (Phase 1: co-scientist memory)
# ---------------------------------------------------------------------------


def _get_scientific_state(
    session: Session,
    dataset_id: str,
    project_id: str = "",
    user_id: str = "",
) -> dict[str, Any]:
    """Return the full scientific state for this dataset: findings, hypotheses, recommendations."""
    from .scientific_state import get_state

    return get_state(session, dataset_id=dataset_id, project_id=project_id, user_id=user_id)


def _create_hypothesis(
    session: Session,
    dataset_id: str,
    statement: str,
    supporting_finding_ids: list[str] | None = None,
    project_id: str = "",
    user_id: str = "",
) -> dict[str, Any]:
    """Formalize a biological hypothesis backed by evidence."""
    from .scientific_state import create_hypothesis as create_hyp

    if not statement.strip():
        return {"error": "A hypothesis statement is required"}

    hypothesis = create_hyp(
        session,
        dataset_id=dataset_id,
        project_id=project_id,
        user_id=user_id,
        statement=statement.strip(),
        supporting_finding_ids=supporting_finding_ids,
    )
    return {
        "status": "created",
        "hypothesis": hypothesis,
    }


def _recommend_next_analysis(
    session: Session,
    dataset_id: str,
    question: str = "",
    project_id: str = "",
) -> dict[str, Any]:
    """Recommend the next analysis to run based on what evidence is missing."""
    from .scientific_state import recommend_next_analyses, list_findings

    recommendations = recommend_next_analyses(session, dataset_id, project_id)
    missing = [r for r in recommendations if r["status"] == "recommended"]
    completed = [r for r in recommendations if r["status"] == "completed"]

    return {
        "dataset_id": dataset_id,
        "question": question,
        "completed": [{"analysis": r["analysis"], "label": r["label"]} for r in completed],
        "recommended": [{"analysis": r["analysis"], "label": r["label"], "reason": r["reason"]} for r in missing],
        "next_best": missing[0] if missing else None,
        "all_complete": len(missing) == 0,
    }


def _detect_contradictions(
    session: Session,
    dataset_id: str,
    project_id: str = "",
) -> dict[str, Any]:
    """Detect contradictions among findings using deterministic rules. No LLM involved."""
    from .scientific_state import detect_contradictions as _detect

    contradictions = _detect(session, dataset_id, project_id)

    if not contradictions:
        return {
            "dataset_id": dataset_id,
            "contradictions": [],
            "status": "consistent",
            "message": "No contradictions found among the current findings. All evidence is consistent.",
        }

    high_severity = [c for c in contradictions if c.get("severity") == "high"]
    medium_severity = [c for c in contradictions if c.get("severity") == "medium"]

    return {
        "dataset_id": dataset_id,
        "contradictions": contradictions,
        "count": len(contradictions),
        "high_severity": len(high_severity),
        "medium_severity": len(medium_severity),
        "status": "contradictions_found",
        "summary": f"Found {len(contradictions)} potential contradiction(s): {len(high_severity)} high severity, {len(medium_severity)} medium severity.",
    }


# ---------------------------------------------------------------------------
# Scientific state tools (Phase 3: literature, experiments, cross-dataset)
# ---------------------------------------------------------------------------


def _literature_grounding(
    session: Session,
    dataset_id: str,
    finding_ids: list[str] | None = None,
    max_genes: int = 10,
    project_id: str = "",
) -> dict[str, Any]:
    """Ground findings in FlyBase literature by extracting gene symbols and providing FlyBase links."""
    from .scientific_state import ground_findings

    return ground_findings(
        session, dataset_id, project_id,
        finding_ids=finding_ids,
        max_genes=max_genes,
    )


def _propose_experiments(
    session: Session,
    dataset_id: str,
    hypothesis_id: str = "",
    project_id: str = "",
    user_id: str = "",
) -> dict[str, Any]:
    """Generate experiment proposals based on hypotheses and missing evidence."""
    from .scientific_state import propose_experiments

    return propose_experiments(
        session,
        dataset_id=dataset_id,
        project_id=project_id,
        user_id=user_id,
        hypothesis_id=hypothesis_id or None,
    )


def _cross_dataset_compare(
    session: Session,
    dataset_ids: list[str] | None = None,
    project_id: str = "",
) -> dict[str, Any]:
    """Compare findings across multiple datasets in the same project."""
    from .scientific_state import compare_cross_dataset

    return compare_cross_dataset(
        session,
        project_id=project_id,
        dataset_ids=dataset_ids,
    )


# tool dispatch map (imported by assistant_service.execute_tool)
# ---------------------------------------------------------------------------

TOOL_HANDLERS: dict[str, Any] = {
    # Dataset capability inspection
    "inspect_dataset": _inspect_dataset,
    "dataset_quality_audit": _dataset_quality_audit,
    # Query tools
    "list_cell_types": _list_cell_types,
    "marker_genes": _marker_genes,
    "gene_expression": _gene_expression,
    "coexpression": _coexpression,
    "similar_expression": _similar_expression,
    "pathway_activity": _pathway_activity,
    "ligand_expression": _ligand_expression,
    "tf_expression": _tf_expression,
    "regulon_lookup": _regulon_lookup,
    "analysis_results": _analysis_results,
    # Analysis execution tools
    "run_differential_expression": _run_differential_expression,
    "run_cell_type_proportion": _run_cell_type_proportion,
    "run_tf_activity": _run_tf_activity,
    "run_regulon_analysis": _run_regulon_analysis,
    # Visualization tools
    "plot_gene_expression": _plot_gene_expression,
    "plot_violin": _plot_violin,
    "plot_dotplot": _plot_dotplot,
    "plot_heatmap": _plot_heatmap,
    "plot_celltype_distribution": _plot_celltype_distribution,
    "plot_trajectory": _plot_trajectory,
    # Workflow tools
    "compare_cell_types": _compare_cell_types,
    # Additional tools
    "gene_set_enrichment": _gene_set_enrichment,
    "ubiquitous_genes": _ubiquitous_genes,
    "cell_cell_communication": _cell_cell_communication,
    "trajectory_analysis": _trajectory_analysis,
    # Scientific state tools
    "get_scientific_state": _get_scientific_state,
    "create_hypothesis": _create_hypothesis,
    "recommend_next_analysis": _recommend_next_analysis,
    "detect_contradictions": _detect_contradictions,
    # Phase 3 tools
    "literature_grounding": _literature_grounding,
    "propose_experiments": _propose_experiments,
    "cross_dataset_compare": _cross_dataset_compare,
}
