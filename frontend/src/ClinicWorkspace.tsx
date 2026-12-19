import { useState, type ReactNode } from "react";
import { type Session } from "./api";
import { CalendarWorkspace } from "./CalendarWorkspace";
import { CallsWorkspace } from "./CallsWorkspace";
import { CampaignsWorkspace } from "./CampaignsWorkspace";
import { ClinicSetupWizard } from "./ClinicSetupWizard";
import { CrmWorkspace } from "./CrmWorkspace";
import { IntegrationsWorkspace } from "./IntegrationsWorkspace";
import { AnalyticsWorkspace, JourneysWorkspace, TasksWorkspace } from "./OperationsWorkspace";
import { ClinicPlatformApiPanel } from "./PlatformApiWorkspace";
import { ClinicWalletPanel } from "./BillingWorkspace";
import { WhatsAppSettings } from "./WhatsAppSettings";
import { WorkspaceOverview } from "./WorkspaceOverview";

type Section = "dashboard" | "leads" | "patients" | "appointments" | "calls" | "campaigns" | "tasks" | "analytics" | "agents" | "journeys" | "settings" | "setup" | "integrations" | "whatsapp" | "api" | "wallet";
type NavItem = { id: Section; label: string; icon: string; admin?: boolean };

const groups: { label: string; items: NavItem[] }[] = [
  { label: "DAILY", items: [
    { id: "dashboard", label: "Dashboard", icon: "▦" },
    { id: "leads", label: "Leads", icon: "◉" },
    { id: "patients", label: "Patients", icon: "♙" },
    { id: "appointments", label: "Appointments", icon: "▣" },
    { id: "calls", label: "Calls", icon: "☎" },
    { id: "tasks", label: "Needs a person", icon: "◌" },
  ] },
  { label: "AUTOMATE", items: [
    { id: "agents", label: "Agents", icon: "✦", admin: true },
    { id: "journeys", label: "Journeys", icon: "◇" },
    { id: "campaigns", label: "Campaigns", icon: "♧" },
    { id: "analytics", label: "Analytics", icon: "▥" },
  ] },
  { label: "CONNECT", items: [
    { id: "integrations", label: "Integrations & sources", icon: "⊕", admin: true },
    { id: "whatsapp", label: "WhatsApp templates", icon: "☏", admin: true },
    { id: "api", label: "API & webhooks", icon: "⌘", admin: true },
  ] },
  { label: "CLINIC", items: [
    { id: "setup", label: "Clinic setup wizard", icon: "⚙", admin: true },
    { id: "wallet", label: "Wallet & billing", icon: "₹", admin: true },
    { id: "settings", label: "Settings", icon: "☷", admin: true },
  ] },
];

const titles: Record<Section, string> = {
  dashboard: "Overview", leads: "Leads", patients: "Patients", appointments: "Appointments",
  calls: "Calls & recordings", campaigns: "Campaigns", tasks: "Needs a person",
  analytics: "Analytics", agents: "Agents", journeys: "Journeys", settings: "Settings",
  setup: "Clinic setup", integrations: "Integrations & sources", whatsapp: "WhatsApp templates",
  api: "API & webhooks", wallet: "Wallet & billing",
};

export function ClinicWorkspace({ session, onLogout, usersPanel }: {
  session: Session;
  onLogout: () => Promise<void>;
  usersPanel: ReactNode;
}) {
  const [section, setSection] = useState<Section>("dashboard");
  const [logoutError, setLogoutError] = useState("");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const admin = session.role === "clinic_admin";
  function navigate(id: string) { setSection(id as Section); setSidebarOpen(false); }

  let content: ReactNode;
  switch (section) {
    case "leads": content = <CrmWorkspace role={session.role} initialTab="leads" />; break;
    case "patients": content = <CrmWorkspace role={session.role} initialTab="patients" />; break;
    case "appointments": content = <CalendarWorkspace role={session.role} />; break;
    case "calls": content = <CallsWorkspace />; break;
    case "campaigns": content = <CampaignsWorkspace role={session.role} />; break;
    case "tasks": content = <TasksWorkspace role={session.role} />; break;
    case "analytics": content = <AnalyticsWorkspace role={session.role} navigate={navigate} />; break;
    case "journeys": content = <JourneysWorkspace role={session.role} navigate={navigate} />; break;
    case "agents": content = admin ? <ClinicSetupWizard key="agents" initialStep={4} /> : null; break;
    case "setup": content = admin ? <ClinicSetupWizard key="setup" /> : null; break;
    case "integrations": content = admin ? <IntegrationsWorkspace /> : null; break;
    case "whatsapp": content = admin ? <section className="content-area"><div className="section-heading"><div><p className="eyebrow">MESSAGING</p><h2>WhatsApp templates</h2><p className="muted">Connect your approved sender and map clinic messages.</p></div></div><WhatsAppSettings /></section> : null; break;
    case "api": content = admin ? <ClinicPlatformApiPanel /> : null; break;
    case "wallet": content = admin ? <ClinicWalletPanel /> : null; break;
    case "settings": content = admin ? usersPanel : null; break;
    default: content = <WorkspaceOverview clinicName={session.clinic?.name ?? "your clinic"} role={session.role} navigate={navigate} />;
  }

  return <div className="app-shell clinic-shell">
    <aside className={sidebarOpen ? "sidebar sidebar-open" : "sidebar"}>
      <div className="sidebar-brand"><span className="brand-mark" aria-hidden="true">✚</span><div><strong>Doctor CRM</strong><small>CLINIC WORKSPACE</small></div></div>
      <div className="workspace-switch"><span className="workspace-avatar">{session.clinic?.name?.charAt(0).toUpperCase() ?? "C"}</span><div><strong>{session.clinic?.name ?? "Clinic"}</strong><small>Healthcare workspace</small></div></div>
      <nav aria-label="Main navigation">{groups.map((group) => <div className="nav-group" key={group.label}><p className="nav-caption">{group.label}</p>{group.items.map((item) => <button key={item.id} className={section === item.id ? "nav-link selected" : "nav-link"} disabled={item.admin && !admin} onClick={() => navigate(item.id)}><span className="nav-icon" aria-hidden="true">{item.icon}</span>{item.label}</button>)}</div>)}</nav>
      <div className="sidebar-bottom"><span className="role-chip">{session.role.replace(/_/g, " ")}</span><small>{session.user.email}</small></div>
    </aside>
    <div className="main-column">
      <header className="topbar"><h1 className="sr-only">{session.clinic?.name ?? "Clinic"}</h1><div className="topbar-left"><button className="mobile-menu button-subtle" aria-label="Toggle navigation" aria-expanded={sidebarOpen} onClick={() => setSidebarOpen((value) => !value)}>☰</button><div className="breadcrumb"><span>Workspace</span><span aria-hidden="true">/</span><strong>{titles[section]}</strong></div></div><div className="topbar-right"><span className="clinic-pill">● Healthcare</span><button className="button-subtle" onClick={() => void onLogout().catch(() => setLogoutError("Could not sign out. Please try again."))}>Sign out</button></div></header>
      {logoutError && <p className="notice-error topbar-error" role="alert">{logoutError}</p>}
      {content}
    </div>
  </div>;
}
