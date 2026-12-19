import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import App from "./App";

const response = (body: unknown, status = 200) => ({ ok: status >= 200 && status < 300, status, json: async () => body });

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

test("logs in and loads the owner's clinics with cookie credentials", async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(response({}, 401))
    .mockResolvedValueOnce(response({}, 401))
    .mockResolvedValueOnce(response({}))
    .mockResolvedValueOnce(response({ user: { id: "u1", email: "owner@example.com" }, clinic: null, role: "platform_owner" }))
    .mockResolvedValueOnce(response({ items: [{ id: "c1", name: "Care Clinic", slug: "care", enabled: true }] }));
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.change(await screen.findByLabelText("Email"), { target: { value: "owner@example.com" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "password123" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("cell", { name: "Care Clinic" })).toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledWith("/api/auth/login", expect.objectContaining({ method: "POST", credentials: "include", body: JSON.stringify({ email: "owner@example.com", password: "password123" }) }));
  expect(fetchMock).toHaveBeenCalledWith("/api/auth/me", expect.objectContaining({ credentials: "include" }));
  fireEvent.click(screen.getByRole("button", { name: "Add admin" }));
  expect(screen.getByLabelText("Temporary password")).toHaveAttribute("minlength", "12");
});

test.each(["clinic_admin", "receptionist", "doctor"])("%s sees only permitted clinic navigation", async (role) => {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url.endsWith("/api/auth/me")) return Promise.resolve(response({ user: { id: "u1", email: "staff@example.com" }, clinic: { id: "c1", name: "Care Clinic", slug: "care", enabled: true }, role }));
    if (url.endsWith("/api/clinic/users")) return Promise.resolve(response({ items: [{ id: "u2", email: "doctor@example.com", role: "doctor" }] }));
    if (url.endsWith("/api/clinic/dashboard")) return Promise.resolve(response({ calls_today: 0, connected_pct: 0, appointments_booked_by_ai: 0, hot_leads: 0 }));
    if (url.endsWith("/api/clinic/tasks") || url.endsWith("/api/clinic/calls")) return Promise.resolve(response({ items: [] }));
    throw new Error(`unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Care Clinic" })).toBeInTheDocument();
  for (const label of ["Dashboard", "Leads", "Patients", "Appointments", "Calls", "Settings"]) {
    expect(screen.getByRole("button", { name: label })).toBeInTheDocument();
  }
  for (const label of ["Leads", "Patients", "Appointments", "Calls", "Campaigns"]) {
    expect(screen.getByRole("button", { name: label })).toBeEnabled();
  }
  if (role !== "clinic_admin") expect(screen.getByRole("button", { name: "Settings" })).toBeDisabled();
  if (role === "clinic_admin") {
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    expect(await screen.findByText("doctor@example.com")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Team members" })).toBeInTheDocument();
    expect(screen.getByLabelText("Temporary password")).toHaveAttribute("minlength", "12");
  } else {
    expect(screen.queryByRole("heading", { name: "Team members" })).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalledWith("/api/clinic/users", expect.anything());
  }
});

test("restores the initial session from refresh using the CSRF token", async () => {
  document.cookie = "doccrm_csrf=refresh-token";
  const session = { user: { id: "u1", email: "doctor@example.com" }, clinic: { id: "c1", name: "Care Clinic", slug: "care", enabled: true }, role: "doctor" };
  const fetchMock = vi.fn().mockResolvedValueOnce(response({}, 401)).mockResolvedValueOnce(response(session));
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Care Clinic" })).toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledWith("/api/auth/refresh", expect.objectContaining({ method: "POST", credentials: "include", headers: expect.objectContaining({ "X-CSRF-Token": "refresh-token" }) }));
  document.cookie = "doccrm_csrf=; Max-Age=0";
});

test("shows sign in when initial refresh fails", async () => {
  const fetchMock = vi.fn().mockResolvedValueOnce(response({}, 401)).mockResolvedValueOnce(response({}, 401));
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledWith("/api/auth/refresh", expect.objectContaining({ method: "POST" }));
});

test("shows a retry action when session lookup fails", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  render(<App />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not connect");
  expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
});

test("sends the CSRF cookie when creating a clinic", async () => {
  document.cookie = "doccrm_csrf=sample-token";
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(response({ user: { id: "u1", email: "owner@example.com" }, clinic: null, role: "platform_owner" }))
    .mockResolvedValueOnce(response({ items: [] }))
    .mockResolvedValueOnce(response({ items: [] }))
    .mockResolvedValueOnce(response({ id: "c1" }))
    .mockResolvedValueOnce(response({ items: [{ id: "c1", name: "Care Clinic", slug: "care", enabled: true }] }))
    .mockResolvedValueOnce(response({ items: [] }));
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.change(await screen.findByLabelText("Clinic name"), { target: { value: "Care Clinic" } });
  fireEvent.change(screen.getByLabelText("Slug"), { target: { value: "care" } });
  fireEvent.click(screen.getByRole("button", { name: "Create clinic" }));
  expect(await screen.findByRole("cell", { name: "Care Clinic" })).toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledWith("/api/owner/clinics", expect.objectContaining({
    method: "POST", credentials: "include", headers: expect.objectContaining({ "X-CSRF-Token": "sample-token" }),
  }));
  document.cookie = "doccrm_csrf=; Max-Age=0";
});

test("clinic_admin can open onboarding wizard and preview merged AI prompt", async () => {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url.endsWith("/api/auth/me")) return Promise.resolve(response({ user: { id: "u1", email: "admin@example.com" }, clinic: { id: "c1", name: "Care Clinic", slug: "care", enabled: true }, role: "clinic_admin" }));
    if (url.endsWith("/api/clinic/users")) return Promise.resolve(response({ items: [] }));
    if (url.endsWith("/api/clinic/settings")) return Promise.resolve(response({ version: 1, settings: { agent_name: "Asha", agent_gender: "female", languages: ["hi", "en"], greeting_override: "", calling_window_start: "09:00", calling_window_end: "20:00", emergency_number: "112", transfer_number: "", duty_doctor_number: "", do_not_say: [], offers: [], review_link: "", map_link: "", whatsapp_enabled: true } }));
    if (url.includes("/api/clinic/agent-preview")) return Promise.resolve(response({ call_type: "new_lead", template_version: 1, settings_version: 1, merged_prompt: "MERGED_LAYER_1_2_3" }));
    return Promise.resolve(response({ items: [] }));
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Clinic setup wizard" }));
  expect(await screen.findByRole("heading", { name: "Clinic setup" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: "5. AI agent" }));
  expect(screen.getByLabelText("Inbound AI mode")).toBeInTheDocument();
  expect(screen.getByLabelText("Reminders")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Preview prompt" }));
  expect(await screen.findByText("MERGED_LAYER_1_2_3")).toBeInTheDocument();
});

test("receptionist can open Leads workspace and view leads table", async () => {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url.endsWith("/api/auth/me")) return Promise.resolve(response({ user: { id: "u1", email: "rec@example.com" }, clinic: { id: "c1", name: "Care Clinic", slug: "care", enabled: true }, role: "receptionist" }));
    if (url.includes("/api/clinic/leads")) return Promise.resolve(response({ items: [{ id: "l1", patient_id: "p1", patient_name: "Aarav Sharma", patient_phone: "+919876543210", city: "Ranchi", source: "form", campaign: null, specialty: "Dental", stage: "New", lost_reason: null, score: "warm", consent_source: "form", queued_for_call: false, created_at: "2026-12-14T10:00:00Z" }] }));
    return Promise.resolve(response({ items: [] }));
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Leads" }));
  expect(await screen.findByText("Aarav Sharma")).toBeInTheDocument();
  expect(screen.getByText("+919876543210")).toBeInTheDocument();
});

test("receptionist can open Appointments calendar and see available slots", async () => {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url.endsWith("/api/auth/me")) return Promise.resolve(response({ user: { id: "u1", email: "rec@example.com" }, clinic: { id: "c1", name: "Care Clinic", slug: "care", enabled: true }, role: "receptionist" }));
    if (url.endsWith("/api/clinic/doctors")) return Promise.resolve(response({ items: [{ id: "d1", name: "Dr. Mehta", specialty: "Dental" }] }));
    if (url.includes("/api/clinic/slots")) return Promise.resolve(response({ items: [{ doctor_id: "d1", branch_id: null, slot_start: "2026-12-21T04:30:00+00:00", slot_end: "2026-12-21T05:00:00+00:00", local_time: "2026-12-21 10:00" }] }));
    return Promise.resolve(response({ items: [] }));
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Appointments" }));
  expect(await screen.findByRole("heading", { name: "Calendar" })).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "2026-12-21 10:00" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Delay by X minutes" })).toBeInTheDocument();
});

test("receptionist can trigger Call this lead from lead drawer", async () => {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url.endsWith("/api/auth/me")) return Promise.resolve(response({ user: { id: "u1", email: "rec@example.com" }, clinic: { id: "c1", name: "Care Clinic", slug: "care", enabled: true }, role: "receptionist" }));
    if (url.endsWith("/api/clinic/leads")) return Promise.resolve(response({ items: [{ id: "l1", patient_id: "p1", patient_name: "Aarav Sharma", patient_phone: "+919876543210", city: "Ranchi", source: "form", campaign: null, specialty: "Dental", stage: "New", lost_reason: null, score: "warm", consent_source: "form", queued_for_call: false, created_at: "2026-12-14T10:00:00Z" }] }));
    if (url.endsWith("/api/clinic/leads/l1")) return Promise.resolve(response({ lead: { id: "l1", patient_id: "p1", patient_name: "Aarav Sharma", patient_phone: "+919876543210", stage: "New", consent_source: "form", consent_proof: "form-sub-1" }, patient: { id: "p1", name: "Aarav Sharma", phone: "+919876543210", opted_out: false, dnd: false }, events: [], notes: [], tags: [] }));
    if (url.endsWith("/api/clinic/leads/l1/call")) return Promise.resolve(response({ call_id: "call-1", status: "queued" }, 201));
    return Promise.resolve(response({ items: [] }));
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Leads" }));
  fireEvent.click(await screen.findByRole("button", { name: "Details" }));
  fireEvent.click(await screen.findByRole("button", { name: "Call this lead" }));
  expect(fetchMock).toHaveBeenCalledWith("/api/clinic/leads/l1/call", expect.objectContaining({ method: "POST" }));
});

test("receptionist can open Calls workspace and inspect summary", async () => {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url.endsWith("/api/auth/me")) return Promise.resolve(response({ user: { id: "u1", email: "rec@example.com" }, clinic: { id: "c1", name: "Care Clinic", slug: "care", enabled: true }, role: "receptionist" }));
    if (url.endsWith("/api/clinic/dashboard")) return Promise.resolve(response({ calls_today: 1, connected_pct: 100, appointments_booked_by_ai: 1, hot_leads: 1 }));
    if (url.endsWith("/api/clinic/calls")) return Promise.resolve(response({ items: [{ id: "call-1", direction: "outbound", call_type: "new_lead", status: "completed", duration_sec: 45, recording_key: "c1/2026/12/call-1.wav", outcome: "booked", emergency_flagged: false, created_at: "2026-12-15T06:00:00Z" }] }));
    if (url.endsWith("/api/clinic/calls/call-1")) return Promise.resolve(response({ id: "call-1", direction: "outbound", call_type: "new_lead", status: "completed", duration_sec: 45, recording_key: "c1/2026/12/call-1.wav", outcome: "booked", emergency_flagged: false, created_at: "2026-12-15T06:00:00Z", summary: "Call outcome: booked (hot lead).", extracted: { problem: "tooth pain" }, score_reason: "Booked", transcript: [{ speaker: "patient", text: "Kal slot book kar do" }], tool_logs: [{ tool: "book_appointment", ms: 12 }] }));
    return Promise.resolve(response({ items: [] }));
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Calls" }));
  fireEvent.click(await screen.findByRole("button", { name: "Inspect" }));
  expect(await screen.findByText(/Call outcome: booked/)).toBeInTheDocument();
  expect(screen.getByText("Kal slot book kar do")).toBeInTheDocument();
});

test("receptionist can open Campaigns workspace and view DND count", async () => {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url.endsWith("/api/auth/me")) return Promise.resolve(response({ user: { id: "u1", email: "rec@example.com" }, clinic: { id: "c1", name: "Care Clinic", slug: "care", enabled: true }, role: "receptionist" }));
    if (url.endsWith("/api/clinic/dashboard")) return Promise.resolve(response({ calls_today: 0, connected_pct: 0, appointments_booked_by_ai: 0, hot_leads: 0 }));
    if (url.endsWith("/api/clinic/campaigns")) return Promise.resolve(response({ items: [{ id: "camp-1", name: "Dental Drive", status: "running", total_count: 5, counts: { pending: 5, processing: 0, completed: 0, failed: 0, cancelled: 0, paused: 0 } }] }));
    if (url.endsWith("/api/clinic/dnd")) return Promise.resolve(response({ items: [{ id: "d1", phone: "+919876543210", reason: "DND" }] }));
    return Promise.resolve(response({ items: [] }));
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Campaigns" }));
  expect(await screen.findByText("Dental Drive")).toBeInTheDocument();
  expect(screen.getByText("DND numbers (1)")).toBeInTheDocument();
});

test("clinic_admin can open Integrations & sources tab and see source report", async () => {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url.endsWith("/api/auth/me")) return Promise.resolve(response({ user: { id: "u1", email: "admin@example.com" }, clinic: { id: "c1", name: "Care Clinic", slug: "care", enabled: true }, role: "clinic_admin" }));
    if (url.endsWith("/api/clinic/integrations")) return Promise.resolve(response({ integrations: [], webhooks: [] }));
    if (url.endsWith("/api/clinic/reports/sources")) return Promise.resolve(response({ items: [{ source: "meta", campaign: "Implant-Dec", leads: 4, connected: 3, booked: 2, visited: 1 }] }));
    return Promise.resolve(response({ items: [] }));
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Integrations & sources" }));
  expect(await screen.findByText("Implant-Dec")).toBeInTheDocument();
});

test("clinic_admin can open Wallet & billing tab and see balance", async () => {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url.endsWith("/api/auth/me")) return Promise.resolve(response({ user: { id: "u1", email: "admin@example.com" }, clinic: { id: "c1", name: "Care Clinic", slug: "care", enabled: true }, role: "clinic_admin" }));
    if (url.endsWith("/api/clinic/wallet")) return Promise.resolve(response({ balance_paise: 9400, available_minutes: 10, low_balance: true, price_plan: { name: "Standard India Voice", per_second_paise: 15, whatsapp_paise: 100 }, ledger: [], usage_by_day: [] }));
    return Promise.resolve(response({ items: [] }));
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Wallet & billing" }));
  expect(await screen.findByText(/₹94\.00 \(10 min\)/)).toBeInTheDocument();
});

test("clinic_admin can open API & webhooks tab", async () => {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url.endsWith("/api/auth/me")) return Promise.resolve(response({ user: { id: "u1", email: "admin@example.com" }, clinic: { id: "c1", name: "Care Clinic", slug: "care", enabled: true }, role: "clinic_admin" }));
    return Promise.resolve(response({ items: [], configured: false }));
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "API & webhooks" }));
  expect(await screen.findByRole("heading", { name: "Public API keys (v1)" })).toBeInTheDocument();
});

test("clinic admin can pause an existing healthcare journey", async () => {
  let reminderEnabled = true;
  const fetchMock = vi.fn().mockImplementation((url: string, options?: RequestInit) => {
    if (url.endsWith("/api/auth/me")) return Promise.resolve(response({ user: { id: "u1", email: "admin@example.com" }, clinic: { id: "c1", name: "Care Clinic", slug: "care", enabled: true }, role: "clinic_admin" }));
    if (url.endsWith("/api/clinic/settings") && options?.method === "PUT") {
      const body = JSON.parse(String(options.body)) as { reminder_enabled: boolean };
      reminderEnabled = body.reminder_enabled;
      return Promise.resolve(response({ settings: { agent_name: "Asha", reminder_enabled: reminderEnabled } }));
    }
    if (url.endsWith("/api/clinic/settings")) return Promise.resolve(response({ settings: { agent_name: "Asha", reminder_enabled: reminderEnabled } }));
    return Promise.resolve(response({ items: [] }));
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Journeys" }));
  expect(await screen.findByText("Appointment reminders")).toBeInTheDocument();
  fireEvent.click(screen.getAllByRole("button", { name: "Pause" })[0]);
  expect(await screen.findByRole("button", { name: "Enable" })).toBeInTheDocument();
  expect(reminderEnabled).toBe(false);
  expect(fetchMock).toHaveBeenCalledWith("/api/clinic/settings", expect.objectContaining({ method: "PUT" }));
});

test("receptionist can resolve a clinic handoff from Needs a person", async () => {
  let taskStatus = "open";
  const fetchMock = vi.fn().mockImplementation((url: string, options?: RequestInit) => {
    if (url.endsWith("/api/auth/me")) return Promise.resolve(response({ user: { id: "u1", email: "rec@example.com" }, clinic: { id: "c1", name: "Care Clinic", slug: "care", enabled: true }, role: "receptionist" }));
    if (url.endsWith("/api/clinic/tasks/t1/resolve") && options?.method === "POST") { taskStatus = "resolved"; return Promise.resolve(response({ id: "t1", status: taskStatus })); }
    if (url.endsWith("/api/clinic/tasks")) return Promise.resolve(response({ items: [{ id: "t1", title: "Patient needs a person", task_type: "handoff", details: null, assigned_role: "receptionist", status: taskStatus, created_at: "2026-12-18T10:00:00Z" }] }));
    return Promise.resolve(response({ items: [] }));
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Needs a person" }));
  expect(await screen.findByText("Patient needs a person")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Mark done" }));
  expect(await screen.findByText("No team tasks in this view.")).toBeInTheDocument();
  expect(taskStatus).toBe("resolved");
});
