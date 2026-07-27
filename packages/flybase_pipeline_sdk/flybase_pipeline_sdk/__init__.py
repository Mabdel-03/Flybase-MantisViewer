"""flybase_pipeline_sdk — dataset-agnostic processing SDK.

Derived from rosmap_tx@0fe39f7 (config/manifest/validate machinery lifted and
generalized) plus the already-species-agnostic fly stage bodies in the sibling
``0 - Data Prep`` submodule. Callable from the API, the CLI, dry-run tests, and
(later) the chatbot tool layer.
"""

from __future__ import annotations

__version__ = "0.1.0"

from . import catalog, external, manifests, markers, models, planning, presets, references, selectors, validate  # noqa: F401
from .ann_data_contracts import validate_analysis_h5ad, validate_viewer_h5ad  # noqa: F401
from .intake import inspect_upload  # noqa: F401
from .markers import load_marker_net, validate_marker_file  # noqa: F401
from .planning import PlanBlockedError, create_processing_plan  # noqa: F401
from .references import GeneMapper, load_reference_registry, resolve_reference  # noqa: F401
