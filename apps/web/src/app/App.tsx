import { NavLink, Navigate, Route, Routes } from "react-router-dom";
import { VisualizationRoute } from "../routes/VisualizationRoute";
import { ProcessingRoute } from "../routes/ProcessingRoute";

export function App() {
  return (
    <div style={{ maxWidth: 1100, margin: "0 auto", padding: "20px 24px" }}>
      <header className="row" style={{ justifyContent: "space-between", marginBottom: 20 }}>
        <div className="row" style={{ gap: 10 }}>
          <span style={{ fontSize: 20, fontWeight: 700, color: "var(--fly-accent)" }}>Flybase</span>
          <span className="muted">Platform</span>
        </div>
        <nav className="row" style={{ gap: 8 }}>
          <TabLink to="/">Visualization</TabLink>
          <TabLink to="/processing">Processing</TabLink>
        </nav>
      </header>
      <Routes>
        <Route path="/" element={<VisualizationRoute />} />
        <Route path="/processing" element={<ProcessingRoute />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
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
