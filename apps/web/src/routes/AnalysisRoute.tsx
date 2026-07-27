import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useForm, type UseFormReturn } from "react-hook-form";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../lib/apiClient";
import type {
  AnalysisCapability,
  AnalysisCacheSummary,
  AnalysisFilter,
  AnalysisProfile,
  AnalysisRunSpec,
  AnalysisType,
  Dataset,
  FieldRef,
  MetadataAttachment,
  PreflightReport,
  ProfileField,
} from "../lib/types";

type WizardStep = "dataset" | "analysis" | "configure" | "review";
type PageMode = "new" | "runs";

interface FormValues {
  runName: string;
  sampleKey: string;
  cellTypeKey: string;
  countSource: string;
  metadataAttachmentId: string;
  variableField: string;
  variableKind: "auto" | "continuous" | "categorical";
  variableTransform: "none" | "zscore" | "log1p";
  reference: string;
  comparison: string;
  covariateField: string;
  stratifyField: string;
  interactionField: string;
  fdr: number;
  scaleCovariates: boolean;
  resourceId: string;
  testVariability: boolean;
  regulonMode: "build" | "reuse";
  cacheId: string;
  poolSize: number;
  workers: number;
  minTargets: number;
  degMinCells: number;
  degMinSamples: number;
  degMinGeneCount: number;
}

const defaults: FormValues = {
  runName: "", sampleKey: "", cellTypeKey: "", countSource: "layers/counts",
  metadataAttachmentId: "", variableField: "", variableKind: "auto",
  variableTransform: "none", reference: "", comparison: "", covariateField: "",
  stratifyField: "", interactionField: "", fdr: 0.05, scaleCovariates: true,
  resourceId: "", testVariability: false, regulonMode: "build", cacheId: "",
  poolSize: 50, workers: 20, minTargets: 5,
  degMinCells: 20, degMinSamples: 3, degMinGeneCount: 10,
};

