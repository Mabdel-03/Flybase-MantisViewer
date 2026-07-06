"""In-process stage runner — the tiny-fixture / local execution path.

Threads one AnnData through the enabled processing stages of a ProcessingPlan,
in-process (no Slurm). This is what makes "one tiny fixture completes end-to-end
locally" achievable (Build_Plan §21 Phase 1). The real-scale path renders the
same stages as Slurm jobs (Step 6); the stage bodies are identical.

Only the compute stages run here; validate/write/register/viewer_prep are handled
explicitly so the caller controls IO. Stages absent from the registry (Cell
Ranger, CellBender, doublets-R) are skipped in-process and left to the HPC path.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .presets import resolve_preset
from .stages.base import STAGE_REGISTRY, StageConfig

# Stages the in-process runner can execute (pure-Python scanpy bodies).
IN_PROCESS_STAGES = {
    "validate_input",
    "qc_metrics",
    "qc_filter",
    "normalization_hvg_pca",
    "batch_integration",
    "neighbors_clustering_umap",
    "marker_annotation",
    "viewer_prep",
}


def run_plan_in_process(
    adata: Any,
    plan: Any,
    *,
    params: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
    artifacts_dir: str | Path | None = None,
    config_root: Path | str | None = None,
) -> Any:
    """Run the enabled, in-process-capable stages of ``plan`` over ``adata``.

    Returns the ANALYSIS object (stops before ``viewer_prep``); callers run
    ``viewer_prep`` separately so the analysis object is never mutated. ``overrides``
    must be the same per-run preset overrides used to build the plan, so execution
    reproduces plan-time parameters exactly.
    """
    preset = resolve_preset(plan.preset_id, overrides=overrides, root=config_root)
    cfg = StageConfig(
        stage="", preset=preset, params=params or {},
        artifacts_dir=str(artifacts_dir) if artifacts_dir else None,
    )
    for stage in plan.stages:
        if not stage.enabled:
            continue
        name = stage.name
        if name == "viewer_prep" or name not in IN_PROCESS_STAGES:
            continue
        if name not in STAGE_REGISTRY:
            continue
        adata = STAGE_REGISTRY[name](
            adata,
            StageConfig(stage=name, preset=preset, params=params or {},
                        artifacts_dir=cfg.artifacts_dir),
        )
    return adata
