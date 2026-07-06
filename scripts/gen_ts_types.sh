#!/usr/bin/env bash
# Generate apps/web/src/lib/generated/models.ts from schemas/*.schema.json.
# The JSON schemas are generated from the Pydantic models (scripts/gen_schemas.py),
# so backend and frontend types cannot drift. CI runs this and fails on any diff.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCHEMA_DIR="${REPO_ROOT}/schemas"
OUT_DIR="${REPO_ROOT}/apps/web/src/lib/generated"
OUT_FILE="${OUT_DIR}/models.ts"

mkdir -p "${OUT_DIR}"

# Regenerate JSON schemas from the Pydantic source of truth first.
python "${REPO_ROOT}/scripts/gen_schemas.py"

if ! command -v npx >/dev/null 2>&1; then
  echo "[gen_ts_types] npx not found; skipping TS generation (run after 'npm install' in apps/web)." >&2
  exit 0
fi

{
  echo "// AUTO-GENERATED from schemas/*.schema.json by scripts/gen_ts_types.sh. Do not edit."
  echo ""
  for schema in "${SCHEMA_DIR}"/*.schema.json; do
    npx --yes json-schema-to-typescript "${schema}" --no-additionalProperties
  done
} > "${OUT_FILE}"

echo "[gen_ts_types] wrote ${OUT_FILE}"
