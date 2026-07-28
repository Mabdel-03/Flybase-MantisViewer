// The sole HTTP seam: one function per /api endpoint. Components never fetch
// directly, so the future chatbot tool layer and the UI stay symmetric. Dev-auth
// identity is attached to every request (swapped for real auth later).

import type {
  Dataset,
  AnalysisArtifact,
  AnalysisCapability,
  AnalysisCacheSummary,
  AnalysisEvent,
  AnalysisProfile,
  AnalysisResource,
  AnalysisResults,
  AnalysisRun,
  AnalysisRunSpec,
  MetadataAttachment,
  PreflightReport,
  JobEvent,
  ExperienceMode,
  ProcessingArtifact,
  ProcessingCatalog,
  ProcessingDecision,
  ProcessingSection,
  ProcessingTask,
  SweepCandidate,
  ProcessingJob,
  ProcessingPlan,
  Reference,
  UploadInspection,
  ViewerSession,
  AssistantResponse,
  GeneBag,
} from "./types";

// Dev identity; overridable so the UI can exercise cross-project behavior.
let devProject = "proj_dev";
let devUser = "user_dev";
export function setDevIdentity(project: string, user: string) {
  devProject = project;
  devUser = user;
}

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: {
      "Content-Type": "application/json",
      "X-Flybase-Project": devProject,
      "X-Flybase-User": devUser,
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    let detail: string;
    try {
      const raw = (await res.json()).detail ?? res.statusText;
      detail = typeof raw === "string" ? raw : JSON.stringify(raw);
    } catch {
      detail = res.statusText;
    }
    throw new Error(`${res.status}: ${detail}`);
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

async function reqForm<T>(path: string, body: FormData): Promise<T> {
  const res = await fetch(path, {
    method: "POST",
    headers: { "X-Flybase-Project": devProject, "X-Flybase-User": devUser },
    body,
  });
  if (!res.ok) {
    const payload = await res.json().catch(() => ({ detail: res.statusText }));
    const detail = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail);
    throw new Error(`${res.status}: ${detail}`);
  }
  return (await res.json()) as T;
}

