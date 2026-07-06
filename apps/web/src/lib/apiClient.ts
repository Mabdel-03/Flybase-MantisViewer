// The sole HTTP seam: one function per /api endpoint. Components never fetch
// directly, so the future chatbot tool layer and the UI stay symmetric. Dev-auth
// identity is attached to every request (swapped for real auth later).

import type {
  Dataset,
  JobEvent,
  ProcessingJob,
  ProcessingPlan,
  Reference,
  UploadInspection,
  ViewerSession,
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
      detail = (await res.json()).detail ?? res.statusText;
    } catch {
      detail = res.statusText;
    }
    throw new Error(`${res.status}: ${detail}`);
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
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
    options?: Record<string, unknown>;
  }) => req<ProcessingPlan>("POST", "/api/processing/plans", payload),

  createJob: (processing_plan_id: string) =>
    req<ProcessingJob>("POST", "/api/processing/jobs", { processing_plan_id }),
  getJob: (jobId: string) => req<ProcessingJob>("GET", `/api/processing/jobs/${jobId}`),
  getJobEvents: (jobId: string) =>
    req<{ events: JobEvent[] }>("GET", `/api/processing/jobs/${jobId}/events`),

  listDatasets: () => req<Dataset[]>("GET", "/api/datasets"),
  getDataset: (id: string) => req<Dataset>("GET", `/api/datasets/${id}`),

  openViewerSession: (datasetId: string) =>
    req<ViewerSession>("POST", `/api/datasets/${datasetId}/viewer-session`),
  getViewerSession: (id: string) => req<ViewerSession>("GET", `/api/viewer-sessions/${id}`),
};
