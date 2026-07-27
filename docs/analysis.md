# Analysis workspace

The Analysis tab adds a guided, reproducible donor-level analysis system to the
Flybase platform. It is available at `/analysis`; completed and active runs use
`/analysis/runs/:runId`.

## How the pieces fit

```text
Processed H5AD + optional donor CSV/TSV
                │
                ▼
 Fast header/obs profile ──► guided React wizard ──► scientific preflight
                                                        │
                                                        ▼
                                immutable run + append-only events (SQLModel)
                                                        │
                                      local subprocess or Slurm job array
                                                        │
                                                        ▼
             isolated DEG / sccomp / TF / SCENIC worker environments
                                                        │
                                                        ▼
       normalized results + plots + caches + checksummed provenance manifest
                                                        │
                                                        ▼
                         results dashboard + authorized artifact downloads
```

- `packages/flybase_analysis_sdk` is the analysis SDK. Its plugin registry owns
  compatibility, defaults, stages, resource requirements, normalized results,
  and cache behavior. `models.py` is the non-executable structured run contract;
  `modeling.py` safely compiles terms and interactions; `preflight.py` applies the
  same design rules before submission; `worker.py` contains compute-node code.
- `apps/api/flybase_api/services/analysis_service.py` persists immutable runs,
  submits local or Slurm workers, polls `sacct` after API restarts, retries only
  preemption/node failures (twice), registers caches/artifacts, and handles
  cancellation. The API process reads H5AD headers and selected `.obs` fields via
  HDF5, but does not import `anndata` or load expression matrices.
- `apps/web/src/routes/AnalysisRoute.tsx` is the progressive Dataset → Analysis →
  Configure → Review flow. `AnalysisRunRoute.tsx` is the monitor/results screen.
  Fields are source-qualified (`obs:condition`, `metadata:condition`) so attached
  tables cannot silently replace H5AD columns.
- `envs/analysis` contains independent DEG, sccomp, TF, and SCENIC environment
  definitions. `configs/slurm_profiles.yaml` keeps scheduler choices outside the
  scientific specification.

The statistical staging was audited against
`Environmental-And-Social-Epigenetics/ROSMAP-SingleNucleusRNAseq`, commit
`0fe39f781aeb3b72a2acd20c9b523759d6f141c5`, under `Analysis/ACE`. That commit is
recorded in every manifest. ROSMAP field names, cohort paths, fixed sex splits,
and human-only assumptions are deliberately not copied.

## Analysis methods

| Analysis | Unit of inference | Production engine | Reusable work |
|---|---|---|---|
| Differential Expression | donor × cell type × stratum | raw-count pseudobulk + DESeq2 | pseudobulk matrices |
| Cell Type Proportion | donor composition | `sccomp_estimate → sccomp_remove_outliers → sccomp_test` | donor count table |
| Transcription Factor Activity | donor × cell type × stratum | CPM/log pseudobulk + decoupler MLM + structured association | TF activity matrices |
| Regulon | donor × cell type × stratum | GRNBoost2 → cisTarget → AUCell; micropools are aggregated back to donor | regulons and micropool AUCell matrices |

The default model uses complete cases, BH FDR 0.05 within a contrast, all eligible
cell types, and z-scored continuous covariates. The UI supports categorical
references/contrasts, covariates, sample filters, one stratification field,
interactions, transformations, cell-type subsets, and method options without
accepting formulas, Python, R, or shell text.

Preflight blocks non-integer count sources, missing or non-invariant sample
metadata, failed joins, absent cell-type/stratum tasks, insufficient biological
replicates, invalid contrasts, non-finite transformations, rank-deficient model
matrices, missing resources, and organism/gene-namespace mismatches. Warnings
such as complete-case exclusions and low power remain visible on Review.

## Analysis-ready H5AD contract

- `.obs` must contain a nonempty sample/donor key and a cell-type key.
- Count-dependent methods require an integer-like `layers["counts"]` or a
  deliberately selected integer-like `X`. Normalized `X` remains viewable but is
  not silently treated as counts.
- Outcomes, covariates, filters, and strata sourced from `.obs` must be invariant
  within sample. Donor CSV/TSV keys must be unique and nonempty; joins are string
  based and report matched/unmatched samples.
- Registration records dimensions, count-layer profiles, observation-field
  types/missingness/cardinality, candidate keys, gene-ID examples/namespace, and
  a versioned H5AD fingerprint. Incompatible datasets remain available to the
  viewer, with concise disabled-analysis reasons.

## Engaging installation

Create the four environments once on a login node. Install the two lightweight
in-repo packages into each environment after creation (shown for DEG; repeat for
the other three prefixes):

