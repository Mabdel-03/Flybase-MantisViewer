"""Command-line entrypoint for isolated local or Slurm analysis workers."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .models import AnalysisRunSpec
from .worker import run_analysis, summarize_tasks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="flybase-analysis")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--spec", required=True, type=Path)
    run.add_argument("--h5ad", required=True)
    run.add_argument("--output", required=True)
    run.add_argument("--metadata")
    run.add_argument("--resource", type=Path)
    run.add_argument("--smoke", action="store_true")
    summarize = sub.add_parser("summarize")
    summarize.add_argument("--spec", required=True, type=Path)
    summarize.add_argument("--task-root", required=True)
    summarize.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    spec = AnalysisRunSpec.model_validate_json(args.spec.read_text())
    if args.command == "summarize":
        manifest = summarize_tasks(spec, args.task_root, args.output)
        print(json.dumps({"status": "succeeded", "summary": manifest["summary"]}))
        return 0
    resource = json.loads(args.resource.read_text()) if args.resource else None
    import os

    raw_index = os.environ.get("SLURM_ARRAY_TASK_ID")
    task_index = int(raw_index) if raw_index is not None else None
    output = (
        Path(args.output) / "tasks" / str(task_index)
        if task_index is not None
        else Path(args.output)
    )
    manifest = run_analysis(
        spec,
        h5ad_path=args.h5ad,
        output_dir=output,
        metadata_path=args.metadata,
        resource=resource,
        smoke=args.smoke,
        task_index=task_index,
    )
    print(json.dumps({"status": "succeeded", "summary": manifest["summary"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
