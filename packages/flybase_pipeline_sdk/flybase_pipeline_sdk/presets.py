"""Preset resolution — the species-agnostic replacement for ROSMAP's two-cohort
variant system.

ROSMAP keyed all biology on ``dataset in {tsai, dejager}`` and namespaced outputs
by ``TSAI_/DEJAGER_`` env prefixes (rosmap_tx.config@0fe39f7). Here every
biological choice — organism, assay, QC gene-role patterns, batch key, marker
set — lives in ``configs/presets/*.yaml``. A resolved preset is
``deep_merge(_base.yaml, <preset>.yaml)`` optionally with a per-run override
layer on top. Core SDK code reads the resolved dict; it never sees the words
``Tsai``/``ROSMAP``/``derived_batch`` (validate.check_no_core_leakage enforces).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from flybase_shared.configio import config_dir, deep_merge, load_yaml_path

BASE_PRESET = "_base"


def presets_dir(root: Path | str | None = None) -> Path:
    return (Path(root) if root else config_dir()) / "presets"


def _preset_path(preset_id: str, root: Path | None = None) -> Path:
    return presets_dir(root) / f"{preset_id}.yaml"


def available_presets(root: Path | None = None) -> list[str]:
    """List preset ids (files under configs/presets/, excluding ``_base``)."""
    d = presets_dir(root)
    if not d.exists():
        return []
    return sorted(
        p.stem for p in d.glob("*.yaml") if p.stem != BASE_PRESET and not p.stem.startswith(".")
    )


def load_base(root: Path | None = None) -> dict[str, Any]:
    return load_yaml_path(_preset_path(BASE_PRESET, root))


def resolve_preset(
    preset_id: str,
    *,
    overrides: dict[str, Any] | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Return the fully-merged config for ``preset_id``.

    Layering (later wins): ``_base.yaml`` → ``<preset_id>.yaml`` → ``overrides``
    (a per-run tweak from the plan request, e.g. a chosen batch key). ``custom``
    is just ``_base`` with the neutral defaults, so ``resolve_preset("custom")``
    is the organism-free starting point that requires organism/reference to be
    supplied via ``overrides``.
    """
    base = load_base(root)
    if preset_id == "custom" or preset_id == BASE_PRESET:
        merged = base
    else:
        path = _preset_path(preset_id, root)
        if not path.exists():
            valid = ", ".join(["custom", *available_presets(root)])
            raise ValueError(f"unknown preset {preset_id!r}; valid: {valid}")
        merged = deep_merge(base, load_yaml_path(path))
    merged = deep_merge(merged, overrides)
    merged["preset_id"] = preset_id
    return merged


def organism_qc_defaults(organism: str, root: Path | None = None) -> dict[str, Any]:
    """Fallback QC gene-role patterns for an organism when a preset leaves them null.

    Sourced from configs/organism_qc_defaults.yaml. Fly has no ``MT-`` prefix
    (its mito genes are ``mt:CoI`` …) and no hemoglobin — so a naive human
    default would silently compute ``pct_counts_mt = 0``; this table prevents that.
    """
    path = (Path(root) if root else config_dir()) / "organism_qc_defaults.yaml"
    if not path.exists():
        return {}
    table = load_yaml_path(path).get("organisms", {})
    return table.get(organism, {})