export function AnalysisRoute() {
  const [mode, setMode] = useState<PageMode>("new");
  const [step, setStep] = useState<WizardStep>("dataset");
  const [datasetId, setDatasetId] = useState("");
  const [analysisType, setAnalysisType] = useState<AnalysisType | "">("");
  const [datasetSearch, setDatasetSearch] = useState("");
  const [covariates, setCovariates] = useState<FieldRef[]>([]);
  const [covariateTypes, setCovariateTypes] = useState<Record<string, "auto" | "continuous" | "categorical">>({});
  const [covariateReferences, setCovariateReferences] = useState<Record<string, string>>({});
  const [selectedCellTypes, setSelectedCellTypes] = useState<string[]>([]);
  const [filters, setFilters] = useState<AnalysisFilter[]>([]);
  const [filterField, setFilterField] = useState("");
  const [filterOperator, setFilterOperator] = useState<AnalysisFilter["operator"]>("eq");
  const [filterValue, setFilterValue] = useState("");
  const [report, setReport] = useState<PreflightReport | null>(null);
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const templateLoaded = useRef(false);
  const form = useForm<FormValues>({ defaultValues: defaults });

  const datasets = useQuery({ queryKey: ["datasets"], queryFn: api.listDatasets });
  const capabilities = useQuery({ queryKey: ["analysis-capabilities"], queryFn: api.listAnalysisCapabilities });
  const runs = useQuery({ queryKey: ["analysis-runs"], queryFn: api.listAnalysisRuns, refetchInterval: 5000 });
  const profile = useQuery({
    queryKey: ["analysis-profile", datasetId],
    queryFn: () => api.getAnalysisProfile(datasetId),
    enabled: !!datasetId,
  });
  const metadata = useQuery({
    queryKey: ["metadata", datasetId], queryFn: () => api.listMetadata(datasetId), enabled: !!datasetId,
  });
  const dataset = datasets.data?.find((item) => item.dataset_id === datasetId);
  const resources = useQuery({
    queryKey: ["analysis-resources", dataset?.organism],
    queryFn: () => api.listAnalysisResources(dataset?.organism), enabled: !!dataset,
  });
  const caches = useQuery({
    queryKey: ["analysis-caches", datasetId], queryFn: () => api.listAnalysisCaches(datasetId), enabled: !!datasetId,
  });
  const templateId = searchParams.get("template");
  const template = useQuery({
    queryKey: ["analysis-run-template", templateId], queryFn: () => api.getAnalysisRun(templateId!), enabled: !!templateId,
  });

  useEffect(() => {
    if (!profile.data || templateId) return;
    form.setValue("sampleKey", profile.data.sample_key_candidates[0] ?? "");
    form.setValue("cellTypeKey", profile.data.cell_type_key_candidates[0] ?? "");
    form.setValue("countSource", profile.data.valid_count_sources.includes("layers/counts")
      ? "layers/counts" : profile.data.valid_count_sources[0] ?? "");
  }, [profile.data, templateId]);

  useEffect(() => {
    if (!template.data || templateLoaded.current) return;
    templateLoaded.current = true;
    const spec = template.data.spec;
    setDatasetId(spec.dataset_id); setAnalysisType(spec.analysis_type); setStep("configure");
    setCovariates(spec.model.covariates); setSelectedCellTypes(spec.model.selected_cell_types);
    setCovariateTypes(Object.fromEntries(spec.model.covariates.map((item) => {
      const key = fieldKey(item); return [key, spec.model.type_overrides[key] ?? "auto"];
    })));
    setCovariateReferences(spec.model.categorical_references);
    setFilters(spec.model.filters);
    const options = spec.options;
    form.reset({
      ...defaults, runName: `${template.data.name} copy`, sampleKey: spec.mapping.sample_key,
      cellTypeKey: spec.mapping.cell_type_key, countSource: spec.mapping.count_source ?? "",
      metadataAttachmentId: spec.mapping.metadata_attachment_id ?? "",
      variableField: fieldKey(spec.model.variable), variableKind: spec.model.variable_kind,
      variableTransform: spec.model.variable_transform,
      reference: spec.model.contrast?.reference ?? "", comparison: spec.model.contrast?.levels[0] ?? "",
      stratifyField: spec.model.stratify_by ? fieldKey(spec.model.stratify_by) : "",
      fdr: spec.model.fdr_threshold, scaleCovariates: spec.model.scale_continuous_covariates,
      resourceId: "resource_id" in options ? options.resource_id ?? "" : "",
      testVariability: "test_variability" in options ? options.test_variability : false,
      regulonMode: "mode" in options ? options.mode : "build",
      cacheId: "cache_id" in options ? options.cache_id ?? "" : "",
      poolSize: "pool_size" in options ? options.pool_size : 50,
      workers: "num_workers" in options ? options.num_workers : 20,
      minTargets: "min_targets" in options ? options.min_targets : 5,
      degMinCells: "min_cells_per_sample" in options ? options.min_cells_per_sample : 20,
      degMinSamples: "min_samples_per_group" in options ? options.min_samples_per_group : 3,
      degMinGeneCount: "min_gene_total_count" in options ? options.min_gene_total_count : 10,
    });
  }, [template.data]);

  const chosenMetadata = metadata.data?.find((item) => item.metadata_attachment_id === form.watch("metadataAttachmentId"));
  const fields = useMemo(() => allFields(profile.data, chosenMetadata), [profile.data, chosenMetadata]);
  const variableField = fields.find((field) => field.key === form.watch("variableField"));
  const chosenCapability = capabilities.data?.find((item) => item.type === analysisType);

  const preflight = useMutation({
    mutationFn: (spec: AnalysisRunSpec) => api.preflightAnalysis(spec),
    onSuccess: (value) => { setReport(value); setStep("review"); },
  });
  const submit = useMutation({
    mutationFn: (spec: AnalysisRunSpec) => api.createAnalysisRun(spec),
    onSuccess: (run) => { qc.invalidateQueries({ queryKey: ["analysis-runs"] }); navigate(`/analysis/runs/${run.analysis_run_id}`); },
  });

  function selectDataset(id: string) {
    setDatasetId(id); setAnalysisType(""); setCovariates([]); setCovariateTypes({}); setCovariateReferences({}); setFilters([]); setSelectedCellTypes([]);
    setReport(null); form.reset(defaults); setStep("analysis");
  }

  function selectAnalysis(type: AnalysisType, reasons: string[]) {
    if (reasons.length) return;
    const previousKind = capabilities.data?.find((item) => item.type === analysisType)?.resource_kind;
    const nextKind = capabilities.data?.find((item) => item.type === type)?.resource_kind;
    if (previousKind !== nextKind) form.setValue("resourceId", "");
    if (type !== "regulon") { form.setValue("regulonMode", "build"); form.setValue("cacheId", ""); }
    setAnalysisType(type); setReport(null); setStep("configure");
  }

  function addCovariate() {
    const ref = parseField(form.getValues("covariateField"));
    if (ref && !covariates.some((item) => fieldKey(item) === fieldKey(ref))) {
      setCovariates([...covariates, ref]);
      setCovariateTypes({ ...covariateTypes, [fieldKey(ref)]: "auto" });
    }
    form.setValue("covariateField", "");
  }

  function addFilter() {
    const ref = parseField(filterField);
    if (!ref) return;
    let value: unknown = filterValue;
    if (filterOperator === "in" || filterOperator === "not_in") value = filterValue.split(",").map((item) => item.trim()).filter(Boolean);
    if (filterOperator === "between") value = filterValue.split(",").map((item) => item.trim()).filter(Boolean).slice(0, 2);
    setFilters([...filters, { field: ref, operator: filterOperator, value: filterOperator === "not_missing" ? undefined : value }]);
    setFilterField(""); setFilterValue("");
  }

  function buildSpec(): AnalysisRunSpec | null {
    if (!datasetId || !analysisType) return null;
    const values = form.getValues();
    const variable = parseField(values.variableField);
    if (!variable) return null;
    const attachment = metadata.data?.find((item) => item.metadata_attachment_id === values.metadataAttachmentId);
    const stratify = parseField(values.stratifyField);
    const interaction = parseField(values.interactionField);
    const categorical = values.variableKind === "categorical" || (values.variableKind === "auto" && variableField?.field.kind !== "numeric");
    const common = {
      dataset_id: datasetId, analysis_type: analysisType, name: values.runName || undefined,
      mapping: {
        count_source: analysisType === "cell_type_proportion" ? null : values.countSource,
        sample_key: values.sampleKey, cell_type_key: values.cellTypeKey,
        metadata_attachment_id: attachment?.metadata_attachment_id,
        metadata_key: attachment?.key_column,
      },
      model: {
        variable, variable_kind: values.variableKind, variable_transform: values.variableTransform,
        contrast: categorical && values.reference && values.comparison
          ? { reference: values.reference, levels: [values.comparison] } : undefined,
        covariates, categorical_references: covariateReferences,
        type_overrides: Object.fromEntries(Object.entries(covariateTypes).filter(([, value]) => value !== "auto")) as Record<string, "continuous" | "categorical">,
        filters,
        stratify_by: stratify ?? undefined,
        strata: stratify ? fields.find((item) => item.key === values.stratifyField)?.field.values ?? [] : [],
        interactions: interaction ? [{ left: variable, right: interaction }] : [],
        selected_cell_types: selectedCellTypes, missing_policy: "complete_case" as const,
        scale_continuous_covariates: values.scaleCovariates, fdr_threshold: Number(values.fdr),
      },
    };
    if (analysisType === "deg") return { ...common, options: { type: "deg", min_cells_per_sample: Number(values.degMinCells), min_samples_per_group: Number(values.degMinSamples), min_gene_total_count: Number(values.degMinGeneCount) } };
    if (analysisType === "cell_type_proportion") return { ...common, options: { type: "cell_type_proportion", test_variability: values.testVariability, min_samples: 20, mcmc_seed: 42 } };
    if (analysisType === "tf_activity") return { ...common, options: { type: "tf_activity", resource_id: values.resourceId || undefined, method: "mlm", min_targets: Number(values.minTargets), min_samples: 5 } };
    return { ...common, options: { type: "regulon", mode: values.regulonMode, resource_id: values.resourceId || undefined, cache_id: values.cacheId || undefined, pool_size: Number(values.poolSize), num_workers: Number(values.workers), min_samples: 10 } };
  }

  const filteredDatasets = datasets.data?.filter((item) => item.name.toLowerCase().includes(datasetSearch.toLowerCase())) ?? [];
  const currentSpec = buildSpec();

  return (
    <div className="stack analysis-page">
      <div className="analysis-heading">
        <div>
          <h2 style={{ margin: 0 }}>Analysis</h2>
          <p className="muted compact">Configure reproducible donor-level models and run them on Engaging.</p>
        </div>
        <div className="segmented" aria-label="Analysis page view">
          <button className={mode === "new" ? "selected" : ""} onClick={() => setMode("new")}>New analysis</button>
          <button className={mode === "runs" ? "selected" : ""} onClick={() => setMode("runs")}>Runs</button>
        </div>
      </div>

      {mode === "runs" ? <RunHistory runs={runs.data ?? []} datasets={datasets.data ?? []} /> : (
        <>
          <StepBar step={step} onStep={(target) => canVisit(target, step) && setStep(target)} />

          {step === "dataset" && (
            <section className="panel stack analysis-stage">
              <StageTitle number="1" title="Choose a dataset" detail="Only registered, processed datasets appear here." />
              <input aria-label="Search datasets" placeholder="Search datasets…" value={datasetSearch} onChange={(event) => setDatasetSearch(event.target.value)} />
              <div className="analysis-card-grid">
                {filteredDatasets.map((item) => <DatasetChoice key={item.dataset_id} dataset={item} onChoose={() => selectDataset(item.dataset_id)} />)}
              </div>
              {!datasets.isLoading && filteredDatasets.length === 0 && <Empty>No matching datasets. Process a dataset first.</Empty>}
            </section>
          )}

          {step === "analysis" && dataset && (
            <section className="panel stack analysis-stage">
              <StageTitle number="2" title="Choose an analysis" detail={`Dataset: ${dataset.name}`} />
              {profile.isLoading && <p className="muted">Inspecting analysis metadata…</p>}
              <div className="analysis-card-grid">
                {capabilities.data?.map((capability) => {
                  const reasons = compatibilityReasons(capability, profile.data);
                  return <AnalysisChoice key={capability.type} capability={capability} reasons={reasons} onChoose={() => selectAnalysis(capability.type, reasons)} />;
                })}
              </div>
              <Back onClick={() => setStep("dataset")} />
            </section>
          )}

          {step === "configure" && dataset && profile.data && chosenCapability && (
            <section className="panel stack analysis-stage">
              <StageTitle number="3" title="Configure the model" detail={`${chosenCapability.title} · ${dataset.name}`} />
              <form className="stack" onSubmit={form.handleSubmit(() => currentSpec && preflight.mutate(currentSpec))}>
                <div className="form-grid">
                  <Labeled label="Run name" hint="Optional">
                    <input placeholder={`${chosenCapability.title} · ${dataset.name}`} {...form.register("runName")} />
                  </Labeled>
                  <Labeled label="Sample / donor key">
                    <select {...form.register("sampleKey")} required>{options(profile.data.sample_key_candidates)}</select>
                  </Labeled>
                  <Labeled label="Cell type key">
                    <select {...form.register("cellTypeKey")} required>{options(profile.data.cell_type_key_candidates)}</select>
                  </Labeled>
                  {chosenCapability.requires_counts && <Labeled label="Raw counts">
                    <select {...form.register("countSource")} required>{options(profile.data.valid_count_sources)}</select>
                  </Labeled>}
                </div>

                <MetadataPanel datasetId={datasetId} attachments={metadata.data ?? []} selected={form.watch("metadataAttachmentId")} onSelect={(value) => form.setValue("metadataAttachmentId", value)} />

                <div className="section-divider" />
                <div className="form-grid">
                  <Labeled label="Variable of interest">
                    <select {...form.register("variableField")} required><option value="">Select a field…</option>{fieldOptions(fields)}</select>
                  </Labeled>
                  <Labeled label="Variable type">
                    <select {...form.register("variableKind")}><option value="auto">Detect automatically</option><option value="continuous">Continuous</option><option value="categorical">Categorical</option></select>
                  </Labeled>
                  {(form.watch("variableKind") === "categorical" || (form.watch("variableKind") === "auto" && variableField?.field.kind !== "numeric")) && variableField && (
                    <>
                      <Labeled label="Reference"><select {...form.register("reference")}><option value="">Select…</option>{options(variableField.field.values)}</select></Labeled>
                      <Labeled label="Compare with"><select {...form.register("comparison")}><option value="">Select…</option>{options(variableField.field.values.filter((value) => value !== form.watch("reference")))}</select></Labeled>
                    </>
                  )}
                </div>

                <Labeled label="Covariates" hint="Optional">
                  <div className="row wrap">
                    <select {...form.register("covariateField")} style={{ flex: 1 }}><option value="">Select a field…</option>{fieldOptions(fields.filter((field) => field.key !== form.watch("variableField")))}</select>
                    <button type="button" onClick={addCovariate}>Add</button>
                  </div>
                  {covariates.length > 0 && <ChipList items={covariates.map(fieldKey)} onRemove={(key) => {
                    setCovariates(covariates.filter((item) => fieldKey(item) !== key));
                    const types = { ...covariateTypes }; const references = { ...covariateReferences };
                    delete types[key]; delete references[key]; setCovariateTypes(types); setCovariateReferences(references);
                  }} />}
                </Labeled>

                <details className="advanced-panel">
                  <summary>Advanced options</summary>
                  <div className="stack advanced-content">
                    <div className="form-grid">
                      <Labeled label="Variable transformation"><select {...form.register("variableTransform")}><option value="none">None</option><option value="zscore">Z-score</option><option value="log1p">log(1+x)</option></select></Labeled>
                      <Labeled label="Stratify by"><select {...form.register("stratifyField")}><option value="">Do not stratify</option>{fieldOptions(fields)}</select></Labeled>
                      <Labeled label="Interaction with"><select {...form.register("interactionField")}><option value="">No interaction</option>{covariates.map((item) => <option key={fieldKey(item)} value={fieldKey(item)}>{fieldLabel(fieldKey(item))}</option>)}</select></Labeled>
                      <Labeled label="FDR threshold"><input type="number" min="0.001" max="0.5" step="0.001" {...form.register("fdr", { valueAsNumber: true })} /></Labeled>
                    </div>
                    <label className="check-row"><input type="checkbox" {...form.register("scaleCovariates")} /> Z-score continuous covariates</label>
                    <CovariateSettings covariates={covariates} fields={fields} types={covariateTypes} references={covariateReferences} onType={(key, value) => setCovariateTypes({ ...covariateTypes, [key]: value })} onReference={(key, value) => setCovariateReferences({ ...covariateReferences, [key]: value })} />
                    <FilterBuilder fields={fields} field={filterField} operator={filterOperator} value={filterValue} onField={setFilterField} onOperator={setFilterOperator} onValue={setFilterValue} onAdd={addFilter} />
                    {filters.length > 0 && <ChipList items={filters.map((item, index) => `${index}:${fieldLabel(fieldKey(item.field))} ${item.operator} ${String(item.value ?? "")}`)} onRemove={(key) => setFilters(filters.filter((_, index) => index !== Number(key.split(":", 1)[0])))} />}
                    <CellTypeSelector values={profile.data.cell_type_values} selected={selectedCellTypes} onChange={setSelectedCellTypes} />
                    <MethodOptions capability={chosenCapability} form={form} resources={resources.data ?? []} caches={caches.data ?? []} organism={dataset.organism} />
                  </div>
                </details>

                <div className="wizard-actions">
                  <Back onClick={() => setStep("analysis")} />
                  <button className="primary" type="submit" disabled={!currentSpec || preflight.isPending}>{preflight.isPending ? "Checking design…" : "Review analysis →"}</button>
                </div>
                <Err error={preflight.error} />
              </form>
            </section>
          )}

          {step === "review" && report && currentSpec && dataset && chosenCapability && (
            <Review report={report} spec={currentSpec} dataset={dataset} capability={chosenCapability} onBack={() => setStep("configure")} onSubmit={() => submit.mutate(currentSpec)} submitting={submit.isPending} error={submit.error} />
          )}
        </>
      )}
    </div>
  );
}

