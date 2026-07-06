#!/usr/bin/env python
"""
Prep a Flybase annotated .h5ad into a serve-ready copy for cellxgene Annotate.

cellxgene Annotate (`cellxgene launch`) is forgiving: it needs only a matrix in
`X`, at least one `X_`-prefixed embedding in `obsm`, and UNIQUE cell/gene ids.
The strict CZ CELLxGENE *Discover* curation schema (Ensembl ids, ontology terms,
raw integer counts) is NOT required for self-hosting — so we deliberately do not
touch gene symbols or hunt for counts.

What this does (and why), all on a COPY — originals under outputs/ are untouched:
  * var_names_make_unique() on X and on .raw — cellxgene rejects duplicate gene
    names; AFCA fly symbols are mostly unique but a few collide.
  * keep .raw (full ~16k genes) so collaborators can color/search every gene,
    not just the 3,000 HVGs in X. Drop it with --drop-raw if RAM-constrained.
  * drop high-dim embeddings (X_pca, X_harmony are 30-d): cellxgene only plots
    the first 2 dims, so they show up as a meaningless scatter. Keep the real
    2-d embeddings (X_umap, X_tsne, X_umap_pca).
  * coerce NaN in categorical obs to an explicit "unknown" level (NaN colors
    badly / can break the legend).
  * turn v2 low-confidence boolean flags into categorical confidence labels,
    so they are colorable/filterable in CELLxGENE.
  * leave X as-is: it is log1p(normalize_total(1e4)). Diffexp is launched with
    --X-approximate-distribution normal (see run_cellxgene.sh) so the viewer
    does difference-of-log-means rather than silently double-logging.

Usage (from the repo root; quote the spaced bucket dirs):
  python "1 - Platform/Serving/prep_for_cellxgene.py" \
      --in  "0 - Data Prep/outputs/stage3_integrations/variants/sex/fly_annotated.h5ad" \
      --out "1 - Platform/serve/sex/fly_annotated.h5ad"
  # optional: --drop-raw  --keep-obsm X_umap,X_tsne  --title "AFCA - sex"
  # optional UI profile: --obs-profile sleek  (hide legacy/noisy metadata columns)
"""
from __future__ import annotations

import argparse
import os
import sys

import anndata as ad
import numpy as np
import pandas as pd
from scipy import sparse

# 2-d embeddings worth showing in the UI. Anything in obsm NOT listed here and
# with >2 columns is dropped (it would render as a meaningless 2-d slice).
DEFAULT_KEEP_OBSM = ["X_umap", "X_tsne", "X_umap_pca"]

SLEEK_OBS_COLUMNS = [
    "cell_type_v2",
    "cell_type_v2_broad",
    "tissue",
    "sex",
    "age",
    "sex_age",
    "dataset",
    "cell_type_v2_resolution",
    "cell_type_v2_fine",
    "leiden_res0_5",
    "cell_type_v2_broad_low_confidence",
    "cell_type_v2_fine_low_confidence",
    "cell_type_v2_broad_confidence",
    "cell_type_v2_fine_confidence",
]


def _normalize_confidence_flags(a: ad.AnnData) -> None:
    for flag in [
        "cell_type_v2_broad_low_confidence",
        "cell_type_v2_fine_low_confidence",
    ]:
        if flag not in a.obs.columns:
            continue
        s = a.obs[flag]
        if isinstance(s.dtype, pd.CategoricalDtype) and set(s.cat.categories.astype(str)) <= {
            "confident",
            "low confidence",
        }:
            values = s.astype(str).where(~s.isna(), "confident")
        else:
            values = np.where(s.fillna(False).astype(bool),
                              "low confidence", "confident")
        a.obs[flag] = pd.Categorical(
            values,
            categories=["confident", "low confidence"],
            ordered=True,
        )
        display_col = flag.replace("_low_confidence", "_confidence")
        a.obs[display_col] = a.obs[flag]
        print(f"[prep] converted obs['{flag}'] to categorical confidence labels")


