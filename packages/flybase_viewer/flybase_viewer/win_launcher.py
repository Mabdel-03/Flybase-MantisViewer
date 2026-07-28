"""Windows runner for cellxgene + sleek proxy.

Spawns cellxgene launch on the internal port and flybase_sleek_proxy.py on the
public port, forwarding logs to stdout and terminating both when killed.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--public-port", type=int, required=True)
    parser.add_argument("--internal-port", type=int, required=True)
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[3]
    proxy_script = repo_root / "Serving" / "flybase_sleek_proxy.py"
    asset_dir = repo_root / "Serving" / "ui"

    cellxgene_bin = Path(sys.executable).parent / "cellxgene.exe"

    cxg_cmd = [
        str(cellxgene_bin),
        "launch",
        args.dataset,
        "--host",
        "127.0.0.1",
        "--port",
        str(args.internal_port),
        "--X-approximate-distribution",
        "normal",
        "--max-category-items",
        "200",
    ]

    proxy_cmd = [
        sys.executable,
        str(proxy_script),
        "--listen-host",
        "127.0.0.1",
        "--listen-port",
        str(args.public_port),
        "--upstream",
        f"http://127.0.0.1:{args.internal_port}",
        "--asset-dir",
        str(asset_dir),
        "--default-color",
        os.environ.get("CXG_DEFAULT_COLOR", "cell_type"),
        "--default-layout",
        os.environ.get("CXG_DEFAULT_LAYOUT", "X_umap"),
        "--metadata-profile",
        os.environ.get("CXG_METADATA_PROFILE", "full"),
    ]

    if os.environ.get("CXG_STAIN_FIELDS"):
        proxy_cmd.extend(["--stain-fields", os.environ["CXG_STAIN_FIELDS"]])
    if os.environ.get("CXG_SUBSET_FIELDS"):
        proxy_cmd.extend(["--subset-fields", os.environ["CXG_SUBSET_FIELDS"]])
    if os.environ.get("CXG_MINIMAL_DATA_DIR"):
        proxy_cmd.extend(["--minimal-data-dir", os.environ["CXG_MINIMAL_DATA_DIR"]])
    if os.environ.get("CXG_MINIMAL_RENDERER_ENABLED"):
        proxy_cmd.extend(["--minimal-renderer-enabled", os.environ["CXG_MINIMAL_RENDERER_ENABLED"]])

    print(f"[win-launcher] starting upstream cellxgene on port {args.internal_port}...", flush=True)
    cxg_proc = subprocess.Popen(cxg_cmd, env=os.environ)

    print(f"[win-launcher] starting sleek proxy on port {args.public_port} -> {args.internal_port}...", flush=True)
    proxy_proc = subprocess.Popen(proxy_cmd, env=os.environ)

    try:
        while True:
            r1 = cxg_proc.poll()
            r2 = proxy_proc.poll()
            if r1 is not None or r2 is not None:
                break
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for p in (proxy_proc, cxg_proc):
            if p.poll() is None:
                try:
                    p.terminate()
                except Exception:
                    pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