function RunHistory({ runs, datasets }: { runs: Awaited<ReturnType<typeof api.listAnalysisRuns>>; datasets: Dataset[] }) {
  if (!runs.length) return <Empty>No analysis runs yet. Create one from the New analysis view.</Empty>;
  return <div className="stack">{runs.map((run) => (
    <Link className="run-row" to={`/analysis/runs/${run.analysis_run_id}`} key={run.analysis_run_id}>
      <div><b>{run.name}</b><div className="muted small">{datasets.find((item) => item.dataset_id === run.dataset_id)?.name ?? run.dataset_id} · {new Date(run.created_at).toLocaleString()}</div></div>
      <span className={`tag ${run.status === "succeeded" ? "ok" : run.status === "failed" ? "warn" : ""}`}>{run.status}</span>
    </Link>
  ))}</div>;
}

function DatasetChoice({ dataset, onChoose }: { dataset: Dataset; onChoose: () => void }) {
  const available = dataset.status === "available";
  const profile = dataset.analysis_profile;
  const analysisReady = Boolean(profile?.analysis_h5ad_available && profile.sample_key_candidates.length && profile.cell_type_key_candidates.length);
  return <button className="choice-card" onClick={onChoose} disabled={!available}>
    <span className="choice-top"><b>{dataset.name}</b><span className="row compact-gap"><span className="tag">{dataset.organism}</span><span className={`tag ${analysisReady ? "ok" : "off"}`}>{analysisReady ? "analysis ready" : available ? "view only" : dataset.status}</span></span></span>
    <span className="muted">{dataset.assay}</span>
    <span className="choice-metrics"><span>{dataset.n_obs.toLocaleString()} cells</span><span>{dataset.n_vars.toLocaleString()} genes</span></span>
  </button>;
}

