"""Live viewer reverse-proxy — single-active-session-at-root strategy.

cellxgene (and the sleek proxy fronting it) serve their assets and REST API at
ABSOLUTE root paths (``/static/*``, ``/api/v0.2/*``, ``/flybase-ui/*``), so a
``/viewer/{id}/`` path-prefix cannot host them without rewriting cellxgene's
bundled URLs. For the demo we instead run ONE active viewer and forward those
specific root paths to its origin (the sleek proxy on the compute node's
loopback). The platform's own API lives at ``/api/health``/``/api/datasets``/…
(never ``/api/v0.2/``), so the two never collide.

A module-level registry holds the active origin, set when a live session opens
and access is verified. Only these known cellxgene root prefixes are forwarded;
everything else stays with the platform SPA + API.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx
from fastapi import Request, Response
from fastapi.responses import StreamingResponse

# cellxgene / sleek-proxy root path prefixes that must reach the viewer origin.
VIEWER_ROOT_PREFIXES = ("api/v0.2", "static", "flybase-ui")

# Shared async HTTP client for viewer proxying. A single client reuses
# connections (crucial on Windows where ephemeral-port exhaustion causes
# httpx.ReadError) and avoids the cost of spinning one up per asset request.
_proxy_client = httpx.AsyncClient(timeout=httpx.Timeout(600.0), follow_redirects=False)

# Hop-by-hop headers not forwarded (RFC 7230).
_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "host", "content-length",
}


@dataclass
class ActiveViewer:
    viewer_session_id: str
    project_id: str
    origin: str  # e.g. http://127.0.0.1:5005


# Single active viewer for the demo (one atlas). A real multi-session deployment
# uses subdomain-per-session; this is the documented MVP fallback.
_active: ActiveViewer | None = None


def set_active_viewer(viewer_session_id: str, project_id: str, origin: str) -> None:
    global _active
    _active = ActiveViewer(viewer_session_id, project_id, origin.rstrip("/"))


def clear_active_viewer(viewer_session_id: str | None = None) -> None:
    global _active
    if viewer_session_id is None or (_active and _active.viewer_session_id == viewer_session_id):
        _active = None


def active_viewer() -> ActiveViewer | None:
    return _active


def is_viewer_root_path(path: str) -> bool:
    p = path.lstrip("/")
    return any(p == pre or p.startswith(pre + "/") for pre in VIEWER_ROOT_PREFIXES)


async def forward_to_origin(request: Request, path: str) -> Response:
    """Stream ``request`` to the active viewer origin at the same root path."""
    av = _active
    if av is None:
        return Response(status_code=503, content=b"no active viewer session")

    url = f"{av.origin}/{path.lstrip('/')}"
    fwd_headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP}
    body = await request.body()
    # Avoid sending `Content-Length: 0` on bodiless methods. Some upstream
    # servers (and urllib.request in the sleek proxy) treat a GET with a body
    # as malformed and close the socket, which surfaces as httpx.ReadError.
    content = None if request.method in {"GET", "HEAD"} else body

    req = _proxy_client.build_request(
        request.method, url, headers=fwd_headers,
        params=request.query_params, content=content,
    )
    upstream = await _proxy_client.send(req, stream=True)
    resp_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in _HOP}

    async def body_iter():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()

    return StreamingResponse(
        body_iter(), status_code=upstream.status_code, headers=resp_headers,
        media_type=upstream.headers.get("content-type"),
    )
