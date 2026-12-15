import { FormEvent, useEffect, useState } from "react";
import { api, ApiError } from "./api";

type Template = { message_type: string; meta_name: string; language: string; variables: string[] };
type Config = { configured: boolean; phone_number_id: string | null; active: boolean; templates: Template[] };
const types = ["appointment_confirmation", "clinic_location", "reminder", "delay_notice", "review_request", "doctor_profile"];

export function WhatsAppSettings() {
  const [config, setConfig] = useState<Config | null>(null);
  const [phoneId, setPhoneId] = useState("");
  const [token, setToken] = useState("");
  const [appSecret, setAppSecret] = useState("");
  const [verifyToken, setVerifyToken] = useState("");
  const [active, setActive] = useState(false);
  const [kind, setKind] = useState(types[0]);
  const [metaName, setMetaName] = useState("");
  const [language, setLanguage] = useState("en_US");
  const [variables, setVariables] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  async function refresh() {
    const data = await api<Config>("/api/clinic/whatsapp");
    setConfig(data);
    setPhoneId(data.phone_number_id || "");
    setActive(data.active);
  }
  useEffect(() => { void refresh().catch(() => setError("WhatsApp settings could not be loaded.")); }, []);

  async function saveConfig(event: FormEvent) {
    event.preventDefault();
    try {
      await api("/api/clinic/whatsapp", "PUT", {
        phone_number_id: phoneId, access_token: token, app_secret: appSecret,
        verify_token: verifyToken, active,
      });
      setToken(""); setAppSecret(""); setVerifyToken("");
      setNotice("Sender configuration saved. Credentials remain on the server.");
      setError("");
      await refresh();
    } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not save WhatsApp sender."); }
  }

  async function saveTemplate(event: FormEvent) {
    event.preventDefault();
    try {
      await api("/api/clinic/whatsapp/templates", "PUT", {
        message_type: kind, meta_name: metaName, language,
        variables: variables.split(",").map((v) => v.trim()).filter(Boolean),
      });
      setNotice("Template mapping saved. Approval must be confirmed in Meta Business Manager.");
      setError("");
      await refresh();
    } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not save template mapping."); }
  }

  return <div className="card create-card" aria-label="WhatsApp Cloud API settings">
    <h3>WhatsApp Cloud API</h3>
    <p>Webhook callback <code>/api/hooks/whatsapp</code>. Use the same verify token in Meta.</p>
    {error && <p className="notice-error" role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    <p>Sender {config?.configured ? config.phone_number_id : "not configured"}. Sending {config?.active ? "enabled" : "disabled"}.</p>
    <form className="inline-form" onSubmit={(e) => void saveConfig(e)}>
      <label>Phone number ID<input required pattern="[0-9]{5,30}" value={phoneId} onChange={(e) => setPhoneId(e.target.value)} /></label>
      <label>Access token<input required type="password" autoComplete="new-password" value={token} onChange={(e) => setToken(e.target.value)} /></label>
      <label>App secret<input required type="password" autoComplete="new-password" value={appSecret} onChange={(e) => setAppSecret(e.target.value)} /></label>
      <label>Verify token<input required type="password" autoComplete="new-password" value={verifyToken} onChange={(e) => setVerifyToken(e.target.value)} /></label>
      <label><input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} /> Enable sending</label>
      <button className="button-primary">Save sender</button>
    </form>
    <h4>Approved templates</h4>
    <form className="inline-form" onSubmit={(e) => void saveTemplate(e)}>
      <label>Message type<select value={kind} onChange={(e) => setKind(e.target.value)}>{types.map((type) => <option key={type}>{type}</option>)}</select></label>
      <label>Meta template name<input required pattern="[a-z0-9_]+" value={metaName} onChange={(e) => setMetaName(e.target.value)} /></label>
      <label>Language<input required pattern="[a-z]{2}_[A-Z]{2}" value={language} onChange={(e) => setLanguage(e.target.value)} /></label>
      <label>Body variables in order<input placeholder="slot_start, map_link" value={variables} onChange={(e) => setVariables(e.target.value)} /></label>
      <button className="button-subtle">Save mapping</button>
    </form>
    <ul>{config?.templates?.map((t) => <li key={t.message_type}>{t.message_type} → {t.meta_name} ({t.language})</li>)}</ul>
  </div>;
}

