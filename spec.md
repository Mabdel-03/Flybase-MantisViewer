# Spec — Interactive CELLxGENE browser for the FCA/AFCA whole-body atlas (v2)

**Status:** for alignment + agent context · **Audience:** collaborator + their coding agents · **Runtime:** MIT Engaging (ORCD) cluster

This document defines **what** to build and the **exact data object** to serve. It
deliberately stays at the objective + data-contract level: the *how* (script
internals, flag tuning) is left to your agents, with a proven reference
implementation already in this repo to draw from (see §5).

---

## 1. Objective & success criteria

Stand up an interactive, web-based single-cell browser — **CZ CELLxGENE Annotate**
(the self-hosted `cellxgene launch` viewer) — served from an **Engaging compute
node**, exposing one cell-type-annotated *Drosophila* whole-body object so a few
collaborators can explore it in a browser.

A collaborator should be able to:
- open a URL and load all **566,254 cells**;
- **color by gene expression** (any of ~16,000 fly genes by symbol);
- **color by metadata** — primarily `cell_type_v2`, plus tissue / sex / age /
  dataset / cluster;
- **switch embeddings** (UMAP, t-SNE, PCA-UMAP);
- **run on-the-fly differential expression** between two selected cell groups.

**Success =** a collaborator opens the viewer over the chosen access path and can
do all of the above on the full object, with `cell_type_v2` as the default
annotation, in an acceptably responsive UI.

**Out of scope:** re-processing or re-annotating the data; the strict CZ CELLxGENE
*Discover* curation schema (Ensembl IDs / ontology terms / raw counts — **not**
needed for self-hosting); spatial or multimodal views; building a custom frontend.

---

## 2. The data contract (load-bearing — read carefully)

**Object to serve (do not modify the original):**

```
0 - Data Prep/outputs/stage5_annotations/combined_scale_dataset/annotate_v2/fly_annotated_v2.h5ad
```

Full path on Engaging:
`/orcd/data/lhtsai/001/mabdel03/Flybase/0 - Data Prep/outputs/stage5_annotations/combined_scale_dataset/annotate_v2/fly_annotated_v2.h5ad`
(**17.2 GB on disk**, AnnData / HDF5).

### What's in it

| Field | Value | Notes for the viewer |
|---|---|---|
| **Shape (`X`)** | 566,254 cells × 3,000 HVGs | the matrix the viewer renders |
| **`X` storage** | **dense, `float64`** | ⚠ RAM driver — see §3; cast to `float32` in prep |
| **`X` values** | log1p-normalized **then scaled to max=10** | `uns['fly_input_mode'].is_log1p=True`, `uns['fly_scale'].max_value=10.0`. **Not counts.** |
| **`.raw`** | sparse CSR, 566,254 × **15,992 genes**, `float32` (358M nnz) | the full gene set; **keep it** so all genes are searchable, not just the 3k HVGs |
| **Gene names** | fly **symbols** (`128up`, `5-HT1A`, `mt:CoI`) | var index — **not** Ensembl/FBgn. No ID mapping needed. |
| **Primary annotation** | **`cell_type_v2` (39 types)**, `cell_type_v2_broad` (14) | ⭐ the canonical labels for this object — make `cell_type_v2` the default coloring |
| **Annotation confidence** | `cell_type_v2_fine_low_confidence` (bool), `cell_type_v2_fine` (33) | expose as filterable metadata |
| **Legacy labels** | `cell_type` (163), `cell_type_atlas` (163), `afca_annotation` (163), `afca_annotation_broad` (17), `fca_annotation` (108) | keep available, but secondary to `cell_type_v2` |
| **Covariates** | `dataset` {AFCA 369k, FCA 197k}, `tissue` {head 290k, body 276k}, `sex` {female, male, mix}, `age` {5,30,50,70 d}, `sex_age` (9) | colorable/filterable metadata |
| **Clusters** | `leiden_res0_2` (27), `leiden_res0_5` (36), `leiden_res1` (53) | colorable metadata |
| **QC** | `n_genes_by_counts`, `total_counts`, `pct_counts_mt`, `log1p_*` | numeric metadata |
| **Embeddings (obsm)** | **2-d (keep):** `X_umap`, `X_tsne`, `X_umap_pca` · **50-d (drop):** `X_pca`, `X_harmony` | the viewer only plots 2-d; 50-d ones render as a meaningless slice |
| **Color palettes (uns)** | `cell_type_v2_broad_colors`, `cell_type_colors`, `sex_colors`, `age_colors`, `tissue_colors`, `leiden_*_colors` | reuse for stable, consistent UI colors |

