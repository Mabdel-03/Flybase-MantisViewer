#!/bin/bash
#SBATCH -J fly_cxg
#SBATCH -t 08:00:00
#SBATCH -n 4
#SBATCH --mem=48G
#SBATCH -p mit_normal
#SBATCH --mail-type=BEGIN,FAIL
# NOTE: account is mit_general (your default); partition mit_normal caps at 12h.
# For a longer-lived demo service use mit_preemptable (-p mit_preemptable, 2 days)
# and accept it may be requeued. Bump --mem if serving several datasets at once.

# Flybase — launch the CELLxGENE viewer on a compute node.
#
# Two modes:
#   single  : `cellxgene launch <one .h5ad>`        (default; serves v2)
#   gateway : `cellxgene-gateway` over FLY_SERVE_DIR (serves ALL variants, 1 URL)
#
# cellxgene has NO built-in auth and binds 0.0.0.0 on the compute node, which is
# not publicly reachable. You reach it from your laptop via an SSH tunnel — the
# tunnel IS the access control. This script prints the exact tunnel command.
#
# Usage (from the repo root; quote the spaced bucket dirs):
#   sbatch "1 - Platform/Serving/run_cellxgene.sh"                         # single, v2 variant
#   sbatch "1 - Platform/Serving/run_cellxgene.sh" single "1 - Platform/serve/age/fly_annotated.h5ad"
#   sbatch "1 - Platform/Serving/run_cellxgene.sh" gateway                 # all variants in 1 - Platform/serve/
#   bash   "1 - Platform/Serving/run_cellxgene.sh" single "1 - Platform/serve/sex/fly_annotated.h5ad"  # interactive
set -euo pipefail

if [[ -n "${REPO_ROOT:-}" && -f "${REPO_ROOT}/config/paths.sh" ]]; then
    :
else
    _SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    REPO_ROOT="$(cd "${_SCRIPT_DIR}/../.." && pwd)"
fi
source "${REPO_ROOT}/config/paths.sh"

MODE="${1:-single}"
DATASET="${2:-${CXG_DATASET}}"

mkdir -p "${FLY_LOGS}"
export HDF5_USE_FILE_LOCKING=FALSE
export PYTHONUNBUFFERED=1

# The user's ~/.bashrc hardcodes another env onto PATH, so `conda activate` alone
# can resolve `cellxgene`/`python` to the wrong env. We activate (for its runtime
# libs) AND invoke the binary by ABSOLUTE path so the right env always wins.
set +u
source "${CONDA_INIT_SCRIPT}"
conda activate "${CXG_ENV}"
set -u
CXG_BIN="${CXG_ENV}/bin/cellxgene"
GATEWAY_BIN="${CXG_ENV}/bin/cellxgene-gateway"
PY_BIN="${CXG_ENV}/bin/python"
if [[ ! -x "${CXG_BIN}" ]]; then
    echo "ERROR: cellxgene not found at ${CXG_BIN} — run: bash \"1 - Platform/Serving/setup_cxg_env.sh\"" >&2
    exit 1
fi
if [[ ! -x "${GATEWAY_BIN}" ]]; then
    echo "ERROR: cellxgene-gateway not found at ${GATEWAY_BIN} — run: bash \"1 - Platform/Serving/setup_cxg_env.sh\"" >&2
    exit 1
fi
if [[ "${CXG_UI_MODE}" == "sleek" && ! -f "${CXG_SLEEK_PROXY}" ]]; then
    echo "ERROR: sleek proxy not found at ${CXG_SLEEK_PROXY}" >&2
    exit 1
fi
if [[ "${CXG_UI_MODE}" == "sleek" && "${CXG_MINIMAL_RENDERER_ENABLED}" == "true" \
      && ! -f "${CXG_MINIMAL_DATA_DIR}/minimal_schema.json" ]]; then
    echo "ERROR: minimal UMAP sidecar not found at ${CXG_MINIMAL_DATA_DIR}/minimal_schema.json" >&2
    echo "       build it with: python \"${CXG_MINIMAL_SIDECAR_BUILDER}\" \"${DATASET}\" --out-dir \"${CXG_MINIMAL_DATA_DIR}\" --stain-fields \"${CXG_STAIN_FIELDS}\" --subset-fields \"${CXG_SUBSET_FIELDS}\"" >&2
    exit 1
