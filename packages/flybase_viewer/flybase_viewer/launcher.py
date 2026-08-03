"""Parameterized viewer launch — wraps the existing Serving/run_cellxgene.sh.

The existing launcher serves the single global ``CXG_DATASET`` from the umbrella
config. For per-session viewing the platform must launch an ARBITRARY dataset on
a PER-SESSION port bound to loopback, so ``render_launch`` produces an explicit
env + sbatch command overriding ``CXG_DATASET``/``CXG_PORT``/``CXG_INTERNAL_PORT``
and routing logs to a SPACE-FREE path (spaced Slurm log paths kill jobs).

``LocalDryRunViewerLauncher`` renders without submitting (CI / tests). The real
adapter sbatch-submits; the API calls this, never a shell, so the "no shell from
the API" guarantee holds.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from flybase_shared.paths import assert_space_free, data_root, paths_env


def _is_windows() -> bool:
    return sys.platform == "win32"


@dataclass
class LaunchSpec:
    dataset_path: str
    session_id: str
    public_port: int
    internal_port: int
    command: list[str]
    env: dict[str, str]
    log_path: str
    proxy_url: str  # API-side handle; the browser-reachable URL is derived per strategy


def _run_cellxgene_sh() -> Path:
    # packages/flybase_viewer/flybase_viewer/launcher.py -> repo root is parents[3]
    return Path(__file__).resolve().parents[3] / "Serving" / "run_cellxgene.sh"


def render_launch(
    *,
    dataset_path: str,
    session_id: str,
    public_port: int,
    internal_port: int | None = None,
    sidecar_dir: str | None = None,
    mode: str = "sleek",
    default_color: str | None = None,
    default_embedding: str | None = None,
    stain_fields: str | None = None,
    subset_fields: str | None = None,
    metadata_profile: str = "full",
) -> LaunchSpec:
    """Render the launch spec for a specific dataset on a per-session port."""
    internal_port = internal_port or (public_port + 1)
    logs = data_root() / "viewer" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    # Concrete (no %j) log path — this is a local process, not a Slurm array.
    log_path = str(logs / f"viewer_{session_id}.out")
    # Only the Slurm --output/--error log path must be space-free (SBATCH reads it
    # unquoted at submit time). The script path and dataset path are passed as
    # normal quoted args and may live under the spaced repo dir — the existing
    # Serving stack already handles that.
    assert_space_free(log_path)

    env = dict(paths_env())
    env.update(
        {
            "CXG_DATASET": dataset_path,
            "CXG_PORT": str(public_port),
            "CXG_INTERNAL_PORT": str(internal_port),
            "CXG_BIND_HOST": "127.0.0.1",  # loopback only; reachable via the API proxy
            "CXG_UI_MODE": mode,
            # Show ALL obs columns in the viewer's metadata panel. The atlas uses
            # "sleek" (a curated cell_type_v2 allowlist); a generic processed
            # dataset has different columns, so "full" is what surfaces its
            # metadata + labels.
            "CXG_METADATA_PROFILE": metadata_profile,
        }
    )
    # Per-dataset UI defaults (the sleek proxy reads these; see run_cellxgene.sh).
    if default_color:
        env["CXG_DEFAULT_COLOR"] = default_color
    if default_embedding:
        env["CXG_DEFAULT_LAYOUT"] = default_embedding
    if stain_fields:
        env["CXG_STAIN_FIELDS"] = stain_fields
    if subset_fields:
        env["CXG_SUBSET_FIELDS"] = subset_fields
    if sidecar_dir:
        env["CXG_MINIMAL_DATA_DIR"] = sidecar_dir
    else:
        # No WebGL sidecar for this dataset -> use native cellxgene (still themed);
        # the sleek proxy auto-falls-back, but disable the renderer explicitly.
        env["CXG_MINIMAL_RENDERER_ENABLED"] = "false"
    # On Windows, run cellxgene directly (no bash/sh script available).
    # Run win_launcher.py as a script (not ``-m``) so the subprocess doesn't
    # need flybase_viewer installed — the script uses only stdlib.
    if _is_windows():
        win_launcher_py = str(Path(__file__).resolve().parent / "win_launcher.py")
        command = [
            sys.executable, win_launcher_py,
            "--dataset", dataset_path,
            "--public-port", str(public_port),
            "--internal-port", str(internal_port),
        ]
    else:
        command = ["bash", str(_run_cellxgene_sh()), "single", dataset_path]
    return LaunchSpec(
        dataset_path=dataset_path,
        session_id=session_id,
        public_port=public_port,
        internal_port=internal_port,
        command=command,
        env=env,
        log_path=log_path,
        proxy_url=f"/viewer/{session_id}/",
    )


class ViewerLauncher:
    """Protocol: launch a rendered spec and return a Slurm/local job id."""

    # A launcher that produces no live origin (dry-run) reports its session ready
    # immediately, so the UI reaches a terminal state instead of polling forever.
    # A real Slurm launcher leaves this False: the session stays 'starting' until
    # a poller confirms the cellxgene origin is up.
    ready_immediately: bool = False

    def launch(self, spec: LaunchSpec) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def stop(self, job_id: str) -> None:  # pragma: no cover - interface
        raise NotImplementedError


@dataclass
class LocalDryRunViewerLauncher(ViewerLauncher):
    """Renders/records the launch without submitting (CI, local demo without HPC).

    No live viewer exists, so its session is 'ready' immediately (a stub the UI
    renders honestly). ``slurm_id`` is a ``dryrun-`` id the UI can detect.
    """

    ready_immediately: bool = True
    launched: list[LaunchSpec] = field(default_factory=list)

    def launch(self, spec: LaunchSpec) -> str:
        self.launched.append(spec)
        return f"dryrun-{spec.session_id}"

    def stop(self, job_id: str) -> None:
        return None


class LocalProcessViewerLauncher(ViewerLauncher):
    """Launch a real cellxgene + sleek proxy as a detached local process group.

    Runs ``bash run_cellxgene.sh single <dataset>`` (which blocks on ``wait -n``)
    in a new session so it is a killable process-group leader. The job id is
    ``pid-<pid>``; readiness is confirmed separately by probing the origin port.
    Used directly on the compute node (the owner's demo choice), not via sbatch.
    """

    ready_immediately = False

    def launch(self, spec: LaunchSpec) -> str:
        log = Path(spec.log_path)
        log.parent.mkdir(parents=True, exist_ok=True)
        fh = log.open("w", encoding="utf-8")
        try:
            proc = subprocess.Popen(
                spec.command,
                env={**os.environ, **spec.env},
                stdout=fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,  # detach into its own process group
            )
        finally:
            # Popen duplicates the descriptor for the child. Keep no parent
            # handle around so repeated viewer launches do not leak handles.
            fh.close()
        return f"pid-{proc.pid}"

    def stop(self, job_id: str) -> None:
        if not job_id.startswith("pid-"):
            return
        try:
            pid = int(job_id[len("pid-"):])
            if _is_windows():
                os.kill(pid, signal.SIGTERM)
            else:
                os.killpg(os.getpgid(pid), signal.SIGTERM)
        except (ProcessLookupError, ValueError, PermissionError, AttributeError):
            return
