"""Viewer service — SQLModel-backed SessionStore + a configured session manager.

Bridges the light ``flybase_viewer.ViewerSessionManager`` to the DB. The launcher
is a LocalDryRunViewerLauncher unless real Slurm is wired (Step 6): the session
record + proxied URL are produced either way, so the UI flow is identical.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlmodel import Session, select

from flybase_viewer import LocalDryRunViewerLauncher, ViewerSessionManager
from flybase_viewer.session_manager import SessionRecord

from ..models.db_models import Dataset, ViewerSession


class DbSessionStore:
    """SessionStore backed by the viewer_sessions table."""

    def __init__(self, session: Session):
        self.session = session

    def active_session_for_dataset(self, dataset_id: str) -> SessionRecord | None:
        row = self.session.exec(
            select(ViewerSession)
            .where(ViewerSession.dataset_id == dataset_id)
            .where(ViewerSession.status.in_(("starting", "ready")))  # type: ignore[attr-defined]
        ).first()
        return _to_record(row) if row else None

    def save(self, record: SessionRecord) -> SessionRecord:
        row = self.session.get(ViewerSession, record.viewer_session_id)
        now = datetime.now(timezone.utc)
        if row is None:
            row = ViewerSession(
                viewer_session_id=record.viewer_session_id,
                dataset_id=record.dataset_id,
                project_id=record.project_id,
                created_at=now,
            )
        row.status = record.status
        row.mode = record.mode
        row.slurm_id = record.slurm_id
        row.internal_url = record.internal_url
        row.proxy_url = record.proxy_url
        row.last_accessed_at = now
        self.session.add(row)
        self.session.commit()
        self.session.refresh(row)
        return _to_record(row)

    def get(self, viewer_session_id: str) -> SessionRecord | None:
        row = self.session.get(ViewerSession, viewer_session_id)
        return _to_record(row) if row else None


def _to_record(row: ViewerSession) -> SessionRecord:
    return SessionRecord(
        viewer_session_id=row.viewer_session_id,
        dataset_id=row.dataset_id,
        project_id=row.project_id,
        status=row.status,
        mode=row.mode,
        slurm_id=row.slurm_id,
        internal_url=row.internal_url,
        proxy_url=row.proxy_url,
    )


def manager_for(session: Session) -> ViewerSessionManager:
    # Real Slurm launcher swaps in here in Step 6; dry-run keeps the flow working.
    return ViewerSessionManager(DbSessionStore(session), LocalDryRunViewerLauncher())


def open_session(session: Session, dataset: Dataset) -> SessionRecord:
    viewer_h5ad = dataset.viewer_h5ad_artifact_id
    if not viewer_h5ad:
        raise ValueError(f"dataset {dataset.dataset_id} has no viewer H5AD")
    return manager_for(session).get_or_create(
        dataset_id=dataset.dataset_id,
        project_id=dataset.project_id,
        viewer_h5ad=viewer_h5ad,
        sidecar_dir=dataset.sidecar_artifact_id,
    )
