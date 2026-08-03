# Flybase-MantisViewer — interactive viewer platform (Stage 1)

A self-hosted **CZ CELLxGENE Annotate** browser for the FCA/AFCA *Drosophila*
whole-body single-cell atlas (566,254 cells), served from an MIT Engaging (ORCD)
compute node. A collaborator opens a URL and explores the atlas — staining by cell
type and other metadata, subsetting to any group of cells, coloring by gene
expression, switching embeddings, and running on-the-fly differential expression.

This is **Stage 1** of the [Flybase umbrella project](https://github.com/Mabdel-03/Flybase);
the atlas it serves is produced by the sibling `0 - Data Prep` stage.

> **🚧 Platform rebuild in progress (branch `processing_v0`).** This repo is being
> rebuilt into a two-part platform — the viewer below *plus* a dataset-agnostic
> **processing** system (upload → plan → HPC-execute → annotate → register → view).
> The build specification is [`PlatformV0_Plan.md`](PlatformV0_Plan.md); the phased plan and
> rationale are tracked separately. The existing `Serving/` viewer stack documented
> here is **preserved and wrapped**, not replaced. New code lives under
> `apps/` (FastAPI + React), `packages/` (SDK, HPC, viewer, shared), `configs/`
> (species presets, references, Slurm profiles), and `schemas/`. Developer
> commands: see the [`Makefile`](Makefile).

> **Modular processing implemented.** New runs can be automatic, guided, or
> manual; every mode is backed by the same versioned module catalog, resumable
> section checkpoints, bounded parameter sweeps, and preserved diagnostic
> artifacts. Architecture, external-tool setup, APIs, and the ten-screen gallery
> are documented in [`docs/processing.md`](docs/processing.md).

> **Analysis workspace implemented.** Registered processed datasets can now be
> analyzed from the browser with donor-level differential expression, cell-type
> composition, transcription-factor activity, and regulon workflows. The UI,
> typed run contract, resource setup, Slurm execution model, API, and screenshots
> are documented in [`docs/analysis.md`](docs/analysis.md).

> **Two views in one viewer.** The default deployment wraps stock CELLxGENE in a
> dark theme *and* a bespoke **fast WebGL explorer** for instant metadata
> recolor/subset on 566k cells. Gene coloring, t-SNE/PCA-UMAP, and differential
> expression live one click away in the **Full viewer** (native CELLxGENE). If the
> explorer's data sidecar or WebGL is unavailable, the viewer **automatically falls
> back to the full native UI** — never a blank screen. See
> [Serving/README.md §1](Serving/README.md) for the full mode comparison.

---

## What you can do

- Load all **566,254 cells** and pan/zoom a UMAP of the whole atlas.
- **Stain** by `cell_type_v2` (39 canonical types, the default) and by
  `cell_type_v2_broad`, tissue, sex, age, dataset (FCA/AFCA), and Leiden clusters.
- **View different subsets** of the data two ways:
  - *in-viewer* — include/exclude filtering on any categorical field (e.g. only
    head tissue, only female, only a chosen cell type) in the fast explorer; and
  - *gateway mode* — serve several prepped variants behind one URL (see below).
- **Color by any of ~16,000 fly genes** by symbol (via the kept `.raw`), in the
  Full viewer.
- **Switch embeddings** — UMAP, t-SNE, PCA-UMAP (Full viewer).
- **Differential expression** — on-the-fly Welch t-test between two selections
  (Full viewer).

---

## Repo layout

| Path | What it holds |
|------|---------------|
| [`Serving/`](Serving/) | the full serving stack — env setup, data prep, launchers, the dark-UI proxy, the WebGL explorer, smoke test, and the public-tunnel runbook. **Start at [`Serving/README.md`](Serving/README.md).** |
| `serve/` | prepped, serve-ready `.h5ad` copies + the fast-explorer sidecar (**gitignored** — large binaries, not on GitHub). One subdir per variant. |
| [`docs/index.html`](docs/index.html) | a static GitHub Pages landing page that *links* to the public viewer URL (it cannot host the backend). |
| [`docs/analysis.md`](docs/analysis.md) | analysis architecture, data contract, Engaging setup, resources, API, testing, and screenshot gallery. |
| `packages/flybase_analysis_sdk/` | plugin registry, typed specifications, preflight/model compiler, four analysis workers, result normalization, and reusable caches. |
| [`spec.md`](spec.md) | the **data contract** — exactly what object is served and the invariants the viewer relies on. |
| `config/paths.sh` | shared config (env paths, ports, dataset, UI options) — lives at the **umbrella repo root**, one level up; override locally in `config/paths.local.sh`. |

---

## Quickstart (private SSH-tunnel path)

Run from the umbrella repo root; quote the spaced `1 - Platform` / `0 - Data Prep`
paths. Each step links to the detailed runbook.

```bash
cd /orcd/data/lhtsai/001/mabdel03/Flybase
source config/paths.sh

# 1. Build the lightweight `cxg` conda env (cellxgene 1.3.0 + gateway). Idempotent.
bash "1 - Platform/Serving/setup_cxg_env.sh"

# 2. Prep a serve-ready v2 copy (originals under 0 - Data Prep/outputs are untouched).
python "1 - Platform/Serving/prep_for_cellxgene.py" \
  --in  "0 - Data Prep/outputs/stage5_annotations/combined_scale_dataset/annotate_v2/fly_annotated_v2.h5ad" \
  --out "1 - Platform/serve/v2/fly_annotated_v2.h5ad" \
  --title "FCA/AFCA whole body - v2" --cast-x-float32

# 3. Build the fast-explorer metadata sidecar.
"${CXG_ENV}/bin/python" "1 - Platform/Serving/build_minimal_umap_sidecar.py" "$CXG_DATASET" \
  --out-dir "$CXG_MINIMAL_DATA_DIR" \
  --stain-fields "$CXG_STAIN_FIELDS" --subset-fields "$CXG_SUBSET_FIELDS"

# 4. Launch on a compute node, then connect with the SSH tunnel the job log prints.
source config/paths.sh && mkdir -p "$FLY_LOGS"
sbatch -o "$FLY_LOGS/fly_cxg_%j.out" "1 - Platform/Serving/run_cellxgene.sh"   # single dataset, sleek UI
#   then open http://localhost:5005 over the tunnel command from the log.
```

Full detail — flags, the loopback-bind ProxyJump tunnel, local-scratch staging,
the smoke test, and public hosting — is in
**[Serving/README.md](Serving/README.md)** (§3 setup, §4 smoke test, §5 launch,
§7 public). Recommended before sharing: run the smoke test and look for
`VERDICT: SERVING`:

```bash
sbatch -o "$FLY_LOGS/fly_cxg_%j.out" "1 - Platform/Serving/smoke_test.sh"
```

### All variants behind one URL (gateway)

```bash
sbatch -o "$FLY_LOGS/fly_cxg_%j.out" "1 - Platform/Serving/run_cellxgene.sh" gateway
```

Gateway mode browses **every** `serve/<variant>/*.h5ad` behind one URL (native
CELLxGENE UI). It lists *every* `.h5ad` it finds, so keep stale copies out of
`serve/` — see **Datasets** below.

---

## Datasets / variants

- **`serve/v2/fly_annotated_v2.h5ad` — the canonical MVP object.** The hybrid
  FCA + AFCA whole-body atlas re-annotated into the unified `cell_type_v2` schema
  (566,254 cells; `X` float32; `.raw` with 15,992 genes; UMAP/t-SNE/PCA-UMAP). This
  is what the default config serves and what `cell_type_v2`-based coloring expects.
- **`serve/sex/fly_annotated.h5ad` — a pre-v2 *legacy* variant.** It predates the
  v2 annotation work and carries only the legacy `cell_type` labels (**no
  `cell_type_v2`**). Kept for reference; **not** v2-conformant. If you expose it via
  gateway mode, expect legacy-label coloring there, not the `cell_type_v2` default.

> **Gateway footgun — remove stale `*.bak` copies.** Gateway mode lists every
> `.h5ad` under `serve/`, including backups. A stale
> `serve/v2/fly_annotated_v2.pre_minimal_ui.bak.h5ad` (~9.6 GB) currently sits in
> the tree and would appear as a **phantom dataset**; delete it (or move it out of
> `serve/`) before using gateway mode. It is gitignored, so this is a disk/UI
> cleanup, not a git concern.

---

## Requirements & notes

- **Env:** the `cxg` conda env (cellxgene 1.3.0 + cellxgene-gateway, Python 3.11),
  built by `setup_cxg_env.sh`. Kept separate from the heavy processing env.
  ⚠ This account's `~/.bashrc` hardcodes another env on `PATH` — always invoke env
  binaries by **absolute path** (`${CXG_ENV}/bin/...`); the scripts already do.
- **RAM:** cellxgene loads the whole matrix; peak ≈ **10–15 GB** with the float32
  cast on `X`. The launchers request 48 GB.
- **First-load latency:** the serve copy lives on networked group storage
  (~24 MB/s), so cellxgene takes **~12 min** to load the v2 object before it
  answers (the launchers wait up to 20 min). Set `CXG_STAGE_LOCAL=1` to stage to
  node-local scratch and cut the reload to seconds.
- **Auth:** cellxgene has **no built-in auth**. Access control is the network
  path — an **SSH tunnel** (default; the tunnel *is* the access control) or an
  optional **Cloudflare named tunnel + Access email-PIN** for a public URL
  ([Serving/SETUP_TUNNEL.md](Serving/SETUP_TUNNEL.md)). For unpublished data, do
  not expose a public URL without the email-PIN gate.
- **Landing page:** `docs/index.html` ships with a `CHANGEME.dpdns.org`
  placeholder — set `CXG_PUBLIC_HOSTNAME` and update the page before publishing
  the public path. (Irrelevant to the private SSH-tunnel demo.)
- **Smoke test covers single mode** (`CXG_DATASET`); gateway enumeration is
  verified by launching and inspecting the UI.

---

## Pointers

- **[spec.md](spec.md)** — the data contract (object served, invariants, resource
  envelope, access modes, acceptance milestones).
- **[Serving/README.md](Serving/README.md)** — the full runbook (the two UI modes,
  setup, smoke test, launch/connect, config reference, public hosting,
  troubleshooting).
- **[Serving/SETUP_TUNNEL.md](Serving/SETUP_TUNNEL.md)** — one-time interactive
  setup for a gated public URL.
- **[Flybase umbrella repo](https://github.com/Mabdel-03/Flybase)** — the
  four-stage project and the submodule workflow.
