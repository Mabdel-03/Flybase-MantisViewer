"""HPC adapter: dry-run rendering, status mapping, spaces guard."""

from __future__ import annotations

import pytest

from flybase_hpc import (
    LocalDryRunAdapter,
    LocalSubprocessAdapter,
    RunState,
    SlurmResources,
    StageJobSpec,
    map_slurm_state,
    minutes_to_slurm_time,
    parse_submit_output,
)


def _spec(log_path, cmd=None):
    return StageJobSpec(
        name="qc", command=cmd or ["echo", "hi"],
        resources=SlurmResources(partition="mit_normal", cpus=8, mem_gb=64, time_minutes=480),
        log_path=log_path,
    )


def test_parse_submit_output():
    assert parse_submit_output("Submitted batch job 123456") == "123456"
    with pytest.raises(ValueError):
        parse_submit_output("nope")


def test_slurm_state_mapping_incl_preemption():
    assert map_slurm_state("COMPLETED") == RunState.SUCCEEDED
    assert map_slurm_state("FAILED") == RunState.FAILED
    assert map_slurm_state("TIMEOUT") == RunState.FAILED
    assert map_slurm_state("OUT_OF_MEMORY") == RunState.FAILED
    assert map_slurm_state("CANCELLED by 0") == RunState.CANCELED
    # preemption/node-fail are RETRYABLE (real-scale requeue)
    assert map_slurm_state("PREEMPTED") == RunState.RETRYABLE
    assert map_slurm_state("NODE_FAIL") == RunState.RETRYABLE


def test_time_formatting():
    assert minutes_to_slurm_time(480) == "08:00:00"
    assert minutes_to_slurm_time(2880) == "2-00:00:00"  # pi_lhtsai 2-day


def test_dryrun_renders_script_without_submitting(tmp_path):
    adapter = LocalDryRunAdapter()
    log = str(tmp_path / "qc_%j.out")
    job = adapter.submit(_spec(log), work_dir=tmp_path)
    assert job.kind == "dryrun"
    script = tmp_path / "qc.sbatch.sh"
    assert script.exists()
    text = script.read_text()
    assert "set -euo pipefail" in text
    assert "HDF5_USE_FILE_LOCKING=FALSE" in text
    assert "#SBATCH --output" not in text  # log passed on CLI, not in-script
    assert adapter.submitted[0]["sbatch"][:3] == ["sbatch", "--output", log]


def test_spaces_in_log_path_rejected(tmp_path):
    adapter = LocalDryRunAdapter()
    with pytest.raises(ValueError):
        adapter.submit(_spec("/data/1 - Platform/logs/qc_%j.out"), work_dir=tmp_path)


def test_subprocess_adapter_runs_command(tmp_path):
    adapter = LocalSubprocessAdapter()
    log = str(tmp_path / "ok_%j.out")
    job = adapter.submit(_spec(log, cmd=["true"]), work_dir=tmp_path)
    assert adapter.status(job).state == RunState.SUCCEEDED
    job2 = adapter.submit(_spec(str(tmp_path / "bad_%j.out"), cmd=["false"]), work_dir=tmp_path)
    assert adapter.status(job2).state == RunState.FAILED
