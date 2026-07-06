"""Preset deep-merge + core-leakage lint (Step-1 exit criteria)."""

from __future__ import annotations

from pathlib import Path

import pytest

from flybase_pipeline_sdk import validate
from flybase_pipeline_sdk.presets import available_presets, resolve_preset

CONFIGS = Path(__file__).resolve().parents[4] / "configs"


def test_custom_is_neutral():
    merged = resolve_preset("custom", root=CONFIGS)
    assert merged["preset_id"] == "custom"
    assert merged["organism"] is None
    assert merged["qc"]["mito_prefix"] is None  # organism-specific, must be supplied


def test_drosophila_preset_deep_merges_over_base():
    merged = resolve_preset("generic_drosophila_scRNA", root=CONFIGS)
    # Overridden by the preset:
    assert merged["organism"] == "drosophila"
    assert merged["qc"]["mito_prefix"] == "mt:"
    assert merged["qc"]["ribo_prefixes"] == ["RpL", "RpS"]
    assert merged["qc"]["mt_pct_threshold"] == 15.0
    assert merged["annotation"]["method"] == "aucell"
    # Inherited from _base (NOT set in the preset) -> proves deep-merge:
    assert merged["normalization"]["hvg_flavor"] == "seurat_v3"
    assert merged["clustering"]["leiden_resolutions"] == [0.2, 0.5, 1.0]
    assert merged["doublets"]["seed"] == 123


def test_overrides_win_over_preset():
    merged = resolve_preset(
        "generic_drosophila_scRNA",
        overrides={"batch": {"key": "sample"}, "qc": {"mt_pct_threshold": 5.0}},
        root=CONFIGS,
    )
    assert merged["batch"]["key"] == "sample"
    assert merged["qc"]["mt_pct_threshold"] == 5.0
    assert merged["qc"]["mito_prefix"] == "mt:"  # untouched key survives merge


def test_legacy_preset_carries_rosmap_values_but_only_here():
    merged = resolve_preset("rosmap_tsai_legacy", root=CONFIGS)
    assert merged["organism"] == "human"
    assert merged["batch"]["key"] == "derived_batch"  # allowed ONLY in this preset


def test_unknown_preset_raises():
    with pytest.raises(ValueError):
        resolve_preset("does_not_exist", root=CONFIGS)


def test_available_presets_excludes_base():
    presets = available_presets(CONFIGS)
    assert "_base" not in presets
    assert "generic_drosophila_scRNA" in presets
    assert "rosmap_tsai_legacy" in presets


def test_no_rosmap_leakage_in_core_sdk():
    # The whole point of the rebuild: forbidden terms must not appear in core code.
    assert validate.check_no_core_leakage(root=validate.repo_root()) == 0


def test_presets_all_resolve():
    assert validate.check_presets(root=validate.repo_root()) == 0
