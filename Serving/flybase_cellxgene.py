#!/usr/bin/env python
"""CELLxGENE launcher shim for the Flybase platform.

CELLxGENE 1.3.0's FlatBuffers encoder returns ``bytearray``. Newer
Flask/Werkzeug stacks used in the serving env require WSGI applications to write
``bytes``. Without this shim, large binary endpoints such as
``/api/v0.2/annotations/obs`` can advertise a Content-Length and then close with
``AssertionError: applications must write bytes``. This launcher keeps the
installed package untouched and patches only the process it starts.
"""
from __future__ import annotations

import sys

from server.common.fbs import matrix as fbs_matrix


_encode_matrix_fbs = fbs_matrix.encode_matrix_fbs


def encode_matrix_fbs_bytes(*args, **kwargs):
    return bytes(_encode_matrix_fbs(*args, **kwargs))


fbs_matrix.encode_matrix_fbs = encode_matrix_fbs_bytes

# These modules import encode_matrix_fbs by name, so patch their module-level
# references as well.
try:
    import server.data_anndata.anndata_adaptor as anndata_adaptor

    anndata_adaptor.encode_matrix_fbs = encode_matrix_fbs_bytes
except Exception:
    pass

try:
    import server.data_common.data_adaptor as data_adaptor

    data_adaptor.encode_matrix_fbs = encode_matrix_fbs_bytes
except Exception:
    pass

from server.cli.cli import cli  # noqa: E402


if __name__ == "__main__":
    sys.exit(cli())