def _make_unique(index: pd.Index, what: str) -> pd.Index:
    """anndata's make_unique logic, but report how many we had to rename."""
    if index.is_unique:
        return index
    ad_idx = ad.utils.make_index_unique(pd.Index(index.astype(str)))
    n = int((ad_idx != index.astype(str)).sum())
    print(f"  [{what}] renamed {n} duplicate name(s) to make the index unique")
    return ad_idx


def _apply_obs_profile(a: ad.AnnData, obs_profile: str) -> None:
    if obs_profile == "full":
        return

    keep_cols = [c for c in SLEEK_OBS_COLUMNS if c in a.obs.columns]
    missing = [c for c in SLEEK_OBS_COLUMNS if c not in a.obs.columns]
    if missing:
        print(f"[prep] sleek profile note: missing obs columns skipped: {missing}")
    dropped = [c for c in a.obs.columns if c not in keep_cols]
    a.obs = a.obs.loc[:, keep_cols].copy()
    print(f"[prep] sleek obs profile kept {len(keep_cols)} obs columns; dropped {len(dropped)}")


def prep(in_path: str, out_path: str, keep_obsm: list[str],
         drop_raw: bool, title: str | None, cast_x_float32: bool = False,
         obs_profile: str = "full") -> None:
    print(f"[prep] reading {in_path}")
    a = ad.read_h5ad(in_path)
    print(f"[prep] loaded {a.shape[0]:,} cells x {a.shape[1]:,} genes (X)")

    # --- unique var names on X --------------------------------------------------
    a.var_names = _make_unique(a.var_names, "var")

    # --- .raw: keep (default) with a unique index, or drop ----------------------
    if drop_raw:
        if a.raw is not None:
            print("[prep] dropping .raw (--drop-raw): only the X gene set will be browsable")
            a.raw = None
    elif a.raw is not None:
        r = a.raw.to_adata()
        r.var_names = _make_unique(r.var_names, "raw.var")
        a.raw = r
        print(f"[prep] kept .raw with {r.shape[1]:,} genes (full set, browsable in UI)")
    else:
        print("[prep] note: no .raw present — only the X gene set is browsable")

    # --- unique obs names (cell ids) -------------------------------------------
    a.obs_names = _make_unique(a.obs_names, "obs")

    # --- prune high-dim / unwanted embeddings ----------------------------------
    keep = set(keep_obsm)
    for k in list(a.obsm.keys()):
        ncol = a.obsm[k].shape[1] if a.obsm[k].ndim == 2 else 1
        if k in keep:
            if ncol < 2:
                print(f"[prep] WARNING: kept embedding '{k}' has <2 dims; cellxgene needs 2")
            continue
        print(f"[prep] dropping obsm['{k}'] ({ncol}-d; not in keep list)")
        del a.obsm[k]
    remaining = [k for k in a.obsm.keys()]
    if not remaining:
        sys.exit("[prep] ERROR: no embeddings left in obsm — cellxgene needs at least one X_*")
    ordered_embeddings = []
    for k in keep_obsm:
        if k in a.obsm:
            ordered_embeddings.append((k, a.obsm[k].copy()))
    for k in list(a.obsm.keys()):
        del a.obsm[k]
    for k, value in ordered_embeddings:
        a.obsm[k] = value
    remaining = [k for k in a.obsm.keys()]
    print(f"[prep] embeddings surfaced to UI: {remaining}")

    # --- categorical NaN -> 'unknown' ------------------------------------------
    for c in a.obs.columns:
        s = a.obs[c]
        if s.dtype == object:
            # Cast stray object columns to category FIRST so the NaN fill below
            # also covers them (an object column with NaN would otherwise keep its
            # NaN, since the fill ran only on already-categorical columns).
            a.obs[c] = s.astype("category")
            s = a.obs[c]
        if isinstance(s.dtype, pd.CategoricalDtype):
            if s.isna().any():
                if "unknown" not in s.cat.categories:
                    a.obs[c] = s.cat.add_categories("unknown")
                a.obs[c] = a.obs[c].fillna("unknown")
                print(f"[prep] filled NaN in categorical obs['{c}'] with 'unknown'")

    # --- confidence flags should be colorable in both full and sleek profiles -----
    _normalize_confidence_flags(a)

    # --- optional obs profile for a less cluttered default UI ------------------
    _apply_obs_profile(a, obs_profile)

    # --- prune invalid uns color palettes --------------------------------------
    # cellxgene's /colors endpoint pairs each uns['<col>_colors'] with obs[<col>]
    # and uses the .cat accessor — which 500s if <col> is missing or not a
    # category (e.g. a bool flag). Drop any palette whose obs column is absent or
    # non-categorical so the viewer loads. (Symptom otherwise: "error loading
    # cellxgene" + AttributeError: Can only use .cat accessor with a 'category'.)
    for ck in [k for k in a.uns.keys() if k.endswith("_colors")]:
        col = ck[: -len("_colors")]
        if col not in a.obs.columns:
            del a.uns[ck]
            print(f"[prep] dropped orphan palette uns['{ck}'] (no obs['{col}'])")
        elif not isinstance(a.obs[col].dtype, pd.CategoricalDtype):
            del a.uns[ck]
            print(f"[prep] dropped palette uns['{ck}'] (obs['{col}'] is "
                  f"{a.obs[col].dtype}, not category)")

    # --- optional: cast a dense float64 X to float32 (halves RAM, no real loss) -
    # The v2 object stores X as dense float64 (~13.6 GB in RAM); float32 ~6.8 GB.
    # X is log1p+scaled, so float32 precision is ample. .raw is left untouched.
    if cast_x_float32:
        if sparse.issparse(a.X):
            if a.X.dtype != np.float32:
                a.X = a.X.astype(np.float32)
                print("[prep] cast sparse X to float32")
        elif getattr(a.X, "dtype", None) != np.float32:
            a.X = np.asarray(a.X, dtype=np.float32)
            print("[prep] cast dense X float64 -> float32 (RAM footprint halved)")
        else:
            print("[prep] X already float32; no cast needed")

    # --- optional title (shown in the viewer top bar) --------------------------
    if title:
        a.uns["title"] = title

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    print(f"[prep] writing {out_path}")
    a.write_h5ad(out_path)
    sz = os.path.getsize(out_path) / 1e9
    print(f"[prep] done. {out_path} ({sz:.2f} GB). "
          f"{a.shape[0]:,} cells, X has {a.shape[1]:,} genes"
          + (f", .raw has {a.raw.shape[1]:,} genes" if a.raw is not None else ""))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--in", dest="in_path", required=True, help="source annotated .h5ad")
    p.add_argument("--out", dest="out_path", required=True, help="serve-ready .h5ad to write")
    p.add_argument("--keep-obsm", default=",".join(DEFAULT_KEEP_OBSM),
                   help=f"comma-list of obsm embeddings to keep (default: {','.join(DEFAULT_KEEP_OBSM)})")
    p.add_argument("--drop-raw", action="store_true",
                   help="drop .raw to save RAM (only the X gene set stays browsable)")
    p.add_argument("--cast-x-float32", action="store_true",
                   help="cast a dense float64 X to float32 (halves RAM; recommended for the v2 object)")
    p.add_argument("--obs-profile", choices=["full", "sleek"], default="full",
                   help="obs metadata profile to write: full preserves all obs columns; sleek keeps primary UI fields")
    p.add_argument("--title", default=None, help="title shown in the viewer top bar")
    args = p.parse_args()

    keep_obsm = [x.strip() for x in args.keep_obsm.split(",") if x.strip()]
    prep(args.in_path, args.out_path, keep_obsm, args.drop_raw, args.title,
         cast_x_float32=args.cast_x_float32, obs_profile=args.obs_profile)


if __name__ == "__main__":
    main()
