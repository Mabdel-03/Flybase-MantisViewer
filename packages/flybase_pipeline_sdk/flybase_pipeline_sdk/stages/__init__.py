"""Stage drivers — the processing bodies, refactored into importable functions.

Each stage is a callable ``(adata, StageConfig) -> adata`` (plus a thin __main__
that reads ``--stage-config JSON`` per Build_Plan §15.5), ported from the
already-species-agnostic fly workflow in ``0 - Data Prep`` and the ROSMAP
reference pipeline, with every biological parameter read from the resolved preset
(never hardcoded). The heavy single-cell imports (scanpy/anndata/harmonypy/
decoupler) live inside the stage bodies, so importing this package is cheap.
"""

from __future__ import annotations

from .base import STAGE_REGISTRY, StageConfig, get_stage, register_stage, run_chain  # noqa: F401

# Importing each module registers its stage(s) via the @register_stage decorator.
from . import (  # noqa: F401,E402
    annotation,
    clustering,
    doublets,
    integration,
    normalize,
    qc,
    validate_input,
    viewer_prep,
)
