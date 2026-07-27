# Modular processing

Flybase processing separates *how much control the user wants* from the scientific pipeline itself. Automatic, guided, and manual experiences compile the same immutable `ProcessingPlan`, execute the same typed stage contracts, and preserve the same diagnostics and provenance.

## Experience modes

- **Automatic** compiles a recommended plan and runs without approval pauses. Versioned rules select sweep candidates; catalog defaults are the low-confidence fallback.
- **Guided** starts with a complete editable plan and pauses after each enabled scientific section.
- **Manual** starts with input validation and final registration only. Users add scientific sections from the catalog and choose whether each one pauses.

Plans are editable only while `draft`. Updates require the current revision, finalization validates dependencies and sweep bounds, and submitted plans are immutable.

## Catalog and extension model

`flybase_pipeline_sdk.catalog` is the source of truth for section ordering, applicability, methods, safe dropdown values, sweepability, expected diagnostics, resource profiles, runners, validators, collectors, and recommendation rules. The API augments batch and annotation dropdowns with safe metadata columns detected during inspection; the React plan editor renders this contract generically.

To add a method, register its method ID, stage names, safe parameter options, availability tool ID, diagnostics, and runner contract in the catalog; implement the stage or external wrapper; add its output validator/collector; and cover the command and diagnostic contract in tests. Canonical order and dependencies are enforced server-side, so no new form or orchestration branch is required for an in-process method.

Sweeps are bounded Cartesian grids with at most 12 candidates per section. Each candidate receives an isolated checkpoint, metrics, plots, manifest, and log. `DeterministicRuleSelector` records a transparent score breakdown and confidence. The `ParameterSelector` protocol is the stable hook for a future model-backed selector.

## Execution and evidence

The API persists task runs, sweep candidates, decisions, and artifacts. The reconciler resumes modular jobs after a restart, skips successful immutable checkpoints, and pauses by setting `waiting_for_decision`. Resolving a decision promotes one candidate checkpoint and restarts reconciliation. Preempted or node-failed attempts are retried twice; successful checkpoints are never re-executed.

Diagnostic bundles include QC distributions and threshold plots, doublet scores, HVG/PCA figures, batch-mixing comparisons, UMAP resolution grids, cluster stability, annotation confidence/marker evidence, and final cell-retention/output-contract summaries. PNG/PDF previews and JSON/CSV metrics remain attached to the processing job for user review and agent debugging.

## External tools

Configure absolute deployment-owned executables:

```bash
export FLYBASE_CELLRANGER_BIN=/absolute/path/to/cellranger
export FLYBASE_CELLBENDER_BIN=/absolute/path/to/cellbender
export FLYBASE_PROC_PYTHON=/absolute/path/to/flybase-processing/bin/python
export FLYBASE_RSCRIPT_BIN=/absolute/path/to/Rscript
```

The capability endpoint reports missing binaries before planning. Cell Ranger commands accept only catalog-backed GEX options and explicit compatible references, execute per detected sample/GEM-well prefix, and reject Flex, multiome/ATAC, and VDJ inputs in this release. CellBender commands consume raw matrices and preserve reports, metrics, corrected matrices, and reusable training checkpoints when only FPR changes. Environment specifications live under `envs/processing`, `envs/cellbender`, and `envs/doublets`; deployment examples live in `configs/processing_tools.example.yaml`.

`FLYBASE_RECOMMENDATION_MIN_CONFIDENCE` controls the deterministic-rule confidence floor (default `0.05`). Automatic mode selects the catalog default below that floor. Candidate matrices that were not selected are marked with the `candidate_checkpoint` retention class; this release records retention intent and does not delete them.

## API

- `GET /api/processing/catalog?input_kind=…&upload_id=…` (or `plan_id=…`)
- `POST /api/processing/plans`
- `PATCH /api/processing/plans/{id}`
- `POST /api/processing/plans/{id}/validate`
- `POST /api/processing/plans/{id}/finalize`
- `POST /api/processing/jobs`
- `GET /api/processing/jobs/{id}/{events,tasks,artifacts,decisions}`
- `POST /api/processing/jobs/{id}/decisions/{decision_id}`
- `GET /api/artifacts/{id}/{preview,download}`

All endpoints use the project identity headers, return generated schema-backed plan/job records, and reject cross-project plans, decisions, and artifacts.

## Troubleshooting

- A framework marked **unavailable** has no valid absolute deployment executable. Set the corresponding environment variable and restart the API so capability preflight can report its version.
- A FASTQ plan blocked on its reference requires an active registry entry with `cellranger_compatible: true` and `path_on_hpc` pointing to the matching transcriptome.
- A draft that cannot finalize should be checked with `POST /api/processing/plans/{id}/validate`; the response names missing dependencies, invalid catalog values, and sweep counts above 12.
- A run at **Waiting for decision** is healthy: inspect its artifacts, then approve the section, choose a candidate, or use the Flybase recommendation.
- For a failed task, download its section log and JSON metrics. Restart recovery retains successful checkpoints and creates a new attempt only for interrupted work.

## Screens

![Experience mode](screenshots/processing/01-experience-mode.png)
![Upload inspection](screenshots/processing/02-upload-inspection.png)
![Automatic plan](screenshots/processing/03-automatic-plan.png)
![Guided plan builder](screenshots/processing/04-guided-plan-builder.png)
![Manual plan builder](screenshots/processing/05-manual-plan-builder.png)
![Sweep configuration](screenshots/processing/06-sweep-configuration.png)
![Section approval](screenshots/processing/07-section-approval.png)
![Sweep review](screenshots/processing/08-sweep-review.png)
![Run monitor](screenshots/processing/09-run-monitor.png)
![Results](screenshots/processing/10-processing-results.png)

Regenerate the processing gallery with `npm run screenshots:processing` from `apps/web`.