function AnalysisChoice({ capability, reasons, onChoose }: { capability: AnalysisCapability; reasons: string[]; onChoose: () => void }) {
  return <button className="choice-card analysis-choice" onClick={onChoose} disabled={reasons.length > 0}>
    <span className="analysis-glyph" aria-hidden>{glyph(capability.type)}</span>
    <b>{capability.title}</b><span className="muted">{capability.description}</span>
    {reasons.length ? <span className="compatibility-reason">{reasons[0]}</span> : <span className="ready-line">Ready to configure →</span>}
  </button>;
}

function MetadataPanel({ datasetId, attachments, selected, onSelect }: { datasetId: string; attachments: MetadataAttachment[]; selected: string; onSelect: (value: string) => void }) {
  const [open, setOpen] = useState(false); const [key, setKey] = useState(""); const [file, setFile] = useState<File>(); const [path, setPath] = useState("");
  const qc = useQueryClient();
  const attach = useMutation({ mutationFn: () => api.attachMetadata(datasetId, key, file, path || undefined), onSuccess: (value) => { qc.invalidateQueries({ queryKey: ["metadata", datasetId] }); onSelect(value.metadata_attachment_id); setOpen(false); } });
  return <div className="metadata-panel stack">
    <div className="row between"><div><b>Donor metadata</b><div className="muted small">Optional CSV/TSV variables joined by sample ID.</div></div><button type="button" onClick={() => setOpen(!open)}>{open ? "Close" : "+ Attach metadata"}</button></div>
    {attachments.length > 0 && <select value={selected} onChange={(event) => onSelect(event.target.value)}><option value="">Use H5AD obs only</option>{attachments.map((item) => <option key={item.metadata_attachment_id} value={item.metadata_attachment_id}>{item.display_name} · key: {item.key_column}</option>)}</select>}
    {open && <div className="attachment-form form-grid">
      <Labeled label="Key column"><input value={key} onChange={(event) => setKey(event.target.value)} placeholder="sample_id" /></Labeled>
      <Labeled label="Upload CSV/TSV"><input type="file" accept=".csv,.tsv,.txt" onChange={(event) => { setFile(event.target.files?.[0]); setPath(""); }} /></Labeled>
      <Labeled label="Or HPC path"><input value={path} onChange={(event) => { setPath(event.target.value); if (event.target.value) setFile(undefined); }} placeholder="/path/to/metadata.csv" /></Labeled>
      <button type="button" className="primary align-end" disabled={!key || (!file && !path) || attach.isPending} onClick={() => attach.mutate()}>{attach.isPending ? "Validating…" : "Attach"}</button>
      <Err error={attach.error} />
    </div>}
  </div>;
}

