import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, ApiError, type Clinic, type Role, type Session, type User } from "./api";
import { ClinicWalletPanel, OwnerBillingPanel } from "./BillingWorkspace";
import { CalendarWorkspace } from "./CalendarWorkspace";
import { CallsWorkspace } from "./CallsWorkspace";
import { CampaignsWorkspace } from "./CampaignsWorkspace";
import { ClinicSetupWizard } from "./ClinicSetupWizard";
import { CrmWorkspace } from "./CrmWorkspace";
import { IntegrationsWorkspace } from "./IntegrationsWorkspace";
import { ClinicPlatformApiPanel } from "./PlatformApiWorkspace";

type OwnerTemplate = { id: string; call_type: string; version: number; prompt_text: string; tools: string[]; outcomes: string[] };
type PhoneNumberItem = { id: string; did: string; clinic_id: string | null; channels: number; inbound_enabled: boolean; outbound_enabled: boolean; active: boolean };

type AuthState = { kind: "loading" } | { kind: "signed_out" } | { kind: "error" } | { kind: "signed_in"; session: Session };

function ErrorMessage({ message }: { message: string }) {
  return <p className="notice-error" role="alert">{message}</p>;
}

function Login({ onLogin }: { onLogin: () => Promise<void> }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api("/api/auth/login", "POST", { email: email.trim(), password });
      await onLogin();
    } catch (cause) {
      setError(cause instanceof ApiError && cause.status === 401 ? "Email or password is incorrect." : "Could not sign in. Please try again.");
    } finally { setBusy(false); }
  }

  return <main className="auth-shell">
    <div className="brand-mark" aria-hidden="true">+</div>
    <p className="eyebrow">PRIVATE CLINIC WORKSPACE</p>
    <h1>Welcome back</h1>
    <p className="muted">Sign in to your clinic workspace.</p>
    <form className="card form-stack login-card" onSubmit={submit}>
      <label>Email<input autoComplete="username" type="email" maxLength={254} required value={email} onChange={(event) => setEmail(event.target.value)} /></label>
      <label>Password<input autoComplete="current-password" type="password" required value={password} onChange={(event) => setPassword(event.target.value)} /></label>
      {error && <ErrorMessage message={error} />}
      <button className="button-primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
    </form>
    <p className="auth-footer">Doctor CRM AI Calling</p>
  </main>;
}

