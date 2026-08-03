"""Platform paths + the umbrella ``config/paths.sh`` bridge.

``paths_env()`` is lifted from rosmap_tx.config@0fe39f7: it sources the shell
single-source-of-truth and returns its exported environment, so Python never
duplicates the path config. Here it targets the **umbrella** Flybase
``config/paths.sh`` (one level above this submodule), which already owns the
``FLY_*`` / ``CXG_*`` conventions and is extended with the ``FLYBASE_*`` platform
vars (see config/paths.sh).

Everything the platform writes at runtime (uploads, run work dirs, Slurm logs,
artifacts) MUST live under a **space-free** ``FLYBASE_DATA_ROOT`` on scratch:
the repo path contains spaces ("1 - Platform") and Slurm jobs die when
``--output``/``--error`` paths contain spaces.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from functools import lru_cache
from pathlib import Path

# Default space-free scratch root; overridable via the FLYBASE_DATA_ROOT env
# (set in the umbrella config/paths.sh). Never defaults under the repo.
DEFAULT_DATA_ROOT = "/orcd/scratch/orcd/012/mabdel03/flybase_data"


def umbrella_paths_sh() -> Path | None:
    """Locate the umbrella ``config/paths.sh`` (two levels above this submodule)."""
    explicit = os.environ.get("FLYBASE_UMBRELLA_PATHS_SH")
    if explicit:
        candidate = Path(explicit)
        return candidate if candidate.exists() else None
    # packages/flybase_shared/flybase_shared/paths.py -> parents[3] = submodule
    # root ("1 - Platform"); its parent is the umbrella Flybase root.
    submodule_root = Path(__file__).resolve().parents[3]
    candidate = submodule_root.parent / "config" / "paths.sh"
    return candidate if candidate.exists() else None


@lru_cache(maxsize=1)
def paths_env() -> dict[str, str]:
    """Return the environment produced by sourcing the umbrella ``config/paths.sh``.

    Falls back to the current process env (plus a DEFAULT_DATA_ROOT) if the shell
    config cannot be located — so the SDK is usable in CI without the umbrella.
    """
    paths_sh = umbrella_paths_sh()
    if paths_sh is None:
        env = dict(os.environ)
        env.setdefault("FLYBASE_DATA_ROOT", DEFAULT_DATA_ROOT)
        return env

    command = f"source {shlex.quote(str(paths_sh))} >/dev/null 2>&1 && env -0"
    completed = subprocess.run(
        ["bash", "-lc", command],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
    )
    env: dict[str, str] = {}
    for item in completed.stdout.split(b"\0"):
        if not item or b"=" not in item:
            continue
        key, value = item.split(b"=", 1)
        env[key.decode()] = value.decode()
    env.setdefault("FLYBASE_DATA_ROOT", DEFAULT_DATA_ROOT)
    return env


def data_root() -> Path:
    """The space-free root under which all runtime artifacts are written.

    Relative values (e.g. ``./data`` in local dev) are resolved against the
    project root so every caller — regardless of CWD — gets the same absolute
    directory.  Absolute values (typical on the cluster — scratch paths set
    via the umbrella ``config/paths.sh``) are returned as-is.
    """
    root = Path(paths_env().get("FLYBASE_DATA_ROOT", DEFAULT_DATA_ROOT))
    if not root.is_absolute():
        # Resolve relative paths against the project root, exactly as
        # config.py's _resolve_path does.  __file__ is
        #   packages/flybase_shared/flybase_shared/paths.py
        # so parents[3] is the project root.
        project_root = Path(__file__).resolve().parents[3]
        root = (project_root / root).resolve()
    return root


def assert_space_free(*paths: os.PathLike[str] | str) -> None:
    """Raise if any path contains a space.

    Load-bearing guard: a Slurm ``--output``/``--error`` (or working dir) path
    with a space silently kills the job on this cluster. Every rendered log/work
    path passes through here before submission.
    """
    for path in paths:
        text = str(path)
        if " " in text:
            raise ValueError(
                f"path contains a space, which kills Slurm jobs on this cluster: {text!r}. "
                "Runtime paths must live under a space-free FLYBASE_DATA_ROOT (scratch)."
            )
