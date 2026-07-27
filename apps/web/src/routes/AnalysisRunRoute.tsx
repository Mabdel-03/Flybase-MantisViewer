import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../lib/apiClient";
import type { AnalysisRun } from "../lib/types";

const terminal = ["succeeded", "failed", "canceled"];

export function AnalysisRunRoute() {
  const { runId } = useParams<{ runId: string }>();
  const [search, setSearch] = useState("");
  const navigate = useNavigate(); const qc = useQueryClient();
  const run = useQuery({ queryKey: ["analysis-run", runId], queryFn: () => api.getAnalysisRun(runId!), enabled: !!runId, refetchInterval: (query) => terminal.includes(query.state.data?.status ?? "") ? false : 2500 });
  const events = useQuery({ queryKey: ["analysis-events", runId], queryFn: () => api.getAnalysisEvents(runId!), enabled: !!runId, refetchInterval: terminal.includes(run.data?.status ?? "") ? false : 2500 });
  const artifacts = useQuery({ queryKey: ["analysis-artifacts", runId], queryFn: () => api.getAnalysisArtifacts(runId!), enabled: run.data?.status === "succeeded" });
  const results = useQuery({ queryKey: ["analysis-results", runId, search], queryFn: () => api.getAnalysisResults(runId!, search), enabled: run.data?.status === "succeeded" });
  const cancel = useMutation({ mutationFn: () => api.cancelAnalysisRun(runId!), onSuccess: () => qc.invalidateQueries({ queryKey: ["analysis-run", runId] }) });
  const rerun = useMutation({ mutationFn: () => api.rerunAnalysis(runId!), onSuccess: (value) => navigate(`/analysis/runs/${value.analysis_run_id}`) });
  const row = run.data;
  if (run.isLoading) return <div className="panel muted">Loading analysis run…</div>;
  if (!row) return <div className="panel inline-error">Analysis run not found.</div>;
  const done = row.status === "succeeded";
  const plots = artifacts.data?.filter((item) => item.kind === "plot_png").slice(0, 3) ?? [];
  const lastSlurm = row.slurm_jobs[row.slurm_jobs.length - 1];
  return <div className="stack analysis-run-page">
    <div className="run-heading">
      <div className="stack compact-gap"><Link to="/analysis" className="muted">← Analysis</Link><h2>{row.name}</h2><div className="muted">{title(row.analysis_type)} · created {new Date(row.created_at).toLocaleString()}</div></div>
      <span className={`status-pill ${row.status}`}>{row.status}</span>
    </div>

    {!done && <div className="run-layout">
      <section className="panel stack">
        <h3>Run progress</h3>
        <div className="progress-line"><span className={row.status === "queued" ? "active" : "complete"}>1</span><i /><span className={row.status === "running" ? "active" : done ? "complete" : ""}>2</span><i /><span>3</span></div>
        <div className="progress-labels"><span>Queued</span><span>{row.current_stage ? pretty(row.current_stage) : "Analysis"}</span><span>Results</span></div>
        {lastSlurm && <div className="run-detail"><span className="muted">Slurm job</span><code>{lastSlurm.slurm_id}</code>{lastSlurm.array_spec && <span className="tag">array {lastSlurm.array_spec}</span>}</div>}
        {row.failure_summary && <div className="message-list error">{row.failure_summary}</div>}
        {!terminal.includes(row.status) && <button onClick={() => cancel.mutate()} disabled={cancel.isPending}>Cancel run</button>}
      </section>
      <section className="panel stack"><h3>Activity</h3><EventLog events={events.data?.events ?? []} /></section>
    </div>}

    {done && <>
      <div className="result-summary">{Object.entries(row.result_summary).map(([key, value]) => <div key={key}><span>{pretty(key)}</span><b>{Number(value).toLocaleString()}</b></div>)}</div>
      <div className="results-layout">
        <section className="panel stack result-table-panel">
          <div className="row between"><div><h3>Results</h3><span className="muted small">{results.data?.total.toLocaleString() ?? 0} rows</span></div><input aria-label="Search results" placeholder="Search results…" value={search} onChange={(event) => setSearch(event.target.value)} /></div>
          <ResultTable columns={results.data?.columns ?? []} rows={results.data?.rows ?? []} />
        </section>
        <aside className="stack">
          {plots.map((plot) => <section className="panel stack" key={plot.artifact_id}><h3>{plot.display_name}</h3><img className="result-plot" alt={plot.display_name} src={`/api/artifacts/${plot.artifact_id}/download`} /></section>)}
          <section className="panel stack"><h3>Design</h3><Design run={row} /></section>
          <section className="panel stack"><h3>Provenance</h3><Provenance run={row} /></section>
        </aside>
      </div>
      <section className="panel stack">
        <div className="row between"><h3>Downloads and reproducibility</h3><div className="row wrap"><Link className="button-link" to={`/analysis?template=${row.analysis_run_id}`}>Use as template</Link><button onClick={() => rerun.mutate()} disabled={rerun.isPending}>{rerun.isPending ? "Submitting…" : "Rerun unchanged"}</button></div></div>
        <div className="artifact-grid">{artifacts.data?.map((artifact) => <a key={artifact.artifact_id} href={`/api/artifacts/${artifact.artifact_id}/download`}><span><b>{artifact.display_name}</b><small>{formatBytes(artifact.size_bytes)} · {artifact.kind}</small></span><span>↓</span></a>)}</div>
      </section>
    </>}
  </div>;
}

