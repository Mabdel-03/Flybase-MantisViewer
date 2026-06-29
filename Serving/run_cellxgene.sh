#!/bin/bash
#SBATCH -J fly_cxg
#SBATCH -t 08:00:00
#SBATCH -n 4
#SBATCH --mem=48G
#SBATCH -p mit_normal
#SBATCH --mail-type=BEGIN,FAIL
#SBATCH -o fly_cxg_%j.out
# NOTE: account is mit_general (your default); partition mit_normal caps at 12h.
# For a longer-lived demo service use mit_preemptable (-p mit_preemptable, 2 days)
# and accept it may be requeued. Bump --mem if serving several datasets at once.
#
# LOG LOCATION: #SBATCH directives cannot expand ${FLY_LOGS} (env vars aren't set
# at directive-parse time), so a bare `sbatch` writes fly_cxg_<jobid>.out in the
# directory you submit FROM. To centralize logs under the repo's Logs dir, pass
# -o on the command line (the dir must already exist):
#   source config/paths.sh && mkdir -p "$FLY_LOGS"
#   sbatch -o "$FLY_LOGS/fly_cxg_%j.out" "1 - Platform/Serving/run_cellxgene.sh"

# Flybase — launch the CELLxGENE viewer on a compute node.
#
# Two modes:
#   single  : `cellxgene launch <one .h5ad>`        (default; serves v2)
#   gateway : `cellxgene-gateway` over FLY_SERVE_DIR (serves ALL variants, 1 URL)
#
# cellxgene has NO built-in auth and compute nodes have no PUBLIC inbound ports.
# By default this script binds the viewer to the node's LOOPBACK (CXG_BIND_HOST=
# 127.0.0.1) and you reach it via an SSH ProxyJump tunnel — so the tunnel is true
# access control (no other cluster job can reach the port). Set CXG_BIND_HOST=
# 0.0.0.0 to expose it on the node interface (simpler `ssh -L`, but then other
# internal cluster jobs CAN reach the unauthenticated viewer). This script prints
# the exact tunnel command for whichever bind you chose. Gateway mode always
# binds 0.0.0.0 (cellxgene-gateway ignores the bind host).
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

# --- optional: stage the dataset (+ sidecar) to node-local scratch ------------
# The serve copy lives on networked group storage that reads at ~24 MB/s, so
# cellxgene's load of the 10 GB v2 object takes ~12 min. Node-local /scratch
# writes at GB/s and reads near-instantly, so a one-time sequential copy (~7 min,
# gated by the slow source read) then makes cellxgene load in seconds. Worth it
# for a long-lived / frequently-restarted service; opt in with CXG_STAGE_LOCAL=1.
STAGE_ROOT=""
stage_to_local() {
    [[ "${CXG_STAGE_LOCAL:-0}" == "1" ]] || return 0
    local base="${CXG_LOCAL_SCRATCH:-/scratch}"
    [[ -d "${base}" && -w "${base}" ]] || base="${TMPDIR:-/tmp}"
    STAGE_ROOT="${base%/}/flybase-cxg-stage-${SLURM_JOB_ID:-$$}"
    mkdir -p "${STAGE_ROOT}" || { echo "[run] WARN: cannot create ${STAGE_ROOT}; skipping staging" >&2; STAGE_ROOT=""; return 0; }
    echo "[run] staging dataset to ${STAGE_ROOT} (one-time copy; speeds up load)"
    local local_ds="${STAGE_ROOT}/$(basename "${DATASET}")"
    if cp -f "${DATASET}" "${local_ds}"; then
        DATASET="${local_ds}"
        echo "[run] dataset staged: ${DATASET}"
    else
        echo "[run] WARN: dataset copy failed; using original path" >&2
    fi
    if [[ "${CXG_UI_MODE}" == "sleek" && "${CXG_MINIMAL_RENDERER_ENABLED}" == "true" \
          && -d "${CXG_MINIMAL_DATA_DIR}" ]]; then
        local local_sidecar="${STAGE_ROOT}/minimal_umap"
        if cp -a "${CXG_MINIMAL_DATA_DIR}" "${local_sidecar}"; then
            CXG_MINIMAL_DATA_DIR="${local_sidecar}"
            echo "[run] sidecar staged: ${CXG_MINIMAL_DATA_DIR}"
        fi
    fi
}
cleanup_stage() { [[ -n "${STAGE_ROOT}" ]] && rm -rf -- "${STAGE_ROOT}"; }
stage_to_local

