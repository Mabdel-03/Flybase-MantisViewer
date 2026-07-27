"""doublet_detection stage — scDblFinder via a dedicated R env (owner decision).

scDblFinder is an R/Bioconductor method; this stage shells out to an Rscript that
round-trips the AnnData through SingleCellExperiment via zellkonverter (the ROSMAP
``02_doublet_removal.Rscript`` approach), then reads the per-cell score/call back
into obs. Kept out of the in-process runner (it needs the R env, module ``R/4.5.2``
or a conda R env); the HPC path runs it as its own Slurm job. Stores
``obs['doublet_score'/'doublet_call'/'doublet_method']`` (§10.6).

Until the R env is provisioned this raises a clear NotImplementedError rather than
silently skipping — the planner still lists the stage, and the job surfaces the
gap. A Python fallback (Scrublet) can be wired later behind ``doublets.method``.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .base import StageConfig, register_stage

# Path to the doublet Rscript (ported alongside the SDK); resolved at call time.
_RSCRIPT = Path(__file__).resolve().parent / "r" / "doublet_removal.R"


@register_stage("doublet_detection")
def doublet_detection(adata: Any, cfg: StageConfig) -> Any:
    method = cfg.params.get("doublet_method", cfg.doublets.get("method", "scDblFinder"))
    if str(method).lower() == "scrublet":
        import scanpy as sc

        expected = cfg.params.get("expected_doublet_rate", "auto")
        kwargs = {} if expected == "auto" else {"expected_doublet_rate": float(expected)}
        sc.pp.scrublet(adata, **kwargs)
        score_key = "doublet_score" if "doublet_score" in adata.obs else "scrublet_score"
        if score_key in adata.obs:
            adata.obs["doublet_score"] = adata.obs[score_key].to_numpy()
        if "predicted_doublet" in adata.obs:
            adata.obs["doublet_call"] = adata.obs["predicted_doublet"].map({True: "doublet", False: "singlet"})
        else:
            adata.obs["doublet_call"] = "singlet"
        adata.obs["doublet_method"] = "Scrublet"
        n_dbl = int((adata.obs["doublet_call"] == "doublet").sum())
        print(f"[doublets] Scrublet: {n_dbl}/{adata.n_obs} flagged")
        return adata
    if str(method).lower() != "scdblfinder":
        raise NotImplementedError(f"doublet method {method!r} not implemented")

    r_bin = os.environ.get("FLYBASE_RSCRIPT_BIN", "Rscript")
    if not _RSCRIPT.exists():
        raise NotImplementedError(
            f"scDblFinder Rscript not yet ported to {_RSCRIPT}; run the doublet stage on "
            "the HPC R env once provisioned (module R/4.5.2 + bioconductor scDblFinder/zellkonverter)."
        )

    with tempfile.TemporaryDirectory() as td:
        in_h5ad = Path(td) / "in.h5ad"
        out_json = Path(td) / "doublets.json"
        adata.write_h5ad(in_h5ad)
        cmd = [r_bin, str(_RSCRIPT), "--input", str(in_h5ad), "--output", str(out_json),
               "--seed", str(cfg.doublets.get("seed", 123))]
        if cfg.params.get("expected_doublet_rate") not in (None, "auto"):
            cmd += ["--expected-doublet-rate", str(cfg.params["expected_doublet_rate"])]
        subprocess.run(cmd, check=True)
        result = json.loads(out_json.read_text())

    adata.obs["doublet_score"] = [result["scores"].get(bc) for bc in adata.obs_names]
    adata.obs["doublet_call"] = [result["calls"].get(bc, "singlet") for bc in adata.obs_names]
    adata.obs["doublet_method"] = method
    n_dbl = sum(1 for c in adata.obs["doublet_call"] if c == "doublet")
    print(f"[doublets] {method}: {n_dbl}/{adata.n_obs} flagged")
    return adata


if __name__ == "__main__":  # pragma: no cover
    from .base import stage_main

    raise SystemExit(stage_main("doublet_detection"))
