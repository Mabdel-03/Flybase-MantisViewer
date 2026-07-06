"""Slurm helpers — sbatch output parsing, state mapping, script rendering.

State mapping is Build_Plan §15.2. PREEMPTED/NODE_FAIL map to RETRYABLE so the
job service can requeue (mandatory for real-scale runs on pi_lhtsai/mit_preemptable,
the owner's demo-scale decision).
"""

from __future__ import annotations

import re
from pathlib import Path

from flybase_shared.paths import assert_space_free

from .adapter import RunState, SlurmResources, StageJobSpec

_SUBMIT_RE = re.compile(r"Submitted batch job (\d+)")

# §15.2 Slurm state -> platform RunState.
_STATE_MAP = {
    "PENDING": RunState.QUEUED,
    "CONFIGURING": RunState.QUEUED,
    "RUNNING": RunState.RUNNING,
    "COMPLETING": RunState.RUNNING,
    "COMPLETED": RunState.SUCCEEDED,
    "FAILED": RunState.FAILED,
    "CANCELLED": RunState.CANCELED,
    "TIMEOUT": RunState.FAILED,
    "OUT_OF_MEMORY": RunState.FAILED,
    "PREEMPTED": RunState.RETRYABLE,
    "NODE_FAIL": RunState.RETRYABLE,
    "BOOT_FAIL": RunState.RETRYABLE,
}


def parse_submit_output(text: str) -> str:
    m = _SUBMIT_RE.search(text)
    if not m:
        raise ValueError(f"could not parse sbatch output: {text!r}")
    return m.group(1)


def map_slurm_state(state: str) -> RunState:
    # sacct may append reasons like "CANCELLED by 0"; take the leading token.
    head = state.strip().split()[0].split("+")[0] if state.strip() else ""
    return _STATE_MAP.get(head, RunState.RUNNING)


def minutes_to_slurm_time(minutes: int) -> str:
    d, rem = divmod(minutes, 1440)
    h, m = divmod(rem, 60)
    return f"{d}-{h:02d}:{m:02d}:00" if d else f"{h:02d}:{m:02d}:00"


def render_stage_script(spec: StageJobSpec, *, work_dir: Path) -> str:
    """Render a self-contained sbatch script for one stage (§15.5).

    Deliberately does NOT emit ``#SBATCH --output/--error`` (those are passed on
    the sbatch CLI at submit time, because #SBATCH can't expand vars and spaced
    log paths kill jobs). Uses ``set -euo pipefail`` and absolute-path env.
    """
    r: SlurmResources = spec.resources
    assert_space_free(spec.log_path)  # log path is the space-sensitive one
    gres = f"#SBATCH --gres=gpu:{r.gpus}\n" if r.gpus else ""
    env_lines = "\n".join(f'export {k}={_shq(v)}' for k, v in spec.env.items())
    cmd = " ".join(_shq(part) for part in spec.command)
    return f"""#!/usr/bin/env bash
#SBATCH --job-name=flybase_{spec.name}
#SBATCH --partition={r.partition}
#SBATCH --cpus-per-task={r.cpus}
#SBATCH --mem={r.mem_gb}G
#SBATCH --time={minutes_to_slurm_time(r.time_minutes)}
{gres}set -euo pipefail

export HDF5_USE_FILE_LOCKING=FALSE
export FLYBASE_STAGE={_shq(spec.name)}
{env_lines}

echo "[flybase] stage {spec.name} starting on $(hostname) at $(date -Is)"
{cmd}
echo "[flybase] stage {spec.name} done at $(date -Is)"
"""


def _shq(value: str) -> str:
    import shlex

    return shlex.quote(str(value))
