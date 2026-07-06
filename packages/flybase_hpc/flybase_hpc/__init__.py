"""flybase_hpc — Slurm/local execution adapters (light; no scanpy)."""

from __future__ import annotations

__version__ = "0.1.0"

from .adapter import (  # noqa: F401
    HpcAdapter,
    JobStatus,
    RunState,
    SlurmResources,
    StageJobSpec,
    SubmittedJob,
)
from .local import LocalDryRunAdapter, LocalSlurmAdapter, LocalSubprocessAdapter  # noqa: F401
from .slurm import map_slurm_state, minutes_to_slurm_time, parse_submit_output, render_stage_script  # noqa: F401
