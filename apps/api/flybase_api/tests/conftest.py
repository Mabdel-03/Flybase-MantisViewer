"""API test harness — isolated temp DB + repo configs, TestClient with dev auth."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# conftest.py -> tests -> flybase_api -> api -> apps -> repo root (1 - Platform)
REPO = Path(__file__).resolve().parents[4]


@pytest.fixture(scope="session", autouse=True)
def _env(tmp_path_factory):
    db = tmp_path_factory.mktemp("db") / "api_test.db"
    os.environ["FLYBASE_DB_URL"] = f"sqlite:///{db}"
    os.environ["FLYBASE_CONFIG_DIR"] = str(REPO / "configs")
    os.environ["FLYBASE_DATA_ROOT"] = str(tmp_path_factory.mktemp("dataroot"))
    os.environ["FLYBASE_SERVE_WEB"] = "0"
    # Never spawn real cellxgene processes in tests — use the dry-run launcher.
    os.environ["FLYBASE_VIEWER_LAUNCH"] = "dryrun"
    # Run processing jobs synchronously in tests (background thread otherwise).
    os.environ["FLYBASE_JOBS_SYNC"] = "1"
    os.environ["FLYBASE_ANALYSIS_SYNC"] = "1"
    os.environ["FLYBASE_ANALYSIS_EXECUTION"] = "local"
    os.environ["FLYBASE_ANALYSIS_PYTHON"] = sys.executable
    # Clear any cached engine/settings bound to a different URL.
    from flybase_api.db import get_engine

    get_engine.cache_clear()
    yield


@pytest.fixture
def client(_env):
    from fastapi.testclient import TestClient

    from flybase_api.db import get_engine, init_db
    from flybase_api.main import create_app
    from flybase_api.models.db_models import Project, ReferenceGenome
    from flybase_shared.configio import load_yaml_path
    from sqlmodel import Session

    init_db()
    # Seed dev project + example references.
    with Session(get_engine()) as s:
        if not s.get(Project, "proj_dev"):
            s.add(Project(project_id="proj_dev", name="Dev", owner_user_id="user_dev"))
        refs = load_yaml_path(REPO / "configs" / "references.example.yaml").get("references", [])
        for r in refs:
            if not s.get(ReferenceGenome, r["reference_id"]):
                s.add(
                    ReferenceGenome(
                        **{k: v for k, v in r.items() if k in ReferenceGenome.model_fields}
                    )
                )
        s.commit()
    return TestClient(create_app())


@pytest.fixture
def counts_upload(tmp_path):
    """A local_path_dev upload dir: a tiny counts h5ad + a fly marker TSV."""
    import h5py
    import numpy as np

    d = tmp_path / "upload"
    d.mkdir()
    n_obs, n_vars = 60, 30
    with h5py.File(d / "input.h5ad", "w") as f:
        f.attrs["encoding-type"] = "anndata"
        f.create_dataset(
            "X", data=np.random.default_rng(0).random((n_obs, n_vars), dtype="float32")
        )
        obs = f.create_group("obs")
        obs.attrs["encoding-type"] = "dataframe"
        obs.create_dataset("_index", data=np.array([f"c{i}".encode() for i in range(n_obs)]))
        var = f.create_group("var")
        var.attrs["encoding-type"] = "dataframe"
        var.create_dataset("_index", data=np.array([f"g{i}".encode() for i in range(n_vars)]))
        f.create_group("layers").create_dataset(
            "counts", data=np.ones((n_obs, n_vars), dtype="float32")
        )
    (d / "markers.tsv").write_text("cell_type\tgene\nNeuron\tg0\nGlia\tg1\n", encoding="utf-8")
    return d
