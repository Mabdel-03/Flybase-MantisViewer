# Serving — a self-hosted CELLxGENE browser for the FCA/AFCA fly atlas

Serve the processed FCA/AFCA *Drosophila* whole-body atlas
(`0 - Data Prep/outputs/stage5_annotations/.../fly_annotated_v2.h5ad`, produced by the
sibling `0 - Data Prep` stage) as an interactive **CZ CELLxGENE Annotate** viewer
so collaborators can explore cells, color by genes/metadata, and run live
differential expression.

This is the **self-hosted Annotate** viewer (`cellxgene launch`), *not* the public
CZ CELLxGENE Discover portal. Two consequences:

- **No curation schema needed.** The strict Discover schema (Ensembl IDs, ontology
  term IDs, raw integer counts) applies only to *submitting* to the public portal.
  Self-hosting accepts any reasonable AnnData — we keep the fly **gene symbols**
  (`5-HT1A`, `mt:CoI`) and the **log-normalized** `X` as-is.
- **No built-in auth.** Access control is the network path: an **SSH tunnel**
  (default) or a **Cloudflare named tunnel + Access email-PIN** (optional public).

---

## 1. The two UI modes (read this first)

The default deployment wraps stock CELLxGENE in a dark "sleek" theme **and** a
custom **fast explorer**. There are two views, and knowing which is which avoids
confusion about "missing" features:

| | **Fast explorer** (default landing view) | **Full viewer** (click **"Full viewer"**) |
|---|---|---|
| Renderer | bespoke WebGL UMAP (this repo) | stock CELLxGENE |
| Color / stain by | **metadata only** (cell type, tissue, sex, age, leiden, …) | **metadata _and_ any of ~16k genes** |
| Embeddings | UMAP only | **UMAP, t-SNE, PCA-UMAP** (switchable) |
| Subset / filter | yes (include/exclude on any categorical field) | yes (native lasso/categorical) |
| Differential expression | no | **yes** (on-the-fly Welch t-test) |
| Why | instant pan/zoom/recolor on 566k cells | every CELLxGENE feature |

The fast explorer exists because redrawing 566k points for every recolor is
snappy in the custom WebGL canvas. **Gene coloring, t-SNE/PCA-UMAP, and
differential expression all live in the full viewer** — click the **"Full
viewer"** button in the toolbar (top-left) to switch. A one-line caption under the
toolbar says the same thing in the UI.

If the fast explorer's data sidecar can't load, the viewer **automatically falls
back to the full native viewer** (with a brief banner) — you are never left with a
blank screen.

To skip the fast explorer entirely and serve plain CELLxGENE, set
`CXG_UI_MODE=native` (see §6).

---

## 2. Layout

Everything below lives under the repo's **`1 - Platform/`** directory:

```
1 - Platform/
  Serving/
    setup_cxg_env.sh           create the lightweight `cxg` conda env (cellxgene + gateway)
    prep_for_cellxgene.py      turn an annotated .h5ad into a serve-ready copy
    build_minimal_umap_sidecar.py  build the fast-explorer metadata sidecar
    check_dataset.py           validate a prepped .h5ad (no full load)
    run_cellxgene.sh           SLURM/interactive launcher (single dataset OR gateway)
    smoke_test.sh              one-shot "does it load + serve" check
    run_persistent_tunnel.sh   always-on, self-requeuing cellxgene + Cloudflare tunnel
    SETUP_TUNNEL.md            one-time interactive runbook for a public URL
    cloudflared/config.yml.template  tunnel ingress config template
    flybase_sleek_proxy.py     reverse proxy: injects the dark UI + serves the sidecar
    flybase_cellxgene.py       launcher shim (bytes patch for the Werkzeug stack)
    ui/flybase_theme.{css,js}  repo-tracked dark UI + fast-explorer renderer
    README.md                  this file
  serve/                       prepped, serve-ready .h5ad copies (gitignored), one dir per variant
    v2/fly_annotated_v2.h5ad   the canonical v2 object (default dataset)
    v2/minimal_umap/           the fast-explorer sidecar (built by build_minimal_umap_sidecar.py)
  docs/index.html              GitHub Pages landing page that links to the public URL
```

Config lives in `config/paths.sh` at the **repo root** (shared with `0 - Data Prep`).
See the **config reference** in §6.

---

## 3. One-time setup

Run from the repo root; quote the spaced `1 - Platform` / `0 - Data Prep` paths.