fi
if [[ ! -f "${CXG_LAUNCHER}" ]]; then
    echo "ERROR: Flybase cellxgene launcher not found at ${CXG_LAUNCHER}" >&2
    exit 1
fi
CELLXGENE_CMD=( "${PY_BIN}" "${CXG_LAUNCHER}" )

NODE="$(hostname -f 2>/dev/null || hostname)"
# Default to the ORCD/Engaging login node; override by exporting CXG_LOGIN_HOST.
LOGIN_HINT="${CXG_LOGIN_HOST:-${SLURM_SUBMIT_HOST:-orcd-login001.mit.edu}}"

cat <<BANNER

========================================================================
  CELLxGENE viewer starting
  mode    : ${MODE}
  node    : ${NODE}
  port    : ${CXG_PORT}
  ui      : ${CXG_UI_MODE}
  dataset : ${DATASET}
  env     : ${CXG_ENV}
------------------------------------------------------------------------
  To reach it from YOUR LAPTOP, open a second terminal and run:

      ssh -N -L ${CXG_PORT}:${NODE}:${CXG_PORT} ${USER}@${LOGIN_HINT}

  then browse to:   http://localhost:${CXG_PORT}
  (leave that ssh running; Ctrl-C it when done. The tunnel is your auth —
   only people who can SSH to the cluster can connect.)
========================================================================

BANNER

# --X-approximate-distribution normal: X is already log1p(normalize_total(1e4)),
#   so diffexp must treat it as ~normal (difference of log-means), NOT re-log it.
# --max-category-items 200: cell_type has 163 levels; default cap (100) would hide it.
IFS=',' read -r -a CXG_EMBEDDING_LIST <<< "${CXG_EMBEDDINGS}"
EMBEDDING_ARGS=()
for embedding in "${CXG_EMBEDDING_LIST[@]}"; do
    embedding="${embedding//[[:space:]]/}"
    [[ -n "${embedding}" ]] && EMBEDDING_ARGS+=( --embedding "${embedding}" )
done
COMMON_ARGS=( --host 0.0.0.0 --port "${CXG_PORT}"
              --X-approximate-distribution normal
              --max-category-items 200
              "${EMBEDDING_ARGS[@]}" )
CELLXGENE_ARGS=( --X-approximate-distribution normal --max-category-items 200
                 "${EMBEDDING_ARGS[@]}" )

cleanup_children() {
    [[ -n "${PROXY_PID:-}" ]] && kill "${PROXY_PID}" 2>/dev/null || true
    [[ -n "${CXG_PID:-}" ]] && kill "${CXG_PID}" 2>/dev/null || true
}

wait_for_origin() {
    local url="$1"
    shift
    local pids=( "$@" )
    local i
    for i in $(seq 1 300); do  # up to 10 min for the full v2 object to load
        local pid
        for pid in "${pids[@]}"; do
            kill -0 "${pid}" 2>/dev/null || return 1
        done
        curl -sf "${url}/api/v0.2/config" >/dev/null 2>&1 && return 0
        sleep 2
    done
    return 1
}

cleanup_gateway_runtime() {
    [[ -n "${GATEWAY_RUNTIME:-}" ]] && rm -rf -- "${GATEWAY_RUNTIME}"
}