function MethodOptions({ capability, form, resources, caches, organism }: { capability: AnalysisCapability; form: UseFormReturn<FormValues>; resources: { analysis_resource_id: string; name: string; kind: string; version: string }[]; caches: AnalysisCacheSummary[]; organism: string }) {
  const matching = resources.filter((item) => item.kind === capability.resource_kind);
  const regulonCaches = caches.filter((item) => item.kind === "regulon_auc");
  return <div className="form-grid method-options">
    {capability.resource_kind && !(capability.type === "regulon" && form.watch("regulonMode") === "reuse") && <Labeled label="Regulatory resource"><select {...form.register("resourceId")}><option value="">Select a configured resource…</option>{matching.map((item) => <option key={item.analysis_resource_id} value={item.analysis_resource_id}>{item.name} · {item.version}</option>)}</select></Labeled>}
    {capability.type === "deg" && <>
      <Labeled label="Minimum cells per donor"><input type="number" min="1" {...form.register("degMinCells", { valueAsNumber: true })} /></Labeled>
      <Labeled label="Minimum donors per group"><input type="number" min="3" {...form.register("degMinSamples", { valueAsNumber: true })} /></Labeled>
      <Labeled label="Minimum total gene count"><input type="number" min="0" {...form.register("degMinGeneCount", { valueAsNumber: true })} /></Labeled>
    </>}
    {capability.type === "cell_type_proportion" && <label className="check-row align-end"><input type="checkbox" {...form.register("testVariability")} /> Also test differential variability</label>}
    {capability.type === "tf_activity" && <Labeled label="Minimum TF targets"><input type="number" min="3" {...form.register("minTargets", { valueAsNumber: true })} /></Labeled>}
    {capability.type === "tf_activity" && <TFNetworkUpload organism={organism} onCreated={(id) => form.setValue("resourceId", id)} />}
    {capability.type === "regulon" && <>
      <Labeled label="Regulon source"><select {...form.register("regulonMode")}><option value="build">Build new regulons</option><option value="reuse">Reuse cached AUCell</option></select></Labeled>
      {form.watch("regulonMode") === "reuse" && <Labeled label="Cached AUCell feature set"><select {...form.register("cacheId")}><option value="">Select a compatible cache…</option>{regulonCaches.map((item) => <option key={item.analysis_cache_id} value={item.analysis_cache_id}>{item.analysis_cache_id} · {new Date(item.created_at).toLocaleDateString()}</option>)}</select></Labeled>}
      <Labeled label="Cells per micropool"><input type="number" min="10" {...form.register("poolSize", { valueAsNumber: true })} /></Labeled>
      <Labeled label="Workers"><input type="number" min="1" max="64" {...form.register("workers", { valueAsNumber: true })} /></Labeled>
    </>}
  </div>;
}

