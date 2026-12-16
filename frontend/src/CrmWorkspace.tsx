import { ChangeEvent, FormEvent, useCallback, useEffect, useState } from "react";
import { api, ApiError, apiUpload, type Role } from "./api";

type LeadItem = {
  id: string;
  patient_id: string;
  patient_name: string;
  patient_phone: string;
  city: string | null;
  source: string;
  campaign: string | null;
  specialty: string | null;
  stage: string;
  lost_reason: string | null;
  score: string;
  consent_source: string;
  consent_proof?: string | null;
  queued_for_call: boolean;
  created_at: string;
};

type LeadDetail = {
  lead: LeadItem;
  patient: { id: string; name: string; phone: string; city: string | null; opted_out: boolean; dnd: boolean };
  events: { id: string; event_type: string; detail: string | null; created_at: string }[];
  notes: { id: string; content: string; created_at: string }[];
  tags: { id: string; name: string }[];
};

type PatientProfile = {
  patient: { id: string; name: string; phone: string; city: string | null; opted_out: boolean; dnd: boolean };
  leads: LeadItem[];
  notes: { id: string; content: string; created_at: string }[];
  appointments: unknown[];
  calls: unknown[];
};

const STAGES = [
  "New",
  "Calling",
  "Contacted",
  "Interested",
  "Appointment booked",
  "Visited",
  "Treatment started",
  "Lost",
] as const;
const MAP_FIELDS = ["name", "phone", "city", "specialty", "campaign", "notes"] as const;

