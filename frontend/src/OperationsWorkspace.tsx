import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type Role } from "./api";

type Task = { id: string; task_type: string; title: string; details: string | null; status: string; assigned_role: string; created_at: string };
type Callback = { id: string; reason: string; due_at: string; status: string };
type Alert = { id: string; severity: string; message: string; status: string; created_at: string };
type Source = { source: string; campaign: string; leads: number; connected: number; booked: number; visited: number };
type Settings = Record<string, unknown> & { agent_name: string };

const flows = [
  { key: "reminder_enabled", title: "Appointment reminders", text: "Remind patients before their visit and support confirmation or rescheduling.", trigger: "Upcoming appointment" },
  { key: "delay_enabled", title: "Doctor delay notice", text: "Notify affected patients when the doctor is running late.", trigger: "Receptionist starts a delay broadcast" },
  { key: "post_care_enabled", title: "Post-treatment check-in", text: "Check on recovery and escalate concerning responses.", trigger: "After a recorded visit" },
  { key: "review_enabled", title: "Visit feedback", text: "Ask for feedback and send low ratings to the clinic team.", trigger: "After a recorded visit" },
  { key: "recall_enabled", title: "Dormant patient recall", text: "Reconnect with eligible patients after a long gap.", trigger: "Clinic starts a recall campaign" },
] as const;

function message(cause: unknown, fallback: string) {
  return cause instanceof ApiError ? cause.message : fallback;
}

