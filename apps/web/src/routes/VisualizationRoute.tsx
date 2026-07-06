import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api } from "../lib/apiClient";
import type { Dataset, ViewerSession } from "../lib/types";

export function VisualizationRoute() {
  const { data: datasets, isLoading, error } = useQuery({
    queryKey: ["datasets"],
    queryFn: api.listDatasets,
    refetchInterval: 5000,
  });
  const [session, setSession] = useState<ViewerSession | null>(null);

  return (
    <div className="stack">
      <h2 style={{ margin: 0 }}>Datasets</h2>
      <p className="muted" style={{ marginTop: -6 }}>
        Registry-driven — every dataset here was registered by a processing run (never a filesystem scan).
      </p>
      {isLoading && <p className="muted">Loading…</p>}
      {error && <p style={{ color: "var(--fly-danger)" }}>{String(error)}</p>}
      {datasets && datasets.length === 0 && (
        <div className="panel muted">
          No datasets yet. Run a processing job in the <b>Processing</b> tab, then it appears here.
        </div>
      )}
      <div className="grid">
        {datasets?.map((d) => (
          <DatasetCard key={d.dataset_id} dataset={d} onOpen={setSession} />
        ))}
      </div>
      {session && <ViewerPanel session={session} onClose={() => setSession(null)} />}
    </div>
  );
}

function DatasetCard({ dataset, onOpen }: { dataset: Dataset; onOpen: (s: ViewerSession) => void }) {
  const open = useMutation({
    mutationFn: () => api.openViewerSession(dataset.dataset_id),
    onSuccess: onOpen,
  });
  return (
    <div className="panel stack">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <b>{dataset.name}</b>
        <span className={`tag ${dataset.status === "available" ? "ok" : "off"}`}>{dataset.status}</span>
      </div>
      <div className="muted" style={{ fontSize: 13 }}>
        {dataset.organism} · {dataset.assay}
      </div>
      <div className="row muted" style={{ fontSize: 13, gap: 16 }}>
        <span>{dataset.n_obs.toLocaleString()} cells</span>
        <span>{dataset.n_vars.toLocaleString()} genes</span>
      </div>
      <button className="primary" onClick={() => open.mutate()} disabled={open.isPending}>
        {open.isPending ? "Opening…" : "Open in viewer"}
      </button>
      {open.error && <div style={{ color: "var(--fly-danger)", fontSize: 13 }}>{String(open.error)}</div>}
    </div>
  );
}

function ViewerPanel({ session, onClose }: { session: ViewerSession; onClose: () => void }) {
  // Poll the session until ready; a large object can take minutes to load.
  const { data } = useQuery({
    queryKey: ["viewer-session", session.viewer_session_id],
    queryFn: () => api.getViewerSession(session.viewer_session_id),
    initialData: session,
    refetchInterval: (q) => (q.state.data?.status === "ready" ? false : 3000),
  });
  const s = data ?? session;
  return (
    <div className="panel stack" style={{ borderColor: "var(--fly-accent-dim)" }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <b>Viewer session</b>
        <button onClick={onClose}>Close</button>
      </div>
      <div className="row" style={{ gap: 10 }}>
        <span className={`tag ${s.status === "ready" ? "ok" : "warn"}`}>{s.status}</span>
        <span className="muted">{s.mode}</span>
      </div>
      {s.status !== "ready" && (
        <p className="muted">
          Starting the CELLxGENE viewer on a compute node — a large atlas can take several minutes to load
          (node-scratch staging cuts this to seconds).
        </p>
      )}
      {s.proxy_url && (
        <iframe
          title="viewer"
          src={s.proxy_url}
          style={{ width: "100%", height: 520, border: "1px solid var(--fly-border)", borderRadius: 8 }}
        />
      )}
    </div>
  );
}