function TFNetworkUpload({ organism, onCreated }: { organism: string; onCreated: (id: string) => void }) {
  const [open, setOpen] = useState(false); const [name, setName] = useState(""); const [version, setVersion] = useState("custom-1"); const [namespace, setNamespace] = useState(organism === "drosophila" ? "fbgn" : "symbol"); const [file, setFile] = useState<File>();
  const qc = useQueryClient();
  const create = useMutation({ mutationFn: () => api.createAnalysisResource({ name, organism, version, geneIdNamespace: namespace, file: file! }), onSuccess: (resource) => { qc.invalidateQueries({ queryKey: ["analysis-resources", organism] }); onCreated(resource.analysis_resource_id); setOpen(false); } });
  return <div className="stack resource-upload"><button type="button" onClick={() => setOpen(!open)}>{open ? "Close network form" : "+ Add custom TF network"}</button>{open && <div className="stack"><p className="muted small">Upload a CSV/TSV with source, target, and weight columns.</p><div className="form-grid"><Labeled label="Network name"><input value={name} onChange={(event) => setName(event.target.value)} /></Labeled><Labeled label="Version"><input value={version} onChange={(event) => setVersion(event.target.value)} /></Labeled><Labeled label="Gene namespace"><select value={namespace} onChange={(event) => setNamespace(event.target.value)}><option value="symbol">Gene symbol</option><option value="fbgn">FlyBase FBgn</option><option value="ensembl">Ensembl</option></select></Labeled><Labeled label="Network file"><input type="file" accept=".csv,.tsv,.txt" onChange={(event) => setFile(event.target.files?.[0])} /></Labeled></div><button type="button" className="primary" disabled={!name || !file || create.isPending} onClick={() => create.mutate()}>{create.isPending ? "Validating…" : "Add network"}</button><Err error={create.error} /></div>}</div>;
}

