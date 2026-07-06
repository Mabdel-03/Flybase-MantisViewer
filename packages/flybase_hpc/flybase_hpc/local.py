"""Local adapters: dry-run, in-process subprocess, and real login-node Slurm.

- LocalDryRunAdapter: renders the sbatch script + command, never submits (CI/§22.3).
- LocalSubprocessAdapter: runs the stage command directly (no Slurm), for the
  local tiny-fixture path — synchronous, captures exit code.
- LocalSlurmAdapter: real `sbatch` on the login node, with log path passed on the
  CLI at submit time (space-free), status via `sacct`, cancel via `scancel`.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .adapter import HpcAdapter, JobStatus, RunState, StageJobSpec, SubmittedJob
from .slurm import map_slurm_state, parse_submit_output, render_stage_script


def _write_script(spec: StageJobSpec, work_dir: Path) -> Path:
    work_dir.mkdir(parents=True, exist_ok=True)
    script = work_dir / f"{spec.name}.sbatch.sh"
    script.write_text(render_stage_script(spec, work_dir=work_dir), encoding="utf-8")
    script.chmod(0o755)
    return script


@dataclass
class LocalDryRunAdapter(HpcAdapter):
    submitted: list[dict] = field(default_factory=list)

    def submit(self, spec: StageJobSpec, *, work_dir: Path) -> SubmittedJob:
        script = _write_script(spec, work_dir)
        sbatch_cmd = ["sbatch", "--output", spec.log_path, "--error", spec.log_path]
        if spec.array_spec:
            sbatch_cmd += ["--array", spec.array_spec]
        sbatch_cmd.append(str(script))
        self.submitted.append({"name": spec.name, "sbatch": sbatch_cmd, "script": str(script)})
        return SubmittedJob(job_id=f"dryrun-{spec.name}", kind="dryrun",
                            script_path=str(script), log_path=spec.log_path, array_spec=spec.array_spec)

    def status(self, job: SubmittedJob) -> JobStatus:
        return JobStatus(state=RunState.SUCCEEDED, raw="DRYRUN")

    def cancel(self, job: SubmittedJob) -> None:
        return None

    def tail_log(self, job: SubmittedJob, n_lines: int = 200) -> str:
        return "(dry-run: no log)"


@dataclass
class LocalSubprocessAdapter(HpcAdapter):
    """Runs the stage command directly (no Slurm). Synchronous."""

    results: dict[str, int] = field(default_factory=dict)

    def submit(self, spec: StageJobSpec, *, work_dir: Path) -> SubmittedJob:
        work_dir.mkdir(parents=True, exist_ok=True)
        log = Path(spec.log_path.replace("%j", "local"))
        log.parent.mkdir(parents=True, exist_ok=True)
        import os

        env = {**os.environ, **spec.env, "HDF5_USE_FILE_LOCKING": "FALSE"}
        with log.open("w", encoding="utf-8") as fh:
            proc = subprocess.run(spec.command, env=env, stdout=fh, stderr=subprocess.STDOUT)
        job_id = f"local-{spec.name}"
        self.results[job_id] = proc.returncode
        return SubmittedJob(job_id=job_id, kind="subprocess", log_path=str(log))

    def status(self, job: SubmittedJob) -> JobStatus:
        code = self.results.get(job.job_id)
        state = RunState.SUCCEEDED if code == 0 else RunState.FAILED
        return JobStatus(state=state, raw=f"exit={code}", exit_code=code)

    def cancel(self, job: SubmittedJob) -> None:
        return None

    def tail_log(self, job: SubmittedJob, n_lines: int = 200) -> str:
        if job.log_path and Path(job.log_path).exists():
            return "\n".join(Path(job.log_path).read_text().splitlines()[-n_lines:])
        return ""


@dataclass
class LocalSlurmAdapter(HpcAdapter):
    """Real sbatch on the login node."""

    def submit(self, spec: StageJobSpec, *, work_dir: Path) -> SubmittedJob:
        script = _write_script(spec, work_dir)
        cmd = ["sbatch", "--output", spec.log_path, "--error", spec.log_path]
        if spec.array_spec:
            cmd += ["--array", spec.array_spec]
        cmd.append(str(script))
        out = subprocess.run(cmd, check=True, capture_output=True, text=True)
        slurm_id = parse_submit_output(out.stdout)
        return SubmittedJob(job_id=slurm_id, kind="slurm", script_path=str(script),
                            log_path=spec.log_path, array_spec=spec.array_spec)

    def status(self, job: SubmittedJob) -> JobStatus:
        out = subprocess.run(
            ["sacct", "-j", job.job_id, "-n", "-P", "-o", "State,ExitCode"],
            capture_output=True, text=True,
        )
        line = next((ln for ln in out.stdout.splitlines() if ln.strip()), "")
        state = line.split("|")[0] if line else ""
        return JobStatus(state=map_slurm_state(state), raw=state)

    def cancel(self, job: SubmittedJob) -> None:
        subprocess.run(["scancel", job.job_id], check=False)

    def tail_log(self, job: SubmittedJob, n_lines: int = 200) -> str:
        p = (job.log_path or "").replace("%j", job.job_id)
        if p and Path(p).exists():
            return "\n".join(Path(p).read_text().splitlines()[-n_lines:])
        return ""
