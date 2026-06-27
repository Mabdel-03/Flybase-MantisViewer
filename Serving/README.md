# Serving — a self-hosted CELLxGENE browser for the AFCA fly atlas

Serve the processed AFCA Drosophila atlas
(`0 - Data Prep/outputs/03_Integrated/<variant>/fly_annotated.h5ad`, produced by the
sibling `0 - Data Prep` half of the repo) as an interactive **CZ CELLxGENE Annotate**
viewer so collaborators can explore cells, color by genes/metadata, and run live
differential expression.

This is the **self-hosted Annotate** viewer (`cellxgene launch`), *not* the public
CZ CELLxGENE Discover portal. Two consequences worth internalizing:

- **No curation schema needed.** The strict Discover schema (Ensembl IDs, ontology
  term IDs, raw integer counts, human/mouse) applies only to *submitting* to the
  public portal. Self-hosting accepts any reasonable AnnData — so we keep the fly
  **gene symbols** (`5-HT1A`, `mt:CoI`) and the **log-normalized** `X` as-is.
- **No built-in auth.** The viewer binds to the compute node only; you reach it
  through an **SSH tunnel**, which doubles as access control (only people who can
  SSH to the cluster can connect). Fine for a small-collaborator demo.

## Layout

Everything below lives under the repo's **`1 - Platform/`** directory:

```
1 - Platform/
  Serving/
    setup_cxg_env.sh        create the lightweight `cxg` conda env (cellxgene + gateway)
    prep_for_cellxgene.py   turn an annotated .h5ad into a serve-ready copy
    run_cellxgene.sh        SLURM/interactive launcher (single dataset OR gateway)
    smoke_test.sh           one-shot "does it load + serve" check
    README.md               this file
    -- public hosting (optional) --
    SETUP_TUNNEL.md         one-time interactive runbook for a public URL
    run_persistent_tunnel.sh  always-on, self-requeuing cellxgene + Cloudflare tunnel
    cloudflared/config.yml.template  tunnel ingress config template
  serve/                    prepped, serve-ready .h5ad copies (gitignored), one dir per variant
  Serving/ui/               repo-tracked dark UI assets injected by the sleek proxy
  Serving/flybase_sleek_proxy.py  local reverse proxy for the modernized viewer
  docs/index.html           GitHub Pages landing page that links to the public URL
```

Config lives in `config/paths.sh` at the **repo root** (shared with `0 - Data Prep`):
`CXG_ENV`, `FLY_SERVE_DIR` (`1 - Platform/serve`), `CXG_PORT` (`5005`), and (for public
hosting) `CXG_DATASET`, `CLOUDFLARED_BIN`, `CXG_TUNNEL_NAME`, `CXG_PUBLIC_HOSTNAME`,
`CXG_SERVICE_PARTITION`. UI controls are `CXG_UI_MODE` (`sleek` by default, or
`native` for unmodified CELLxGENE), `CXG_INTERNAL_PORT` (`5006`), `CXG_DEFAULT_COLOR`
(`cell_type_v2`), and `CXG_METADATA_PROFILE` (`sleek` by default).

## Two ways to reach it

- **Private (SSH tunnel)** — `run_cellxgene.sh`, reach via `ssh -L`. Account-holders
  only, nothing public. Good for quick sessions. (Below.)
- **Public (Cloudflare tunnel)** — `run_persistent_tunnel.sh`, a stable
  `https://…` URL gated by an email one-time-PIN, always-on for weeks, with a
  GitHub Pages landing page. **See [SETUP_TUNNEL.md](SETUP_TUNNEL.md).**

## One-time setup

Run from the repo root; quote the spaced `1 - Platform` / `0 - Data Prep` paths.

```bash
cd /orcd/data/lhtsai/001/mabdel03/Flybase
source config/paths.sh
bash "1 - Platform/Serving/setup_cxg_env.sh"        # builds the cxg env (~few min); idempotent
```

## Prep a dataset (per variant)

Makes a serve-ready **copy** — your `0 - Data Prep/outputs/` originals are never
modified. Keeps `.raw` (all ~16k genes browsable), drops the 30-d
`X_pca`/`X_harmony` embeddings (cellxgene only plots 2-d), and cleans NaN categoricals.

