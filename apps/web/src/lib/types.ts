// Hand-written response shapes for the endpoints the UI consumes. The full set of
// object schemas is generated from schemas/*.schema.json into ./generated/models.ts
// by scripts/gen_ts_types.sh (npm run gen:types); these narrow views are what the
// components need and keep the app compiling before codegen runs.

import type {
  AnalysisEvent as CoreAnalysisEvent,
  AnalysisResource as CoreAnalysisResource,
  AnalysisRun as CoreAnalysisRun,
  Dataset as CoreDataset,
  MetadataAttachment as CoreMetadataAttachment,
} from "./generated/models";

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

export type ExperienceMode = "automatic" | "guided" | "manual";
export type ApprovalPolicy = "automatic" | "pause";

export interface ParameterChoice {
  mode: "fixed" | "sweep";
  value: unknown;
  values: unknown[];
}

export interface ProcessingSection {
  section_id: string;
  module_id: string;
  title: string;
  method_id: string;
  enabled: boolean;
  required: boolean;
  approval_policy: ApprovalPolicy;
  reason: string;
  parameters: Record<string, ParameterChoice>;
  expected_diagnostics: string[];
  estimated_candidates: number;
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
  experience_mode: ExperienceMode;
  catalog_version: string;
  revision: number;
  sections: ProcessingSection[];
  stages: PlanStage[];
  decisions: PlanDecision[];
  compute_estimate: { candidate_count: number; task_count: number; cpu_hours: number; gpu_hours: number; warning: string | null };
  created_at?: string;
  updated_at?: string | null;
  finalized_at?: string | null;
}

export interface ProcessingJob {
  processing_job_id: string;
  processing_plan_id: string;
  status: string;
  current_stage: string | null;
  failure_summary: string | null;
  current_section_id: string | null;
  awaiting_decision_id: string | null;
  result_dataset_id: string | null;
  execution_backend: string;
}

export interface JobEvent {
  timestamp: string;
  level: string;
  stage: string | null;
  message: string;
}

export interface CatalogParameter {
  key: string;
  label: string;
  description: string;
  options: unknown[];
  default: unknown;
  sweepable: boolean;
  advanced: boolean;
}

export interface CatalogMethod {
  method_id: string;
  label: string;
  description: string;
  stage_names: string[];
  parameters: CatalogParameter[];
  tool_id: string | null;
  available: boolean;
  unavailable_reason: string | null;
}

export interface CatalogModule {
  module_id: string;
  title: string;
  description: string;
  order: number;
  required: boolean;
  scientific: boolean;
  applicable: boolean;
  methods: CatalogMethod[];
  diagnostics: { key: string; label: string; kind: string }[];
  resource_profile: string;
  runner: string;
  output_validator: string;
  artifact_collector: string;
  recommendation_rule: string;
}

export interface ProcessingCatalog {
  catalog_version: string;
  max_sweep_candidates: number;
  input_kind: string;
  metadata_columns: string[];
  modules: CatalogModule[];
  tools: { tool_id: string; available: boolean; executable: string | null; version: string | null; reason: string | null }[];
}

export interface ProcessingArtifact {
  artifact_id: string;
  section_id: string | null;
  candidate_id: string | null;
  kind: string;
  display_name: string;
  mime_type: string | null;
  metadata: Record<string, unknown>;
  retention_class: string;
  size_bytes: number;
  preview_url: string;
  download_url: string;
}

export interface ProcessingDecision {
  processing_decision_id: string;
  processing_job_id: string;
  section_id: string;
  kind: string;
  status: string;
  prompt: string;
  options: { option_id: string; label: string; parameters: Record<string, unknown>; score: number; output_artifact_id: string | null }[];
  recommended_option_id: string | null;
  recommendation: { selector?: string; score?: number; confidence?: number; reason?: string; score_breakdown?: Record<string, unknown> };
  selected_option_id: string | null;
}

export interface ProcessingTask {
  processing_task_run_id: string;
  section_id: string;
  stage_name: string;
  candidate_id: string | null;
  status: string;
  parameters: Record<string, unknown>;
  metrics: Record<string, unknown>;
  attempt?: number;
  slurm_jobs?: { slurm_id?: string; job_id?: string; state?: string }[];
  failure_summary?: string | null;
}

export interface SweepCandidate {
  processing_sweep_candidate_id: string;
  section_id: string;
  parameters: Record<string, unknown>;
  status: string;
  score: number | null;
  score_breakdown: Record<string, unknown>;
  output_artifact_id: string | null;
}

export interface Dataset extends Pick<CoreDataset,
  "dataset_id" | "name" | "organism" | "assay" | "status" | "n_obs" | "n_vars" |
  "default_color" | "source_processing_job_id" | "created_at"
> {
  status: NonNullable<CoreDataset["status"]>;
  n_obs: number;
  n_vars: number;
  default_color: string | null;
  source_processing_job_id: string | null;
  analysis_profile?: AnalysisProfile;
}

export interface ViewerSession {
  viewer_session_id: string;
  dataset_id: string;
  status: string;
  mode: string;
  slurm_id: string | null;
  proxy_url: string | null;
}

export interface AssistantToolCall {
  name: string;
  label: string;
  arguments?: Record<string, unknown>;
  result: Record<string, unknown>;
}

