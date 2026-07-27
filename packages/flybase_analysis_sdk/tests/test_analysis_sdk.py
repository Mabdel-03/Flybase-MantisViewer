from __future__ import annotations

from pathlib import Path

import anndata as ad
import numpy as np
import pandas as pd
import pytest

from flybase_analysis_sdk.models import (
    AnalysisRunSpec,
    DataMapping,
    DEGOptions,
    FieldRef,
    InteractionSpec,
    ModelSpec,
    ProportionOptions,
    RegulonOptions,
    TFOptions,
)
from flybase_analysis_sdk.plugins import capabilities, get_plugin
from flybase_analysis_sdk.modeling import build_design
from flybase_analysis_sdk.preflight import design_preflight, feature_cache_key
from flybase_analysis_sdk.profiling import profile_h5ad, profile_metadata
from flybase_analysis_sdk.worker import _bh, run_analysis


@pytest.fixture(scope="module")
def analysis_h5ad(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("analysis-sdk")
    rng = np.random.default_rng(12)
    n_samples, cells_per_sample, n_genes = 24, 20, 30
    samples = np.repeat([f"s{i:02d}" for i in range(n_samples)], cells_per_sample)
    condition = np.repeat([0] * 12 + [1] * 12, cells_per_sample)
    cell_type = np.tile(np.repeat(["Neuron", "Glia"], cells_per_sample // 2), n_samples)
    counts = rng.poisson(2, size=(len(samples), n_genes)).astype(np.float32)
    counts[condition == 1, 0] += rng.poisson(7, size=int((condition == 1).sum()))
    obs = pd.DataFrame(
        {
            "sample_id": samples,
            "cell_type": pd.Categorical(cell_type),
            "condition": condition,
            "age": np.repeat(np.linspace(50, 80, n_samples), cells_per_sample),
        },
        index=[f"cell_{i}" for i in range(len(samples))],
    )
    obj = ad.AnnData(
        X=np.log1p(counts), obs=obs, var=pd.DataFrame(index=[f"gene_{i}" for i in range(n_genes)])
    )
    obj.layers["counts"] = counts
    path = root / "synthetic.h5ad"
    obj.write_h5ad(path)
    return path


def make_spec(kind: str):
    options = {
        "deg": DEGOptions(min_cells_per_sample=5),
        "cell_type_proportion": ProportionOptions(),
        "tf_activity": TFOptions(),
        "regulon": RegulonOptions(pool_size=50),
    }[kind]
    return AnalysisRunSpec(
        dataset_id="ds_test",
        analysis_type=kind,
        mapping=DataMapping(sample_key="sample_id", cell_type_key="cell_type"),
        model=ModelSpec(
            variable=FieldRef(column="condition"),
            variable_kind="continuous",
            covariates=[FieldRef(column="age")],
            selected_cell_types=["Neuron"],
        ),
        options=options,
    )


def test_registry_and_discriminated_options():
    assert len(capabilities()) == 4
    assert get_plugin("regulon").requires_counts
    with pytest.raises(ValueError, match="analysis_type must match"):
        AnalysisRunSpec(
            dataset_id="ds",
            analysis_type="deg",
            mapping=DataMapping(sample_key="sample_id", cell_type_key="cell_type"),
            model=ModelSpec(variable=FieldRef(column="condition")),
            options=TFOptions(),
        )


def test_bh_adjustment_is_monotone_and_preserves_missing_values():
    adjusted = _bh([0.04, 0.001, np.nan, 0.02])
    assert adjusted[1] <= adjusted[3] <= adjusted[0]
    assert np.isnan(adjusted[2])
    assert np.all((adjusted[[0, 1, 3]] >= 0) & (adjusted[[0, 1, 3]] <= 1))


def test_h5ad_profile_and_preflight(analysis_h5ad):
    profile = profile_h5ad(analysis_h5ad, organism="drosophila")
    assert profile["valid_count_sources"] == ["layers/counts"]
    assert profile["sample_key_candidates"][0] == "sample_id"
    assert profile["cell_type_key_candidates"][0] == "cell_type"
    report = design_preflight(make_spec("deg"), profile, h5ad_path=analysis_h5ad)
    assert report.valid, report.errors
    assert report.summary["n_samples"] == 24


def test_metadata_validation_and_cache_excludes_model(analysis_h5ad, tmp_path):
    table = tmp_path / "donors.csv"
    pd.DataFrame({"donor": [f"s{i:02d}" for i in range(24)], "score": range(24)}).to_csv(
        table, index=False
    )
    profile = profile_metadata(table, "donor")
    assert profile["row_count"] == 24
    one = make_spec("tf_activity")
    two = one.model_copy(
        update={"model": one.model.model_copy(update={"variable": FieldRef(column="age")})}
    )
    assert feature_cache_key(one, "dataset") == feature_cache_key(two, "dataset")


def test_safe_design_builds_interactions_and_rejects_rank_deficiency():
    samples = pd.DataFrame(
        {
            "obs:score": np.linspace(0, 1, 16),
            "obs:group": ["A", "B"] * 8,
            "obs:duplicate": np.linspace(0, 1, 16),
        },
        index=[f"s{i}" for i in range(16)],
    )
    spec = AnalysisRunSpec(
        dataset_id="ds_test",
        analysis_type="deg",
        mapping=DataMapping(sample_key="sample_id", cell_type_key="cell_type"),
        model=ModelSpec(
            variable=FieldRef(column="score"),
            variable_kind="continuous",
            covariates=[FieldRef(column="group")],
            interactions=[
                InteractionSpec(left=FieldRef(column="score"), right=FieldRef(column="group"))
            ],
        ),
        options=DEGOptions(min_cells_per_sample=5),
    )
    complete, design, tested, _, names = build_design(samples, spec)
    assert len(complete) == 16 and design.shape == (16, 4) and tested == 1
    assert any(":" in name for name in names[2:])

    invalid = spec.model_copy(
        update={
            "model": spec.model.model_copy(
                update={
                    "covariates": [FieldRef(column="duplicate")],
                    "interactions": [],
                }
            )
        }
    )
    with pytest.raises(ValueError, match="rank deficient"):
        build_design(samples, invalid)


@pytest.mark.parametrize("kind", ["deg", "cell_type_proportion", "tf_activity", "regulon"])
def test_smoke_engines_produce_normalized_results(kind, analysis_h5ad, tmp_path):
    manifest = run_analysis(
        make_spec(kind), h5ad_path=str(analysis_h5ad), output_dir=tmp_path / kind, smoke=True
    )
    results = pd.read_csv(tmp_path / kind / "results.csv")
    assert manifest["summary"]["tested"] == len(results)
    assert {"feature", "effect", "pvalue", "padj", "n_samples"}.issubset(results.columns)
    assert (tmp_path / kind / "manifest.json").exists()
    assert (tmp_path / kind / "plots" / "overview.svg").exists()
    if kind in {"deg", "tf_activity"}:
        assert results.iloc[0]["effect"] > 0