```bash
mkdir -p "1 - Platform/serve/sex"
python "1 - Platform/Serving/prep_for_cellxgene.py" \
  --in  "0 - Data Prep/outputs/03_Integrated/sex/fly_annotated.h5ad" \
  --out "1 - Platform/serve/sex/fly_annotated.h5ad" \
  --title "AFCA - sex"
# RAM-constrained? add --drop-raw  (loses all-gene browsing; only the 3k HVG stay)
```

For the canonical v2 viewer, use the v2 source and write the full serve copy.
This is the default dataset; sleek UI mode hides non-core metadata in the browser:

```bash
python "1 - Platform/Serving/prep_for_cellxgene.py" \
  --in  "0 - Data Prep/outputs/03_Integrated/sweep/scale_dataset/annotate_v2/fly_annotated_v2.h5ad" \
  --out "1 - Platform/serve/v2/fly_annotated_v2.h5ad" \
  --title "FCA/AFCA whole body - v2" \
  --cast-x-float32
```

If you need a physically smaller metadata copy, make an optional sleek-profiled
copy and set `CXG_DATASET` to that path in `config/paths.local.sh`:

```bash
python "1 - Platform/Serving/prep_for_cellxgene.py" \
  --in  "0 - Data Prep/outputs/03_Integrated/sweep/scale_dataset/annotate_v2/fly_annotated_v2.h5ad" \
  --out "1 - Platform/serve/v2/fly_annotated_v2_sleek.h5ad" \
  --title "FCA/AFCA whole body - v2" \
  --cast-x-float32 \
  --obs-profile sleek
```

Repeat for other variants (`no_harmony`, `age`, `dataset`) into
`1 - Platform/serve/<variant>/`.

## Launch

### Single dataset (simplest — the demo)

```bash
sbatch "1 - Platform/Serving/run_cellxgene.sh"                 # serves the v2 object with the sleek dark UI
# or a specific one:
sbatch "1 - Platform/Serving/run_cellxgene.sh" single "1 - Platform/serve/age/fly_annotated.h5ad"
# native CELLxGENE fallback:
CXG_UI_MODE=native sbatch "1 - Platform/Serving/run_cellxgene.sh"
```

### All variants behind one URL (gateway)

```bash
sbatch "1 - Platform/Serving/run_cellxgene.sh" gateway         # browses every 1 - Platform/serve/<variant>/*.h5ad
```

## Connecting from your laptop (SSH tunnel)

The job log (`0 - Data Prep/outputs/Logs/fly_cxg_<jobid>.out`) prints the exact
command, which looks like:

```bash
# in a terminal on YOUR laptop — find <node> in the job log
ssh -N -L 5005:<node>:5005 <you>@<login-node>.mit.edu
# then open in a browser:
http://localhost:5005
```

Leave that `ssh` running for the session; Ctrl-C it when done. Share the two
lines (tunnel command + localhost URL) with each collaborator who has a cluster
account. To find the node and confirm the job is up:

```bash
squeue -u $USER -n fly_cxg
tail -f "0 - Data Prep/outputs/Logs/fly_cxg_<jobid>.out"
```

## Notes, limits, gotchas

- **RAM.** cellxgene loads the whole matrix into memory; `.raw` (566k × ~16k) is
  the driver. Budget ~12–24 GB per simultaneously-open dataset. The launcher
  requests 48 GB — bump `--mem` in `run_cellxgene.sh` if you serve several at once
  via the gateway, or use `--drop-raw` at prep time.
- **Walltime.** `mit_normal` caps at 12h; the job is set to 8h. For a longer demo,
  switch to `-p mit_preemptable` (up to 2 days, but may be requeued).
- **Differential expression** runs as a Welch t-test on the log-normalized `X`
  (launched with `--X-approximate-distribution normal`). It is exploratory-grade,
  not a count-model DE, and the UI caps each comparison group at ~50k cells — on a
  566k-cell atlas, collaborators must subsample large selections before running DE.
- **Account/partition.** Your SLURM account is `mit_general`; the scripts target
  partition `mit_normal`. No `-A` flag is needed.
- **Later / production.** If this graduates from a demo to a standing lab service,
  the next steps are: front it with nginx Basic Auth + HTTPS (or MIT Open OnDemand
  if available) and run it as a persistent (preemptable/long-QOS) job instead of a
  hand-started one. Ask ORCD whether Open OnDemand and long-lived service jobs are
  permitted — that determines the cleanest persistence path.
```