```bash
conda env create -p /path/to/envs/flybase-analysis-deg \
  -f envs/analysis/deg/environment.yml
/path/to/envs/flybase-analysis-deg/bin/python -m pip install \
  -e packages/flybase_shared -e packages/flybase_analysis_sdk --no-deps

# sccomp v1.7.12 is pinned separately during environment construction, never in a job.
/path/to/envs/flybase-analysis-sccomp/bin/Rscript \
  envs/analysis/sccomp/install_sccomp.R
```

Configure the API process:

```bash
export FLYBASE_ANALYSIS_EXECUTION=slurm
export FLYBASE_ANALYSIS_DEG_PYTHON=/path/to/envs/flybase-analysis-deg/bin/python
export FLYBASE_ANALYSIS_PROPORTION_PYTHON=/path/to/envs/flybase-analysis-sccomp/bin/python
export FLYBASE_ANALYSIS_TF_PYTHON=/path/to/envs/flybase-analysis-tf/bin/python
export FLYBASE_ANALYSIS_REGULON_PYTHON=/path/to/envs/flybase-analysis-scenic/bin/python
export FLYBASE_ANALYSIS_ARRAY_CONCURRENCY=4
export FLYBASE_ANALYSIS_POLL_SECONDS=10

make db-upgrade
cd apps/web && npm ci && npm run build && cd ../..
uvicorn flybase_api.main:app --host 127.0.0.1 --port 8000
```

The API and built SPA share one loopback port. From a local machine:

```bash
ssh -N -L 8000:127.0.0.1:8000 USER@ENGAGING_LOGIN
```

Then open `http://127.0.0.1:8000/analysis`. Keep the service loopback-bound; the
SSH tunnel is the access boundary unless a separate authenticated proxy is used.

For local development, omit `FLYBASE_ANALYSIS_EXECUTION` (the default is a local
subprocess) and set `FLYBASE_ANALYSIS_SYNC=1` for deterministic smoke runs.

## Offline regulatory resources

Jobs never download networks or motif databases. Start with
[`configs/analysis_resources.example.yaml`](../configs/analysis_resources.example.yaml),
install the files at administrator-controlled HPC paths, replace expected SHA-256
values, and run:

```bash
python scripts/register_analysis_resources.py /secure/path/analysis_resources.yaml
```

TF networks use `source,target,weight` columns. Drosophila orthology-translated
networks are explicitly labeled exploratory; project-specific networks use the
same contract. A cisTarget manifest points to ranking Feather files, a TF list,
and motif annotations. Registration verifies every file and stores checksums;
compute jobs receive the recorded profile and never access the network.

## API

- `GET /api/analysis/capabilities`
- `GET /api/datasets/{id}/analysis-profile`
- `GET|POST /api/datasets/{id}/metadata`
- `GET|POST /api/analysis/resources`
- `GET /api/analysis/caches?dataset_id={id}`
- `POST /api/analysis/preflight`
- `GET|POST /api/analysis/runs`
- `GET /api/analysis/runs/{id}` and `/events`
- `POST /api/analysis/runs/{id}/cancel` and `/rerun`
- `GET /api/analysis/runs/{id}/results/{view}`
- `GET /api/analysis/runs/{id}/artifacts`
- `GET /api/artifacts/{id}/download`

Artifact and metadata list responses omit filesystem paths. Downloads are
project-authorized by artifact ID. Every completed run records the canonical
specification, H5AD fingerprint and dimensions, resource versions/checksums and
gene namespace, engine/package versions, scheduler context, normalized CSV and
Parquet results, PNG/SVG/PDF plots, model specification, logs, and manifest.

## Verification and screenshots

```bash
# Python unit/API/smoke suite
FLYBASE_DATA_ROOT="$(mktemp -d)" .venv/bin/pytest -q

# Generated contracts, frontend build, browser flow, and stable captures
cd apps/web
npm run gen:types
npm run typecheck
npm run build
npm run test:e2e
```

The smoke suite uses synthetic data with known DEG, composition, TF-activity, and
regulon directions. Playwright intercepts only the API seam to make UI captures
stable and exercises the real React routes and controls.

### Screenshot gallery

- [Analysis chooser](screenshots/analysis-chooser.png)
- [Model builder](screenshots/analysis-model-builder.png)
- [Run monitor](screenshots/analysis-run-monitor.png)
- [Differential-expression results](screenshots/analysis-results-deg.png)
- [Cell-type-proportion results](screenshots/analysis-results-cell_type_proportion.png)
- [TF-activity results](screenshots/analysis-results-tf_activity.png)
- [Regulon results](screenshots/analysis-results-regulon.png)
