#!/usr/bin/env python
"""Small reverse proxy that injects the Flybase sleek UI into CELLxGENE.

The proxy keeps the upstream CELLxGENE server untouched: API and static asset
requests are forwarded byte-for-byte, while the root HTML page receives one
stylesheet, one config block, and one script from this repository.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import posixpath
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import Request, urlopen


HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
}


class SleekProxyHandler(BaseHTTPRequestHandler):
    server_version = "FlybaseSleekProxy/1.0"

    def do_HEAD(self) -> None:  # noqa: N802 - stdlib hook name
        self._handle()

    def do_GET(self) -> None:  # noqa: N802 - stdlib hook name
        self._handle()

    def do_POST(self) -> None:  # noqa: N802 - stdlib hook name
        self._handle()

    def do_PUT(self) -> None:  # noqa: N802 - stdlib hook name
        self._handle()

    def do_PATCH(self) -> None:  # noqa: N802 - stdlib hook name
        self._handle()

    def do_DELETE(self) -> None:  # noqa: N802 - stdlib hook name
        self._handle()

    def do_OPTIONS(self) -> None:  # noqa: N802 - stdlib hook name
        self._handle()

    def log_message(self, fmt: str, *args: object) -> None:
        if self.server.verbose:
            super().log_message(fmt, *args)

    def _handle(self) -> None:
        if self.path.startswith("/flybase-ui/data/"):
            self._serve_minimal_data()
            return
        if self.path.startswith("/flybase-ui/"):
            self._serve_asset()
            return
        self._proxy_upstream()

    def _serve_asset(self) -> None:
        asset_name = posixpath.basename(urlsplit(self.path).path)
        if asset_name not in {"flybase_theme.css", "flybase_theme.js"}:
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        asset_path = self.server.asset_dir / asset_name
        try:
            data = asset_path.read_bytes()
        except OSError:
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        mime = mimetypes.guess_type(asset_path.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{mime}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _serve_minimal_data(self) -> None:
        if self.server.minimal_data_dir is None:
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        raw_path = unquote(urlsplit(self.path).path)
        rel = raw_path.removeprefix("/flybase-ui/data/")
        rel = posixpath.normpath(rel).lstrip("/")
        if rel in {"", "."} or rel.startswith("../") or "/../" in rel:
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        data_path = (self.server.minimal_data_dir / rel).resolve()
        try:
            data_path.relative_to(self.server.minimal_data_dir)
            data = data_path.read_bytes()
        except (OSError, ValueError):
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        mime = mimetypes.guess_type(data_path.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        if mime.startswith("text/") or mime == "application/json":
            self.send_header("Content-Type", f"{mime}; charset=utf-8")
        else:
            self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _proxy_upstream(self) -> None:
        body = None
        content_length = self.headers.get("Content-Length")
        if content_length:
            body = self.rfile.read(int(content_length))

        upstream_url = urljoin(self.server.upstream, self.path)
        headers = {
            key: value
            for key, value in self.headers.items()
            if key.lower() not in HOP_BY_HOP_HEADERS
            and key.lower() not in {"host", "accept-encoding", "content-length"}
        }
        headers["Host"] = urlsplit(self.server.upstream).netloc
        headers["Accept-Encoding"] = "identity"
        headers["X-Forwarded-Host"] = self.headers.get("Host", "")
        headers["X-Forwarded-Proto"] = "http"

        request = Request(upstream_url, data=body, headers=headers, method=self.command)
        try:
            with urlopen(request, timeout=self.server.timeout_seconds) as response:
                status = response.status
                reason = response.reason
                response_headers = response.headers
                data = response.read()
        except HTTPError as err:
            status = err.code
            reason = err.reason
            response_headers = err.headers
            data = err.read()
        except URLError as err:
            message = f"Upstream CELLxGENE is unavailable: {err.reason}".encode()
            self.send_response(HTTPStatus.BAD_GATEWAY)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(message)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(message)
            return

        content_type = response_headers.get("Content-Type", "")
        should_inject = (
            self.command in {"GET", "HEAD"}
            and urlsplit(self.path).path in {"", "/"}
            and "text/html" in content_type
        )
        if should_inject:
            data = self._inject_assets(data)

        self.send_response(status, reason)
        for key, value in response_headers.items():
            lower = key.lower()
            if lower in HOP_BY_HOP_HEADERS or lower in {
                "content-length",
                "content-encoding",
                "transfer-encoding",
            }:
                continue
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        if should_inject:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _inject_assets(self, data: bytes) -> bytes:
        html = data.decode("utf-8", errors="replace")
        config = {
            "defaultColor": self.server.default_color,
            "defaultLayout": self.server.default_layout,
            "uiProfile": self.server.ui_profile,
            "metadataProfile": self.server.metadata_profile,
            "primaryFields": self.server.primary_fields,
            "analysisFields": self.server.analysis_fields,
            "advancedFields": self.server.advanced_fields,
            "stainFields": self.server.stain_fields,
            "subsetFields": self.server.subset_fields,
            "geneStainEnabled": self.server.gene_stain_enabled,
            "advancedDrawerEnabled": self.server.advanced_drawer_enabled,
            "minimalRendererEnabled": self.server.minimal_renderer_enabled,
            "minimalDataBase": "/flybase-ui/data/",
            "minimalDefaultEmbedding": self.server.minimal_default_embedding,
        }
        block = "\n".join(
            [
                '<link rel="stylesheet" href="/flybase-ui/flybase_theme.css">',
                "<script>",
                f"window.FLYBASE_SLEEK = {json.dumps(config, sort_keys=True)};",
                "</script>",
                '<script defer src="/flybase-ui/flybase_theme.js"></script>',
            ]
        )
        marker = "</head>"
        if marker in html:
            html = html.replace(marker, f"{block}\n{marker}", 1)
        else:
            html = f"{block}\n{html}"
        return html.encode("utf-8")


class SleekProxyServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, *args: object, **kwargs: object) -> None:
        self.upstream = kwargs.pop("upstream").rstrip("/") + "/"
        self.asset_dir = Path(kwargs.pop("asset_dir")).resolve()
        minimal_data_dir = kwargs.pop("minimal_data_dir")
        self.minimal_data_dir = Path(minimal_data_dir).resolve() if minimal_data_dir else None
        self.default_color = kwargs.pop("default_color")
        self.default_layout = kwargs.pop("default_layout")
        self.ui_profile = kwargs.pop("ui_profile")
        self.metadata_profile = kwargs.pop("metadata_profile")
        self.primary_fields = kwargs.pop("primary_fields")
        self.analysis_fields = kwargs.pop("analysis_fields")
        self.advanced_fields = kwargs.pop("advanced_fields")
        self.stain_fields = kwargs.pop("stain_fields")
        self.subset_fields = kwargs.pop("subset_fields")
        self.gene_stain_enabled = kwargs.pop("gene_stain_enabled")
        self.advanced_drawer_enabled = kwargs.pop("advanced_drawer_enabled")
        self.minimal_renderer_enabled = kwargs.pop("minimal_renderer_enabled")
        self.minimal_default_embedding = kwargs.pop("minimal_default_embedding")
        self.timeout_seconds = kwargs.pop("timeout_seconds")
        self.verbose = kwargs.pop("verbose")
        super().__init__(*args, **kwargs)


def _split_fields(value: str) -> list[str]:
    return [field.strip() for field in value.split(",") if field.strip()]


def _parse_bool(value: str | bool) -> bool:
    if isinstance(value, bool):
        return value
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise argparse.ArgumentTypeError(f"expected a boolean value, got {value!r}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen-host", default="0.0.0.0")
    parser.add_argument("--listen-port", type=int, required=True)
    parser.add_argument("--upstream", required=True)
    parser.add_argument("--asset-dir", required=True)
    parser.add_argument("--minimal-data-dir", default="")
    parser.add_argument("--default-color", default="cell_type_v2")
    parser.add_argument("--default-layout", default="X_umap")
    parser.add_argument("--ui-profile", choices=["minimal", "sleek", "full"], default="minimal")
    parser.add_argument("--metadata-profile", choices=["sleek", "full"], default="sleek")
    parser.add_argument(
        "--primary-fields",
        default="cell_type_v2,cell_type_v2_broad,tissue,sex,age,sex_age,dataset",
    )
    parser.add_argument(
        "--analysis-fields",
        default=(
            "cell_type_v2_resolution,cell_type_v2_fine,leiden_res0_5,"
            "cell_type_v2_broad_low_confidence,cell_type_v2_fine_low_confidence,"
            "cell_type_v2_broad_confidence,cell_type_v2_fine_confidence"
        ),
    )
    parser.add_argument(
        "--advanced-fields",
        default="cell_type,cell_type_atlas,afca_annotation,fca_annotation,afca_annotation_broad",
    )
    parser.add_argument(
        "--stain-fields",
        default=(
            "cell_type_v2,cell_type_v2_broad,cell_type_v2_fine,tissue,sex,age,"
            "sex_age,dataset,leiden_res0_2,leiden_res0_5,leiden_res1"
        ),
    )
    parser.add_argument(
        "--subset-fields",
        default=(
            "cell_type_v2,cell_type_v2_broad,cell_type_v2_fine,tissue,sex,age,"
            "sex_age,dataset,cell_type_v2_resolution,cell_type_v2_broad_confidence,"
            "cell_type_v2_fine_confidence,leiden_res0_5"
        ),
    )
    parser.add_argument("--gene-stain-enabled", type=_parse_bool, default=True)
    parser.add_argument("--advanced-drawer-enabled", type=_parse_bool, default=True)
    parser.add_argument("--minimal-renderer-enabled", type=_parse_bool, default=True)
    parser.add_argument("--minimal-default-embedding", default="umap")
    parser.add_argument("--timeout-seconds", type=float, default=120.0)
    parser.add_argument("--verbose", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    server = SleekProxyServer(
        (args.listen_host, args.listen_port),
        SleekProxyHandler,
        upstream=args.upstream,
        asset_dir=args.asset_dir,
        minimal_data_dir=args.minimal_data_dir,
        default_color=args.default_color,
        default_layout=args.default_layout,
        ui_profile=args.ui_profile,
        metadata_profile=args.metadata_profile,
        primary_fields=_split_fields(args.primary_fields),
        analysis_fields=_split_fields(args.analysis_fields),
        advanced_fields=_split_fields(args.advanced_fields),
        stain_fields=_split_fields(args.stain_fields),
        subset_fields=_split_fields(args.subset_fields),
        gene_stain_enabled=args.gene_stain_enabled,
        advanced_drawer_enabled=args.advanced_drawer_enabled,
        minimal_renderer_enabled=args.minimal_renderer_enabled,
        minimal_default_embedding=args.minimal_default_embedding,
        timeout_seconds=args.timeout_seconds,
        verbose=args.verbose,
    )
    print(
        "[sleek-proxy] listening on "
        f"{args.listen_host}:{args.listen_port} -> {args.upstream}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
