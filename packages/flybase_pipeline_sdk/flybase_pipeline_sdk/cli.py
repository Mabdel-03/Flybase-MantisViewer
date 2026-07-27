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


def _read_10x_input(input_path: Path):
    """Read one or more selected 10x-compatible H5 matrices."""
    import anndata as ad
    import scanpy as sc

    if input_path.is_dir():
        preferred = list(input_path.rglob("corrected.h5"))
        preferred = preferred or list(input_path.rglob("*_filtered.h5"))
        preferred = preferred or list(input_path.rglob("filtered_feature_bc_matrix.h5"))
        preferred = preferred or list(input_path.rglob("raw_feature_bc_matrix.h5"))
        if not preferred:
            raise FileNotFoundError(f"no supported 10x H5 matrices under {input_path}")
        matrices = []
        keys = []
        for matrix_path in sorted(preferred):
            item = sc.read_10x_h5(matrix_path)
            item.var_names_make_unique(); item.obs_names_make_unique()
            sample_id = matrix_path.parent.parent.name or matrix_path.stem
            item.obs["sample_id"] = sample_id
            matrices.append(item); keys.append(sample_id)
        return matrices[0] if len(matrices) == 1 else ad.concat(
            matrices, join="outer", merge="same", label="sample_id", keys=keys,
            index_unique="-"
        )
    adata = sc.read_10x_h5(input_path)
    adata.var_names_make_unique(); adata.obs_names_make_unique()
    return adata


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


def _cmd_run_section(argv: list[str]) -> int:
    """Execute one catalog section against an immutable AnnData checkpoint."""
    import anndata as ad

    from .catalog import MODULE_BY_ID
    from .diagnostics import generate_section_diagnostics
    from .presets import resolve_preset
    from .stages import STAGE_REGISTRY, StageConfig

    p = argparse.ArgumentParser(prog="flybase-pipeline run-section")
    p.add_argument("--section", required=True)
    p.add_argument("--method", required=True)
    p.add_argument("--preset", required=True)
    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--artifacts-dir", required=True)
    p.add_argument("--params-json", default="{}")
    p.add_argument("--config-root", default=None)
    args = p.parse_args(argv)

    module = MODULE_BY_ID.get(args.section)
    if not module:
        p.error(f"unknown section {args.section}")
    method = next((m for m in module.methods if m.method_id == args.method), None)
    if not method:
        p.error(f"unknown method {args.method} for {args.section}")
    params = json.loads(args.params_json)
    if args.section == "doublet_detection":
        params["doublet_method"] = args.method
    if args.section == "annotation":
        params["annotation_method"] = args.method
    preset = resolve_preset(args.preset, root=args.config_root)
    adata = ad.read_h5ad(args.input)
    n_before = int(adata.n_obs)
    for stage_name in method.stage_names:
        if stage_name not in STAGE_REGISTRY:
            # External/plumbing stages are executed or finalized by the API
            # orchestrator. They remain represented in the persisted task DAG.
            continue
        print(f"[{stage_name}] starting")
        adata = STAGE_REGISTRY[stage_name](
            adata,
            StageConfig(stage=stage_name, preset=preset, params=params,
                        artifacts_dir=args.artifacts_dir),
        )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    adata.write_h5ad(output)
    artifacts, metrics = generate_section_diagnostics(
        args.section, adata, args.artifacts_dir, n_before=n_before
    )
    result = {"output_h5ad": str(output), "artifacts": artifacts, "metrics": metrics}
    result_path = Path(args.artifacts_dir) / "section_result.json"
    result_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result))
    return 0


def _cmd_convert_10x(argv: list[str]) -> int:
    from .diagnostics import generate_section_diagnostics

    p = argparse.ArgumentParser(prog="flybase-pipeline convert-10x")
    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--artifacts-dir", required=True)
    args = p.parse_args(argv)
    input_path = Path(args.input)
    adata = _read_10x_input(input_path)
    adata.layers["counts"] = adata.X.copy()
    adata.uns["flybase_intake"] = {"source": str(input_path.resolve()), "input_kind": "10x_h5"}
    output = Path(args.output); output.parent.mkdir(parents=True, exist_ok=True)
    adata.write_h5ad(output)
    artifacts, metrics = generate_section_diagnostics("conversion", adata, args.artifacts_dir)
    result = {"output_h5ad": str(output), "artifacts": artifacts, "metrics": metrics}
    (Path(args.artifacts_dir) / "section_result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result))
    return 0


def _cmd_diagnose_10x(argv: list[str]) -> int:
    """Generate section diagnostics directly from 10x-compatible matrices."""
    from .diagnostics import generate_section_diagnostics

    p = argparse.ArgumentParser(prog="flybase-pipeline diagnose-10x")
    p.add_argument("--section", choices=["quantification", "ambient_rna"], required=True)
    p.add_argument("--input", required=True)
    p.add_argument("--before", default=None)
    p.add_argument("--artifacts-dir", required=True)
    args = p.parse_args(argv)
    adata = _read_10x_input(Path(args.input))
    before = _read_10x_input(Path(args.before)) if args.before else None
    artifacts, metrics = generate_section_diagnostics(
        args.section, adata, args.artifacts_dir, before_adata=before
    )
    result = {"artifacts": artifacts, "metrics": metrics}
    (Path(args.artifacts_dir) / "section_result.json").write_text(
        json.dumps(result, indent=2), encoding="utf-8"
    )
    print(json.dumps(result))
    return 0


_COMMANDS = {
    "validate": _cmd_validate,
    "inspect-upload": _cmd_inspect_upload,
    "validate-markers": _cmd_validate_markers,
    "run-plan": _cmd_run_plan,
    "run-section": _cmd_run_section,
    "convert-10x": _cmd_convert_10x,
    "diagnose-10x": _cmd_diagnose_10x,
}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in _COMMANDS:
        print(f"usage: flybase-pipeline {{{','.join(_COMMANDS)}}} ...", file=sys.stderr)
        return 2
    return _COMMANDS[argv[0]](argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
