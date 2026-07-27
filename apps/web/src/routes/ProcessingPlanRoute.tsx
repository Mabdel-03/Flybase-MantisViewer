import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useNavigate, useParams } from "react-router-dom";
import { api } from "../lib/apiClient";
import type { CatalogMethod, CatalogModule, ParameterChoice, ProcessingSection } from "../lib/types";

function decode(value: string): unknown { try { return JSON.parse(value); } catch { return value; } }
function encode(value: unknown): string { return JSON.stringify(value); }

export function ProcessingPlanRoute() {
  const { planId = "" } = useParams(); const navigate = useNavigate();
  const plan = useQuery({ queryKey: ["processing-plan", planId], queryFn: () => api.getPlan(planId) });
  const catalog = useQuery({ queryKey: ["processing-catalog", "plan", planId], queryFn: () => api.getProcessingCatalog("unknown", planId) });
  const [sections, setSections] = useState<ProcessingSection[]>([]);
  useEffect(() => { if (plan.data) setSections(plan.data.sections); }, [plan.data]);
  const readOnly = plan.data?.experience_mode === "automatic" || plan.data?.status !== "draft";
  const modules = useMemo(() => new Map(catalog.data?.modules.map((module) => [module.module_id, module]) ?? []), [catalog.data]);

  const save = useMutation({
    mutationFn: () => api.updatePlan(planId, plan.data!.revision, sections),
    onSuccess: (updated) => { setSections(updated.sections); plan.refetch(); },
  });
  const launch = useMutation({ mutationFn: async () => {
    let current = plan.data!;
    if (!readOnly) current = await api.updatePlan(planId, current.revision, sections);
    if (current.status === "draft") current = await api.finalizePlan(planId);
    return api.createJob(current.processing_plan_id);
  }, onSuccess: (job) => navigate(`/processing/runs/${job.processing_job_id}`) });

  if (plan.isLoading || catalog.isLoading) return <div className="panel">Loading processing plan…</div>;
  if (!plan.data || !catalog.data) return <div className="inline-error">Unable to load this processing plan.</div>;
  const missing = catalog.data.modules.filter((module) => module.applicable && !module.required && !sections.some((section) => section.module_id === module.module_id));
  const estimate = estimateSections(sections, modules);

  const replace = (id: string, updater: (section: ProcessingSection) => ProcessingSection) => setSections((items) => items.map((section) => section.section_id === id ? updater(section) : section));
  const changeMethod = (section: ProcessingSection, module: CatalogModule, methodId: string) => {
    const method = module.methods.find((item) => item.method_id === methodId)!;
    replace(section.section_id, (current) => ({ ...current, method_id: methodId, enabled: methodId !== "skip", parameters: methodParameters(method) }));
  };
  const addModule = (moduleId: string) => {
    const module = modules.get(moduleId)!; const method = module.methods.find((item) => item.available) ?? module.methods[0];
    const next: ProcessingSection = { section_id: module.module_id, module_id: module.module_id, title: module.title, method_id: method.method_id, enabled: method.method_id !== "skip", required: module.required, approval_policy: "pause", reason: "Added by user", parameters: methodParameters(method), expected_diagnostics: module.diagnostics.map((item) => item.key), estimated_candidates: 1 };
    setSections((items) => [...items, next].sort((a, b) => (modules.get(a.module_id)?.order ?? 0) - (modules.get(b.module_id)?.order ?? 0)));
  };

  return (
    <div className="stack processing-page">
      <div className="processing-heading row between"><div><span className="eyebrow">{plan.data.experience_mode} plan · revision {plan.data.revision}</span><h2>{readOnly ? "Automatic processing plan" : "Configure the processing plan"}</h2><p className="muted compact">{readOnly ? "Flybase selected a complete reproducible workflow." : "Every control comes from the versioned backend catalog."}</p></div><span className={`status-pill ${plan.data.status}`}>{plan.data.status}</span></div>
      <div className="plan-overview">
        <div><span>Sections</span><b>{sections.filter((section) => section.enabled).length}</b></div><div><span>Sweep candidates</span><b>{estimate.candidates}</b></div><div><span>Estimated CPU</span><b>{estimate.cpu.toFixed(1)} h</b></div><div><span>Estimated GPU</span><b>{estimate.gpu.toFixed(1)} h</b></div>
      </div>
      <div className="plan-layout">
        <main className="stack plan-sections">
          {sections.map((section, index) => {
            const module = modules.get(section.module_id); if (!module) return null;
            const method = module.methods.find((item) => item.method_id === section.method_id) ?? module.methods[0];
            return <SectionCard key={section.section_id} index={index} section={section} module={module} method={method} readOnly={readOnly}
              onRemove={() => setSections((items) => items.filter((item) => item.section_id !== section.section_id))}
              onMethod={(value) => changeMethod(section, module, value)}
              onApproval={(value) => replace(section.section_id, (current) => ({ ...current, approval_policy: value }))}
              onParameter={(key, choice) => replace(section.section_id, (current) => ({ ...current, parameters: { ...current.parameters, [key]: choice } }))} />;
          })}
          {!readOnly && missing.length > 0 && <div className="add-section panel"><span className="muted">Add a processing section</span><select aria-label="Add processing section" defaultValue="" onChange={(event) => { if (event.target.value) addModule(event.target.value); event.target.value = ""; }}><option value="">Choose a section…</option>{missing.map((module) => <option key={module.module_id} value={module.module_id}>{module.title}</option>)}</select></div>}
        </main>
        <aside className="panel plan-summary stack"><h3>Run summary</h3><div className="summary-line"><span>Organism</span><b>{plan.data.organism}</b></div><div className="summary-line"><span>Preset</span><b>{plan.data.preset_id}</b></div><div className="summary-line"><span>Catalog</span><b>{plan.data.catalog_version}</b></div><div className="section-divider"/><b>Evidence preserved</b><div className="diagnostic-list">{Array.from(new Set(sections.flatMap((section) => section.expected_diagnostics))).slice(0, 8).map((item) => <span key={item}>✓ {item.replaceAll("_", " ")}</span>)}</div>{estimate.candidates > catalog.data.max_sweep_candidates && <div className="message-list warning">One or more sections exceed the {catalog.data.max_sweep_candidates}-candidate limit.</div>}</aside>
      </div>
      <div className="wizard-actions"><button onClick={() => navigate("/processing")}>← Start over</button><div className="row">{!readOnly && <button disabled={save.isPending} onClick={() => save.mutate()}>{save.isPending ? "Saving…" : "Save draft"}</button>}<button className="primary" disabled={launch.isPending || estimate.overLimit} onClick={() => launch.mutate()}>{launch.isPending ? "Starting…" : readOnly ? "Run automatic plan →" : "Finalize & run →"}</button></div></div>
      {(save.error || launch.error) && <div className="inline-error">{String(save.error || launch.error)}</div>}
    </div>
  );
}

