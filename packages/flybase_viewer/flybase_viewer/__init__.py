"""flybase_viewer — wraps the existing Serving/ CELLxGENE stack.

Light pieces (launcher, session_manager) are importable without anndata so the
API can launch/manage viewer sessions; heavy pieces (legacy_serving_adapter for
prep/sidecar, validators) import anndata lazily and run in the processing env.
"""

from __future__ import annotations

__version__ = "0.1.0"

from .launcher import (  # noqa: F401
    LaunchSpec,
    LocalDryRunViewerLauncher,
    LocalProcessViewerLauncher,
    ViewerLauncher,
    render_launch,
)
from .session_manager import SessionRecord, SessionStore, ViewerSessionManager  # noqa: F401
