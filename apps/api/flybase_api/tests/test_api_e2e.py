"""HTTP-level e2e over Steps 1-4: upload -> inspect -> markers -> plan."""

from __future__ import annotations


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_references_listed_from_registry(client):
    r = client.get("/api/references")
    assert r.status_code == 200
    ids = {ref["reference_id"] for ref in r.json()}
    assert "ref_drosophila_dm6_custom" in ids


def test_upload_inspect_markers_plan_loop(client, counts_upload):
    # 1. register the local-path upload
    r = client.post("/api/uploads", json={"local_path": str(counts_upload)})
    assert r.status_code == 200, r.text
    upload_id = r.json()["upload_id"]
    assert r.json()["protocol"] == "local_path_dev"

    # 2. inspect -> h5ad_counts
    r = client.post(f"/api/uploads/{upload_id}/inspect")
    assert r.status_code == 200, r.text
    insp = r.json()
    assert insp["input_kind"] == "h5ad_counts"
    assert insp["n_obs"] == 60 and insp["n_vars"] == 30

    # 3. validate the marker file
    r = client.post("/api/markers/validate",
                    json={"path": str(counts_upload / "markers.tsv"), "organism": "drosophila"})
    assert r.status_code == 200, r.text
    assert r.json()["valid"] is True

    # 4. create a plan (fly preset, no batch key)
    r = client.post("/api/processing/plans", json={
        "upload_id": upload_id, "organism": "drosophila",
        "preset_id": "generic_drosophila_scRNA",
    })
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["status"] == "ready"
    stages = {s["name"]: s["enabled"] for s in plan["stages"]}
    assert stages["cellranger_count"] is False        # h5ad -> no cellranger
    assert stages["qc_filter"] is True
    assert stages["marker_annotation"] is True

    # plan is retrievable
    r = client.get(f"/api/processing/plans/{plan['processing_plan_id']}")
    assert r.status_code == 200


def test_upload_rejects_relative_path(client):
    r = client.post("/api/uploads", json={"local_path": "relative/nope"})
    assert r.status_code == 400


def test_cross_project_upload_forbidden(client, counts_upload):
    r = client.post("/api/uploads", json={"local_path": str(counts_upload)})
    upload_id = r.json()["upload_id"]
    # a different project principal cannot inspect it
    r = client.post(f"/api/uploads/{upload_id}/inspect", headers={"X-Flybase-Project": "proj_other"})
    assert r.status_code == 403
