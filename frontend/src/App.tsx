import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type Clinic, type Role, type Session, type User } from "./api";
import { OwnerBillingPanel } from "./BillingWorkspace";
import { ClinicWorkspace } from "./ClinicWorkspace";

type OwnerTemplate = { id: string; call_type: string; version: number; prompt_text: string; tools: string[]; outcomes: string[] };
type PhoneNumberItem = { id: string; did: string; clinic_id: string | null; channels: number; inbound_enabled: boolean; outbound_enabled: boolean; active: boolean };

type AuthState = { kind: "loading" } | { kind: "signed_out" } | { kind: "error" } | { kind: "signed_in"; session: Session };

declare global {
  interface Window {
    google?: { accounts: { id: { initialize: (options: { client_id: string; callback: (response: { credential: string }) => void }) => void; renderButton: (element: HTMLElement, options: Record<string, string>) => void } } };
  }
}

function ErrorMessage({ message }: { message: string }) {
  return <p className="notice-error" role="alert">{message}</p>;
}

function Login({ onLogin }: { onLogin: () => Promise<void> }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [fullName, setFullName] = useState("");
  const [businessName, setBusinessName] = useState("");
  const [mobile, setMobile] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [googleClientId, setGoogleClientId] = useState("");
  const googleMount = useRef<HTMLDivElement>(null);
  const googleHandler = useRef<(credential: string) => void>(() => undefined);

  useEffect(() => {
    let active = true;
    void api<{ google_client_id: string }>("/api/auth/config").then((config) => {
      if (active) setGoogleClientId(config.google_client_id);
    }).catch(() => undefined);
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!googleClientId || !googleMount.current) return;
    const render = () => {
      if (!window.google || !googleMount.current) return;
      window.google.accounts.id.initialize({ client_id: googleClientId, callback: ({ credential }) => googleHandler.current(credential) });
      googleMount.current.replaceChildren();
      window.google.accounts.id.renderButton(googleMount.current, { theme: "outline", size: "large", text: "continue_with", shape: "pill", width: "400" });
    };
    if (window.google) render();
    else {
      let script = document.querySelector<HTMLScriptElement>('script[src="https://accounts.google.com/gsi/client"]');
      if (!script) { script = document.createElement("script"); script.src = "https://accounts.google.com/gsi/client"; script.async = true; script.defer = true; document.head.append(script); }
      script.addEventListener("load", render);
      return () => script?.removeEventListener("load", render);
    }
  }, [googleClientId]);

  async function googleSignIn(credential: string) {
    setBusy(true); setError("");
    try {
      await api("/api/auth/google", "POST", { credential, business_name: mode === "register" ? businessName.trim() : undefined });
      await onLogin();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Google sign-in could not complete.");
    } finally { setBusy(false); }
  }
  googleHandler.current = (credential) => { void googleSignIn(credential); };

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (mode === "register") {
        await api("/api/auth/register", "POST", { full_name: fullName.trim(), business_name: businessName.trim(), email: email.trim(), password, mobile });
      } else await api("/api/auth/login", "POST", { email: email.trim(), password });
      await onLogin();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not continue. Please try again.");
    } finally { setBusy(false); }
  }

  return <main className="auth-shell auth-page">
    <section className="auth-card card">
      <header className="auth-heading"><div className="auth-brand">DOC <span>CRM</span></div><h1>{mode === "login" ? "Welcome back" : "Create your workspace"}</h1></header>
      <div className="auth-body">
        <div className="auth-tabs"><button type="button" className={mode === "login" ? "active" : ""} onClick={() => { setMode("login"); setError(""); }}>Sign in</button><button type="button" className={mode === "register" ? "active" : ""} onClick={() => { setMode("register"); setError(""); }}>Create account</button></div>
        {googleClientId && <><div className="google-button" ref={googleMount} /><div className="auth-divider"><span>or continue with email</span></div></>}
        <form className="form-stack auth-form" onSubmit={submit}>
          {mode === "register" && <><label>Full name<input autoComplete="name" required minLength={2} maxLength={120} placeholder="Your full name" value={fullName} onChange={(event) => setFullName(event.target.value)} /></label><label>Business name<input autoComplete="organization" required minLength={2} maxLength={160} placeholder="Clinic or hospital name" value={businessName} onChange={(event) => setBusinessName(event.target.value)} /></label></>}
          <label>Email address<input autoComplete="email" type="email" maxLength={254} required value={email} placeholder="you@example.com" onChange={(event) => setEmail(event.target.value)} /></label>
          <label>Password<input autoComplete={mode === "login" ? "current-password" : "new-password"} type="password" minLength={mode === "register" ? 12 : 1} maxLength={128} required value={password} placeholder={mode === "register" ? "At least 12 characters" : "Your password"} onChange={(event) => setPassword(event.target.value)} /></label>
          {mode === "register" && <label>Mobile number<input autoComplete="tel-national" type="tel" inputMode="numeric" minLength={10} maxLength={16} required placeholder="10-digit Indian mobile number" value={mobile} onChange={(event) => setMobile(event.target.value)} /><small className="auth-help">Enter 10 digits, without +91.</small></label>}
          {error && <ErrorMessage message={error} />}
          <button className="button-primary auth-submit" disabled={busy}>{busy ? "Please wait…" : mode === "login" ? "Sign in" : "Create account"}</button>
        </form>
      </div>
    </section>
    <p className="auth-footer">Doctor CRM · A calmer way to care</p>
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

function OwnerWorkspace({ session, onLogout }: { session: Session; onLogout: () => Promise<void> }) {
  const [logoutError, setLogoutError] = useState("");
  return <div className="app-shell"><aside className="sidebar"><div className="sidebar-brand"><span className="brand-mark" aria-hidden="true">✚</span><div><strong>Doctor CRM</strong><small>PLATFORM</small></div></div>
    <nav aria-label="Main navigation"><div className="nav-group"><p className="nav-caption">MANAGE</p><button className="nav-link selected">Clinics</button></div></nav><div className="sidebar-bottom"><span className="role-chip">{roleLabel(session.role)}</span><small>{session.user.email}</small></div></aside>
    <div className="main-column"><header className="topbar"><div><span className="eyebrow">OWNER CONSOLE</span><h1>Platform overview</h1></div><button className="button-subtle" onClick={() => void onLogout().catch(() => setLogoutError("Could not sign out. Please try again."))}>Sign out</button></header>
      {logoutError && <ErrorMessage message={logoutError} />}
      <OwnerConsole />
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
  return auth.session.role === "platform_owner"
    ? <OwnerWorkspace session={auth.session} onLogout={logout} />
    : <ClinicWorkspace session={auth.session} onLogout={logout} usersPanel={<ClinicUsers />} />;
}
