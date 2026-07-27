from __future__ import annotations

import io

import anndata as ad
import numpy as np
import pandas as pd


def _dataset(client, tmp_path):
    rng = np.random.default_rng(22)
    n_samples, per_sample, n_genes = 24, 12, 20
    samples = np.repeat([f"s{i:02d}" for i in range(n_samples)], per_sample)
    condition = np.repeat([0] * 12 + [1] * 12, per_sample)
    cell_type = np.tile(np.repeat(["Neuron", "Glia"], per_sample // 2), n_samples)
    counts = rng.poisson(2, size=(len(samples), n_genes)).astype(np.float32)
    counts[condition == 1, 0] += 5
    obj = ad.AnnData(
        X=np.log1p(counts),
        obs=pd.DataFrame(
            {
                "sample_id": samples,
                "cell_type": pd.Categorical(cell_type),
                "condition": condition,
                "condition_copy": condition,
            },
            index=[f"c{i}" for i in range(len(samples))],
        ),
        var=pd.DataFrame(index=[f"g{i}" for i in range(n_genes)]),
    )
    obj.layers["counts"] = counts
    path = tmp_path / "analysis.h5ad"
    obj.write_h5ad(path)
    response = client.post(
        "/api/datasets/register",
        json={
            "name": "Analysis fixture",
            "organism": "drosophila",
            "assay": "single_cell_rna",
            "viewer_h5ad_path": str(path),
            "analysis_h5ad_path": str(path),
            "n_obs": obj.n_obs,
            "n_vars": obj.n_vars,
            "obs_columns": list(obj.obs.columns),
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _spec(dataset_id):
    return {
        "dataset_id": dataset_id,
        "analysis_type": "deg",
        "mapping": {
            "count_source": "layers/counts",
            "sample_key": "sample_id",
            "cell_type_key": "cell_type",
        },
        "model": {
            "variable": {"source": "obs", "column": "condition"},
            "variable_kind": "continuous",
            "variable_transform": "none",
            "covariates": [],
            "categorical_references": {},
            "type_overrides": {},
            "filters": [],
            "strata": [],
            "interactions": [],
            "selected_cell_types": ["Neuron"],
            "missing_policy": "complete_case",
            "scale_continuous_covariates": True,
            "fdr_threshold": 0.05,
        },
        "options": {
            "type": "deg",
            "min_cells_per_sample": 5,
            "min_samples_per_group": 3,
            "min_gene_total_count": 10,
        },
    }


def test_capabilities_profile_metadata_and_preflight(client, tmp_path):
    dataset = _dataset(client, tmp_path)
    capabilities = client.get("/api/analysis/capabilities")
    assert capabilities.status_code == 200
    assert {item["type"] for item in capabilities.json()} == {
        "deg",
        "cell_type_proportion",
        "tf_activity",
        "regulon",
    }
    profile = client.get(f"/api/datasets/{dataset['dataset_id']}/analysis-profile").json()
    assert profile["valid_count_sources"] == ["layers/counts"]

    metadata = "sample_id,score\n" + "\n".join(f"s{i:02d},{i}" for i in range(24))
    attached = client.post(
        f"/api/datasets/{dataset['dataset_id']}/metadata",
        data={"key_column": "sample_id"},
        files={"file": ("donors.csv", io.BytesIO(metadata.encode()), "text/csv")},
    )
    assert attached.status_code == 200, attached.text
    assert "path" not in attached.json()
    assert "path" not in attached.json()["profile"]
    assert attached.json()["profile"]["row_count"] == 24
    assert len(client.get(f"/api/datasets/{dataset['dataset_id']}/metadata").json()) == 1

    report = client.post("/api/analysis/preflight", json=_spec(dataset["dataset_id"]))
    assert report.status_code == 200, report.text
    assert report.json()["valid"] is True
    assert report.json()["summary"]["n_samples"] == 24


def test_smoke_run_results_artifacts_and_project_isolation(client, tmp_path):
    dataset = _dataset(client, tmp_path)
    created = client.post(
        "/api/analysis/runs", json={"spec": _spec(dataset["dataset_id"]), "smoke": True}
    )
    assert created.status_code == 200, created.text
    run = created.json()
    assert run["status"] == "succeeded", run.get("failure_summary")
    run_id = run["analysis_run_id"]
    events = client.get(f"/api/analysis/runs/{run_id}/events").json()["events"]
    assert events[-1]["message"] == "Analysis completed"
    results = client.get(f"/api/analysis/runs/{run_id}/results/primary").json()
    assert results["total"] == 20
    assert "padj" in results["columns"]
    artifacts = client.get(f"/api/analysis/runs/{run_id}/artifacts").json()
    assert {item["kind"] for item in artifacts} >= {
        "results_csv",
        "manifest",
        "plot_png",
        "plot_svg",
    }
    assert all("path" not in item for item in artifacts)
    download = client.get(f"/api/artifacts/{artifacts[0]['artifact_id']}/download")
    assert download.status_code == 200
    denied = client.get(f"/api/analysis/runs/{run_id}", headers={"X-Flybase-Project": "proj_other"})
    assert denied.status_code == 404
    cached = client.post("/api/analysis/preflight", json=_spec(dataset["dataset_id"])).json()
    assert cached["cache_hits"] and cached["cache_hits"][0]["kind"] == "pseudobulk"


def test_preflight_rejects_invalid_counts(client, tmp_path):
    dataset = _dataset(client, tmp_path)
    spec = _spec(dataset["dataset_id"])
    spec["mapping"]["count_source"] = "X"
    report = client.post("/api/analysis/preflight", json=spec)
    assert report.status_code == 200
    assert report.json()["valid"] is False
    assert any(error["code"] == "invalid_count_source" for error in report.json()["errors"])


def test_preflight_rejects_rank_deficient_design(client, tmp_path):
    dataset = _dataset(client, tmp_path)
    spec = _spec(dataset["dataset_id"])
    spec["model"]["covariates"] = [{"source": "obs", "column": "condition_copy"}]
    report = client.post("/api/analysis/preflight", json=spec)
    assert report.status_code == 200
    assert report.json()["valid"] is False
    assert any(error["code"] == "invalid_design" for error in report.json()["errors"])


def test_resource_registration_and_immutable_cancel(client, tmp_path):
    dataset = _dataset(client, tmp_path)
    network = b"source,target,weight\nTF1,g0,1\nTF1,g1,0.5\nTF1,g2,-0.2\n"
    resource = client.post(
        "/api/analysis/resources",
        data={
            "name": "Tiny fly TF network",
            "kind": "tf_network",
            "organism": "drosophila",
            "version": "test-1",
            "gene_id_namespace": "symbol",
        },
        files={"file": ("network.csv", io.BytesIO(network), "text/csv")},
    )
    assert resource.status_code == 200, resource.text
    assert "path" not in resource.json()
    assert resource.json()["sha256"]

    spec = _spec(dataset["dataset_id"])
    spec["analysis_type"] = "tf_activity"
    spec["options"] = {
        "type": "tf_activity",
        "resource_id": resource.json()["analysis_resource_id"],
        "method": "mlm",
        "min_targets": 3,
        "min_samples": 5,
    }
    report = client.post("/api/analysis/preflight", json=spec)
    assert report.status_code == 200 and report.json()["valid"] is True

    created = client.post("/api/analysis/runs", json={"spec": spec, "run": False})
    assert created.status_code == 200 and created.json()["status"] == "queued"
    immutable_spec = created.json()["spec"]
    canceled = client.post(f"/api/analysis/runs/{created.json()['analysis_run_id']}/cancel")
    assert canceled.status_code == 200 and canceled.json()["status"] == "canceled"
    assert canceled.json()["spec"] == immutable_spec
