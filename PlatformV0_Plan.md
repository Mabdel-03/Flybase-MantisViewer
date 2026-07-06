# Build Plan — Flybase Interactive Processing + Visualization Platform

**Status:** Comprehensive build specification for coding agents  
**Date:** 2026-07-06  
**Primary audience:** Codex-style coding harnesses, repository maintainers, and future agentic workflow builders  
**Target repository:** `Mabdel-03/Flybase-MantisViewer` rebuild  
**Related legacy/reference pipeline:** `Environmental-And-Social-Epigenetics/ROSMAP-SingleNucleusRNAseq`

---

## 0. Executive instruction for coding agents

Read this file before making code changes. The goal is to rebuild the current viewer repo into a two-part platform:

1. **Visualization** — a registry-driven, self-hosted CELLxGENE/Flybase viewer for annotated single-cell/single-nucleus datasets.
2. **Processing** — a dataset-agnostic upload, planning, HPC execution, artifact, annotation, and viewer-registration system.

The important correction is that the existing ROSMAP pipeline was written for **human ROSMAP single-nucleus RNA-seq**. For the new product, that code is a **reference implementation and legacy preset**, not the default biological assumption. The platform must process arbitrary single-cell or single-nucleus datasets: human, mouse, Drosophila, or another organism, provided that the user or admin supplies a compatible reference, gene metadata mapping, and marker gene schema.

The long-term product vision is a single workspace where the left side shows UMAP/embedding visualizations and the right side is a natural-language assistant. The MVP must keep visualization and processing separate, but all backend actions must be designed so the future chatbot can call them safely.

---

## 1. Non-negotiable principles

### 1.1 Dataset-agnostic design

Do not bake in ROSMAP, human brain, Mohammadi PFC markers, human gene symbols, Tsai, DeJager, or `derived_batch` as defaults. They may exist as named presets and regression fixtures only.

Every processing run must declare:

- organism/species;
- assay type: `single_cell_rna`, `single_nucleus_rna`, or future types;
- input type: FASTQ, Cell Ranger H5, CellBender H5, counts H5AD, processed H5AD;
- reference genome/transcriptome;
- gene identifier namespace: symbol, Ensembl, FBgn, Entrez, custom;
- marker gene file and marker gene namespace;
- sample/batch/donor/condition metadata mapping;
- requested processing stages.

### 1.2 Plan before execution

No long-running job should start without a persisted `ProcessingPlan`. The plan must be inspectable by the UI and future chatbot. Users should see what the system thinks the input is, what stages it will run, why stages are skipped, what reference is used, what parameters are automatic, and which checkpoints might require review.

### 1.3 No arbitrary shell from UI or chatbot

The frontend and future chatbot must call typed backend actions. They must never construct or execute arbitrary shell commands. Shell execution belongs only inside stage wrappers and Slurm templates maintained by the backend.

### 1.4 Immutable uploads and reproducible runs

Uploaded files are immutable. Pipeline stages write to run-specific working directories. Final outputs must include machine-readable provenance: software versions, references, parameters, Slurm job IDs, checksums, and user decisions.

### 1.5 Viewer datasets are registry-controlled

The Visualization tab must list datasets from the platform registry, not by scanning every `.h5ad` file under `serve/`. The current gateway mode can be kept for developer/debug use, but production product selection must be registry-driven to avoid stale or private datasets appearing unexpectedly.

### 1.6 Species/reference separation

The processing SDK must not infer a reference solely from gene names. Reference selection must be explicit or controlled by an admin-configured reference registry. Gene symbols are ambiguous across species and across annotation versions.

### 1.7 Preserve existing working components

The current viewer repo already contains a working CELLxGENE/WebGL serving stack. Reuse it or wrap it. Do not delete it unless replacing it with a tested equivalent. The ROSMAP pipeline already contains useful staging, config, manifest, and HPC ideas. Generalize them rather than throwing everything away.

---

## 2. Current-state summary from source repos

### 2.1 Current viewer repo

The current `Flybase-MantisViewer` repository is a Stage 1 self-hosted CZ CELLxGENE Annotate browser for a Drosophila FCA/AFCA whole-body atlas. It serves an annotated atlas from MIT Engaging, with a stock CELLxGENE full viewer and a custom fast WebGL UMAP explorer. The fast explorer focuses on metadata recoloring/subsetting; the full viewer supports gene coloring, embedding switching, and differential expression.

Current repo structure includes:

```text
Serving/
docs/
README.md
spec.md
```

Important existing files and concepts to preserve or wrap:

```text
Serving/setup_cxg_env.sh
Serving/prep_for_cellxgene.py
Serving/build_minimal_umap_sidecar.py
Serving/check_dataset.py
Serving/run_cellxgene.sh
Serving/smoke_test.sh
Serving/flybase_sleek_proxy.py
Serving/ui/flybase_theme.css
Serving/ui/flybase_theme.js
Serving/SETUP_TUNNEL.md
spec.md
```

The current repo notes that CELLxGENE has no built-in auth in the deployment and that access control is currently the network path: SSH tunnel by default or a gated Cloudflare tunnel for public sharing. The rebuild must preserve that security awareness and improve it with platform-level viewer session access control.

### 2.2 Current ROSMAP processing repo

The ROSMAP repo packages human ROSMAP single-nucleus RNA-seq workflows for Tsai and DeJager sequencing sets. Its current intended flow is:

```text
raw FASTQs
  -> Cell Ranger / preprocessing
  -> CellBender-corrected counts
  -> shared three-stage processing pipeline
  -> downstream phenotype analysis
```

The repo's processing summary states that the two ROSMAP cohorts use a three-stage structure:

1. percentile-based QC filtering;
2. `scDblFinder` doublet removal;
3. normalization, HVG selection, PCA, Harmony, clustering, ORA annotation.

That structure is valuable, but the biological assumptions are not portable. For Flybase, convert this into a dataset-agnostic SDK with named presets such as:

```text
rosmap_tsai_legacy
rosmap_dejager_legacy
generic_human_snRNA
generic_human_scRNA
generic_mouse_snRNA
generic_mouse_scRNA
generic_drosophila_scRNA
generic_drosophila_snRNA
custom
```

The old cohort paths, marker references, and batch keys must be moved into preset files, not hardcoded into core SDK logic.

---

## 3. Target architecture

Build Flybase as a registry + orchestration platform, not as a viewer with a processing button.

```text
Browser
  ├── Visualization tab
  │     ├── dataset registry picker
  │     ├── existing fast WebGL UMAP explorer
  │     └── full CELLxGENE viewer session
  │
  └── Processing tab
        ├── upload wizard
        ├── input inspection
        ├── plan review
        ├── job monitor
        ├── checkpoint decisions
        └── result registration/open-in-viewer

              │
              ▼

Flybase API / Orchestrator
  ├── auth / projects / permissions
  ├── upload and intake service
  ├── reference registry
  ├── marker registry/validator
  ├── processing planner
  ├── processing job state machine
  ├── Slurm/HPC adapter
  ├── artifact collector
  ├── dataset registry
  ├── viewer session manager
  └── future chatbot tool layer

              │
              ▼

Storage + database
  ├── immutable uploads
  ├── run working directories
  ├── logs and events
  ├── QC reports and plots
  ├── intermediate H5AD/H5 outputs
  ├── final annotated analysis H5AD
  ├── viewer-ready H5AD
  ├── WebGL sidecar
  └── registry rows for datasets/jobs/artifacts

              │
              ▼

MIT Engaging / Slurm
  ├── per-sample Cell Ranger jobs
  ├── CellBender GPU jobs
  ├── QC/doublet jobs
  ├── integration/annotation jobs
  ├── viewer-prep jobs
  └── optional viewer-serving jobs

              │
              ▼

Flybase Processing SDK
  ├── inspect_upload()
  ├── validate_marker_file()
  ├── resolve_reference()
  ├── create_processing_plan()
  ├── render_slurm_bundle()
  ├── submit_plan()
  ├── collect_artifacts()
  ├── prepare_for_viewer()
  └── validate_output_contracts()
```

---

## 4. Recommended repo layout

Rebuild toward this structure while preserving the current `Serving/` code during migration.

