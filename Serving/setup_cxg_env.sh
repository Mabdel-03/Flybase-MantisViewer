#!/bin/bash
# =============================================================================
# Flybase — build the lightweight CELLxGENE serving env.
#
# Creates a fresh conda env (CXG_ENV, default .../conda_envs/cxg) holding the
# cellxgene Annotate viewer (`cellxgene launch`) + cellxgene-gateway. This is
# deliberately SEPARATE from the heavy BatchCorrection_SingleCell env: the
# viewer only needs scanpy/anndata to read the .h5ad and cellxgene to serve it.
#
# Idempotent: re-running with an existing env is a no-op unless --force.
#
# Usage:
#   bash "1 - Platform/Serving/setup_cxg_env.sh"           # create if missing
#   bash "1 - Platform/Serving/setup_cxg_env.sh" --force   # recreate from scratch
# =============================================================================
set -euo pipefail

FORCE=0
[[ "${1:-}" == "--force" ]] && FORCE=1

# Resolve REPO_ROOT (honor pre-exported; fall back to this file's location).
if [[ -n "${REPO_ROOT:-}" && -f "${REPO_ROOT}/config/paths.sh" ]]; then
    :
else
    _SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    REPO_ROOT="$(cd "${_SCRIPT_DIR}/../.." && pwd)"
fi
source "${REPO_ROOT}/config/paths.sh"

echo "[setup] CXG_ENV = ${CXG_ENV}"

set +u
source "${CONDA_INIT_SCRIPT}"
set -u

# IMPORTANT: the user's ~/.bashrc hardcodes another env's bin dir onto PATH, so
# `conda activate` + bare `pip`/`python` can resolve to the WRONG env (deps then
# install into the wrong place). We therefore call the env's own python/pip by
# ABSOLUTE path — never trust PATH order here.
CXG_PY="${CXG_ENV}/bin/python"
CXG_CXG="${CXG_ENV}/bin/cellxgene"
CXG_GATEWAY="${CXG_ENV}/bin/cellxgene-gateway"

if [[ -d "${CXG_ENV}" ]]; then
    if [[ "${FORCE}" == "1" ]]; then
        echo "[setup] --force: removing existing env ${CXG_ENV}"
        conda env remove -p "${CXG_ENV}" -y
    else
        echo "[setup] env already exists. Re-run with --force to recreate. Verifying cellxgene..."
        if [[ -x "${CXG_CXG}" ]] && [[ -x "${CXG_GATEWAY}" ]] \
           && "${CXG_CXG}" --version >/dev/null 2>&1; then
            "${CXG_CXG}" --version | sed 's/^/[setup] /'
            echo "[setup] cellxgene-gateway present at ${CXG_GATEWAY}"
            echo "[setup] OK."
            exit 0
        fi
        echo "[setup] cellxgene/cellxgene-gateway missing or broken in env — re-run with --force to recreate." >&2
        exit 1
    fi
fi

# Python 3.11: cellxgene 1.3.0 supports 3.10-3.12; 3.11 is the safe middle.
# Avoid 3.13 (cellxgene's pinned deps don't build there yet).
# Prefer mamba (fast) but fall back to conda so this works on a base without it.
if command -v mamba >/dev/null 2>&1; then
    CREATE_CMD="mamba"
elif command -v conda >/dev/null 2>&1; then
    CREATE_CMD="conda"
else
    echo "[setup] ERROR: neither mamba nor conda found on PATH after sourcing ${CONDA_INIT_SCRIPT}" >&2
    exit 1
fi
echo "[setup] creating env with Python 3.11 using ${CREATE_CMD} ..."
"${CREATE_CMD}" create -p "${CXG_ENV}" -y python=3.11 pip

echo "[setup] pip installing cellxgene + cellxgene-gateway (into ${CXG_ENV} by abs path) ..."
# cellxgene pulls a known-good Flask/anndata stack itself; let it pin. Using the
# env's own python -m pip guarantees it lands in THIS env regardless of PATH.
"${CXG_PY}" -m pip install --no-cache-dir cellxgene cellxgene-gateway

echo ""
echo "[setup] versions (resolved from ${CXG_ENV}):"
"${CXG_PY}" -c "import sys, anndata; print('  python   ', sys.version.split()[0]); \
print('  anndata  ', anndata.__version__); print('  prefix   ', sys.prefix)" 2>/dev/null
"${CXG_CXG}" --version 2>&1 | sed 's/^/  cellxgene /'
# sanity: the matrix-server module must be importable from THIS env
"${CXG_PY}" -c "import server.app.app" 2>/dev/null \
    && echo "  server    OK (cellxgene matrix server importable)" \
    || { echo "  server    FAIL — env not self-contained" >&2; exit 1; }
"${CXG_PY}" -c "import cellxgene_gateway.gateway" 2>/dev/null \
    && echo "  gateway   OK (cellxgene-gateway importable)" \
    || { echo "  gateway   FAIL — env not self-contained" >&2; exit 1; }
echo "  gateway   $( [[ -x "${CXG_GATEWAY}" ]] && echo present || echo 'NOT FOUND' )"
echo ""
echo "[setup] done. Activate with:  conda activate ${CXG_ENV}"
