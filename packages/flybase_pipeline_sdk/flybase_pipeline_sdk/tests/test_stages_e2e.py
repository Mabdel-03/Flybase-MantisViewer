"""End-to-end in-process run of the full stage chain on a tiny fixture.

Requires the processing env (scanpy/anndata). Builds a tiny counts h5ad with real
cluster structure, drives it through the enabled stages of a real ProcessingPlan
via the in-process runner, then asserts the §11.1 analysis contract and (after
viewer_prep) the §11.2 viewer contract — the Build_Plan §21 Phase 1 exit gate.
"""

from __future__ import annotations

import pytest

sc = pytest.importorskip("scanpy")
ad = pytest.importorskip("anndata")

from flybase_pipeline_sdk.ann_data_contracts import validate_analysis_h5ad, validate_viewer_h5ad
from flybase_pipeline_sdk.models import ProcessingOptions, UploadInspection
from flybase_pipeline_sdk.planning import create_processing_plan
from flybase_pipeline_sdk.presets import resolve_preset
from flybase_pipeline_sdk.runner import run_plan_in_process
from flybase_pipeline_sdk.stages.base import STAGE_REGISTRY, StageConfig
from flybase_shared.enums import InputKind

from pathlib import Path

CONFIGS = Path(__file__).resolve().parents[4] / "configs"
MARKERS = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "markers_drosophila.tsv"


@pytest.fixture(scope="module")
def tiny_adata(tmp_path_factory):
    from .make_tiny_fixture import build_tiny_counts_h5ad

    p = tmp_path_factory.mktemp("tiny") / "counts.h5ad"
    build_tiny_counts_h5ad(p)
    return ad.read_h5ad(p)


def _plan():
    insp = UploadInspection(upload_dir="/x", input_kind=InputKind.H5AD_COUNTS, needs_processing=True)
    opts = ProcessingOptions(preset_id="generic_drosophila_scRNA", integration_batch_key="sample_id")
    return create_processing_plan(
        insp, options=opts, dataset_input_id="inp", project_id="proj", config_root=CONFIGS
    )


def test_full_chain_produces_valid_analysis_and_viewer(tiny_adata, tmp_path):
    plan = _plan()
    params = {"marker_file": str(MARKERS), "batch_key": "sample_id", "annotation_cluster_key": "leiden_res0_5"}

    analysis = run_plan_in_process(tiny_adata.copy(), plan, params=params, config_root=CONFIGS)
    # Round-trip through h5ad on disk — catches uns/obsm serialization bugs the
    # in-memory object would hide (e.g. list-of-dicts in uns).
    analysis.write_h5ad(tmp_path / "analysis.h5ad")
    analysis = ad.read_h5ad(tmp_path / "analysis.h5ad")

    # §11.1 analysis contract
    ar = validate_analysis_h5ad(analysis)
    assert ar.ok, f"analysis contract failed: {ar.errors}"
    assert "leiden_res0_5" in analysis.obs
    assert "X_umap" in analysis.obsm and "X_pca" in analysis.obsm
    assert "cell_type" in analysis.obs
    # Harmony genuinely ran on the batched fixture and clustering used it.
    # (bool() because h5ad round-trip yields numpy bools, not Python True.)
    assert bool(analysis.uns["flybase_processing"]["integration"]["ran"]) is True
    assert "X_harmony" in analysis.obsm
    assert analysis.uns["flybase_processing"]["clustering"]["use_rep"] == "X_harmony"

    # Annotation recovered structure: the 3 seeded groups should map to their markers.
    labels = set(analysis.obs["cell_type"].astype(str).unique())
    assert any("Neuron" in l for l in labels), f"got labels {labels}"
    # The fly preset requests aucell; with decoupler installed it must be used
    # (not silently the score_genes fallback).
    scorer = analysis.uns["flybase_annotation"]["method"]
    try:
        import decoupler  # noqa: F401

        assert scorer == "decoupler_aucell", f"expected decoupler_aucell, got {scorer}"
    except ImportError:
        assert scorer == "score_genes"

    # viewer_prep produces a valid, separate viewer object (§11.2)
    viewer = STAGE_REGISTRY["viewer_prep"](
        analysis, StageConfig(stage="viewer_prep", preset=resolve_preset("generic_drosophila_scRNA", root=CONFIGS),
                              params={"title": "tiny fly"})
    )
    vr = validate_viewer_h5ad(viewer)
    assert vr.ok, f"viewer contract failed: {vr.errors}"
    assert viewer.uns["default_embedding"] == "X_umap"
    assert viewer.uns["default_color"] == "cell_type"
    # viewer object is a copy — analysis untouched
    assert analysis.uns.get("title") is None


def test_integration_skips_gracefully_without_batch(tiny_adata):
    # Same chain but no batch key -> integration is a recorded no-op, chain still valid.
    plan = _plan()
    a = run_plan_in_process(tiny_adata.copy(), plan, params={"marker_file": str(MARKERS)}, config_root=CONFIGS)
    integ = a.uns["flybase_processing"].get("integration", {})
    assert integ.get("ran") is False
    assert validate_analysis_h5ad(a).ok
