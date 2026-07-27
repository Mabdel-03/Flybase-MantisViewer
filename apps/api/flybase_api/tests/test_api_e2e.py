"""HTTP-level e2e over Steps 1-4: upload -> inspect -> markers -> plan."""

from __future__ import annotations

from pathlib import Path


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


def test_modular_guided_plan_can_be_edited_and_finalized(client, counts_upload):
    upload_id = client.post("/api/uploads", json={"local_path": str(counts_upload)}).json()["upload_id"]
    client.post(f"/api/uploads/{upload_id}/inspect")
    response = client.post("/api/processing/plans", json={
        "upload_id": upload_id, "organism": "drosophila",
        "preset_id": "generic_drosophila_scRNA", "experience_mode": "guided",
    })
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["status"] == "draft"
    assert plan["experience_mode"] == "guided"
    assert plan["sections"][0]["module_id"] == "input_validation"
    qc = next(section for section in plan["sections"] if section["module_id"] == "quality_control")
    qc["parameters"]["mt_pct_threshold"] = {"mode": "sweep", "value": None, "values": [10.0, 15.0, 20.0]}
    updated = client.patch(f"/api/processing/plans/{plan['processing_plan_id']}", json={
        "revision": plan["revision"], "sections": plan["sections"],
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()["revision"] == plan["revision"] + 1
    conflict = client.patch(f"/api/processing/plans/{plan['processing_plan_id']}", json={
        "revision": plan["revision"], "sections": plan["sections"],
    })
    assert conflict.status_code == 409
    finalized = client.post(f"/api/processing/plans/{plan['processing_plan_id']}/finalize")
    assert finalized.status_code == 200, finalized.text
    assert finalized.json()["status"] == "ready"


def test_processing_catalog_reports_modules_and_capabilities(client):
    response = client.get("/api/processing/catalog?input_kind=h5ad_counts")
    assert response.status_code == 200
    payload = response.json()
    assert payload["catalog_version"] == "processing_catalog_v1"
    assert payload["max_sweep_candidates"] == 12
    ids = {module["module_id"] for module in payload["modules"]}
    assert {"quality_control", "normalization_pca", "clustering", "annotation"} <= ids


def _fake_processing_executable(tmp_path: Path) -> Path:
    executable = tmp_path / "fake_processing_python"
    executable.write_text("""#!/usr/bin/env python3
import json, shutil, sys
from pathlib import Path
args = sys.argv[1:]
def value(flag): return args[args.index(flag) + 1]
if 'run-section' in args:
    source, output, artifacts = Path(value('--input')), Path(value('--output')), Path(value('--artifacts-dir'))
    output.parent.mkdir(parents=True, exist_ok=True); artifacts.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, output)
    metrics = {'contract_ok': True, 'retained_fraction': 0.94, 'quality_score': 0.8, 'stability_score': 0.8}
    metric_path = artifacts / 'metrics.json'; metric_path.write_text(json.dumps(metrics))
    (artifacts / 'section_result.json').write_text(json.dumps({'metrics': metrics, 'artifacts': [{'kind': 'metrics_json', 'display_name': 'Section metrics', 'path': str(metric_path), 'mime_type': 'application/json'}]}))
elif 'run-plan' in args:
    source, out = Path(value('--input')), Path(value('--out-dir'))
    analysis, viewer = out / 'analysis' / 'annotated.h5ad', out / 'viewer' / 'viewer.h5ad'
    analysis.parent.mkdir(parents=True, exist_ok=True); viewer.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, analysis); shutil.copy2(source, viewer)
    result = {'analysis_h5ad': str(analysis), 'viewer_h5ad': str(viewer), 'sidecar_dir': None, 'n_obs': 60, 'n_vars': 30, 'obs_columns': [], 'default_color': None, 'analysis_contract_ok': True, 'viewer_contract_ok': True, 'contract_errors': []}
    (out / 'result.json').write_text(json.dumps(result)); (out / 'run_manifest.json').write_text(json.dumps({'fake': True}))
else:
    raise SystemExit(2)
""", encoding="utf-8")
    executable.chmod(0o755)
    return executable


def _new_plan(client, counts_upload, mode: str):
    upload_id = client.post("/api/uploads", json={"local_path": str(counts_upload)}).json()["upload_id"]
    client.post(f"/api/uploads/{upload_id}/inspect")
    response = client.post("/api/processing/plans", json={
        "upload_id": upload_id, "organism": "drosophila",
        "preset_id": "generic_drosophila_scRNA", "experience_mode": mode,
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_all_experience_modes_and_required_section_protection(client, counts_upload):
    automatic = _new_plan(client, counts_upload, "automatic")
    guided = _new_plan(client, counts_upload, "guided")
    manual = _new_plan(client, counts_upload, "manual")
    assert automatic["status"] == "ready"
    assert all(section["approval_policy"] == "automatic" for section in automatic["sections"])
    assert guided["status"] == "draft"
    assert any(section["approval_policy"] == "pause" for section in guided["sections"] if not section["required"])
    assert [section["module_id"] for section in manual["sections"]] == ["input_validation", "finalization"]
    without_input = [section for section in guided["sections"] if section["module_id"] != "input_validation"]
    rejected = client.patch(f"/api/processing/plans/{guided['processing_plan_id']}", json={
        "revision": guided["revision"], "sections": without_input,
    })
    assert rejected.status_code == 422


def test_automatic_modular_job_is_resumable_and_registers_artifacts(
    client, counts_upload, tmp_path, monkeypatch
):
    monkeypatch.setenv("FLYBASE_PROC_PYTHON", str(_fake_processing_executable(tmp_path)))
    plan = _new_plan(client, counts_upload, "automatic")
    response = client.post("/api/processing/jobs", json={
        "processing_plan_id": plan["processing_plan_id"]
    })
    assert response.status_code == 200, response.text
    job = response.json()
    assert job["status"] == "succeeded"
    assert job["result_dataset_id"]
    tasks_before = client.get(f"/api/processing/jobs/{job['processing_job_id']}/tasks").json()["tasks"]
    assert tasks_before
    artifacts = client.get(f"/api/processing/jobs/{job['processing_job_id']}/artifacts").json()
    assert any(item["kind"] == "checkpoint_h5ad" for item in artifacts)
    assert any(item["kind"] == "analysis_h5ad" for item in artifacts)
    events = client.get(f"/api/processing/jobs/{job['processing_job_id']}/events").json()["events"]
    assert any(event.get("payload", {}).get("selection_source") == "catalog_default" for event in events)

    from flybase_api.db import get_engine
    from flybase_api.models.db_models import ProcessingJob
    from flybase_api.services.job_service import _execute_modular_job
    from sqlmodel import Session
    with Session(get_engine()) as session:
        resumed = session.get(ProcessingJob, job["processing_job_id"])
        resumed.status = "running"
        resumed.result_dataset_id = None
        session.add(resumed); session.commit()
    _execute_modular_job(job["processing_job_id"])
    assert client.get(f"/api/processing/jobs/{job['processing_job_id']}").json()["status"] == "succeeded"
    tasks_after = client.get(f"/api/processing/jobs/{job['processing_job_id']}/tasks").json()["tasks"]
    assert len(tasks_after) == len(tasks_before)


def test_guided_sweep_pauses_then_resolves_idempotently(client, counts_upload, tmp_path, monkeypatch):
    monkeypatch.setenv("FLYBASE_PROC_PYTHON", str(_fake_processing_executable(tmp_path)))
    plan = _new_plan(client, counts_upload, "guided")
    keep = {"input_validation", "quality_control", "finalization"}
    sections = [section for section in plan["sections"] if section["module_id"] in keep]
    qc = next(section for section in sections if section["module_id"] == "quality_control")
    qc["parameters"]["mt_pct_threshold"] = {"mode": "sweep", "value": None, "values": [10.0, 20.0]}
    saved = client.patch(f"/api/processing/plans/{plan['processing_plan_id']}", json={
        "revision": plan["revision"], "sections": sections,
    }).json()
    finalized = client.post(f"/api/processing/plans/{plan['processing_plan_id']}/finalize")
    assert finalized.status_code == 200, finalized.text
    job = client.post("/api/processing/jobs", json={
        "processing_plan_id": plan["processing_plan_id"]
    }).json()
    assert job["status"] == "waiting_for_decision"
    decisions = client.get(f"/api/processing/jobs/{job['processing_job_id']}/decisions").json()
    assert len(decisions) == 1 and decisions[0]["kind"] == "sweep_selection"
    assert len(decisions[0]["options"]) == 2
    decision_id = decisions[0]["processing_decision_id"]
    resolved = client.post(
        f"/api/processing/jobs/{job['processing_job_id']}/decisions/{decision_id}",
        json={"use_recommendation": True, "selection_source": "user"},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "succeeded"
    repeated = client.post(
        f"/api/processing/jobs/{job['processing_job_id']}/decisions/{decision_id}",
        json={"use_recommendation": True, "selection_source": "user"},
    )
    assert repeated.status_code == 200
    tasks = client.get(f"/api/processing/jobs/{job['processing_job_id']}/tasks").json()["tasks"]
    assert len([task for task in tasks if task["section_id"] == "quality_control"]) == 2
