"""Prefixed, sortable object IDs (Build_Plan §5 uses ``proj_``/``upl_``/… forms).

IDs are ``<prefix>_<26-char ULID>``: time-ordered, URL-safe, collision-resistant,
and self-describing in logs. A tiny dependency-free ULID keeps this importable
from the light API process and the heavy SDK alike.
"""

from __future__ import annotations

import os
import time

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

PREFIXES = {
    "project": "proj",
    "user": "user",
    "upload": "upl",
    "upload_file": "uf",
    "dataset_input": "inp",
    "reference": "ref",
    "marker_file": "marker",
    "processing_plan": "plan",
    "processing_job": "job",
    "processing_task_run": "task",
    "processing_sweep_candidate": "cand",
    "processing_decision": "decision",
    "job_event": "evt",
    "analysis_run": "arun",
    "analysis_event": "aevt",
    "metadata_attachment": "meta",
    "analysis_resource": "ares",
    "analysis_cache": "acache",
    "artifact": "art",
    "dataset": "ds",
    "gene_bag": "bag",
    "viewer_session": "vs",
    "tool_invocation": "tool",
}


def _ulid() -> str:
    """A Crockford-base32 ULID (48-bit ms timestamp + 80 bits randomness)."""
    ms = int(time.time() * 1000) & ((1 << 48) - 1)
    rand = int.from_bytes(os.urandom(10), "big")  # 80 bits
    value = (ms << 80) | rand
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 0x1F])
        value >>= 5
    return "".join(reversed(chars))


def new_id(kind: str) -> str:
    """Return a new prefixed id for ``kind`` (e.g. ``new_id("project")``)."""
    if kind not in PREFIXES:
        raise KeyError(f"unknown id kind {kind!r}; known: {', '.join(sorted(PREFIXES))}")
    return f"{PREFIXES[kind]}_{_ulid()}"
