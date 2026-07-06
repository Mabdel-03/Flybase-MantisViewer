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
from dataclasses import dataclass, field
from pathlib import Path

from flybase_shared.paths import assert_space_free, data_root, paths_env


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
) -> LaunchSpec:
    """Render the launch spec for a specific dataset on a per-session port."""
    internal_port = internal_port or (public_port + 1)
    logs = data_root() / "viewer" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log_path = str(logs / f"viewer_{session_id}_%j.out")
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
        }
    )
    if sidecar_dir:
        env["CXG_MINIMAL_DATA_DIR"] = sidecar_dir
    # `single` mode = one dataset behind the sleek proxy (never `gateway`, §17.4).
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

    def launch(self, spec: LaunchSpec) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def stop(self, job_id: str) -> None:  # pragma: no cover - interface
        raise NotImplementedError


@dataclass
class LocalDryRunViewerLauncher(ViewerLauncher):
    """Renders/records the launch without submitting (CI, local demo without HPC)."""

    launched: list[LaunchSpec] = field(default_factory=list)

    def launch(self, spec: LaunchSpec) -> str:
        self.launched.append(spec)
        return f"dryrun-{spec.session_id}"

    def stop(self, job_id: str) -> None:
        return None
