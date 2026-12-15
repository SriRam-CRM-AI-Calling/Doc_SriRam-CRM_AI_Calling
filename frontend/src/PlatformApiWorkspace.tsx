import { FormEvent, useEffect, useState } from "react";
import { api, ApiError } from "./api";

type ApiKeyRow = { id: string; name: string; key_prefix: string; active: boolean; last_used_at: string | null };
type WebhookRow = { id: string; url: string; events: string[]; active: boolean };

export function ClinicPlatformApiPanel() {
  const [keys, setKeys] = useState<ApiKeyRow[]>([]);
  const [webhooks, setWebhooks] = useState<WebhookRow[]>([]);
  const [keyName, setKeyName] = useState("");
  const [newKeySecret, setNewKeySecret] = useState("");
  const [hookUrl, setHookUrl] = useState("");
  const [hookSecret, setHookSecret] = useState("");
  const [sheetId, setSheetId] = useState("");
  const [sheetName, setSheetName] = useState("Calls");
  const [sheetCreds, setSheetCreds] = useState("");
  const [statusMsg, setStatusMsg] = useState("");
  const [error, setError] = useState("");

  async function reload() {
    try {
      const [kRes, wRes, sRes] = await Promise.all([
        api<{ items: ApiKeyRow[] }>("/api/clinic/api-keys"),
        api<{ items: WebhookRow[] }>("/api/clinic/outbound-webhooks"),
        api<{ configured: boolean; spreadsheet_id?: string; sheet_name?: string }>("/api/clinic/sheets"),
      ]);
      setKeys(kRes.items);
      setWebhooks(wRes.items);
      if (sRes.configured) {
        setSheetId(sRes.spreadsheet_id ?? "");
        setSheetName(sRes.sheet_name ?? "Calls");
      }
      setError("");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not load API settings.");
    }
  }

  useEffect(() => {
    void reload();
  }, []);

  async function addKey(e: FormEvent) {
    e.preventDefault();
    try {
      const res = await api<{ api_key: string }>("/api/clinic/api-keys", "POST", { name: keyName });
      setNewKeySecret(res.api_key);
      setKeyName("");
      await reload();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not create API key.");
    }
  }

  async function addWebhook(e: FormEvent) {
    e.preventDefault();
    try {
      await api("/api/clinic/outbound-webhooks", "POST", {
        url: hookUrl,
        secret: hookSecret,
        events: ["call.completed", "appointment.booked"],
      });
      setHookUrl("");
      setHookSecret("");
      setStatusMsg("Outbound webhook saved.");
      await reload();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not save webhook.");
    }
  }

  async function saveSheet(e: FormEvent) {
    e.preventDefault();
    try {
      await api("/api/clinic/sheets", "PUT", {
        spreadsheet_id: sheetId,
        sheet_name: sheetName,
        service_account_json: sheetCreds,
        active: true,
      });
      setSheetCreds("");
      setStatusMsg("Google Sheets export saved.");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not save Sheets config.");
    }
  }

  return (
    <section className="content-area" aria-label="Public API, webhooks, and Google Sheets">
      <div className="section-heading">
        <div>
          <p className="eyebrow">TIER &amp; DEVELOPER API</p>
          <h2>API, webhooks &amp; Sheets</h2>
        </div>
      </div>
      {error && <p className="notice-error" role="alert">{error}</p>}
      {statusMsg && <p role="status">{statusMsg}</p>}
      {newKeySecret && <p className="card" role="status">Copy API key now (shown once): <code>{newKeySecret}</code></p>}

      <div className="card">
        <h3>Public API keys (v1)</h3>
        <form className="inline-form" onSubmit={(e) => void addKey(e)}>
          <input aria-label="API key name" required placeholder="e.g. CRM Sync" value={keyName} onChange={(e) => setKeyName(e.target.value)} />
          <button className="button-primary">Create API key</button>
        </form>
        <ul>
          {keys.map((k) => <li key={k.id}>{k.name} ({k.key_prefix}…) — {k.active ? "active" : "revoked"}</li>)}
        </ul>
      </div>

      <div className="card">
        <h3>Outbound webhooks</h3>
        <form className="inline-form" onSubmit={(e) => void addWebhook(e)}>
          <input aria-label="Webhook URL" required placeholder="https://example.com/hook" value={hookUrl} onChange={(e) => setHookUrl(e.target.value)} />
          <input aria-label="Webhook secret" required type="password" placeholder="Signing secret" value={hookSecret} onChange={(e) => setHookSecret(e.target.value)} />
          <button className="button-primary">Add webhook</button>
        </form>
        <ul>
          {webhooks.map((w) => <li key={w.id}>{w.url} ({w.events.join(", ")})</li>)}
        </ul>
      </div>

      <div className="card">
        <h3>Google Sheets export</h3>
        <form className="inline-form" onSubmit={(e) => void saveSheet(e)}>
          <input aria-label="Spreadsheet ID" required placeholder="Spreadsheet ID" value={sheetId} onChange={(e) => setSheetId(e.target.value)} />
          <input aria-label="Sheet name" required value={sheetName} onChange={(e) => setSheetName(e.target.value)} />
          <input aria-label="Service account JSON" required type="password" placeholder="Service account JSON" value={sheetCreds} onChange={(e) => setSheetCreds(e.target.value)} />
          <button className="button-primary">Save Sheets</button>
        </form>
      </div>
    </section>
  );
}
