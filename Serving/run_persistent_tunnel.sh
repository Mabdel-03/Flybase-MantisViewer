#!/bin/bash
#SBATCH -J fly_cxg_pub
#SBATCH -N 1
#SBATCH -n 4
#SBATCH --mem=48G
#SBATCH -t 2-00:00:00
#SBATCH --requeue
#SBATCH --signal=B:USR1@120
#SBATCH --open-mode=append
#SBATCH --mail-type=FAIL
# Persistent, public cellxgene viewer = one SLURM job that supervises BOTH
# cellxgene, the optional sleek UI proxy, and cloudflared (named tunnel → public URL)
# on the SAME node, and keeps itself alive for weeks across preemption/walltime.
#
#   * preemption / node failure  -> #SBATCH --requeue restarts the same job id.
#   * walltime nearly reached     -> --signal sends USR1 ~120s before the end;
#                                    we trap it and `scontrol requeue` ourselves.
#   * either child process dies   -> the supervisor loop restarts it.
# The NAMED tunnel keeps a STABLE public hostname across every restart, so the
# GitHub Pages link never changes; the site may blink offline during a requeue.
#
# Prereqs (one-time, interactive — see Serving/SETUP_TUNNEL.md):
#   ~/bin/cloudflared, ~/.cloudflared/{cert.pem,<UUID>.json,config.yml},
#   `cloudflared tunnel route dns` done, Cloudflare Access email-PIN policy set.
#
# Submit:
#   source config/paths.sh
#   sbatch --export=ALL,REPO_ROOT="$REPO_ROOT" \
#          -p "$CXG_SERVICE_PARTITION" \
#          -o "$FLY_LOGS/fly_cxg_pub_%j.log" "1 - Platform/Serving/run_persistent_tunnel.sh"
set -uo pipefail

# --- resolve repo + config (sbatch copies the script, so honor exported REPO_ROOT)
if [[ -n "${REPO_ROOT:-}" && -f "${REPO_ROOT}/config/paths.sh" ]]; then
    :
else
    _SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    REPO_ROOT="$(cd "${_SCRIPT_DIR}/../.." && pwd)"
fi
source "${REPO_ROOT}/config/paths.sh"

mkdir -p "${FLY_LOGS}"
export HDF5_USE_FILE_LOCKING=FALSE
export PYTHONUNBUFFERED=1

CXG_BIN="${CXG_ENV}/bin/cellxgene"
PY_BIN="${CXG_ENV}/bin/python"
CFD_BIN="${CLOUDFLARED_BIN}"
DATASET="${CXG_DATASET}"
PORT="${CXG_PORT}"
ORIGIN_PORT="${CXG_PORT}"
[[ "${CXG_UI_MODE}" == "sleek" ]] && ORIGIN_PORT="${CXG_INTERNAL_PORT}"
TUNNEL="${CXG_TUNNEL_NAME}"
IFS=',' read -r -a CXG_EMBEDDING_LIST <<< "${CXG_EMBEDDINGS}"
EMBEDDING_ARGS=()
for embedding in "${CXG_EMBEDDING_LIST[@]}"; do
    embedding="${embedding//[[:space:]]/}"
    [[ -n "${embedding}" ]] && EMBEDDING_ARGS+=( --embedding "${embedding}" )
done

# --- preflight: fail loud and early if a prereq is missing ---------------------
fail() { echo "[pub] FATAL: $*" >&2; exit 1; }
[[ -n "${CXG_PUBLIC_HOSTNAME}" && "${CXG_PUBLIC_HOSTNAME}" != "CHANGEME.dpdns.org" ]] \
    || fail "CXG_PUBLIC_HOSTNAME is unset or still CHANGEME.dpdns.org (set it in config/paths.local.sh)"
[[ -x "${CXG_BIN}" ]] || fail "cellxgene not found at ${CXG_BIN} (run Serving/setup_cxg_env.sh)"
[[ -x "${PY_BIN}" ]] || fail "python not found at ${PY_BIN}"
[[ -x "${CFD_BIN}" ]] || fail "cloudflared not found at ${CFD_BIN} (see Serving/SETUP_TUNNEL.md)"
[[ -f "${DATASET}" ]] || fail "dataset not found: ${DATASET} (run Serving/prep_for_cellxgene.py)"
if [[ "${CXG_UI_MODE}" == "sleek" ]]; then
    [[ -f "${CXG_SLEEK_PROXY}" ]] || fail "sleek proxy not found: ${CXG_SLEEK_PROXY}"
    [[ -d "${CXG_UI_ASSET_DIR}" ]] || fail "sleek UI assets not found: ${CXG_UI_ASSET_DIR}"
    if [[ "${CXG_MINIMAL_RENDERER_ENABLED}" == "true" ]]; then
        [[ -f "${CXG_MINIMAL_DATA_DIR}/minimal_schema.json" ]] \
            || fail "minimal UMAP sidecar missing: ${CXG_MINIMAL_DATA_DIR}/minimal_schema.json"
    fi
