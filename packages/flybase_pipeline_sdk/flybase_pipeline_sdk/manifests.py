"""Run-manifest provenance.

Lifted from rosmap_tx.manifest@0fe39f7 (git_state / command_string /
write_run_manifest) and extended for Build_Plan §27: adds ``processing_job_id``,
per-file ``sha256``, a ``biology{}`` block, and — the §26.2 gap ROSMAP left open —
**resolved** software versions captured at runtime (ROSMAP recorded only env
names, so two runs months apart could silently use different scanpy/decoupler).
"""

from __future__ import annotations

import hashlib
import json
import shlex
import subprocess
import sys
import time
from importlib import metadata
from pathlib import Path
from typing import Any

MANIFEST_VERSION = "flybase_run_manifest_v1"

# Packages whose *resolved* versions we fingerprint into every manifest. Missing
# packages (e.g. scanpy absent in the light API env) are simply omitted.
_TRACKED_PACKAGES = [
    "flybase-shared",
    "scanpy",
    "anndata",
    "harmonypy",
    "decoupler",
    "scikit-misc",
    "numpy",
    "pandas",
    "scipy",
]


def _git(root: Path, *args: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=root,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
    return completed.stdout.strip()


def git_state(root: Path) -> dict[str, Any]:
    status = _git(root, "status", "--short")
    return {
        "commit": _git(root, "rev-parse", "HEAD"),
        "branch": _git(root, "branch", "--show-current"),
        "dirty": None if status is None else bool(status),
    }


def command_string(command: list[str]) -> str:
    return " ".join(shlex.quote(part) for part in command)


def resolved_versions(packages: list[str] | None = None) -> dict[str, str]:
    """Return ``{package: installed_version}`` for the tracked packages present."""
    out: dict[str, str] = {"python": sys.version.split()[0]}
    for name in packages or _TRACKED_PACKAGES:
        try:
            out[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            continue
    return out


def sha256_file(path: Path, *, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def write_run_manifest(
    output_dir: Path,
    *,
    stage: str,
    preset_id: str,
    command: list[str],
    parameters: dict[str, Any],
    inputs: dict[str, Any],
    outputs: dict[str, Any],
    biology: dict[str, Any],
    config_sha256: dict[str, str] | None = None,
    processing_job_id: str | None = None,
    repo_root: Path | None = None,
) -> Path:
    """Write ``<output_dir>/run_manifest.json`` and return its path."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = output_dir / "run_manifest.json"
    payload = {
        "run_manifest_version": MANIFEST_VERSION,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "processing_job_id": processing_job_id,
        "stage": str(stage),
        "preset_id": preset_id,
        "biology": biology,
        "command": command_string(command),
        "argv": sys.argv,
        "git": git_state(repo_root or Path(__file__).resolve().parents[3]),
        "config_sha256": config_sha256 or {},
        "software": resolved_versions(),
        "inputs": inputs,
        "outputs": outputs,
        "parameters": parameters,
    }
    manifest_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest_path
