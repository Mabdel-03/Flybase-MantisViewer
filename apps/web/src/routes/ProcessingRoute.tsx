import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api } from "../lib/apiClient";
import type { ExperienceMode, UploadInspection } from "../lib/types";

const modes: { id: ExperienceMode; title: string; eyebrow: string; description: string; detail: string }[] = [
  { id: "automatic", title: "Full automation", eyebrow: "Let Flybase decide", description: "Build and run a complete recommended workflow.", detail: "Rules select safe defaults and sweep candidates while every diagnostic is still saved." },
  { id: "guided", title: "Guided review", eyebrow: "Recommended", description: "Start from a complete plan and approve each section.", detail: "Change methods or parameters up front, then inspect evidence as the run progresses." },
  { id: "manual", title: "Manual configuration", eyebrow: "Blank scientific slate", description: "Add only the processing sections you want.", detail: "Required validation and output plumbing stay protected; every scientific choice is yours." },
];

export function ProcessingRoute() {
  const navigate = useNavigate();
  const [mode, setMode] = useState<ExperienceMode | null>(null);
  const [localPath, setLocalPath] = useState("");
  const [uploadId, setUploadId] = useState<string | null>(null);
  const [inspection, setInspection] = useState<UploadInspection | null>(null);
  const [organism, setOrganism] = useState("drosophila");
  const [presetId, setPresetId] = useState("generic_drosophila_scRNA");
  const [referenceId, setReferenceId] = useState("");
  const references = useQuery({ queryKey: ["references"], queryFn: api.listReferences });
  const catalog = useQuery({
    queryKey: ["processing-catalog", inspection?.input_kind, uploadId],
    queryFn: () => api.getProcessingCatalog(inspection?.input_kind ?? "unknown", undefined, uploadId ?? undefined),
    enabled: Boolean(inspection),
  });

  const inspect = useMutation({
    mutationFn: async () => {
      const upload = await api.createUpload(localPath);
      const result = await api.inspectUpload(upload.upload_id);
      return { uploadId: upload.upload_id, result };
    },
    onSuccess: ({ uploadId: id, result }) => {
      setUploadId(id); setInspection(result);
      if (result.organism_guess && result.organism_guess !== "unknown") setOrganism(result.organism_guess);
    },
  });

  const createWorkflow = useMutation({
    mutationFn: async () => {
      const plan = await api.createPlan({
        upload_id: uploadId!, organism, preset_id: presetId,
        reference_id: referenceId || undefined, experience_mode: mode!,
      });
      if (mode === "automatic") {
        const job = await api.createJob(plan.processing_plan_id);
        return { route: `/processing/runs/${job.processing_job_id}` };
      }
      return { route: `/processing/plans/${plan.processing_plan_id}` };
    },
    onSuccess: ({ route }) => navigate(route),
  });

  if (!mode) {
    return (
      <div className="stack processing-page">
        <div className="processing-heading">
          <div><span className="eyebrow">New processing run</span><h2>How involved would you like to be?</h2>
            <p className="muted compact">Every option produces the same auditable plan, diagnostics, and reproducible outputs.</p></div>
        </div>
        <div className="experience-grid">
          {modes.map((item, index) => (
            <button key={item.id} className={`experience-card ${item.id === "guided" ? "recommended" : ""}`} onClick={() => setMode(item.id)}>
              <span className="experience-number">0{index + 1}</span>
              <span className="eyebrow">{item.eyebrow}</span>
              <strong>{item.title}</strong><span>{item.description}</span><small>{item.detail}</small>
              <span className="choose-line">Choose {item.title.toLowerCase()} →</span>
            </button>
          ))}
        </div>
        <div className="processing-promise"><span>✓</span><div><b>Nothing becomes a black box.</b><small>Diagnostic figures, parameters, logs, and recommendations are preserved in every mode.</small></div></div>
      </div>
    );
  }

  return (
    <div className="stack processing-page">
      <div className="processing-heading between row">
        <div><span className="eyebrow">{modes.find((item) => item.id === mode)?.title}</span><h2>Register and inspect your dataset</h2>
          <p className="muted compact">Flybase adapts the available sections to the detected input contract.</p></div>
        <button onClick={() => { setMode(null); setInspection(null); }}>Change experience</button>
      </div>
      {!inspection ? (
        <section className="panel processing-panel stack">
          <div className="stage-title"><span>1</span><div><h3>Dataset source</h3><p>Register an existing server-side directory for this Engaging deployment.</p></div></div>
          <label className="field-label stack"><span>Absolute dataset path</span>
            <input aria-label="Absolute dataset path" placeholder="/orcd/data/.../upload" value={localPath} onChange={(event) => setLocalPath(event.target.value)} /></label>
          <div className="wizard-actions"><span className="muted small">H5AD, Cell Ranger H5, CellBender H5, and GEX FASTQ bundles</span>
            <button className="primary" disabled={!localPath || inspect.isPending} onClick={() => inspect.mutate()}>{inspect.isPending ? "Inspecting…" : "Register & inspect →"}</button></div>
          <ErrorMessage error={inspect.error} />
        </section>
      ) : (
        <>
          <section className="panel processing-panel stack">
            <div className="stage-title"><span>2</span><div><h3>Inspection complete</h3><p>Confirm the biological context before the plan is compiled.</p></div></div>
            <div className="inspection-facts">
              <Fact label="Input" value={inspection.input_kind.replaceAll("_", " ")} />
              <Fact label="Cells" value={inspection.n_obs?.toLocaleString() ?? "Pending quantification"} />
              <Fact label="Genes" value={inspection.n_vars?.toLocaleString() ?? "Pending quantification"} />
              <Fact label="Embeddings" value={inspection.embeddings.join(", ") || "None detected"} />
            </div>
            {inspection.warnings.length > 0 && <div className="message-list warning">{inspection.warnings.map((warning) => <div key={warning}>{warning}</div>)}</div>}
            <div className="form-grid">
              <label className="field-label stack"><span>Organism</span><select aria-label="Organism" value={organism} onChange={(event) => setOrganism(event.target.value)}><option value="drosophila">Drosophila</option><option value="human">Human</option><option value="mouse">Mouse</option></select></label>
              <label className="field-label stack"><span>Starting preset</span><select aria-label="Starting preset" value={presetId} onChange={(event) => setPresetId(event.target.value)}><option value="generic_drosophila_scRNA">Generic Drosophila scRNA</option><option value="custom">Neutral custom</option><option value="rosmap_tsai_legacy">ROSMAP legacy</option></select></label>
              <label className="field-label stack"><span>Reference</span><select aria-label="Reference" value={referenceId} onChange={(event) => setReferenceId(event.target.value)}><option value="">No reference required</option>{references.data?.filter((ref) => ref.organism === organism).map((ref) => <option key={ref.reference_id} value={ref.reference_id}>{ref.display_name}</option>)}</select></label>
              <div className="capability-summary"><span className="muted small">Available modules</span><b>{catalog.data?.modules.filter((module) => module.applicable).length ?? "—"}</b><small>{catalog.data?.tools.filter((tool) => tool.available).length ?? 0} external tools detected</small></div>
            </div>
          </section>
          <div className="wizard-actions"><button onClick={() => setInspection(null)}>← Back</button>
            <button className="primary" disabled={createWorkflow.isPending || inspection.errors.length > 0} onClick={() => createWorkflow.mutate()}>{createWorkflow.isPending ? "Compiling…" : mode === "automatic" ? "Build & run automatically →" : `Create ${mode} plan →`}</button></div>
          <ErrorMessage error={createWorkflow.error} />
        </>
      )}
    </div>
  );
}

function Fact({ label, value }: { label: string; value: string }) { return <div><span>{label}</span><b>{value}</b></div>; }
function ErrorMessage({ error }: { error: unknown }) { return error ? <div className="inline-error">{String(error)}</div> : null; }