```text
Flybase-MantisViewer/
  Build_Plan.md
  README.md
  pyproject.toml
  package.json
  docker-compose.dev.yml
  .env.example

  apps/
    api/
      flybase_api/
        __init__.py
        main.py
        config.py
        db.py
        auth.py
        dependencies.py
        routers/
          uploads.py
          intake.py
          references.py
          markers.py
          processing_plans.py
          processing_jobs.py
          artifacts.py
          datasets.py
          viewer_sessions.py
          health.py
        services/
          upload_service.py
          intake_service.py
          plan_service.py
          job_service.py
          artifact_service.py
          dataset_service.py
          viewer_service.py
          tool_service.py
        models/
          db_models.py
          api_models.py
        migrations/
        tests/

    web/
      src/
        app/
        components/
          navigation/
          visualization/
          processing/
          jobs/
          datasets/
          artifacts/
          shared/
        lib/
          apiClient.ts
          schemas.ts
          uploadClient.ts
          jobEvents.ts
        routes/
        styles/
      tests/
      package.json
      vite.config.ts OR next.config.ts

  packages/
    flybase_shared/
      flybase_shared/
        ids.py
        paths.py
        enums.py
        schemas.py
        validation.py
        logging.py

    flybase_pipeline_sdk/
      flybase_pipeline_sdk/
        __init__.py
        models.py
        intake.py
        markers.py
        references.py
        planning.py
        manifests.py
        artifacts.py
        ann_data_contracts.py
        decisions/
          pcs.py
          clustering.py
          batch.py
          cellbender.py
        stages/
          cellranger.py
          cellbender.py
          convert_counts.py
          qc.py
          doublets.py
          normalize.py
          integration.py
          clustering.py
          annotation.py
          viewer_prep.py
        cli.py
        tests/

    flybase_hpc/
      flybase_hpc/
        __init__.py
        adapter.py
        slurm.py
        ssh.py
        local.py
        templates/
          slurm_stage.sh.j2
          slurm_array_stage.sh.j2
          job_env.sh.j2
        tests/

    flybase_viewer/
      flybase_viewer/
        __init__.py
        prep.py
        sidecar.py
        session_manager.py
        launcher.py
        validators.py
        legacy_serving_adapter.py
        tests/

  schemas/
    upload.schema.json
    dataset_input.schema.json
    marker_file.schema.json
    reference.schema.json
    processing_plan.schema.json
    processing_job.schema.json
    artifact.schema.json
    dataset.schema.json
    viewer_session.schema.json
    tool.schema.json

  configs/
    references.example.yaml
    presets/
      rosmap_tsai_legacy.yaml
      rosmap_dejager_legacy.yaml
      generic_human_snRNA.yaml
      generic_mouse_scRNA.yaml
      generic_drosophila_scRNA.yaml
      custom_template.yaml
    slurm_profiles.example.yaml

  docs/
    architecture.md
    api.md
    sdk.md
    hpc_engaging.md
    marker_file_format.md
    h5ad_contract.md
    viewer_contract.md
    security.md
    chatbot_tool_contract.md
    runbooks/
      local_dev.md
      engaging_deploy.md
      adding_reference.md
      running_smoke_tests.md
      debugging_failed_jobs.md

  scripts/
    dev_bootstrap.sh
    seed_local_db.py
    run_api_dev.sh
    run_web_dev.sh
    run_sdk_smoke.py
    migrate_legacy_serving.sh

  tests/
    fixtures/
      tiny_fastq_bundle/
      tiny_h5ad_counts/
      tiny_h5ad_processed/
      tiny_cellranger_outs/
      tiny_cellbender_outs/
      markers_human.tsv
      markers_drosophila.tsv
      markers_bad.tsv
    integration/
    e2e/

  Serving/
    # existing viewer code retained until migrated/wrapped
```

### 4.1 Stack defaults

Use these defaults unless the repo already has a working alternative:

```text
Backend: Python 3.11+, FastAPI, Pydantic v2, SQLAlchemy/SQLModel, Alembic
Database MVP: SQLite for local single-user dev; Postgres for multi-user deployment
Frontend: React + TypeScript; Vite is simplest unless Next.js already exists
Large uploads: tus protocol or equivalent resumable chunked upload service
HPC: Slurm via SSH/local shell adapter, with dry-run mode
Processing: Python SDK orchestrating Python/R/shell stage wrappers
Viewer: existing CELLxGENE serving stack wrapped by flybase_viewer
```

Do not implement large FASTQ uploads through frontend server actions or single giant multipart requests. Use resumable/chunked upload so interruptions do not force users to restart multi-GB uploads.

---

## 5. Core product objects

All objects below need Pydantic models, database models, JSON schema, API serialization tests, and fixture examples.

### 5.1 `Project`

A namespace for uploads, jobs, datasets, and viewer sessions.

```json
{
  "project_id": "proj_01H...",
  "name": "example project",
  "owner_user_id": "user_...",
  "visibility": "private",
  "created_at": "2026-07-06T00:00:00Z"
}
```

### 5.2 `Upload`

Represents immutable user files before biological validation.

```json
{
  "upload_id": "upl_01H...",
  "project_id": "proj_01H...",
  "created_by": "user_...",
  "status": "created|uploading|uploaded|inspected|rejected|materialized",
  "upload_protocol": "tus|multipart|local_path_dev",
  "total_bytes": 0,
  "file_count": 0,
  "created_at": "...",
  "completed_at": null
}
```

### 5.3 `UploadFile`

```json
{
  "upload_file_id": "uf_01H...",
  "upload_id": "upl_01H...",
  "original_name": "sampleA_S1_L001_R1_001.fastq.gz",
  "safe_name": "sampleA_S1_L001_R1_001.fastq.gz",
  "relative_path": "raw/sampleA_S1_L001_R1_001.fastq.gz",
  "size_bytes": 123456,
  "sha256": "...",
  "kind_guess": "fastq_r1|fastq_r2|h5ad|cellranger_h5|cellbender_h5|sample_sheet|marker_file|unknown",
  "mime_type": "application/gzip",
  "validation_status": "pending|valid|warning|invalid"
}
```

### 5.4 `DatasetInput`

A validated biological input created from an upload.

```json
{
  "dataset_input_id": "inp_01H...",
  "upload_id": "upl_01H...",
  "project_id": "proj_01H...",
  "input_kind": "fastq_bundle|cellranger_h5|cellbender_h5|h5ad_counts|h5ad_processed|mixed",
  "organism": "human|mouse|drosophila|other|unknown",
  "assay": "single_cell_rna|single_nucleus_rna|unknown",
  "gene_id_namespace": "symbol|ensembl|fbgn|entrez|mixed|unknown",
  "reference_id": "ref_...",
  "sample_sheet_id": "artifact_...",
  "marker_file_id": "marker_...",
  "needs_cellranger": false,
  "needs_cellbender": false,
  "needs_processing": true,
  "needs_annotation": true,
  "warnings": []
}
```

### 5.5 `ReferenceGenome`

Admin-configured reference record.

```json
{
  "reference_id": "ref_human_grch38_2020a",
  "display_name": "Human GRCh38 2020-A",
  "organism": "human",
  "build": "GRCh38",
  "provider": "10x|custom|admin",
  "path_on_hpc": "/orcd/.../references/refdata-gex-GRCh38-2020-A",
  "cellranger_compatible": true,
  "gene_id_namespace": "ensembl",
  "gene_symbol_column": "gene_symbols.tsv",
  "alias_table_path": "/orcd/.../gene_aliases/human.tsv",
  "created_at": "...",
  "active": true
}
```

For Drosophila, do not assume a 10x prebuilt reference exists in the deployment. The admin must register a compatible reference built from the selected genome/annotation. The reference manager should also support non-Cell-Ranger quantification backends later.

### 5.6 `MarkerFile`

A user-supplied or admin-supplied marker schema.

```json
{
  "marker_file_id": "marker_01H...",
  "project_id": "proj_...",
  "organism": "drosophila",
  "gene_id_namespace": "symbol",
  "format_version": "flybase_marker_v1",
  "path": "/.../uploads/upl_.../markers.tsv",
  "validated": true,
  "n_cell_types": 39,
  "n_markers": 510,
  "n_markers_mapped_to_reference": 487,
  "warnings": ["23 markers were not found in the selected reference"]
}
```

### 5.7 `ProcessingPlan`

A deterministic plan produced before Slurm submission.

```json
{
  "processing_plan_id": "plan_01H...",
  "project_id": "proj_...",
  "dataset_input_id": "inp_...",
  "pipeline_sdk_version": "0.1.0",
  "preset_id": "custom",
  "status": "draft|ready|submitted|superseded",
  "organism": "drosophila",
  "assay": "single_nucleus_rna",
  "reference_id": "ref_dm6_custom",
  "stages": [
    {
      "stage_id": "stage_1",
      "name": "validate_input",
      "enabled": true,
      "reason": "always required",
      "depends_on": [],
      "resources": {"profile": "small_cpu", "cpus": 2, "mem_gb": 8, "gpus": 0, "time_minutes": 30},
      "expected_artifacts": ["input_validation_report.json"]
    }
  ],
  "decisions": [
    {
      "decision_key": "n_pcs",
      "mode": "auto_with_review",
      "default_value": "auto",
      "allowed_values": null,
      "evidence_artifacts": ["pca_elbow.png", "pca_variance.tsv"]
    }
  ],
  "created_at": "..."
}
```

### 5.8 `ProcessingJob`

A submitted execution of a plan.

```json
{
  "processing_job_id": "job_01H...",
  "processing_plan_id": "plan_...",
  "project_id": "proj_...",
  "status": "queued|running|waiting_for_decision|succeeded|failed|canceled",
  "submitted_by": "user_...",
  "created_at": "...",
  "started_at": null,
  "finished_at": null,
  "current_stage": "cellbender",
  "slurm_jobs": [
    {"stage": "cellbender", "slurm_id": "123456", "array_spec": "0-11%2"}
  ],
  "failure_summary": null
}
```

### 5.9 `JobEvent`

Append-only event log. This powers the run monitor and future chatbot summaries.

```json
{
  "event_id": "evt_...",
  "processing_job_id": "job_...",
  "timestamp": "...",
  "level": "info|warning|error",
  "stage": "cellbender",
  "message": "Submitted Slurm array job 123456",
  "payload": {}
}
```

### 5.10 `Artifact`

```json
{
  "artifact_id": "art_...",
  "project_id": "proj_...",
  "processing_job_id": "job_...",
  "stage": "qc",
  "kind": "log|plot|table|html_report|h5ad|h5|json|yaml|directory|sidecar",
  "display_name": "PCA elbow plot",
  "path": "/.../runs/job_.../artifacts/pca_elbow.png",
  "sha256": "...",
  "size_bytes": 12345,
  "created_at": "...",
  "is_downloadable": true
}
```

### 5.11 `Dataset`

A registered analysis or viewer dataset.