export function TasksWorkspace({ role }: { role: Role }) {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [callbacks, setCallbacks] = useState<Callback[]>([]);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState<"open" | "all">("open");
  const canCompleteCallback = role === "clinic_admin" || role === "receptionist";

  const refresh = useCallback(async () => {
    try {
      const [t, c, a] = await Promise.all([
        api<{ items: Task[] }>("/api/clinic/tasks"),
        api<{ items: Callback[] }>("/api/clinic/callbacks"),
        api<{ items: Alert[] }>("/api/clinic/alerts"),
      ]);
      setTasks(t.items ?? []); setCallbacks(c.items ?? []); setAlerts(a.items ?? []); setError("");
    } catch (cause) { setError(message(cause, "Could not load clinic tasks.")); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  async function resolveTask(id: string) {
    setBusy(true);
    try { await api(`/api/clinic/tasks/${encodeURIComponent(id)}/resolve`, "POST"); await refresh(); }
    catch (cause) { setError(message(cause, "Could not resolve task.")); }
    finally { setBusy(false); }
  }
  async function completeCallback(id: string) {
    setBusy(true);
    try { await api(`/api/clinic/callbacks/${encodeURIComponent(id)}`, "PATCH", { status: "completed" }); await refresh(); }
    catch (cause) { setError(message(cause, "Could not complete callback.")); }
    finally { setBusy(false); }
  }

  const shownTasks = filter === "all" ? tasks : tasks.filter((item) => item.status !== "resolved");
  const shownCallbacks = filter === "all" ? callbacks : callbacks.filter((item) => item.status === "pending");
  return <section className="content-area" aria-label="Clinic tasks">
    <div className="section-heading"><div><p className="eyebrow">TEAM INBOX</p><h2>Needs a person</h2><p className="muted">Follow-ups, callbacks and doctor alerts in one place.</p></div><div className="inline-form"><button className={filter === "open" ? "button-primary" : "button-subtle"} onClick={() => setFilter("open")}>Open</button><button className={filter === "all" ? "button-primary" : "button-subtle"} onClick={() => setFilter("all")}>All</button></div></div>
    {error && <p className="notice-error" role="alert">{error}</p>}
    <div className="metric-grid compact-metrics"><div className="card metric-card"><span>Open tasks</span><strong>{tasks.filter((t) => t.status !== "resolved").length}</strong></div><div className="card metric-card"><span>Callbacks due</span><strong>{callbacks.filter((c) => c.status === "pending").length}</strong></div><div className="card metric-card"><span>Doctor alerts</span><strong>{alerts.filter((a) => a.status !== "resolved").length}</strong></div></div>
    <div className="card operation-panel"><h3>Team tasks</h3>{shownTasks.length === 0 ? <p className="muted">No team tasks in this view.</p> : <ul className="operation-list">{shownTasks.map((task) => <li key={task.id}><div><strong>{task.title}</strong><p>{task.details || task.task_type.replace(/_/g, " ")}</p><small>{task.assigned_role} · {new Date(task.created_at).toLocaleString("en-IN")}</small></div><span className="badge">{task.status}</span>{task.status !== "resolved" && <button className="button-subtle" disabled={busy} onClick={() => void resolveTask(task.id)}>Mark done</button>}</li>)}</ul>}</div>
    <div className="card operation-panel"><h3>Callbacks</h3>{shownCallbacks.length === 0 ? <p className="muted">No callbacks in this view.</p> : <ul className="operation-list">{shownCallbacks.map((callback) => <li key={callback.id}><div><strong>{callback.reason}</strong><p>Due {new Date(callback.due_at).toLocaleString("en-IN")}</p></div><span className="badge">{callback.status}</span>{canCompleteCallback && callback.status === "pending" && <button className="button-subtle" disabled={busy} onClick={() => void completeCallback(callback.id)}>Complete</button>}</li>)}</ul>}</div>
    <div className="card operation-panel"><h3>Doctor alerts</h3>{alerts.length === 0 ? <p className="muted">No doctor alerts.</p> : <ul className="operation-list">{alerts.map((alert) => <li key={alert.id}><div><strong>{alert.severity.toUpperCase()} · {alert.message}</strong><small>{new Date(alert.created_at).toLocaleString("en-IN")}</small></div><span className="badge">{alert.status}</span></li>)}</ul>}</div>
  </section>;
}

export function JourneysWorkspace({ role, navigate }: { role: Role; navigate: (section: string) => void }) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { void api<{ settings: Settings }>("/api/clinic/settings").then((data) => setSettings(data.settings)).catch((cause) => setError(message(cause, "Could not load journeys."))); }, []);

  async function toggle(key: string) {
    if (!settings || role !== "clinic_admin") return;
    setBusy(true);
    try {
      const next = { ...settings, [key]: settings[key] === false };
      const response = await api<{ settings: Settings }>("/api/clinic/settings", "PUT", next);
      setSettings(response.settings); setError("");
    } catch (cause) { setError(message(cause, "Could not update journey.")); }
    finally { setBusy(false); }
  }

  return <section className="content-area" aria-label="Clinic journeys">
    <div className="section-heading"><div><p className="eyebrow">AUTOMATE CARE</p><h2>Patient journeys</h2><p className="muted">Clinic workflows that follow the patient from booking through follow-up.</p></div>{role === "clinic_admin" && <button className="button-subtle" onClick={() => navigate("setup")}>Clinic settings</button>}</div>
    {error && <p className="notice-error" role="alert">{error}</p>}
    {!settings && !error && <p role="status">Loading journeys…</p>}
    <div className="journey-grid">{flows.map((flow) => <article className="card journey-card" key={flow.key}>
      <div className="journey-card-top"><span className="journey-icon" aria-hidden="true">↗</span><span className={settings?.[flow.key] === false ? "badge" : "badge badge-active"}>{!settings ? "Loading" : settings[flow.key] === false ? "Paused" : "Enabled"}</span></div>
      <h3>{flow.title}</h3><p>{flow.text}</p><small>Starts: {flow.trigger}</small>
      {role === "clinic_admin" && <button className="button-subtle" disabled={!settings || busy} onClick={() => void toggle(flow.key)}>{settings?.[flow.key] === false ? "Enable" : "Pause"}</button>}
    </article>)}</div>
    <div className="card operation-panel journey-help"><h3>How these journeys run</h3><p className="muted">Appointments, visits and clinic actions trigger the configured flows. Every call still checks consent, DND, calling hours and wallet balance before dialing.</p><div className="inline-form"><button className="button-subtle" onClick={() => navigate("appointments")}>Manage appointments</button><button className="button-subtle" onClick={() => navigate("campaigns")}>Calling campaigns</button></div></div>
  </section>;
}

export function AnalyticsWorkspace({ role, navigate }: { role: Role; navigate: (section: string) => void }) {
  const [sources, setSources] = useState<Source[]>([]);
  const [error, setError] = useState("");
  useEffect(() => { void api<{ items: Source[] }>("/api/clinic/reports/sources").then((data) => setSources(data.items ?? [])).catch((cause) => setError(message(cause, "Could not load source report."))); }, []);
  const total = sources.reduce((acc, item) => ({ leads: acc.leads + item.leads, connected: acc.connected + item.connected, booked: acc.booked + item.booked, visited: acc.visited + item.visited }), { leads: 0, connected: 0, booked: 0, visited: 0 });
  return <section className="content-area" aria-label="Clinic analytics">
    <div className="section-heading"><div><p className="eyebrow">ANALYTICS & REPORTS</p><h2>Lead source outcomes</h2><p className="muted">See which connected sources lead to conversations, bookings and visits.</p></div>{role === "clinic_admin" && <button className="button-subtle" onClick={() => navigate("integrations")}>Manage sources</button>}</div>
    {error && <p className="notice-error" role="alert">{error}</p>}
    <div className="metric-grid"><div className="card metric-card"><span>Leads</span><strong>{total.leads}</strong></div><div className="card metric-card"><span>Connected</span><strong>{total.connected}</strong></div><div className="card metric-card"><span>Booked</span><strong>{total.booked}</strong></div><div className="card metric-card"><span>Visited</span><strong>{total.visited}</strong></div></div>
    <div className="card table-wrap operation-panel"><h3>Campaigns and sources</h3>{sources.length === 0 ? <p className="muted">Source outcomes appear after leads arrive.</p> : <table><thead><tr><th>Source</th><th>Campaign</th><th>Leads</th><th>Connected</th><th>Booked</th><th>Visited</th></tr></thead><tbody>{sources.map((item) => <tr key={`${item.source}-${item.campaign}`}><td>{item.source}</td><td>{item.campaign}</td><td>{item.leads}</td><td>{item.connected}</td><td>{item.booked}</td><td>{item.visited}</td></tr>)}</tbody></table>}</div>
  </section>;
}