```bash
cd /orcd/data/lhtsai/001/mabdel03/Flybase
source config/paths.sh

# 3a. Build the cxg conda env (cellxgene 1.3.0 + cellxgene-gateway). Idempotent.
bash "1 - Platform/Serving/setup_cxg_env.sh"        # ~a few minutes; --force to recreate

# 3b. Prep the serve-ready v2 copy (originals under 0 - Data Prep/outputs are never touched).
#     Keeps .raw (all ~16k genes browsable), keeps the 3 two-d embeddings, casts X to float32.
python "1 - Platform/Serving/prep_for_cellxgene.py" \
  --in  "0 - Data Prep/outputs/stage5_annotations/combined_scale_dataset/annotate_v2/fly_annotated_v2.h5ad" \
  --out "1 - Platform/serve/v2/fly_annotated_v2.h5ad" \
  --title "FCA/AFCA whole body - v2" \
  --cast-x-float32
#  RAM-constrained? add --drop-raw (loses all-gene browsing; only the 3k HVGs stay).

# 3c. Validate the prepped copy (backed read — does NOT load X into RAM).
"${CXG_ENV}/bin/python" "1 - Platform/Serving/check_dataset.py" "$CXG_DATASET"
#  After a data refresh with a different shape:
#   ... check_dataset.py "$CXG_DATASET" --expected-n-obs N --expected-n-vars M --expected-raw-genes K

# 3d. Build the fast-explorer sidecar (compact metadata arrays the WebGL UI reads).
#     Required when CXG_UI_MODE=sleek and CXG_MINIMAL_RENDERER_ENABLED=true (the default).
"${CXG_ENV}/bin/python" "1 - Platform/Serving/build_minimal_umap_sidecar.py" "$CXG_DATASET" \
  --out-dir "$CXG_MINIMAL_DATA_DIR" \
  --stain-fields "$CXG_STAIN_FIELDS" \
  --subset-fields "$CXG_SUBSET_FIELDS"
#  Only the default UMAP embedding is exported to the sidecar; t-SNE/PCA-UMAP are
#  reached through the full viewer. Fields absent or non-categorical in obs are
#  skipped with a warning (not a crash), so a --obs-profile sleek copy works too.
```

> **⚠ Cluster gotcha.** This account's `~/.bashrc` puts another conda env on
> `PATH`, so `conda activate cxg` + a bare `python`/`pip` can resolve to the wrong
> env. **Invoke env binaries by absolute path** (`${CXG_ENV}/bin/python`,
> `${CXG_ENV}/bin/cellxgene`). All the scripts here already do this.

### Optional: a physically smaller metadata copy

If you want a smaller h5ad (fewer obs columns), make a sleek-profiled copy and set
`CXG_DATASET` to it in `config/paths.local.sh`:

```bash
python "1 - Platform/Serving/prep_for_cellxgene.py" \
  --in  ".../fly_annotated_v2.h5ad" \
  --out "1 - Platform/serve/v2/fly_annotated_v2_sleek.h5ad" \
  --title "FCA/AFCA whole body - v2" --cast-x-float32 --obs-profile sleek
```

Rebuild the sidecar from that copy afterward (the lenient builder skips any
configured field the sleek profile dropped).

---

## 4. Smoke test (recommended before sharing)

A 15-min `mit_quicktest` job that launches the viewer, polls its API, and probes
the endpoints the browser hits on load (`/config`, `/schema`, `/colors`,
`/annotations/obs`, the sidecar assets, and the injected theme):

```bash
sbatch "1 - Platform/Serving/smoke_test.sh"           # tests $CXG_DATASET
# watch the log it prints; look for:  VERDICT: SERVING
```

A `DEGRADED(...)` verdict names the failing endpoint (e.g. `colors=500` ⇒ a bad
`uns` palette; `minimal_schema=404` ⇒ rebuild the sidecar, step 3d).

---

## 5. Launch & connect (private / SSH-tunnel — the default)

### Launch

```bash
source config/paths.sh && mkdir -p "$FLY_LOGS"
sbatch -o "$FLY_LOGS/fly_cxg_%j.out" "1 - Platform/Serving/run_cellxgene.sh"   # single dataset, sleek UI
# native CELLxGENE instead of the sleek wrapper:
CXG_UI_MODE=native sbatch -o "$FLY_LOGS/fly_cxg_%j.out" "1 - Platform/Serving/run_cellxgene.sh"
# a specific dataset:
sbatch -o "$FLY_LOGS/fly_cxg_%j.out" "1 - Platform/Serving/run_cellxgene.sh" single "1 - Platform/serve/sex/fly_annotated.h5ad"
```

