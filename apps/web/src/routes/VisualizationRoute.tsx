import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../lib/apiClient";
import type { Dataset } from "../lib/types";

/** The dataset dashboard. Cards link to the full-screen viewer page. */
export function VisualizationRoute() {
  const { data: datasets, isLoading, error } = useQuery({
    queryKey: ["datasets"],
    queryFn: api.listDatasets,
    refetchInterval: 5000,
  });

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
          <DatasetCard key={d.dataset_id} dataset={d} />
        ))}
      </div>
    </div>
  );
}

function DatasetCard({ dataset }: { dataset: Dataset }) {
  const queryClient = useQueryClient();
  const archive = useMutation({
    mutationFn: () => api.archiveDataset(dataset.dataset_id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["datasets"] }),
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
      <div className="row" style={{ gap: 8 }}>
        <Link
          to={`/view/${dataset.dataset_id}`}
          className="primary"
          style={{ flex: 1, textAlign: "center", textDecoration: "none", padding: "8px 14px", borderRadius: 6, color: "#001", fontWeight: 600 }}
        >
          Open in viewer
        </Link>
        <button
          onClick={() => { if (window.confirm(`Archive “${dataset.name}”?`)) archive.mutate(); }}
          disabled={archive.isPending}
          title="Hide this dataset from the active registry"
        >
          {archive.isPending ? "Archiving…" : "Archive"}
        </button>
      </div>
      {archive.error && <span className="small" style={{ color: "var(--fly-danger)" }}>{String(archive.error)}</span>}
    </div>
  );
}