run_sleek_single() {
    if [[ ! -f "${DATASET}" ]]; then
        echo "ERROR: dataset not found: ${DATASET}" >&2
        echo "       prep one first: python \"1 - Platform/Serving/prep_for_cellxgene.py\" --in <annotated.h5ad> --out ${DATASET}" >&2
        exit 1
    fi
    trap cleanup_children TERM INT EXIT

    echo "[run] sleek single dataset: ${DATASET}"
    echo "[run] cellxgene upstream: 127.0.0.1:${CXG_INTERNAL_PORT}"
    echo "[run] sleek proxy      : 0.0.0.0:${CXG_PORT}"
    "${CELLXGENE_CMD[@]}" launch "${DATASET}" \
        --host 127.0.0.1 --port "${CXG_INTERNAL_PORT}" \
        --title "FCA/AFCA whole body - v2" \
        "${CELLXGENE_ARGS[@]}" &
    CXG_PID=$!

    "${PY_BIN}" "${CXG_SLEEK_PROXY}" \
        --listen-host 0.0.0.0 \
        --listen-port "${CXG_PORT}" \
        --upstream "http://127.0.0.1:${CXG_INTERNAL_PORT}" \
        --asset-dir "${CXG_UI_ASSET_DIR}" \
        --minimal-data-dir "${CXG_MINIMAL_DATA_DIR}" \
        --default-color "${CXG_DEFAULT_COLOR}" \
        --default-layout "${CXG_DEFAULT_LAYOUT}" \
        --ui-profile "${CXG_UI_PROFILE}" \
        --metadata-profile "${CXG_METADATA_PROFILE}" \
        --stain-fields "${CXG_STAIN_FIELDS}" \
        --subset-fields "${CXG_SUBSET_FIELDS}" \
        --gene-stain-enabled "${CXG_GENE_STAIN_ENABLED}" \
        --advanced-drawer-enabled "${CXG_ADVANCED_DRAWER_ENABLED}" \
        --minimal-renderer-enabled "${CXG_MINIMAL_RENDERER_ENABLED}" \
        --minimal-default-embedding "${CXG_MINIMAL_DEFAULT_EMBEDDING}" &
    PROXY_PID=$!

    if wait_for_origin "http://127.0.0.1:${CXG_PORT}" "${PROXY_PID}" "${CXG_PID}"; then
        echo "[run] sleek viewer is serving on port ${CXG_PORT}"
    else
        echo "[run] ERROR: sleek viewer did not answer before timeout or a child process died" >&2
        exit 1
    fi

    wait -n "${CXG_PID}" "${PROXY_PID}"
}

if [[ "${MODE}" == "gateway" ]]; then
    if [[ "${CXG_UI_MODE}" == "sleek" ]]; then
        echo "[run] NOTE: gateway mode uses native CELLxGENE UI; sleek mode is single-dataset only for now."
    fi
    if [[ ! -d "${FLY_SERVE_DIR}" ]]; then
        echo "ERROR: FLY_SERVE_DIR not found: ${FLY_SERVE_DIR}" >&2; exit 1
    fi
    RUNTIME_PARENT="${TMPDIR:-/tmp}"
    if [[ "${RUNTIME_PARENT}" == *" "* ]]; then
        echo "[run] TMPDIR contains spaces; using /tmp for gateway runtime"
        RUNTIME_PARENT="/tmp"
    fi
    GATEWAY_RUNTIME="${RUNTIME_PARENT%/}/flybase-cxg-gateway-${SLURM_JOB_ID:-$$}"
    rm -rf -- "${GATEWAY_RUNTIME}"
    mkdir -p "${GATEWAY_RUNTIME}/bin"
    ln -s "${FLY_SERVE_DIR}" "${GATEWAY_RUNTIME}/serve"
    {
        printf '#!/bin/bash\n'
        printf 'exec %q %q "$@"\n' "${PY_BIN}" "${CXG_LAUNCHER}"
    } > "${GATEWAY_RUNTIME}/bin/cellxgene"
    chmod +x "${GATEWAY_RUNTIME}/bin/cellxgene"
    trap cleanup_gateway_runtime EXIT

    echo "[run] gateway over ${FLY_SERVE_DIR} (all variants)"
    echo "[run] gateway runtime: ${GATEWAY_RUNTIME}"
    export CELLXGENE_LOCATION="${GATEWAY_RUNTIME}/bin/cellxgene"
    export CELLXGENE_DATA="${GATEWAY_RUNTIME}/serve"
    export CELLXGENE_ARGS="--X-approximate-distribution normal --max-category-items 200"
    export GATEWAY_HOST="0.0.0.0"
    export GATEWAY_PORT="${CXG_PORT}"
    "${GATEWAY_BIN}"
else
    if [[ "${CXG_UI_MODE}" == "sleek" ]]; then
        run_sleek_single
        exit $?
    fi
    if [[ ! -f "${DATASET}" ]]; then
        echo "ERROR: dataset not found: ${DATASET}" >&2
        echo "       prep one first: python \"1 - Platform/Serving/prep_for_cellxgene.py\" --in <annotated.h5ad> --out ${DATASET}" >&2
        exit 1
    fi
    echo "[run] single dataset: ${DATASET}"
    exec "${CELLXGENE_CMD[@]}" launch "${DATASET}" --title "FCA/AFCA whole body - v2" "${COMMON_ARGS[@]}"
fi