This is the **hybrid FCA + AFCA whole-body** object (two source datasets merged and
re-annotated into the unified `cell_type_v2` schema), not either atlas alone.

### Invariants the viewer must honor

1. **Treat `X` as log-normalized, not counts.** It is `log1p`+scaled. Differential
   expression and gene coloring must operate on it as normalized values, **not**
   re-log it (in cellxgene Annotate this is the `--X-approximate-distribution
   normal` setting — avoids a silent double-log).
2. **`cell_type_v2` is the default annotation.** Surface it first; keep
   `cell_type_v2_broad` and the legacy label columns available but secondary.
3. **Keep `.raw`** so all ~15,992 genes are searchable, not only the 3,000 HVGs.
4. **Expose only the 2-d embeddings** (`X_umap`, `X_tsne`, `X_umap_pca`).
5. **Gene names are symbols** — no Ensembl mapping required or expected.

---

## 3. Resource envelope

cellxgene Annotate loads the whole object into memory.

- **Naive load ≈ 16–17 GB RAM** (dense `float64` `X` = 13.6 GB + sparse `.raw`
  ≈ 2.9 GB).
- **With a `float64 → float32` cast on `X` ≈ ~10 GB** (the cheapest, safest win;
  no information loss for a `log1p`+scaled matrix).
- **Recommend ≥ 32–48 GB** SLURM memory allocation (headroom for diffexp + the web
  server). The existing service scripts request 48 GB.

Levers if RAM-constrained: cast `X` to float32 (do this regardless); optionally
drop `.raw` (loses all-gene browsing); cellxgene `--backed` mode (slower).

**Walltime / partitions** (account: `mit_general`, no `-A` flag needed):
- per-session / demo: `mit_normal` (12 h) or `mit_quicktest` (15 min, for the
  smoke test);
- always-on service: `pi_lhtsai` (2-day, lab partition — steadier than
  `mit_preemptable`).

---

## 4. Architecture (the shape, not the code)

```
collaborator's browser
        │
        │  (A) private:  ssh -L 5005:<node>:5005   → http://localhost:5005
        │  (B) public :  https://<subdomain>  →  Cloudflare edge (email-PIN gate)
        ▼
   cellxgene Annotate  (Flask, 127.0.0.1:5005)   ← holds fly_annotated_v2.h5ad in RAM
        on an Engaging compute node (SLURM job)
```

- **Engine:** CZ CELLxGENE **Annotate** (`cellxgene launch <h5ad>`), self-hosted.
  Native `.h5ad`, live gene overlay + live Welch-t-test differential expression.
- **Backend host:** an Engaging compute node, inside a SLURM job. Compute nodes
  have no public inbound ports; access is via one of two paths:
  - **(A) Private — SSH tunnel (default).** Account-holders only; the tunnel is the
    access control. Best for quick sessions.
  - **(B) Public — Cloudflare named tunnel + Access email-PIN (optional).** A stable
    `https://` URL gated by an emailed one-time PIN; can be always-on. Cluster
    outbound to the Cloudflare edge (TCP/UDP 7844) is already verified working.
- **GitHub / GitHub Pages is NOT required.** It can only host a static landing page
  that *links* to the viewer — never the backend.