export function CrmWorkspace({ role, initialTab }: { role: Role; initialTab: "leads" | "patients" }) {
  const canWrite = role === "clinic_admin" || role === "receptionist";
  const [view, setView] = useState<"table" | "kanban" | "import" | "patient">(
    initialTab === "patients" ? "patient" : "table"
  );
  const [leads, setLeads] = useState<LeadItem[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const [filterStage, setFilterStage] = useState("");
  const [filterSource, setFilterSource] = useState("");
  const [filterSpecialty, setFilterSpecialty] = useState("");
  const [filterScore, setFilterScore] = useState("");

  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [specialty, setSpecialty] = useState("");
  const [consentSource, setConsentSource] = useState("staff_entered");
  const [consentProof, setConsentProof] = useState("");
  const [notesInput, setNotesInput] = useState("");

  const [drawer, setDrawer] = useState<LeadDetail | null>(null);
  const [newNote, setNewNote] = useState("");
  const [newTag, setNewTag] = useState("");
  const [drawerConsentProof, setDrawerConsentProof] = useState("");
  const [patientProfile, setPatientProfile] = useState<PatientProfile | null>(null);

  const [importFile, setImportFile] = useState<File | null>(null);
  const [previewHeaders, setPreviewHeaders] = useState<string[]>([]);
  const [previewRows, setPreviewRows] = useState<Record<string, string>[]>([]);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [queueOnImport, setQueueOnImport] = useState(false);
  const [importResult, setImportResult] = useState<{ created_count: number; rejected_count: number; rejected_rows: { row: number; reason: string }[] } | null>(null);

  const loadLeads = useCallback(async () => {
    const params = new URLSearchParams();
    if (filterStage) params.set("stage", filterStage);
    if (filterSource) params.set("source", filterSource);
    if (filterSpecialty) params.set("specialty", filterSpecialty);
    if (filterScore) params.set("score", filterScore);
    const qs = params.toString();
    try {
      const res = await api<{ items: LeadItem[] }>(`/api/clinic/leads${qs ? `?${qs}` : ""}`);
      setLeads(res.items);
      setError("");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not load leads.");
    }
  }, [filterScore, filterSource, filterSpecialty, filterStage]);

  useEffect(() => {
    void loadLeads();
  }, [loadLeads]);

  async function openLead(leadId: string) {
    try {
      setDrawer(await api<LeadDetail>(`/api/clinic/leads/${encodeURIComponent(leadId)}`));
      setError("");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not load lead.");
    }
  }

  async function openPatient(patientId: string) {
    try {
      setPatientProfile(await api<PatientProfile>(`/api/clinic/patients/${encodeURIComponent(patientId)}`));
      setView("patient");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not load patient.");
    }
  }

  async function createLead(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api("/api/clinic/leads", "POST", {
        name,
        phone,
        specialty: specialty || null,
        consent_source: consentSource,
        consent_proof: consentProof.trim() || null,
        notes: notesInput || null,
      });
      setName(""); setPhone(""); setSpecialty(""); setConsentProof(""); setNotesInput("");
      await loadLeads();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not create lead.");
    } finally {
      setBusy(false);
    }
  }

  async function changeStage(leadId: string, stage: string) {
    const lost_reason = stage === "Lost" ? window.prompt("Reason for Lost?") || "Not interested" : undefined;
    setBusy(true);
    try {
      await api(`/api/clinic/leads/${encodeURIComponent(leadId)}/stage`, "PATCH", { stage, lost_reason });
      await loadLeads();
      if (drawer && drawer.lead.id === leadId) await openLead(leadId);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not update stage.");
    } finally {
      setBusy(false);
    }
  }

  async function handlePreviewFile(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setImportFile(file);
    setImportResult(null);
    try {
      const res = await apiUpload<{ headers: string[]; preview_rows: Record<string, string>[]; saved_mapping: Record<string, string> }>("/api/clinic/leads/import/preview", file);
      setPreviewHeaders(res.headers);
      setPreviewRows(res.preview_rows);
      const auto: Record<string, string> = { ...res.saved_mapping };
      for (const f of MAP_FIELDS) {
        if (!auto[f] && res.headers.includes(f)) auto[f] = f;
      }
      setMapping(auto);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not preview file.");
    }
  }

  async function runImport(e: FormEvent) {
    e.preventDefault();
    if (!importFile) return;
    setBusy(true);
    setError("");
    try {
      const csrf = document.cookie.split("; ").find((p) => p.startsWith("doccrm_csrf="))?.split("=")[1];
      const form = new FormData();
      form.append("file", importFile);
      form.append("mapping_json", JSON.stringify(mapping));
      form.append("save_mapping", "true");
      form.append("add_to_calling_queue", String(queueOnImport));
      const res = await fetch("/api/clinic/leads/import/run", {
        method: "POST",
        credentials: "include",
        headers: csrf ? { "X-CSRF-Token": decodeURIComponent(csrf) } : {},
        body: form,
      });
      if (!res.ok) throw new ApiError(res.status, "Import failed.");
      setImportResult(await res.json());
      await loadLeads();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Import failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="content-area" aria-label="CRM Workspace">
      <div className="section-heading">
        <div>
          <p className="eyebrow">PATIENT &amp; LEAD CRM</p>
          <h2>{view === "patient" ? "Patient profile" : "Leads"}</h2>
        </div>
        <div className="inline-form">
          <button className={view === "table" ? "button-primary" : "button-subtle"} onClick={() => setView("table")}>Table</button>
          <button className={view === "kanban" ? "button-primary" : "button-subtle"} onClick={() => setView("kanban")}>Kanban</button>
          {canWrite && <button className={view === "import" ? "button-primary" : "button-subtle"} onClick={() => setView("import")}>Import Excel/CSV</button>}
        </div>
      </div>
      {error && <p className="notice-error" role="alert">{error}</p>}

      {view === "import" && canWrite && (
        <div className="card create-card">
          <h3>Import leads (Excel / CSV)</h3>
          <input type="file" accept=".csv,.xlsx" onChange={(e) => void handlePreviewFile(e)} />
          {previewHeaders.length > 0 && (
            <form className="form-stack" onSubmit={(e) => void runImport(e)}>
              <div className="inline-form">
                {MAP_FIELDS.map((field) => (
                  <label key={field}>
                    {field}
                    <select value={mapping[field] || ""} onChange={(e) => setMapping({ ...mapping, [field]: e.target.value })}>
                      <option value="">-- Skip --</option>
                      {previewHeaders.map((h) => <option key={h} value={h}>{h}</option>)}
                    </select>
                  </label>
                ))}
              </div>
              <label><input type="checkbox" checked={queueOnImport} onChange={(e) => setQueueOnImport(e.target.checked)} /> Add to calling queue</label>
              <button className="button-primary" disabled={busy}>Run import ({previewRows.length} preview rows)</button>
            </form>
          )}
          {importResult && (
            <p role="status">
              Imported {importResult.created_count} leads. Rejected: {importResult.rejected_count}.
            </p>
          )}
        </div>
      )}

      {view === "patient" && (
        <div className="card create-card">
          {!patientProfile ? (
            <p className="muted">Select a patient from any lead to inspect their profile.</p>
          ) : (
            <>
              <h3>{patientProfile.patient.name} ({patientProfile.patient.phone})</h3>
              <p className="muted">City: {patientProfile.patient.city || "—"} | Opted out: {patientProfile.patient.opted_out ? "Yes" : "No"} | DND: {patientProfile.patient.dnd ? "Yes" : "No"}</p>
              {canWrite && (
                <div className="inline-form">
                  <button className="button-subtle" onClick={() => void api(`/api/clinic/patients/${encodeURIComponent(patientProfile.patient.id)}`, "PATCH", { opted_out: !patientProfile.patient.opted_out }).then(() => openPatient(patientProfile.patient.id))}>Toggle Opt-Out</button>
                  <button className="button-subtle" onClick={() => void api(`/api/clinic/patients/${encodeURIComponent(patientProfile.patient.id)}`, "PATCH", { dnd: !patientProfile.patient.dnd }).then(() => openPatient(patientProfile.patient.id))}>Toggle DND</button>
                </div>
              )}
              <h4>Linked leads ({patientProfile.leads.length})</h4>
              <ul>{patientProfile.leads.map((l) => <li key={l.id}>{l.stage} — {l.source} ({l.specialty || "General"})</li>)}</ul>
            </>
          )}
        </div>
      )}

      {(view === "table" || view === "kanban") && (
        <>
          {canWrite && (
            <div className="card create-card">
              <h3>Add lead</h3>
              <form className="inline-form" onSubmit={(e) => void createLead(e)}>
                <label>Name<input required value={name} onChange={(e) => setName(e.target.value)} /></label>
                <label>Phone<input required value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="+919876543210" /></label>
                <label>Specialty<input value={specialty} onChange={(e) => setSpecialty(e.target.value)} /></label>
                <label>Consent source<select value={consentSource} onChange={(e) => setConsentSource(e.target.value)}><option value="staff_entered">staff_entered</option><option value="form">form</option><option value="called_us">called_us</option><option value="walk_in">walk_in</option></select></label>
                <label>Consent proof<input placeholder="e.g. Form #12 / Walk-in reg" value={consentProof} onChange={(e) => setConsentProof(e.target.value)} /></label>
                <label>Note<input value={notesInput} onChange={(e) => setNotesInput(e.target.value)} /></label>
                <button className="button-primary" disabled={busy}>Add lead</button>
              </form>
            </div>
          )}

          <div className="inline-form">
            <select aria-label="Filter stage" value={filterStage} onChange={(e) => setFilterStage(e.target.value)}><option value="">All stages</option>{STAGES.map((s) => <option key={s} value={s}>{s}</option>)}</select>
            <input aria-label="Filter source" placeholder="Source" value={filterSource} onChange={(e) => setFilterSource(e.target.value)} />
            <input aria-label="Filter specialty" placeholder="Specialty" value={filterSpecialty} onChange={(e) => setFilterSpecialty(e.target.value)} />
            <select aria-label="Filter score" value={filterScore} onChange={(e) => setFilterScore(e.target.value)}><option value="">All scores</option><option value="hot">hot</option><option value="warm">warm</option><option value="cold">cold</option></select>
          </div>

          {view === "table" ? (
            <div className="card table-wrap">
              <table>
                <thead><tr><th>Patient</th><th>Phone</th><th>Stage</th><th>Source</th><th>Score</th><th>Actions</th></tr></thead>
                <tbody>
                  {leads.map((l) => (
                    <tr key={l.id}>
                      <td className="strong"><button className="button-subtle" onClick={() => void openPatient(l.patient_id)}>{l.patient_name}</button></td>
                      <td>{l.patient_phone}</td>
                      <td>{l.stage}</td>
                      <td>{l.source}</td>
                      <td>{l.score}</td>
                      <td><button className="button-subtle" onClick={() => void openLead(l.id)}>Details</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="inline-form" aria-label="Kanban board">
              {STAGES.map((stage) => (
                <div key={stage} className="card" onDragOver={(e) => e.preventDefault()} onDrop={(e) => {
                  const id = e.dataTransfer.getData("text/plain");
                  if (id && canWrite) void changeStage(id, stage);
                }}>
                  <h4>{stage}</h4>
                  {leads.filter((l) => l.stage === stage).map((l) => (
                    <div key={l.id} draggable={canWrite} onDragStart={(e) => e.dataTransfer.setData("text/plain", l.id)}>
                      <button className="button-subtle" onClick={() => void openLead(l.id)}>{l.patient_name}</button>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )}
        </>
      )}

      {drawer && (
        <aside className="card modal-card" aria-label="Lead drawer">
          <div className="section-heading">
            <h3>{drawer.lead.patient_name} — {drawer.lead.stage}</h3>
            <div className="inline-form">
              {canWrite && <button className="button-primary" disabled={!drawer.lead.consent_proof} onClick={() => void api(`/api/clinic/leads/${encodeURIComponent(drawer.lead.id)}/call`, "POST").then(() => openLead(drawer.lead.id)).catch((c) => setError(c instanceof ApiError ? c.message : "Could not start call."))}>Call this lead</button>}
              <button className="button-subtle" onClick={() => setDrawer(null)}>Close</button>
            </div>
          </div>
          <p className="muted">Consent: {drawer.lead.consent_source} {drawer.lead.consent_proof ? `(${drawer.lead.consent_proof})` : "(missing proof — calling blocked)"}</p>
          {canWrite && !drawer.lead.consent_proof && (
            <form className="inline-form" onSubmit={(e) => {
              e.preventDefault();
              void api(`/api/clinic/leads/${encodeURIComponent(drawer.lead.id)}/consent`, "PATCH", {
                consent_source: drawer.lead.consent_source || "staff_entered",
                consent_proof: drawerConsentProof,
              }).then(() => { setDrawerConsentProof(""); return openLead(drawer.lead.id); });
            }}>
              <input required minLength={3} placeholder="Record consent proof" value={drawerConsentProof} onChange={(e) => setDrawerConsentProof(e.target.value)} />
              <button className="button-subtle">Save consent proof</button>
            </form>
          )}
          {canWrite && (
            <label>Stage
              <select value={drawer.lead.stage} onChange={(e) => void changeStage(drawer.lead.id, e.target.value)}>
                {STAGES.map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            </label>
          )}
          <h4>Timeline</h4>
          <ul>{drawer.events.map((ev) => <li key={ev.id}>{ev.event_type}: {ev.detail}</li>)}</ul>
          <h4>Notes</h4>
          <ul>{drawer.notes.map((n) => <li key={n.id}>{n.content}</li>)}</ul>
          {canWrite && (
            <form className="inline-form" onSubmit={(e) => {
              e.preventDefault();
              void api(`/api/clinic/leads/${encodeURIComponent(drawer.lead.id)}/notes`, "POST", { content: newNote }).then(() => { setNewNote(""); return openLead(drawer.lead.id); });
            }}>
              <input required placeholder="Add note" value={newNote} onChange={(e) => setNewNote(e.target.value)} />
              <button className="button-subtle">Save note</button>
            </form>
          )}
          <h4>Tags</h4>
          <div>{drawer.tags.map((t) => <span key={t.id} className="count-pill">{t.name}</span>)}</div>
          {canWrite && (
            <form className="inline-form" onSubmit={(e) => {
              e.preventDefault();
              void api(`/api/clinic/leads/${encodeURIComponent(drawer.lead.id)}/tags`, "POST", { name: newTag }).then(() => { setNewTag(""); return openLead(drawer.lead.id); });
            }}>
              <input required placeholder="Add tag" value={newTag} onChange={(e) => setNewTag(e.target.value)} />
              <button className="button-subtle">Add tag</button>
            </form>
          )}
        </aside>
      )}
    </section>
  );
}