```json
{
  "dataset_id": "ds_...",
  "project_id": "proj_...",
  "name": "Annotated Drosophila dataset v1",
  "organism": "drosophila",
  "assay": "single_nucleus_rna",
  "source_processing_job_id": "job_...",
  "status": "available|archived|failed_validation",
  "analysis_h5ad_artifact_id": "art_analysis_h5ad",
  "viewer_h5ad_artifact_id": "art_viewer_h5ad",
  "sidecar_artifact_id": "art_sidecar",
  "default_embedding": "X_umap",
  "default_color": "cell_type",
  "n_obs": 100000,
  "n_vars": 20000,
  "obs_columns": ["sample_id", "batch", "cell_type", "leiden_res0_5"],
  "created_at": "..."
}
```

### 5.12 `ViewerSession`

```json
{
  "viewer_session_id": "vs_...",
  "dataset_id": "ds_...",
  "project_id": "proj_...",
  "status": "starting|ready|failed|stopped|expired",
  "mode": "sleek|native|gateway_dev",
  "slurm_id": "98765",
  "internal_url": "http://node:5005",
  "proxy_url": "/viewer/vs_.../",
  "created_at": "...",
  "last_accessed_at": "..."
}
```

---

## 6. Supported input paths

### 6.1 FASTQ bundle

Required user inputs:

- FASTQ files, either paired-end or single-end if the chemistry permits;
- sample sheet mapping sample IDs to FASTQ patterns;
- organism/species;
- reference ID from the reference registry;
- assay type: single-cell or single-nucleus;
- marker file;
- optional batch/donor/condition columns.

Flow:

```text
FASTQ upload
  -> validate sample sheet and pairs
  -> materialize safe upload directory
  -> Cell Ranger count or configured quantification backend
  -> CellBender remove-background if enabled and compatible
  -> convert corrected counts to AnnData
  -> QC filtering
  -> doublet detection
  -> normalization/HVG/PCA
  -> optional integration/batch correction
  -> neighbors/clustering/UMAP
  -> marker-based annotation
  -> analysis H5AD
  -> viewer H5AD + sidecar
  -> dataset registry
```

Rules:

- Do not run Cell Ranger without an explicit reference.
- For single-nucleus data, default to intron inclusion if the selected quantification backend supports it and the reference is compatible, but make this visible and overrideable.
- CellBender requires a raw count matrix with empty-droplet information. Do not attempt CellBender on a filtered-only matrix unless an expert override is introduced with clear warning.
- Use Slurm arrays for per-sample Cell Ranger and CellBender stages.

### 6.2 Cell Ranger H5

Supported files:

```text
raw_feature_bc_matrix.h5
filtered_feature_bc_matrix.h5
possibly renamed .h5 files with 10x-compatible structure
```

Flow:

```text
Cell Ranger H5
  -> detect raw vs filtered
  -> run CellBender only if raw matrix is present and user enables it
  -> convert selected matrix to AnnData
  -> processing/annotation/viewer prep
```

### 6.3 CellBender H5

Supported files:

```text
output.h5
output_filtered.h5
custom-named CellBender H5 files
```

Flow:

```text
CellBender H5
  -> validate background_removed genome/group when present
  -> read into AnnData
  -> processing/annotation/viewer prep
```

### 6.4 H5AD counts

Required AnnData conditions:

- `X` or a declared layer contains counts or count-like expression values;
- `obs` and `var` exist;
- genes are identifiable through `var_names` or a declared `var` column;
- cells are identifiable through `obs_names` or a declared `obs` column.

Flow:

```text
h5ad_counts
  -> validate AnnData shape, obs, var, layers
  -> infer or ask for count layer
  -> normalize/process/annotate
  -> viewer prep
```

### 6.5 H5AD already processed

Required:

- `X` is usable for visualization, or user declares which layer is normalized;
- at least one 2D embedding in `obsm`, preferably `X_umap`;
- unique obs/var identifiers;
- cell type annotation optional.

Flow:

```text
h5ad_processed
  -> validate viewer compatibility
  -> optionally run annotation only
  -> prepare viewer copy
  -> register dataset
```

---

## 7. Marker file contract

The platform must accept a simple TSV/CSV marker file for arbitrary species.

### 7.1 Marker file version 1

Required columns:

```text
cell_type
gene
```

Recommended columns:

```text
cell_type,gene,gene_id_namespace,direction,weight,organism,tissue_context,source,notes
```

Example:

```text
cell_type,gene,gene_id_namespace,direction,weight,organism,tissue_context,source
Neuron,elav,symbol,positive,1,drosophila,whole_body,user
Glia,repo,symbol,positive,1,drosophila,whole_body,user
Astrocyte,AQP4,symbol,positive,1,human,brain,user
Excitatory neuron,SLC17A7,symbol,positive,1,human,cortex,user
```

Allowed `direction` values:

```text
positive
negative
unknown
```

Default `direction` is `positive`. Default `weight` is `1.0`.

### 7.2 Marker validation

Validation must check:

- file parses as CSV/TSV;
- required columns exist;
- no empty cell type labels;
- no empty gene labels;
- marker namespace is declared or inferable;
- organism is declared either at file level, row level, or run level;
- marker genes map to the selected reference gene universe;
- duplicate rows are deduplicated with warning;
- cell type names are safe strings;
- no formulas or executable content are preserved in exported reports.

### 7.3 Gene identifier mapping

Marker genes may be symbols while the AnnData object uses Ensembl IDs, FBgn IDs, Entrez IDs, or custom IDs. Implement a `GeneMapper` service:

```python
class GeneMapper:
    def map_markers_to_var(
        self,
        marker_genes: list[str],
        marker_namespace: str,
        adata_var: pd.DataFrame,
        adata_var_names: pd.Index,
        reference: ReferenceGenome,
    ) -> GeneMappingReport: ...
```

The mapping report must include:

```text
n_markers_total
n_markers_mapped
n_markers_unmapped
unmapped_gene_table
ambiguous_gene_table
mapping_strategy_used
```

If fewer than a configurable fraction of markers map, the processing plan must be blocked or require explicit user override.

---

## 8. Reference registry contract

References are deployment-level resources, not uploaded per job unless explicitly enabled later.

### 8.1 Reference config example

```yaml
references:
  - reference_id: ref_human_grch38_2020a
    display_name: Human GRCh38 2020-A
    organism: human
    build: GRCh38
    provider: 10x
    cellranger_compatible: true
    path_on_hpc: /orcd/data/.../references/refdata-gex-GRCh38-2020-A
    gene_id_namespace: ensembl
    gene_symbol_column: gene_name
    alias_table_path: /orcd/data/.../references/aliases/human_grch38.tsv
    active: true

  - reference_id: ref_drosophila_dm6_custom
    display_name: Drosophila melanogaster dm6 custom Cell Ranger reference
    organism: drosophila
    build: dm6
    provider: custom
    cellranger_compatible: true
    path_on_hpc: /orcd/data/.../references/refdata-gex-dm6-custom
    gene_id_namespace: fbgn
    gene_symbol_column: symbol
    alias_table_path: /orcd/data/.../references/aliases/dm6.tsv
    active: true
```

### 8.2 Reference manager API

```http
GET /api/references
GET /api/references/{reference_id}
POST /api/references/admin
POST /api/references/{reference_id}/validate
```

Admin-only create/update/delete. Users can list active references and choose one for a run.

### 8.3 Future reference upload

Do not build full user-uploaded references in the MVP unless required. Designing for it is acceptable:

```text
reference upload
  -> validate FASTA/GTF
  -> build Cell Ranger reference with mkref
  -> register reference
  -> use in future runs
```

This can be a Phase 3/4 feature.

---

## 9. Processing SDK design

Package the processing logic as `flybase_pipeline_sdk`. The SDK must be callable by API services, CLI commands, dry-run tests, and future chatbot tools.

### 9.1 Required top-level functions

```python
from pathlib import Path
from flybase_pipeline_sdk.models import (
    UploadInspection,
    MarkerValidationReport,
    ProcessingOptions,
    ProcessingPlan,
    SlurmBundle,
    SubmittedJob,
    ArtifactIndex,
    ViewerDataset,
)


def inspect_upload(upload_dir: Path) -> UploadInspection:
    """Detect input files and produce validation warnings/errors."""


def validate_marker_file(path: Path, organism: str | None, gene_namespace: str | None) -> MarkerValidationReport:
    """Validate marker schema and summarize cell types/genes."""


def resolve_reference(organism: str, reference_id: str | None, registry_path: Path) -> ReferenceGenome:
    """Resolve explicit reference or return actionable error."""


def create_processing_plan(
    inspection: UploadInspection,
    marker_report: MarkerValidationReport,
    reference: ReferenceGenome,
    options: ProcessingOptions,
) -> ProcessingPlan:
    """Create deterministic stage DAG and parameter plan."""


def render_slurm_bundle(plan: ProcessingPlan, work_dir: Path) -> SlurmBundle:
    """Render scripts, configs, and run manifest. Does not submit."""


def collect_artifacts(job_dir: Path) -> ArtifactIndex:
    """Index logs, plots, reports, H5/H5AD files, and sidecars."""


def prepare_for_viewer(analysis_h5ad: Path, output_dir: Path, options: ViewerPrepOptions) -> ViewerDataset:
    """Write viewer-ready H5AD and WebGL sidecar."""


def validate_output_contracts(analysis_h5ad: Path, viewer_h5ad: Path) -> ValidationReport:
    """Check analysis and viewer H5AD contracts."""
```

### 9.2 SDK CLI

Agents must add a CLI for dry-run and HPC debugging:

