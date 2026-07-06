"""Shared fixtures — minimal h5ad/h5 files built with h5py.

We write just enough of the AnnData-on-disk layout (X + obs/var groups + optional
obsm 2-D embedding + layers) for the intake sniffer to classify the file, without
needing anndata/scanpy in the light test env.
"""

from __future__ import annotations

import numpy as np
import pytest

h5py = pytest.importorskip("h5py")


def _write_min_anndata(path, n_obs=50, n_vars=20, *, with_umap=False, with_counts_layer=True):
    with h5py.File(path, "w") as f:
        f.attrs["encoding-type"] = "anndata"
        f.attrs["encoding-version"] = "0.1.0"
        f.create_dataset("X", data=np.random.default_rng(0).random((n_obs, n_vars), dtype="float32"))
        obs = f.create_group("obs")
        obs.attrs["encoding-type"] = "dataframe"
        obs.create_dataset("_index", data=np.array([f"cell{i}".encode() for i in range(n_obs)]))
        obs.create_dataset("sample_id", data=np.array([b"s1"] * n_obs))
        var = f.create_group("var")
        var.attrs["encoding-type"] = "dataframe"
        var.create_dataset("_index", data=np.array([f"gene{i}".encode() for i in range(n_vars)]))
        if with_counts_layer:
            layers = f.create_group("layers")
            layers.create_dataset("counts", data=np.ones((n_obs, n_vars), dtype="float32"))
        if with_umap:
            obsm = f.create_group("obsm")
            obsm.create_dataset("X_umap", data=np.random.default_rng(1).random((n_obs, 2), dtype="float32"))
            obsm.create_dataset("X_pca", data=np.random.default_rng(2).random((n_obs, 10), dtype="float32"))
    return path


@pytest.fixture
def counts_h5ad(tmp_path):
    d = tmp_path / "upload_counts"
    d.mkdir()
    _write_min_anndata(d / "input.h5ad", with_umap=False)
    (d / "markers_drosophila.tsv").write_text(
        "cell_type\tgene\nNeuron\telav\nGlia\trepo\n", encoding="utf-8"
    )
    return d


@pytest.fixture
def processed_h5ad(tmp_path):
    d = tmp_path / "upload_processed"
    d.mkdir()
    _write_min_anndata(d / "atlas.h5ad", with_umap=True)
    return d


@pytest.fixture
def fastq_bundle(tmp_path):
    d = tmp_path / "upload_fastq"
    d.mkdir()
    (d / "sampleA_S1_L001_R1_001.fastq.gz").write_bytes(b"\x1f\x8b\x08\x00fake")
    (d / "sampleA_S1_L001_R2_001.fastq.gz").write_bytes(b"\x1f\x8b\x08\x00fake")
    return d
