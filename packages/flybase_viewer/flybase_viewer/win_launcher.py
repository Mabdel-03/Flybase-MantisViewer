"""Windows runner for cellxgene + sleek proxy.

Spawns cellxgene launch on the internal port and flybase_sleek_proxy.py on the
public port, forwarding logs to stdout and terminating both when killed.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


def _find_cellxgene() -> list[str]:
    """Return the cellxgene launch command.

    Tries multiple discovery strategies so the launcher works across different
    Windows Python installations (pip, conda, venv, global).

    Note: cellxgene is typically installed as a bundled .exe (not a Python
    module), so ``python -m cellxgene`` is only tried when the .exe is not
    found on PATH. The FlatBuffers bytearray->bytes patch
    (``Serving/flybase_cellxgene.py``) is only effective when cellxgene runs
    as a Python module — but most Windows installs use the bundled .exe.
    """
    # 1. shutil.which — finds cellxgene.exe on PATH (pip global/user installs).
    exe = shutil.which("cellxgene")
    if exe:
        return [exe]

    # 2. Look in common locations relative to the Python executable.
    py_dir = Path(sys.executable).parent
    candidates = [
        py_dir / "cellxgene.exe",
        py_dir / "Scripts" / "cellxgene.exe",
    ]
    for c in candidates:
        if c.exists():
            return [str(c)]

    # 3. Run as a Python module (works when cellxgene is pip-installed in the
    #    current environment but no .exe shim exists on PATH).
    try:
        result = subprocess.run(
            [sys.executable, "-m", "cellxgene", "--version"],
            capture_output=True, timeout=10,
        )
        if result.returncode == 0:
            return [sys.executable, "-m", "cellxgene"]
    except Exception:
        pass

    print(
        "[win-launcher] ERROR: cannot find cellxgene. "
        "Install it with: pip install cellxgene",
        file=sys.stderr, flush=True,
    )
    sys.exit(1)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--public-port", type=int, required=True)
    parser.add_argument("--internal-port", type=int, required=True)
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[3]
    proxy_script = repo_root / "Serving" / "flybase_sleek_proxy.py"
    asset_dir = repo_root / "Serving" / "ui"
    if not proxy_script.is_file():
        print(
            f"[win-launcher] ERROR: sleek proxy not found at {proxy_script}",
            file=sys.stderr, flush=True,
        )
        return 4

    cxg_base = _find_cellxgene()
    cxg_cmd = [
        *cxg_base,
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
    # Ensure the cellxgene FBS bytes patch is on PYTHONPATH so the layout/data
    # endpoints return valid bytes instead of bytearray (flatbuffers compatibility).
    serving_dir = str(repo_root / "Serving")
    env = dict(os.environ)
    if env.get("PYTHONPATH"):
        env["PYTHONPATH"] = f"{serving_dir}{os.pathsep}{env['PYTHONPATH']}"
    else:
        env["PYTHONPATH"] = serving_dir

    ui_profile = os.environ.get("CXG_UI_MODE", "sleek")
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
        "--ui-profile",
        ui_profile,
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
    try:
        cxg_proc = subprocess.Popen(cxg_cmd, env=env)
    except FileNotFoundError:
        print(
            f"[win-launcher] ERROR: cellxgene executable not found: {cxg_cmd[0]}",
            file=sys.stderr, flush=True,
        )
        return 2
    except Exception as exc:
        print(
            f"[win-launcher] ERROR: failed to start cellxgene: {exc}",
            file=sys.stderr, flush=True,
        )
        return 2

    print(f"[win-launcher] starting sleek proxy on port {args.public_port} -> {args.internal_port}...", flush=True)
    try:
        proxy_proc = subprocess.Popen(proxy_cmd, env=env)
    except Exception as exc:
        print(
            f"[win-launcher] ERROR: failed to start sleek proxy: {exc}",
            file=sys.stderr, flush=True,
        )
        cxg_proc.terminate()
        cxg_proc.wait()
        return 3

    exit_code = 0
    try:
        while True:
            r1 = cxg_proc.poll()
            r2 = proxy_proc.poll()
            if r1 is not None or r2 is not None:
                if r1 is not None and r1 != 0:
                    print(
                        f"[win-launcher] cellxgene exited with code {r1}",
                        file=sys.stderr, flush=True,
                    )
                    exit_code = r1
                if r2 is not None and r2 != 0:
                    print(
                        f"[win-launcher] sleek proxy exited with code {r2}",
                        file=sys.stderr, flush=True,
                    )
                    exit_code = exit_code or r2
                break
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for p in (proxy_proc, cxg_proc):
            if p.poll() is None:
                try:
                    p.terminate()
                    p.wait(timeout=5)
                except Exception:
                    try:
                        p.kill()
                    except Exception:
                        pass
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