export const api = {
  health: () => req<{ status: string; version: string }>("GET", "/api/health"),
  listReferences: () => req<Reference[]>("GET", "/api/references"),

  createUpload: (local_path: string) =>
    req<{ upload_id: string; protocol: string; status: string }>("POST", "/api/uploads", {
      local_path,
      upload_protocol: "local_path_dev",
    }),
  inspectUpload: (uploadId: string) =>
    req<UploadInspection>("POST", `/api/uploads/${uploadId}/inspect`),

  validateMarkers: (path: string, organism?: string) =>
    req<{ valid: boolean; n_cell_types: number; n_markers: number; warnings: string[] }>(
      "POST",
      "/api/markers/validate",
      { path, organism },
    ),

  createPlan: (payload: {
    upload_id: string;
    organism?: string;
    assay?: string;
    reference_id?: string;
    preset_id: string;
    experience_mode?: ExperienceMode;
    options?: Record<string, unknown>;
  }) => req<ProcessingPlan>("POST", "/api/processing/plans", payload),

  getProcessingCatalog: (inputKind: string, planId?: string, uploadId?: string) =>
    req<ProcessingCatalog>("GET", `/api/processing/catalog?input_kind=${encodeURIComponent(inputKind)}${planId ? `&plan_id=${encodeURIComponent(planId)}` : ""}${uploadId ? `&upload_id=${encodeURIComponent(uploadId)}` : ""}`),
  getPlan: (planId: string) => req<ProcessingPlan>("GET", `/api/processing/plans/${planId}`),
  updatePlan: (planId: string, revision: number, sections: ProcessingSection[]) =>
    req<ProcessingPlan>("PATCH", `/api/processing/plans/${planId}`, { revision, sections }),
  validatePlan: (planId: string) =>
    req<{ valid: boolean; errors: string[]; compute_estimate: ProcessingPlan["compute_estimate"] }>("POST", `/api/processing/plans/${planId}/validate`),
  finalizePlan: (planId: string) => req<ProcessingPlan>("POST", `/api/processing/plans/${planId}/finalize`),

  createJob: (processing_plan_id: string) =>
    req<ProcessingJob>("POST", "/api/processing/jobs", { processing_plan_id }),
  getJob: (jobId: string) => req<ProcessingJob>("GET", `/api/processing/jobs/${jobId}`),
  getJobEvents: (jobId: string) =>
    req<{ events: JobEvent[] }>("GET", `/api/processing/jobs/${jobId}/events`),
  getJobArtifacts: (jobId: string) =>
    req<ProcessingArtifact[]>("GET", `/api/processing/jobs/${jobId}/artifacts`),
  getJobDecisions: (jobId: string) =>
    req<ProcessingDecision[]>("GET", `/api/processing/jobs/${jobId}/decisions`),
  getJobTasks: (jobId: string) =>
    req<{ tasks: ProcessingTask[]; candidates: SweepCandidate[] }>("GET", `/api/processing/jobs/${jobId}/tasks`),
  resolveProcessingDecision: (jobId: string, decisionId: string, payload: { option_id?: string; use_recommendation?: boolean }) =>
    req<ProcessingJob>("POST", `/api/processing/jobs/${jobId}/decisions/${decisionId}`, { ...payload, selection_source: "user" }),
  cancelJob: (jobId: string) => req<ProcessingJob>("POST", `/api/processing/jobs/${jobId}/cancel`),

  listDatasets: () => req<Dataset[]>("GET", "/api/datasets"),
  getDataset: (id: string) => req<Dataset>("GET", `/api/datasets/${id}`),

  listAnalysisCapabilities: () => req<AnalysisCapability[]>("GET", "/api/analysis/capabilities"),
  getAnalysisProfile: (datasetId: string) =>
    req<AnalysisProfile>("GET", `/api/datasets/${datasetId}/analysis-profile`),
  listMetadata: (datasetId: string) =>
    req<MetadataAttachment[]>("GET", `/api/datasets/${datasetId}/metadata`),
  attachMetadata: (datasetId: string, keyColumn: string, file?: File, localPath?: string) => {
    const body = new FormData();
    body.append("key_column", keyColumn);
    if (file) body.append("file", file);
    if (localPath) body.append("local_path", localPath);
    return reqForm<MetadataAttachment>(`/api/datasets/${datasetId}/metadata`, body);
  },
  listAnalysisResources: (organism?: string) =>
    req<AnalysisResource[]>("GET", `/api/analysis/resources${organism ? `?organism=${encodeURIComponent(organism)}` : ""}`),
  createAnalysisResource: (input: { name: string; organism: string; version: string; geneIdNamespace: string; file: File }) => {
    const body = new FormData();
    body.append("name", input.name); body.append("kind", "tf_network"); body.append("organism", input.organism);
    body.append("version", input.version); body.append("gene_id_namespace", input.geneIdNamespace); body.append("file", input.file);
    return reqForm<AnalysisResource>("/api/analysis/resources", body);
  },
  listAnalysisCaches: (datasetId: string) =>
    req<AnalysisCacheSummary[]>("GET", `/api/analysis/caches?dataset_id=${encodeURIComponent(datasetId)}`),
  preflightAnalysis: (spec: AnalysisRunSpec) =>
    req<PreflightReport>("POST", "/api/analysis/preflight", spec),
  createAnalysisRun: (spec: AnalysisRunSpec) =>
    req<AnalysisRun>("POST", "/api/analysis/runs", { spec }),
  listAnalysisRuns: () => req<AnalysisRun[]>("GET", "/api/analysis/runs"),
  getAnalysisRun: (id: string) => req<AnalysisRun>("GET", `/api/analysis/runs/${id}`),
  getAnalysisEvents: (id: string) =>
    req<{ events: AnalysisEvent[] }>("GET", `/api/analysis/runs/${id}/events`),
  cancelAnalysisRun: (id: string) => req<AnalysisRun>("POST", `/api/analysis/runs/${id}/cancel`),
  rerunAnalysis: (id: string) => req<AnalysisRun>("POST", `/api/analysis/runs/${id}/rerun`),
  getAnalysisResults: (id: string, search = "") =>
    req<AnalysisResults>("GET", `/api/analysis/runs/${id}/results/primary?search=${encodeURIComponent(search)}`),
  getAnalysisArtifacts: (id: string) =>
    req<AnalysisArtifact[]>("GET", `/api/analysis/runs/${id}/artifacts`),

  openViewerSession: (datasetId: string) =>
    req<ViewerSession>("POST", `/api/datasets/${datasetId}/viewer-session`),
  getViewerSession: (id: string) => req<ViewerSession>("GET", `/api/viewer-sessions/${id}`),
  assistantChat: (payload: {
    message: string;
    dataset_id?: string;
    page?: string;
    history?: { role: "user" | "assistant"; content: string }[];
    map_context?: Record<string, unknown>;
  }) =>
    req<AssistantResponse>("POST", "/api/assistant/chat", payload),
  listBags: (datasetId?: string) =>
    req<GeneBag[]>("GET", `/api/bags${datasetId ? `?dataset_id=${encodeURIComponent(datasetId)}` : ""}`),
};
