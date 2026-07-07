"""HTTP e2e for the registry + viewer-session loop (Build_Plan §17, §12.9/.10)."""

from __future__ import annotations


def _register(client, name="Fly v1"):
    return client.post("/api/datasets/register", json={
        "name": name, "organism": "drosophila", "assay": "single_cell_rna",
        "viewer_h5ad_path": "/data/ds/viewer/viewer.h5ad", "n_obs": 1000, "n_vars": 2000,
        "obs_columns": ["sample_id", "cell_type"],
    })


def test_register_and_list_from_registry(client):
    r = _register(client)
    assert r.status_code == 200, r.text
    ds_id = r.json()["dataset_id"]
    # registry-driven list (not a filesystem scan)
    r = client.get("/api/datasets")
    assert r.status_code == 200
    ids = {d["dataset_id"] for d in r.json()}
    assert ds_id in ids
    # get one
    r = client.get(f"/api/datasets/{ds_id}")
    assert r.status_code == 200
    assert r.json()["organism"] == "drosophila"


def test_open_viewer_session_and_reuse(client):
    ds_id = _register(client).json()["dataset_id"]
    r = client.post(f"/api/datasets/{ds_id}/viewer-session")
    assert r.status_code == 200, r.text
    s1 = r.json()
    # dry-run launcher has no origin to wait for -> ready immediately
    assert s1["status"] == "ready"
    assert s1["slurm_id"].startswith("dryrun-")
    assert s1["proxy_url"].startswith("/viewer/")
    # reuse: a second open returns the same active session
    r = client.post(f"/api/datasets/{ds_id}/viewer-session")
    assert r.json()["viewer_session_id"] == s1["viewer_session_id"]
    # session is retrievable
    r = client.get(f"/api/viewer-sessions/{s1['viewer_session_id']}")
    assert r.status_code == 200


def test_viewer_proxy_is_fail_closed(client):
    ds_id = _register(client).json()["dataset_id"]
    sid = client.post(f"/api/datasets/{ds_id}/viewer-session").json()["viewer_session_id"]
    # owner: authorized
    r = client.get(f"/viewer/{sid}/api/v0.2/config")
    assert r.status_code == 200
    assert r.json()["authorized"] is True
    # different project: 403 before any forwarding
    r = client.get(f"/viewer/{sid}/api/v0.2/config", headers={"X-Flybase-Project": "proj_evil"})
    assert r.status_code == 403


def test_cross_project_dataset_not_listed(client):
    _register(client)
    r = client.get("/api/datasets", headers={"X-Flybase-Project": "proj_other"})
    # other project sees none of proj_dev's datasets
    assert r.status_code == 200
    assert r.json() == []