function OwnerConsole() {
  const [ownerTab, setOwnerTab] = useState<"clinics" | "billing">("clinics");
  const [clinics, setClinics] = useState<Clinic[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [adminClinic, setAdminClinic] = useState<string | null>(null);
  const [adminEmail, setAdminEmail] = useState("");
  const [adminPassword, setAdminPassword] = useState("");
  const [tplClinic, setTplClinic] = useState<string | null>(null);
  const [templates, setTemplates] = useState<OwnerTemplate[]>([]);
  const [tplText, setTplText] = useState<Record<string, string>>({});
  const [numbers, setNumbers] = useState<PhoneNumberItem[]>([]);
  const [did, setDid] = useState("");
  const [didClinic, setDidClinic] = useState("");
  const [didChannels, setDidChannels] = useState("2");

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const cRes = await api<{ items: Clinic[] }>("/api/owner/clinics");
      setClinics(Array.isArray(cRes?.items) ? cRes.items : []);
      try {
        const nRes = await api<{ items: PhoneNumberItem[] }>("/api/owner/phone-numbers");
        setNumbers(Array.isArray(nRes?.items) ? nRes.items : []);
      } catch {
        setNumbers([]);
      }
      setError("");
    }
    catch { setError("Could not load clinics. Please try again."); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { void reload(); }, [reload]);

  async function createClinic(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError("");
    try {
      await api("/api/owner/clinics", "POST", { name: name.trim(), slug: slug.trim() });
      setName(""); setSlug(""); await reload();
    } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not create clinic."); }
    finally { setBusy(false); }
  }

  async function toggle(clinic: Clinic) {
    setBusy(true); setError("");
    try { await api(`/api/owner/clinics/${encodeURIComponent(clinic.id)}`, "PATCH", { enabled: !clinic.enabled }); await reload(); }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not update clinic."); }
    finally { setBusy(false); }
  }

  async function createAdmin(event: FormEvent) {
    event.preventDefault(); if (!adminClinic) return;
    setBusy(true); setError("");
    try {
      await api(`/api/owner/clinics/${encodeURIComponent(adminClinic)}/admins`, "POST", { email: adminEmail.trim(), password: adminPassword });
      setAdminClinic(null); setAdminEmail(""); setAdminPassword("");
    } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not create admin."); }
    finally { setBusy(false); }
  }

  async function openTemplates(clinicId: string) {
    setBusy(true); setError("");
    try {
      const res = await api<{ items: OwnerTemplate[] }>(`/api/owner/clinics/${encodeURIComponent(clinicId)}/templates`);
      setTplClinic(clinicId); setTemplates(res.items);
      setTplText(Object.fromEntries(res.items.map((t) => [t.call_type, t.prompt_text])));
    } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not load templates."); }
    finally { setBusy(false); }
  }

  async function saveTemplate(tpl: OwnerTemplate) {
    if (!tplClinic) return;
    setBusy(true); setError("");
    try {
      await api(`/api/owner/clinics/${encodeURIComponent(tplClinic)}/templates/${encodeURIComponent(tpl.call_type)}`, "PUT", {
        prompt_text: tplText[tpl.call_type] ?? tpl.prompt_text, tools: tpl.tools, outcomes: tpl.outcomes,
      });
      await openTemplates(tplClinic);
    } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not save template."); }
    finally { setBusy(false); }
  }

  return <section className="content-area" aria-label="Owner console">
    <div className="inline-form"><button className={ownerTab === "clinics" ? "button-primary" : "button-subtle"} onClick={() => setOwnerTab("clinics")}>Clinics</button><button className={ownerTab === "billing" ? "button-primary" : "button-subtle"} onClick={() => setOwnerTab("billing")}>Wallets &amp; margin</button></div>
    {ownerTab === "billing" ? <OwnerBillingPanel /> : <>
    <div className="section-heading"><div><p className="eyebrow">PLATFORM</p><h2>Clinics</h2><p className="muted">Manage clinic access and administrators.</p></div><span className="count-pill">{clinics.length} clinics</span></div>
    {error && <ErrorMessage message={error} />}
    <div className="card create-card"><h3>Add a clinic</h3><form className="inline-form" onSubmit={createClinic}>
      <label>Clinic name<input required maxLength={120} value={name} onChange={(event) => setName(event.target.value)} placeholder="e.g. Care Clinic" /></label>
      <label>Slug<input required maxLength={63} pattern="[a-z0-9]+(?:-[a-z0-9]+)*" title="Lowercase letters, numbers and hyphens" value={slug} onChange={(event) => setSlug(event.target.value)} placeholder="care-clinic" /></label>
      <button className="button-primary" disabled={busy}>Create clinic</button>
    </form></div>
    {loading ? <p role="status">Loading clinics…</p> : clinics.length === 0 ? <p className="card empty-state">No clinics yet.</p> : <div className="card table-wrap"><table><thead><tr><th>Clinic</th><th>Slug</th><th>Status</th><th>Actions</th></tr></thead><tbody>{clinics.map((clinic) => <tr key={clinic.id}>
      <td className="strong">{clinic.name}</td><td>{clinic.slug}</td><td><span className={clinic.enabled ? "badge badge-active" : "badge"}>{clinic.enabled ? "Active" : "Disabled"}</span></td>
      <td className="actions"><button className="button-subtle" disabled={busy} onClick={() => void toggle(clinic)}>{clinic.enabled ? "Disable" : "Enable"}</button><button className="button-subtle" onClick={() => setAdminClinic(clinic.id)}>Add admin</button><button className="button-subtle" onClick={() => void openTemplates(clinic.id)}>Templates</button></td>
    </tr>)}</tbody></table></div>}
    {adminClinic && <div className="card modal-card"><div className="section-heading"><h3>Add clinic admin</h3><button className="button-subtle" onClick={() => setAdminClinic(null)}>Cancel</button></div><form className="inline-form" onSubmit={createAdmin}>
      <label>Email<input type="email" required maxLength={254} value={adminEmail} onChange={(event) => setAdminEmail(event.target.value)} /></label>
      <label>Temporary password<input type="password" required minLength={12} value={adminPassword} onChange={(event) => setAdminPassword(event.target.value)} /></label>
      <button className="button-primary" disabled={busy}>Create admin</button>
    </form></div>}
    {tplClinic && <div className="card modal-card"><div className="section-heading"><h3>Agent templates (owner only)</h3><button className="button-subtle" onClick={() => setTplClinic(null)}>Close</button></div>
      {templates.map((tpl) => <div key={tpl.id} className="form-stack"><strong>{tpl.call_type} (v{tpl.version})</strong><textarea rows={4} value={tplText[tpl.call_type] ?? tpl.prompt_text} onChange={(e) => setTplText({ ...tplText, [tpl.call_type]: e.target.value })} /><button className="button-subtle" disabled={busy} onClick={() => void saveTemplate(tpl)}>Save {tpl.call_type}</button></div>)}
    </div>}
    <div className="card create-card"><h3>Phone numbers (DID)</h3><form className="inline-form" onSubmit={(e: FormEvent) => {
      e.preventDefault(); setBusy(true);
      void api("/api/owner/phone-numbers", "POST", { did: did.trim(), clinic_id: didClinic || null, channels: Number(didChannels), inbound_enabled: true, outbound_enabled: true })
        .then(() => { setDid(""); return reload(); })
        .catch((cause) => setError(cause instanceof ApiError ? cause.message : "Could not add DID."))
        .finally(() => setBusy(false));
    }}>
      <label>DID<input required value={did} onChange={(e) => setDid(e.target.value)} placeholder="+919484950416" /></label>
      <label>Clinic<select value={didClinic} onChange={(e) => setDidClinic(e.target.value)}><option value="">Unassigned</option>{clinics.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
      <label>Channels<input type="number" min={1} value={didChannels} onChange={(e) => setDidChannels(e.target.value)} /></label>
      <button className="button-primary" disabled={busy}>Add DID</button>
    </form><ul>{numbers.map((n) => <li key={n.id}>{n.did} — {n.channels} ch (in:{n.inbound_enabled ? "Y" : "N"}, out:{n.outbound_enabled ? "Y" : "N"})</li>)}</ul></div>
    </>}
  </section>;
}

const staffRoles: Role[] = ["clinic_admin", "receptionist", "doctor"];

function ClinicUsers() {
  const [users, setUsers] = useState<User[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<Role>("receptionist");
  const reload = useCallback(async () => {
    setLoading(true);
    try { setUsers((await api<{ items: User[] }>("/api/clinic/users")).items); setError(""); }
    catch { setError("Could not load team members. Please try again."); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { void reload(); }, [reload]);

  async function createUser(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError("");
    try { await api("/api/clinic/users", "POST", { email: email.trim(), password, role }); setEmail(""); setPassword(""); await reload(); }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not create team member."); }
    finally { setBusy(false); }
  }

  async function changeRole(user: User, nextRole: Role) {
    if (nextRole === user.role) return;
    setBusy(true); setError("");
    try { await api(`/api/clinic/users/${encodeURIComponent(user.id)}`, "PATCH", { role: nextRole }); await reload(); }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not update role."); }
    finally { setBusy(false); }
  }

  return <section className="content-area"><div className="section-heading"><div><p className="eyebrow">CLINIC SETTINGS</p><h2>Team members</h2><p className="muted">Give staff the access they need.</p></div><span className="count-pill">{users.length} members</span></div>
    {error && <ErrorMessage message={error} />}
    <div className="card create-card"><h3>Add a team member</h3><form className="inline-form" onSubmit={createUser}>
      <label>Email<input type="email" required maxLength={254} value={email} onChange={(event) => setEmail(event.target.value)} /></label>
      <label>Temporary password<input type="password" required minLength={12} value={password} onChange={(event) => setPassword(event.target.value)} /></label>
      <label>Role<select value={role} onChange={(event) => setRole(event.target.value as Role)}>{staffRoles.map((item) => <option key={item} value={item}>{roleLabel(item)}</option>)}</select></label>
      <button className="button-primary" disabled={busy}>Add member</button>
    </form></div>
    {loading ? <p role="status">Loading team members…</p> : users.length === 0 ? <p className="card empty-state">No team members yet.</p> : <div className="card table-wrap"><table><thead><tr><th>Email</th><th>Role</th></tr></thead><tbody>{users.map((user) => <tr key={user.id}><td className="strong">{user.email}</td><td><select aria-label={`Role for ${user.email}`} disabled={busy} value={user.role} onChange={(event) => void changeRole(user, event.target.value as Role)}>{staffRoles.map((item) => <option key={item} value={item}>{roleLabel(item)}</option>)}</select></td></tr>)}</tbody></table></div>}
  </section>;
}

function roleLabel(role: Role) {
  return ({ platform_owner: "Platform owner", clinic_admin: "Clinic admin", receptionist: "Receptionist", doctor: "Doctor" } as const)[role];
}

function DashboardCards() {
  const [stats, setStats] = useState({ calls_today: 0, connected_pct: 0, appointments_booked_by_ai: 0, hot_leads: 0 });
  useEffect(() => {
    void api<typeof stats>("/api/clinic/dashboard").then(setStats).catch(() => {});
  }, []);
  return <div className="inline-form">
    <div className="card"><strong>{stats.calls_today}</strong><p className="muted">Calls today</p></div>
    <div className="card"><strong>{stats.connected_pct}%</strong><p className="muted">Connected %</p></div>
    <div className="card"><strong>{stats.appointments_booked_by_ai}</strong><p className="muted">Booked by AI</p></div>
    <div className="card"><strong>{stats.hot_leads}</strong><p className="muted">Hot leads</p></div>
  </div>;
}

function Workspace({ session, onLogout }: { session: Session; onLogout: () => Promise<void> }) {
  const owner = session.role === "platform_owner";
  const [section, setSection] = useState<"dashboard" | "leads" | "patients" | "appointments" | "calls" | "campaigns" | "settings">(session.role === "clinic_admin" ? "settings" : "dashboard");
  const [settingsTab, setSettingsTab] = useState<"team" | "wizard" | "integrations" | "wallet" | "api">("team");
  const [logoutError, setLogoutError] = useState("");
  return <div className="app-shell"><aside className="sidebar"><div className="sidebar-brand"><span className="brand-mark" aria-hidden="true">+</span><div><strong>Doctor CRM</strong><small>AI CALLING</small></div></div>
    <p className="nav-caption">NAVIGATION</p><nav aria-label="Main navigation">
      {!owner && <>
        <button className={section === "dashboard" ? "nav-link selected" : "nav-link"} onClick={() => setSection("dashboard")}>Dashboard</button>
        <button className={section === "leads" ? "nav-link selected" : "nav-link"} onClick={() => setSection("leads")}>Leads</button>
        <button className={section === "patients" ? "nav-link selected" : "nav-link"} onClick={() => setSection("patients")}>Patients</button>
        <button className={section === "appointments" ? "nav-link selected" : "nav-link"} onClick={() => setSection("appointments")}>Appointments</button>
        <button className={section === "calls" ? "nav-link selected" : "nav-link"} onClick={() => setSection("calls")}>Calls</button>
        <button className={section === "campaigns" ? "nav-link selected" : "nav-link"} onClick={() => setSection("campaigns")}>Campaigns</button>
        <button className={section === "settings" ? "nav-link selected" : "nav-link"} disabled={session.role !== "clinic_admin"} title={session.role === "clinic_admin" ? undefined : "Coming soon"} onClick={() => setSection("settings")}>Settings</button>
      </>}
      {owner && <button className="nav-link selected">Clinics</button>}
    </nav><div className="sidebar-bottom"><span className="role-chip">{roleLabel(session.role)}</span><small>{session.user.email}</small></div></aside>
    <div className="main-column"><header className="topbar"><div><span className="eyebrow">{owner ? "OWNER CONSOLE" : "CLINIC WORKSPACE"}</span><h1>{owner ? "Platform overview" : session.clinic?.name ?? "Clinic workspace"}</h1></div><button className="button-subtle" onClick={() => void onLogout().catch(() => setLogoutError("Could not sign out. Please try again."))}>Sign out</button></header>
      {logoutError && <ErrorMessage message={logoutError} />}
      {owner ? <OwnerConsole /> : section === "campaigns" ? <CampaignsWorkspace role={session.role} /> : section === "calls" ? <CallsWorkspace /> : section === "appointments" ? <CalendarWorkspace role={session.role} /> : section === "leads" || section === "patients" ? <CrmWorkspace role={session.role} initialTab={section} /> : session.role === "clinic_admin" && section === "settings" ? <>
        <div className="content-area inline-form"><button className={settingsTab === "team" ? "button-primary" : "button-subtle"} onClick={() => setSettingsTab("team")}>Team members</button><button className={settingsTab === "wizard" ? "button-primary" : "button-subtle"} onClick={() => setSettingsTab("wizard")}>Clinic setup wizard</button><button className={settingsTab === "integrations" ? "button-primary" : "button-subtle"} onClick={() => setSettingsTab("integrations")}>Integrations &amp; sources</button><button className={settingsTab === "wallet" ? "button-primary" : "button-subtle"} onClick={() => setSettingsTab("wallet")}>Wallet &amp; billing</button><button className={settingsTab === "api" ? "button-primary" : "button-subtle"} onClick={() => setSettingsTab("api")}>API &amp; webhooks</button></div>
        {settingsTab === "team" ? <ClinicUsers /> : settingsTab === "wizard" ? <ClinicSetupWizard /> : settingsTab === "integrations" ? <IntegrationsWorkspace /> : settingsTab === "wallet" ? <ClinicWalletPanel /> : <ClinicPlatformApiPanel />}
      </> : <section className="content-area"><div className="section-heading"><div><p className="eyebrow">{roleLabel(session.role).toUpperCase()}</p><h2>Dashboard</h2></div></div><DashboardCards /></section>}
    </div></div>;
}

export default function App() {
  const [auth, setAuth] = useState<AuthState>({ kind: "loading" });
  const loadSession = useCallback(async (allowRefresh = false) => {
    setAuth({ kind: "loading" });
    try { setAuth({ kind: "signed_in", session: await api<Session>("/api/auth/me") }); }
    catch (cause) {
      if (cause instanceof ApiError && cause.status === 401 && allowRefresh) {
        try { setAuth({ kind: "signed_in", session: await api<Session>("/api/auth/refresh", "POST") }); }
        catch { setAuth({ kind: "signed_out" }); }
      } else setAuth({ kind: cause instanceof ApiError && cause.status === 401 ? "signed_out" : "error" });
    }
  }, []);
  useEffect(() => { void loadSession(true); }, [loadSession]);
  async function logout() { await api("/api/auth/logout", "POST"); setAuth({ kind: "signed_out" }); }
  if (auth.kind === "loading") return <main className="center-state" role="status">Loading your workspace…</main>;
  if (auth.kind === "error") return <main className="center-state"><ErrorMessage message="Could not connect to the clinic workspace." /><button className="button-primary" onClick={() => void loadSession(true)}>Try again</button></main>;
  if (auth.kind === "signed_out") return <Login onLogin={() => loadSession(false)} />;
  return <Workspace session={auth.session} onLogout={logout} />;
}
