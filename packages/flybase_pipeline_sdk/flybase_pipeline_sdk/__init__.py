"""flybase_pipeline_sdk — dataset-agnostic processing SDK.

Derived from rosmap_tx@0fe39f7 (config/manifest/validate machinery lifted and
generalized) plus the already-species-agnostic fly stage bodies in the sibling
``0 - Data Prep`` submodule. Callable from the API, the CLI, dry-run tests, and
(later) the chatbot tool layer.
"""

from __future__ import annotations

__version__ = "0.1.0"

from . import manifests, presets, validate  # noqa: F401
