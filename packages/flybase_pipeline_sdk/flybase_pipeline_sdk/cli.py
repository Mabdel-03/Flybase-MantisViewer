"""flybase-pipeline CLI (Build_Plan §9.2) — dry-run + the executable job body.

``run-plan`` is what a processing job actually executes (local subprocess or a
Slurm job): it reads a persisted plan + an input h5ad, runs the in-process stage
chain, writes analysis.h5ad + viewer.h5ad + the WebGL sidecar + a run manifest,
and validates both AnnData contracts. It emits machine-readable ``result.json``
so the job service can register the dataset. Needs the processing env (scanpy).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _cmd_validate(argv: list[str]) -> int:
    from .validate import main as validate_main

    return validate_main(argv)


def _cmd_inspect_upload(argv: list[str]) -> int:
    from .intake import inspect_upload

    p = argparse.ArgumentParser(prog="flybase-pipeline inspect-upload")
    p.add_argument("upload_dir")
    args = p.parse_args(argv)
    print(inspect_upload(args.upload_dir).model_dump_json(indent=2))
    return 0


def _cmd_validate_markers(argv: list[str]) -> int:
    from .markers import validate_marker_file

    p = argparse.ArgumentParser(prog="flybase-pipeline validate-markers")
    p.add_argument("path")
    p.add_argument("--organism")
    p.add_argument("--namespace")
    args = p.parse_args(argv)
    print(validate_marker_file(args.path, args.organism, args.namespace).model_dump_json(indent=2))
    return 0


def _cmd_run_plan(argv: list[str]) -> int:
    import anndata as ad

    from flybase_shared.schemas import PlanStage, ProcessingPlan

    from .ann_data_contracts import validate_analysis_h5ad, validate_viewer_h5ad
    from .manifests import sha256_file, write_run_manifest
    from .presets import resolve_preset
    from .runner import run_plan_in_process
    from .stages.base import STAGE_REGISTRY, StageConfig

    p = argparse.ArgumentParser(prog="flybase-pipeline run-plan")
    p.add_argument("--plan", required=True, help="ProcessingPlan JSON")
    p.add_argument("--input", required=True, help="input h5ad")
    p.add_argument("--out-dir", required=True, help="output dir (analysis/ + viewer/)")
    p.add_argument("--marker-file", default=None)
    p.add_argument("--batch-key", default=None)
    p.add_argument("--config-root", default=None)
    args = p.parse_args(argv)

    plan = json.loads(Path(args.plan).read_text())
    out = Path(args.out_dir)
    (out / "analysis").mkdir(parents=True, exist_ok=True)
    (out / "viewer" / "minimal_umap").mkdir(parents=True, exist_ok=True)

    preset = resolve_preset(plan["preset_id"], root=args.config_root)
    params = {"marker_file": args.marker_file, "batch_key": args.batch_key,
              "annotation_cluster_key": preset.get("clustering", {}).get("annotation_cluster_key")}

    adata = ad.read_h5ad(args.input)

    # Reconstruct the stage list the runner needs (name + enabled), from the
    # persisted plan JSON. A minimal shim carries preset_id + stages.
    stages = [PlanStage.model_validate(s) for s in plan["stages"]]
    plan_obj = type("PlanView", (), {"preset_id": plan["preset_id"], "stages": stages})

    analysis = run_plan_in_process(adata, plan_obj, params=params, config_root=args.config_root)
    analysis_path = out / "analysis" / "annotated.h5ad"
    analysis.write_h5ad(analysis_path)

    viewer = STAGE_REGISTRY["viewer_prep"](
        analysis, StageConfig(stage="viewer_prep", preset=preset, params={"title": plan.get("name", "dataset")})
    )
    viewer_path = out / "viewer" / "viewer.h5ad"
    viewer.write_h5ad(viewer_path)

    # Build the WebGL fast-explorer sidecar so the viewer gets the sleek explorer
    # (not just native cellxgene). Best-effort: a failure leaves sidecar_dir unset
    # and the viewer falls back to native.
    sidecar_dir = out / "viewer" / "minimal_umap"
    sidecar_built = False
    default_color = "cell_type" if "cell_type" in viewer.obs else None
    # Rich fast-explorer field set: annotation + real metadata + every clustering
    # resolution, so the WebGL explorer can stain by all of them (not just 3).
    prefer = [c for c in ("cell_type", "tissue", "sex", "dataset", "sample_id") if c in viewer.obs]
    fields = prefer + [c for c in viewer.obs.columns if str(c).startswith("leiden_res") and c not in prefer]
    fields = list(dict.fromkeys(fields))
    if default_color and fields:
        try:
            from flybase_viewer.legacy_serving_adapter import build_sidecar

            build_sidecar(
                str(viewer_path), str(sidecar_dir),
                embedding="umap", default_color=default_color,
                stain_fields=",".join(dict.fromkeys(fields)),
                subset_fields=",".join(dict.fromkeys(fields)),
            )
            sidecar_built = True
        except Exception as exc:  # noqa: BLE001
            print(f"[run-plan] sidecar build skipped ({type(exc).__name__}: {exc})")

    ar = validate_analysis_h5ad(analysis)
    vr = validate_viewer_h5ad(viewer)

    write_run_manifest(
        out, stage="run_plan", preset_id=plan["preset_id"],
        command=["flybase-pipeline", "run-plan"], parameters=params,
        inputs={"input_h5ad": args.input, "sha256": sha256_file(Path(args.input))},
        outputs={"analysis_h5ad": str(analysis_path), "viewer_h5ad": str(viewer_path)},
        biology={"organism": plan.get("organism"), "assay": plan.get("assay")},
        processing_job_id=plan.get("processing_job_id"),
    )

    result = {
        "analysis_h5ad": str(analysis_path),
        "viewer_h5ad": str(viewer_path),
        "sidecar_dir": str(sidecar_dir) if sidecar_built else None,
        "n_obs": int(analysis.n_obs),
        "n_vars": int(analysis.n_vars),
        "obs_columns": [c for c in analysis.obs.columns],
        "default_color": "cell_type" if "cell_type" in analysis.obs else None,
        "analysis_contract_ok": ar.ok,
        "viewer_contract_ok": vr.ok,
        "contract_errors": ar.errors + vr.errors,
    }
    (out / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if (ar.ok and vr.ok) else 3


_COMMANDS = {
    "validate": _cmd_validate,
    "inspect-upload": _cmd_inspect_upload,
    "validate-markers": _cmd_validate_markers,
    "run-plan": _cmd_run_plan,
}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in _COMMANDS:
        print(f"usage: flybase-pipeline {{{','.join(_COMMANDS)}}} ...", file=sys.stderr)
        return 2
    return _COMMANDS[argv[0]](argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