fi
[[ -f "${CXG_LAUNCHER}" ]] || fail "Flybase cellxgene launcher not found: ${CXG_LAUNCHER}"
CLOUDFLARED_CONFIG="${HOME}/.cloudflared/config.yml"
[[ -f "${CLOUDFLARED_CONFIG}" ]] || fail "~/.cloudflared/config.yml missing (see Serving/SETUP_TUNNEL.md)"
grep -Fq "hostname: ${CXG_PUBLIC_HOSTNAME}" "${CLOUDFLARED_CONFIG}" \
    || fail "~/.cloudflared/config.yml does not contain hostname: ${CXG_PUBLIC_HOSTNAME}"
grep -Fq "service: http://127.0.0.1:${PORT}" "${CLOUDFLARED_CONFIG}" \
    || fail "~/.cloudflared/config.yml does not forward to http://127.0.0.1:${PORT}"
"${CFD_BIN}" tunnel info "${TUNNEL}" >/dev/null 2>&1 \
    || fail "named tunnel '${TUNNEL}' not set up / not authorized (see Serving/SETUP_TUNNEL.md)"

# --- optional: stage dataset (+ sidecar) to node-local scratch -----------------
# Most valuable for this always-on service: the v2 object loads in ~12 min from
# networked group storage (~24 MB/s); after a one-time copy to node /scratch
# (GB/s), every (re)start loads in seconds. Opt in with CXG_STAGE_LOCAL=1.
STAGE_ROOT=""
if [[ "${CXG_STAGE_LOCAL:-0}" == "1" ]]; then
    STAGE_BASE="${CXG_LOCAL_SCRATCH:-/scratch}"
    [[ -d "${STAGE_BASE}" && -w "${STAGE_BASE}" ]] || STAGE_BASE="${TMPDIR:-/tmp}"
    STAGE_ROOT="${STAGE_BASE%/}/flybase-cxg-stage-${SLURM_JOB_ID:-$$}"
    if mkdir -p "${STAGE_ROOT}" && cp -f "${DATASET}" "${STAGE_ROOT}/$(basename "${DATASET}")"; then
        DATASET="${STAGE_ROOT}/$(basename "${DATASET}")"
        echo "[pub] staged dataset to ${DATASET}"
        if [[ "${CXG_UI_MODE}" == "sleek" && "${CXG_MINIMAL_RENDERER_ENABLED}" == "true" \
              && -d "${CXG_MINIMAL_DATA_DIR}" ]] \
           && cp -a "${CXG_MINIMAL_DATA_DIR}" "${STAGE_ROOT}/minimal_umap"; then
            CXG_MINIMAL_DATA_DIR="${STAGE_ROOT}/minimal_umap"
            echo "[pub] staged sidecar to ${CXG_MINIMAL_DATA_DIR}"
        fi
    else
        echo "[pub] WARN: staging failed; using original dataset path" >&2
        STAGE_ROOT=""
    fi
fi
# Remove the staged copy when the job exits (SLURM also clears node scratch at
# allocation end; this is belt-and-suspenders for interactive runs).
trap '[[ -n "${STAGE_ROOT}" ]] && rm -rf -- "${STAGE_ROOT}"' EXIT

echo "[pub] ========================================================"
echo "[pub] start $(date)  node=$(hostname)  restart_count=${SLURM_RESTART_COUNT:-0}"
echo "[pub] dataset=${DATASET}"
echo "[pub] ui=${CXG_UI_MODE}  origin_port=${ORIGIN_PORT}  public_port=${PORT}"
echo "[pub] tunnel=${TUNNEL}  public=https://${CXG_PUBLIC_HOSTNAME}"
echo "[pub] ========================================================"