function SectionCard({ index, section, module, method, readOnly, onRemove, onMethod, onApproval, onParameter }: { index: number; section: ProcessingSection; module: CatalogModule; method: CatalogMethod; readOnly: boolean; onRemove: () => void; onMethod: (value: string) => void; onApproval: (value: "automatic" | "pause") => void; onParameter: (key: string, value: ParameterChoice) => void }) {
  return <details className={`section-card ${section.enabled ? "" : "disabled"}`} open={index < 3 || section.parameters && Object.values(section.parameters).some((choice) => choice.mode === "sweep")}>
    <summary><span className="section-index">{String(index + 1).padStart(2, "0")}</span><span className="section-summary"><b>{section.title}</b><small>{method.label} · {section.expected_diagnostics.length} diagnostics</small></span>{section.required && <span className="tag">Required</span>}<span className={`tag ${section.approval_policy === "pause" ? "warn" : "ok"}`}>{section.approval_policy === "pause" ? "Review" : "Auto"}</span></summary>
    <div className="section-body stack"><p className="muted compact">{module.description}</p><div className="form-grid"><label className="field-label stack"><span>Framework</span><select aria-label={`${section.title} framework`} value={section.method_id} disabled={readOnly} onChange={(event) => onMethod(event.target.value)}>{module.methods.map((item) => <option key={item.method_id} value={item.method_id} disabled={!item.available}>{item.label}{!item.available ? " · unavailable" : ""}</option>)}</select></label>{module.scientific && <label className="field-label stack"><span>After this section</span><select aria-label={`${section.title} approval`} value={section.approval_policy} disabled={readOnly} onChange={(event) => onApproval(event.target.value as "automatic" | "pause")}><option value="pause">Pause for review</option><option value="automatic">Continue automatically</option></select></label>}</div>
      {method.parameters.filter((parameter) => !parameter.advanced).map((parameter) => <ParameterControl key={parameter.key} section={section} parameter={parameter} readOnly={readOnly} onChange={(choice) => onParameter(parameter.key, choice)} />)}
      {method.parameters.some((parameter) => parameter.advanced) && <details className="advanced-panel"><summary>Advanced parameters</summary><div className="advanced-content stack">{method.parameters.filter((parameter) => parameter.advanced).map((parameter) => <ParameterControl key={parameter.key} section={section} parameter={parameter} readOnly={readOnly} onChange={(choice) => onParameter(parameter.key, choice)} />)}</div></details>}
      <div className="diagnostic-chips">{module.diagnostics.map((item) => <span key={item.key}>{item.label}</span>)}</div>{!section.required && !readOnly && <button className="danger-link" onClick={onRemove}>Remove section</button>}
    </div>
  </details>;
}