> **Log location.** `#SBATCH` directives can't expand `${FLY_LOGS}`, so a **bare**
> `sbatch` writes `fly_cxg_<jobid>.out` in the directory you submit from. Pass
> `-o "$FLY_LOGS/fly_cxg_%j.out"` (as above) to centralize logs under
> `0 - Data Prep/outputs/logs/`. Find the job/node with `squeue -u $USER -n fly_cxg`.

### Connect

The job log prints the exact tunnel command. By default the viewer binds the
node's **loopback** (`CXG_BIND_HOST=127.0.0.1`), so the tunnel uses an SSH
**ProxyJump** that hops the login node and forwards to the compute node's
localhost:

```bash
# on YOUR laptop — copy the exact line from the job log (node name is filled in):
ssh -N -J <you>@orcd-login001.mit.edu -L 5005:localhost:5005 <you>@<node>
# then open:
http://localhost:5005
```

Leave that `ssh` running for the session; Ctrl-C it when done. Because the viewer
is bound to loopback, **only your SSH tunnel can reach it** — no other cluster job
can hit the unauthenticated port.

> **If your site disallows ProxyJump to compute nodes**, set `CXG_BIND_HOST=0.0.0.0`
> and resubmit; the banner then prints the simpler `ssh -N -L 5005:<node>:5005
> <you>@<login>` form. Trade-off: with `0.0.0.0` the port is reachable by other
> jobs on the cluster's internal network, so the tunnel is convenience, not
> isolation. For sharing outside the cluster, use the gated public path (§7).

### All variants behind one URL (gateway)

```bash
sbatch -o "$FLY_LOGS/fly_cxg_%j.out" "1 - Platform/Serving/run_cellxgene.sh" gateway
```

Gateway mode browses **every** `1 - Platform/serve/<variant>/*.h5ad` (it recurses
subdirs) behind one URL, using the **native** CELLxGENE UI (the sleek fast
explorer is single-dataset only). It always binds `0.0.0.0` (cellxgene-gateway
ignores `CXG_BIND_HOST`), reached via the same tunnel. **Note:** it lists *every*
`.h5ad` it finds — keep stale copies (e.g. a `*.pre_*.bak.h5ad`) out of `serve/`
so they don't appear as phantom datasets.

---

## 6. Configuration reference (`config/paths.sh`)

Override any of these in `config/paths.local.sh` (gitignored).

| Variable | Default | Purpose |
|---|---|---|
| `CXG_ENV` | `…/conda_envs/cxg` | the cellxgene serving conda env |
| `CXG_DATASET` | v2 serve copy | the single dataset served (and tested) |
| `FLY_SERVE_DIR` | `1 - Platform/serve` | parent dir gateway mode browses |
| `CXG_PORT` | `5005` | public listener port (proxy in sleek mode) |
| `CXG_INTERNAL_PORT` | `5006` | cellxgene's port behind the sleek proxy |
| `CXG_BIND_HOST` | `127.0.0.1` | interface the viewer binds (loopback = isolated; `0.0.0.0` = node-wide) |
| `CXG_STAGE_LOCAL` | `0` | `1` = copy the dataset (+ sidecar) to node-local scratch before launch (fast reload) |
| `CXG_LOCAL_SCRATCH` | `/scratch` | base dir for `CXG_STAGE_LOCAL` (falls back to `$TMPDIR`/`/tmp`) |
| `CXG_UI_MODE` | `sleek` | `sleek` (themed + fast explorer) or `native` (plain cellxgene) |
| `CXG_UI_PROFILE` | `minimal` | `minimal` enables the WebGL fast explorer; `sleek`/`full` skip it |
| `CXG_MINIMAL_RENDERER_ENABLED` | `true` | toggle the WebGL fast explorer |
| `CXG_MINIMAL_DEFAULT_EMBEDDING` | `umap` | the embedding the fast explorer renders |
| `CXG_MINIMAL_DATA_DIR` | `serve/v2/minimal_umap` | where the sidecar lives |
| `CXG_DEFAULT_COLOR` | `cell_type_v2` | initial stain field |
| `CXG_DEFAULT_LAYOUT` | `X_umap` | initial embedding |
| `CXG_EMBEDDINGS` | `umap,tsne,umap_pca` | embeddings cellxgene exposes (full viewer) |
| `CXG_METADATA_PROFILE` | `sleek` | which metadata groups the themed UI surfaces |
| `CXG_STAIN_FIELDS` / `CXG_SUBSET_FIELDS` | (see file) | fields the fast explorer offers (and the sidecar exports) |
| `CXG_PUBLIC_HOSTNAME`, `CXG_TUNNEL_NAME`, `CXG_SERVICE_PARTITION`, `CLOUDFLARED_BIN` | — | public-tunnel hosting (§7) |

