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

# Regenerate JSON schemas from the Pydantic source of truth first. Prefer the
# repository environment, while still allowing CI and HPC installs to select an
# explicit interpreter.
SCHEMA_PYTHON="${FLYBASE_PYTHON:-}"
SCHEMA_ARCH=()
if [[ -z "${SCHEMA_PYTHON}" ]]; then
  if [[ "$(uname -s)" == "Darwin" ]] \
    && [[ -x "${REPO_ROOT}/.venv/bin/python" ]] \
    && /usr/bin/arch -arm64 "${REPO_ROOT}/.venv/bin/python" \
      -c 'import sys, pydantic; raise SystemExit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
    # npm may itself run under Rosetta and otherwise launches universal Python
    # as x86_64, which cannot import arm64 scientific wheels.
    SCHEMA_ARCH=(/usr/bin/arch -arm64)
    SCHEMA_PYTHON="${REPO_ROOT}/.venv/bin/python"
  fi
fi
if [[ -z "${SCHEMA_PYTHON}" ]]; then
  for candidate in "${REPO_ROOT}/.venv/bin/python" python3 python; do
    if command -v "${candidate}" >/dev/null 2>&1 \
      && "${candidate}" -c 'import sys, pydantic; raise SystemExit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
      SCHEMA_PYTHON="${candidate}"
      break
    fi
  done
fi
if [[ -z "${SCHEMA_PYTHON}" ]]; then
  echo "[gen_ts_types] Python 3.10 or newer is required." >&2
  exit 1
fi
"${SCHEMA_ARCH[@]}" "${SCHEMA_PYTHON}" "${REPO_ROOT}/scripts/gen_schemas.py"

if ! command -v npx >/dev/null 2>&1; then
  echo "[gen_ts_types] npx not found; skipping TS generation (run after 'npm install' in apps/web)." >&2
  exit 0
fi

{
  echo "// AUTO-GENERATED from schemas/*.schema.json by scripts/gen_ts_types.sh. Do not edit."
  echo ""
  for schema in "${SCHEMA_DIR}"/*.schema.json; do
    title="$("${SCHEMA_ARCH[@]}" "${SCHEMA_PYTHON}" -c \
      'import json, sys; print(json.load(open(sys.argv[1]))["title"])' "${schema}")"
    # json-schema-to-typescript emits generic helper names such as CreatedAt
    # for every schema. Namespace each generated module so those helpers cannot
    # collide when all core models are exposed through one file.
    echo "export namespace ${title}Schema {"
    npx --no-install json-schema-to-typescript "${schema}" --no-additionalProperties
    echo "}"
    echo "export type ${title} = ${title}Schema.${title};"
    echo ""
  done
} > "${OUT_FILE}"

echo "[gen_ts_types] wrote ${OUT_FILE}"
