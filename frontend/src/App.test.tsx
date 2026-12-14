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
  expect(await screen.findByText("Care Clinic")).toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledWith("/api/auth/login", expect.objectContaining({ method: "POST", credentials: "include", body: JSON.stringify({ email: "owner@example.com", password: "password123" }) }));
  expect(fetchMock).toHaveBeenCalledWith("/api/auth/me", expect.objectContaining({ credentials: "include" }));
  fireEvent.click(screen.getByRole("button", { name: "Add admin" }));
  expect(screen.getByLabelText("Temporary password")).toHaveAttribute("minlength", "12");
});

test.each(["clinic_admin", "receptionist", "doctor"])("%s sees only permitted clinic navigation", async (role) => {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url.endsWith("/api/auth/me")) return Promise.resolve(response({ user: { id: "u1", email: "staff@example.com" }, clinic: { id: "c1", name: "Care Clinic", slug: "care", enabled: true }, role }));
    if (url.endsWith("/api/clinic/users")) return Promise.resolve(response({ items: [{ id: "u2", email: "doctor@example.com", role: "doctor" }] }));
    throw new Error(`unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Care Clinic" })).toBeInTheDocument();
  for (const label of ["Dashboard", "Leads", "Patients", "Appointments", "Calls", "Settings"]) {
    expect(screen.getByRole("button", { name: label })).toBeInTheDocument();
  }
  for (const label of ["Leads", "Patients", "Appointments", "Calls"]) {
    expect(screen.getByRole("button", { name: label })).toBeDisabled();
  }
  if (role !== "clinic_admin") expect(screen.getByRole("button", { name: "Settings" })).toBeDisabled();
  if (role === "clinic_admin") {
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
  expect(fetchMock).toHaveBeenCalledTimes(2);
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
    .mockResolvedValueOnce(response({ id: "c1" }))
    .mockResolvedValueOnce(response({ items: [{ id: "c1", name: "Care Clinic", slug: "care", enabled: true }] }));
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.change(await screen.findByLabelText("Clinic name"), { target: { value: "Care Clinic" } });
  fireEvent.change(screen.getByLabelText("Slug"), { target: { value: "care" } });
  fireEvent.click(screen.getByRole("button", { name: "Create clinic" }));
  expect(await screen.findByText("Care Clinic")).toBeInTheDocument();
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
  fireEvent.click(screen.getByRole("button", { name: "Preview prompt" }));
  expect(await screen.findByText("MERGED_LAYER_1_2_3")).toBeInTheDocument();
});
