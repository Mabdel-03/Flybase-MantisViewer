"""HPC adapter protocol + shared types (Build_Plan §15.1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Protocol


class RunState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"
    RETRYABLE = "retryable"  # preempted / node_fail -> requeue


@dataclass
class SubmittedJob:
    job_id: str  # slurm id, or a local pseudo-id
    kind: str = "slurm"  # slurm | subprocess | dryrun
    array_spec: str | None = None
    script_path: str | None = None
    log_path: str | None = None


@dataclass
class JobStatus:
    state: RunState
    raw: str = ""  # raw scheduler state string
    exit_code: int | None = None


@dataclass
class SlurmResources:
    partition: str
    cpus: int
    mem_gb: int
    time_minutes: int
    gpus: int = 0


@dataclass
class StageJobSpec:
    """One renderable stage job: the command + its resources + IO paths."""

    name: str
    command: list[str]
    resources: SlurmResources
    log_path: str
    env: dict[str, str] = field(default_factory=dict)
    array_spec: str | None = None


class HpcAdapter(Protocol):
    def submit(self, spec: StageJobSpec, *, work_dir: Path) -> SubmittedJob: ...
    def status(self, job: SubmittedJob) -> JobStatus: ...
    def cancel(self, job: SubmittedJob) -> None: ...
    def tail_log(self, job: SubmittedJob, n_lines: int = 200) -> str: ...
