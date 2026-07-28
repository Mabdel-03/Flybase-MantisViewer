"""Viewer launcher + session-manager tests (light; no anndata)."""

from __future__ import annotations

import sys
import pytest

from flybase_viewer import LocalDryRunViewerLauncher, ViewerSessionManager, render_launch
from flybase_viewer.session_manager import SessionRecord


def test_render_launch_overrides_dataset_and_binds_loopback():
    spec = render_launch(dataset_path="/data/ds/viewer/viewer.h5ad", session_id="vs_1", public_port=5010)
    assert spec.env["CXG_DATASET"] == "/data/ds/viewer/viewer.h5ad"  # not the global default
    assert spec.env["CXG_BIND_HOST"] == "127.0.0.1"
    assert spec.env["CXG_PORT"] == "5010"
    if sys.platform == "win32":
        assert "win_launcher" in spec.command[1]
    else:
        assert spec.command[1].endswith("run_cellxgene.sh")
        assert spec.command[2] == "single"  # never gateway (§17.4)
    assert " " not in spec.log_path  # space-free Slurm log path


def test_render_launch_accepts_spaced_dataset_path_but_log_is_space_free():
    # A dataset under the spaced repo dir is fine (passed as a quoted arg); only
    # the Slurm log path must be space-free (it lives under scratch FLYBASE_DATA_ROOT).
    spec = render_launch(
        dataset_path="/orcd/.../1 - Platform/serve/x.h5ad", session_id="vs_2", public_port=5012
    )
    assert "1 - Platform" in spec.env["CXG_DATASET"]
    assert " " not in spec.log_path


class _MemStore:
    def __init__(self):
        self.by_id: dict[str, SessionRecord] = {}

    def active_session_for_dataset(self, dataset_id):
        for r in self.by_id.values():
            if r.dataset_id == dataset_id and r.status in ("starting", "ready"):
                return r
        return None

    def save(self, record):
        self.by_id[record.viewer_session_id] = record
        return record

    def get(self, viewer_session_id):
        return self.by_id.get(viewer_session_id)


def test_session_create_and_reuse():
    launcher = LocalDryRunViewerLauncher()
    mgr = ViewerSessionManager(_MemStore(), launcher)
    r1 = mgr.get_or_create(dataset_id="ds_1", project_id="proj", viewer_h5ad="/data/v.h5ad")
    # dry-run launcher has no origin to wait for -> ready immediately
    assert r1.status == "ready"
    assert r1.slurm_id.startswith("dryrun-")
    assert len(launcher.launched) == 1
    # second call reuses the active session (no new launch)
    r2 = mgr.get_or_create(dataset_id="ds_1", project_id="proj", viewer_h5ad="/data/v.h5ad")
    assert r2.viewer_session_id == r1.viewer_session_id
    assert len(launcher.launched) == 1


def test_session_stop():
    launcher = LocalDryRunViewerLauncher()
    mgr = ViewerSessionManager(_MemStore(), launcher)
    r = mgr.get_or_create(dataset_id="ds_1", project_id="proj", viewer_h5ad="/data/v.h5ad")
    stopped = mgr.stop(r.viewer_session_id)
    assert stopped.status == "stopped"
