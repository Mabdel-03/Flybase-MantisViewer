"""Processing-plan generation (Step-3 exit criteria + Build_Plan §28)."""

from __future__ import annotations

from pathlib import Path

import pytest

from flybase_pipeline_sdk.models import (
    GeneMappingReport,
    ProcessingOptions,
    UploadInspection,
)
from flybase_pipeline_sdk.planning import PlanBlockedError, create_processing_plan
from flybase_shared.enums import InputKind

CONFIGS = Path(__file__).resolve().parents[4] / "configs"


def _plan(inspection, options, **kw):
    return create_processing_plan(
        inspection,
        options=options,
        dataset_input_id="inp_test",
        project_id="proj_test",
        config_root=CONFIGS,
        **kw,
    )


def _enabled(plan) -> dict[str, bool]:
    return {s.name: s.enabled for s in plan.stages}


def _reason(plan, name) -> str:
    return next(s.reason for s in plan.stages if s.name == name)


def test_h5ad_counts_plan_matches_section_28():
    insp = UploadInspection(upload_dir="/x", input_kind=InputKind.H5AD_COUNTS, needs_processing=True)
    opts = ProcessingOptions(preset_id="generic_drosophila_scRNA")
    plan = _plan(insp, opts)
    en = _enabled(plan)
    # §28 expected shape for h5ad_counts:
    assert en["validate_input"] is True
    assert en["cellranger_count"] is False
    assert en["cellbender_remove_background"] is False
    assert en["convert_counts_to_h5ad"] is False  # already AnnData
    assert en["qc_metrics"] and en["qc_filter"]
    assert en["doublet_detection"] is True
    assert en["normalization_hvg_pca"] is True
    assert en["batch_integration"] is False  # no batch key
    assert en["neighbors_clustering_umap"] is True
    assert en["marker_annotation"] is True
    assert en["viewer_prep"] and en["register_dataset"]
    # Every skipped stage explains itself.
    for s in plan.stages:
        if not s.enabled:
            assert s.reason, f"{s.name} skipped without a reason"
    assert plan.organism == "drosophila"
    assert plan.status == "ready"


def test_fastq_includes_cellranger():
    insp = UploadInspection(
        upload_dir="/x", input_kind=InputKind.FASTQ_BUNDLE, needs_cellranger=True,
        needs_cellbender=True, needs_processing=True,
    )
    opts = ProcessingOptions(preset_id="generic_drosophila_scRNA", reference_id="ref_drosophila_dm6_custom")
    plan = _plan(insp, opts)
    en = _enabled(plan)
    assert en["cellranger_count"] is True
    assert en["cellbender_remove_background"] is True  # raw matrix present
    assert en["convert_counts_to_h5ad"] is True


def test_fastq_requires_reference():
    insp = UploadInspection(upload_dir="/x", input_kind=InputKind.FASTQ_BUNDLE, needs_processing=True)
    opts = ProcessingOptions(preset_id="generic_drosophila_scRNA")  # no reference_id
    with pytest.raises(PlanBlockedError):
        _plan(insp, opts)


def test_filtered_cellranger_h5_skips_cellbender():
    insp = UploadInspection(
        upload_dir="/x", input_kind=InputKind.CELLRANGER_H5,
        needs_cellbender=False, needs_processing=True,
    )
    opts = ProcessingOptions(preset_id="generic_drosophila_scRNA", reference_id="ref_drosophila_dm6_custom")
    plan = _plan(insp, opts)
    en = _enabled(plan)
    assert en["cellranger_count"] is False
    assert en["cellbender_remove_background"] is False
    assert "empty droplets" in _reason(plan, "cellbender_remove_background")
    assert en["convert_counts_to_h5ad"] is True


def test_cellbender_h5_skips_both():
    insp = UploadInspection(upload_dir="/x", input_kind=InputKind.CELLBENDER_H5, needs_processing=True)
    opts = ProcessingOptions(preset_id="generic_drosophila_scRNA", reference_id="ref_drosophila_dm6_custom")
    plan = _plan(insp, opts)
    en = _enabled(plan)
    assert en["cellranger_count"] is False
    assert en["cellbender_remove_background"] is False
    assert en["convert_counts_to_h5ad"] is True


def test_processed_h5ad_starts_at_annotation_viewer():
    insp = UploadInspection(
        upload_dir="/x", input_kind=InputKind.H5AD_PROCESSED, needs_processing=False,
        embeddings=["X_umap"],
    )
    opts = ProcessingOptions(preset_id="generic_drosophila_scRNA")
    plan = _plan(insp, opts)
    en = _enabled(plan)
    assert en["qc_metrics"] is False and en["normalization_hvg_pca"] is False
    assert en["neighbors_clustering_umap"] is False
    assert en["marker_annotation"] is True
    assert en["viewer_prep"] and en["register_dataset"]
    # No PC/cluster decisions when there's no processing.
    assert not plan.decisions


def test_batch_key_enables_integration():
    insp = UploadInspection(upload_dir="/x", input_kind=InputKind.H5AD_COUNTS, needs_processing=True)
    opts = ProcessingOptions(preset_id="generic_drosophila_scRNA", integration_batch_key="sample_id")
    plan = _plan(insp, opts)
    assert _enabled(plan)["batch_integration"] is True
    assert "sample_id" in _reason(plan, "batch_integration")


def test_low_marker_mapping_blocks_plan():
    insp = UploadInspection(upload_dir="/x", input_kind=InputKind.H5AD_COUNTS, needs_processing=True)
    opts = ProcessingOptions(preset_id="generic_drosophila_scRNA")
    gm = GeneMappingReport(n_markers_total=100, n_markers_mapped=5)  # 5% < 30%
    with pytest.raises(PlanBlockedError):
        _plan(insp, opts, gene_mapping=gm)
    # override lets it through
    opts2 = ProcessingOptions(preset_id="generic_drosophila_scRNA", allow_low_marker_mapping=True)
    plan = _plan(insp, opts2, gene_mapping=gm)
    assert plan.status == "ready"


def test_custom_preset_has_no_rosmap_defaults():
    insp = UploadInspection(upload_dir="/x", input_kind=InputKind.H5AD_COUNTS, needs_processing=True)
    opts = ProcessingOptions(preset_id="custom", organism="drosophila", assay="single_cell_rna")
    plan = _plan(insp, opts)
    # A custom plan must not inherit a batch key or human marker default.
    assert _enabled(plan)["batch_integration"] is False
    assert "no batch key" in _reason(plan, "batch_integration")
    blob = plan.model_dump_json().lower()
    for term in ["derived_batch", "library_id", "mohammadi", "tsai"]:
        assert term not in blob


def test_config_root_accepts_str_and_path():
    # Public API must tolerate a string config_root, not only Path.
    insp = UploadInspection(upload_dir="/x", input_kind=InputKind.H5AD_COUNTS, needs_processing=True)
    opts = ProcessingOptions(preset_id="generic_drosophila_scRNA")
    plan_str = create_processing_plan(
        insp, options=opts, dataset_input_id="inp", project_id="proj", config_root=str(CONFIGS)
    )
    assert plan_str.status == "ready"


def test_stages_have_resource_profiles():
    insp = UploadInspection(upload_dir="/x", input_kind=InputKind.H5AD_COUNTS, needs_processing=True)
    plan = _plan(insp, ProcessingOptions(preset_id="generic_drosophila_scRNA"))
    integ = next(s for s in plan.stages if s.name == "neighbors_clustering_umap")
    assert integ.resources is not None
    assert integ.resources.profile == "integration_xl"
    assert integ.resources.time_minutes <= 2880  # respects pi_lhtsai 2-day cap
