import { ChangeEvent, FormEvent, useCallback, useEffect, useState } from "react";
import { api, ApiError, apiUpload } from "./api";

type Branch = { id: string; name: string; address: string | null; phone: string | null };
type Doctor = { id: string; name: string; specialty: string; qualification: string | null };
type Service = { id: string; name: string; specialty: string; fee_min: number; fee_max: number };
type Schedule = { id: string; doctor_id: string; branch_id: string | null; weekday: number; start_time: string; end_time: string; slot_minutes: number };
type ScheduleException = { id: string; doctor_id: string | null; exception_date: string; is_off: boolean; reason: string | null };
type FAQ = { id: string; question: string; answer: string };
type ClinicSettingsPayload = {
  agent_name: string;
  agent_gender: "female" | "male" | "neutral";
  languages: string[];
  greeting_override: string;
  calling_window_start: string;
  calling_window_end: string;
  emergency_number: string;
  transfer_number: string;
  duty_doctor_number: string;
  do_not_say: string[];
  offers: string[];
  review_link: string;
  map_link: string;
  whatsapp_enabled: boolean;
  inbound_mode?: "always_ai" | "after_hours_only" | "when_staff_busy";
  reminder_enabled?: boolean;
  delay_enabled?: boolean;
  post_care_enabled?: boolean;
  review_enabled?: boolean;
  recall_enabled?: boolean;
};

const STEPS = [
  "1. Clinic info",
  "2. Doctors",
  "3. Services & fees",
  "4. Timings",
  "5. AI agent",
  "6. FAQ",
] as const;
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const CALL_TYPES = ["new_lead", "inbound", "reminder", "delay", "post_care", "review", "recall"] as const;

