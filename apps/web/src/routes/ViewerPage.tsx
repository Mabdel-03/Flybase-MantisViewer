import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/apiClient";
import type { ViewerSession } from "../lib/types";
import { AssistantPanel } from "../components/AssistantPanel";

/**
 * Full-screen, dedicated viewer page (`/view/:datasetId`).
 *
 * On mount it opens (or reuses) a viewer session for the dataset — which launches
 * a CELLxGENE process serving THAT dataset's data and makes it the active origin —
 * then polls until ready and embeds the live viewer (`/cxg/`) full-viewport. The
 * assistant opens as a sidebar that pushes the UMAP iframe aside, with an X to
 * dismiss it (iframe auto-resizes) and the assistant button to bring it back.
 */
export function ViewerPage() {
  const { datasetId } = useParams<{ datasetId: string }>();
  const [assistantOpen, setAssistantOpen] = useState(false);
  const dataset = useQuery({
    queryKey: ["dataset", datasetId],
    queryFn: () => api.getDataset(datasetId!),
    enabled: !!datasetId,
  });

  const [initialSession, setInitialSession] = useState<ViewerSession | undefined>();
  const [openError, setOpenError] = useState<Error | null>(null);
  const [openAttempt, setOpenAttempt] = useState(0);
  const opened = useRef("");

  useEffect(() => {
    if (datasetId) {
      const requestKey = `${datasetId}:${openAttempt}`;
      if (opened.current === requestKey) return;
      opened.current = requestKey;
      setInitialSession(undefined);
      setOpenError(null);
      api.openViewerSession(datasetId)
        .then(setInitialSession)
        .catch(setOpenError);
    }
  }, [datasetId, openAttempt]);

  const sessionId = initialSession?.viewer_session_id;
  const poll = useQuery({
    queryKey: ["viewer-session", sessionId],
    queryFn: () => api.getViewerSession(sessionId!),
    enabled: !!sessionId,
    refetchInterval: (query) => (query.state.data?.status === "ready" ? 8000 : 2000),
  });

  const session = poll.data ?? initialSession;
  const ready = session?.status === "ready";
  const failed = session?.status === "failed";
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

      <div style={{ flex: "1 1 auto", display: "flex", overflow: "hidden" }}>
        <div style={{ flex: "1 1 auto", position: "relative", minWidth: 0 }}>
          {openError && (
            <Centered>
              <div className="panel stack" style={{ maxWidth: 560 }}>
                <b style={{ color: "var(--fly-danger)" }}>Could not open the viewer</b>
                <span className="muted">{openError.message}</span>
                <button onClick={() => setOpenAttempt((value) => value + 1)}>Retry</button>
              </div>
            </Centered>
          )}
          {!openError && isDryRun && (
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
                <button onClick={() => setOpenAttempt((value) => value + 1)}>Retry viewer start</button>
              </div>
            </Centered>
          )}
          {!openError && !isDryRun && !ready && !failed && (
            <Centered>
              <div className="stack" style={{ alignItems: "center", gap: 10 }}>
                <div className="muted">Starting the CELLxGENE viewer for this dataset…</div>
                <div className="muted" style={{ fontSize: 12 }}>
                  A large atlas can take a few minutes to load; small datasets are seconds.
                </div>
              </div>
            </Centered>
          )}
          {!openError && !isDryRun && failed && (
            <Centered>
              <div className="panel stack" style={{ maxWidth: 560 }}>
                <div className="row" style={{ gap: 8 }}>
                  <span className="tag warn">failed</span>
                  <b>Viewer process could not start</b>
                </div>
                <p className="muted" style={{ margin: 0 }}>
                  The CELLxGENE viewer process exited unexpectedly. Check that cellxgene is
                  installed and the dataset is valid, then try reopening.
                </p>
              </div>
            </Centered>
          )}
          {!openError && !isDryRun && ready && (
            <iframe
              title="viewer"
              src="/cxg/"
              style={{ position: "absolute", inset: 0, width: "100%", height: "100%", border: "none" }}
            />
          )}
        </div>
        {assistantOpen && (
          <ViewerSidebar onClose={() => setAssistantOpen(false)} datasetId={datasetId} />
        )}
      </div>
    </div>
  );
}

/** Sidebar-hosted assistant on the viewer page — inline, pushes the UMAP. */
function ViewerSidebar({ onClose, datasetId }: { onClose: () => void; datasetId?: string }) {
  return (
    <div
      className="assistant-sidebar"
      style={{
        width: "min(400px, 42vw)",
        flex: "0 0 auto",
        display: "flex",
        flexDirection: "column",
        borderLeft: "1px solid var(--fly-border)",
        background: "var(--fly-panel)",
      }}
    >
      <AssistantPanel
        open={true}
        onClose={onClose}
        datasetId={datasetId}
        variant="sidebar"
      />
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
