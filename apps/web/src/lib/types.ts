// Hand-written response shapes for the endpoints the UI consumes. The full set of
// object schemas is generated from schemas/*.schema.json into ./generated/models.ts
// by scripts/gen_ts_types.sh (npm run gen:types); these narrow views are what the
// components need and keep the app compiling before codegen runs.

export interface Reference {
  reference_id: string;
  display_name: string;
  organism: string;
  build: string;
  active: boolean;
}

export interface UploadInspection {
  input_kind: string;
  organism_guess: string;
  n_obs: number | null;
  n_vars: number | null;
  embeddings: string[];
  count_layer_candidates: string[];
  requires_user_fields: string[];
  needs_processing: boolean;
  warnings: string[];
  errors: string[];
}

export interface PlanStage {
  stage_id: string;
  name: string;
  enabled: boolean;
  reason: string;
  resources?: { profile: string; cpus: number; mem_gb: number; time_minutes: number } | null;
}

export interface PlanDecision {
  decision_key: string;
  mode: string;
  default_value: unknown;
}

export interface ProcessingPlan {
  processing_plan_id: string;
  preset_id: string;
  status: string;
  organism: string;
  assay: string;
  stages: PlanStage[];
  decisions: PlanDecision[];
}

export interface ProcessingJob {
  processing_job_id: string;
  processing_plan_id: string;
  status: string;
  current_stage: string | null;
  failure_summary: string | null;
}

export interface JobEvent {
  timestamp: string;
  level: string;
  stage: string | null;
  message: string;
}

export interface Dataset {
  dataset_id: string;
  name: string;
  organism: string;
  assay: string;
  status: string;
  n_obs: number;
  n_vars: number;
  default_color: string | null;
  source_processing_job_id: string | null;
  created_at: string;
}

export interface ViewerSession {
  viewer_session_id: string;
  dataset_id: string;
  status: string;
  mode: string;
  slurm_id: string | null;
  proxy_url: string | null;
}