`source config/paths.sh && check_paths` prints these and validates the dataset,
sidecar, and env; `check_paths public` additionally validates the Cloudflare setup.

---

## 7. Public hosting (optional)

A stable `https://<subdomain>` URL gated by an emailed one-time PIN (Cloudflare
Access free tier), always-on across cluster restarts via a self-requeuing job.
**Full runbook: [SETUP_TUNNEL.md](SETUP_TUNNEL.md).** For unpublished data, do
**not** expose a public URL without the email-PIN gate.

---

## 8. Notes, limits, gotchas

- **RAM.** cellxgene loads the whole matrix into memory; `.raw` (566k × ~16k) is
  the driver. With the `float64→float32` cast on `X` (step 3b), peak load is
  **≈ 10–15 GB**. The launchers request **48 GB** (ample; bump only if serving
  several datasets at once via the gateway, or use `--drop-raw` at prep time).
- **First-load latency (important).** The serve copy lives on networked group
  storage that reads at **~24 MB/s**, so cellxgene takes **~12 minutes** to load
  the full v2 object before it answers. This is expected — the launchers wait up to
  20 min for readiness and the banner appears only once it's serving. Two ways to
  cut it:
  - **Stage to node-local scratch** (`CXG_STAGE_LOCAL=1`): a one-time copy to the
    node's `/scratch` (GB/s), after which cellxgene loads in seconds. Best for the
    always-on service (`run_persistent_tunnel.sh`), which reloads on every requeue.
    Override the scratch base with `CXG_LOCAL_SCRATCH`.
  - **`--drop-raw`** at prep time (loses all-gene browsing) shrinks the object.
  Because of this, the **smoke test runs on `mit_normal`** (30-min walltime), not
  `mit_quicktest` (15-min cap is too short for the load).
- **Walltime / partitions.** Account is `mit_general` (no `-A` needed).
  `run_cellxgene.sh` uses `mit_normal` (12 h cap), set to 8 h. For a longer demo
  use `-p mit_preemptable` (2 days, may requeue). The always-on service uses
  `pi_lhtsai`.
- **Differential expression** is a Welch t-test on the log-normalized `X` (launched
  with `--X-approximate-distribution normal`, so no double-log). Exploratory-grade;
  the UI caps each comparison group at ~50k cells, so subsample large selections.
- **Embedding switching / gene coloring / DE are in the full viewer** (§1), not the
  fast explorer.
- **WebGL unavailable** (old browser, some virtual desktops): the fast explorer
  can't run, so the viewer falls back to the full native CELLxGENE UI — still fully
  functional, just without the custom canvas.
- **Big responses.** The sleek proxy **streams** large diffexp/matrix payloads
  (it no longer buffers them whole) and uses a 600 s upstream timeout; raise
  `--timeout-seconds` if a very large DE still trips it.

---

## 9. Troubleshooting

| Symptom | Likely cause → fix |
|---|---|
| Dark screen with an error string, or a "fast explorer unavailable" banner | sidecar missing/stale → rebuild it (step 3d); the viewer falls back to the full native UI meanwhile |
| "error loading cellxgene" in the browser | a bad `uns['<col>_colors']` palette → re-prep (prep prunes orphan/non-categorical palettes); confirm with the smoke test's `/colors` probe |
| Can't color by a gene / no t-SNE / no DE | you're in the fast explorer → click **"Full viewer"** |
| Gateway lists a dataset you didn't expect | a stale `*.h5ad` under `serve/` (e.g. a `.bak`) → move it out of `FLY_SERVE_DIR` |
| `502 Bad Gateway` on a large DE | proxy timed out → raise `flybase_sleek_proxy.py --timeout-seconds` |
| `ssh -L` connects but `localhost:5005` is empty | loopback bind + plain `-L` to the login node won't reach the node's loopback → use the **ProxyJump** form the banner prints, or set `CXG_BIND_HOST=0.0.0.0` |
| Gateway shows no datasets | nothing under `serve/<variant>/*.h5ad` → prep at least one (step 3b) |

---

## 10. Later / production

If this graduates from a demo to a standing lab service: front it with nginx Basic
Auth + HTTPS (or MIT Open OnDemand if available) and run it as a persistent
(preemptable/long-QOS) job. Ask ORCD whether Open OnDemand and long-lived service
jobs are permitted — that determines the cleanest persistence path. The Cloudflare
path in §7 already provides a gated, always-on option today.
