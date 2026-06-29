#!/usr/bin/env python
"""Build compact metadata sidecars for the Flybase minimal UMAP UI."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import anndata as ad
import numpy as np
import pandas as pd


MISSING_CODE = 65535

FIELD_LABELS = {
    "cell_type_v2": "Cell type",
    "cell_type_v2_broad": "Broad cell type",
    "cell_type_v2_fine": "Fine cell type",
    "cell_type_v2_resolution": "Annotation resolution",
    "cell_type_v2_broad_confidence": "Broad confidence",
    "cell_type_v2_fine_confidence": "Fine confidence",
    "leiden_res0_2": "Leiden 0.2",
    "leiden_res0_5": "Leiden 0.5",
    "leiden_res1": "Leiden 1.0",
    "sex_age": "Sex + age",
}

BASE_PALETTE = [
    "#1f77b4", "#ff7f0e", "#279e68", "#d62728", "#9467bd", "#8c564b",
    "#e377c2", "#7f7f7f", "#bcbd22", "#17becf", "#aec7e8", "#ffbb78",
    "#98df8a", "#ff9896", "#c5b0d5", "#c49c94", "#f7b6d2", "#c7c7c7",
    "#dbdb8d", "#9edae5", "#393b79", "#637939", "#8c6d31", "#843c39",
    "#7b4173", "#3182bd", "#31a354", "#756bb1", "#636363", "#e6550d",
    "#969696", "#6baed6", "#74c476", "#9e9ac8", "#fd8d3c", "#bdbdbd",
]


def split_fields(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_")


def field_label(field: str) -> str:
    if field in FIELD_LABELS:
        return FIELD_LABELS[field]
    return field.removeprefix("cell_type_v2_").replace("_", " ")


def embedding_key(name: str) -> str:
    name = name.strip()
    return name if name.startswith("X_") else f"X_{name}"


def browser_embedding_name(name: str) -> str:
    return name.removeprefix("X_")


def normalize_embedding(embedding: np.ndarray) -> np.ndarray:
    arr = np.asarray(embedding, dtype=np.float32)
    if arr.ndim != 2 or arr.shape[1] < 2:
        raise ValueError(f"embedding must be n_obs x >=2, got shape {arr.shape}")
    arr = arr[:, :2]
    if not np.isfinite(arr).all():
        raise ValueError("embedding contains non-finite values")
    mins = np.nanmin(arr, axis=0)
    maxs = np.nanmax(arr, axis=0)
    scale = float(np.nanmax(maxs - mins))
    if scale <= 0:
        raise ValueError("embedding has zero extent")
    normalized = (arr - mins) / scale
    normalized += 0.5 - ((maxs - mins) / scale / 2)
    return normalized.astype("<f4", copy=False)


def fallback_colors(n: int) -> list[str]:
    colors = []
    for i in range(n):
        if i < len(BASE_PALETTE):
            colors.append(BASE_PALETTE[i])
        else:
            hue = (i * 137.508) % 360.0
            colors.append(f"hsl({hue:.1f}, 62%, 55%)")
    return colors


def colors_for_field(adata: ad.AnnData, field: str, categories: list[str]) -> list[str]:
    key = f"{field}_colors"
    raw = adata.uns.get(key)
    if raw is not None and len(raw) == len(categories):
        return [str(color) for color in raw]
    return fallback_colors(len(categories))


def categorical_codes(series: pd.Series) -> tuple[list[str], np.ndarray, list[int]]:
    if not isinstance(series.dtype, pd.CategoricalDtype):
        raise TypeError(f"obs['{series.name}'] is {series.dtype}, expected category")
    categories = [str(value) for value in series.cat.categories]
    if len(categories) >= MISSING_CODE:
        raise ValueError(f"obs['{series.name}'] has too many categories for uint16 codes")
    raw_codes = series.cat.codes.to_numpy()
    codes = np.where(raw_codes < 0, MISSING_CODE, raw_codes).astype("<u2", copy=False)
    present = raw_codes[raw_codes >= 0]
    counts = np.bincount(present, minlength=len(categories)).astype(int).tolist()
    return categories, codes, counts


def build(args: argparse.Namespace) -> None:
    h5ad_path = Path(args.h5ad).resolve()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    stain_fields = split_fields(args.stain_fields)
    subset_fields = split_fields(args.subset_fields)
    fields = list(dict.fromkeys(stain_fields + subset_fields))

    adata = ad.read_h5ad(h5ad_path, backed="r")
    key = embedding_key(args.embedding)
    if key not in adata.obsm:
        raise KeyError(f"{key!r} not present in obsm; available: {list(adata.obsm.keys())}")

    xy = normalize_embedding(adata.obsm[key])
    embedding_name = browser_embedding_name(key)
    xy_file = f"{embedding_name}.float32.bin"
    xy.tofile(out_dir / xy_file)

    field_schema = {}
    skipped = []
    for field in fields:
        # Skip-with-warning rather than crash: a configured stain/subset field may
        # be absent (e.g. a --obs-profile sleek copy drops leiden_res0_2/res1) or
        # non-categorical (a numeric/bool column). Dropping it keeps the sidecar
        # buildable; the UI simply offers one fewer staining/subset option. This
        # mirrors the lenient palette-pruning in prep_for_cellxgene.py.
        if field not in adata.obs:
            skipped.append(f"{field} (absent)")
            continue
        if not isinstance(adata.obs[field].dtype, pd.CategoricalDtype):
            skipped.append(f"{field} ({adata.obs[field].dtype}, not categorical)")
            continue
        categories, codes, counts = categorical_codes(adata.obs[field])
        code_file = f"{safe_name(field)}.uint16.bin"
        codes.tofile(out_dir / code_file)
        field_schema[field] = {
            "label": field_label(field),
            "type": "categorical",
            "categories": categories,
            "counts": counts,
            "colors": colors_for_field(adata, field, categories),
            "codeFile": code_file,
            "codeDtype": "uint16",
            "missingCode": MISSING_CODE,
        }
    if skipped:
        print(f"[sidecar] skipped {len(skipped)} field(s): {', '.join(skipped)}", file=sys.stderr)
    if not field_schema:
        raise ValueError(
            "no usable categorical stain/subset fields found in obs; "
            "check --stain-fields / --subset-fields against the dataset"
        )

    schema = {
        "version": 1,
        "source": str(h5ad_path),
        "nObs": int(adata.n_obs),
        "defaultEmbedding": embedding_name,
        "defaultColor": args.default_color,
        "stainFields": [field for field in stain_fields if field in field_schema],
        "subsetFields": [field for field in subset_fields if field in field_schema],
        "embeddings": {
            embedding_name: {
                "label": embedding_name.upper(),
                "file": xy_file,
                "dtype": "float32",
                "shape": [int(adata.n_obs), 2],
                "normalized": True,
            }
        },
        "fields": field_schema,
    }
    schema_path = out_dir / "minimal_schema.json"
    schema_path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    data_bytes = xy.nbytes + sum((out_dir / field_schema[field]["codeFile"]).stat().st_size for field in field_schema)
    print(
        "[sidecar] wrote "
        f"{len(field_schema)} fields, {adata.n_obs:,} cells, {data_bytes / 1024 / 1024:.1f} MiB "
        f"to {out_dir}"
    )


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("h5ad", help="Serve-ready h5ad file")
    parser.add_argument("--out-dir", required=True, help="Directory for minimal_schema.json and binary arrays")
    parser.add_argument("--embedding", default="umap", help="Embedding to export, with or without X_ prefix")
    parser.add_argument("--default-color", default="cell_type_v2")
    parser.add_argument("--stain-fields", required=True)
    parser.add_argument("--subset-fields", required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    try:
        build(parse_args(sys.argv[1:] if argv is None else argv))
    except Exception as exc:  # noqa: BLE001 - CLI should print concise failure
        print(f"[sidecar] ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
