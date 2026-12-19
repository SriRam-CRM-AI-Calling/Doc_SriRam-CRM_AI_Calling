import { useEffect, useState } from "react";
import { api, type Role } from "./api";

type Dashboard = {
  calls_today: number;
  connected_pct: number;
  appointments_booked_by_ai: number;
  hot_leads: number;
};
type Task = { id: string; title: string; task_type: string; status: string; created_at: string };
type Call = { id: string; call_type: string; status: string; outcome: string | null; created_at: string };

const empty: Dashboard = { calls_today: 0, connected_pct: 0, appointments_booked_by_ai: 0, hot_leads: 0 };

export function WorkspaceOverview({ clinicName, role, navigate }: {
  clinicName: string;
  role: Role;
  navigate: (section: string) => void;
}) {
  const [stats, setStats] = useState<Dashboard>(empty);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [calls, setCalls] = useState<Call[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    void Promise.allSettled([
      api<Dashboard>("/api/clinic/dashboard"),
      api<{ items: Task[] }>("/api/clinic/tasks"),
      api<{ items: Call[] }>("/api/clinic/calls"),
    ]).then(([dashboard, taskResult, callResult]) => {
      if (!active) return;
      if (dashboard.status === "fulfilled") setStats(dashboard.value);
      if (taskResult.status === "fulfilled") setTasks(taskResult.value.items ?? []);
      if (callResult.status === "fulfilled") setCalls(callResult.value.items ?? []);
      if ([dashboard, taskResult, callResult].some((result) => result.status === "rejected")) setError("Some clinic activity could not be loaded. Please refresh to try again.");
      setLoading(false);
    });
    return () => { active = false; };
  }, []);

  const openTasks = tasks.filter((task) => task.status !== "resolved");
  const metrics = [
    { label: "Calls today", value: stats.calls_today, detail: "Inbound and outbound" },
    { label: "Connected", value: `${stats.connected_pct}%`, detail: "Of today's calls" },
    { label: "Booked by AI", value: stats.appointments_booked_by_ai, detail: "Appointments created" },
    { label: "Hot leads", value: stats.hot_leads, detail: "Ready for follow-up" },
  ];

  return <section className="content-area workspace-overview" aria-label="Clinic overview">
    <div className="section-heading overview-heading">
      <div><p className="eyebrow">YOUR CLINIC TODAY</p><h2>Good to see you, {clinicName}</h2><p className="muted">A clear view of calls, bookings and patients who need your team.</p></div>
      <div className="inline-form">
        <button className="button-subtle" onClick={() => navigate("appointments")}>Open calendar</button>
        <button className="button-primary" onClick={() => navigate("leads")}>View leads</button>
      </div>
    </div>
    {error && <p className="notice-error" role="alert">{error}</p>}
    {loading && <p role="status">Loading clinic activity…</p>}
    <div className="metric-grid">{metrics.map((metric) => <div className="card metric-card" key={metric.label}>
      <span>{metric.label}</span><strong>{metric.value}</strong><small>{metric.detail}</small>
    </div>)}</div>
    <div className="overview-columns">
      <div className="card overview-panel">
        <div className="panel-heading"><div><h3>Needs your attention</h3><p className="muted">Open clinic tasks and escalations</p></div><button className="text-action" onClick={() => navigate("tasks")}>View tasks →</button></div>
        {openTasks.length === 0 ? <div className="calm-empty"><span aria-hidden="true">✓</span><strong>No open tasks</strong><p>New handoffs and follow-ups will appear here.</p></div> : <ul className="compact-list">{openTasks.slice(0, 5).map((task) => <li key={task.id}><span className="list-icon" aria-hidden="true">!</span><div><strong>{task.title}</strong><small>{task.task_type.replace(/_/g, " ")}</small></div></li>)}</ul>}
      </div>
      <div className="card overview-panel">
        <div className="panel-heading"><div><h3>Recent calls</h3><p className="muted">Latest AI and team call activity</p></div><button className="text-action" onClick={() => navigate("calls")}>Open calls →</button></div>
        {calls.length === 0 ? <div className="calm-empty"><span aria-hidden="true">◌</span><strong>No calls yet</strong><p>Calls and their outcomes will appear here.</p></div> : <ul className="compact-list">{calls.slice(0, 5).map((call) => <li key={call.id}><span className="list-icon" aria-hidden="true">☎</span><div><strong>{call.call_type.replace(/_/g, " ")}</strong><small>{call.outcome || call.status} · {new Date(call.created_at).toLocaleString("en-IN")}</small></div></li>)}</ul>}
      </div>
    </div>
    <div className="card overview-panel next-step-panel"><div><p className="eyebrow">WORK FROM ONE PLACE</p><h3>Set up the clinic, then start with a test call</h3><p className="muted">Add doctors and real availability, connect lead sources, and test the AI agent before calling patients.</p></div><div className="inline-form">
      {role === "clinic_admin" && <button className="button-subtle" onClick={() => navigate("setup")}>Clinic setup</button>}
      {role === "clinic_admin" && <button className="button-subtle" onClick={() => navigate("integrations")}>Lead sources</button>}
      <button className="button-primary" onClick={() => navigate(role === "clinic_admin" ? "agents" : "calls")}>{role === "clinic_admin" ? "Configure AI agent" : "View calls"}</button>
    </div></div>
  </section>;
}
