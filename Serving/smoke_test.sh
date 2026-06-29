#!/bin/bash
#SBATCH -J fly_cxg_smoke
#SBATCH -t 00:30:00
#SBATCH -n 4
#SBATCH --mem=48G
#SBATCH -p mit_normal
# One-shot verification that cellxgene can LOAD the prepped v2 h5ad and serve
# HTTP through the selected UI mode. Launches the viewer, polls its API until
# ready (or the process dies), reports a verdict, then shuts it down.
#
# NOTE on partition/walltime: the full v2 object takes ~12 min to load from
# networked group storage, which does NOT fit mit_quicktest's 15-min cap (load +
# probes would be cut off → false TIMEOUT). So this runs on mit_normal with a
# 30-min walltime. To smoke-test quickly, stage to node scratch first
# (CXG_STAGE_LOCAL=1, then point CXG_DATASET at the staged copy) or test a small
# downsampled .h5ad:  sbatch "1 - Platform/Serving/smoke_test.sh" /path/to/small.h5ad
# Submit:  sbatch "1 - Platform/Serving/smoke_test.sh"
set -uo pipefail

if [[ -n "${REPO_ROOT:-}" && -f "${REPO_ROOT}/config/paths.sh" ]]; then
    :
else
    _SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    REPO_ROOT="$(cd "${_SCRIPT_DIR}/../.." && pwd)"
fi
source "${REPO_ROOT}/config/paths.sh"

# Dataset to test: first positional arg, else $CXG_DATASET.
DATASET="${1:-${CXG_DATASET}}"
PORT="${CXG_PORT}"
ORIGIN_PORT="${CXG_PORT}"
[[ "${CXG_UI_MODE}" == "sleek" ]] && ORIGIN_PORT="${CXG_INTERNAL_PORT}"
export HDF5_USE_FILE_LOCKING=FALSE
export PYTHONUNBUFFERED=1

set +u
source "${CONDA_INIT_SCRIPT}"
conda activate "${CXG_ENV}"
set -u
CXG_BIN="${CXG_ENV}/bin/cellxgene"
PY_BIN="${CXG_ENV}/bin/python"

echo "[smoke] node=$(hostname)  dataset=${DATASET}  ui=${CXG_UI_MODE}  port=${PORT}  origin_port=${ORIGIN_PORT}"
echo "[smoke] free mem before load:"; free -g | sed 's/^/[smoke]   /'

IFS=',' read -r -a CXG_EMBEDDING_LIST <<< "${CXG_EMBEDDINGS}"
EMBEDDING_ARGS=()
for embedding in "${CXG_EMBEDDING_LIST[@]}"; do
    embedding="${embedding//[[:space:]]/}"
    [[ -n "${embedding}" ]] && EMBEDDING_ARGS+=( --embedding "${embedding}" )
done

LOG="$(mktemp)"
PROXY_LOG="$(mktemp)"
CXG_PID=""
PROXY_PID=""

cleanup() {
    [[ -n "${PROXY_PID}" ]] && kill "${PROXY_PID}" 2>/dev/null || true
    [[ -n "${CXG_PID}" ]] && kill "${CXG_PID}" 2>/dev/null || true
    [[ -n "${CXG_PID}" ]] && wait "${CXG_PID}" 2>/dev/null || true
    [[ -n "${PROXY_PID}" ]] && wait "${PROXY_PID}" 2>/dev/null || true
    rm -f "${LOG}" "${PROXY_LOG}"
}
trap cleanup EXIT

# launch in background; capture output
"${PY_BIN}" "${CXG_LAUNCHER}" launch "${DATASET}" \
    --host 127.0.0.1 --port "${ORIGIN_PORT}" \
    --title "FCA/AFCA whole body - v2 (smoke)" \
    --X-approximate-distribution normal \
    --max-category-items 200 \
    "${EMBEDDING_ARGS[@]}" >"${LOG}" 2>&1 &
CXG_PID=$!
echo "[smoke] launched cellxgene pid=${CXG_PID}; waiting for it to come up..."

if [[ "${CXG_UI_MODE}" == "sleek" ]]; then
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
        --minimal-default-embedding "${CXG_MINIMAL_DEFAULT_EMBEDDING}" >"${PROXY_LOG}" 2>&1 &
    PROXY_PID=$!
    echo "[smoke] launched sleek proxy pid=${PROXY_PID}"
