import { useState } from "react";
import { NavLink, Navigate, Outlet, Route, Routes } from "react-router-dom";
import { VisualizationRoute } from "../routes/VisualizationRoute";
import { ProcessingRoute } from "../routes/ProcessingRoute";
import { ProcessingPlanRoute } from "../routes/ProcessingPlanRoute";
import { ProcessingRunRoute } from "../routes/ProcessingRunRoute";
import { ViewerPage } from "../routes/ViewerPage";
import { AnalysisRoute } from "../routes/AnalysisRoute";
import { AnalysisRunRoute } from "../routes/AnalysisRunRoute";
import { AssistantPanel } from "../components/AssistantPanel";

export function App() {
  return (
    <Routes>
      {/* Chrome (header + centered container) wraps the dashboard tabs. */}
      <Route element={<Chrome />}>
        <Route path="/" element={<VisualizationRoute />} />
        <Route path="/processing" element={<ProcessingRoute />} />
        <Route path="/processing/plans/:planId" element={<ProcessingPlanRoute />} />
        <Route path="/processing/runs/:jobId" element={<ProcessingRunRoute />} />
        <Route path="/analysis" element={<AnalysisRoute />} />
        <Route path="/analysis/runs/:runId" element={<AnalysisRunRoute />} />
      </Route>
      {/* Full-bleed viewer page — outside the chrome, fills the viewport. */}
      <Route path="/view/:datasetId" element={<ViewerPage />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

function Chrome() {
  const [assistantOpen, setAssistantOpen] = useState(false);

  return (
    <div className="chrome-shell">
      <header className="row chrome-header">
        <div className="row chrome-brand">
          <span style={{ fontSize: 20, fontWeight: 700, color: "var(--fly-accent)" }}>Flybase</span>
          <span className="muted">Platform</span>
        </div>
        <nav className="row chrome-nav">
          <TabLink to="/">Visualization</TabLink>
          <TabLink to="/processing">Processing</TabLink>
          <TabLink to="/analysis">Analysis</TabLink>
          <button className="assistant-toggle" onClick={() => setAssistantOpen((value) => !value)}>
            <span>✦</span> Assistant
          </button>
        </nav>
      </header>
      <Outlet />
      <AssistantPanel open={assistantOpen} onClose={() => setAssistantOpen(false)} />
    </div>
  );
}

function TabLink({ to, children }: { to: string; children: React.ReactNode }) {
  return (
    <NavLink
      to={to}
      style={({ isActive }) => ({
        padding: "8px 14px",
        borderRadius: 6,
        textDecoration: "none",
        color: isActive ? "#001" : "var(--fly-text)",
        background: isActive ? "var(--fly-accent)" : "var(--fly-panel-2)",
        border: "1px solid var(--fly-border)",
        fontWeight: 600,
      })}
      end={to === "/"}
    >
      {children}
    </NavLink>
  );
}
