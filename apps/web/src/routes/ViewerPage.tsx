import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api } from "../lib/apiClient";
import type { ViewerSession } from "../lib/types";
import { AssistantPanel } from "../components/AssistantPanel";

/**
 * Full-screen, dedicated viewer page (`/view/:datasetId`).
 *
 * On mount it opens (or reuses) a viewer session for the dataset — which launches
 * a CELLxGENE process serving THAT dataset's data and makes it the active origin —
 * then polls until ready and embeds the live viewer (`/cxg/`) full-viewport. Exit
 * via the Back link returns to the dataset dashboard.
 */
export function ViewerPage() {
  const { datasetId } = useParams<{ datasetId: string }>();
  const [assistantOpen, setAssistantOpen] = useState(false);
  const dataset = useQuery({
    queryKey: ["dataset", datasetId],
    queryFn: () => api.getDataset(datasetId!),
    enabled: !!datasetId,
  });

  const opened = useRef(false);
  const open = useMutation({ mutationFn: () => api.openViewerSession(datasetId!) });

  useEffect(() => {
    if (datasetId && !opened.current) {
      opened.current = true;
      open.mutate();
    }
  }, [datasetId]);

  const sessionId = open.data?.viewer_session_id;
  const poll = useQuery({
    queryKey: ["viewer-session", sessionId],
    queryFn: () => api.getViewerSession(sessionId!),
    enabled: !!sessionId,
    refetchInterval: (query) => (query.state.data?.status === "ready" ? 8000 : 2000),
  });

  const session = poll.data ?? open.data;
  const ready = session?.status === "ready";
  const isDryRun = (session?.slurm_id ?? "").startsWith("dryrun-");

  return (
    <div style={{ height: "100vh", display: "flex", flexDirection: "column", background: "var(--fly-bg)" }}>
      <div
        className="row"
        style={{
          justifyContent: "space-between",
          padding: "10px 16px",
          borderBottom: "1px solid var(--fly-border)",
          flex: "0 0 auto",
        }}
      >
        <div className="row" style={{ gap: 14 }}>
          <Link to="/" className="tag" style={{ textDecoration: "none", padding: "6px 12px" }}>
            ← Datasets
          </Link>
          <b>{dataset.data?.name ?? "Viewer"}</b>
          {dataset.data && (
            <span className="muted" style={{ fontSize: 13 }}>
              {dataset.data.organism} · {dataset.data.n_obs.toLocaleString()} cells
            </span>
          )}
        </div>
        <div className="row">
          <button className="assistant-toggle" onClick={() => setAssistantOpen((value) => !value)}>
            <span>✦</span> Assistant
          </button>
          <span className={`tag ${ready ? "ok" : "warn"}`}>{session?.status ?? "opening…"}</span>
        </div>
      </div>

      <div style={{ flex: "1 1 auto", position: "relative" }}>
        {open.error && (
          <Centered>
            <span style={{ color: "var(--fly-danger)" }}>{String(open.error)}</span>
          </Centered>
        )}
        {!open.error && isDryRun && (
          <Centered>
            <div className="panel stack" style={{ maxWidth: 560 }}>
              <div className="row" style={{ gap: 8 }}>
                <span className="tag warn">stub</span>
                <b>Session authorized — no live viewer origin</b>
              </div>
              <p className="muted" style={{ margin: 0 }}>
                This dataset has no live CELLxGENE process (dry-run launcher). Access control and the session
                lifecycle work; a live origin is launched when the process viewer is enabled.
              </p>
            </div>
          </Centered>
        )}
        {!open.error && !isDryRun && !ready && (
          <Centered>
            <div className="stack" style={{ alignItems: "center", gap: 10 }}>
              <div className="muted">Starting the CELLxGENE viewer for this dataset…</div>
              <div className="muted" style={{ fontSize: 12 }}>
                A large atlas can take a few minutes to load; small datasets are seconds.
              </div>
            </div>
          </Centered>
        )}
        {!open.error && !isDryRun && ready && (
          // Live viewer served at ROOT (/cxg/) so cellxgene's relative assets resolve;
          // the platform reverse-proxies them to this dataset's active origin.
          <iframe
            title="viewer"
            src="/cxg/"
            style={{ position: "absolute", inset: 0, width: "100%", height: "100%", border: "none" }}
          />
        )}
      </div>
      <AssistantPanel open={assistantOpen} onClose={() => setAssistantOpen(false)} datasetId={datasetId} />
    </div>
  );
}

function Centered({ children }: { children: React.ReactNode }) {
  return (
    <div
      style={{
        position: "absolute",
        inset: 0,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 24,
      }}
    >
      {children}
    </div>
  );
}