function Review({ report, spec, dataset, capability, onBack, onSubmit, submitting, error }: { report: PreflightReport; spec: AnalysisRunSpec; dataset: Dataset; capability: AnalysisCapability; onBack: () => void; onSubmit: () => void; submitting: boolean; error: Error | null }) {
  return <section className="panel stack analysis-stage">
    <StageTitle number="4" title="Review and run" detail={`${capability.title} · ${dataset.name}`} />
    <div className="review-facts">
      <ReviewFact label="Complete donors" value={String(report.summary.complete_samples ?? report.summary.n_samples ?? "—")} />
      <ReviewFact label="Cell types" value={String(report.summary.selected_cell_types ?? report.summary.n_cell_types ?? "—")} />
      <ReviewFact label="Tasks" value={String(report.summary.task_count ?? "—")} />
      <ReviewFact label="Resource" value={String(report.summary.resource_profile ?? capability.default_profile)} />
      {report.summary.metadata_matched_samples !== undefined && <ReviewFact label="Metadata matched" value={`${report.summary.metadata_matched_samples} / ${Number(report.summary.metadata_matched_samples) + Number(report.summary.metadata_unmatched_samples ?? 0)}`} />}
    </div>
    <div className="model-summary">
      <div><span className="muted">Variable</span><b>{fieldLabel(fieldKey(spec.model.variable))}</b></div>
      <div><span className="muted">Covariates</span><b>{spec.model.covariates.map((item) => fieldLabel(fieldKey(item))).join(", ") || "None"}</b></div>
      <div><span className="muted">Contrast</span><b>{spec.model.contrast ? `${spec.model.contrast.levels.join(", ")} vs ${spec.model.contrast.reference}` : spec.model.variable_transform}</b></div>
      <div><span className="muted">Transformations</span><b>{[spec.model.variable_transform !== "none" ? `${spec.model.variable.column}: ${spec.model.variable_transform}` : "", spec.model.scale_continuous_covariates && spec.model.covariates.length ? "Z-score continuous covariates" : ""].filter(Boolean).join("; ") || "None"}</b></div>
      <div><span className="muted">Stratification</span><b>{spec.model.stratify_by ? fieldLabel(fieldKey(spec.model.stratify_by)) : "None"}</b></div>
      <div><span className="muted">Filters / interactions</span><b>{spec.model.filters.length} / {spec.model.interactions.length}</b></div>
      <div><span className="muted">Missing values</span><b>Complete cases</b></div>
    </div>
    <MessageList title="Checks to resolve" tone="error" items={report.errors.map((item) => item.message)} />
    <MessageList title="Warnings" tone="warning" items={report.warnings.map((item) => item.message)} />
    {report.valid && <div className="validation-ok"><span>✓</span><div><b>Design is ready</b><div className="muted small">The immutable specification and provenance will be stored with this run.</div></div></div>}
    <div className="stage-list">{report.stages.map((stage, index) => <div key={stage.name}><span>{index + 1}</span><code>{stage.name}</code><span className="muted">{stage.profile}</span></div>)}</div>
    {report.cache_hits.length > 0 && <div className="cache-note">↻ {report.cache_hits.length} compatible cached feature set will be reused.</div>}
    <div className="wizard-actions"><Back onClick={onBack} /><button className="primary" disabled={!report.valid || submitting} onClick={onSubmit}>{submitting ? "Submitting…" : "Submit analysis"}</button></div>
    <Err error={error} />
  </section>;
}

function FilterBuilder({ fields, field, operator, value, onField, onOperator, onValue, onAdd }: { fields: FieldOption[]; field: string; operator: AnalysisFilter["operator"]; value: string; onField: (value: string) => void; onOperator: (value: AnalysisFilter["operator"]) => void; onValue: (value: string) => void; onAdd: () => void }) {
  const placeholder = operator === "between" ? "Lower, upper" : operator === "in" || operator === "not_in" ? "Comma-separated values" : "Value";
  return <Labeled label="Sample filters" hint="Optional"><div className="filter-row"><select value={field} onChange={(event) => onField(event.target.value)}><option value="">Field…</option>{fieldOptions(fields)}</select><select value={operator} onChange={(event) => onOperator(event.target.value as AnalysisFilter["operator"])}><option value="eq">equals</option><option value="not_eq">does not equal</option><option value="in">is one of</option><option value="not_in">is not one of</option><option value="gte">at least</option><option value="lte">at most</option><option value="between">between</option><option value="not_missing">is not missing</option></select>{operator !== "not_missing" && <input value={value} onChange={(event) => onValue(event.target.value)} placeholder={placeholder} />}<button type="button" onClick={onAdd} disabled={!field}>Add</button></div></Labeled>;
}

function CovariateSettings({ covariates, fields, types, references, onType, onReference }: { covariates: FieldRef[]; fields: FieldOption[]; types: Record<string, "auto" | "continuous" | "categorical">; references: Record<string, string>; onType: (key: string, value: "auto" | "continuous" | "categorical") => void; onReference: (key: string, value: string) => void }) {
  if (!covariates.length) return null;
  return <div className="stack covariate-settings"><b>Covariate settings</b>{covariates.map((ref) => {
    const key = fieldKey(ref); const field = fields.find((item) => item.key === key)?.field; const kind = types[key] ?? "auto";
    const categorical = kind === "categorical" || (kind === "auto" && field?.kind !== "numeric");
    return <div className="form-grid" key={key}><Labeled label={fieldLabel(key)}><select value={kind} onChange={(event) => onType(key, event.target.value as "auto" | "continuous" | "categorical")}><option value="auto">Detect automatically</option><option value="continuous">Continuous</option><option value="categorical">Categorical</option></select></Labeled>{categorical && field && <Labeled label="Reference level"><select value={references[key] ?? ""} onChange={(event) => onReference(key, event.target.value)}><option value="">First level</option>{options(field.values)}</select></Labeled>}</div>;
  })}</div>;
}

