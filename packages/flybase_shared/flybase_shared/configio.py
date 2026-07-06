"""YAML config IO + deep-merge.

Derived from rosmap_tx.config@0fe39f7 (load_yaml / yaml_sha256 / expand_vars /
deep_merge lifted almost verbatim). The ROSMAP-specific pieces — the
``DATASET_DIRS={tsai,dejager}`` registry, the ``TSAI_/DEJAGER_`` env-var
prefixing, and the two-cohort variant resolution — are intentionally NOT ported;
preset resolution lives in ``flybase_pipeline_sdk.presets`` and is keyed on
``preset_id`` instead. The one structural change from ROSMAP is ``config_dir()``:
instead of ``Path(__file__).parents[2] / "config"`` (which assumes a fixed repo
depth), the Flybase config dir is resolved from ``FLYBASE_CONFIG_DIR`` with a
package-relative ``configs/`` fallback, because the API process does not live at
a fixed depth above the config.
"""

from __future__ import annotations

import copy
import hashlib
import os
import re
from pathlib import Path
from typing import Any

import yaml

# The four preset/registry YAMLs whose bytes are fingerprinted into every run
# manifest for reproducibility (Build_Plan §26.2). Callers may override.
DEFAULT_FINGERPRINT_FILES = [
    "slurm_profiles.yaml",
    "references.example.yaml",
    "organism_qc_defaults.yaml",
]


def config_dir() -> Path:
    """Resolve the platform config directory (the submodule ``configs/``).

    Order: explicit ``FLYBASE_CONFIG_DIR`` env → package-relative ``configs/``
    (``.../1 - Platform/configs``). Never uses a fixed ``parents[N]`` depth.
    """
    env_dir = os.environ.get("FLYBASE_CONFIG_DIR")
    if env_dir:
        return Path(env_dir)
    # packages/flybase_shared/flybase_shared/configio.py -> up 3 = repo root.
    return Path(__file__).resolve().parents[3] / "configs"


def load_yaml(name: str, *, root: Path | None = None) -> dict[str, Any]:
    """Load ``<config_dir>/name`` as a YAML mapping (empty file -> ``{}``)."""
    path = (root or config_dir()) / name
    with path.open("r", encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle) or {}
    if not isinstance(loaded, dict):
        raise TypeError(f"{path} must contain a YAML mapping, got {type(loaded).__name__}")
    return loaded


def load_yaml_path(path: Path) -> dict[str, Any]:
    """Load an arbitrary YAML file (not under the config dir) as a mapping."""
    with Path(path).open("r", encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle) or {}
    if not isinstance(loaded, dict):
        raise TypeError(f"{path} must contain a YAML mapping, got {type(loaded).__name__}")
    return loaded


def yaml_sha256(names: list[str] | None = None, *, root: Path | None = None) -> dict[str, str]:
    """Return ``{relative_path: sha256}`` for the given config files that exist."""
    base = root or config_dir()
    names = names or DEFAULT_FINGERPRINT_FILES
    hashes: dict[str, str] = {}
    for name in names:
        path = base / name
        if path.exists():
            hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def deep_merge(base: dict[str, Any], override: dict[str, Any] | None) -> dict[str, Any]:
    """Recursively merge ``override`` into a deep copy of ``base``.

    Nested dicts merge; scalars and lists from ``override`` replace. ``base`` is
    never mutated. This is the heart of the preset/override system — an organism
    preset is ``deep_merge(_base, preset)`` and a per-run tweak is another layer.
    """
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


_VAR_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")


def expand_vars(value: str, env: dict[str, str]) -> str:
    """Expand ``$VAR`` / ``${VAR}`` in ``value`` using ``env`` (unknown -> left as-is)."""

    def repl(match: re.Match[str]) -> str:
        key = match.group(1) or match.group(2)
        return env.get(key, match.group(0))

    return _VAR_PATTERN.sub(repl, value)
