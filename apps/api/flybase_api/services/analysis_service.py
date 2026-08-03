"""Analysis preflight, immutable run lifecycle, local workers and Slurm recovery."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from flybase_analysis_sdk import __version__ as analysis_sdk_version
from flybase_analysis_sdk.models import AnalysisRunSpec, AnalysisType, PreflightReport
from flybase_analysis_sdk.plugins import capabilities, get_plugin
from flybase_analysis_sdk.preflight import design_preflight, feature_cache_key
from flybase_hpc import LocalSlurmAdapter, RunState, SlurmResources, StageJobSpec
from flybase_shared.configio import load_yaml_path
from flybase_shared.ids import new_id
from flybase_shared.paths import data_root

from ..config import load_settings
from ..db import get_engine
from ..models.db_models import (
    AnalysisCache,
    AnalysisEvent,
    AnalysisResource,
    AnalysisRun,
    Artifact,
    Dataset,
    MetadataAttachment,
)
from .dataset_service import _resolve_data_path, ensure_analysis_profile


def _extract_findings_on_completion(run: AnalysisRun) -> None:
    """After an analysis run succeeds, extract structured findings into the scientific state."""
    try:
        from sqlmodel import Session as SqlSession
        from ..db import get_engine
        from .scientific_state import extract_findings_from_analysis

        with SqlSession(get_engine()) as s:
            extract_findings_from_analysis(s, run, run.project_id)
    except Exception:
        pass  # findings extraction is best-effort; never block analysis completion


TERMINAL = {"succeeded", "failed", "canceled"}
_monitor_started = False
_monitor_lock = threading.Lock()


def _event(
    session: Session,
    run_id: str,
    level: str,
    message: str,
    stage: str | None = None,
    payload: dict | None = None,
) -> None:
    session.add(
        AnalysisEvent(
            analysis_event_id=new_id("analysis_event"),
            analysis_run_id=run_id,
            timestamp=datetime.now(timezone.utc),
            level=level,
            stage=stage,
            message=message,
            payload=payload or {},
        )
    )
    session.commit()


def list_capabilities() -> list[dict[str, Any]]:
    return capabilities()


def list_resources(
    session: Session, project_id: str, *, organism: str | None = None
) -> list[dict[str, Any]]:
    rows = session.exec(
        select(AnalysisResource).where(
            (AnalysisResource.project_id == None) | (AnalysisResource.project_id == project_id)  # noqa: E711
        )
    ).all()
    if organism:
        rows = [row for row in rows if row.organism == organism]
    return [_resource_payload(row, include_path=False) for row in rows if row.status == "available"]


def _resource_payload(row: AnalysisResource, *, include_path: bool = True) -> dict[str, Any]:
    metadata = row.metadata_json
    if not include_path:
        metadata = {
            "edge_count": metadata.get("edge_count"),
            "tf_count": metadata.get("tf_count"),
            "ranking_database_count": len(metadata.get("ranking_files", [])),
            "verified_file_count": len(metadata.get("checksums", {})),
        }
    payload = {
        "analysis_resource_id": row.analysis_resource_id,
        "name": row.name,
        "kind": row.kind,
        "organism": row.organism,
        "gene_id_namespace": row.gene_id_namespace,
        "version": row.version,
        "sha256": row.sha256,
        "metadata": metadata,
        "status": row.status,
    }
    if include_path:
        payload["path"] = row.path
    return payload


def _resolve_context(session: Session, spec: AnalysisRunSpec, project_id: str):
    dataset = session.get(Dataset, spec.dataset_id)
    if not dataset or dataset.project_id != project_id or dataset.status == "archived":
        raise LookupError(f"dataset {spec.dataset_id} not found")
    profile = ensure_analysis_profile(session, dataset)
    attachment = None
    if spec.mapping.metadata_attachment_id:
        attachment = session.get(MetadataAttachment, spec.mapping.metadata_attachment_id)
        if (
            not attachment
            or attachment.project_id != project_id
            or attachment.dataset_id != dataset.dataset_id
        ):
            raise LookupError("metadata attachment not found for this dataset")
    resource = None
    resource_id = getattr(spec.options, "resource_id", None)
    if resource_id:
        resource = session.get(AnalysisResource, resource_id)
        if (
            not resource
            or resource.status != "available"
            or resource.project_id not in (None, project_id)
        ):
            raise LookupError("analysis resource is unavailable")
        if resource.organism != dataset.organism:
            raise ValueError("analysis resource organism does not match the dataset")
    return dataset, profile, attachment, resource


def preflight(
    session: Session, spec: AnalysisRunSpec, project_id: str, *, smoke: bool = False
) -> PreflightReport:
    dataset, profile, attachment, resource = _resolve_context(session, spec, project_id)
    report = design_preflight(
        spec,
        profile,
        h5ad_path=(
            _resolve_data_path(dataset.analysis_h5ad_artifact_id)
            if dataset.analysis_h5ad_artifact_id
            else ""
        ),
        metadata_path=attachment.path if attachment else None,
        metadata_profile=attachment.profile if attachment else None,
    )
    plugin = get_plugin(spec.analysis_type)
    needs_resource = plugin.resource_kind and not (
        spec.analysis_type == AnalysisType.REGULON
        and getattr(spec.options, "mode", None) == "reuse"
    )
    if needs_resource and not resource and not smoke:
        report.error(
            "resource_required",
            f"{plugin.title} requires a compatible {plugin.resource_kind} resource",
        )
    if resource and not Path(resource.path).exists():
        report.error(
            "resource_missing", "The configured resource path does not exist on this system"
        )
    if resource:
        if plugin.resource_kind and resource.kind != plugin.resource_kind:
            report.error(
                "resource_kind_mismatch",
                f"{plugin.title} requires a {plugin.resource_kind} resource, not {resource.kind}",
            )
        dataset_namespace = profile.get("gene_id_namespace", "unknown")
        compatible_unknown = {"unknown", "mixed"}
        if (
            dataset_namespace not in compatible_unknown
            and resource.gene_id_namespace not in compatible_unknown
            and dataset_namespace != resource.gene_id_namespace
        ):
            report.error(
                "gene_namespace_mismatch",
                f"Dataset genes are {dataset_namespace}, but the resource expects {resource.gene_id_namespace}",
            )

    cache_checksum = resource.sha256 if resource else None
    cache_key = feature_cache_key(
        spec, profile.get("fingerprint", "unknown"), resource_checksum=cache_checksum
    )
    hit = session.exec(
        select(AnalysisCache).where(
            AnalysisCache.project_id == project_id,
            AnalysisCache.cache_key == cache_key,
        )
    ).first()
    if hit:
        report.cache_hits.append({"analysis_cache_id": hit.analysis_cache_id, "kind": hit.kind})
    if (
        spec.analysis_type == AnalysisType.REGULON
        and getattr(spec.options, "mode", None) == "reuse"
    ):
        requested = session.get(AnalysisCache, getattr(spec.options, "cache_id", None))
        if (
            not requested
            or requested.project_id != project_id
            or requested.dataset_id != dataset.dataset_id
        ):
            report.error(
                "cache_missing", "The selected regulon/AUCell cache is unavailable or incompatible"
            )
        elif requested.kind != "regulon_auc":
            report.error(
                "cache_kind_mismatch", "The selected cache does not contain regulon/AUCell features"
            )
        else:
            expected = {
                "dataset_fingerprint": profile.get("fingerprint"),
                "selected_cell_types": sorted(spec.model.selected_cell_types),
                "stratify_by": spec.model.stratify_by.model_dump(mode="json")
                if spec.model.stratify_by
                else None,
                "strata": sorted(spec.model.strata),
                "pool_size": spec.options.pool_size,
            }
            mismatched = [
                key for key, value in expected.items() if requested.manifest.get(key) != value
            ]
            if mismatched:
                report.error(
                    "cache_incompatible",
                    f"Cached AUCell features differ in: {', '.join(mismatched)}",
                )
            else:
                report.cache_hits = [
                    {"analysis_cache_id": requested.analysis_cache_id, "kind": requested.kind}
                ]
    report.summary["cache_key"] = cache_key
    return report


def create_run(
    session: Session,
    *,
    spec: AnalysisRunSpec,
    project_id: str,
    user_id: str,
    run: bool = True,
    smoke: bool = False,
) -> AnalysisRun:
    report = preflight(session, spec, project_id, smoke=smoke)
    if not report.valid:
        raise ValueError(json.dumps(report.model_dump(mode="json")))
    dataset = session.get(Dataset, spec.dataset_id)
    name = spec.name or f"{get_plugin(spec.analysis_type).title} · {dataset.name}"
    row = AnalysisRun(
        analysis_run_id=new_id("analysis_run"),
        dataset_id=spec.dataset_id,
        project_id=project_id,
        submitted_by=user_id,
        name=name,
        analysis_type=str(spec.analysis_type),
        status="queued",
        spec=spec.model_dump(mode="json"),
        created_at=datetime.now(timezone.utc),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    _event(
        session,
        row.analysis_run_id,
        "info",
        "Analysis run created",
        payload={"preflight": report.summary},
    )
    if run:
        execution = os.environ.get("FLYBASE_ANALYSIS_EXECUTION", "local")
        if execution == "slurm":
            _submit_slurm(session, row, report, smoke=smoke)
            start_monitor()
        else:
            row.status = "running"
            row.started_at = datetime.now(timezone.utc)
            row.current_stage = "analysis"
            session.add(row)
            session.commit()
            if os.environ.get("FLYBASE_ANALYSIS_SYNC") == "1":
                _execute_local(row.analysis_run_id, smoke=smoke)
            else:
                threading.Thread(
                    target=_execute_local,
                    args=(row.analysis_run_id,),
                    kwargs={"smoke": smoke},
                    daemon=True,
                ).start()
    session.refresh(row)
    return row


def _run_paths(run: AnalysisRun) -> tuple[Path, Path, Path]:
    root = data_root() / "analysis" / run.project_id / run.analysis_run_id
    return root, root / "spec.json", root / "outputs"


def _analysis_python(analysis_type: str) -> str:
    suffix = {
        "deg": "DEG",
        "cell_type_proportion": "PROPORTION",
        "tf_activity": "TF",
        "regulon": "REGULON",
    }[str(analysis_type)]
    return os.environ.get(
        f"FLYBASE_ANALYSIS_{suffix}_PYTHON",
        os.environ.get("FLYBASE_ANALYSIS_PYTHON", sys.executable),
    )


def _worker_command(
    session: Session, run: AnalysisRun, *, smoke: bool
) -> tuple[list[str], dict[str, Any] | None]:
    spec = AnalysisRunSpec.model_validate(run.spec)
    dataset, profile, attachment, resource = _resolve_context(session, spec, run.project_id)
    root, spec_path, output = _run_paths(run)
    root.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(spec.model_dump_json(indent=2), encoding="utf-8")
    python = _analysis_python(str(spec.analysis_type))
    command = [
        python,
        "-m",
        "flybase_analysis_sdk.cli",
        "run",
        "--spec",
        str(spec_path),
        "--h5ad",
        _resolve_data_path(dataset.analysis_h5ad_artifact_id),
        "--output",
        str(output),
    ]
    if attachment:
        command += ["--metadata", attachment.path]
    payload = _resource_payload(resource) if resource else {}
    key = feature_cache_key(
        spec,
        profile.get("fingerprint", "unknown"),
        resource_checksum=resource.sha256 if resource else None,
    )
    feature_cache = session.exec(
        select(AnalysisCache).where(
            AnalysisCache.project_id == run.project_id,
            AnalysisCache.cache_key == key,
        )
    ).first()
    if feature_cache:
        payload["feature_cache_path"] = feature_cache.path
        payload["feature_cache_id"] = feature_cache.analysis_cache_id
    if (
        spec.analysis_type == AnalysisType.REGULON
        and getattr(spec.options, "mode", None) == "reuse"
    ):
        cache = session.get(AnalysisCache, spec.options.cache_id)
        payload = {**payload, "cache_path": cache.path if cache else None}
    if payload:
        resource_path = root / "resource.json"
        resource_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        command += ["--resource", str(resource_path)]
    if smoke:
        command.append("--smoke")
    return command, payload


def _execute_local(run_id: str, *, smoke: bool = False) -> None:
    engine = get_engine()
    with Session(engine) as session:
        run = session.get(AnalysisRun, run_id)
        if not run or run.status == "canceled":
            return
        command, _ = _worker_command(session, run, smoke=smoke)
        root, _, _ = _run_paths(run)
        log_path = root / "run.log"
        _event(session, run_id, "info", "Worker started", stage="analysis")
    try:
        with log_path.open("w", encoding="utf-8") as log:
            proc = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, text=True)
        if proc.returncode:
            tail = "\n".join(log_path.read_text(errors="replace").splitlines()[-30:])
            _mark_failed(run_id, f"analysis worker failed (exit {proc.returncode})", tail)
            return
        _finish_run(run_id)
    except Exception as exc:  # noqa: BLE001
        _mark_failed(run_id, f"analysis worker could not start: {exc}")


def _profiles() -> dict[str, dict[str, Any]]:
    return load_yaml_path(load_settings().config_dir / "slurm_profiles.yaml").get("profiles", {})


def _submit_slurm(
    session: Session, run: AnalysisRun, report: PreflightReport, *, smoke: bool = False
) -> None:
    command, _ = _worker_command(session, run, smoke=smoke)
    root, _, _ = _run_paths(run)
    profile_name = get_plugin(run.analysis_type).default_profile
    profile = _profiles()[profile_name]
    task_count = int(report.summary.get("task_count", 1))
    concurrency = int(os.environ.get("FLYBASE_ANALYSIS_ARRAY_CONCURRENCY", "4"))
    spec = StageJobSpec(
        name=f"analysis_{run.analysis_run_id[-8:]}",
        command=command,
        resources=SlurmResources(
            partition=profile["partition"],
            cpus=int(profile["cpus"]),
            mem_gb=int(profile["mem_gb"]),
            time_minutes=int(profile["time_minutes"]),
            gpus=int(profile.get("gpus", 0)),
        ),
        log_path=str(root / "slurm-%A_%a.log"),
        array_spec=f"0-{task_count - 1}%{concurrency}" if task_count > 1 else None,
    )
    submitted = LocalSlurmAdapter().submit(spec, work_dir=root / "slurm")
    run.status = "running"
    run.started_at = run.started_at or datetime.now(timezone.utc)
    run.current_stage = "analysis"
    run.slurm_jobs = [
        *(run.slurm_jobs or []),
        {
            "stage": "analysis",
            "slurm_id": submitted.job_id,
            "kind": "slurm",
            "array_spec": submitted.array_spec,
            "log_path": submitted.log_path,
        },
    ]
    session.add(run)
    session.commit()
    _event(
        session,
        run.analysis_run_id,
        "info",
        f"Submitted Slurm job {submitted.job_id}",
        stage="analysis",
    )


def _summarize_array(run: AnalysisRun) -> None:
    root, spec_path, output = _run_paths(run)
    python = _analysis_python(run.analysis_type)
    command = [
        python,
        "-m",
        "flybase_analysis_sdk.cli",
        "summarize",
        "--spec",
        str(spec_path),
        "--task-root",
        str(output / "tasks"),
        "--output",
        str(output),
    ]
    completed = subprocess.run(command, capture_output=True, text=True)
    if completed.returncode:
        raise RuntimeError(completed.stdout + completed.stderr)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _finish_run(run_id: str) -> None:
    with Session(get_engine()) as session:
        run = session.get(AnalysisRun, run_id)
        if not run or run.status == "canceled":
            return
        root, _, output = _run_paths(run)
        manifest_path = output / "manifest.json"
        if not manifest_path.exists():
            _mark_failed(run_id, "analysis produced no manifest")
            return
        manifest = json.loads(manifest_path.read_text())
        artifact_specs = list(manifest.get("artifacts", []))
        if not any(item.get("kind") == "manifest" for item in artifact_specs):
            artifact_specs.append(
                {
                    "kind": "manifest",
                    "display_name": "Reproducibility manifest",
                    "path": str(manifest_path),
                }
            )
        log_path = root / "run.log"
        if log_path.is_file():
            artifact_specs.append(
                {"kind": "log", "display_name": "Worker log", "path": str(log_path)}
            )
        for index, slurm_log in enumerate(sorted(root.glob("slurm-*.log")), start=1):
            artifact_specs.append(
                {
                    "kind": "log",
                    "display_name": f"Slurm log {index}",
                    "path": str(slurm_log),
                }
            )
        for item in artifact_specs:
            path = Path(item["path"]).resolve()
            if not path.is_file():
                continue
            session.add(
                Artifact(
                    artifact_id=new_id("artifact"),
                    project_id=run.project_id,
                    analysis_run_id=run_id,
                    stage="results",
                    kind=item["kind"],
                    display_name=item["display_name"],
                    path=str(path),
                    sha256=_sha256(path),
                    size_bytes=path.stat().st_size,
                    created_at=datetime.now(timezone.utc),
                )
            )
        spec = AnalysisRunSpec.model_validate(run.spec)
        dataset = session.get(Dataset, run.dataset_id)
        resource_id = getattr(spec.options, "resource_id", None)
        resource = session.get(AnalysisResource, resource_id) if resource_id else None
        key = feature_cache_key(
            spec,
            dataset.analysis_profile.get("fingerprint", "unknown"),
            resource_checksum=resource.sha256 if resource else None,
        )
        cache_dir = output / "cache"
        if (
            cache_dir.exists()
            and not session.exec(
                select(AnalysisCache).where(
                    AnalysisCache.project_id == run.project_id,
                    AnalysisCache.cache_key == key,
                )
            ).first()
        ):
            cache_kind = {
                "deg": "pseudobulk",
                "tf_activity": "tf_activity",
                "regulon": "regulon_auc",
                "cell_type_proportion": "composition_counts",
            }.get(run.analysis_type, "features")
            session.add(
                AnalysisCache(
                    analysis_cache_id=new_id("analysis_cache"),
                    dataset_id=run.dataset_id,
                    project_id=run.project_id,
                    source_analysis_run_id=run_id,
                    kind=cache_kind,
                    cache_key=key,
                    path=str(cache_dir),
                    manifest={
                        "sdk_version": analysis_sdk_version,
                        "dataset_fingerprint": dataset.analysis_profile.get("fingerprint"),
                        "analysis_type": run.analysis_type,
                        "selected_cell_types": sorted(spec.model.selected_cell_types),
                        "stratify_by": spec.model.stratify_by.model_dump(mode="json")
                        if spec.model.stratify_by
                        else None,
                        "strata": sorted(spec.model.strata),
                        "pool_size": getattr(spec.options, "pool_size", None),
                        "resource_sha256": resource.sha256 if resource else None,
                    },
                )
            )
        run.status = "succeeded"
        run.current_stage = None
        run.result_summary = manifest.get("summary", {})
        run.finished_at = datetime.now(timezone.utc)
        session.add(run)
        session.commit()
        _event(
            session,
            run_id,
            "info",
            "Analysis completed",
            stage="results",
            payload=run.result_summary,
        )
        # Auto-extract findings into scientific state
        _extract_findings_on_completion(run)


def _mark_failed(run_id: str, summary: str, detail: str | None = None) -> None:
    with Session(get_engine()) as session:
        run = session.get(AnalysisRun, run_id)
        if not run or run.status == "canceled":
            return
        run.status = "failed"
        run.failure_summary = summary
        run.current_stage = None
        run.finished_at = datetime.now(timezone.utc)
        session.add(run)
        session.commit()
        _event(session, run_id, "error", summary, payload={"detail": detail} if detail else {})


def cancel_run(session: Session, run: AnalysisRun) -> AnalysisRun:
    if run.status in TERMINAL:
        return run
    for job in run.slurm_jobs:
        if job.get("kind") == "slurm" and job.get("slurm_id"):
            from flybase_hpc.adapter import SubmittedJob

            LocalSlurmAdapter().cancel(
                SubmittedJob(job_id=job["slurm_id"], kind="slurm", log_path=job.get("log_path"))
            )
    run.status = "canceled"
    run.current_stage = None
    run.finished_at = datetime.now(timezone.utc)
    session.add(run)
    session.commit()
    _event(session, run.analysis_run_id, "warning", "Analysis canceled")
    session.refresh(run)
    return run


def _monitor_once() -> None:
    with Session(get_engine()) as session:
        runs = session.exec(select(AnalysisRun).where(AnalysisRun.status == "running")).all()
        for run in runs:
            jobs = run.slurm_jobs or []
            if not jobs or jobs[-1].get("kind") != "slurm":
                continue
            job = jobs[-1]
            from flybase_hpc.adapter import SubmittedJob

            submitted = SubmittedJob(
                job_id=job["slurm_id"],
                kind="slurm",
                log_path=job.get("log_path"),
                array_spec=job.get("array_spec"),
            )
            status = LocalSlurmAdapter().status(submitted)
            if status.state == RunState.SUCCEEDED:
                try:
                    if job.get("array_spec"):
                        _summarize_array(run)
                    _finish_run(run.analysis_run_id)
                except Exception as exc:  # noqa: BLE001
                    _mark_failed(run.analysis_run_id, f"result summarization failed: {exc}")
            elif status.state == RunState.RETRYABLE:
                if run.retry_count >= 2:
                    _mark_failed(
                        run.analysis_run_id, "Slurm job remained retryable after two retries"
                    )
                else:
                    run.retry_count += 1
                    session.add(run)
                    session.commit()
                    report = preflight(
                        session, AnalysisRunSpec.model_validate(run.spec), run.project_id
                    )
                    _submit_slurm(session, run, report)
            elif status.state in {RunState.FAILED, RunState.CANCELED}:
                _mark_failed(
                    run.analysis_run_id,
                    f"Slurm job ended in state {status.raw or status.state.value}",
                )


def start_monitor() -> None:
    global _monitor_started
    if os.environ.get("FLYBASE_ANALYSIS_EXECUTION", "local") != "slurm":
        return
    with _monitor_lock:
        if _monitor_started:
            return
        _monitor_started = True

    def loop():
        while True:
            try:
                _monitor_once()
            except Exception:
                pass
            time.sleep(int(os.environ.get("FLYBASE_ANALYSIS_POLL_SECONDS", "10")))

    threading.Thread(target=loop, daemon=True, name="flybase-analysis-monitor").start()


def result_rows(
    session: Session, run: AnalysisRun, *, search: str = "", limit: int = 250, offset: int = 0
) -> dict[str, Any]:
    artifact = session.exec(
        select(Artifact).where(
            Artifact.analysis_run_id == run.analysis_run_id,
            Artifact.kind == "results_csv",
        )
    ).first()
    if not artifact:
        return {"columns": [], "rows": [], "total": 0}
    import pandas as pd

    frame = pd.read_csv(artifact.path)
    if search:
        mask = (
            frame.astype(str)
            .apply(lambda col: col.str.contains(search, case=False, na=False))
            .any(axis=1)
        )
        frame = frame.loc[mask]
    total = len(frame)
    page = frame.iloc[offset : offset + min(limit, 500)].copy()
    # pandas float columns retain NaN after ``where(..., None)``; JSON round-trip
    # produces standards-compliant nulls for DESeq2's untestable genes.
    records = json.loads(page.to_json(orient="records"))
    return {"columns": list(page.columns), "rows": records, "total": total}
