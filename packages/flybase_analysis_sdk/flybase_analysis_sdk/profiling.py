"""Fast H5AD and tabular-metadata profiling without loading expression matrices."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any


SAMPLE_NAMES = (
    "sample_id",
    "sample",
    "donor_id",
    "donor",
    "patient_id",
    "subject_id",
    "replicate_id",
)
CELL_TYPE_NAMES = ("cell_type", "celltype", "cell_type_v2", "annotation", "cell_annotation")


def _decode(value: Any) -> Any:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if hasattr(value, "item"):
        try:
            return value.item()
        except ValueError:
            pass
    return value


def _fingerprint(path: Path) -> str:
    stat = path.stat()
    digest = hashlib.sha256(f"{stat.st_size}:{stat.st_mtime_ns}".encode())
    with path.open("rb") as handle:
        digest.update(handle.read(1024 * 1024))
        if stat.st_size > 1024 * 1024:
            handle.seek(max(0, stat.st_size - 1024 * 1024))
            digest.update(handle.read(1024 * 1024))
    return digest.hexdigest()


def _infer_gene_namespace(values: list[str]) -> str:
    identifiers = [str(value).split(".", 1)[0] for value in values if str(value)]
    if not identifiers:
        return "unknown"
    ensembl = sum(value.upper().startswith(("ENSG", "ENSMUSG", "ENSDARG")) for value in identifiers)
    fbgn = sum(value.startswith("FBgn") for value in identifiers)
    threshold = max(1, int(len(identifiers) * 0.8))
    if ensembl >= threshold:
        return "ensembl"
    if fbgn >= threshold:
        return "fbgn"
    if all(" " not in value and len(value) <= 80 for value in identifiers):
        return "symbol"
    return "mixed"


def _matrix_node_profile(node: Any) -> dict[str, Any]:
    import h5py
    import numpy as np

    dataset = node
    shape = getattr(node, "shape", None)
    if isinstance(node, h5py.Group):
        dataset = node.get("data")
        shape = tuple(int(v) for v in node.attrs.get("shape", (0, 0)))
    if dataset is None:
        return {"shape": list(shape or ()), "dtype": "unknown", "integer_like": False}
    n = int(min(getattr(dataset, "size", 0), 20000))
    if n:
        if getattr(dataset, "ndim", 1) == 1:
            values = dataset[:n]
        else:
            rows = max(1, min(dataset.shape[0], 32))
            cols = max(1, min(dataset.shape[1], max(1, n // rows)))
            values = dataset[:rows, :cols]
        values = np.asarray(values)
        finite = bool(np.isfinite(values).all())
        nonnegative = bool((values >= 0).all())
        integer_like = bool(
            finite and nonnegative and np.allclose(values, np.rint(values), atol=1e-6)
        )
    else:
        finite = nonnegative = integer_like = True
    return {
        "shape": list(shape or getattr(dataset, "shape", ())),
        "dtype": str(dataset.dtype),
        "finite": finite,
        "nonnegative": nonnegative,
        "integer_like": integer_like,
    }


def _read_obs_column(node: Any) -> tuple[list[Any], str]:
    import h5py

    if isinstance(node, h5py.Group) and "codes" in node and "categories" in node:
        categories = [_decode(v) for v in node["categories"][:]]
        codes = node["codes"][:]
        return [None if int(code) < 0 else categories[int(code)] for code in codes], "categorical"
    if isinstance(node, h5py.Dataset):
        values = [_decode(v) for v in node[:]]
        kind = "numeric" if node.dtype.kind in "iufb" else "string"
        return values, kind
    return [], "unknown"


def profile_h5ad(
    path: str | Path,
    *,
    organism: str = "unknown",
    gene_id_namespace: str = "unknown",
) -> dict[str, Any]:
    import h5py
    import numpy as np

    source = Path(path).expanduser().resolve()
    if not source.is_file():
        return {
            "analysis_h5ad_available": False,
            "path": str(source),
            "organism": organism,
            "errors": [f"analysis H5AD not found: {source}"],
            "valid_count_sources": [],
            "obs_fields": [],
            "sample_key_candidates": [],
            "cell_type_key_candidates": [],
        }

    profile: dict[str, Any] = {
        "analysis_h5ad_available": True,
        "path": str(source),
        "organism": organism,
        "gene_id_namespace": gene_id_namespace,
        "fingerprint": _fingerprint(source),
        "fingerprint_method": "size-mtime-edge-sha256-v1",
        "size_bytes": source.stat().st_size,
        "errors": [],
    }
    with h5py.File(source, "r") as handle:
        matrices: list[dict[str, Any]] = []
        if "X" in handle:
            matrices.append({"name": "X", **_matrix_node_profile(handle["X"])})
        if "layers" in handle:
            for name, node in handle["layers"].items():
                matrices.append({"name": f"layers/{name}", **_matrix_node_profile(node)})
        profile["count_sources"] = matrices
        profile["valid_count_sources"] = [m["name"] for m in matrices if m.get("integer_like")]
        x_shape = next((m.get("shape", []) for m in matrices if m["name"] == "X"), [])
        profile["n_obs"] = int(x_shape[0]) if len(x_shape) > 0 else 0
        profile["n_vars"] = int(x_shape[1]) if len(x_shape) > 1 else 0

        gene_ids: list[str] = []
        if "var" in handle:
            var = handle["var"]
            index_name = _decode(var.attrs.get("_index", "_index"))
            node = var.get(str(index_name))
            if node is None:
                node = var.get("_index")
            if node is not None:
                values, _ = _read_obs_column(node)
                gene_ids = [str(value) for value in values[:1000] if value is not None]
        profile["gene_id_examples"] = gene_ids[:20]
        if gene_id_namespace == "unknown":
            profile["gene_id_namespace"] = _infer_gene_namespace(gene_ids)

        fields: list[dict[str, Any]] = []
        if "obs" in handle:
            for name, node in handle["obs"].items():
                if name == "_index":
                    continue
                values, kind = _read_obs_column(node)
                if not values:
                    continue
                missing = sum(
                    v is None or (isinstance(v, float) and np.isnan(v)) or str(v) == ""
                    for v in values
                )
                unique = sorted({str(v) for v in values if v is not None and str(v) != ""})
                fields.append(
                    {
                        "name": name,
                        "kind": kind,
                        "missing_count": missing,
                        "unique_count": len(unique),
                        "values": unique[:100] if len(unique) <= 100 else [],
                    }
                )
        profile["obs_fields"] = fields

    names = [field["name"] for field in profile["obs_fields"]]
    lower = {name.lower(): name for name in names}
    profile["sample_key_candidates"] = [lower[name] for name in SAMPLE_NAMES if name in lower]
    profile["cell_type_key_candidates"] = [lower[name] for name in CELL_TYPE_NAMES if name in lower]
    if profile["cell_type_key_candidates"]:
        field_name = profile["cell_type_key_candidates"][0]
        profile["cell_type_values"] = next(
            (field["values"] for field in profile["obs_fields"] if field["name"] == field_name), []
        )
    else:
        profile["cell_type_values"] = []
    return profile


def profile_metadata(path: str | Path, key: str) -> dict[str, Any]:
    import pandas as pd

    source = Path(path).expanduser().resolve()
    delimiter = "\t" if source.suffix.lower() in {".tsv", ".txt"} else ","
    frame = pd.read_csv(source, sep=delimiter)
    if key not in frame.columns:
        raise ValueError(f"metadata key {key!r} is not a column")
    keys = frame[key].astype("string")
    if keys.isna().any() or (keys.str.strip() == "").any():
        raise ValueError("metadata key contains missing or empty values")
    duplicated = keys[keys.duplicated(keep=False)].unique().tolist()
    if duplicated:
        raise ValueError(f"metadata key is not unique ({len(duplicated)} duplicated values)")
    fields = []
    for column in frame.columns:
        series = frame[column]
        unique = sorted(series.dropna().astype(str).unique().tolist())
        fields.append(
            {
                "name": str(column),
                "kind": "numeric" if pd.api.types.is_numeric_dtype(series) else "categorical",
                "missing_count": int(series.isna().sum()),
                "unique_count": int(series.nunique(dropna=True)),
                "values": unique[:100] if len(unique) <= 100 else [],
            }
        )
    return {
        "path": str(source),
        "key": key,
        "row_count": len(frame),
        "fields": fields,
        "fingerprint": _fingerprint(source),
    }


def read_obs_frame(path: str | Path, columns: list[str] | None = None):
    """Read selected H5AD obs columns only; expression matrices stay untouched."""
    import h5py
    import pandas as pd

    source = Path(path).expanduser().resolve()
    data: dict[str, Any] = {}
    with h5py.File(source, "r") as handle:
        if "obs" not in handle:
            raise ValueError("H5AD has no obs table")
        obs = handle["obs"]
        names = columns or [name for name in obs.keys() if name != "_index"]
        for name in names:
            if name not in obs:
                raise ValueError(f"obs column {name!r} is missing")
            values, _ = _read_obs_column(obs[name])
            data[name] = values
    return pd.DataFrame(data)


def read_metadata_frame(path: str | Path):
    import pandas as pd

    source = Path(path).expanduser().resolve()
    delimiter = "\t" if source.suffix.lower() in {".tsv", ".txt"} else ","
    return pd.read_csv(source, sep=delimiter)
