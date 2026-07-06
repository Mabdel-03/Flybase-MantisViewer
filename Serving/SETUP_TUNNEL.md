# Public hosting setup — Cloudflare named tunnel + Access (email-PIN)

This is the **one-time interactive setup** for exposing the cellxgene viewer at a
stable public URL, gated by an email one-time-PIN, always-on across cluster job
restarts. Most of it must be done by **you** (it needs a browser and your own
Cloudflare account) — I can't automate the browser steps.

**Architecture:** collaborators → `https://<your-subdomain>` → Cloudflare edge
(email-PIN gate) → tunnel → `cellxgene` on a cluster compute node. A
[GitHub Pages page](../docs/index.html) just links to that URL.

Already done for you: `~/bin/cloudflared` is installed and verified (the cluster
can reach the Cloudflare edge on TCP/UDP 7844), `1 - Platform/serve/sex/fly_annotated.h5ad`
is prepped, and the [persistent SLURM job](run_persistent_tunnel.sh) is written.

---

## Step 1 — Free Cloudflare account + a free subdomain (zone)

A named tunnel needs a domain **in your Cloudflare account**. Cloudflare gives no
free stable public subdomain, so get one (free) and add it as a zone.

1. Create a free account at <https://dash.cloudflare.com/sign-up> (no card).
2. Get a **free subdomain** and point its DNS at Cloudflare. Easiest options:
   - **DigitalPlat FreeDomain** (<https://domain.digitalplat.org>) → a
     `*.dpdns.org` name, lets you set Cloudflare nameservers.
   - or **js.org**, **EU.org**, or any domain you/the lab already own.
3. In the Cloudflare dashboard: **Add a site**, enter your domain, pick the
   **Free** plan, and set the registrar's nameservers to the two Cloudflare gives
   you. Wait until the zone shows **Active** (usually < 1 hour).

Pick the final hostname you'll use, e.g. `fly-atlas.dpdns.org`. Call it
`<HOSTNAME>` below.

---

## Step 2 — Authorize cloudflared and create the named tunnel

Run these **on a login node** (shares your `$HOME`, has a browser-openable URL).
`cloudflared` is already at `~/bin/cloudflared`.

```bash
# 2a. Authorize — prints a URL; open it in your browser, pick your zone.
#     Writes ~/.cloudflared/cert.pem
~/bin/cloudflared tunnel login

# 2b. Create the tunnel — writes ~/.cloudflared/<UUID>.json and prints the UUID.
~/bin/cloudflared tunnel create cellxgene

# 2c. Route your hostname to this tunnel (creates the DNS record for you).
~/bin/cloudflared tunnel route dns cellxgene <HOSTNAME>
```

Note the **`<UUID>`** printed in 2b (also the filename of the new
`~/.cloudflared/<UUID>.json`).

---

## Step 3 — Drop in the tunnel config

```bash
cd /orcd/data/lhtsai/001/mabdel03/Flybase
source config/paths.sh
mkdir -p ~/.cloudflared
sed -e "s|__TUNNEL_UUID__|<UUID>|g" \
    -e "s|__HOME__|$HOME|g" \
    -e "s|__PUBLIC_HOSTNAME__|<HOSTNAME>|g" \
    -e "s|__CXG_PORT__|${CXG_PORT}|g" \
    "1 - Platform/Serving/cloudflared/config.yml.template" > ~/.cloudflared/config.yml
cat ~/.cloudflared/config.yml      # sanity check
```

Then record your names so the SLURM job and `check_paths` pick them up — add to
`config/paths.local.sh` (gitignored):

```bash
export CXG_TUNNEL_NAME="cellxgene"
export CXG_PUBLIC_HOSTNAME="<HOSTNAME>"
```

---

## Step 4 — Turn on the email one-time-PIN gate (Cloudflare Access)

cellxgene has **no auth of its own** — without this, anyone with the link sees the
data. In the Cloudflare dashboard → **Zero Trust**:

1. **Settings → Authentication → Login methods → add "One-time PIN"**
   (not enabled by default on new accounts — easy to miss).
2. **Access → Applications → Add an application → Self-hosted.**
   - Application domain: `<HOSTNAME>`.
   - Session duration: e.g. 24 hours.
3. **Add a policy:**
   - Action: **Allow**.
   - Rule: **Emails** → list your collaborators' addresses
     (or **Emails ending in** `@mit.edu` for anyone at MIT).
4. Save. Now visiting `<HOSTNAME>` prompts for email → 6-digit PIN → viewer.

---

## Step 5 — Launch the always-on service job

```bash
cd /orcd/data/lhtsai/001/mabdel03/Flybase
source config/paths.sh
check_paths public        # should show CXG_PUBLIC_HOSTNAME = <HOSTNAME>, not CHANGEME

sbatch --export=ALL,REPO_ROOT="$REPO_ROOT" \
       -p "$CXG_SERVICE_PARTITION" \
       -o "$FLY_LOGS/fly_cxg_pub_%j.log" \
       "1 - Platform/Serving/run_persistent_tunnel.sh"
```

Watch it come up:

```bash
squeue -u $USER -n fly_cxg_pub
tail -f "0 - Data Prep/outputs/logs/"fly_cxg_pub_*.log    # look for "cellxgene is serving locally; starting tunnel"
```

Then open `https://<HOSTNAME>` — you should hit the email-PIN gate, then the
viewer. The job re-queues itself across walltime/preemption; the hostname stays
the same, so the link is stable for weeks.

---

## Step 6 — Publish the GitHub Pages landing page

1. Edit [`docs/index.html`](../docs/index.html): replace **both** `CHANGEME.dpdns.org`
   occurrences (the `href` and the visible note) with `<HOSTNAME>`.
2. Push this repo to GitHub and enable Pages:
   **Settings → Pages → Source: Deploy from a branch → `main` / `/docs`**.
3. Your landing page goes live at `https://<user>.github.io/<repo>/`; the
   **"Open the live viewer"** button points at the gated tunnel URL.

> GitHub Pages is static — it only hosts this landing page, never the cellxgene
> backend. The backend always runs on the cluster via the job in Step 5.

---

## Operating notes

- **Stop the service:** `scancel -n fly_cxg_pub` (or the job id). The tunnel and
  viewer go down; the hostname/DNS stay reserved for next time.
- **Brief outages are normal** during a requeue — the page warns about this. The
  URL never changes.
- **RAM:** ~9 GB to load this dataset; the job requests 48 GB (ample).
- **Change who has access:** edit the Access policy in the dashboard — no job
  restart needed.
- **Rotate the link / revoke everyone:** delete the Access application, or
  `~/bin/cloudflared tunnel delete cellxgene` and redo Step 2.
- **Cost:** $0 — free Cloudflare account, free subdomain, free Access (≤ 50 users).
