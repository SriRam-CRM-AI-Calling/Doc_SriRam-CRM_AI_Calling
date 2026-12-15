import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, ApiError, type Role } from "./api";

type Doctor = { id: string; name: string; specialty: string };
type Slot = { doctor_id: string; branch_id: string | null; slot_start: string; slot_end: string; local_time: string };
type AppointmentItem = {
  id: string;
  doctor_id: string;
  doctor_name: string | null;
  patient_id: string;
  patient_name: string | null;
  patient_phone: string | null;
  lead_id: string | null;
  slot_start: string;
  slot_end: string;
  status: string;
  source: string;
};
type LeadItem = { id: string; patient_id: string; patient_name: string; patient_phone: string };

function todayIso() {
  return new Date().toISOString().slice(0, 10);
}

function addDaysIso(startIso: string, days: number) {
  const dt = new Date(`${startIso}T00:00:00Z`);
  dt.setUTCDate(dt.getUTCDate() + days);
  return dt.toISOString().slice(0, 10);
}

export function CalendarWorkspace({ role }: { role: Role }) {
  const canWrite = role === "clinic_admin" || role === "receptionist";
  const [doctors, setDoctors] = useState<Doctor[]>([]);
  const [doctorId, setDoctorId] = useState("");
  const [mode, setMode] = useState<"day" | "week">("day");
  const [startDate, setStartDate] = useState(todayIso());
  const [slots, setSlots] = useState<Slot[]>([]);
  const [appointments, setAppointments] = useState<AppointmentItem[]>([]);
  const [leads, setLeads] = useState<LeadItem[]>([]);
  const [selectedLead, setSelectedLead] = useState("");
  const [selectedSlot, setSelectedSlot] = useState<Slot | null>(null);
  const [drawer, setDrawer] = useState<AppointmentItem | null>(null);

  const [walkName, setWalkName] = useState("");
  const [walkPhone, setWalkPhone] = useState("");
  const [walkSlot, setWalkSlot] = useState("");
  const [delayMinutes, setDelayMinutes] = useState(30);
  const [error, setError] = useState("");
  const [statusMsg, setStatusMsg] = useState("");

  useEffect(() => {
    void (async () => {
      try {
        const [dRes, lRes] = await Promise.all([
          api<{ items: Doctor[] }>("/api/clinic/doctors"),
          api<{ items: LeadItem[] }>("/api/clinic/leads"),
        ]);
        setDoctors(dRes.items);
        if (dRes.items.length > 0) setDoctorId(dRes.items[0].id);
        setLeads(lRes.items);
        if (lRes.items.length > 0) setSelectedLead(lRes.items[0].id);
      } catch (cause) {
        setError(cause instanceof ApiError ? cause.message : "Could not load doctors.");
      }
    })();
  }, []);

  const loadCalendar = useCallback(async () => {
    if (!doctorId) return;
    const endDate = mode === "week" ? addDaysIso(startDate, 6) : startDate;
    try {
      const [sRes, aRes] = await Promise.all([
        api<{ items: Slot[] }>(`/api/clinic/slots?doctor_id=${encodeURIComponent(doctorId)}&date_from=${startDate}&date_to=${endDate}`),
        api<{ items: AppointmentItem[] }>(`/api/clinic/appointments?doctor_id=${encodeURIComponent(doctorId)}&date_from=${startDate}&date_to=${endDate}`),
      ]);
      setSlots(sRes.items);
      if (sRes.items.length > 0) setWalkSlot((prev) => prev || sRes.items[0].slot_start);
      setAppointments(aRes.items);
      setError("");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not load calendar.");
    }
  }, [doctorId, mode, startDate]);

  useEffect(() => {
    void loadCalendar();
  }, [loadCalendar]);

  async function bookSelectedSlot(e: FormEvent) {
    e.preventDefault();
    if (!selectedSlot || !selectedLead) return;
    const lead = leads.find((l) => l.id === selectedLead);
    if (!lead) return;
    try {
      await api("/api/clinic/appointments", "POST", {
        doctor_id: doctorId,
        patient_id: lead.patient_id,
        lead_id: lead.id,
        branch_id: selectedSlot.branch_id,
        slot_start: selectedSlot.slot_start,
        source: "staff",
      });
      setSelectedSlot(null);
      setStatusMsg("Appointment booked.");
      await loadCalendar();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not book slot.");
    }
  }

  async function rescheduleTo(apptId: string, newSlotStart: string) {
    try {
      await api(`/api/clinic/appointments/${encodeURIComponent(apptId)}/reschedule`, "PATCH", { slot_start: newSlotStart });
      setStatusMsg("Appointment rescheduled.");
      await loadCalendar();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not reschedule.");
    }
  }

  async function runApptAction(apptId: string, action: "visited" | "no-show" | "cancel") {
    try {
      await api(`/api/clinic/appointments/${encodeURIComponent(apptId)}/${action}`, "POST");
      setDrawer(null);
      setStatusMsg(`Marked ${action}.`);
      await loadCalendar();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not update appointment.");
    }
  }

  async function submitWalkIn(e: FormEvent) {
    e.preventDefault();
    if (!doctorId || !walkSlot) return;
    try {
      const res = await api<{ matched_existing_lead: boolean; campaign: string | null }>("/api/clinic/walk-in", "POST", {
        name: walkName,
        phone: walkPhone,
        doctor_id: doctorId,
        slot_start: walkSlot,
      });
      setWalkName("");
      setWalkPhone("");
      setStatusMsg(res.matched_existing_lead ? `Walk-in matched existing lead (${res.campaign || "direct"}).` : "Walk-in registered.");
      await loadCalendar();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not register walk-in.");
    }
  }

  async function submitDelayBroadcast() {
    if (!doctorId) return;
    try {
      const res = await api<{ count: number }>(`/api/clinic/doctors/${encodeURIComponent(doctorId)}/delay-broadcast`, "POST", {
        delay_minutes: delayMinutes,
        for_date: startDate,
      });
      setStatusMsg(`Delay broadcast queued for ${res.count} appointment(s).`);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not broadcast delay.");
    }
  }

  return (
    <section className="content-area" aria-label="Appointments calendar">
      <div className="section-heading">
        <div>
          <p className="eyebrow">APPOINTMENTS &amp; SLOTS</p>
          <h2>Calendar</h2>
        </div>
        <div className="inline-form">
          <select aria-label="Doctor" value={doctorId} onChange={(e) => setDoctorId(e.target.value)}>
            {doctors.map((d) => <option key={d.id} value={d.id}>{d.name} ({d.specialty})</option>)}
          </select>
          <input aria-label="Start date" type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
          <button className={mode === "day" ? "button-primary" : "button-subtle"} onClick={() => setMode("day")}>Day</button>
          <button className={mode === "week" ? "button-primary" : "button-subtle"} onClick={() => setMode("week")}>Week</button>
          {canWrite && doctorId && (
            <>
              <input aria-label="Delay minutes" type="number" min={5} max={240} value={delayMinutes} onChange={(e) => setDelayMinutes(Number(e.target.value))} style={{ width: "4.5rem" }} />
              <button type="button" className="button-subtle" onClick={() => void submitDelayBroadcast()}>Delay by X minutes</button>
            </>
          )}
        </div>
      </div>

      {error && <p className="notice-error" role="alert">{error}</p>}
      {statusMsg && <p role="status">{statusMsg}</p>}

      {canWrite && (
        <div className="card create-card">
          <h3>Walk-in registration</h3>
          <form className="inline-form" onSubmit={(e) => void submitWalkIn(e)}>
            <label>Name<input required value={walkName} onChange={(e) => setWalkName(e.target.value)} /></label>
            <label>Phone<input required value={walkPhone} onChange={(e) => setWalkPhone(e.target.value)} /></label>
            <label>Slot<select value={walkSlot} onChange={(e) => setWalkSlot(e.target.value)}>{slots.map((s) => <option key={s.slot_start} value={s.slot_start}>{s.local_time}</option>)}</select></label>
            <button className="button-primary" disabled={!walkSlot}>Register walk-in</button>
          </form>
        </div>
      )}

      <div className="card create-card">
        <h3>Available slots ({slots.length})</h3>
        <div className="inline-form">
          {slots.map((slot) => (
            <button
              key={slot.slot_start}
              type="button"
              className="button-subtle"
              disabled={!canWrite}
              onClick={() => setSelectedSlot(slot)}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                const apptId = e.dataTransfer.getData("text/plain");
                if (apptId && canWrite) void rescheduleTo(apptId, slot.slot_start);
              }}
            >
              {slot.local_time}
            </button>
          ))}
        </div>
      </div>

      {selectedSlot && canWrite && (
        <div className="card modal-card">
          <h3>Book {selectedSlot.local_time}</h3>
          <form className="inline-form" onSubmit={(e) => void bookSelectedSlot(e)}>
            <label>Lead / Patient
              <select value={selectedLead} onChange={(e) => setSelectedLead(e.target.value)}>
                {leads.map((l) => <option key={l.id} value={l.id}>{l.patient_name} ({l.patient_phone})</option>)}
              </select>
            </label>
            <button className="button-primary" disabled={!selectedLead}>Confirm booking</button>
            <button type="button" className="button-subtle" onClick={() => setSelectedSlot(null)}>Cancel</button>
          </form>
        </div>
      )}

      <div className="card table-wrap">
        <h3>Booked appointments ({appointments.length})</h3>
        <table>
          <thead><tr><th>Time</th><th>Patient</th><th>Status</th><th>Source</th><th>Actions</th></tr></thead>
          <tbody>
            {appointments.map((a) => (
              <tr key={a.id} draggable={canWrite} onDragStart={(e) => e.dataTransfer.setData("text/plain", a.id)}>
                <td>{a.slot_start}</td>
                <td className="strong">{a.patient_name || a.patient_id}</td>
                <td>{a.status}</td>
                <td>{a.source}</td>
                <td><button className="button-subtle" onClick={() => setDrawer(a)}>Manage</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {drawer && (
        <aside className="card modal-card" aria-label="Appointment drawer">
          <div className="section-heading">
            <h3>{drawer.patient_name || drawer.patient_id} — {drawer.status}</h3>
            <button className="button-subtle" onClick={() => setDrawer(null)}>Close</button>
          </div>
          {canWrite && (
            <div className="inline-form">
              <button className="button-primary" onClick={() => void runApptAction(drawer.id, "visited")}>Mark visited</button>
              <button className="button-subtle" onClick={() => void runApptAction(drawer.id, "no-show")}>No-show</button>
              <button className="button-subtle" onClick={() => void runApptAction(drawer.id, "cancel")}>Cancel</button>
            </div>
          )}
        </aside>
      )}
    </section>
  );
}
