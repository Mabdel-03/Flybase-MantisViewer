"""Safe command renderers and artifact contracts for external processing tools."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def _configured(env_key: str) -> str:
    value = os.environ.get(env_key)
    if not value or not Path(value).is_file():
        raise FileNotFoundError(f"{env_key} must point to an executable file")
    return str(Path(value).resolve())


def render_cellranger_count(*, run_id: str, fastq_dir: str, reference_dir: str,
                            output_root: str, params: dict[str, Any], cpus: int, mem_gb: int,
                            sample_id: str | None = None) -> list[str]:
    command = [_configured("FLYBASE_CELLRANGER_BIN"), "count", f"--id={run_id}",
               f"--fastqs={Path(fastq_dir).resolve()}", f"--transcriptome={Path(reference_dir).resolve()}",
               f"--localcores={int(cpus)}", f"--localmem={int(mem_gb)}", f"--output-dir={Path(output_root).resolve()}"]
    if sample_id:
        command.append(f"--sample={sample_id}")
    if params.get("expect_cells") not in (None, "auto"):
        command.append(f"--expect-cells={int(params['expect_cells'])}")
    if params.get("include_introns") not in (None, "auto"):
        command.append(f"--include-introns={str(bool(params['include_introns'])).lower()}")
    if params.get("chemistry") not in (None, "auto"):
        command.append(f"--chemistry={params['chemistry']}")
    command.append(f"--create-bam={str(bool(params.get('create_bam', False))).lower()}")
    return command


def cellranger_expected_outputs(output_root: str) -> dict[str, str]:
    outs = Path(output_root) / "outs"
    return {"raw_h5": str(outs / "raw_feature_bc_matrix.h5"),
            "filtered_h5": str(outs / "filtered_feature_bc_matrix.h5"),
            "web_summary": str(outs / "web_summary.html"),
            "metrics": str(outs / "metrics_summary.csv")}


def render_cellbender(*, input_h5: str, output_h5: str, params: dict[str, Any],
                      checkpoint: str | None = None) -> list[str]:
    command = [_configured("FLYBASE_CELLBENDER_BIN"), "remove-background", "--cuda",
               "--input", str(Path(input_h5).resolve()), "--output", str(Path(output_h5).resolve())]
    flags = {"expected_cells": "--expected-cells", "total_droplets_included": "--total-droplets-included",
             "fpr": "--fpr", "model": "--model", "epochs": "--epochs"}
    for key, flag in flags.items():
        value = params.get(key)
        if value not in (None, "auto"):
            command.extend([flag, str(value)])
    if checkpoint:
        command.extend(["--checkpoint", str(Path(checkpoint).resolve()), "--force-use-checkpoint"])
    return command


def cellbender_expected_outputs(output_h5: str) -> dict[str, str]:
    base = Path(output_h5).with_suffix("")
    return {"output_h5": str(Path(output_h5)), "filtered_h5": f"{base}_filtered.h5",
            "report_html": f"{base}_report.html", "report_pdf": f"{base}.pdf",
            "metrics": f"{base}_metrics.csv", "log": f"{base}.log",
            "checkpoint": str(Path(output_h5).parent / "ckpt.tar.gz")}