# --- walltime handler: requeue THIS job id (no duplicate job) ------------------
# SUP_PID is set after the supervisor is backgrounded (below). On USR1 we ask
# SLURM to requeue the same job id, then tear the supervisor down so cellxgene +
# cloudflared aren't briefly orphaned before SLURM recycles the slot.
SUP_PID=""
requeue_me() {
    echo "[pub] $(date) USR1 received (walltime near) → scontrol requeue ${SLURM_JOB_ID}"
    scontrol requeue "${SLURM_JOB_ID}" || echo "[pub] WARN: requeue failed"
    [[ -n "${SUP_PID}" ]] && kill -TERM "${SUP_PID}" 2>/dev/null
}
trap requeue_me USR1

# --- supervisor: keep cellxgene + cloudflared alive on this node ---------------
supervisor() {
    CXG_PID=""; PROXY_PID=""; CFD_PID=""
    start_cxg() {
        echo "[pub] $(date) launching cellxgene on 127.0.0.1:${ORIGIN_PORT}"
        "${PY_BIN}" "${CXG_LAUNCHER}" launch "${DATASET}" \
            --host 127.0.0.1 --port "${ORIGIN_PORT}" \
            --title "FCA/AFCA whole body - v2" \
            --X-approximate-distribution normal \
            --max-category-items 200 \
            "${EMBEDDING_ARGS[@]}" &
        CXG_PID=$!
    }
    start_proxy() {
        if [[ "${CXG_UI_MODE}" != "sleek" ]]; then
            return 0
        fi
        echo "[pub] $(date) launching sleek proxy on 127.0.0.1:${PORT}"
        "${PY_BIN}" "${CXG_SLEEK_PROXY}" \
            --listen-host 127.0.0.1 \
            --listen-port "${PORT}" \
            --upstream "http://127.0.0.1:${ORIGIN_PORT}" \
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
    }
    start_cfd() {
        echo "[pub] $(date) launching cloudflared tunnel '${TUNNEL}'"
        "${CFD_BIN}" tunnel --no-autoupdate --protocol http2 --edge-ip-version 4 run "${TUNNEL}" &
        CFD_PID=$!
    }
    wait_origin() {
        # cellxgene must answer locally BEFORE the tunnel forwards traffic to it.
        # The v2 object loads in ~12 min from networked storage, so wait 20 min
        # (set CXG_STAGE_LOCAL=1 to stage to node scratch and cut this to seconds).
        local i
        for i in $(seq 1 600); do   # up to 600*2s = 20 min for the matrix to load
            kill -0 "${CXG_PID}" 2>/dev/null || return 1
            if [[ "${CXG_UI_MODE}" == "sleek" ]]; then
                kill -0 "${PROXY_PID}" 2>/dev/null || return 1
            fi
            curl -sf "http://127.0.0.1:${PORT}/api/v0.2/config" >/dev/null 2>&1 && return 0
            sleep 2
        done
        return 1
    }
    cleanup() {
        echo "[pub] $(date) cleanup: stopping children"
        [[ -n "${CFD_PID}" ]] && kill "${CFD_PID}" 2>/dev/null
        [[ -n "${PROXY_PID}" ]] && kill "${PROXY_PID}" 2>/dev/null
        [[ -n "${CXG_PID}" ]] && kill "${CXG_PID}" 2>/dev/null
        exit 0
    }
    trap cleanup TERM INT

    start_cxg
    start_proxy
    if wait_origin; then
        echo "[pub] $(date) viewer is serving locally; starting tunnel"
        start_cfd
    else
        echo "[pub] WARN: viewer did not come up in time; starting tunnel anyway (will retry)"
        start_cfd
    fi

    # health loop: restart whichever child died
    while true; do
        if ! kill -0 "${CXG_PID}" 2>/dev/null; then
            echo "[pub] $(date) cellxgene died → restart"
            sleep 5; start_cxg; wait_origin || echo "[pub] WARN: cellxgene slow to recover"
        fi
        if [[ "${CXG_UI_MODE}" == "sleek" ]] && ! kill -0 "${PROXY_PID}" 2>/dev/null; then
            echo "[pub] $(date) sleek proxy died → restart"
            sleep 5; start_proxy; wait_origin || echo "[pub] WARN: sleek proxy slow to recover"
        fi
        if ! kill -0 "${CFD_PID}" 2>/dev/null; then
            echo "[pub] $(date) cloudflared died → restart"
            sleep 5; start_cfd
        fi
        sleep 10
    done
}

# Background the supervisor and `wait` so the USR1 trap is delivered promptly
# (a foreground blocking call would defer the signal until it returns).
supervisor &
SUP_PID=$!
wait "${SUP_PID}"
