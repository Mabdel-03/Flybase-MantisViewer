import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api } from "../lib/apiClient";
import type { ProcessingJob, ProcessingPlan, UploadInspection } from "../lib/types";

type Step = "upload" | "inspect" | "configure" | "plan" | "monitor" | "results";

export function ProcessingRoute() {
  const [step, setStep] = useState<Step>("upload");
  const [localPath, setLocalPath] = useState("");
  const [uploadId, setUploadId] = useState<string | null>(null);
  const [inspection, setInspection] = useState<UploadInspection | null>(null);
  const [organism, setOrganism] = useState("drosophila");
  const [presetId, setPresetId] = useState("generic_drosophila_scRNA");
  const [referenceId, setReferenceId] = useState<string>("");
  const [plan, setPlan] = useState<ProcessingPlan | null>(null);
  const [job, setJob] = useState<ProcessingJob | null>(null);

  const references = useQuery({ queryKey: ["references"], queryFn: api.listReferences });

  const createUpload = useMutation({
    mutationFn: () => api.createUpload(localPath),
    onSuccess: async (u) => {
      setUploadId(u.upload_id);
      const insp = await api.inspectUpload(u.upload_id);
      setInspection(insp);
      if (insp.organism_guess && insp.organism_guess !== "unknown") setOrganism(insp.organism_guess);
      setStep("inspect");
    },
  });

  const createPlan = useMutation({
    mutationFn: () =>
      api.createPlan({
        upload_id: uploadId!,
        organism,
        preset_id: presetId,
        reference_id: referenceId || undefined,
      }),
    onSuccess: (p) => {
      setPlan(p);
      setStep("plan");
    },
  });

  const runJob = useMutation({
    mutationFn: () => api.createJob(plan!.processing_plan_id),
    onSuccess: (j) => {
      setJob(j);
      setStep(j.status === "succeeded" ? "results" : "monitor");
    },
  });

  return (
    <div className="stack">
      <h2 style={{ margin: 0 }}>Process a dataset</h2>
      <Stepper step={step} />

      {step === "upload" && (
        <div className="panel stack">
          <b>1 · Upload</b>
          <p className="muted" style={{ marginTop: -4 }}>
            For the Engaging demo, register an existing server-side path (H5AD counts + a marker TSV).
            FASTQ upload is coming soon.
          </p>
          <input
            placeholder="/absolute/path/to/upload_dir"
            value={localPath}
            onChange={(e) => setLocalPath(e.target.value)}
          />
          <button className="primary" onClick={() => createUpload.mutate()} disabled={!localPath || createUpload.isPending}>
            {createUpload.isPending ? "Registering…" : "Register & inspect"}
          </button>
          <Err e={createUpload.error} />
        </div>
      )}

      {step === "inspect" && inspection && (
        <div className="panel stack">
          <b>2 · Inspection</b>
          <div className="row" style={{ gap: 16, flexWrap: "wrap" }}>
            <Fact k="Detected" v={inspection.input_kind} />
            <Fact k="Cells" v={inspection.n_obs?.toLocaleString() ?? "—"} />
            <Fact k="Genes" v={inspection.n_vars?.toLocaleString() ?? "—"} />
            <Fact k="Embeddings" v={inspection.embeddings.join(", ") || "none"} />
          </div>
          <Warnings items={inspection.warnings} />
          {inspection.errors.length > 0 ? (
            <div style={{ color: "var(--fly-danger)" }}>{inspection.errors.join("; ")}</div>
          ) : (
            <button className="primary" onClick={() => setStep("configure")}>Configure →</button>
          )}
        </div>
      )}

      {step === "configure" && (
        <div className="panel stack">
          <b>3 · Configure</b>
          <label className="stack" style={{ gap: 4 }}>
            <span className="muted">Organism</span>
            <select value={organism} onChange={(e) => setOrganism(e.target.value)}>
              <option value="drosophila">drosophila</option>
              <option value="human">human</option>
              <option value="mouse">mouse</option>
            </select>
          </label>
          <label className="stack" style={{ gap: 4 }}>
            <span className="muted">Preset</span>
            <select value={presetId} onChange={(e) => setPresetId(e.target.value)}>
              <option value="generic_drosophila_scRNA">generic_drosophila_scRNA</option>
              <option value="custom">custom</option>
              <option value="rosmap_tsai_legacy">rosmap_tsai_legacy</option>
            </select>
          </label>
          <label className="stack" style={{ gap: 4 }}>
            <span className="muted">Reference (optional for H5AD counts)</span>
            <select value={referenceId} onChange={(e) => setReferenceId(e.target.value)}>
              <option value="">— none —</option>
              {references.data?.map((r) => (
                <option key={r.reference_id} value={r.reference_id}>{r.display_name}</option>
              ))}
            </select>
          </label>
          <button className="primary" onClick={() => createPlan.mutate()} disabled={createPlan.isPending}>
            {createPlan.isPending ? "Planning…" : "Create plan →"}
          </button>
          <Err e={createPlan.error} />
        </div>
      )}

      {step === "plan" && plan && (
        <div className="panel stack">
          <b>4 · Plan review</b>
          <div className="row" style={{ gap: 10 }}>
            <span className="tag ok">{plan.status}</span>
            <span className="muted">{plan.preset_id} · {plan.organism}</span>
          </div>
          <div className="stack" style={{ gap: 4 }}>
            {plan.stages.map((s) => (
              <div key={s.stage_id} className="row" style={{ justifyContent: "space-between" }}>
                <span className="row" style={{ gap: 8 }}>
                  <span className={`tag ${s.enabled ? "ok" : "off"}`}>{s.enabled ? "on" : "skip"}</span>
                  <code>{s.name}</code>
                </span>
                <span className="muted" style={{ fontSize: 12 }}>{s.reason}</span>
              </div>
            ))}
          </div>
          {plan.decisions.length > 0 && (
            <div className="muted" style={{ fontSize: 13 }}>
              Checkpoints: {plan.decisions.map((d) => d.decision_key).join(", ")}
            </div>
          )}
          <button className="primary" onClick={() => runJob.mutate()} disabled={runJob.isPending}>
            {runJob.isPending ? "Running…" : "Run"}
          </button>
          <Err e={runJob.error} />
        </div>
      )}

      {(step === "monitor" || step === "results") && job && (
        <JobPanel jobId={job.processing_job_id} initial={job} />
      )}
    </div>
  );
}

