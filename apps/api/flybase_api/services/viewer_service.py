"""Viewer service — per-dataset live CELLxGENE viewers + single-active routing.

Opening a dataset launches (or reuses) a cellxgene process serving THAT dataset's
``viewer_h5ad`` on a per-session loopback port, and makes it the active origin the
``/cxg`` reverse-proxy streams to. The full-screen UI shows one viewer at a time,
so single-active-at-root is correct; true simultaneous multi-viewer
(subdomain-per-session) stays deferred.

A module-level registry maps ``viewer_h5ad -> origin/pid/port`` so repeated opens
reuse a running process. The atlas (already running, externally managed) is seeded
from ``FLYBASE_LIVE_VIEWER_ORIGIN`` + ``FLYBASE_LIVE_VIEWER_H5AD`` so it is never
relaunched (8-12 min + a duplicate 10 GB in RAM).
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlmodel import Session, select

from flybase_shared.ids import new_id
from flybase_viewer import LocalDryRunViewerLauncher, LocalProcessViewerLauncher, render_launch
from flybase_viewer.session_manager import SessionRecord

from ..config import load_settings
from ..models.db_models import Dataset, ViewerSession
from .viewer_proxy import set_active_viewer

# ---------------------------------------------------------------------------
# Process registry + port allocation (module-level; the API is single-process).
# ---------------------------------------------------------------------------
_PORT_LOW, _PORT_HIGH = 5010, 5400  # public ports (even); internal = public + 1
_lock = threading.Lock()


@dataclass
class ViewerProc:
    origin: str
    port: int
    pid: int | None  # None -> externally managed (the atlas); never killed
    mode: str = "sleek"


# viewer_h5ad path -> ViewerProc
_registry: dict[str, ViewerProc] = {}
_seeded = False


def _seed_atlas() -> None:
    """Register the externally-launched atlas viewer so it is reused, not relaunched."""
    global _seeded
    if _seeded:
        return
    _seeded = True
    origin = os.environ.get("FLYBASE_LIVE_VIEWER_ORIGIN")
    h5ad = os.environ.get("FLYBASE_LIVE_VIEWER_H5AD")
    if origin and h5ad:
        _registry[h5ad] = ViewerProc(origin=origin.rstrip("/"), port=0, pid=None)


def _origin_ready(origin: str) -> bool:
    try:
        with urllib.request.urlopen(f"{origin.rstrip('/')}/api/v0.2/config", timeout=3) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def _pid_alive(pid: int | None) -> bool:
    if pid is None:
        return True  # externally managed
    if sys.platform == "win32":
        # os.kill(pid, 0) is not supported on Windows (raises OSError).
        # Use tasklist to check whether the PID is still running.
        try:
            result = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, timeout=5,
            )
            return str(pid) in result.stdout
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return pid  # PermissionError still means it exists
    except OSError:
        return False


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def _alloc_public_port() -> int:
    used = {p.port for p in _registry.values() if p.port}
    for port in range(_PORT_LOW, _PORT_HIGH, 2):
        if port in used:
            continue
        if _port_free(port) and _port_free(port + 1):
            return port
    raise RuntimeError("no free viewer port in range")


def _launcher():
    """Real process launcher unless tests opt into dry-run via env."""
    if os.environ.get("FLYBASE_VIEWER_LAUNCH", "process") == "dryrun":
        return LocalDryRunViewerLauncher()
    return LocalProcessViewerLauncher()


# ---------------------------------------------------------------------------
# DB-backed session store (unchanged shape)
# ---------------------------------------------------------------------------
class DbSessionStore:
    def __init__(self, session: Session):
        self.session = session

    def active_session_for_dataset(self, dataset_id: str) -> ViewerSession | None:
        return self.session.exec(
            select(ViewerSession)
            .where(ViewerSession.dataset_id == dataset_id)
            .where(ViewerSession.status.in_(("starting", "ready")))  # type: ignore[attr-defined]
        ).first()

    def save(self, record: SessionRecord) -> ViewerSession:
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
        return row


def _stain_subset_fields(dataset: Dataset) -> tuple[str, str]:
    """Pick a rich, generic set of colour-by fields from the dataset's obs columns.

    Leads with the annotation, then all clustering resolutions, then sample/tissue
    metadata — so the fast explorer offers the real, useful categoricals for ANY
    processed dataset (not just the atlas's cell_type_v2 schema).
    """
    cols = list(dataset.obs_columns or [])
    prefer = ["cell_type", "cell_type_v2", "cell_type_v2_broad", "tissue", "sex", "dataset", "age", "sample_id"]
    chosen: list[str] = [c for c in prefer if c in cols]
    # every clustering resolution present
    chosen += [c for c in cols if c.startswith("leiden_res") and c not in chosen]
    if not chosen and cols:
        chosen = cols[:5]
    fields = ",".join(dict.fromkeys(chosen)) or (dataset.default_color or "cell_type")
    return fields, fields


def _ensure_minimal_sidecar(
    h5ad_path: Path,
    sidecar_dir: Path,
    default_color: str,
    stain_fields: str,
    subset_fields: str,
    embedding_name: str | None = None,
) -> bool:
    """Build a minimal-renderer sidecar on demand if it is not already present."""
    import logging
    log = logging.getLogger(__name__)
    if (sidecar_dir / "minimal_schema.json").exists():
        return True
    sidecar_dir.mkdir(parents=True, exist_ok=True)
    builder = _REPO_ROOT / "Serving" / "build_minimal_umap_sidecar.py"
    embedding_arg = (embedding_name or "umap").removeprefix("X_")
    cmd = [
        sys.executable,
        str(builder),
        str(h5ad_path),
        "--out-dir",
        str(sidecar_dir),
        "--embedding",
        embedding_arg,
        "--default-color",
        default_color or "cell_type",
        "--stain-fields",
        stain_fields,
        "--subset-fields",
        subset_fields,
    ]
    try:
        log.info("Building minimal sidecar for %s -> %s", h5ad_path, sidecar_dir)
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if result.returncode != 0:
            log.warning("Sidecar build failed for %s: %s", h5ad_path, result.stderr)
            return False
        return (sidecar_dir / "minimal_schema.json").exists()
    except Exception as exc:  # noqa: BLE001
        log.warning("Sidecar build error for %s: %s", h5ad_path, exc)
        return False


# Project root deduced from this file's location.
# apps/api/flybase_api/services/viewer_service.py -> parents[4] = project root.
_REPO_ROOT = Path(__file__).resolve().parents[4]


def _resolve_artifact_path(rel: str | Path) -> Path:
    """Resolve a relative artifact path to an absolute, existing path.

    After the ``data_root()`` fix (always absolute), artifact paths are stored
    as absolute paths.  Older records may still hold relative paths in two
    formats:

    * ``"runs/..."`` — relative to data_root (pre-July-2026)
    * ``"data/runs/..."`` — includes the data_root basename (``"./data"`` from
      a processing subprocess that ran before the data_root fix)

    Two candidates cover both formats; the band-aid ``apps/api/`` and CWD
    fallbacks are no longer needed because files were consolidated under
    ``data/runs/``.
    """
    p = Path(rel)
    if p.is_absolute():
        return p.resolve()
    settings = load_settings()
    dr = settings.data_root
    # Candidate 1: data_root-relative (handles old "runs/..." paths)
    resolved = (dr / p).resolve()
    if resolved.exists():
        return resolved
    # Candidate 2: paths stored as "data/runs/..." already include the
    # data_root basename — try resolving relative to data_root's parent.
    resolved = (dr.parent / p).resolve()
    if resolved.exists():
        return resolved
    # Nothing exists yet — return data_root-relative so the caller gets a
    # predictable error path.
    return (dr / p).resolve()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def open_session(session: Session, dataset: Dataset) -> ViewerSession:
    """Launch or reuse a viewer for ``dataset`` and return the session row."""
    _seed_atlas()
    viewer_h5ad = dataset.viewer_h5ad_artifact_id
    if not viewer_h5ad:
        raise ValueError(f"dataset {dataset.dataset_id} has no viewer H5AD")
    viewer_h5ad = str(_resolve_artifact_path(viewer_h5ad))

    store = DbSessionStore(session)
    existing = store.active_session_for_dataset(dataset.dataset_id)

    with _lock:
        proc = _registry.get(viewer_h5ad)
        # Reuse a live, reachable origin for this dataset's h5ad.
        if proc and _pid_alive(proc.pid) and _origin_ready(proc.origin):
            sid = existing.viewer_session_id if existing else new_id("viewer_session")
            row = store.save(SessionRecord(
                viewer_session_id=sid, dataset_id=dataset.dataset_id, project_id=dataset.project_id,
                status="ready", mode=proc.mode,
                slurm_id=(existing.slurm_id if existing else "live-reuse"),
                internal_url=proc.origin, proxy_url=f"/viewer/{sid}/",
            ))
            set_active_viewer(sid, dataset.project_id, proc.origin)
            return row

        # Otherwise launch a fresh cellxgene for this dataset.
        _registry.pop(viewer_h5ad, None)
        sid = existing.viewer_session_id if existing else new_id("viewer_session")
        public_port = _alloc_public_port()
        origin = f"http://127.0.0.1:{public_port}"
        stain, subset = _stain_subset_fields(dataset)
        sidecar_dir: Path | None = None
        if dataset.sidecar_artifact_id:
            sidecar_dir = _resolve_artifact_path(dataset.sidecar_artifact_id)
        else:
            sidecar_dir = Path(viewer_h5ad).parent / "minimal_umap"
        if not (sidecar_dir / "minimal_schema.json").exists():
            _ensure_minimal_sidecar(Path(viewer_h5ad), sidecar_dir, dataset.default_color, stain, subset, dataset.default_embedding)
        mode = "minimal" if (sidecar_dir / "minimal_schema.json").exists() else "sleek"
        sidecar_path = str(sidecar_dir.resolve()) if (sidecar_dir / "minimal_schema.json").exists() else None
        spec = render_launch(
            dataset_path=viewer_h5ad, session_id=sid, public_port=public_port,
            sidecar_dir=sidecar_path,
            default_color=dataset.default_color, default_embedding=dataset.default_embedding,
            stain_fields=stain, subset_fields=subset,
            mode=mode,
        )
        launcher = _launcher()
        job_id = launcher.launch(spec)

        if getattr(launcher, "ready_immediately", False):
            # Dry-run stub (tests / no-HPC): no real origin, ready immediately.
            return store.save(SessionRecord(
                viewer_session_id=sid, dataset_id=dataset.dataset_id, project_id=dataset.project_id,
                status="ready", mode=mode, slurm_id=job_id,
                internal_url=origin, proxy_url=f"/viewer/{sid}/",
            ))

        pid = int(job_id[4:]) if job_id.startswith("pid-") else None
        _registry[viewer_h5ad] = ViewerProc(origin=origin, port=public_port, pid=pid, mode=mode)
        return store.save(SessionRecord(
            viewer_session_id=sid, dataset_id=dataset.dataset_id, project_id=dataset.project_id,
            status="starting", mode=mode, slurm_id=job_id,
            internal_url=origin, proxy_url=f"/viewer/{sid}/",
        ))


def ensure_ready(session: Session, row: ViewerSession) -> ViewerSession:
    """Lazy readiness: if a starting session's origin now answers, mark it ready
    and make it the active viewer. If the launcher process has died, mark the
    session as failed so the frontend doesn't poll forever."""
    if row.status == "ready":
        # Keep the active origin pointing at the last-polled ready session
        # (single-active-at-root; the full-screen page shows one at a time).
        if row.internal_url:
            set_active_viewer(row.viewer_session_id, row.project_id, row.internal_url)
        return row
    if row.status == "starting" and row.internal_url:
        if _origin_ready(row.internal_url):
            row.status = "ready"
            row.last_accessed_at = datetime.now(timezone.utc)
            session.add(row)
            session.commit()
            session.refresh(row)
            set_active_viewer(row.viewer_session_id, row.project_id, row.internal_url)
            return row
        # If the launcher process is dead and the origin is still unreachable,
        # the session has failed — stop polling and surface the error.
        slurm_id = row.slurm_id or ""
        if slurm_id.startswith("pid-"):
            try:
                pid = int(slurm_id[len("pid-"):])
            except ValueError:
                pid = None
            if pid is not None and not _pid_alive(pid):
                row.status = "failed"
                row.last_accessed_at = datetime.now(timezone.utc)
                session.add(row)
                session.commit()
                session.refresh(row)
    return row


def stop_session(session: Session, row: ViewerSession) -> None:
    """Stop a session's viewer process (never the externally-managed atlas)."""
    proc = None
    ds = session.get(Dataset, row.dataset_id)
    if ds and ds.viewer_h5ad_artifact_id:
        h5ad_key = str(_resolve_artifact_path(ds.viewer_h5ad_artifact_id))
        proc = _registry.get(h5ad_key)
    if proc and proc.pid is not None:
        LocalProcessViewerLauncher().stop(f"pid-{proc.pid}")
        _registry.pop(h5ad_key, None)
    row.status = "stopped"
    session.add(row)
    session.commit()
