"""Dataset registry service (Build_Plan §12.9, §17.1) — DB-backed, never a scan."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlmodel import Session, select

from flybase_shared.ids import new_id

from ..models.db_models import Dataset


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
        n_obs=n_obs,
        n_vars=n_vars,
        obs_columns=obs_columns or [],
        created_at=datetime.now(timezone.utc),
    )
    session.add(ds)
    session.commit()
    session.refresh(ds)
    return ds


def list_datasets(session: Session, project_id: str) -> list[Dataset]:
    return list(
        session.exec(
            select(Dataset).where(Dataset.project_id == project_id, Dataset.status != "archived")
        ).all()
    )
