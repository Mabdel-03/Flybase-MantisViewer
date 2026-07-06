"""validate_input stage — cheap structural checks before any heavy processing.

Ensures the AnnData has usable obs/var, unique names, and a count-like matrix,
and stamps intake provenance into ``uns['flybase_intake']`` (Build_Plan §10.4).
"""

from __future__ import annotations

from typing import Any

from .base import StageConfig, register_stage


@register_stage("validate_input")
def validate_input(adata: Any, cfg: StageConfig) -> Any:
    import numpy as np

    problems: list[str] = []
    if adata.n_obs == 0 or adata.n_vars == 0:
        problems.append(f"empty AnnData: shape={adata.shape}")
    adata.obs_names_make_unique()
    adata.var_names_make_unique()

    # Ensure a counts layer exists for downstream normalization (§10.4 convention).
    if "counts" not in adata.layers:
        X = adata.X
        data = X.data if hasattr(X, "data") else np.asarray(X)
        looks_integer = bool(np.all(np.equal(np.mod(data[: min(len(data), 10000)], 1), 0)))
        if looks_integer:
            adata.layers["counts"] = adata.X.copy()
        else:
            problems.append("no layers['counts'] and X is not count-like; declare the count layer")

    adata.uns.setdefault("flybase_intake", {})
    adata.uns["flybase_intake"].update(
        {"organism": cfg.organism, "n_obs": int(adata.n_obs), "n_vars": int(adata.n_vars),
         "validation_problems": problems}
    )
    if problems:
        # Surface but don't crash — the planner/UI decides whether to proceed.
        print(f"[validate_input] WARNING: {problems}")
    else:
        print(f"[validate_input] ok: {adata.shape}")
    return adata


if __name__ == "__main__":  # pragma: no cover
    from .base import stage_main

    raise SystemExit(stage_main("validate_input"))
