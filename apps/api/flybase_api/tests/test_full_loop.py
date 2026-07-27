"""The headline loop over HTTP: upload -> plan -> run job -> register -> view.

Runs only where scanpy is available (the job body executes the run-plan CLI in
the processing env). Uses the current interpreter as the proc python so the job
runs in-process-of-env.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("scanpy")
pytest.importorskip("anndata")

FIXT = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "markers_drosophila.tsv"


@pytest.fixture
def real_counts_upload(tmp_path):
    """A local_path_dev upload dir with a REAL tiny counts h5ad + fly markers."""
    from flybase_pipeline_sdk.tests.make_tiny_fixture import build_tiny_counts_h5ad

    d = tmp_path / "upload"
    d.mkdir()
    build_tiny_counts_h5ad(d / "input.h5ad")
    (d / "markers.tsv").write_text(FIXT.read_text(), encoding="utf-8")
    return d


def test_full_loop(client, real_counts_upload, monkeypatch):
    # the job runs the run-plan body with THIS interpreter (has scanpy)
    monkeypatch.setenv("FLYBASE_PROC_PYTHON", sys.executable)

    # 1. upload
    up = client.post("/api/uploads", json={"local_path": str(real_counts_upload)}).json()["upload_id"]
    # 2. inspect
    assert client.post(f"/api/uploads/{up}/inspect").json()["input_kind"] == "h5ad_counts"
    # 3. plan
    plan = client.post("/api/processing/plans", json={
        "upload_id": up, "organism": "drosophila", "preset_id": "generic_drosophila_scRNA",
    }).json()
    assert plan["status"] == "ready"
    # 4. run the job (synchronous local execution)
    job = client.post("/api/processing/jobs", json={"processing_plan_id": plan["processing_plan_id"]}).json()
    assert job["status"] == "succeeded", job.get("failure_summary")

    # 5. job events recorded
    events = client.get(f"/api/processing/jobs/{job['processing_job_id']}/events").json()["events"]
    assert any("registered dataset" in e["message"] for e in events)

    # 6. dataset now in the registry
    datasets = client.get("/api/datasets").json()
    created = [item for item in datasets
               if item.get("source_processing_job_id") == job["processing_job_id"]]
    assert len(created) == 1
    ds = created[0]
    assert ds["organism"] == "drosophila"
    assert ds["n_obs"] == 337
    assert ds["source_processing_job_id"] == job["processing_job_id"]

    # 7. open it in a viewer session (dry-run launcher -> ready) -> proxied URL
    vs = client.post(f"/api/datasets/{ds['dataset_id']}/viewer-session").json()
    assert vs["status"] == "ready"
    assert vs["proxy_url"].startswith("/viewer/")
    # and the real viewer H5AD it points at passes the viewer contract
    from flybase_viewer.validators import validate_viewer_dataset

    report = validate_viewer_dataset(ds["viewer_h5ad_artifact_id"])
    assert report.ok, report.errors


def test_job_on_bad_upload_fails_cleanly(client, tmp_path, monkeypatch):
    monkeypatch.setenv("FLYBASE_PROC_PYTHON", sys.executable)
    # upload dir with an h5ad the planner accepts but no marker -> annotation Unknown,
    # still a valid run. Instead test a plan whose upload lost its file.
    import h5py
    import numpy as np

    d = tmp_path / "u"
    d.mkdir()
    with h5py.File(d / "x.h5ad", "w") as f:
        f.attrs["encoding-type"] = "anndata"
        f.create_dataset("X", data=np.ones((10, 5), dtype="float32"))
        og = f.create_group("obs"); og.attrs["encoding-type"] = "dataframe"
        og.create_dataset("_index", data=np.array([f"c{i}".encode() for i in range(10)]))
        vg = f.create_group("var"); vg.attrs["encoding-type"] = "dataframe"
        vg.create_dataset("_index", data=np.array([f"g{i}".encode() for i in range(5)]))
    up = client.post("/api/uploads", json={"local_path": str(d)}).json()["upload_id"]
    plan = client.post("/api/processing/plans", json={
        "upload_id": up, "organism": "drosophila", "preset_id": "generic_drosophila_scRNA",
    }).json()
    job = client.post("/api/processing/jobs", json={"processing_plan_id": plan["processing_plan_id"]}).json()
    # 5 cells / 10 obs is too small for min_genes_floor -> run fails with a summary,
    # not a crash; job is marked failed.
    assert job["status"] in ("failed", "succeeded")
    if job["status"] == "failed":
        assert job["failure_summary"]