```bash
flybase-pipeline inspect-upload /path/to/upload
flybase-pipeline validate-markers markers.tsv --organism drosophila --namespace symbol
flybase-pipeline plan --upload /path/to/upload --markers markers.tsv --reference ref_drosophila_dm6_custom --out plan.json
flybase-pipeline render-slurm --plan plan.json --work-dir /path/to/run
flybase-pipeline collect-artifacts --run-dir /path/to/run
flybase-pipeline validate-h5ad --analysis analysis.h5ad --viewer viewer.h5ad
flybase-pipeline prepare-viewer --in analysis.h5ad --out-dir viewer/
```

### 9.3 Stage wrappers

Each stage wrapper must have:

- typed input model;
- typed output model;
- environment requirements;
- Slurm resource default;
- command renderer;
- output validator;
- artifact collector;
- unit tests with dry-run fixtures.

Stages:

```text
validate_input
cellranger_count
cellbender_remove_background
convert_counts_to_h5ad
qc_metrics
qc_filter
doublet_detection
normalization_hvg_pca
pc_selection_checkpoint
batch_integration
neighbors_clustering_umap
cluster_resolution_checkpoint
marker_annotation
annotation_confidence_report
analysis_h5ad_write
viewer_prep
register_dataset
```

### 9.4 ROSMAP generalization

Move ROSMAP-specific assumptions into preset files:

```yaml
preset_id: rosmap_tsai_legacy
organism: human
assay: single_nucleus_rna
reference_id: ref_human_grch38_2020a
batch_key: derived_batch
annotation:
  method: ora
  marker_reference: Mohammadi_2020_PFC
```

Core SDK code must not contain:

```text
Tsai
DeJager
ROSMAP
PFC
Mohammadi
derived_batch
library_id
human-only marker defaults
hardcoded /orcd/data/lhtsai/...
```

Those strings may appear in legacy preset files, fixtures, migration tests, and documentation only.

---

## 10. Processing logic and decision policy

### 10.1 Input inspection decision tree

```text
IF upload contains FASTQ files:
  input_kind = fastq_bundle
  require sample sheet unless pairs can be unambiguously inferred
  require reference_id
  include cellranger_count
  include cellbender only if user enables or preset default says true

ELSE IF upload contains 10x raw_feature_bc_matrix.h5:
  input_kind = cellranger_h5
  needs_cellranger = false
  include cellbender if enabled

ELSE IF upload contains 10x filtered_feature_bc_matrix.h5 only:
  input_kind = cellranger_h5
  needs_cellranger = false
  skip cellbender by default because raw empty droplets are absent

ELSE IF upload contains CellBender output h5:
  input_kind = cellbender_h5
  skip cellranger
  skip cellbender

ELSE IF upload contains h5ad:
  inspect X/layers/obs/var/obsm
  IF processed embedding exists:
    input_kind = h5ad_processed
  ELSE:
    input_kind = h5ad_counts

ELSE:
  reject with actionable error
```

### 10.2 Cell Ranger stage

Inputs:

```text
sample_id
fastq_dir
fastq_id / sample pattern
reference_id
chemistry optional
include_introns boolean
localcores
localmem
```

Outputs:

```text
outs/raw_feature_bc_matrix.h5
outs/filtered_feature_bc_matrix.h5
outs/metrics_summary.csv
outs/web_summary.html
logs
```

Rules:

- Use Slurm arrays for samples.
- Resource profile configurable per reference and sample size.
- Do not pass user strings directly to shell; use sanitized IDs and generated config files.
- Store command line in manifest.

### 10.3 CellBender stage

Inputs:

```text
raw_feature_bc_matrix.h5
expected_cells optional
total_droplets_included optional
cuda true/false
epochs/fpr optional expert params
```

Outputs:

```text
output.h5
output_filtered.h5
output_report.html
output_metrics.csv
output.log
ckpt.tar.gz
```

Rules:

- Prefer GPU Slurm profile when available.
- Only run on raw matrices by default.
- If parameters are not supplied, use heuristics but record them.
- Always collect CellBender report and metrics.
- Do not block downstream entirely if CellBender fails unless plan requires it; allow user to continue with Cell Ranger filtered matrix by explicit decision.

### 10.4 Counts-to-AnnData conversion

Normalize all count inputs to the platform's internal AnnData convention:

```text
adata.layers["counts"] = raw/corrected count matrix
adata.X = count matrix initially, later normalized/log expression after processing
adata.obs["sample_id"]
adata.obs["batch"] when known
adata.var["gene_id"] when known
adata.var["gene_symbol"] when known
adata.uns["flybase_intake"] = intake metadata
```

### 10.5 QC metrics and filtering

Compute at minimum:

```text
total_counts
n_genes_by_counts
pct_counts_mt
pct_counts_ribo optional
pct_counts_hb optional for human/mouse if gene set available
```

QC thresholds should be preset-driven and overrideable. For arbitrary datasets, use percentile-based defaults with transparent report:

```text
min_genes: max(200, p01 n_genes) or preset value
max_genes: p99.5 n_genes or preset value
max_pct_mt: organism/assay preset, default 20 for scRNA, higher warning for snRNA as configured
min_counts/max_counts: percentile defaults
```

Never silently discard many cells. If QC would remove more than a configurable percentage, create a checkpoint warning.

### 10.6 Doublet detection

Initial supported method:

```text
scDblFinder
```

Policy:

- Run per sample/library when sample metadata exists.
- Use cluster-based mode only after preliminary clustering or when the dataset has clear cluster structure; otherwise use random/default mode.
- Store score and call in `obs`:

```text
obs["doublet_score"]
obs["doublet_call"]
obs["doublet_method"]
```

- Keep a filtered and unfiltered checkpoint if feasible.

### 10.7 Normalization, HVG, PCA

Default path:

```text
normalize_total
log1p
highly_variable_genes
scale optional
pca
```

Store:

```text
layers["counts"]
X = log-normalized expression for viewer/analysis
var["highly_variable"]
obsm["X_pca"]
uns["pca"]["variance_ratio"]
```

### 10.8 PC selection

Generate:

```text
pca_elbow.png
pca_variance.tsv
pc_recommendation.json
```

Recommendation algorithm can start simple:

```text
n_pcs = first PC where marginal variance ratio flattens, bounded by [15, 50]
```

But the implementation must persist the evidence and allow user override.

Checkpoint modes:

```text
auto          -> use recommendation immediately
auto_with_review -> pause or ask user to confirm/override
manual        -> require user input
```

For MVP, use `auto_with_review` in the UI but allow a config flag to run fully automatic for smoke tests.

### 10.9 Batch integration

Supported initial method:

```text
Harmony
```

Policy:

- Only run if a batch key is provided or inferred with user confirmation.
- Run after PCA and before neighbors/clustering.
- Store integrated representation:

```text
obsm["X_harmony"]
uns["flybase_processing"]["integration"]
```

- If no batch key exists or only one batch level exists, skip integration and explain.

Future methods may include:

```text
scVI/scANVI
BBKNN
Scanorama
MNN
reference mapping via scArches/scANVI
```

Do not add deep-learning reference mapping to MVP unless an explicit reference atlas and model registry are built.

### 10.10 Clustering and UMAP

Run a grid of Leiden resolutions:

```text
0.1, 0.2, 0.3, 0.5, 0.8, 1.0, 1.5, 2.0
```

Store:

```text
obs["leiden_res0_1"]
obs["leiden_res0_2"]
obs["leiden_res0_5"]
...
obsm["X_umap"]
```

Generate:

```text
cluster_resolution_summary.tsv
umap_by_resolution.png
cluster_size_table.tsv
```

Recommendation policy:

- prefer resolution with enough granularity for marker annotation but not excessive tiny clusters;
- penalize many clusters below a min cell threshold;
- use marker specificity/annotation confidence when marker file exists;
- expose recommendation and let user override.

### 10.11 Marker-based annotation

MVP annotation method:

```text
cluster-level marker scoring / ORA-like enrichment using user marker file
```

Requirements:

- The method must work for any species if marker genes map to the dataset gene universe.
- Store top candidate labels per cluster, scores, p-values if applicable, and mapped marker evidence.
- Store final per-cell annotation based on cluster mapping.

AnnData fields:

```text
obs["cell_type"]
obs["cell_type_confidence"]
obs["cell_type_annotation_method"]
obs["annotation_cluster_key"]
uns["flybase_annotation"]["cluster_label_table"]
uns["flybase_annotation"]["marker_mapping_report"]
```

If annotation confidence is low, do not fabricate certainty. Use labels like:

```text
Unknown
Unresolved <lineage>
Low-confidence <cell_type>
```

### 10.12 Viewer prep

Viewer prep must produce a separate H5AD copy optimized for the viewer. It must not mutate the analysis object.

Required operations:

- ensure unique obs/var names;
- ensure `X` is normalized/log expression appropriate for visualization;
- keep counts in `layers["counts"]` only if not too large or if viewer strategy supports it;
- keep a gene space appropriate for gene search;
- keep 2D embeddings such as `X_umap`;
- remove meaningless high-dimensional embeddings from the viewer copy if they confuse the UI;
- clean categorical values: no `NaN`, `NULL`, or invalid category/color pairs;
- cast dense `X` to `float32` if safe;
- optionally convert sparse layout for CELLxGENE performance;
- build the fast-explorer sidecar if using sleek mode;
- validate with existing/checker scripts and new validators.

---

## 11. AnnData contracts

### 11.1 Analysis H5AD contract

The final analysis-grade object must include:

```text
X
  log-normalized expression used for clustering and visualization unless otherwise declared

layers["counts"]
  raw or corrected counts, sparse where possible

obs required/recommended
  sample_id
  batch if available
  donor_id if available
  condition if available
  n_genes_by_counts
  total_counts
  pct_counts_mt
  doublet_score if run
  doublet_call if run
  leiden_res*
  cell_type
  cell_type_confidence
  cell_type_annotation_method

var required/recommended
  gene_id if available
  gene_symbol if available
  highly_variable
  feature_type if available

obsm
  X_pca
  X_umap
  X_harmony if Harmony run

uns
  flybase_intake
  flybase_processing
  flybase_annotation
  flybase_reference
  flybase_marker_report
  pipeline_versions
  parameter_decisions
```

### 11.2 Viewer H5AD contract

The viewer-grade object must include:

```text
X
  matrix used for gene coloring and visual exploration

obs
  curated metadata only; no broken categories; no giant free-text columns

var
  gene identifiers and symbols sufficient for search

obsm
  at least one 2D embedding, preferably X_umap

uns
  title
  default_embedding
  default_color
  valid category colors when available
```

Validation rules:

```text
obs_names unique
var_names unique
X shape == (n_obs, n_vars)
all obsm embeddings have n_obs rows
2D embeddings have exactly 2 columns for viewer plot choices
no NaN categorical labels in display columns
palette lengths match category counts
default_color exists in obs or is disabled
default_embedding exists in obsm
file can be opened in backed mode
```

---

## 12. Backend API spec

All endpoints must enforce project-level permissions. For local MVP, auth can be a dev user, but the interface must keep `project_id` and `user_id` semantics.

### 12.1 Health

```http
GET /api/health
GET /api/health/hpc
GET /api/health/storage
```

### 12.2 Uploads

```http
POST /api/uploads
GET /api/uploads/{upload_id}
POST /api/uploads/{upload_id}/complete
DELETE /api/uploads/{upload_id}
```

Create upload response:

```json
{
  "upload_id": "upl_...",
  "upload_url": "/api/uploads/upl_.../files",
  "protocol": "tus",
  "status": "created"
}
```

### 12.3 Intake inspection

```http
POST /api/uploads/{upload_id}/inspect
GET /api/uploads/{upload_id}/inspection
```

Inspection response:

```json
{
  "upload_id": "upl_...",
  "input_kind": "h5ad_counts",
  "detected_files": [],
  "organism_guess": "unknown",
  "requires_user_fields": ["organism", "reference_id", "marker_file_id"],
  "warnings": [],
  "errors": []
}
```

### 12.4 References

```http
GET /api/references
GET /api/references/{reference_id}
POST /api/references/admin
POST /api/references/{reference_id}/validate
```

### 12.5 Markers

```http
POST /api/markers/validate
GET /api/markers/{marker_file_id}
```

### 12.6 Processing plans

```http
POST /api/processing/plans
GET /api/processing/plans/{plan_id}
POST /api/processing/plans/{plan_id}/validate
POST /api/processing/plans/{plan_id}/supersede
```

Create plan request:

```json
{
  "upload_id": "upl_...",
  "project_id": "proj_...",
  "organism": "drosophila",
  "assay": "single_nucleus_rna",
  "reference_id": "ref_drosophila_dm6_custom",
  "marker_file_id": "marker_...",
  "preset_id": "custom",
  "options": {
    "run_cellbender": "auto",
    "run_doublet_detection": true,
    "integration_batch_key": "batch",
    "pc_selection_mode": "auto_with_review",
    "cluster_resolution_mode": "auto_with_review"
  }
}
```

### 12.7 Processing jobs

```http
POST /api/processing/jobs
GET /api/processing/jobs/{job_id}
GET /api/processing/jobs/{job_id}/events
GET /api/processing/jobs/{job_id}/artifacts
POST /api/processing/jobs/{job_id}/decisions
POST /api/processing/jobs/{job_id}/cancel
POST /api/processing/jobs/{job_id}/retry-stage
```

Decision request:

```json
{
  "decision_key": "n_pcs",
  "value": 32,
  "reason": "Accepted elbow recommendation"
}
```

### 12.8 Artifacts

```http
GET /api/artifacts/{artifact_id}
GET /api/artifacts/{artifact_id}/download
GET /api/artifacts/{artifact_id}/preview
```

### 12.9 Datasets

```http
GET /api/datasets
GET /api/datasets/{dataset_id}
POST /api/datasets/register
POST /api/datasets/{dataset_id}/archive
```

### 12.10 Viewer sessions

```http
POST /api/datasets/{dataset_id}/viewer-session
GET /api/viewer-sessions/{viewer_session_id}
POST /api/viewer-sessions/{viewer_session_id}/stop
GET /viewer/{viewer_session_id}/...
```

The `/viewer/{viewer_session_id}/...` proxy must verify the current user can access the dataset before forwarding requests.

### 12.11 Future chatbot tools

Do not build a chatbot in the MVP. Build a stable tool contract:

```http
GET /api/tools
POST /api/tools/inspect_upload
POST /api/tools/create_processing_plan
POST /api/tools/submit_processing_job
POST /api/tools/get_job_status
POST /api/tools/list_artifacts
POST /api/tools/set_job_decision
POST /api/tools/register_dataset
POST /api/tools/launch_viewer_session
```

Every tool must map to a real backend operation. No tool accepts arbitrary shell.

---

## 13. Database schema

Use Alembic migrations. For MVP, SQLite is allowed. For multi-user deployment, use Postgres.

Tables:

```text
users
projects
project_members

uploads
upload_files
upload_inspections

dataset_inputs
references
marker_files
marker_validation_reports

processing_plans
processing_plan_stages
processing_plan_decisions

processing_jobs
processing_stage_runs
slurm_jobs
job_events
job_decisions

artifacts

datasets
dataset_versions
viewer_sessions

tool_invocations
```

Important constraints:

```text
uploads.project_id -> projects.project_id
upload_files.upload_id -> uploads.upload_id
processing_plans.dataset_input_id -> dataset_inputs.dataset_input_id
processing_jobs.processing_plan_id -> processing_plans.processing_plan_id
artifacts.processing_job_id nullable for manually registered datasets
datasets.source_processing_job_id nullable for imported processed datasets
viewer_sessions.dataset_id -> datasets.dataset_id
```

Indexes:

```text
(project_id, created_at)
(processing_job_id, timestamp) for job_events
(dataset_id, status) for viewer_sessions
(upload_id, kind_guess) for upload_files
```

---

## 14. Storage layout

Use a configurable `FLYBASE_DATA_ROOT`.

```text
$FLYBASE_DATA_ROOT/
  uploads/
    proj_<id>/
      upl_<id>/
        raw/
        materialized/
        manifest.json
        checksums.sha256

  runs/
    proj_<id>/
      job_<id>/
        plan.json
        run_manifest.json
        slurm/
          scripts/
          logs/
        work/
        artifacts/
        outputs/

  datasets/
    proj_<id>/
      ds_<id>/
        analysis/
          annotated.h5ad
        viewer/
          viewer.h5ad
          minimal_umap/
        metadata/
          dataset.json
          validation_report.json

  references/
    ref_<id>/

  tmp/
  logs/
```

Rules:

- Never write generated outputs inside the git repo except small fixtures.
- Never mutate uploaded raw files.
- Always compute checksums for uploaded and final files.
- Never follow symlinks from uploaded files outside the upload root.
- Clean temporary directories after successful materialization.
- Record all filesystem paths in manifests using absolute HPC paths plus logical artifact IDs.

---

## 15. HPC / Slurm adapter

### 15.1 Interface

```python
class HpcAdapter(Protocol):
    def submit(self, script_path: Path, *, job_name: str | None = None) -> SubmittedSlurmJob: ...
    def submit_array(self, script_path: Path, array_spec: str, *, job_name: str | None = None) -> SubmittedSlurmJob: ...
    def status(self, slurm_id: str) -> SlurmStatus: ...
    def cancel(self, slurm_id: str) -> None: ...
    def tail_log(self, path: Path, n_lines: int = 200) -> str: ...
```

Implementations:

```text
LocalDryRunAdapter
LocalSlurmAdapter
SshSlurmAdapter
FutureSlurmRestAdapter
```

### 15.2 Slurm state mapping

```text
PENDING    -> queued
CONFIGURING -> queued
RUNNING    -> running
COMPLETING -> running
COMPLETED  -> succeeded
FAILED     -> failed
CANCELLED  -> canceled
TIMEOUT    -> failed
OUT_OF_MEMORY -> failed
PREEMPTED  -> failed or retryable depending config
NODE_FAIL  -> failed or retryable depending config
```

### 15.3 Slurm resource profiles

Config file:

```yaml
profiles:
  small_cpu:
    partition: mit_normal
    cpus: 2
    mem_gb: 8
    time_minutes: 30
    gpus: 0

  medium_cpu:
    partition: mit_normal
    cpus: 8
    mem_gb: 64
    time_minutes: 720
    gpus: 0

  large_cpu:
    partition: mit_normal
    cpus: 16
    mem_gb: 128
    time_minutes: 1440
    gpus: 0

  cellbender_gpu:
    partition: mit_normal_gpu
    cpus: 4
    mem_gb: 32
    time_minutes: 720
    gpus: 1

  viewer:
    partition: mit_normal
    cpus: 4
    mem_gb: 48
    time_minutes: 720
    gpus: 0
```

Do not hardcode these profiles. MIT Engaging partition names and limits can change; keep them in config.

### 15.4 Slurm arrays

Use arrays for per-sample work:

```bash
sbatch --array=0-23%4 stage_cellranger_array.sh
```

Each task reads a generated sample manifest keyed by `SLURM_ARRAY_TASK_ID`.

