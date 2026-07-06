"""Reference resolution + GeneMapper cross-namespace mapping (Step-2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from flybase_pipeline_sdk.markers import load_marker_net
from flybase_pipeline_sdk.references import GeneMapper, load_reference_registry, resolve_reference

CONFIGS = Path(__file__).resolve().parents[4] / "configs"
FIXTURES = Path(__file__).resolve().parents[4] / "tests" / "fixtures"


def test_registry_loads_example():
    refs = load_reference_registry(CONFIGS)
    ids = {r.reference_id for r in refs}
    assert "ref_human_grch38_2020a" in ids
    assert "ref_drosophila_dm6_custom" in ids


def test_resolve_explicit_reference_checks_organism():
    refs = load_reference_registry(CONFIGS)
    ref = resolve_reference("drosophila", "ref_drosophila_dm6_custom", refs)
    assert ref.organism == "drosophila"
    # organism mismatch is a hard error (§1.6 no inference from names)
    with pytest.raises(ValueError):
        resolve_reference("human", "ref_drosophila_dm6_custom", refs)
    with pytest.raises(ValueError):
        resolve_reference("drosophila", "does_not_exist", refs)


def test_resolve_by_organism_when_unique():
    refs = load_reference_registry(CONFIGS)
    ref = resolve_reference("human", None, refs)
    assert ref.reference_id == "ref_human_grch38_2020a"


def test_gene_mapper_high_mapping_fly_symbols():
    net = load_marker_net(FIXTURES / "markers_drosophila.tsv")
    marker_genes = [r["target"] for r in net]
    var_names = marker_genes + ["Actβ", "Sod1", "eve"]  # dataset superset, symbol space
    report = GeneMapper().map_markers_to_var(marker_genes, "symbol", var_names)
    assert report.mapped_fraction == 1.0
    assert report.mapping_strategy_used == "direct"


def test_gene_mapper_low_mapping_wrong_species():
    # Human symbols against a fly (FBgn-like) var universe -> near-zero mapping.
    marker_genes = ["AQP4", "SLC17A7", "GAD1", "MBP", "CX3CR1"]
    var_names = ["FBgn0000001", "FBgn0000002", "elav", "repo"]
    report = GeneMapper().map_markers_to_var(marker_genes, "symbol", var_names)
    assert report.mapped_fraction == 0.0
    assert set(report.unmapped_genes) == set(marker_genes)


def test_gene_mapper_symbol_column_and_ambiguity():
    marker_genes = ["Sox2", "Pax6"]
    var_names = ["FBgn9990001", "FBgn9990002", "FBgn9990003"]
    symbol_map = {"Sox2": "FBgn9990001"}  # symbol -> var_name
    report = GeneMapper().map_markers_to_var(
        marker_genes, "symbol", var_names, var_symbol_map=symbol_map
    )
    assert report.n_markers_mapped == 1
    assert report.unmapped_genes == ["Pax6"]
    assert "symbol_column" in report.mapping_strategy_used
