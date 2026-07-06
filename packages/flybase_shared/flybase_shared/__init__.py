"""flybase_shared — cross-package primitives (ids, enums, config IO, paths, schemas).

Deliberately light: no scanpy/anndata/FastAPI imports, so both the API process
and the heavy SDK can depend on it.
"""

from __future__ import annotations

__version__ = "0.1.0"

from . import configio, enums, ids, paths, schemas  # noqa: F401