function JobPanel({ jobId, initial }: { jobId: string; initial: ProcessingJob }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const job = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => api.getJob(jobId),
    initialData: initial,
    refetchInterval: (q) => (["succeeded", "failed", "canceled"].includes(q.state.data?.status ?? "") ? false : 2000),
  });
  const events = useQuery({
    queryKey: ["job-events", jobId],
    queryFn: () => api.getJobEvents(jobId),
    refetchInterval: 2000,
  });
  const j = job.data ?? initial;
  const done = j.status === "succeeded";
  return (
    <div className="panel stack">
      <b>{done ? "7 · Results" : "5 · Run monitor"}</b>
      <div className="row" style={{ gap: 10 }}>
        <span className={`tag ${done ? "ok" : j.status === "failed" ? "warn" : ""}`}>{j.status}</span>
        {j.current_stage && <span className="muted">stage: {j.current_stage}</span>}
      </div>
      {j.failure_summary && <div style={{ color: "var(--fly-danger)" }}>{j.failure_summary}</div>}
      <div className="stack" style={{ gap: 3, maxHeight: 220, overflow: "auto" }}>
        {events.data?.events.map((e, i) => (
          <div key={i} className="row" style={{ gap: 8, fontSize: 13 }}>
            <span className={`tag ${e.level === "error" ? "warn" : "off"}`}>{e.level}</span>
            <span className="muted">{e.message}</span>
          </div>
        ))}
      </div>
      {done && (
        <button className="primary" onClick={() => { qc.invalidateQueries({ queryKey: ["datasets"] }); navigate("/"); }}>
          Open in Visualization →
        </button>
      )}
    </div>
  );
}

function Stepper({ step }: { step: Step }) {
  const steps: Step[] = ["upload", "inspect", "configure", "plan", "monitor", "results"];
  const idx = steps.indexOf(step);
  return (
    <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
      {steps.map((s, i) => (
        <span key={s} className={`tag ${i === idx ? "ok" : i < idx ? "" : "off"}`}>{i + 1}. {s}</span>
      ))}
    </div>
  );
}

function Fact({ k, v }: { k: string; v: string }) {
  return (
    <span className="stack" style={{ gap: 2 }}>
      <span className="muted" style={{ fontSize: 12 }}>{k}</span>
      <b>{v}</b>
    </span>
  );
}

function Warnings({ items }: { items: string[] }) {
  if (!items.length) return null;
  return (
    <div className="stack" style={{ gap: 4 }}>
      {items.map((w, i) => (
        <div key={i} className="row" style={{ gap: 8 }}>
          <span className="tag warn">warn</span>
          <span className="muted" style={{ fontSize: 13 }}>{w}</span>
        </div>
      ))}
    </div>
  );
}

function Err({ e }: { e: unknown }) {
  if (!e) return null;
  return <div style={{ color: "var(--fly-danger)", fontSize: 13 }}>{String(e)}</div>;
}