### 15.5 Script safety

Generated scripts must:

- use `set -euo pipefail`;
- load modules/envs explicitly;
- use absolute paths for Python/R executables where possible;
- quote paths;
- never interpolate unsanitized user input into shell commands;
- emit stage start/finish sentinel JSON files;
- write logs to known paths;
- exit nonzero on validation failure.

Example skeleton:

```bash
#!/usr/bin/env bash
#SBATCH --job-name=flybase_stage
#SBATCH --partition={{ partition }}
#SBATCH --cpus-per-task={{ cpus }}
#SBATCH --mem={{ mem_gb }}G
#SBATCH --time={{ time_limit }}
#SBATCH --output={{ log_dir }}/%x_%j.out
#SBATCH --error={{ log_dir }}/%x_%j.err

set -euo pipefail

export FLYBASE_RUN_ID="{{ run_id }}"
export FLYBASE_STAGE="{{ stage_name }}"
export FLYBASE_STAGE_DIR="{{ stage_dir }}"

"{{ python_bin }}" -m flybase_pipeline_sdk.stages.{{ stage_module }} \
  --stage-config "{{ stage_config_json }}" \
  --run-manifest "{{ run_manifest_json }}"
```

---

## 16. Processing UI spec

The Processing tab is a wizard.

### 16.1 Step 1 — Upload

UI elements:

- drag/drop zone;
- supported file type list;
- upload progress per file;
- resumable upload controls;
- checksum/validation status;
- marker file upload;
- sample sheet upload.

MVP supported files:

```text
.fastq.gz
.fq.gz
.h5
.h5ad
.csv
.tsv
```

### 16.2 Step 2 — Input inspection

Show a human-readable summary:

```text
Detected input: H5AD counts object
Cells: 45,231
Genes: 18,902
Embeddings: none
Count layer candidates: X, layers['counts']
Required next fields: organism, marker file, reference, count layer selection
```

Warnings must be visible:

```text
Only 62% of marker genes map to this dataset's gene identifiers.
No batch column selected; integration will be skipped.
This appears to be filtered Cell Ranger output, so CellBender will be skipped by default.
```

### 16.3 Step 3 — Configure

Fields:

```text
Organism/species
Assay type
Reference genome/transcriptome
Input count layer
Sample ID column
Batch column
Donor column
Condition column
Marker file preview
Preset selection
Advanced parameters collapsible
```

The UI should default to minimal required fields, with advanced controls hidden but available.

### 16.4 Step 4 — Plan review

Show:

- stage DAG/timeline;
- stages skipped and reasons;
- reference selected;
- marker mapping summary;
- Slurm resource profiles;
- expected artifacts;
- decision checkpoints;
- final output contract.

User must explicitly click `Run`.

### 16.5 Step 5 — Run monitor

Show:

- job status;
- current stage;
- stage timeline;
- Slurm IDs;
- recent events;
- downloadable logs;
- artifact cards as they appear;
- cancel button.

### 16.6 Step 6 — Decision checkpoints

Examples:

- PC elbow plot: accept recommended `n_pcs` or override.
- Cluster resolution: inspect UMAP grid and cluster table; accept recommended resolution or override.
- CellBender failure: retry, skip, or fail job.
- Low marker mapping: continue as unknown, upload new marker file, or fail job.

### 16.7 Step 7 — Results

Show:

- final cell count and gene count;
- cell type annotation summary;
- QC report;
- marker evidence table;
- download analysis H5AD;
- download viewer H5AD;
- `Open in Visualization` button.

---

## 17. Visualization integration spec

### 17.1 Registry-driven dataset picker

Visualization tab must call:

```http
GET /api/datasets
```

Dataset cards show:

```text
name
organism
assay
n cells
n genes
created date
source: uploaded/processed/imported
status
open button
```

### 17.2 Viewer session launching

When user clicks a dataset:

```text
POST /api/datasets/{dataset_id}/viewer-session
```

Backend behavior:

1. Verify access.
2. Verify viewer H5AD exists and passes validation.
3. Reuse an active viewer session if available.
4. Otherwise submit or start a viewer process using `flybase_viewer` adapter.
5. Return session status and proxied URL.

### 17.3 Preserve existing viewer modes

Keep:

```text
sleek mode = dark proxy + fast WebGL explorer + full viewer link
native mode = plain CELLxGENE
```

For product use, prefer `sleek` if sidecar exists, otherwise fall back to `native` with warning.

### 17.4 Avoid gateway footgun

The current gateway mode scans all H5ADs in a directory. Keep it only as:

```text
dev/debug option
admin-only option
not product dataset picker
```

Production dataset listing must be database-backed.

---

## 18. Security and privacy

### 18.1 Authentication

MVP may use dev auth, but the code structure must support real auth. Required concepts:

```text
user
project
project membership
role: owner|editor|viewer
```

### 18.2 Authorization

Every endpoint that touches uploads, jobs, artifacts, datasets, or viewer sessions must check project access.

### 18.3 Viewer proxy security

CELLxGENE itself should not be exposed as a raw unauthenticated port for private uploaded datasets. The platform should proxy viewer traffic through an endpoint that validates session access.

### 18.4 File safety

- Reject absolute paths in upload manifests.
- Normalize and sanitize file names.
- Reject path traversal (`../`).
- Do not follow symlinks in uploads.
- Do not execute uploaded files.
- Do not render uploaded HTML reports inline without sanitization or sandboxing.
- Store downloaded artifacts with safe content disposition.

### 18.5 Shell safety

- Only backend-maintained templates may render shell scripts.
- All user values must enter scripts through config files or safely quoted variables.
- Prefer passing JSON config path to Python/R stage drivers rather than interpolating many flags.

### 18.6 Human data warning

Because users may upload human genomic data, treat uploaded data as private by default. Do not claim the system is HIPAA-compliant unless that has been separately designed, reviewed, and deployed.

---

## 19. Future chatbot tool layer

Build the MVP form UI on top of the same tool/action layer the chatbot will later use.

### 19.1 Tool list

```json
[
  {
    "name": "inspect_upload",
    "description": "Inspect uploaded files and identify required user decisions.",
    "input_schema": {"upload_id": "string", "project_id": "string"},
    "output_schema_ref": "upload_inspection.schema.json"
  },
  {
    "name": "create_processing_plan",
    "description": "Create a deterministic processing plan from an inspected upload.",
    "input_schema_ref": "processing_plan_create.schema.json",
    "output_schema_ref": "processing_plan.schema.json"
  },
  {
    "name": "submit_processing_job",
    "description": "Submit a ready processing plan to the HPC backend.",
    "input_schema": {"processing_plan_id": "string"},
    "output_schema_ref": "processing_job.schema.json"
  },
  {
    "name": "get_job_status",
    "description": "Get current job status, events, stage progress, and pending decisions.",
    "input_schema": {"processing_job_id": "string"},
    "output_schema_ref": "processing_job_status.schema.json"
  },
  {
    "name": "set_job_decision",
    "description": "Set a required user decision such as n_pcs or clustering resolution.",
    "input_schema_ref": "job_decision.schema.json",
    "output_schema_ref": "processing_job.schema.json"
  },
  {
    "name": "list_artifacts",
    "description": "List artifacts for a processing job.",
    "input_schema": {"processing_job_id": "string"},
    "output_schema_ref": "artifact_list.schema.json"
  },
  {
    "name": "register_dataset",
    "description": "Register a validated H5AD as a visualizable dataset.",
    "input_schema_ref": "dataset_register.schema.json",
    "output_schema_ref": "dataset.schema.json"
  },
  {
    "name": "launch_viewer_session",
    "description": "Launch or reuse a viewer session for a registered dataset.",
    "input_schema": {"dataset_id": "string"},
    "output_schema_ref": "viewer_session.schema.json"
  }
]
```

### 19.2 Chatbot constraints

The future chatbot may:

- explain inspection results;
- propose a processing plan;
- ask for missing biological choices;
- summarize QC and artifact outputs;
- call typed tools after user confirmation.

The future chatbot may not:

- execute arbitrary shell;
- select hidden references without showing the choice;
- access another project;
- fabricate a successful run;
- alter uploaded raw files;
- silently override failed QC/annotation warnings.

---

## 20. Coding-agent work packages

Each agent should work in small PRs with tests. Do not attempt the entire rebuild in a single commit.

### Agent 0 — Repository bootstrap and guardrails

Deliver:

```text
Build_Plan.md at repo root
pyproject.toml for Python packages
basic package directories
.env.example
pre-commit config if desired
pytest setup
frontend scaffold
CI skeleton
```

Acceptance:

```text
pytest discovers tests
frontend build command runs
README points agents to Build_Plan.md
existing Serving scripts are not deleted
```

### Agent 1 — Shared schemas

Deliver:

```text
packages/flybase_shared/schemas.py
schemas/*.schema.json
Pydantic models for core objects
enums for statuses and input kinds
JSON serialization tests
```

Acceptance:

```text
Every object in section 5 has model + JSON fixture
Invalid statuses rejected
Roundtrip serialization passes
```

### Agent 2 — Database and registry

Deliver:

```text
apps/api/flybase_api/db.py
SQLAlchemy/SQLModel models
Alembic migrations
project, upload, job, artifact, dataset tables
seed dev user/project
```

Acceptance:

```text
Can create project
Can create upload
Can create dataset
Can list datasets by project
Migrations run on empty SQLite database
```

### Agent 3 — Upload service

Deliver:

```text
POST /api/uploads
POST /api/uploads/{id}/complete
GET /api/uploads/{id}
file records
checksums
safe materialization
local dev upload path
```