export function ClinicSetupWizard({ initialStep = 0 }: { initialStep?: number }) {
  const [step, setStep] = useState(initialStep);
  const [error, setError] = useState("");
  const [statusMsg, setStatusMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const [branches, setBranches] = useState<Branch[]>([]);
  const [doctors, setDoctors] = useState<Doctor[]>([]);
  const [services, setServices] = useState<Service[]>([]);
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const [exceptions, setExceptions] = useState<ScheduleException[]>([]);
  const [faqs, setFaqs] = useState<FAQ[]>([]);
  const [settingsVersion, setSettingsVersion] = useState(0);
  const [settings, setSettings] = useState<ClinicSettingsPayload>({
    agent_name: "Asha",
    agent_gender: "female",
    languages: ["hi", "en"],
    greeting_override: "",
    calling_window_start: "09:00",
    calling_window_end: "20:00",
    emergency_number: "112",
    transfer_number: "",
    duty_doctor_number: "",
    do_not_say: [],
    offers: [],
    review_link: "",
    map_link: "",
    whatsapp_enabled: true,
    inbound_mode: "always_ai",
    reminder_enabled: true,
    delay_enabled: true,
    post_care_enabled: true,
    review_enabled: true,
    recall_enabled: true,
  });

  const [branchName, setBranchName] = useState("");
  const [branchAddress, setBranchAddress] = useState("");
  const [branchPhone, setBranchPhone] = useState("");
  const [docName, setDocName] = useState("");
  const [docSpec, setDocSpec] = useState("");
  const [docQual, setDocQual] = useState("");
  const [svcName, setSvcName] = useState("");
  const [svcSpec, setSvcSpec] = useState("");
  const [svcMin, setSvcMin] = useState("500");
  const [svcMax, setSvcMax] = useState("1000");
  const [schedDoc, setSchedDoc] = useState("");
  const [schedWeekday, setSchedWeekday] = useState("0");
  const [schedStart, setSchedStart] = useState("09:00");
  const [schedEnd, setSchedEnd] = useState("13:00");
  const [excDate, setExcDate] = useState("");
  const [excReason, setExcReason] = useState("");
  const [faqQ, setFaqQ] = useState("");
  const [faqA, setFaqA] = useState("");
  const [previewType, setPreviewType] = useState<(typeof CALL_TYPES)[number]>("new_lead");
  const [previewText, setPreviewText] = useState("");
  const [testPhone, setTestPhone] = useState("");
  const [testConfirmed, setTestConfirmed] = useState(false);

  const loadAll = useCallback(async () => {
    try {
      const [b, d, s, sc, ex, f, cfg] = await Promise.all([
        api<{ items: Branch[] }>("/api/clinic/branches"),
        api<{ items: Doctor[] }>("/api/clinic/doctors"),
        api<{ items: Service[] }>("/api/clinic/services"),
        api<{ items: Schedule[] }>("/api/clinic/schedules"),
        api<{ items: ScheduleException[] }>("/api/clinic/schedule-exceptions"),
        api<{ items: FAQ[] }>("/api/clinic/faqs"),
        api<{ version: number; settings: ClinicSettingsPayload }>("/api/clinic/settings"),
      ]);
      setBranches(b.items);
      setDoctors(d.items);
      if (d.items.length > 0) setSchedDoc((prev) => prev || d.items[0].id);
      setServices(s.items);
      setSchedules(sc.items);
      setExceptions(ex.items);
      setFaqs(f.items);
      setSettingsVersion(cfg.version);
      setSettings(cfg.settings);
      setError("");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not load clinic setup.");
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  async function runAction(fn: () => Promise<void>, okMessage: string) {
    setBusy(true);
    setError("");
    setStatusMsg("");
    try {
      await fn();
      await loadAll();
      setStatusMsg(okMessage);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Request failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleUpload(kind: "doctors" | "services" | "faqs", event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    await runAction(async () => {
      const res = await apiUpload<{ created: number; errors: { row: number }[] }>(`/api/clinic/import/${kind}`, file);
      if (res.errors.length > 0) {
        setStatusMsg(`Imported ${res.created} rows (${res.errors.length} skipped).`);
      }
    }, `Imported ${kind} file.`);
  }

  async function loadPreview() {
    setError("");
    try {
      const res = await api<{ merged_prompt: string }>(`/api/clinic/agent-preview?call_type=${encodeURIComponent(previewType)}`);
      setPreviewText(res.merged_prompt);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not load preview.");
    }
  }

  const completedSteps = [branches.length > 0, doctors.length > 0, services.length > 0, schedules.length > 0, settingsVersion > 0, faqs.length > 0];
  const completedCount = completedSteps.filter(Boolean).length;

  return (
    <section className="content-area" aria-label="Clinic onboarding wizard">
      <div className="section-heading">
        <div>
          <p className="eyebrow">ONBOARDING WIZARD</p>
          <h2>Clinic setup</h2>
          <p className="muted">Add your clinic details, availability and safe AI instructions. You can return to any step.</p>
        </div>
        <span className="count-pill">{completedCount} of {STEPS.length} sections ready</span>
      </div>
      <div className="setup-steps" role="tablist" aria-label="Setup steps">
        {STEPS.map((label, idx) => (
          <button
            key={label}
            type="button"
            role="tab"
            aria-selected={step === idx}
            className={step === idx ? "setup-step active" : "setup-step"}
            onClick={() => setStep(idx)}
          >
            <span aria-hidden="true">{completedSteps[idx] ? "✓" : idx + 1}</span>{label}
          </button>
        ))}
      </div>
      {error && <p className="notice-error" role="alert">{error}</p>}
      {statusMsg && <p role="status">{statusMsg}</p>}

      {step === 0 && (
        <div className="card create-card">
          <h3>Branches &amp; clinic info</h3>
          <form className="inline-form" onSubmit={(e: FormEvent) => {
            e.preventDefault();
            void runAction(async () => {
              await api("/api/clinic/branches", "POST", { name: branchName, address: branchAddress || null, phone: branchPhone || null });
              setBranchName(""); setBranchAddress(""); setBranchPhone("");
            }, "Branch added.");
          }}>
            <label>Branch name<input required value={branchName} onChange={(e) => setBranchName(e.target.value)} /></label>
            <label>Address<input value={branchAddress} onChange={(e) => setBranchAddress(e.target.value)} /></label>
            <label>Phone<input value={branchPhone} onChange={(e) => setBranchPhone(e.target.value)} /></label>
            <button className="button-primary" disabled={busy}>Add branch</button>
          </form>
          <ul>{branches.map((b) => <li key={b.id}>{b.name} {b.address ? `— ${b.address}` : ""} <button type="button" className="button-subtle" onClick={() => void runAction(() => api(`/api/clinic/branches/${encodeURIComponent(b.id)}`, "DELETE"), "Branch removed.")}>Remove</button></li>)}</ul>
        </div>
      )}

      {step === 1 && (
        <div className="card create-card">
          <h3>Doctors</h3>
          <form className="inline-form" onSubmit={(e: FormEvent) => {
            e.preventDefault();
            void runAction(async () => {
              await api("/api/clinic/doctors", "POST", { name: docName, specialty: docSpec, qualification: docQual || null });
              setDocName(""); setDocSpec(""); setDocQual("");
            }, "Doctor added.");
          }}>
            <label>Doctor name<input required value={docName} onChange={(e) => setDocName(e.target.value)} /></label>
            <label>Specialty<input required value={docSpec} onChange={(e) => setDocSpec(e.target.value)} /></label>
            <label>Qualification<input value={docQual} onChange={(e) => setDocQual(e.target.value)} /></label>
            <button className="button-primary" disabled={busy}>Add doctor</button>
          </form>
          <label>Upload CSV/XLSX (name, specialty, qualification)<input type="file" accept=".csv,.xlsx" onChange={(e) => void handleUpload("doctors", e)} /></label>
          <ul>{doctors.map((d) => <li key={d.id}>{d.name} ({d.specialty}) <button type="button" className="button-subtle" onClick={() => void runAction(() => api(`/api/clinic/doctors/${encodeURIComponent(d.id)}`, "DELETE"), "Doctor removed.")}>Remove</button></li>)}</ul>
        </div>
      )}

      {step === 2 && (
        <div className="card create-card">
          <h3>Services &amp; fees (paise)</h3>
          <form className="inline-form" onSubmit={(e: FormEvent) => {
            e.preventDefault();
            void runAction(async () => {
              await api("/api/clinic/services", "POST", { name: svcName, specialty: svcSpec, fee_min: Number(svcMin), fee_max: Number(svcMax) });
              setSvcName(""); setSvcSpec("");
            }, "Service added.");
          }}>
            <label>Service<input required value={svcName} onChange={(e) => setSvcName(e.target.value)} /></label>
            <label>Specialty<input required value={svcSpec} onChange={(e) => setSvcSpec(e.target.value)} /></label>
            <label>Min fee (paise)<input type="number" min={0} required value={svcMin} onChange={(e) => setSvcMin(e.target.value)} /></label>
            <label>Max fee (paise)<input type="number" min={0} required value={svcMax} onChange={(e) => setSvcMax(e.target.value)} /></label>
            <button className="button-primary" disabled={busy}>Add service</button>
          </form>
          <label>Upload CSV/XLSX (name, specialty, fee_min, fee_max)<input type="file" accept=".csv,.xlsx" onChange={(e) => void handleUpload("services", e)} /></label>
          <ul>{services.map((s) => <li key={s.id}>{s.name} ({s.specialty}): ₹{(s.fee_min / 100).toFixed(0)}–₹{(s.fee_max / 100).toFixed(0)} <button type="button" className="button-subtle" onClick={() => void runAction(() => api(`/api/clinic/services/${encodeURIComponent(s.id)}`, "DELETE"), "Service removed.")}>Remove</button></li>)}</ul>
        </div>
      )}

      {step === 3 && (
        <div className="card create-card">
          <h3>Weekly timings &amp; leave</h3>
          <form className="inline-form" onSubmit={(e: FormEvent) => {
            e.preventDefault();
            void runAction(() => api("/api/clinic/schedules", "POST", { doctor_id: schedDoc, weekday: Number(schedWeekday), start_time: schedStart, end_time: schedEnd, slot_minutes: 15 }), "Schedule added.");
          }}>
            <label>Doctor<select required value={schedDoc} onChange={(e) => setSchedDoc(e.target.value)}>{doctors.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></label>
            <label>Weekday<select value={schedWeekday} onChange={(e) => setSchedWeekday(e.target.value)}>{WEEKDAYS.map((w, i) => <option key={w} value={i}>{w}</option>)}</select></label>
            <label>Start<input required value={schedStart} onChange={(e) => setSchedStart(e.target.value)} /></label>
            <label>End<input required value={schedEnd} onChange={(e) => setSchedEnd(e.target.value)} /></label>
            <button className="button-primary" disabled={busy || !schedDoc}>Add timing</button>
          </form>
          <ul>{schedules.map((s) => <li key={s.id}>{WEEKDAYS[s.weekday]} {s.start_time}–{s.end_time} ({s.slot_minutes}m) <button type="button" className="button-subtle" onClick={() => void runAction(() => api(`/api/clinic/schedules/${encodeURIComponent(s.id)}`, "DELETE"), "Timing removed.")}>Remove</button></li>)}</ul>
          <form className="inline-form" onSubmit={(e: FormEvent) => {
            e.preventDefault();
            void runAction(async () => {
              await api("/api/clinic/schedule-exceptions", "POST", { exception_date: excDate, is_off: true, reason: excReason || null });
              setExcDate(""); setExcReason("");
            }, "Leave/holiday added.");
          }}>
            <label>Holiday / leave date<input type="date" required value={excDate} onChange={(e) => setExcDate(e.target.value)} /></label>
            <label>Reason<input value={excReason} onChange={(e) => setExcReason(e.target.value)} /></label>
            <button className="button-subtle" disabled={busy}>Add exception</button>
          </form>
          <ul>{exceptions.map((ex) => <li key={ex.id}>{ex.exception_date} — {ex.reason || "Off"} <button type="button" className="button-subtle" onClick={() => void runAction(() => api(`/api/clinic/schedule-exceptions/${encodeURIComponent(ex.id)}`, "DELETE"), "Exception removed.")}>Remove</button></li>)}</ul>
        </div>
      )}

      {step === 4 && (
        <div className="card create-card">
          <h3>AI agent settings</h3>
          <form className="form-stack" onSubmit={(e: FormEvent) => {
            e.preventDefault();
            void runAction(() => api("/api/clinic/settings", "PUT", settings), "AI agent settings saved.");
          }}>
            <label>Agent name<input required value={settings.agent_name} onChange={(e) => setSettings({ ...settings, agent_name: e.target.value })} /></label>
            <label>Calling window start<input required value={settings.calling_window_start} onChange={(e) => setSettings({ ...settings, calling_window_start: e.target.value })} /></label>
            <label>Calling window end<input required value={settings.calling_window_end} onChange={(e) => setSettings({ ...settings, calling_window_end: e.target.value })} /></label>
            <label>Emergency number<input required value={settings.emergency_number} onChange={(e) => setSettings({ ...settings, emergency_number: e.target.value })} /></label>
            <label>Transfer number<input value={settings.transfer_number} onChange={(e) => setSettings({ ...settings, transfer_number: e.target.value })} /></label>
            <label>Inbound AI mode<select value={settings.inbound_mode ?? "always_ai"} onChange={(e) => setSettings({ ...settings, inbound_mode: e.target.value as "always_ai" | "after_hours_only" | "when_staff_busy" })}><option value="always_ai">Always AI</option><option value="after_hours_only">After hours only</option><option value="when_staff_busy">When staff busy</option></select></label>
            <label><input type="checkbox" checked={settings.reminder_enabled ?? true} onChange={(e) => setSettings({ ...settings, reminder_enabled: e.target.checked })} /> Reminders</label>
            <label><input type="checkbox" checked={settings.delay_enabled ?? true} onChange={(e) => setSettings({ ...settings, delay_enabled: e.target.checked })} /> Delay broadcast</label>
            <label><input type="checkbox" checked={settings.post_care_enabled ?? true} onChange={(e) => setSettings({ ...settings, post_care_enabled: e.target.checked })} /> Post-care</label>
            <label><input type="checkbox" checked={settings.review_enabled ?? true} onChange={(e) => setSettings({ ...settings, review_enabled: e.target.checked })} /> Reviews</label>
            <label><input type="checkbox" checked={settings.recall_enabled ?? true} onChange={(e) => setSettings({ ...settings, recall_enabled: e.target.checked })} /> Recall</label>
            <button className="button-primary" disabled={busy}>Save AI settings</button>
          </form>
          <div className="inline-form">
            <label>Preview call type<select value={previewType} onChange={(e) => setPreviewType(e.target.value as (typeof CALL_TYPES)[number])}>{CALL_TYPES.map((ct) => <option key={ct} value={ct}>{ct}</option>)}</select></label>
            <button type="button" className="button-subtle" onClick={() => void loadPreview()}>Preview prompt</button>
          </div>
          <div className="inline-form">
            <label>Test call number<input placeholder="+919876543210" value={testPhone} onChange={(e) => setTestPhone(e.target.value)} /></label>
            <label><input type="checkbox" checked={testConfirmed} onChange={(e) => setTestConfirmed(e.target.checked)} /> I confirm this is my own/test number</label>
            <button type="button" className="button-primary" disabled={!testPhone || !testConfirmed} onClick={() => void runAction(() => api("/api/calls/test", "POST", { phone: testPhone, confirmed_own_or_test_number: true }), "Test call queued.")}>Test call</button>
          </div>
          {previewText && <pre>{previewText}</pre>}
        </div>
      )}

      {step === 5 && (
        <div className="card create-card">
          <h3>Frequently asked questions</h3>
          <form className="inline-form" onSubmit={(e: FormEvent) => {
            e.preventDefault();
            void runAction(async () => {
              await api("/api/clinic/faqs", "POST", { question: faqQ, answer: faqA });
              setFaqQ(""); setFaqA("");
            }, "FAQ added.");
          }}>
            <label>Question<input required value={faqQ} onChange={(e) => setFaqQ(e.target.value)} /></label>
            <label>Answer<input required value={faqA} onChange={(e) => setFaqA(e.target.value)} /></label>
            <button className="button-primary" disabled={busy}>Add FAQ</button>
          </form>
          <label>Upload CSV/XLSX (question, answer)<input type="file" accept=".csv,.xlsx" onChange={(e) => void handleUpload("faqs", e)} /></label>
          <ul>{faqs.map((f) => <li key={f.id}><strong>{f.question}</strong>: {f.answer} <button type="button" className="button-subtle" onClick={() => void runAction(() => api(`/api/clinic/faqs/${encodeURIComponent(f.id)}`, "DELETE"), "FAQ removed.")}>Remove</button></li>)}</ul>
        </div>
      )}
      <div className="setup-footer"><button className="button-subtle" disabled={step === 0} onClick={() => setStep((current) => current - 1)}>Back</button><button className="button-primary" disabled={step === STEPS.length - 1} onClick={() => setStep((current) => current + 1)}>Continue</button></div>
    </section>
  );
}
