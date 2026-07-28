"""viewer_prep stage — produce a viewer-ready AnnData copy (§10.12 / §11.2).

Operates on a COPY so the analysis object is never mutated. Ensures unique names,
keeps only 2-D embeddings, cleans categoricals (no NaN labels), casts X to
float32, and sets viewer ``uns`` (title/default_embedding/default_color). This is
the SDK-native prep; the ``flybase_viewer`` package (Step 5) additionally wraps
the existing ``Serving/prep_for_cellxgene.py`` for the full CELLxGENE contract.
"""

from __future__ import annotations

from typing import Any

from .base import StageConfig, register_stage


@register_stage("viewer_prep")
def viewer_prep(adata: Any, cfg: StageConfig) -> Any:
    import numpy as np
    import pandas as pd

    v = adata.copy()
    v.obs_names_make_unique()
    v.var_names_make_unique()

    # Keep only 2-D embeddings (what the viewer can plot); drop high-d reps.
    # cellxgene renders them more smoothly as float32 numpy arrays.
    for key in list(v.obsm.keys()):
        arr = v.obsm[key]
        if getattr(arr, "ndim", 2) != 2 or arr.shape[1] != 2:
            del v.obsm[key]
        else:
            v.obsm[key] = np.asarray(arr, dtype=np.float32)

    # Clean categoricals: no NaN labels (cellxgene rejects them).
    for col in v.obs.columns:
        s = v.obs[col]
        if isinstance(s.dtype, pd.CategoricalDtype) or s.dtype == object:
            filled = s.astype("object").where(pd.notna(s), "unknown")
            v.obs[col] = pd.Categorical(filled.astype(str))

    # Cast dense X to float32 if safe.
    if hasattr(v.X, "dtype") and v.X.dtype == np.float64:
        v.X = v.X.astype(np.float32)

    default_color = "cell_type" if "cell_type" in v.obs else None
    default_embedding = "X_umap" if "X_umap" in v.obsm else (next(iter(v.obsm), None))
    v.uns["title"] = cfg.params.get("title", "Flybase dataset")
    v.uns["default_embedding"] = default_embedding
    v.uns["default_color"] = default_color

    print(f"[viewer_prep] embeddings={list(v.obsm)} default_color={default_color}")
    return v


if __name__ == "__main__":  # pragma: no cover
    from .base import stage_main

    raise SystemExit(stage_main("viewer_prep"))