function ParameterControl({ section, parameter, readOnly, onChange }: { section: ProcessingSection; parameter: CatalogMethod["parameters"][number]; readOnly: boolean; onChange: (choice: ParameterChoice) => void }) {
  const choice = section.parameters[parameter.key] ?? { mode: "fixed", value: parameter.default, values: [] };
  const setMode = (mode: "fixed" | "sweep") => onChange(mode === "fixed" ? { mode, value: choice.values[0] ?? choice.value ?? parameter.default, values: [] } : { mode, value: null, values: choice.value === undefined ? [parameter.default] : [choice.value] });
  return <div className="parameter-row"><label className="field-label stack"><span>{parameter.label}<small>{parameter.description}</small></span><select aria-label={`${section.title} ${parameter.label}`} disabled={readOnly || choice.mode === "sweep"} value={encode(choice.value)} onChange={(event) => onChange({ mode: "fixed", value: decode(event.target.value), values: [] })}>{parameter.options.map((option) => <option key={encode(option)} value={encode(option)}>{String(option)}</option>)}</select></label>{parameter.sweepable && <div className="sweep-control"><button type="button" disabled={readOnly} className={choice.mode === "sweep" ? "selected-button" : ""} onClick={() => setMode(choice.mode === "sweep" ? "fixed" : "sweep")}>{choice.mode === "sweep" ? `Sweep · ${choice.values.length}` : "Sweep"}</button>{choice.mode === "sweep" && <div className="sweep-values">{parameter.options.map((option) => { const selected = choice.values.some((value) => encode(value) === encode(option)); return <label key={encode(option)}><input type="checkbox" disabled={readOnly} checked={selected} onChange={() => onChange({ mode: "sweep", value: null, values: selected ? choice.values.filter((value) => encode(value) !== encode(option)) : [...choice.values, option] })}/>{String(option)}</label>; })}</div>}</div>}</div>;
}

function methodParameters(method: CatalogMethod): Record<string, ParameterChoice> { return Object.fromEntries(method.parameters.map((parameter) => [parameter.key, { mode: "fixed", value: parameter.default, values: [] }])); }
function estimateSections(sections: ProcessingSection[], modules: Map<string, CatalogModule>) { let candidates = 0; let gpu = 0; let overLimit = false; for (const section of sections.filter((item) => item.enabled)) { const counts = Object.values(section.parameters).filter((choice) => choice.mode === "sweep").map((choice) => Math.max(1, choice.values.length)); const count = counts.reduce((a, b) => a * b, 1); candidates += count; if (count > 12) overLimit = true; if (modules.get(section.module_id)?.resource_profile.includes("gpu")) gpu += count * 2; } return { candidates, cpu: candidates * .5, gpu, overLimit }; }
