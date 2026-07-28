import { FormEvent, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "../lib/apiClient";
import type { AssistantToolCall, GeneBag } from "../lib/types";

type ChatMessage = {
  id: string;
  role: "assistant" | "user";
  content: string;
  tools?: AssistantToolCall[];
  suggestions?: string[];
  mode?: "openrouter" | "fallback";
  model?: string | null;
};

const welcome: ChatMessage = {
  id: "welcome",
  role: "assistant",
  content:
    "I can help you navigate this workspace. Ask about available datasets, a dataset’s profile, or the analysis workflows you can run.",
  suggestions: ["What datasets are available?", "Which analysis workflows can I run?"],
};

export function AssistantPanel({ open, onClose, datasetId }: { open: boolean; onClose: () => void; datasetId?: string }) {
  const [messages, setMessages] = useState<ChatMessage[]>([welcome]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mapContext, setMapContext] = useState<Record<string, unknown>>({});
  const [explanation, setExplanation] = useState<{ title: string; body: string } | null>(null);
  const [bags, setBags] = useState<GeneBag[]>([]);
  const [showBags, setShowBags] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function onMapMessage(event: MessageEvent) {
      if (event.origin !== window.location.origin) return;
      if (event.data?.type === "flybase-map-context") {
        setMapContext(event.data.context ?? {});
      } else if (event.data?.type === "flybase-map-hover") {
        setMapContext((current) => ({ ...current, hover: event.data.hover ?? null }));
      } else if (event.data?.type === "flybase-map-action-result") {
        setMapContext((current) => ({ ...current, last_action: event.data }));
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
    setMessages((current) => [...current, { id: `user-${Date.now()}`, role: "user", content: trimmed }]);
    setBusy(true);
    try {
      const history = messages
        .filter((item) => item.id !== "welcome")
        .map((item) => ({ role: item.role, content: item.content }));
      const result = await api.assistantChat({ message: trimmed, page: window.location.pathname, dataset_id: datasetId, history, map_context: mapContext });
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
        },
      ]);
      if (result.provider_error) setError(result.provider_error);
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

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void submit(draft);
  }

  if (!open) return null;

  const hover = mapContext.hover as Record<string, unknown> | undefined;
  const hoverValues = (hover?.values as Record<string, unknown> | undefined) ?? {};

  return (
    <aside className="assistant-panel" aria-label="Flybase assistant">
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
        <div className="row between"><b>Gene bags</b><button onClick={() => api.listBags(datasetId).then(setBags).catch(() => undefined)}>Refresh</button></div>
        {!bags.length && <span className="muted small">Ask the assistant to create a bag, for example “save these markers as a bag”.</span>}
        {bags.map((bag) => <div className="assistant-bag" key={bag.gene_bag_id}><b>{bag.name}</b><span>{bag.genes.slice(0, 8).join(", ")}{bag.genes.length > 8 ? ` +${bag.genes.length - 8}` : ""}</span></div>)}
      </div>}

      <div className="assistant-body">
        {hover && <div className="assistant-hover"><div className="row between"><b>Hovered cell</b><button onClick={() => void submit("Explain the currently hovered cell using the available evidence.")} disabled={busy}>Explain</button></div><span>Cell {String(hover.cell_index)}</span><small>{Object.entries(hoverValues).slice(0, 4).map(([key, value]) => `${key}: ${String(value)}`).join(" · ")}</small></div>}              {explanation && <div className="assistant-explanation"><div className="row between"><b>{explanation.title}</b><button onClick={() => setExplanation(null)}>×</button></div><RichText content={explanation.body} /></div>}
        <div className="assistant-thread">
          {messages.map((message) => (
            <div key={message.id} className={`assistant-message ${message.role}`}>
              <div className="assistant-bubble">
                {message.role === "assistant" ? <RichText content={message.content} /> : message.content}
              </div>
              {message.mode && <div className="assistant-mode">{message.mode === "openrouter" ? `OpenRouter · ${message.model ?? "model"}` : "Local fallback"}</div>}
              {message.tools?.map((tool) => <ToolCard key={`${message.id}-${tool.name}`} tool={tool} />)}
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
          <div ref={endRef} />
        </div>
        {error && <div className="assistant-error">{error}</div>}
      </div>

      <form className="assistant-composer" onSubmit={onSubmit}>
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

function ToolCard({ tool }: { tool: AssistantToolCall }) {
  const result = tool.result;
  const datasets = Array.isArray(result.datasets) ? result.datasets as Array<Record<string, unknown>> : [];
  const capabilities = Array.isArray(result.capabilities) ? result.capabilities as Array<Record<string, unknown>> : [];
  const hasBag = typeof result.gene_bag_id === "string";
  const hasMapAction = !!result.ui_action && typeof result.ui_action === "object";

  return (
    <div className="assistant-tool">
      <div className="assistant-tool-heading"><span>↳</span><b>{tool.label}</b><span className="assistant-tool-status">done</span></div>
      {tool.name === "list_datasets" && datasets.length > 0 && (
        <div className="assistant-tool-list">
          {datasets.map((dataset) => (
            <div key={String(dataset.dataset_id)}>
              <b>{String(dataset.name)}</b>
              <span>{String(dataset.organism)} · {Number(dataset.cells).toLocaleString()} cells</span>
            </div>
          ))}
        </div>
      )}
      {tool.name === "inspect_dataset" && (
        <div className="assistant-facts">
          <span><b>{Number(result.cells).toLocaleString()}</b> cells</span>
          <span><b>{Number(result.genes).toLocaleString()}</b> genes</span>
          <span><b>{Array.isArray(result.obs_columns) ? result.obs_columns.length : 0}</b> metadata fields</span>
        </div>
      )}
      {tool.name === "list_analysis_capabilities" && capabilities.length > 0 && (
        <div className="assistant-tool-list">
          {capabilities.map((capability) => (
            <div key={String(capability.type)}><b>{String(capability.title)}</b><span>{String(capability.description)}</span></div>
          ))}
        </div>
      )}
      {tool.name === "create_gene_bag" && hasBag && (
        <div className="assistant-bag-result"><b>{String(result.name)}</b><span>{Array.isArray(result.genes) ? `${result.genes.length} genes saved` : "Gene bag saved"}</span></div>
      )}
      {tool.name === "request_map_action" && hasMapAction && <div className="assistant-action-result">Map action requested</div>}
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