function CellTypeSelector({ values, selected, onChange }: { values: string[]; selected: string[]; onChange: (values: string[]) => void }) {
  const all = selected.length === 0;
  return <Labeled label="Cell types" hint={all ? "All eligible cell types" : `${selected.length} selected`}><div className="row wrap"><button type="button" className={all ? "selected-button" : ""} onClick={() => onChange([])}>All</button>{values.slice(0, 40).map((value) => <button type="button" className={selected.includes(value) ? "selected-button" : ""} key={value} onClick={() => onChange(selected.includes(value) ? selected.filter((item) => item !== value) : [...selected, value])}>{value}</button>)}</div></Labeled>;
}

interface FieldOption { key: string; label: string; field: ProfileField }
function allFields(profile?: AnalysisProfile, metadata?: MetadataAttachment): FieldOption[] {
  const obs = profile?.obs_fields.map((field) => ({ key: `obs:${field.name}`, label: `${field.name} · H5AD`, field })) ?? [];
  const external = metadata?.profile.fields.map((field) => ({ key: `metadata:${field.name}`, label: `${field.name} · ${metadata.display_name}`, field })) ?? [];
  return [...obs, ...external];
}
function fieldOptions(fields: FieldOption[]) { return fields.map((item) => <option key={item.key} value={item.key}>{item.label}</option>); }
function fieldKey(ref: FieldRef) { return `${ref.source}:${ref.column}`; }
function fieldLabel(key: string) { const [source, ...column] = key.split(":"); return `${column.join(":")} · ${source === "obs" ? "H5AD" : "metadata"}`; }
function parseField(value: string): FieldRef | null { const [source, ...rest] = value.split(":"); return (source === "obs" || source === "metadata") && rest.length ? { source, column: rest.join(":") } : null; }
function options(values: string[]) { return values.map((value) => <option key={value} value={value}>{value}</option>); }
function compatibilityReasons(capability: AnalysisCapability, profile?: AnalysisProfile) { if (!profile) return ["Dataset inspection is still loading"]; const reasons = [...(profile.errors ?? [])]; if (!profile.analysis_h5ad_available) reasons.push("No analysis H5AD"); if (capability.requires_counts && !profile.valid_count_sources.length) reasons.push("Raw counts are required"); if (!profile.sample_key_candidates.length) reasons.push("No sample key detected"); if (!profile.cell_type_key_candidates.length) reasons.push("No cell type key detected"); if (!["human", "drosophila"].includes(profile.organism)) reasons.push("Human or Drosophila only"); return reasons; }
function canVisit(target: WizardStep, current: WizardStep) { const order: WizardStep[] = ["dataset", "analysis", "configure", "review"]; return order.indexOf(target) <= order.indexOf(current); }
function glyph(type: AnalysisType) { return ({ deg: "Δ", cell_type_proportion: "%", tf_activity: "TF", regulon: "◎" })[type]; }

function StepBar({ step, onStep }: { step: WizardStep; onStep: (step: WizardStep) => void }) { const steps: { id: WizardStep; label: string }[] = [{ id: "dataset", label: "Dataset" }, { id: "analysis", label: "Analysis" }, { id: "configure", label: "Configure" }, { id: "review", label: "Review" }]; const active = steps.findIndex((item) => item.id === step); return <div className="analysis-stepper">{steps.map((item, index) => <button key={item.id} className={index === active ? "active" : index < active ? "complete" : ""} onClick={() => onStep(item.id)}><span>{index < active ? "✓" : index + 1}</span>{item.label}</button>)}</div>; }
function StageTitle({ number, title, detail }: { number: string; title: string; detail: string }) { return <div className="stage-title"><span>{number}</span><div><h3>{title}</h3><p>{detail}</p></div></div>; }
function Labeled({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) { return <label className="stack field-label"><span>{label}{hint && <small>{hint}</small>}</span>{children}</label>; }
function Back({ onClick }: { onClick: () => void }) { return <button type="button" onClick={onClick}>← Back</button>; }
function Empty({ children }: { children: React.ReactNode }) { return <div className="panel empty-state muted">{children}</div>; }
function Err({ error }: { error: Error | null }) { return error ? <div className="inline-error">{String(error.message ?? error)}</div> : null; }
function ChipList({ items, onRemove }: { items: string[]; onRemove: (item: string) => void }) { return <div className="chip-list">{items.map((item) => <span key={item}>{fieldLabel(item.includes(":") && !item.match(/^\d+:/) ? item : item.replace(/^\d+:/, ""))}<button type="button" aria-label={`Remove ${item}`} onClick={() => onRemove(item)}>×</button></span>)}</div>; }
function ReviewFact({ label, value }: { label: string; value: string }) { return <div><span>{label}</span><b>{value}</b></div>; }
function MessageList({ title, items, tone }: { title: string; items: string[]; tone: "error" | "warning" }) { return items.length ? <div className={`message-list ${tone}`}><b>{title}</b>{items.map((item) => <div key={item}>• {item}</div>)}</div> : null; }
