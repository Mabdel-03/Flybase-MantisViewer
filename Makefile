# Flybase platform developer commands (Build_Plan §29).
# `conda activate` does not switch python here (~/.bashrc pins another env on
# PATH), so we invoke the API/SDK env by ABSOLUTE path. Override with `make PY=...`.
PY ?= /orcd/data/lhtsai/001/om2/mabdel03/conda_envs/flybase-api/bin/python
ALEMBIC ?= /orcd/data/lhtsai/001/om2/mabdel03/conda_envs/flybase-api/bin/alembic

.PHONY: help install sdk-test api-test test validate gen-schemas gen-types db-upgrade seed-dev

help:
	@grep -E '^[a-zA-Z_-]+:.*?#' $(MAKEFILE_LIST) | sed 's/:.*#/\t- /'

install:  # editable-install all packages into the API env
	$(PY) -m pip install -e packages/flybase_shared -e packages/flybase_pipeline_sdk \
	  -e packages/flybase_analysis_sdk -e packages/flybase_hpc -e packages/flybase_viewer \
	  -e apps/api --no-deps

test:  # run the full pytest suite
	$(PY) -m pytest -q

sdk-test:  # SDK-only tests
	$(PY) -m pytest packages -q

validate:  # contract checks (no ROSMAP leakage, presets resolve, tracked-files)
	$(PY) -m flybase_pipeline_sdk validate

gen-schemas:  # regenerate schemas/*.schema.json from the Pydantic models
	$(PY) scripts/gen_schemas.py

gen-types:  # regenerate TS types from the JSON schemas (needs npm in apps/web)
	bash scripts/gen_ts_types.sh

db-upgrade:  # apply Alembic migrations to FLYBASE_DB_URL
	cd apps/api && $(ALEMBIC) upgrade head

seed-dev:  # create schema + seed the dev user/project + example references
	$(PY) scripts/seed_local_db.py
