"""Runtime patch for cellxgene 1.3.0 / flatbuffers compatibility.

`flatbuffers.Builder.Output()` returns a `bytearray`. Recent Werkzeug/Flask
versions require response bodies to be `bytes`, so cellxgene's layout/data/var
endpoints return 200 OK with `Content-Length: 0` and raise
"AssertionError: applications must write bytes".

This module monkey-patches `server.common.fbs.matrix.encode_matrix_fbs` so it
returns `bytes(...)` instead of a `bytearray`. Importing this module before
cellxgene starts is sufficient; the patch lives in the cellxgene process and
 does not modify installed packages.
"""
from __future__ import annotations


def _patch() -> None:
    try:
        import server.common.fbs.matrix as _matrix  # type: ignore[import]
    except ImportError:  # pragma: no cover - cellxgene not present in test env
        return

    if getattr(_matrix, "_flybase_fbs_bytes_patch_applied", False):
        return

    _original = _matrix.encode_matrix_fbs

    def _encode_bytes(*args, **kwargs):  # noqa: ANN002, ANN003
        result = _original(*args, **kwargs)
        if isinstance(result, bytearray):
            return bytes(result)
        return result

    _matrix.encode_matrix_fbs = _encode_bytes
    _matrix._flybase_fbs_bytes_patch_applied = True  # type: ignore[attr-defined]


_patch()
