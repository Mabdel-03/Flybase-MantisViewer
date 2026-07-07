"""Viewer-session lifecycle — create / reuse / stop, over a launcher.

Light (no anndata): given a dataset's viewer H5AD path + a launcher, it renders a
launch spec, records the session, and maps launcher job state to session status.
The DB persistence is injected via a small ``SessionStore`` protocol so this stays
decoupled from SQLModel and unit-testable. Reuse (Build_Plan §17.2 step 3) returns
an existing ready/starting session for the same dataset instead of launching anew.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from flybase_shared.ids import new_id

from .launcher import ViewerLauncher, render_launch

# Per-session public port pool (loopback; reachable only via the API proxy).
_PORT_BASE = 5010
_PORT_SPAN = 200


@dataclass
class SessionRecord:
    viewer_session_id: str
    dataset_id: str
    project_id: str
    status: str
    mode: str
    slurm_id: str | None
    internal_url: str | None
    proxy_url: str | None


class SessionStore(Protocol):
    def active_session_for_dataset(self, dataset_id: str) -> SessionRecord | None: ...
    def save(self, record: SessionRecord) -> SessionRecord: ...
    def get(self, viewer_session_id: str) -> SessionRecord | None: ...


def _port_for(session_id: str) -> int:
    return _PORT_BASE + (abs(hash(session_id)) % _PORT_SPAN) * 2


class ViewerSessionManager:
    def __init__(self, store: SessionStore, launcher: ViewerLauncher):
        self.store = store
        self.launcher = launcher

    def get_or_create(
        self, *, dataset_id: str, project_id: str, viewer_h5ad: str,
        sidecar_dir: str | None = None, mode: str = "sleek",
    ) -> SessionRecord:
        existing = self.store.active_session_for_dataset(dataset_id)
        if existing and existing.status in ("starting", "ready"):
            return existing

        session_id = new_id("viewer_session")
        public_port = _port_for(session_id)
        spec = render_launch(
            dataset_path=viewer_h5ad, session_id=session_id,
            public_port=public_port, sidecar_dir=sidecar_dir, mode=mode,
        )
        slurm_id = self.launcher.launch(spec)
        # A dry-run launcher has no origin to wait for -> ready immediately, so the
        # UI stops polling; a real Slurm launcher stays 'starting' until confirmed.
        status = "ready" if getattr(self.launcher, "ready_immediately", False) else "starting"
        record = SessionRecord(
            viewer_session_id=session_id, dataset_id=dataset_id, project_id=project_id,
            status=status, mode=mode, slurm_id=slurm_id,
            internal_url=f"http://127.0.0.1:{public_port}", proxy_url=spec.proxy_url,
        )
        return self.store.save(record)

    def stop(self, viewer_session_id: str) -> SessionRecord | None:
        record = self.store.get(viewer_session_id)
        if not record:
            return None
        if record.slurm_id:
            self.launcher.stop(record.slurm_id)
        record.status = "stopped"
        return self.store.save(record)