NODE="$(hostname -f 2>/dev/null || hostname)"
NODE_SHORT="$(hostname -s 2>/dev/null || hostname)"
# Default to the ORCD/Engaging login node; override by exporting CXG_LOGIN_HOST.
LOGIN_HINT="${CXG_LOGIN_HOST:-${SLURM_SUBMIT_HOST:-orcd-login001.mit.edu}}"

# The tunnel command depends on where the viewer binds:
#   * loopback (127.0.0.1, the secure default): the viewer is only reachable on
#     the node's own loopback, so the forward must terminate THERE — use a
#     ProxyJump that hops login -> compute and forwards to the node's localhost.
#   * 0.0.0.0 (opt-in): the port is open on the node's interface, so a plain
#     login-node forward to <node>:PORT works (but other cluster jobs can also
#     reach the unauthenticated viewer — see CXG_BIND_HOST in config/paths.sh).
if [[ "${CXG_BIND_HOST}" == "127.0.0.1" || "${CXG_BIND_HOST}" == "localhost" ]]; then
    TUNNEL_CMD="ssh -N -J ${USER}@${LOGIN_HINT} -L ${CXG_PORT}:localhost:${CXG_PORT} ${USER}@${NODE_SHORT}"
    AUTH_NOTE="viewer bound to loopback — only your SSH tunnel can reach it (true isolation)."
else
    TUNNEL_CMD="ssh -N -L ${CXG_PORT}:${NODE}:${CXG_PORT} ${USER}@${LOGIN_HINT}"
    AUTH_NOTE="viewer bound to ${CXG_BIND_HOST} — reachable by other cluster jobs too; the tunnel is convenience, not isolation."
fi

cat <<BANNER

========================================================================
  CELLxGENE viewer starting
  mode    : ${MODE}
  node    : ${NODE}
  port    : ${CXG_PORT}
  ui      : ${CXG_UI_MODE}
  bind    : ${CXG_BIND_HOST}
  dataset : ${DATASET}
  env     : ${CXG_ENV}
------------------------------------------------------------------------
  To reach it from YOUR LAPTOP, open a second terminal and run:

      ${TUNNEL_CMD}

  then browse to:   http://localhost:${CXG_PORT}
  (leave that ssh running; Ctrl-C it when done.)
  Access: ${AUTH_NOTE}
  If your site disallows ProxyJump to compute nodes, set CXG_BIND_HOST=0.0.0.0
  and resubmit to use the plain  ssh -L ${CXG_PORT}:<node>:${CXG_PORT}  form.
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
COMMON_ARGS=( --host "${CXG_BIND_HOST}" --port "${CXG_PORT}"
              --X-approximate-distribution normal
              --max-category-items 200
              "${EMBEDDING_ARGS[@]}" )
CELLXGENE_ARGS=( --X-approximate-distribution normal --max-category-items 200
                 "${EMBEDDING_ARGS[@]}" )

cleanup_children() {
    [[ -n "${PROXY_PID:-}" ]] && kill "${PROXY_PID}" 2>/dev/null || true
    [[ -n "${CXG_PID:-}" ]] && kill "${CXG_PID}" 2>/dev/null || true
    cleanup_stage
}

wait_for_origin() {
    local url="$1"
    shift
    local pids=( "$@" )
    local i
    # The full v2 object takes ~12 min to load from networked group storage
    # (~24 MB/s; HDF5 random access is slower still). Wait generously (600*2s =
    # 20 min) so the readiness banner reflects reality rather than a false fail.
    # Local-scratch staging (CXG_STAGE_LOCAL=1) cuts the load to seconds.
    for i in $(seq 1 600); do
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
    cleanup_stage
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
        --listen-host "${CXG_BIND_HOST}" \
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
    # No --embedding here ON PURPOSE: the gateway serves several variants that may
    # not all share the same embeddings, and cellxgene errors on a missing one.
    # Omitting it lets each dataset surface whichever 2-d embeddings it has (prep
    # already drops the >2-d ones), which is the robust choice across variants.
    export CELLXGENE_ARGS="--X-approximate-distribution normal --max-category-items 200"
    # cellxgene-gateway always binds 0.0.0.0 internally (gateway.py); GATEWAY_HOST
    # only affects generated URLs. So gateway mode is reachable via the same SSH
    # tunnel as single mode, but CXG_BIND_HOST cannot restrict it to loopback.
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
