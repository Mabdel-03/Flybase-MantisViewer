"""Dataset registry service (Build_Plan §12.9, §17.1) — DB-backed, never a scan."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from flybase_shared.ids import new_id

from ..models.db_models import Dataset


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if hasattr(obj, "item"):
        try:
            return obj.item()
        except ValueError:
            pass
    return obj


def public_analysis_profile(profile: dict) -> dict:
    return {key: value for key, value in profile.items() if key != "path"}


def _resolve_data_path(raw: str) -> str:
    """Resolve a relative artifact path to an absolute, existing file.

    Uses the same two-candidate resolution as viewer_service._resolve_artifact_path:
    data_root-relative first, then data_root.parent-relative (handles paths stored
    with ``data/`` prefix from subprocess CWD).  Falls back to ``Path.resolve()``.
    """
    p = Path(raw)
    if p.is_absolute():
        return str(p.resolve())
    try:
        from ..config import load_settings
        dr = load_settings().data_root
        resolved = (dr / p).resolve()
        if resolved.exists():
            return str(resolved)
        resolved = (dr.parent / p).resolve()
        if resolved.exists():
            return str(resolved)
    except Exception:
        pass
    return str(p.resolve())


def build_analysis_profile(path: str | None, *, organism: str) -> dict:
    if not path:
        return {
            "analysis_h5ad_available": False,
            "organism": organism,
            "valid_count_sources": [],
            "obs_fields": [],
            "sample_key_candidates": [],
            "cell_type_key_candidates": [],
            "errors": ["No analysis-grade H5AD is registered"],
        }
    try:
        from flybase_analysis_sdk.profiling import profile_h5ad

        resolved = _resolve_data_path(path)
        return profile_h5ad(resolved, organism=organism)
    except Exception as exc:  # noqa: BLE001
        return {
            "analysis_h5ad_available": False,
            "organism": organism,
            "valid_count_sources": [],
            "obs_fields": [],
            "sample_key_candidates": [],
            "cell_type_key_candidates": [],
            "errors": [f"Could not profile analysis H5AD: {exc}"],
        }


def register_dataset(
    session: Session,
    *,
    project_id: str,
    name: str,
    organism: str,
    assay: str,
    viewer_h5ad_path: str,
    analysis_h5ad_path: str | None = None,
    sidecar_dir: str | None = None,
    source_processing_job_id: str | None = None,
    default_color: str | None = "cell_type",
    n_obs: int = 0,
    n_vars: int = 0,
    obs_columns: list[str] | None = None,
) -> Dataset:
    """Register a validated viewer H5AD as a listable dataset."""
    profile = _json_safe(build_analysis_profile(analysis_h5ad_path, organism=organism))
    ds = Dataset(
        dataset_id=new_id("dataset"),
        project_id=project_id,
        name=name,
        organism=organism,
        assay=assay,
        source_processing_job_id=source_processing_job_id,
        status="available",
        # Store paths in the artifact-id fields for the MVP (artifact rows land in Step 6).
        viewer_h5ad_artifact_id=viewer_h5ad_path,
        analysis_h5ad_artifact_id=analysis_h5ad_path,
        sidecar_artifact_id=sidecar_dir,
        default_color=default_color,
        n_obs=int(n_obs),
        n_vars=int(n_vars),
        obs_columns=list(obs_columns or []),
        analysis_profile=profile,
        created_at=datetime.now(timezone.utc),
    )
    session.add(ds)
    session.commit()
    session.refresh(ds)
    return ds


def ensure_analysis_profile(session: Session, dataset: Dataset) -> dict:
    if dataset.analysis_profile and dataset.analysis_profile.get("fingerprint"):
        return dataset.analysis_profile
    dataset.analysis_profile = _json_safe(build_analysis_profile(
        dataset.analysis_h5ad_artifact_id,
        organism=dataset.organism,
    ))
    session.add(dataset)
    session.commit()
    session.refresh(dataset)
    return dataset.analysis_profile


def list_datasets(session: Session, project_id: str) -> list[Dataset]:
    return list(
        session.exec(
            select(Dataset).where(Dataset.project_id == project_id, Dataset.status != "archived")
        ).all()
    )
