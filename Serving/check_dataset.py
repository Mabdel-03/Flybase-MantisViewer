#!/usr/bin/env python
"""Validate a serve-ready Flybase CELLxGENE AnnData file without loading X."""
from __future__ import annotations

import argparse
from pathlib import Path

import anndata as ad
import numpy as np
import pandas as pd


EXPECTED_OBSM = {"X_umap", "X_tsne", "X_umap_pca"}
CONFIDENCE_COLUMNS = {
    "cell_type_v2_broad_low_confidence",
    "cell_type_v2_fine_low_confidence",
}
SLEEK_EXPECTED_OBS = {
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
}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dataset", type=Path)
    p.add_argument("--profile", choices=["full", "sleek"], default="full")
    # Shape defaults match the canonical v2 object; override after a data refresh
    # (different HVG count, cell subsetting, etc.) instead of editing the script.
    p.add_argument("--expected-n-obs", type=int, default=566254)
    p.add_argument("--expected-n-vars", type=int, default=3000)
    p.add_argument("--expected-raw-genes", type=int, default=15992)
    p.add_argument("--default-color", default="cell_type_v2")
    return p.parse_args()


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    print(f"[check] OK: {message}")


def main() -> None:
    args = parse_args()
    check(args.dataset.exists(), f"dataset exists: {args.dataset}")

    a = ad.read_h5ad(args.dataset, backed="r")
    try:
        check(a.n_obs == args.expected_n_obs,
              f"n_obs is {args.expected_n_obs:,} ({a.n_obs:,})")
        check(a.n_vars == args.expected_n_vars,
              f"X gene count is {args.expected_n_vars:,} ({a.n_vars:,})")
        check(getattr(a.X, "dtype", None) == np.dtype("float32"), "X dtype is float32")
        check(a.raw is not None, ".raw is present")
        check(a.raw.shape[1] == args.expected_raw_genes,
              f".raw has {args.expected_raw_genes:,} genes ({a.raw.shape[1]:,})")
        check(set(a.obsm.keys()) == EXPECTED_OBSM,
              f"only expected 2D embeddings are present: {sorted(a.obsm.keys())}")
        check("cell_type_v2" in a.obs.columns, "cell_type_v2 is present in obs")
        check(args.default_color in a.obs.columns,
              f"default color field is present in obs: {args.default_color}")
        check(isinstance(a.obs[args.default_color].dtype, pd.CategoricalDtype),
              f"default color field is categorical: {args.default_color}")
        for col in sorted(CONFIDENCE_COLUMNS & set(a.obs.columns)):
            check(isinstance(a.obs[col].dtype, pd.CategoricalDtype),
                  f"confidence field is categorical: {col}")
            categories = set(a.obs[col].cat.categories.astype(str))
            expected = {"confident", "low confidence"}
            check(categories == expected,
                  f"confidence field has expected categories: {col}")
        color_keys = [k for k in a.uns.keys() if k.endswith("_colors")]
        for color_key in color_keys:
            col = color_key[: -len("_colors")]
            check(col in a.obs.columns,
                  f"palette uns['{color_key}'] has matching obs['{col}']")
            check(isinstance(a.obs[col].dtype, pd.CategoricalDtype),
                  f"palette obs['{col}'] is categorical")
        if args.profile == "sleek":
            missing = sorted(SLEEK_EXPECTED_OBS - set(a.obs.columns))
            check(not missing, f"sleek obs columns are present (missing={missing})")
            legacy = {
                "cell_type",
                "cell_type_atlas",
                "afca_annotation",
                "fca_annotation",
                "afca_annotation_broad",
            }
            leaked = sorted(legacy & set(a.obs.columns))
            check(not leaked, f"legacy obs columns removed from sleek profile (leaked={leaked})")
        print("[check] dataset validation complete")
    finally:
        a.file.close()


if __name__ == "__main__":
    main()
