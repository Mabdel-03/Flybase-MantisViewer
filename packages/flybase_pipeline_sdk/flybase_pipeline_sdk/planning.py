"""Deterministic processing-plan generation (Build_Plan §5.7, §9.1, §10, §28).

``create_processing_plan`` turns an upload inspection + resolved preset + optional
marker/reference reports into a persisted, inspectable ``ProcessingPlan``: the
ordered stage DAG with every enabled/skipped stage carrying a reason, per-stage
Slurm resource profiles, and decision checkpoints. It runs the marker-mapping
gate (§7.3): a low mapped-fraction blocks the plan unless explicitly overridden.

Pure logic — no scanpy, no h5ad read — so it is unit-testable and callable from
the API and the future chatbot tool layer.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flybase_shared.configio import config_dir, load_yaml_path
from flybase_shared.enums import Assay, InputKind, Organism, PlanStatus
from flybase_shared.ids import new_id
from flybase_shared.schemas import (
    ComputeEstimate,
    PlanDecision,
    PlanStage,
    ProcessingPlan,
    ProcessingSection,
    ReferenceGenome,
    StageResources,
)

from . import __version__ as SDK_VERSION
from .models import GeneMappingReport, MarkerValidationReport, ProcessingOptions, UploadInspection
from .catalog import CATALOG_VERSION, MODULE_BY_ID, candidate_count, default_sections, method_for, validate_sections
from .presets import resolve_preset

# Canonical ordered stage pipeline (Build_Plan §9.3).
STAGE_ORDER = [
    "validate_input",
    "cellranger_count",
    "cellbender_remove_background",
    "convert_counts_to_h5ad",
    "qc_metrics",
    "qc_filter",
    "doublet_detection",
    "normalization_hvg_pca",
    "pc_selection_checkpoint",
    "batch_integration",
    "neighbors_clustering_umap",
    "cluster_resolution_checkpoint",
    "marker_annotation",
    "annotation_confidence_report",
    "analysis_h5ad_write",
    "viewer_prep",
    "register_dataset",
]

# Stage -> Slurm resource profile name (mirrors configs/slurm_profiles.yaml).
_DEFAULT_STAGE_PROFILE = {
    "validate_input": "small_cpu",
    "cellranger_count": "cellranger",
    "cellbender_remove_background": "cellbender_gpu",
    "convert_counts_to_h5ad": "medium_cpu",
    "qc_metrics": "medium_cpu",
    "qc_filter": "medium_cpu",
    "doublet_detection": "medium_cpu",
    "normalization_hvg_pca": "medium_cpu",
    "pc_selection_checkpoint": "small_cpu",
    "batch_integration": "integration_xl",
    "neighbors_clustering_umap": "integration_xl",
    "cluster_resolution_checkpoint": "small_cpu",
    "marker_annotation": "medium_cpu",
    "annotation_confidence_report": "small_cpu",
    "analysis_h5ad_write": "medium_cpu",
    "viewer_prep": "medium_cpu",
    "register_dataset": "small_cpu",
}


def _load_slurm_profiles(root: Path | str | None = None) -> dict[str, dict[str, Any]]:
    path = (Path(root) if root else config_dir()) / "slurm_profiles.yaml"
    if not path.exists():
        return {}
    return load_yaml_path(path).get("profiles", {})


def _resources_for(stage: str, profiles: dict[str, dict[str, Any]]) -> StageResources | None:
    name = _DEFAULT_STAGE_PROFILE.get(stage)
    prof = profiles.get(name) if name else None
    if not prof:
        return None
    return StageResources(
        profile=name,
        cpus=prof.get("cpus", 2),
        mem_gb=prof.get("mem_gb", 8),
        gpus=prof.get("gpus", 0),
        time_minutes=prof.get("time_minutes", 60),
    )


def _stage_decisions(inspection: UploadInspection, preset: dict, options: ProcessingOptions,
                     processing: bool) -> tuple[dict[str, bool], dict[str, str]]:
    """Return (enabled, reason) maps for every stage."""
    kind = inspection.input_kind
    is_fastq = kind == InputKind.FASTQ_BUNDLE
    is_cr_h5 = kind == InputKind.CELLRANGER_H5
    is_cb_h5 = kind == InputKind.CELLBENDER_H5
    is_h5ad = kind in (InputKind.H5AD_COUNTS, InputKind.H5AD_PROCESSED)

    # CellBender only where a raw matrix exists (fastq or raw cellranger H5).
    raw_matrix_available = is_fastq or (is_cr_h5 and inspection.needs_cellbender)
    if options.run_cellbender == "auto":
        cellbender = raw_matrix_available
    else:
        cellbender = str(options.run_cellbender).lower() in ("true", "1", "yes") and raw_matrix_available

    batch_key = options.integration_batch_key or preset.get("batch", {}).get("key")

    enabled: dict[str, bool] = {}
    reason: dict[str, str] = {}

    enabled["validate_input"] = True
    reason["validate_input"] = "always required"

    enabled["cellranger_count"] = is_fastq
    reason["cellranger_count"] = (
        "FASTQ input requires quantification" if is_fastq
        else "input is already count-level (not FASTQ)"
    )

    enabled["cellbender_remove_background"] = cellbender
    if cellbender:
        reason["cellbender_remove_background"] = "raw count matrix present; ambient removal enabled"
    elif is_h5ad or is_cb_h5:
        reason["cellbender_remove_background"] = "input is not a raw Cell Ranger H5/FASTQ"
    elif is_cr_h5 and not raw_matrix_available:
        reason["cellbender_remove_background"] = "filtered Cell Ranger H5 has no empty droplets"
    else:
        reason["cellbender_remove_background"] = "disabled by options"

    enabled["convert_counts_to_h5ad"] = is_fastq or is_cr_h5 or is_cb_h5
    reason["convert_counts_to_h5ad"] = (
        "convert 10x/CellBender matrix to AnnData" if (is_fastq or is_cr_h5 or is_cb_h5)
        else "input is already AnnData"
    )

    for stg in ("qc_metrics", "qc_filter", "normalization_hvg_pca", "neighbors_clustering_umap"):
        enabled[stg] = processing
        reason[stg] = "standard processing" if processing else "input is already processed"

    enabled["doublet_detection"] = processing and options.run_doublet_detection
    reason["doublet_detection"] = (
        f"scDblFinder ({preset.get('doublets', {}).get('method', 'scDblFinder')})" if enabled["doublet_detection"]
        else ("input already processed" if not processing else "disabled by options")
    )

    enabled["pc_selection_checkpoint"] = processing
    reason["pc_selection_checkpoint"] = (
        f"PC-count review ({options.pc_selection_mode})" if processing else "no PCA on processed input"
    )

    enabled["batch_integration"] = processing and bool(batch_key)
    reason["batch_integration"] = (
        f"Harmony on batch key '{batch_key}'" if enabled["batch_integration"]
        else ("no batch key selected" if processing else "input is already processed")
    )

    enabled["cluster_resolution_checkpoint"] = processing
    reason["cluster_resolution_checkpoint"] = (
        f"resolution review ({options.cluster_resolution_mode})" if processing
        else "no clustering on processed input"
    )

    enabled["marker_annotation"] = options.run_annotation
    reason["marker_annotation"] = (
        f"marker enrichment ({preset.get('annotation', {}).get('method', 'ora')})"
        if options.run_annotation else "annotation disabled by options"
    )
    enabled["annotation_confidence_report"] = enabled["marker_annotation"]
    reason["annotation_confidence_report"] = (
        "report annotation confidence" if enabled["marker_annotation"] else "annotation disabled"
    )

    for stg in ("analysis_h5ad_write", "viewer_prep", "register_dataset"):
        enabled[stg] = True
        reason[stg] = "always required"

    return enabled, reason


def _decisions(preset: dict, options: ProcessingOptions, processing: bool) -> list[PlanDecision]:
    decisions: list[PlanDecision] = []
    if processing:
        decisions.append(
            PlanDecision(
                decision_key="n_pcs",
                mode=options.pc_selection_mode,
                default_value="auto",
                evidence_artifacts=["pca_elbow.png", "pca_variance.tsv", "pc_recommendation.json"],
            )
        )
        decisions.append(
            PlanDecision(
                decision_key="cluster_resolution",
                mode=options.cluster_resolution_mode,
                default_value=preset.get("clustering", {}).get("annotation_cluster_key", "leiden_res0_5"),
                allowed_values=[f"leiden_res{str(r).replace('.', '_')}"
                                for r in preset.get("clustering", {}).get("leiden_resolutions", [])],
                evidence_artifacts=["umap_by_resolution.png", "cluster_resolution_summary.tsv"],
            )
        )
    return decisions


class PlanBlockedError(ValueError):
    """Raised when the plan cannot proceed (e.g. marker mapping too low, §7.3)."""


def create_processing_plan(
    inspection: UploadInspection,
    *,
    options: ProcessingOptions,
    dataset_input_id: str,
    project_id: str,
    marker_report: MarkerValidationReport | None = None,
    gene_mapping: GeneMappingReport | None = None,
    reference: ReferenceGenome | None = None,
    config_root: Path | None = None,
    sections: list[ProcessingSection] | None = None,
) -> ProcessingPlan:
    """Build a deterministic ``ProcessingPlan`` (raises ``PlanBlockedError`` if gated)."""
    preset = resolve_preset(options.preset_id, overrides=options.overrides, root=config_root)
    organism = options.organism or preset.get("organism")
    assay = options.assay or preset.get("assay")

    if not organism:
        raise PlanBlockedError("organism must be declared (preset or options)")
    if inspection.input_kind == InputKind.FASTQ_BUNDLE and not (options.reference_id or reference):
        raise PlanBlockedError("FASTQ input requires an explicit reference_id")

    # Marker-mapping gate (§7.3): block if too few markers map, unless overridden.
    min_frac = preset.get("annotation", {}).get("min_marker_map_fraction", 0.30)
    if gene_mapping is not None and options.run_annotation:
        if gene_mapping.mapped_fraction < min_frac and not options.allow_low_marker_mapping:
            raise PlanBlockedError(
                f"only {gene_mapping.mapped_fraction:.0%} of markers map to the dataset "
                f"(need >= {min_frac:.0%}); check organism/gene-namespace or override"
            )

    processing = inspection.needs_processing and inspection.input_kind != InputKind.H5AD_PROCESSED
    profiles = _load_slurm_profiles(config_root)
    enabled, reason = _stage_decisions(inspection, preset, options, processing)

    plan_sections = sections or default_sections(
        mode=options.experience_mode,
        input_kind=str(inspection.input_kind),
        needs_processing=processing,
        needs_annotation=inspection.needs_annotation and options.run_annotation,
    )
    # Resolve conditional planner choices while keeping the catalog representation
    # as the source of truth for subsequent edits.
    by_module = {s.module_id: s for s in plan_sections}
    if "ambient_rna" in by_module and not enabled["cellbender_remove_background"]:
        by_module["ambient_rna"].enabled = False
        by_module["ambient_rna"].method_id = "skip"
        by_module["ambient_rna"].parameters = {}
        by_module["ambient_rna"].reason = reason["cellbender_remove_background"]
    if "batch_integration" in by_module and not enabled["batch_integration"]:
        by_module["batch_integration"].method_id = "skip"
        by_module["batch_integration"].parameters = {}
        by_module["batch_integration"].reason = reason["batch_integration"]
    if "doublet_detection" in by_module and not options.run_doublet_detection:
        by_module["doublet_detection"].method_id = "skip"
        by_module["doublet_detection"].parameters = {}
        by_module["doublet_detection"].reason = "disabled by options"
    if "annotation" in by_module:
        requested_method = preset.get("annotation", {}).get("method", "ora")
        if requested_method in {m.method_id for m in MODULE_BY_ID["annotation"].methods}:
            by_module["annotation"].method_id = requested_method
        if not options.run_annotation:
            by_module["annotation"].method_id = "skip"
            by_module["annotation"].enabled = False
            by_module["annotation"].parameters = {}
    section_errors = validate_sections(
        plan_sections, input_kind=str(inspection.input_kind),
        require_dependencies=options.experience_mode != "manual",
    )
    if section_errors:
        raise PlanBlockedError("; ".join(section_errors))

    # Compile enabled low-level stages from the selected module methods.  The
    # legacy stage list remains part of the public contract and execution DAG.
    compiled: dict[str, tuple[bool, str, list[str]]] = {
        name: (False, reason.get(name, "not selected"), []) for name in STAGE_ORDER
    }
    for section in plan_sections:
        if not section.enabled:
            continue
        method = method_for(section)
        for stage_name in method.stage_names:
            if stage_name in compiled:
                # Keep the input-aware planner rationale on the compiled stage
                # (for example, the selected Harmony batch key) while the
                # section retains the catalog-level recommendation copy shown
                # by the generic editor.
                compiled[stage_name] = (True, reason.get(stage_name) or section.reason or method.description,
                                        list(section.expected_diagnostics))

    stages: list[PlanStage] = []
    prev_enabled: str | None = None
    for i, name in enumerate(STAGE_ORDER, start=1):
        is_on, compiled_reason, expected = compiled.get(name, (False, "not selected", []))
        depends = [prev_enabled] if (is_on and prev_enabled) else []
        stages.append(
            PlanStage(
                stage_id=f"stage_{i}",
                name=name,
                enabled=is_on,
                reason=compiled_reason,
                depends_on=depends,
                resources=_resources_for(name, profiles) if is_on else None,
                expected_artifacts=expected,
            )
        )
        if is_on:
            prev_enabled = name

    plan = ProcessingPlan(
        processing_plan_id=new_id("processing_plan"),
        project_id=project_id,
        dataset_input_id=dataset_input_id,
        pipeline_sdk_version=SDK_VERSION,
        preset_id=options.preset_id,
        status=(PlanStatus.READY if options.experience_mode == "automatic" else PlanStatus.DRAFT),
        organism=Organism(organism),
        assay=Assay(assay) if assay else Assay.UNKNOWN,
        reference_id=(reference.reference_id if reference else options.reference_id),
        experience_mode=options.experience_mode,
        catalog_version=CATALOG_VERSION,
        revision=1,
        sections=plan_sections,
        stages=stages,
        decisions=_decisions(preset, options, processing),
        compute_estimate=ComputeEstimate(
            candidate_count=sum(candidate_count(s) for s in plan_sections if s.enabled),
            task_count=sum(candidate_count(s) * max(1, len(method_for(s).stage_names))
                           for s in plan_sections if s.enabled),
            cpu_hours=round(sum(candidate_count(s) for s in plan_sections if s.enabled) * 0.5, 2),
            gpu_hours=round(sum(candidate_count(s) for s in plan_sections
                                if s.enabled and s.module_id == "ambient_rna") * 2.0, 2),
        ),
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    return plan
