"""flybase_api — FastAPI orchestrator for the Flybase processing platform.

Light process: it renders Slurm bundles and polls; it never imports the heavy
single-cell stack (scanpy/anndata live in the SDK's processing extra, run inside
stage wrappers on the HPC).
"""

from __future__ import annotations

__version__ = "0.1.0"