fi

VERDICT="TIMEOUT"
# The full v2 object loads in ~12 min from networked storage; wait well past that
# (240*4s = 16 min) so we don't false-TIMEOUT mid-load. Fits the 30-min walltime
# with room for the endpoint probes below. (Staging to node scratch makes the
# load near-instant — see the header note.)
for i in $(seq 1 240); do        # up to ~240 * 4s = ~16 min for the matrix to load
    if ! kill -0 "${CXG_PID}" 2>/dev/null; then
        VERDICT="PROCESS_DIED"; break
    fi
    if [[ -n "${PROXY_PID}" ]] && ! kill -0 "${PROXY_PID}" 2>/dev/null; then
        VERDICT="PROXY_DIED"; break
    fi
    # cellxgene serves the SPA at / and a JSON config under /api; hit the config.
    CODE="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PORT}/api/v0.2/config" 2>/dev/null || true)"
    if [[ "${CODE}" == "200" ]]; then VERDICT="SERVING"; break; fi
    sleep 4
done

echo "[smoke] ===== cellxgene log ====="
sed 's/^/[smoke]   /' "${LOG}"
if [[ "${CXG_UI_MODE}" == "sleek" ]]; then
    echo "[smoke] ===== sleek proxy log ====="
    sed 's/^/[smoke]   /' "${PROXY_LOG}"
fi
echo "[smoke] =========================="
echo "[smoke] peak mem during load:"; free -g | sed 's/^/[smoke]   /'

if [[ "${VERDICT}" == "SERVING" ]]; then
    echo "[smoke] probing data endpoints..."
    CONFIG_JSON="$(curl -s "http://127.0.0.1:${PORT}/api/v0.2/config" 2>/dev/null || true)"
    if CONFIG_CHECK="$(printf '%s' "${CONFIG_JSON}" | "${PY_BIN}" -c '
import json
import sys

default_layout = sys.argv[1]
expected = default_layout[2:] if default_layout.startswith("X_") else default_layout
try:
    config = json.load(sys.stdin)
except json.JSONDecodeError as exc:
    print(f"invalid config JSON: {exc}")
    sys.exit(1)

params = config.get("config", {}).get("parameters", {})
layout = params.get("layout") or []
if not layout:
    print("config has no layout list")
    sys.exit(1)
if layout[0] != expected:
    print(f"first layout is {layout[0]!r}, expected {expected!r}")
    sys.exit(1)
print("layout order starts with: " + layout[0])
' "${CXG_DEFAULT_LAYOUT}")"; then
        echo "[smoke]   ${CONFIG_CHECK}"
    else
        echo "[smoke]   ${CONFIG_CHECK}"
        VERDICT="DEGRADED(config_layout)"
    fi
    SCHEMA_CODE="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PORT}/api/v0.2/schema" 2>/dev/null || true)"
    echo "[smoke]   /api/v0.2/schema -> HTTP ${SCHEMA_CODE}"
    SCHEMA_JSON="$(curl -s "http://127.0.0.1:${PORT}/api/v0.2/schema" 2>/dev/null || true)"
    if [[ "${SCHEMA_CODE}" != "200" ]]; then
        VERDICT="DEGRADED(schema=${SCHEMA_CODE})"
    else
        if SCHEMA_CHECK="$(printf '%s' "${SCHEMA_JSON}" | "${PY_BIN}" -c '
import json
import sys

default_color = sys.argv[1]
try:
    schema = json.load(sys.stdin)
except json.JSONDecodeError as exc:
    print(f"invalid schema JSON: {exc}")
    sys.exit(1)

def contains_field(obj, field):
    if isinstance(obj, dict):
        return any(key == field or contains_field(value, field)
                   for key, value in obj.items())
    if isinstance(obj, list):
        return any(contains_field(value, field) for value in obj)
    return obj == field

required = ["cell_type_v2"]
if default_color not in required:
    required.append(default_color)
missing = [field for field in required if not contains_field(schema, field)]
if missing:
    print("missing required schema fields: " + ", ".join(missing))
    sys.exit(1)