For MVP, if full tus integration is too large, implement a chunked upload interface behind an abstraction and leave a tus-compatible adapter boundary.

Acceptance:

```text
Can upload small fixture files
Checksums recorded
Path traversal rejected
Raw uploads immutable after complete
Upload records visible in DB
```

### Agent 4 — Intake inspection

Deliver:

```text
flybase_pipeline_sdk.intake.inspect_upload
file sniffers for FASTQ, h5, h5ad, marker TSV/CSV, sample sheet
/api/uploads/{id}/inspect
inspection report UI-ready JSON
```

Acceptance:

```text
tiny FASTQ fixture detected
tiny h5ad counts fixture detected
tiny processed h5ad fixture detected
marker files detected
invalid uploads return actionable errors
```

### Agent 5 — Reference registry

Deliver:

```text
configs/references.example.yaml
ReferenceGenome model
reference registry loader
GET /api/references
GET /api/references/{id}
validation command
```

Acceptance:

```text
Can list human/mouse/drosophila example references
Missing path reports invalid but does not crash local dev
Processing plan cannot proceed without compatible reference when needed
```

### Agent 6 — Marker validator and gene mapper

Deliver:

```text
flybase_pipeline_sdk.markers
marker schema validator
gene mapper skeleton
/api/markers/validate
fixtures for human and drosophila markers
```

Acceptance:

```text
Good marker file validates
Bad marker file returns row-level errors
Mapping report counts mapped/unmapped markers
Low mapping fraction blocks plan or creates required override
```

### Agent 7 — Processing planner

Deliver:

```text
flybase_pipeline_sdk.planning.create_processing_plan
stage DAG models
preset loader
custom preset support
processing plan API endpoints
```

Acceptance:

```text
FASTQ input includes Cell Ranger stage
raw Cell Ranger H5 can include CellBender stage
filtered Cell Ranger H5 skips CellBender by default
CellBender H5 skips Cell Ranger and CellBender
h5ad counts starts at processing
processed h5ad starts at validation/annotation/viewer prep
Plan explains every skipped stage
No ROSMAP-specific default appears in custom plan
```

### Agent 8 — HPC/Slurm adapter

Deliver:

```text
packages/flybase_hpc
LocalDryRunAdapter
LocalSlurmAdapter or SshSlurmAdapter
status mapping
cancel
tail logs
Slurm script templates
```

Acceptance:

```text
Dry run renders sbatch commands and scripts
No real submission in dry-run mode
Unit tests cover Slurm output parsing
Array jobs supported
Cancel maps to scancel in real adapter
```

### Agent 9 — SDK stage drivers MVP

Deliver stage drivers for:

```text
validate_input
convert_counts_to_h5ad
qc_metrics
normalization_hvg_pca
neighbors_clustering_umap
marker_annotation
viewer_prep
```

Cell Ranger and CellBender wrappers can be dry-run initially if real binaries are unavailable in CI.

Acceptance:

```text
tiny h5ad counts fixture can run through local processing path
generated analysis h5ad has required fields
generated viewer h5ad validates
artifacts are indexed
```

### Agent 10 — Processing job service

Deliver:

```text
POST /api/processing/jobs
GET /api/processing/jobs/{id}
GET /api/processing/jobs/{id}/events
POST /api/processing/jobs/{id}/decisions
POST /api/processing/jobs/{id}/cancel
job state machine
artifact collection hooks
```

Acceptance:

```text
Can submit dry-run job
Events stream/poll correctly
Job reaches succeeded for local tiny fixture
Failed stage marks job failed with summary
Decisions can be saved and used by next stage
```

### Agent 11 — Viewer package and registry integration

Deliver:

```text
packages/flybase_viewer
adapter around existing Serving/prep_for_cellxgene.py
adapter around build_minimal_umap_sidecar.py
viewer validators
viewer session manager
/api/datasets
/api/datasets/{id}/viewer-session
```

Acceptance:

```text
Processed fixture registers as dataset
Dataset appears in Visualization tab list
Viewer-ready copy passes validation
Existing smoke test can still be run
Gateway mode not used for product dataset list
```

### Agent 12 — Processing UI

Deliver:

```text
Processing tab wizard
upload UI
inspection summary
configuration form
plan review
job monitor
checkpoint UI
results panel
```

Acceptance:

```text
User can upload tiny h5ad + markers
User can inspect input
User can create plan
User can run dry-run/local job
User can see artifacts
User can register/open dataset
```

### Agent 13 — Visualization UI

Deliver:

```text
Visualization tab
dataset cards/table
viewer session launcher
session status handling
embedded/proxied viewer frame or link
fallback messages
```

Acceptance:

```text
Datasets come from API registry
User can open registered dataset
Session status updates
Unauthorized dataset cannot be opened
```

### Agent 14 — Tool contract for future chatbot

Deliver:

```text
/api/tools
OpenAPI/tool descriptions
tool invocation audit table
backend functions for each tool
```

Acceptance:

```text
Every tool maps to typed endpoint
No tool accepts arbitrary command/script
Tool calls enforce project permissions
Tool JSON schemas are generated and tested
```

### Agent 15 — Documentation and runbooks

Deliver:

```text
docs/architecture.md
docs/api.md
docs/sdk.md
docs/hpc_engaging.md
docs/marker_file_format.md
docs/h5ad_contract.md
docs/viewer_contract.md
docs/security.md
docs/runbooks/local_dev.md
docs/runbooks/engaging_deploy.md
docs/runbooks/debugging_failed_jobs.md
```

Acceptance:

```text
New developer can run local smoke path
Engaging deployment steps documented
Known limitations documented
Build_Plan.md links to detailed docs
```

---

## 21. MVP phases

### Phase 0 — Contracts first

Implement:

```text
schemas
models
database
reference config
marker schema
processing plan schema
dataset registry schema
```

Exit criteria:

```text
All schemas tested
No runtime processing yet
```

### Phase 1 — H5AD counts to viewer loop

Implement shortest complete value path:

```text
upload h5ad counts + marker TSV
  -> inspect
  -> configure organism/reference/markers
  -> create plan
  -> run local/dry-run processing on tiny fixture
  -> output annotated h5ad
  -> viewer prep
  -> register dataset
  -> list in Visualization tab
```

Exit criteria:

```text
One tiny fixture completes end-to-end locally
```

### Phase 2 — Real Slurm orchestration

Implement:

```text
Slurm adapter
script rendering
job events
log/artifact collection
cancel/retry
Engaging smoke job
```

Exit criteria:

```text
A small HPC smoke stage runs and reports status
```

### Phase 3 — Cell Ranger / CellBender support

Implement:

```text
FASTQ sample sheet validation
Cell Ranger stage wrapper
CellBender stage wrapper
Slurm arrays
GPU profile
CellBender artifact collection
```

Exit criteria:

```text
Tiny/dev fixtures dry-run; real Engaging test with a small sample if available
```

### Phase 4 — Decision checkpoints

Implement:

```text
PC selection recommendation
cluster resolution recommendation
checkpoint UI
job pause/resume
```

Exit criteria:

```text
Job can pause at n_pcs and resume after user decision
```

### Phase 5 — Robust viewer sessions

Implement:

```text
viewer session manager
access-controlled proxy
idle shutdown
session reuse
native fallback
```

Exit criteria:

```text
Registered dataset opens through platform-controlled viewer session
```

### Phase 6 — Chatbot-ready tools

Implement:

```text
tool schemas
tool invocation audit
tool endpoint tests
```

Exit criteria:

```text
A future chatbot can safely call all processing/viewer actions without new backend architecture
```

---

## 22. Testing strategy

### 22.1 Unit tests

Required areas:

```text
Pydantic schemas
file sniffers
marker validation
gene mapping
reference loading
plan generation
Slurm command rendering
Slurm status parsing
AnnData validators
viewer prep validators
path safety
```

### 22.2 Integration tests

Required flows:

```text
h5ad counts fixture -> plan -> local processing -> dataset registry
processed h5ad fixture -> viewer prep -> dataset registry
bad marker file -> validation errors
missing reference -> plan blocked
filtered Cell Ranger H5 -> CellBender skipped
raw Cell Ranger H5 -> CellBender included if enabled
```

### 22.3 HPC dry-run tests

Dry-run must produce:

```text
run_manifest.json
stage configs
Slurm scripts
expected sbatch commands
artifact expectations
```

### 22.4 HPC smoke tests

On Engaging, run:

```text
small CPU Python smoke job
small GPU availability smoke job if CellBender enabled
viewer smoke test using existing Serving/smoke_test.sh or wrapper
```

### 22.5 Frontend tests

Required UI tests:

```text
Processing wizard renders
Upload progress mocked
Inspection warnings visible
Plan review shows skipped stages
Job monitor shows events
Checkpoint form submits decision
Dataset list renders
Viewer launch handles starting/ready/failed
```

### 22.6 Regression tests for legacy ROSMAP behavior

Add tests that ensure ROSMAP presets still produce expected stage plan shapes. These tests should not require ROSMAP data.

```text
rosmap_tsai_legacy includes expected human snRNA defaults
rosmap_dejager_legacy includes expected human snRNA defaults
custom preset does not inherit ROSMAP marker reference
```

---

## 23. Acceptance criteria for first public MVP

The MVP is acceptable when the following are true:

1. A user can upload a count-level H5AD and marker TSV for a non-ROSMAP dataset.
2. The system inspects the upload and asks for organism/reference/marker choices.
3. The system creates a clear processing plan without ROSMAP-specific assumptions.
4. The user can submit the plan to local dry-run or Engaging Slurm.
5. The job emits events, logs, and artifacts.
6. The output analysis H5AD passes the analysis contract.
7. The viewer H5AD passes the CELLxGENE/Flybase viewer contract.
8. The output dataset is added to the dataset registry.
9. The Visualization tab lists the dataset from the registry.
10. The user can open the dataset in a controlled viewer session.
11. Uploads are immutable and checksummed.
12. Shell execution is isolated to backend-maintained templates.
13. Every stage records provenance.
14. The code has dry-run tests and at least one local end-to-end fixture.

---

## 24. Out of scope for MVP

Do not build these in the first pass unless explicitly assigned:

```text
Full natural-language chatbot UI
Arbitrary code execution by chatbot
User-uploaded reference genome builder
Full multi-tenant billing/quotas
Public marketplace of marker files
Reference atlas model registry
scVI/scANVI/scArches production mapping
ATAC/multiome/spatial processing
Long-term archival storage lifecycle
HIPAA compliance claims
```

Architectural seams should allow these later, but MVP should remain focused.

---

## 25. Known risks and mitigations

### 25.1 ROSMAP-specific leakage

Risk: coding agents reuse human/ROSMAP defaults and accidentally make the platform human-brain-specific.

Mitigation:

```text
custom preset tests must fail if ROSMAP-specific defaults appear
all biological defaults live in preset YAML files
all plans require organism/reference declaration
```

### 25.2 Large upload fragility

Risk: FASTQ uploads fail over unreliable connections.

Mitigation:

```text
resumable/chunked upload
checksums
upload status recovery
start MVP with H5AD/H5 count inputs before FASTQ full production
```

### 25.3 HPC queue and job failures

Risk: long jobs fail or sit in queue.

Mitigation:

```text
clear job states
Slurm ID visibility
stage-level retry
checkpointing where possible
small smoke tests
resource profiles configurable
```

### 25.4 Viewer privacy

Risk: uploaded private datasets exposed through unauthenticated CELLxGENE ports.

Mitigation:

```text
platform-controlled viewer session proxy
loopback binding where possible
project authorization on viewer routes
do not use filesystem gateway as product dataset picker
```

### 25.5 Marker mismatch across species

Risk: user uploads human markers for Drosophila data or symbol/ID namespace mismatch.

Mitigation:

```text
explicit organism and gene namespace
reference-aware gene mapping
mapping report
low mapping block/override
```

### 25.6 Cost and storage growth

Risk: raw FASTQs, intermediate Cell Ranger outputs, and H5AD files consume large storage.

Mitigation:

```text
project quotas later
artifact retention policy
admin cleanup tools
final output checksums
avoid duplicated copies where safe
```

---

## 26. Environment and dependency guidance

### 26.1 Separate environments

Keep separate environments:

```text
api/web dev env
viewer env: lightweight CELLxGENE/anndata
processing env: heavy Python/R/single-cell dependencies
cellbender env: PyTorch/CUDA/CellBender
cellranger binary: external licensed/admin-installed tool
```

### 26.2 Version recording

Every run manifest must record:

```text
flybase_pipeline_sdk version
git commit
python version
R version
scanpy/anndata versions
scDblFinder version
Harmony/harmonypy version
Cell Ranger version if used
CellBender version if used
reference_id and reference checksum/metadata
marker file checksum
```

### 26.3 Conda/module caution

The existing viewer docs warn that environment path issues can cause wrong Python resolution. Stage scripts should invoke known environment binaries by absolute path where possible.

---

## 27. Example run manifest

```json
{
  "run_manifest_version": "flybase_run_manifest_v1",
  "processing_job_id": "job_01H...",
  "processing_plan_id": "plan_01H...",
  "project_id": "proj_...",
  "created_at": "2026-07-06T00:00:00Z",
  "input": {
    "upload_id": "upl_...",
    "input_kind": "h5ad_counts",
    "files": [
      {"artifact_id": "uf_...", "sha256": "...", "relative_path": "raw/input.h5ad"}
    ]
  },
  "biology": {
    "organism": "drosophila",
    "assay": "single_nucleus_rna",
    "reference_id": "ref_drosophila_dm6_custom",
    "gene_id_namespace": "symbol"
  },
  "parameters": {
    "qc": {},
    "normalization": {},
    "n_pcs": "auto",
    "leiden_resolutions": [0.2, 0.5, 1.0]
  },
  "stages": [
    {
      "name": "qc_metrics",
      "status": "pending",
      "stage_config": "slurm/configs/qc_metrics.json",
      "expected_outputs": ["artifacts/qc_metrics.tsv", "artifacts/qc_report.html"]
    }
  ],
  "software": {
    "flybase_pipeline_sdk": "0.1.0",
    "git_commit": "unknown"
  }
}
```

---

## 28. Example processing plan for H5AD counts

```json
{
  "input_kind": "h5ad_counts",
  "organism": "drosophila",
  "assay": "single_nucleus_rna",
  "reference_id": "ref_drosophila_dm6_custom",
  "stages": [
    {"name": "validate_input", "enabled": true},
    {"name": "cellranger_count", "enabled": false, "reason": "input is already count-level H5AD"},
    {"name": "cellbender_remove_background", "enabled": false, "reason": "input is not raw Cell Ranger H5/FASTQ"},
    {"name": "qc_metrics", "enabled": true},
    {"name": "qc_filter", "enabled": true},
    {"name": "doublet_detection", "enabled": true},
    {"name": "normalization_hvg_pca", "enabled": true},
    {"name": "pc_selection_checkpoint", "enabled": true},
    {"name": "batch_integration", "enabled": false, "reason": "no batch key selected"},
    {"name": "neighbors_clustering_umap", "enabled": true},
    {"name": "cluster_resolution_checkpoint", "enabled": true},
    {"name": "marker_annotation", "enabled": true},
    {"name": "viewer_prep", "enabled": true},
    {"name": "register_dataset", "enabled": true}
  ]
}
```

---

## 29. Developer commands

Add these commands as the repo matures:

```bash
# Backend
make api-dev
make api-test
make db-upgrade
make seed-dev

# Frontend
make web-dev
make web-test
make web-build

# SDK
make sdk-test
make sdk-smoke-h5ad
make sdk-plan-fixtures

# HPC
make hpc-dry-run
make hpc-smoke-cpu
make hpc-smoke-gpu

# Viewer
make viewer-validate-fixture
make viewer-smoke

# Full local path
make e2e-local-h5ad
```

---

## 30. Source references used to design this plan

These are not runtime dependencies. They are context for coding agents and reviewers.

- Current viewer repo: `https://github.com/Mabdel-03/Flybase-MantisViewer`
- Current viewer data/serving contract: `https://raw.githubusercontent.com/Mabdel-03/Flybase-MantisViewer/main/spec.md`
- Current viewer serving runbook: `https://raw.githubusercontent.com/Mabdel-03/Flybase-MantisViewer/main/Serving/README.md`
- Current ROSMAP pipeline repo: `https://github.com/Environmental-And-Social-Epigenetics/ROSMAP-SingleNucleusRNAseq`
- CELLxGENE data format requirements: `https://cellxgene.cziscience.com/docs/05__Annotate%20and%20Analyze%20Your%20Data/5_3__Preparing%20Data`
- CELLxGENE large dataset FAQ: `https://cellxgene.cziscience.com/docs/09__Frequently%20Asked%20Questions`
- AnnData on-disk format: `https://anndata.readthedocs.io/en/latest/fileformat-prose.html`
- 10x Cell Ranger count tutorial: `https://www.10xgenomics.com/support/software/cell-ranger/latest/tutorials/cr-tutorial-ct`
- 10x Cell Ranger output docs: `https://www.10xgenomics.com/support/software/cell-ranger/7.2/analysis/outputs/cr-outputs-gex-overview`
- 10x intron mode / include-introns explanation: `https://www.10xgenomics.com/support/software/cell-ranger/7.2/algorithms-overview/cr-gex-algorithm`
- CellBender usage docs: `https://cellbender.readthedocs.io/en/latest/usage/index.html`
- Scanpy preprocessing/clustering tutorial: `https://scanpy.readthedocs.io/en/stable/tutorials/basics/clustering.html`
- Scanpy Harmony integration API: `https://scanpy.readthedocs.io/en/stable/generated/scanpy.external.pp.harmony_integrate.html`
- scDblFinder vignette: `https://www.bioconductor.org/packages/release/bioc/vignettes/scDblFinder/inst/doc/scDblFinder.html`
- MIT ORCD Engaging system docs: `https://orcd-docs.mit.edu/orcd-systems/`
- MIT ORCD requesting resources docs: `https://orcd-docs.mit.edu/running-jobs/requesting-resources/`
- MIT ORCD GPU recipe: `https://orcd-docs.mit.edu/recipes/torch-gpu/`
- Slurm job arrays: `https://slurm.schedmd.com/job_array.html`
- Slurm sbatch: `https://slurm.schedmd.com/sbatch.html`
- tus resumable upload protocol: `https://tus.io/protocols/resumable-upload`

---

## 31. Final instruction to agents

When uncertain, prefer:

```text
explicit plan > hidden automation
configurable species/reference > biological hardcoding
typed backend action > arbitrary command
registry > filesystem scan
dry-run test > untested HPC submission
clear warning > silent assumption
small end-to-end fixture > broad unverified rewrite
```

The first build target is not the full chatbot platform. The first build target is a reliable, species-agnostic H5AD/marker upload -> processing plan -> Slurm/local execution -> annotated H5AD -> viewer registration loop. Once that exists, FASTQ preprocessing and chatbot control become incremental additions rather than new architectures.
