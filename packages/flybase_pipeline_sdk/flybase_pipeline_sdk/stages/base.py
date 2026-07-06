"""Stage contract, registry, and the in-process chain runner.

A stage is ``fn(adata, StageConfig) -> adata``. Stages register themselves with
``@register_stage("name")``. The API's in-process runner (tiny-fixture path) calls
``run_chain`` to thread one AnnData through a list of stages; the Slurm path runs
each stage as its own process via the ``--stage-config JSON`` __main__ (see
``stage_main``). Either way the stage body is identical.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# adata is typed as Any to avoid importing anndata at module import time.
StageFn = Callable[[Any, "StageConfig"], Any]

STAGE_REGISTRY: dict[str, StageFn] = {}


@dataclass
class StageConfig:
    """Everything a stage needs, derived from the resolved preset + run context.

    ``preset`` is the fully-merged preset dict (organism/qc/normalization/...).
    ``params`` holds run-specific decisions (e.g. a confirmed ``n_pcs``).
    """

    stage: str
    preset: dict[str, Any] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    input_h5ad: str | None = None
    output_h5ad: str | None = None
    artifacts_dir: str | None = None

    # --- convenience accessors into the preset ---
    @property
    def qc(self) -> dict[str, Any]:
        return self.preset.get("qc", {})

    @property
    def normalization(self) -> dict[str, Any]:
        return self.preset.get("normalization", {})

    @property
    def clustering(self) -> dict[str, Any]:
        return self.preset.get("clustering", {})

    @property
    def integration(self) -> dict[str, Any]:
        return self.preset.get("integration", {})

    @property
    def annotation(self) -> dict[str, Any]:
        return self.preset.get("annotation", {})

    @property
    def doublets(self) -> dict[str, Any]:
        return self.preset.get("doublets", {})

    @property
    def organism(self) -> str | None:
        return self.preset.get("organism")

    def artifact(self, name: str) -> Path:
        base = Path(self.artifacts_dir) if self.artifacts_dir else Path.cwd()
        base.mkdir(parents=True, exist_ok=True)
        return base / name

    @classmethod
    def from_json(cls, path: str | Path) -> "StageConfig":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(**data)


def register_stage(name: str) -> Callable[[StageFn], StageFn]:
    def deco(fn: StageFn) -> StageFn:
        if name in STAGE_REGISTRY:
            raise ValueError(f"stage {name!r} already registered")
        STAGE_REGISTRY[name] = fn
        return fn

    return deco


def get_stage(name: str) -> StageFn:
    if name not in STAGE_REGISTRY:
        raise KeyError(f"unknown stage {name!r}; known: {', '.join(sorted(STAGE_REGISTRY))}")
    return STAGE_REGISTRY[name]


def run_chain(adata: Any, stage_names: list[str], config: StageConfig) -> Any:
    """Thread ``adata`` through the named stages in order, in-process."""
    for name in stage_names:
        stage_cfg = StageConfig(
            stage=name, preset=config.preset, params=config.params,
            artifacts_dir=config.artifacts_dir,
        )
        adata = get_stage(name)(adata, stage_cfg)
    return adata


def stage_main(name: str, argv: list[str] | None = None) -> int:
    """__main__ helper: read the h5ad + stage-config JSON, run one stage, write out."""
    import anndata as ad

    parser = argparse.ArgumentParser(description=f"Flybase stage: {name}")
    parser.add_argument("--stage-config", required=True, help="Path to the stage-config JSON.")
    args = parser.parse_args(argv)
    cfg = StageConfig.from_json(args.stage_config)
    cfg.stage = name
    if not cfg.input_h5ad or not cfg.output_h5ad:
        parser.error("stage-config must provide input_h5ad and output_h5ad")
    adata = ad.read_h5ad(cfg.input_h5ad)
    adata = get_stage(name)(adata, cfg)
    adata.write_h5ad(cfg.output_h5ad)
    print(f"[stage:{name}] wrote {cfg.output_h5ad}")
    return 0