export interface AssistantResponse {
  message_id: string;
  answer: string;
  tool_calls: AssistantToolCall[];
  mode: "openrouter" | "fallback";
  model: string | null;
  provider_error?: string;
  suggestions: string[];
  context: { page: string | null; dataset_id: string | null; map_context?: Record<string, unknown> };
  reasoning?: string | null;
  planner?: Record<string, unknown> | null;
  critic?: Record<string, unknown> | null;
  pending_approval?: { approval_id: string; tool_name: string } | null;
}

export interface AssistantProgressEvent {
  type: "started" | "plan" | "tool_start" | "tool_result" | "approval_required" | "complete" | "response" | "error";
  name?: string;
  label?: string;
  arguments?: Record<string, unknown>;
  result?: Record<string, unknown>;
  plan?: Record<string, unknown>;
  approval_id?: string;
  message?: string;
  tool_count?: number;
  response?: AssistantResponse & { message_id?: string };
}

export interface GeneBag {
  gene_bag_id: string;
  dataset_id: string | null;
  name: string;
  description: string;
  genes: string[];
  source: string;
  created_at: string;
}

export type AnalysisType = "deg" | "cell_type_proportion" | "tf_activity" | "regulon";

export interface AnalysisCapability {
  type: AnalysisType;
  title: string;
  description: string;
  requires_counts: boolean;
  resource_kind: string | null;
  default_profile: string;
  stages: string[];
  result_views: string[];
  min_samples: number;
}

export interface ProfileField {
  name: string;
  kind: "numeric" | "categorical" | "string" | "unknown";
  missing_count: number;
  unique_count: number;
  values: string[];
}

export interface CountSource {
  name: string;
  shape: number[];
  dtype: string;
  integer_like: boolean;
}

export interface AnalysisProfile {
  analysis_h5ad_available: boolean;
  organism: string;
  gene_id_namespace?: string;
  fingerprint?: string;
  n_obs: number;
  n_vars: number;
  count_sources: CountSource[];
  valid_count_sources: string[];
  obs_fields: ProfileField[];
  sample_key_candidates: string[];
  cell_type_key_candidates: string[];
  cell_type_values: string[];
  errors: string[];
}

export interface MetadataAttachment extends Pick<CoreMetadataAttachment,
  "metadata_attachment_id" | "dataset_id" | "display_name" | "key_column" | "created_at"
> {
  profile: { key: string; row_count: number; fields: ProfileField[] };
}

export type AnalysisResource = Pick<CoreAnalysisResource,
  "analysis_resource_id" | "name" | "kind" | "organism" | "gene_id_namespace" | "version" | "status"
>;

export interface FieldRef {
  source: "obs" | "metadata";
  column: string;
}

export interface AnalysisFilter {
  field: FieldRef;
  operator: "eq" | "not_eq" | "in" | "not_in" | "gte" | "lte" | "between" | "not_missing";
  value?: unknown;
}

export interface AnalysisRunSpec {
  dataset_id: string;
  analysis_type: AnalysisType;
  name?: string;
  mapping: {
    count_source: string | null;
    sample_key: string;
    cell_type_key: string;
    metadata_attachment_id?: string;
    metadata_key?: string;
  };
  model: {
    variable: FieldRef;
    variable_kind: "auto" | "continuous" | "categorical";
    variable_transform: "none" | "zscore" | "log1p";
    contrast?: { reference: string; levels: string[] };
    covariates: FieldRef[];
    categorical_references: Record<string, string>;
    type_overrides: Record<string, "continuous" | "categorical">;
    filters: AnalysisFilter[];
    stratify_by?: FieldRef;
    strata: string[];
    interactions: { left: FieldRef; right: FieldRef }[];
    selected_cell_types: string[];
    missing_policy: "complete_case";
    scale_continuous_covariates: boolean;
    fdr_threshold: number;
  };
  options:
    | { type: "deg"; min_cells_per_sample: number; min_samples_per_group: number; min_gene_total_count: number }
    | { type: "cell_type_proportion"; test_variability: boolean; min_samples: number; mcmc_seed: number }
    | { type: "tf_activity"; resource_id?: string; method: "mlm"; min_targets: number; min_samples: number }
    | { type: "regulon"; mode: "build" | "reuse"; resource_id?: string; cache_id?: string; pool_size: number; num_workers: number; min_samples: number };
}

export interface CheckMessage {
  code: string;
  message: string;
  field: string | null;
}

export interface PreflightReport {
  valid: boolean;
  errors: CheckMessage[];
  warnings: CheckMessage[];
  summary: Record<string, string | number | boolean>;
  stages: { name: string; profile: string }[];
  cache_hits: { analysis_cache_id: string; kind: string }[];
}

export interface AnalysisRun extends Omit<CoreAnalysisRun,
  "analysis_type" | "spec" | "slurm_jobs" | "result_summary"
> {
  analysis_type: AnalysisType;
  status: NonNullable<CoreAnalysisRun["status"]>;
  spec: AnalysisRunSpec;
  slurm_jobs: { stage: string; slurm_id: string; array_spec?: string }[];
  result_summary: Record<string, number>;
}

export interface AnalysisEvent extends Omit<CoreAnalysisEvent, "payload"> {
  payload: Record<string, unknown>;
}

export interface AnalysisArtifact {
  artifact_id: string;
  kind: string;
  display_name: string;
  size_bytes: number;
  sha256: string | null;
}

export interface AnalysisCacheSummary {
  analysis_cache_id: string;
  dataset_id: string;
  source_analysis_run_id: string | null;
  kind: string;
  created_at: string;
  manifest: Record<string, unknown>;
}

export interface AnalysisResults {
  columns: string[];
  rows: Record<string, string | number | null>[];
  total: number;
}