print("required schema fields present: " + ", ".join(required))
' "${CXG_DEFAULT_COLOR}")"; then
            echo "[smoke]   ${SCHEMA_CHECK}"
        else
            echo "[smoke]   ${SCHEMA_CHECK}"
            VERDICT="DEGRADED(schema_fields)"
        fi
    fi
    # The UI hits /colors and /annotations/obs on load — probe them too. A bad
    # uns palette (obs col missing or non-categorical) 500s /colors and shows
    # "error loading cellxgene" in the browser even though /config served fine.
    for ep in "colors" "annotations/obs"; do
        CODE="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PORT}/api/v0.2/${ep}" 2>/dev/null || true)"
        echo "[smoke]   /api/v0.2/${ep} -> HTTP ${CODE}"
        if [[ "${CODE}" != "200" ]]; then
            echo "[smoke]   WARNING: /${ep} did not return 200 — the UI will fail to load."
            VERDICT="DEGRADED(${ep}=${CODE})"
        fi
    done
    if [[ "${CXG_UI_MODE}" == "sleek" ]]; then
        if [[ "${CXG_MINIMAL_RENDERER_ENABLED}" == "true" ]]; then
            SIDECAR_SCHEMA_CODE="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PORT}/flybase-ui/data/minimal_schema.json" 2>/dev/null || true)"
            echo "[smoke]   /flybase-ui/data/minimal_schema.json -> HTTP ${SIDECAR_SCHEMA_CODE}"
            if [[ "${SIDECAR_SCHEMA_CODE}" != "200" ]]; then
                VERDICT="DEGRADED(minimal_schema=${SIDECAR_SCHEMA_CODE})"
            else
                SIDECAR_JSON="$(curl -s "http://127.0.0.1:${PORT}/flybase-ui/data/minimal_schema.json" 2>/dev/null || true)"
                if SIDECAR_CHECK="$(printf '%s' "${SIDECAR_JSON}" | "${PY_BIN}" -c '
import json
import sys

try:
    schema = json.load(sys.stdin)
except json.JSONDecodeError as exc:
    print(f"invalid minimal schema JSON: {exc}")
    sys.exit(1)

embedding = schema.get("defaultEmbedding", "umap")
embedding_file = schema.get("embeddings", {}).get(embedding, {}).get("file")
fields = schema.get("fields", {})
default_color = schema.get("defaultColor")
if not embedding_file:
    print("minimal schema has no default embedding file")
    sys.exit(1)
if default_color not in fields:
    print(f"minimal schema missing default color field: {default_color}")
    sys.exit(1)
first_code = fields[default_color].get("codeFile")
if not first_code:
    print(f"minimal schema missing code file for {default_color}")
    sys.exit(1)
print(embedding_file + "\t" + first_code)
')"; then
                    EMB_FILE="${SIDECAR_CHECK%%$'\t'*}"
                    CODE_FILE="${SIDECAR_CHECK#*$'\t'}"
                    for asset in "${EMB_FILE}" "${CODE_FILE}"; do
                        CODE="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PORT}/flybase-ui/data/${asset}" 2>/dev/null || true)"
                        echo "[smoke]   /flybase-ui/data/${asset} -> HTTP ${CODE}"
                        if [[ "${CODE}" != "200" ]]; then
                            VERDICT="DEGRADED(minimal_asset=${CODE})"
                        fi
                    done
                else
                    echo "[smoke]   ${SIDECAR_CHECK}"
                    VERDICT="DEGRADED(minimal_schema_fields)"
                fi
            fi
        fi
        ROOT_HTML="$(curl -s "http://127.0.0.1:${PORT}/" 2>/dev/null || true)"
        if printf '%s' "${ROOT_HTML}" | grep -q '/flybase-ui/flybase_theme.css' \
           && printf '%s' "${ROOT_HTML}" | grep -q '/flybase-ui/flybase_theme.js'; then
            echo "[smoke]   sleek UI assets injected into /: YES"
        else
            echo "[smoke]   sleek UI assets injected into /: NO"
            VERDICT="DEGRADED(ui_injection)"
        fi
    fi
fi

echo ""
echo "[smoke] ============================================"
echo "[smoke] VERDICT: ${VERDICT}"
echo "[smoke] ============================================"
[[ "${VERDICT}" == "SERVING" ]] && exit 0 || exit 1
