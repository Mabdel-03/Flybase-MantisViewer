import { FormEvent, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "../lib/apiClient";
import type { AssistantProgressEvent, AssistantToolCall, GeneBag } from "../lib/types";

type ChatMessage = {
  id: string;
  role: "assistant" | "user";
  content: string;
  tools?: AssistantToolCall[];
  suggestions?: string[];
  mode?: "openrouter" | "fallback";
  model?: string | null;
  reasoning?: string | null;
  planner?: Record<string, unknown> | null;
  critic?: Record<string, unknown> | null;
};

const welcome: ChatMessage = {
  id: "welcome",
  role: "assistant",
  content:
    "I can help you navigate this workspace. Ask about available datasets, a dataset’s profile, or the analysis workflows you can run.",
  suggestions: ["What datasets are available?", "Which analysis workflows can I run?"],
};

export function AssistantPanel({ open, onClose, datasetId, variant }: { open: boolean; onClose: () => void; datasetId?: string; variant?: "sidebar" | "floating" }) {
  const [messages, setMessages] = useState<ChatMessage[]>([welcome]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mapContext, setMapContext] = useState<Record<string, unknown>>({});
  const [explanation, setExplanation] = useState<{ title: string; body: string } | null>(null);
  const [bags, setBags] = useState<GeneBag[]>([]);
  const [showBags, setShowBags] = useState(false);
  const [newBagOpen, setNewBagOpen] = useState(false);
  const [newBagName, setNewBagName] = useState("");
  const [newBagGenes, setNewBagGenes] = useState("");
  const [newBagDescription, setNewBagDescription] = useState("");
  const [bagError, setBagError] = useState<string | null>(null);
  const [selection, setSelection] = useState<{ total_selected: number; total_visible: number; cell_types: Array<{ name: string; count: number }> } | null>(null);
  const [agentMode, setAgentMode] = useState<"auto" | "in_loop">("auto");
  const [progress, setProgress] = useState<AssistantProgressEvent[]>([]);
  const [pendingApproval, setPendingApproval] = useState<{ approval_id: string; tool_name: string; arguments?: Record<string, unknown> } | null>(null);
  const [approvalBusy, setApprovalBusy] = useState(false);
  const [approvalResult, setApprovalResult] = useState<Record<string, unknown> | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const submitRef = useRef<((message: string) => void) | null>(null);

  useEffect(() => {
    function onMapMessage(event: MessageEvent) {
      if (event.origin !== window.location.origin) return;
      if (event.data?.type === "flybase-map-context") {
        setMapContext(event.data.context ?? {});
      } else if (event.data?.type === "flybase-map-hover") {
        setMapContext((current) => ({ ...current, hover: event.data.hover ?? null }));
      } else if (event.data?.type === "flybase-map-action-result") {
        setMapContext((current) => ({ ...current, last_action: event.data }));
      } else if (event.data?.type === "flybase-cells-selected") {
        setSelection(event.data.selection ?? null);
      } else if (event.data?.type === "flybase-cells-cleared") {
        setSelection(null);
      } else if (event.data?.type === "flybase-create-bag-from-selection") {
        submitRef.current?.("Create a gene bag from the currently selected cells and find the most differentially expressed marker genes in this subset.");
      } else if (false && event.data?.type === "flybase-create-bag-from-selection") {
        void submit("Create a gene bag from the currently selected cells — find the most differentially expressed marker genes in this subset.");
      }
    }
    window.addEventListener("message", onMapMessage);
    return () => window.removeEventListener("message", onMapMessage);
  }, []);

  useEffect(() => {
    if (!open) return;
    sendMapContextRequest();
    api.listBags(datasetId).then(setBags).catch(() => undefined);
  }, [open, datasetId]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, busy]);

  async function submit(message: string) {
    const trimmed = message.trim();
    if (!trimmed || busy) return;
    setDraft("");
    setError(null);
    setProgress([]);
    setPendingApproval(null);
    setApprovalResult(null);
    setMessages((current) => [...current, { id: `user-${Date.now()}`, role: "user", content: trimmed }]);
    setBusy(true);
    try {
      const history = messages
        .filter((item) => item.id !== "welcome")
        .map((item) => ({ role: item.role, content: item.content }));
      const result = await api.assistantChatStream(
        { message: trimmed, page: window.location.pathname, dataset_id: datasetId, history, map_context: mapContext, agent_mode: agentMode },
        (event) => {
          setProgress((current) => [...current.slice(-19), event]);
          if (event.type === "approval_required" && event.approval_id) {
            setPendingApproval({ approval_id: event.approval_id, tool_name: event.name ?? "action", arguments: event.arguments });
          }
        },
      );
      // Build tool cards: planner comes from the response, not pseudo-tool-cards
      setMessages((current) => [
        ...current,
        {
          id: result.message_id,
          role: "assistant",
          content: result.answer,
          tools: result.tool_calls,
          suggestions: result.suggestions,
          mode: result.mode,
          model: result.model,
          reasoning: result.reasoning ?? null,
          planner: (result.planner && Object.keys(result.planner).length > 0) ? result.planner as Record<string, unknown> : null,
          critic: (result.critic && Object.keys(result.critic).length > 0) ? result.critic as Record<string, unknown> : null,
        },
      ]);
      if (result.provider_error) setError(result.provider_error);
      if (result.pending_approval?.approval_id) {
        setPendingApproval({ approval_id: result.pending_approval.approval_id, tool_name: result.pending_approval.tool_name });
      }
      for (const tool of result.tool_calls) {
        const action = tool.result.ui_action;
        if (!action || typeof action !== "object") continue;
        const requested = action as Record<string, unknown>;
        if (requested.type === "show_explanation") {
          setExplanation({ title: String(requested.title ?? "Assistant note"), body: String(requested.body ?? "") });
        } else {
          sendMapAction(requested);
        }
      }
      if (result.tool_calls.some((tool) => tool.name === "create_gene_bag")) {
        api.listBags(datasetId).then(setBags).catch(() => undefined);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Assistant request failed");
    } finally {
      setBusy(false);
    }
  }

  submitRef.current = (message) => { void submit(message); };

  async function decideApproval(approved: boolean) {
    if (!pendingApproval || approvalBusy) return;
    setApprovalBusy(true);
    try {
      const result = await api.assistantApprove(pendingApproval.approval_id, approved);
      setApprovalResult(result);
      setProgress((current) => [...current, {
        type: "tool_result",
        name: pendingApproval.tool_name,
        label: pendingApproval.tool_name.replace(/_/g, " "),
        result: (result.result as Record<string, unknown>) ?? result,
      }]);
      if (result.tool_name === "create_gene_bag") api.listBags(datasetId).then(setBags).catch(() => undefined);
      const action = result.result && typeof result.result === "object" ? (result.result as Record<string, unknown>).ui_action : null;
      if (action && typeof action === "object") sendMapAction(action as Record<string, unknown>);
      setPendingApproval(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not record approval");
    } finally {
      setApprovalBusy(false);
    }
  }

  async function createBag(event: FormEvent) {
    event.preventDefault();
    const genes = Array.from(new Set(newBagGenes.split(/[\s,;]+/).map((gene) => gene.trim()).filter(Boolean)));
    if (!newBagName.trim() || genes.length === 0) {
      setBagError("Add a bag name and at least one gene symbol or FlyBase ID.");
      return;
    }
    setBagError(null);
    try {
      const bag = await api.createGeneBag({ name: newBagName.trim(), genes, description: newBagDescription.trim(), dataset_id: datasetId });
      setBags((current) => [bag, ...current.filter((item) => item.gene_bag_id !== bag.gene_bag_id)]);
      setNewBagName(""); setNewBagGenes(""); setNewBagDescription(""); setNewBagOpen(false);
    } catch (reason) {
      setBagError(reason instanceof Error ? reason.message : "Could not create gene bag");
    }
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void submit(draft);
  }

  if (!open) return null;

  const hover = mapContext.hover as Record<string, unknown> | undefined;
  const hoverValues = (hover?.values as Record<string, unknown> | undefined) ?? {};
  const isSidebar = variant === "sidebar";

  return (
    <aside className={`assistant-panel${isSidebar ? " assistant-panel-sidebar" : ""}`} aria-label="Flybase assistant">
      <div className="assistant-header">
        <div className="row" style={{ gap: 9 }}>
          <span className="assistant-mark">✦</span>
          <div>
            <b>Flybase assistant</b>
            <div className="assistant-subtitle">Grounded workspace tools</div>
          </div>
        </div>
        <button className="assistant-close" onClick={onClose} aria-label="Close assistant">×</button>
      </div>

      <div className="assistant-toolbar">
        <button className={showBags ? "selected-button" : ""} onClick={() => setShowBags((value) => !value)}>Bags {bags.length ? `(${bags.length})` : ""}</button>
        <span className="assistant-context">{Object.keys(mapContext).length ? "Map linked" : "Map context waiting"}</span>
      </div>

      {showBags && <div className="assistant-bags">
        <div className="row between"><b>Gene bags</b><div className="row" style={{ gap: 5 }}><button onClick={() => setNewBagOpen((value) => !value)}>{newBagOpen ? "Cancel" : "+ New bag"}</button><button onClick={() => api.listBags(datasetId).then(setBags).catch(() => undefined)}>Refresh</button></div></div>
        {newBagOpen && <form className="assistant-bag-form" onSubmit={createBag}>
          <input value={newBagName} onChange={(event) => setNewBagName(event.target.value)} placeholder="Bag name" aria-label="Gene bag name" />
          <textarea value={newBagGenes} onChange={(event) => setNewBagGenes(event.target.value)} placeholder="Genes or FlyBase IDs, separated by commas or new lines" aria-label="Genes" rows={3} />
          <input value={newBagDescription} onChange={(event) => setNewBagDescription(event.target.value)} placeholder="Optional description" aria-label="Gene bag description" />
          {bagError && <span className="assistant-error">{bagError}</span>}
          <button className="primary" type="submit">Save bag</button>
        </form>}
        {!bags.length && <span className="muted small">Ask the assistant to create a bag, for example “save these markers as a bag”.</span>}
        {bags.map((bag) => <div className="assistant-bag" key={bag.gene_bag_id}><b>{bag.name}</b><span>{bag.genes.slice(0, 8).join(", ")}{bag.genes.length > 8 ? ` +${bag.genes.length - 8}` : ""}</span></div>)}
      </div>}

      <div className="assistant-body">
        {hover && <div className="assistant-hover"><div className="row between"><b>Hovered cell</b><button onClick={() => void submit("Explain the currently hovered cell using the available evidence.")} disabled={busy}>Explain</button></div><span>Cell {String(hover.cell_index)}</span><small>{Object.entries(hoverValues).slice(0, 4).map(([key, value]) => `${key}: ${String(value)}`).join(" · ")}</small></div>}
        {selection && <div className="assistant-hover"><div className="row between"><b>Selected {selection.total_selected.toLocaleString()} cells</b><button onClick={() => { void submit("Analyze the selected cells and tell me what makes them distinct."); }} disabled={busy}>Ask about selection</button></div><small>{selection.cell_types.slice(0, 4).map(ct => `${ct.name}: ${ct.count.toLocaleString()}`).join(" · ")}{selection.cell_types.length > 4 ? ` · +${selection.cell_types.length - 4} more types` : ""}</small></div>}
        {explanation && <div className="assistant-explanation"><div className="row between"><b>{explanation.title}</b><button onClick={() => setExplanation(null)}>×</button></div><RichText content={explanation.body} /></div>}
        <div className="assistant-thread">
          {messages.map((message) => (
            <div key={message.id} className={`assistant-message ${message.role}`}>
              {message.role === "assistant" && message.planner && <PlannerCard planner={message.planner} />}
              <div className="assistant-bubble">
                {message.role === "assistant" ? <RichText content={message.content} /> : message.content}
              </div>
              {message.mode && <div className="assistant-mode">{message.mode === "openrouter" ? `OpenRouter · ${message.model ?? "model"}` : "Local fallback"}</div>}
              {message.reasoning && <ReasoningBlock reasoning={message.reasoning} />}
              {message.tools?.map((tool) => <ToolCard key={`${message.id}-${tool.name}`} tool={tool} />)}
              {message.critic && <CriticCard critic={message.critic} />}
              {message.suggestions && message.role === "assistant" && (
                <div className="assistant-suggestions">
                  {message.suggestions.map((suggestion) => (
                    <button key={suggestion} onClick={() => void submit(suggestion)} disabled={busy}>
                      {suggestion}
                    </button>
                  ))}
                </div>
              )}
            </div>
          ))}
          {busy && <div className="assistant-message assistant"><div className="assistant-bubble assistant-thinking">Thinking with workspace tools…</div></div>}
          {progress.length > 0 && <ProgressTimeline events={progress} />}
          {pendingApproval && <ApprovalCard approval={pendingApproval} busy={approvalBusy} onApprove={() => void decideApproval(true)} onReject={() => void decideApproval(false)} />}
          {approvalResult && <div className="assistant-approval-result"><b>{String(approvalResult.status ?? "Action complete")}</b><span>Review the result above, then ask for interpretation or the next analysis step.</span></div>}
          <div ref={endRef} />
        </div>
        {error && <div className="assistant-error">{error}</div>}
      </div>

      <form className="assistant-composer" onSubmit={onSubmit}>
        <button type="button" className={`assistant-mode-toggle ${agentMode === "in_loop" ? "selected-button" : ""}`} onClick={() => setAgentMode((mode) => mode === "auto" ? "in_loop" : "auto")} title={agentMode === "auto" ? "Switch to approval-before-analysis mode" : "Switch to automatic execution mode"}>
          {agentMode === "auto" ? "Auto" : "In loop"}
        </button>
        <input
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          placeholder="Ask about your workspace…"
          aria-label="Ask Flybase assistant"
          disabled={busy}
        />
        <button className="primary" type="submit" disabled={busy || !draft.trim()} aria-label="Send message">↑</button>
      </form>
    </aside>
  );
}

function ProgressTimeline({ events }: { events: AssistantProgressEvent[] }) {
  const visible = events.filter((event) => ["plan", "tool_start", "tool_result", "approval_required"].includes(event.type));
  if (!visible.length) return null;
  return (
    <div className="assistant-progress" aria-live="polite">
      <div className="assistant-progress-title"><span className="assistant-progress-pulse" /> Research trace</div>
      {visible.map((event, index) => (
        <div className="assistant-progress-row" key={`${event.type}-${event.name}-${index}`}>
          <span className={`assistant-progress-state ${event.type === "approval_required" ? "needs-approval" : event.type === "tool_result" ? "done" : "working"}`}>
            {event.type === "tool_result" ? "✓" : event.type === "approval_required" ? "!" : "·"}
          </span>
          <span>{event.type === "plan" ? "Research plan prepared" : event.type === "tool_start" ? `Running ${event.label ?? event.name}` : event.type === "approval_required" ? `Approval needed: ${event.label ?? event.name}` : `${event.label ?? event.name} completed`}</span>
        </div>
      ))}
    </div>
  );
}

function ApprovalCard({ approval, busy, onApprove, onReject }: { approval: { tool_name: string; arguments?: Record<string, unknown> }; busy: boolean; onApprove: () => void; onReject: () => void }) {
  return (
    <div className="assistant-approval-card">
      <div className="assistant-approval-title"><b>Approval needed</b><span>In-loop mode paused before this step.</span></div>
      <div className="small">{approval.tool_name.replace(/_/g, " ")}</div>
      {approval.arguments && <code>{JSON.stringify(approval.arguments)}</code>}
      <div className="row" style={{ gap: 6 }}>
        <button className="primary" onClick={onApprove} disabled={busy}>Approve</button>
        <button onClick={onReject} disabled={busy}>Skip</button>
      </div>
    </div>
  );
}

function ToolCard({ tool }: { tool: AssistantToolCall }) {
  const result = tool.result;
  const datasets = Array.isArray(result.datasets) ? result.datasets as Array<Record<string, unknown>> : [];
  const capabilities = Array.isArray(result.capabilities) ? result.capabilities as Array<Record<string, unknown>> : [];
  const researchCapabilities = Array.isArray(result.research_capabilities) ? result.research_capabilities as Array<Record<string, unknown>> : [];
  const cellTypes = Array.isArray(result.cell_types) ? result.cell_types as Array<Record<string, unknown>> : [];
  const markers = Array.isArray(result.markers) ? result.markers as Array<Record<string, unknown>> : [];
  const pairs = Array.isArray(result.pairs) ? result.pairs as Array<Record<string, unknown>> : [];
  const similarGenes = Array.isArray(result.similar_genes) ? result.similar_genes as Array<Record<string, unknown>> : [];
  const enrichmentRows = Array.isArray(result.results) ? result.results as Array<Record<string, unknown>> : [];
  const analysisRows = tool.name === "analysis_results" && Array.isArray(result.results) ? result.results as Array<Record<string, unknown>> : [];
  const trajectoryRows = Array.isArray(result.ordered_cell_types) ? result.ordered_cell_types as Array<Record<string, unknown>> : [];
  const tfRows = Array.isArray(result.tfs) ? result.tfs as Array<Record<string, unknown>> : [];
  const hasBag = typeof result.gene_bag_id === "string";
  const hasMapAction = !!result.ui_action && typeof result.ui_action === "object";
  const isAnalysisRun = typeof result.analysis_run_id === "string";
  const isWorkflow = result.workflow === "compare_cell_types";
  const exprByGroup = Array.isArray(result.by_group) ? result.by_group as Array<Record<string, unknown>> : [];
  const steps = result.steps && typeof result.steps === "object" ? result.steps as Record<string, Record<string, unknown>> : {};
  const noteTools = ["pathway_activity", "ligand_expression", "tf_expression", "regulon_lookup", "gene_set_enrichment", "ubiquitous_genes", "cell_cell_communication", "trajectory_analysis", "plot_trajectory"];
  const vizTools = ["plot_gene_expression", "plot_violin", "plot_dotplot", "plot_heatmap", "plot_celltype_distribution", "plot_trajectory"];

  return (
    <div className="assistant-tool">
      <div className="assistant-tool-heading"><span>↳</span><b>{tool.label}</b><span className="assistant-tool-status">done</span></div>
      {tool.name === "list_datasets" && (
        <>
          {datasets.length > 0 ? (
            <div className="assistant-tool-list">
              {datasets.map((dataset) => (
                <div key={String(dataset.dataset_id)}>
                  <b>{String(dataset.name)}</b>
                  <span>{String(dataset.organism)} · {Number(dataset.cells).toLocaleString()} cells</span>
                </div>
              ))}
            </div>
          ) : typeof result.error === "string" ? (
            <div className="assistant-error">{String(result.error)}</div>
          ) : (
            <div className="muted small">No datasets found.</div>
          )}
        </>
      )}
      {tool.name === "inspect_dataset" && (
        <div className="assistant-facts">
          <span><b>{Number(result.cells).toLocaleString()}</b> cells</span>
          <span><b>{Number(result.genes).toLocaleString()}</b> genes</span>
          <span><b>{Array.isArray(result.obs_columns) ? result.obs_columns.length : 0}</b> metadata fields</span>
        </div>
      )}
      {tool.name === "dataset_quality_audit" && (
        <div className="assistant-facts" style={{ gridTemplateColumns: "1fr" }}>
          <span className={result.status === "ready" ? "status-ok" : "status-err"}>Readiness: {String(result.status ?? "unknown")}</span>
          {Array.isArray(result.warnings) && (result.warnings as Array<Record<string, unknown>>).slice(0, 5).map((warning, index) => (
            <span className="small" key={index}>⚠ {String(warning.message ?? warning.code ?? "warning")}</span>
          ))}
          {Array.isArray(result.recommendations) && <span className="muted small">Next: {String((result.recommendations as unknown[]).slice(0, 2).join(" "))}</span>}
        </div>
      )}
      {tool.name === "list_analysis_capabilities" && (
        <>
          {capabilities.length > 0 ? (
            <div className="assistant-tool-list">
              {capabilities.map((capability) => (
                <div key={String(capability.type)}><b>{String(capability.title)}</b><span>{String(capability.description)}</span></div>
              ))}
            </div>
          ) : typeof result.error === "string" ? (
            <div className="assistant-error">{String(result.error)}</div>
          ) : (
            <div className="muted small">No analysis capabilities available.</div>
          )}
          {researchCapabilities.length > 0 && <div className="assistant-tool-list">
            {researchCapabilities.slice(0, 12).map((capability) => (
              <div key={String(capability.id)}><b>{String(capability.title)}</b><span>{String(capability.status)} · {String(capability.evidence)}</span></div>
            ))}
          </div>}
        </>
      )}
      {tool.name === "create_gene_bag" && hasBag && (
        <div className="assistant-bag-result"><b>{String(result.name)}</b><span>{Array.isArray(result.genes) ? `${result.genes.length} genes saved` : "Gene bag saved"}</span></div>
      )}
      {tool.name === "request_map_action" && hasMapAction && <div className="assistant-action-result">Map action requested</div>}
      {tool.name === "list_cell_types" && (
        <>
          {cellTypes.length > 0 ? (
            <div className="assistant-facts">
              <span><b>{cellTypes.length}</b> cell types</span>
              <span><b>{Number(result.total_cells).toLocaleString()}</b> total cells</span>
              <div className="assistant-tool-list">
                {cellTypes.slice(0, 12).map((ct) => (
                  <div key={String(ct.cell_type)}>
                    <b>{String(ct.cell_type)}</b>
                    <span>{Number(ct.cell_count).toLocaleString()} cells ({Number(ct.percentage)}%)</span>
                  </div>
                ))}
                {cellTypes.length > 12 && <span className="muted">+{cellTypes.length - 12} more</span>}
              </div>
            </div>
          ) : typeof result.error === "string" ? (
            <div className="assistant-facts">
              <div className="assistant-error">{String(result.error)}</div>
              {Array.isArray(result.available_annotations) && (result.available_annotations as unknown[]).length > 0 && (
                <span className="small">Available annotations: <b>{String((result.available_annotations as unknown[]).slice(0, 8).join(", "))}</b></span>
              )}
              {typeof result.suggestion === "string" && <span className="muted small">{String(result.suggestion)}</span>}
            </div>
          ) : (
            <div className="muted small">No cell types found in this dataset.</div>
          )}
        </>
      )}
      {tool.name === "marker_genes" && (
        <>
          {markers.length > 0 ? (
            <div className="assistant-facts">
              <span>Markers for <b>{String(result.cell_type)}</b></span>
              <div className="assistant-tool-list">
                {markers.slice(0, 10).map((m, i) => (
                  <div key={i}>
                    <b>{String(m.gene)}</b>
                    {m.log2fc !== undefined && <span>log2FC: {Number(m.log2fc).toFixed(2)}</span>}
                    {m.score !== undefined && <span>score: {Number(m.score).toFixed(3)}</span>}
                  </div>
                ))}
              </div>
              {typeof result.source === "string" && <span className="muted small">Source: {String(result.source)}</span>}
            </div>
          ) : typeof result.error === "string" ? (
            <div className="assistant-facts" style={{ gridTemplateColumns: "1fr" }}>
              <span>Markers for <b>{String(result.cell_type ?? "this cell type")}</b></span>
              <div className="assistant-error">{String(result.error)}</div>
              {Array.isArray(result.closest_matches) && (result.closest_matches as unknown[]).length > 0 && (
                <span className="small">Did you mean: <b>{String((result.closest_matches as unknown[]).slice(0, 6).join(", "))}</b></span>
              )}
              {Array.isArray(result.available_cell_types) && (result.available_cell_types as unknown[]).length > 0 && (
                <span className="small">Available (first 20): {String((result.available_cell_types as unknown[]).slice(0, 20).join(", "))}</span>
              )}
              {Array.isArray(result.available_annotations) && (result.available_annotations as unknown[]).length > 0 && (
                <span className="small">Available annotation columns: <b>{String((result.available_annotations as unknown[]).slice(0, 6).join(", "))}</b></span>
              )}
              {typeof result.suggestion === "string" && <span className="muted small">{String(result.suggestion)}</span>}
            </div>
          ) : (
            <div className="muted small">No marker data available for {String(result.cell_type ?? "this cell type")}.</div>
          )}
        </>
      )}
      {tool.name === "gene_expression" && (
        <>
          {typeof result.error === "string" ? (
            <div className="assistant-facts" style={{ gridTemplateColumns: "1fr" }}>
              <span>Gene: <b>{String(result.gene ?? "unknown")}</b></span>
              <div className="assistant-error">{String(result.error)}</div>
              {Array.isArray(result.suggestions) && (result.suggestions as unknown[]).length > 0 && (
                <span className="small">Did you mean: <b>{String((result.suggestions as unknown[]).slice(0, 6).join(", "))}</b></span>
              )}
              {Array.isArray(result.available_examples) && (result.available_examples as unknown[]).length > 0 && (
                <span className="small">Examples: {String((result.available_examples as unknown[]).slice(0, 12).join(", "))}</span>
              )}
              {typeof result.suggestion === "string" && <span className="muted small">{String(result.suggestion)}</span>}
            </div>
          ) : (
            <div className="assistant-facts">
              <span><b>{String(result.gene)}</b></span>
              <span>Mean: <b>{typeof result.mean_expression === "number" ? result.mean_expression.toFixed(4) : String(result.mean_expression)}</b></span>
              <span>% expressing: <b>{typeof result.pct_expressing === "number" ? `${result.pct_expressing}%` : String(result.pct_expressing)}</b></span>
              {exprByGroup.length > 0 && (
                <div className="assistant-tool-list">
                  {exprByGroup.slice(0, 8).map((g, i) => (
                    <div key={i}>
                      <b>{String(g.group)}</b>
                      <span>mean: {Number(g.mean).toFixed(4)} ({Number(g.pct)}%)</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </>
      )}
      {tool.name === "coexpression" && (
        <>
          {pairs.length > 0 ? (
            <div className="assistant-tool-list">
              {pairs.slice(0, 10).map((p, i) => (
                <div key={i}>
                  <b>{String(p.gene_a)} ↔ {String(p.gene_b)}</b>
                  <span>r = {Number(p.pearson_r).toFixed(3)}</span>
                </div>
              ))}
            </div>
          ) : typeof result.error === "string" ? (
            <div className="assistant-facts" style={{ gridTemplateColumns: "1fr" }}>
              <div className="assistant-error">{String(result.error)}</div>
              {Array.isArray(result.found_genes) && (result.found_genes as unknown[]).length > 0 && (
                <span className="small">Found: <b>{String((result.found_genes as unknown[]).join(", "))}</b></span>
              )}
              {Array.isArray(result.missing_genes) && (result.missing_genes as unknown[]).length > 0 && (
                <span className="small">Missing: {String((result.missing_genes as unknown[]).join(", "))}</span>
              )}
              {Array.isArray(result.suggestions) && (result.suggestions as unknown[]).length > 0 && (
                <span className="small">Suggestions: <b>{String((result.suggestions as unknown[]).slice(0, 6).join(", "))}</b></span>
              )}
              {typeof result.suggestion === "string" && <span className="muted small">{String(result.suggestion)}</span>}
            </div>
          ) : (
            <div className="muted small">Could not compute coexpression.</div>
          )}
        </>
      )}
      {tool.name === "similar_expression" && (
        <>
          {similarGenes.length > 0 ? (
            <div className="assistant-facts">
              <span>Similar to <b>{String(result.query_gene)}</b></span>
              <div className="assistant-tool-list">
                {similarGenes.slice(0, 10).map((g, i) => (
                  <div key={i}>
                    <b>{String(g.gene)}</b>
                    <span>r = {Number(g.pearson_r).toFixed(3)}</span>
                  </div>
                ))}
              </div>
            </div>
          ) : typeof result.error === "string" ? (
            <div className="assistant-facts" style={{ gridTemplateColumns: "1fr" }}>
              <span>Query: <b>{String(result.query_gene ?? "unknown")}</b></span>
              <div className="assistant-error">{String(result.error)}</div>
              {Array.isArray(result.suggestions) && (result.suggestions as unknown[]).length > 0 && (
                <span className="small">Did you mean: <b>{String((result.suggestions as unknown[]).slice(0, 6).join(", "))}</b></span>
              )}
              {Array.isArray(result.available_examples) && (result.available_examples as unknown[]).length > 0 && (
                <span className="small">Examples: {String((result.available_examples as unknown[]).slice(0, 10).join(", "))}</span>
              )}
              {typeof result.suggestion === "string" && <span className="muted small">{String(result.suggestion)}</span>}
            </div>
          ) : (
            <div className="muted small">Could not find similar genes for {String(result.query_gene ?? "this gene")}.</div>
          )}
        </>
      )}
      {isAnalysisRun && (
        <div className="assistant-facts">
          <span className={result.status === "submitted" ? "status-ok" : "status-err"}>
            {String(result.status).replace(/_/g, " ")}
          </span>
          <span>Run: <b>{String(result.analysis_run_id).slice(-12)}</b></span>
          {typeof result.name === "string" && <span>{String(result.name)}</span>}
          {typeof result.next === "string" && <span className="muted small">{String(result.next)}</span>}
        </div>
      )}
      {tool.name === "analysis_results" && (
        <div className="assistant-facts" style={{ gridTemplateColumns: "1fr" }}>
          <span><b>{String(result.analysis_type ?? "analysis")}</b> · {String(result.status ?? "unknown")} · {String(result.total ?? 0)} rows</span>
          {analysisRows.slice(0, 8).map((row, index) => (
            <div className="assistant-tool-list" key={index}><b>{String(row.gene ?? row.tf ?? row.regulon ?? row.cell_type ?? `row ${index + 1}`)}</b><span>{Object.entries(row).slice(0, 4).map(([key, value]) => `${key}: ${String(value)}`).join(" · ")}</span></div>
          ))}
        </div>
      )}
      {tool.name === "analysis_results" && typeof result.message === "string" && (
        <div className="assistant-facts"><span className="muted">{String(result.message)}</span></div>
      )}
      {tool.name === "trajectory_analysis" && trajectoryRows.length > 0 && (
        <div className="assistant-tool-list">
          {trajectoryRows.slice(0, 12).map((row, index) => (
            <div key={index}><b>{index + 1}. {String(row.cell_type)}</b><span>pseudotime {Number(row.mean_pseudotime).toFixed(3)} · n={String(row.cells)}</span></div>
          ))}
        </div>
      )}
      {tool.name === "tf_expression" && tfRows.length > 0 && (
        <div className="assistant-tool-list">
          {tfRows.slice(0, 10).map((row, index) => (
            <div key={index}><b>{String(row.tf)}</b><span>{String(row.pct_expressing)}% expressing · mean {String(row.mean_expression)}</span></div>
          ))}
        </div>
      )}
      {isWorkflow && (
        <div className="assistant-facts">
          <span>Comparing <b>{String(result.cell_type)}</b></span>
          <span>{String(result.summary)}</span>
          {Object.entries(steps).map(([key, step]) => (
            <div key={key} className="assistant-tool-list">
              <b>{key.replace(/_/g, " ")}</b>
              <span>{typeof step.status === "string" ? String(step.status) : "unknown"}</span>
              {typeof step.analysis_run_id === "string" && <span className="muted">Run: {String(step.analysis_run_id).slice(-12)}</span>}
            </div>
          ))}
        </div>
      )}
      {(noteTools.includes(tool.name)) && typeof result.note === "string" && (
        <div className="assistant-facts">
          <span className="muted">{String(result.note)}</span>
          {typeof result.suggestion === "string" && <span className="small">{String(result.suggestion)}</span>}
        </div>
      )}
      {vizTools.includes(tool.name) && hasMapAction && (
        <div className="assistant-action-result">Visualization requested</div>
      )}
      {typeof result.image_data === "string" && (result.image_data as string).startsWith("data:image/") && (
        <PlotImage imageData={result.image_data as string} title={String(result.plot_type ?? "plot")} />
      )}
      {typeof result.plot_error === "string" && (
        <div className="assistant-error">{String(result.plot_error)}</div>
      )}
      {/* Catch-all: surface tool error for any tool that reports one and wasn't rendered above */}
      {typeof result.error === "string" &&
        !["list_datasets", "inspect_dataset", "list_analysis_capabilities", "list_cell_types", "marker_genes", "gene_expression", "coexpression", "similar_expression", "create_gene_bag", "request_map_action", "get_scientific_state", "create_hypothesis", "recommend_next_analysis", "detect_contradictions", "literature_grounding", "propose_experiments", "cross_dataset_compare"].includes(tool.name) && (
        <div className="assistant-error">{String(result.error)}</div>
      )}
      {tool.name === "gene_set_enrichment" && Array.isArray(result.gene_set) && (result.gene_set as unknown[]).length > 0 && (
        <div className="assistant-facts">
          <span><b>{String(result.gene_count ?? 0)}</b> genes</span>
          <span className="small">{String((result.gene_set as unknown[]).slice(0, 8).join(", "))}</span>
        </div>
      )}
      {tool.name === "gene_set_enrichment" && enrichmentRows.length > 0 && (
        <div className="assistant-tool-list">
          {enrichmentRows.slice(0, 8).map((row, index) => (
            <div key={index}><b>{String(row.gene_set)}</b><span>{String(row.overlap_count)} genes · FDR {Number(row.fdr).toExponential(2)}</span></div>
          ))}
        </div>
      )}
      {tool.name === "pathway_activity" && Array.isArray(result.by_group) && (
        <div className="assistant-tool-list">
          {(result.by_group as Array<Record<string, unknown>>).slice(0, 8).map((row, index) => (
            <div key={index}><b>{String(row.group)}</b><span>score {Number(row.mean_score).toFixed(4)} · {String(row.pct_above_zero)}% above zero</span></div>
          ))}
        </div>
      )}
      {tool.name === "pathway_activity" && typeof result.method === "string" && (
        <div className="assistant-facts"><span className="muted small">{String(result.method)}</span></div>
      )}
      {tool.name === "pathway_activity" && Array.isArray(result.limitations) && (
        <div className="assistant-facts"><span className="muted small">{(result.limitations as unknown[]).slice(0, 2).join(" ")}</span></div>
      )}
      {tool.name === "ubiquitous_genes" && Array.isArray(result.common_housekeeping) && (
        <div className="assistant-facts">
          <span>Housekeeping: <b>{String((result.common_housekeeping as unknown[]).slice(0, 6).join(", "))}</b></span>
        </div>
      )}
      {tool.name === "ligand_expression" && Array.isArray(result.ligands) && (
        <div className="assistant-tool-list">
          {(result.ligands as Array<Record<string, unknown>>).slice(0, 8).map((ligand, i) => (
            <div key={i}><b>{String(ligand.gene)}</b><span>{String(ligand.pct_expressing)}% of cells · mean {String(ligand.mean_expression)}</span></div>
          ))}
        </div>
      )}
      {tool.name === "ubiquitous_genes" && Array.isArray(result.ubiquitous_candidates) && (
        <div className="assistant-tool-list">
          {(result.ubiquitous_candidates as Array<Record<string, unknown>>).slice(0, 8).map((gene, i) => (
            <div key={i}><b>{String(gene.gene)}</b><span>{String(gene.pct_expressing)}% of cells · mean {String(gene.mean_expression)}</span></div>
          ))}
        </div>
      )}
      {tool.name === "cell_cell_communication" && Array.isArray(result.ligand_receptor_pairs) && (
        <div className="assistant-tool-list">
          {(result.ligand_receptor_pairs as Array<Record<string, unknown>>).slice(0, 5).map((p, i) => (
            <div key={i}>
              <b>{String(p.ligand)} → {String(p.receptor)}</b>
            </div>
          ))}
        </div>
      )}
      {tool.name === "cell_cell_communication" && pairs.length > 0 && (
        <div className="assistant-tool-list">
          {pairs.slice(0, 8).map((pair, index) => (
            <div key={index}><b>{String(pair.ligand)} → {String(pair.receptor)}</b><span>{String(pair.sender)} → {String(pair.receiver)} · FDR {pair.fdr === undefined ? "n/a" : Number(pair.fdr).toExponential(2)}</span></div>
          ))}
        </div>
      )}
      {tool.name === "cell_cell_communication" && typeof result.method === "string" && (
        <div className="assistant-facts"><span className="muted small">{String(result.method)}</span></div>
      )}
      {tool.name === "cell_cell_communication" && Array.isArray(result.limitations) && (
        <div className="assistant-facts"><span className="muted small">{(result.limitations as unknown[]).slice(0, 2).join(" ")}</span></div>
      )}
      {tool.name === "get_scientific_state" && (
        <div className="assistant-facts" style={{ gridTemplateColumns: "1fr" }}>
          {typeof result.analysis_count === "number" && (
            <span>Analyses completed: <b>{String(result.analysis_count)}</b></span>
          )}
          {typeof result.findings === "object" && result.findings && (
            <div className="assistant-tool-list">
              {Object.entries(result.findings as Record<string, unknown>).slice(0, 5).map(([cat, items]) => (
                <div key={cat}>
                  <b>{cat}</b>
                  <span className="small">{Array.isArray(items) ? `${items.length} finding(s)` : ""}</span>
                </div>
              ))}
            </div>
          )}
          {Array.isArray(result.recommendations) && (
            <div className="assistant-tool-list">
              {(result.recommendations as Array<Record<string, unknown>>).filter(r => r.status === "recommended").slice(0, 3).map((r, i) => (
                <div key={i} className="row between">
                  <b>{String(r.label)}</b>
                  <span className="muted small">{String(r.reason)}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
      {tool.name === "create_hypothesis" && typeof result.hypothesis === "object" && result.hypothesis && (
        <div className="assistant-facts">
          <span>Hypothesis <b>{String((result.hypothesis as Record<string, unknown>).status)}</b></span>
          <span className="small" style={{ gridColumn: "1 / -1" }}>
            {(result.hypothesis as Record<string, unknown>).statement as string}
          </span>
        </div>
      )}
      {tool.name === "recommend_next_analysis" && (
        <div className="assistant-facts">
          {result.all_complete ? (
            <span className="status-ok">All analyses complete</span>
          ) : (
            <>
              {result.next_best && typeof result.next_best === "object" && (
                <span>Next: <b>{String((result.next_best as Record<string, unknown>).label)}</b></span>
              )}
              {Array.isArray(result.recommended) && (result.recommended as Array<Record<string, unknown>>).slice(0, 4).map((r, i) => (
                <span key={i} className="small">{String(r.label)}: {String(r.reason)}</span>
              ))}
            </>
          )}
        </div>
      )}
      {tool.name === "detect_contradictions" && (
        <div className="assistant-facts" style={{ gridTemplateColumns: "1fr" }}>
          {Array.isArray(result.contradictions) && (result.contradictions as Array<Record<string, unknown>>).length > 0 ? (
            <>
              <span>Found <b>{String((result.contradictions as Array<Record<string, unknown>>).length)}</b> potential contradiction(s)</span>
              {(result.contradictions as Array<Record<string, unknown>>).slice(0, 5).map((c, i) => (
                <div key={i} className="assistant-tool-list" style={{ borderLeft: `3px solid ${c.severity === "high" ? "var(--fly-error, #e74c3c)" : "var(--fly-warning, #f39c12)"}`, paddingLeft: 8 }}>
                  <b>{c.type === "direct_conflict" ? "⚠ Direct Conflict" : "⚡ Cross-Modal"}</b>
                  <span className="small">{String(c.entity)} — {String(c.explanation).slice(0, 120)}</span>
                  {typeof c.recommendation === "string" && <span className="muted small">{String(c.recommendation)}</span>}
                </div>
              ))}
              {(result.contradictions as Array<Record<string, unknown>>).length > 5 && (
                <span className="muted small">+{(result.contradictions as Array<Record<string, unknown>>).length - 5} more</span>
              )}
            </>
          ) : (
            <span className="status-ok">{String(result.message ?? "No contradictions found")}</span>
          )}
        </div>
      )}
      {tool.name === "literature_grounding" && (
        <div className="assistant-facts" style={{ gridTemplateColumns: "1fr" }}>
          <span>{String(result.message)}</span>
          {Array.isArray(result.grounded) && (result.grounded as Array<Record<string, unknown>>).length > 0 && (
            <div className="assistant-tool-list">
              {(result.grounded as Array<Record<string, unknown>>).slice(0, 8).map((g, i) => (
                <div key={i}>
                  <b>{String(g.gene_symbol)}</b>
                  <a href={String(g.flybase_report_url)} target="_blank" rel="noopener noreferrer" className="small" style={{ color: "var(--fly-accent)" }}>FlyBase →</a>
                </div>
              ))}
            </div>
          )}
          {typeof result.suggestion === "string" && <span className="muted small">{String(result.suggestion)}</span>}
        </div>
      )}
      {tool.name === "propose_experiments" && (
        <div className="assistant-facts" style={{ gridTemplateColumns: "1fr" }}>
          {Array.isArray(result.proposals) && (result.proposals as Array<Record<string, unknown>>).length > 0 ? (
            <>
              <span>{String(result.summary)}</span>
              {(result.proposals as Array<Record<string, unknown>>).slice(0, 6).map((p, i) => (
                <div key={i} className="assistant-tool-list" style={{ borderLeft: `3px solid ${p.priority === "high" ? "var(--fly-accent)" : "var(--fly-muted)"}`, paddingLeft: 8 }}>
                  <b>{p.experiment_type === "computational" ? "💻" : p.experiment_type === "wet_lab" ? "🧪" : p.experiment_type === "validation" ? "✓" : "🔬"} {String(p.proposal)}</b>
                  <span className="small">Expected: {String(p.expected_outcome)}</span>
                  {typeof p.hypothesis === "string" && <span className="muted small">From: {String(p.hypothesis).slice(0, 100)}</span>}
                </div>
              ))}
              {(result.proposals as Array<Record<string, unknown>>).length > 6 && (
                <span className="muted small">+{(result.proposals as Array<Record<string, unknown>>).length - 6} more proposals</span>
              )}
            </>
          ) : (
            <span>{String(result.message ?? "No experiment proposals generated")}</span>
          )}
        </div>
      )}
      {tool.name === "cross_dataset_compare" && (
        <div className="assistant-facts" style={{ gridTemplateColumns: "1fr" }}>
          <span>{String(result.summary)}</span>
          {Array.isArray(result.overlaps) && (result.overlaps as Array<Record<string, unknown>>).length > 0 && (
            <>
              <span>Overlapping findings:</span>
              {(result.overlaps as Array<Record<string, unknown>>).slice(0, 5).map((o, i) => (
                <div key={i} className="assistant-tool-list">
                  <b>{String(o.entity)}</b>
                  <span className="small">{String(o.dataset_count)} datasets: {Array.isArray(o.datasets) ? (o.datasets as string[]).join(", ") : ""} · {String(o.consensus) === "consistent" ? "✓ consistent" : "⚠ mixed"}</span>
                </div>
              ))}
            </>
          )}
          {Array.isArray(result.divergences) && (result.divergences as Array<Record<string, unknown>>).length > 0 && (
            <>
              <span className="muted">Dataset-specific findings:</span>
              {(result.divergences as Array<Record<string, unknown>>).slice(0, 3).map((d, i) => (
                <div key={i} className="assistant-tool-list">
                  <b>{String(d.entity)}</b>
                  <span className="small">only in {String(d.dataset)} ({String(d.direction)})</span>
                </div>
              ))}
            </>
          )}
        </div>
      )}
    </div>
  );
}

function RichText({ content }: { content: string }) {
  return (
    <ReactMarkdown
      className="markdown-body"
      remarkPlugins={[remarkGfm]}
      components={{ a: MarkdownLink }}
    >
      {content}
    </ReactMarkdown>
  );
}

function MarkdownLink(props: React.AnchorHTMLAttributes<HTMLAnchorElement>) {
  const { children, ...rest } = props;
  return (
    <a {...rest} target="_blank" rel="noopener noreferrer" onClick={(event) => event.stopPropagation()}>
      {children}
    </a>
  );
}

function PlotImage({ imageData, title }: { imageData: string; title: string }) {
  const safeName = title.replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 40) || "plot";
  return (
    <div className="assistant-plot">
      <img src={imageData} alt={title} style={{ width: "100%", borderRadius: "6px 6px 0 0", display: "block" }} />
      <div className="row between" style={{ padding: "5px 8px", background: "var(--fly-panel-2)", borderRadius: "0 0 6px 6px", fontSize: 11 }}>
        <span className="muted">{title}</span>
        <a
          href={imageData}
          download={`${safeName}.png`}
          className="plot-download"
          style={{ color: "var(--fly-accent)", textDecoration: "none", fontSize: 11, fontWeight: 600 }}
        >
          ↓ Download
        </a>
      </div>
    </div>
  );
}

function PlannerCard({ planner }: { planner: Record<string, unknown> }) {
  const missing = Array.isArray(planner.missing_evidence) ? planner.missing_evidence as unknown[] : [];
  const available = Array.isArray(planner.available_evidence) ? planner.available_evidence as unknown[] : [];
  const tools = Array.isArray(planner.recommended_tools) ? planner.recommended_tools as unknown[] : [];
  return (
    <div className="assistant-planner">
      <div className="assistant-planner-header">
        <span className="assistant-planner-icon">🧪</span>
        <b>Scientific Plan</b>
        <span className="muted small">{typeof planner.estimated_runtime_minutes === "number" ? `~${planner.estimated_runtime_minutes} min` : ""}</span>
      </div>
      <div className="assistant-planner-body">
        <div className="assistant-planner-goal">{String(planner.goal ?? "")}</div>
        {typeof planner.strategy === "string" && <span className="small muted">{String(planner.strategy)}</span>}
        {tools.length > 0 && (
          <div className="assistant-planner-tools">
            <span className="small">Tools: {(tools as string[]).join(" → ")}</span>
          </div>
        )}
        <div className="assistant-planner-evidence">
          {available.length > 0 && <span className="status-ok small">✓ {String(available.join(", "))}</span>}
          {missing.length > 0 && <span className="status-err small">✗ Missing: {String(missing.join(", "))}</span>}
        </div>
      </div>
    </div>
  );
}

function CriticCard({ critic }: { critic: Record<string, unknown> }) {
  const warnings = Array.isArray(critic.warnings) ? critic.warnings as Array<Record<string, unknown>> : [];
  if (warnings.length === 0 && critic.status === "clean") return null;
  return (
    <div className={`assistant-critic assistant-critic-${critic.status}`}>
      <div className="assistant-critic-header">
        <span>{critic.status === "clean" ? "✓" : "⚠"}</span>
        <b>Review</b>
        <span className="small">{typeof critic.confidence === "number" ? `${Math.round(Number(critic.confidence) * 100)}% confidence` : ""}</span>
      </div>
      {warnings.length > 0 && (
        <div className="assistant-critic-warnings">
          {warnings.slice(0, 4).map((w, i) => (
            <div key={i} className={`assistant-critic-warning assistant-critic-${w.severity}`}>
              {String(w.message)}
            </div>
          ))}
          {warnings.length > 4 && <span className="muted small">+{warnings.length - 4} more</span>}
        </div>
      )}
    </div>
  );
}

function ReasoningBlock({ reasoning }: { reasoning: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="assistant-reasoning">
      <button
        className="assistant-reasoning-toggle"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
      >
        <span className="assistant-reasoning-icon">{open ? "▼" : "▶"}</span>
        {open ? "Hide reasoning" : "Reasoning available (click to expand)"}
      </button>
      {open && <div className="assistant-reasoning-body"><RichText content={reasoning} /></div>}
    </div>
  );
}

function sendMapAction(action: Record<string, unknown>) {
  const message = { type: "flybase-assistant-action", action };
  for (const frame of Array.from(document.querySelectorAll("iframe"))) {
    frame.contentWindow?.postMessage(message, window.location.origin);
  }
}

function sendMapContextRequest() {
  const message = { type: "flybase-request-map-context" };
  for (const frame of Array.from(document.querySelectorAll("iframe"))) {
    frame.contentWindow?.postMessage(message, window.location.origin);
  }
}
