"""Import-wrappers over the existing Serving/ prep + sidecar scripts.

Reuse-in-place (Build_Plan §1.7, Agent 11): the working ``prep_for_cellxgene.py``
and ``build_minimal_umap_sidecar.py`` are imported as functions rather than
rewritten. Both need anndata, so this module is heavy and imported lazily — only
inside the viewer-prep stage / a viewer-prep Slurm job, never in the light API.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType


def _serving_dir() -> Path:
    # packages/flybase_viewer/flybase_viewer/legacy_serving_adapter.py -> repo/Serving
    return Path(__file__).resolve().parents[3] / "Serving"


def _load(module_name: str, filename: str) -> ModuleType:
    """Load a Serving/*.py script as a module (it has no package)."""
    path = _serving_dir() / filename
    spec = importlib.util.spec_from_file_location(f"_flybase_serving_{module_name}", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def prep_viewer_h5ad(
    in_path: str,
    out_path: str,
    *,
    keep_obsm: list[str] | None = None,
    drop_raw: bool = False,
    cast_x_float32: bool = True,
    obs_profile: str = "full",
    title: str | None = None,
) -> str:
    """Produce a serve-ready viewer H5AD copy via Serving/prep_for_cellxgene.prep."""
    prep_mod = _load("prep", "prep_for_cellxgene.py")
    keep = keep_obsm if keep_obsm is not None else list(getattr(prep_mod, "DEFAULT_KEEP_OBSM", ["X_umap"]))
    prep_mod.prep(
        in_path=in_path,
        out_path=out_path,
        keep_obsm=keep,
        drop_raw=drop_raw,
        cast_x_float32=cast_x_float32,
        obs_profile=obs_profile,
        title=title,
    )
    return out_path


def build_sidecar(
    viewer_h5ad: str,
    out_dir: str,
    *,
    embedding: str = "umap",
    default_color: str = "cell_type",
    stain_fields: str = "cell_type",
    subset_fields: str = "cell_type",
) -> str:
    """Build the WebGL sidecar via Serving/build_minimal_umap_sidecar."""
    sc_mod = _load("sidecar", "build_minimal_umap_sidecar.py")
    argv = [
        viewer_h5ad, "--out-dir", out_dir, "--embedding", embedding,
        "--default-color", default_color, "--stain-fields", stain_fields,
        "--subset-fields", subset_fields,
    ]
    sc_mod.build(sc_mod.parse_args(argv))
    return out_dir