function EventLog({ events }: { events: Awaited<ReturnType<typeof api.getAnalysisEvents>>["events"] }) { return <div className="event-log">{events.map((event) => <div key={event.analysis_event_id}><span className={`event-dot ${event.level}`} /><div><b>{event.message}</b><small>{new Date(event.timestamp).toLocaleTimeString()} {event.stage ? `· ${pretty(event.stage)}` : ""}</small></div></div>)}</div>; }
function ResultTable({ columns, rows }: { columns: string[]; rows: Record<string, string | number | null>[] }) {
  const shown = preferredColumns(columns); const [sort, setSort] = useState<{ column: string; descending: boolean } | null>(null);
  if (!rows.length) return <div className="empty-state muted">No result rows match this search.</div>;
  const sorted = sort ? [...rows].sort((left, right) => compare(left[sort.column], right[sort.column]) * (sort.descending ? -1 : 1)) : rows;
  return <div className="table-scroll"><table className="result-table"><thead><tr>{shown.map((column) => <th key={column}><button onClick={() => setSort({ column, descending: sort?.column === column ? !sort.descending : false })}>{pretty(column)}{sort?.column === column ? (sort.descending ? " ↓" : " ↑") : ""}</button></th>)}</tr></thead><tbody>{sorted.map((row, index) => <tr key={index}>{shown.map((column) => <td key={column}>{formatCell(row[column], column)}</td>)}</tr>)}</tbody></table></div>;
}
function compare(left: string | number | null, right: string | number | null) { if (left === null) return 1; if (right === null) return -1; if (typeof left === "number" && typeof right === "number") return left - right; return String(left).localeCompare(String(right)); }
function Design({ run }: { run: AnalysisRun }) { const spec = run.spec; return <dl className="design-list"><div><dt>Dataset</dt><dd>{spec.dataset_id}</dd></div><div><dt>Variable</dt><dd>{spec.model.variable.column}</dd></div><div><dt>Contrast</dt><dd>{spec.model.contrast ? `${spec.model.contrast.levels.join(", ")} vs ${spec.model.contrast.reference}` : spec.model.variable_transform}</dd></div><div><dt>Covariates</dt><dd>{spec.model.covariates.map((item) => item.column).join(", ") || "None"}</dd></div><div><dt>Interactions</dt><dd>{spec.model.interactions.length || "None"}</dd></div><div><dt>Stratification</dt><dd>{spec.model.stratify_by?.column ?? "None"}</dd></div><div><dt>Cell types</dt><dd>{spec.model.selected_cell_types.join(", ") || "All"}</dd></div><div><dt>FDR</dt><dd>{spec.model.fdr_threshold}</dd></div><div><dt>Missing data</dt><dd>Complete cases</dd></div></dl>; }
function Provenance({ run }: { run: AnalysisRun }) { const options = run.spec.options; const resource = "resource_id" in options ? options.resource_id : undefined; const slurm = run.slurm_jobs[run.slurm_jobs.length - 1]; return <dl className="design-list"><div><dt>Run ID</dt><dd>{run.analysis_run_id}</dd></div><div><dt>Count source</dt><dd>{run.spec.mapping.count_source ?? "Not required"}</dd></div><div><dt>Resource</dt><dd>{resource ?? "None"}</dd></div><div><dt>Scheduler</dt><dd>{slurm ? `Slurm ${slurm.slurm_id}` : "Local"}</dd></div><div><dt>Retries</dt><dd>{run.retry_count ?? 0}</dd></div><div><dt>Manifest</dt><dd>Available in downloads</dd></div></dl>; }
function preferredColumns(columns: string[]) { const order = ["feature", "cell_type", "stratum", "contrast", "effect", "stderr", "statistic", "pvalue", "padj", "n_samples"]; const selected = order.filter((column) => columns.includes(column)); return selected.length ? selected : columns.slice(0, 10); }
function formatCell(value: string | number | null, column: string) { if (value === null) return "—"; if (typeof value === "number" && ["effect", "stderr", "statistic", "pvalue", "padj"].includes(column)) return value < 0.001 && value > 0 ? value.toExponential(2) : value.toFixed(3); return String(value); }
function pretty(value: string) { return value.replaceAll("_", " ").replace(/\b\w/g, (char) => char.toUpperCase()); }
function title(type: string) { return ({ deg: "Differential Expression", cell_type_proportion: "Cell Type Proportion", tf_activity: "Transcription Factor Activity", regulon: "Regulon Analysis" } as Record<string, string>)[type] ?? pretty(type); }
function formatBytes(bytes: number) { if (bytes < 1024) return `${bytes} B`; if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`; return `${(bytes / 1024 ** 2).toFixed(1)} MB`; }