> **As-built note (implementation detail beyond this contract).** The shipped
> default wraps CELLxGENE in a dark "sleek" UI served by a small reverse proxy:
> cellxgene runs on `127.0.0.1:5006` and the proxy listens on `5005`. The proxy
> also injects a **fast WebGL UMAP explorer** for instant metadata recolor on 566k
> cells. The §1 success criteria are all met, but split across two views: the fast
> explorer (metadata staining on UMAP) is the landing view, and **gene-expression
> coloring, t-SNE/PCA-UMAP switching, and differential expression live in the
> "Full viewer"** (one click, the native CELLxGENE UI), with automatic fallback to
> the full viewer if the explorer's sidecar can't load. By default the viewer
> binds the node **loopback** and is reached via an SSH ProxyJump tunnel (genuine
> isolation); set `CXG_BIND_HOST=0.0.0.0` for the simpler `ssh -L 5005:<node>:5005`
> form (port then reachable cluster-internally). Set `CXG_UI_MODE=native` to serve
> plain CELLxGENE with every feature in one view. See `Serving/README.md` §1, §5–6.

---

## 5. Reference implementation to build on

This repo already contains a **working, smoke-tested** viewer pipeline for a
smaller variant of this data. Your agents may **reuse these directly or
reimplement** — they are a proven reference, not a mandate. The **only deltas for
v2** are called out below.

| File | Purpose | Delta for v2 |
|---|---|---|
| `Serving/setup_cxg_env.sh` | builds the `cxg` conda env (cellxgene 1.3.0 + cellxgene-gateway, Python 3.11) at `${CXG_ENV}`. Invoked by **absolute path** — see ⚠ below. | none |
| `Serving/prep_for_cellxgene.py` | writes a serve-ready **copy**: keeps `.raw`, keeps 2-d embeddings, `var_names_make_unique()`, NaN→`"unknown"`. | **add a `float64→float32` cast on `X`**; default annotation = `cell_type_v2` |
| `Serving/run_cellxgene.sh` | SLURM launcher; flags `--X-approximate-distribution normal`, `--max-category-items 200`, `--host`, `--port`. | re-point at the v2 object |
| `Serving/smoke_test.sh` | load-and-serve check: polls `/api/v0.2/config`, asserts `/api/v0.2/schema`. | assert `cell_type_v2` present in schema |
| `Serving/run_persistent_tunnel.sh` + `Serving/SETUP_TUNNEL.md` + `Serving/cloudflared/config.yml.template` | optional always-on public access (Cloudflare named tunnel + Access email-PIN), self-requeuing SLURM job on `pi_lhtsai`. | set `CXG_DATASET` to the v2 object |
| `config/paths.sh` | config vars: `CXG_ENV`, `FLY_SERVE_DIR`, `CXG_PORT` (5005), `CXG_DATASET`, `CLOUDFLARED_BIN`, `CXG_TUNNEL_NAME`, `CXG_PUBLIC_HOSTNAME`, `CXG_SERVICE_PARTITION`. | point `CXG_DATASET` at the v2 serve copy |

See `Serving/README.md` for the full runbook of the existing setup.

> ⚠ **Cluster gotcha (will bite agents):** this account's `~/.bashrc` hardcodes
> another conda env onto `PATH`. `conda activate <env>` + a bare `python`/`pip`
> can silently resolve to the wrong env. **Always invoke env binaries by absolute
> path** (`${CXG_ENV}/bin/cellxgene`, `${CXG_ENV}/bin/python`). The existing
> scripts already do this.

The serving env (`cxg`) is intentionally **separate** from the heavy processing
env (`BatchCorrection_SingleCell`) — the viewer only needs anndata + cellxgene.

---

## 6. Data-prep requirements (what the serve-ready copy must satisfy)

Produce a **copy** of the object for serving (never mutate the original under
`0 - Data Prep/outputs/`). The copy must satisfy:

1. **Unique names** — `var` (gene) and `obs` (cell) indices must be unique
   (cellxgene rejects duplicates). Apply to both `X` and `.raw`.
2. **Keep `.raw`** — so all ~15,992 genes are searchable.
3. **Drop the 50-d embeddings** (`X_pca`, `X_harmony`); keep only `X_umap`,
   `X_tsne`, `X_umap_pca`.
4. **Cast `X` to `float32`** — halves the RAM footprint of the dense matrix; no
   meaningful precision loss for a `log1p`+scaled matrix. *(This is the one prep
   step beyond what the existing script does.)*
5. **NaN categoricals → `"unknown"`** — NaN colors/legends badly.
6. **Do NOT re-normalize `X`** — it is already `log1p`+scaled; leave the values
   untouched and let the viewer treat them as normal-distributed (see §2,
   invariant 1).
7. (Optional) set a UI title in `uns['title']`, e.g. `"FCA/AFCA whole body — v2"`.

`Serving/prep_for_cellxgene.py` implements 1–3, 5, 7 already; v2 adds step 4.

---

## 7. Access & auth

cellxgene Annotate has **no built-in auth**. Pick per audience:

- **Private (default) — SSH tunnel.** Collaborators with Engaging accounts run
  `ssh -L 5005:<node>:5005 <user>@<login>` and open `http://localhost:5005`. The
  tunnel *is* the access control; nothing is exposed publicly. Simplest; right for
  a quick demo to account-holders.
- **Public (optional) — Cloudflare named tunnel + Access email-PIN.** A stable
  `https://<subdomain>` URL; collaborators authenticate with an emailed 6-digit
  PIN (Cloudflare Access free tier, ≤ 50 users; restrict to an email allowlist or
  a domain). Appropriate for **unpublished data shared outside the cluster**.
  Runbook: `Serving/SETUP_TUNNEL.md`.

For unpublished data, **do not** expose a public URL without the email-PIN gate.

---

## 8. Milestones / acceptance

Drive against this ordered checklist; each has a concrete check.

1. **Env ready** — `${CXG_ENV}/bin/cellxgene --version` reports 1.3.0; `cellxgene`,
   `anndata` import from that env (not another).
2. **Serve-ready v2 copy written** — a prepped copy exists with: `X` float32,
   `.raw` kept (15,992 genes), only the 3 two-d embeddings, unique var/obs,
   `cell_type_v2` present. (Inspect with anndata in backed mode.)
3. **Smoke test = SERVING** — launch on `127.0.0.1`, poll `/api/v0.2/config` →
   HTTP 200, and `/api/v0.2/schema` contains **`cell_type_v2`**. Record peak RAM
   (target ≈ 10 GB with the float32 cast). Reference: `Serving/smoke_test.sh`.
4. **Reachable by a collaborator** — over the chosen access path (SSH tunnel or
   gated public URL): the viewer loads, colors by `cell_type_v2`, colors by a gene
   (e.g. `elav`, `repo`), switches embeddings, and runs a DE between two
   selections.
5. **(Optional) Always-on** — persistent self-requeuing service job stays up
   across walltime/preemption; URL stable. Reference:
   `Serving/run_persistent_tunnel.sh`.

---

## 9. Open questions / decisions for the collaborator

- **Access:** private SSH tunnel only, or a public email-PIN-gated URL? (Drives §7
  and whether §8.5 is needed.)
- **Uptime:** per-session (start/stop on demand) or always-on for weeks?
- **Legacy labels:** also surface `cell_type` (163) / `afca_annotation` /
  `fca_annotation` alongside `cell_type_v2`, or hide them to reduce clutter?
- **DE responsiveness:** cellxgene's DE caps each comparison group at ~50k cells —
  on a 566k-cell object, large selections must be subsampled. Acceptable, or do we
  want a pre-subsampled "DE view"?
- **Confidence flags:** default-filter out `cell_type_v2_fine_low_confidence`
  cells, or show all and let users filter?

---

## 10. Provenance & references

- **Data:** hybrid **Fly Cell Atlas (FCA)** + **Aging Fly Cell Atlas (AFCA)**
  whole-body single-cell/nucleus data, re-integrated and re-annotated into the
  unified `cell_type_v2` schema. Source atlases: Li lab; Lu et al., *Science* 2023
  (AFCA). Processing: an adapted ROSMAP *Transcriptomics* Stage-3
  integration→batch-correction→clustering→annotation pipeline (this repo).
- **Object:** `0 - Data Prep/outputs/stage5_annotations/combined_scale_dataset/annotate_v2/fly_annotated_v2.h5ad`.
- **Reference implementation:** `Serving/README.md` (overview),
  `Serving/prep_for_cellxgene.py`, `Serving/run_cellxgene.sh`,
  `Serving/smoke_test.sh`, `Serving/SETUP_TUNNEL.md`, `config/paths.sh`.
- **Engine:** CZ CELLxGENE Annotate — <https://github.com/chanzuckerberg/cellxgene>.
