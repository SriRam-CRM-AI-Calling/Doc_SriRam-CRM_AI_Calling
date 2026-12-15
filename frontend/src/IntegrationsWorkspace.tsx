import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, ApiError } from "./api";
import { WhatsAppSettings } from "./WhatsAppSettings";

type IntegrationItem = {
  id: string;
  provider: string;
  external_id: string | null;
  display_name: string | null;
  connected: boolean;
};

type WebhookItem = {
  id: string;
  clinic_key: string;
  name: string;
  default_specialty: string | null;
};

type SourceRow = {
  source: string;
  campaign: string;
  leads: number;
  connected: number;
  booked: number;
  visited: number;
};

export function IntegrationsWorkspace() {
  const [integrations, setIntegrations] = useState<IntegrationItem[]>([]);
  const [webhooks, setWebhooks] = useState<WebhookItem[]>([]);
  const [sources, setSources] = useState<SourceRow[]>([]);
  const [error, setError] = useState("");
  const [statusMsg, setStatusMsg] = useState("");

  const [pageId, setPageId] = useState("");
  const [pageName, setPageName] = useState("");
  const [pageToken, setPageToken] = useState("");
  const [verifyToken, setVerifyToken] = useState("");

  const [googleKey, setGoogleKey] = useState("");
  const [whName, setWhName] = useState("");
  const [whSecret, setWhSecret] = useState("");
  const [whSpecialty, setWhSpecialty] = useState("");

  const loadAll = useCallback(async () => {
    try {
      const [intRes, repRes] = await Promise.all([
        api<{ integrations: IntegrationItem[]; webhooks: WebhookItem[] }>("/api/clinic/integrations"),
        api<{ items: SourceRow[] }>("/api/clinic/reports/sources"),
      ]);
      setIntegrations(intRes.integrations);
      setWebhooks(intRes.webhooks);
      setSources(repRes.items);
      setError("");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not load integrations.");
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  async function saveMeta(e: FormEvent) {
    e.preventDefault();
    try {
      await api("/api/clinic/integrations/meta", "POST", {
        page_id: pageId,
        page_name: pageName,
        page_token: pageToken,
        verify_token: verifyToken,
      });
      setPageToken("");
      setVerifyToken("");
      setStatusMsg("Meta page connected.");
      await loadAll();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Failed to connect Meta page.");
    }
  }

  async function saveGoogle(e: FormEvent) {
    e.preventDefault();
    try {
      await api("/api/clinic/integrations/google", "POST", { google_key: googleKey });
      setGoogleKey("");
      setStatusMsg("Google Ads lead key saved.");
      await loadAll();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Failed to save Google key.");
    }
  }

  async function createWebhook(e: FormEvent) {
    e.preventDefault();
    try {
      await api("/api/clinic/integrations/webhooks", "POST", {
        name: whName,
        secret: whSecret,
        default_specialty: whSpecialty || null,
      });
      setWhName("");
      setWhSecret("");
      setWhSpecialty("");
      setStatusMsg("Website webhook created.");
      await loadAll();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Failed to create webhook.");
    }
  }

  return (
    <section className="content-area" aria-label="Integrations and sources">
      <div className="section-heading">
        <div>
          <p className="eyebrow">LEAD INGESTION</p>
          <h2>Integrations &amp; source report</h2>
        </div>
      </div>
      {error && <p className="notice-error" role="alert">{error}</p>}
      {statusMsg && <p role="status">{statusMsg}</p>}

      <div className="card create-card">
        <h3>Connect Meta Lead Ads page</h3>
        <form className="inline-form" onSubmit={(e) => void saveMeta(e)}>
          <label>Page ID<input required value={pageId} onChange={(e) => setPageId(e.target.value)} /></label>
          <label>Page name<input required value={pageName} onChange={(e) => setPageName(e.target.value)} /></label>
          <label>Page token<input type="password" required value={pageToken} onChange={(e) => setPageToken(e.target.value)} /></label>
          <label>Verify token<input required value={verifyToken} onChange={(e) => setVerifyToken(e.target.value)} /></label>
          <button className="button-primary">Connect Meta</button>
        </form>
        <ul>{integrations.map((i) => <li key={i.id}>{i.provider}: {i.display_name || i.external_id} ({i.connected ? "Connected" : "Pending"})</li>)}</ul>
      </div>

      <div className="card create-card">
        <h3>Google Ads lead form webhook</h3>
        <form className="inline-form" onSubmit={(e) => void saveGoogle(e)}>
          <label>Google key<input type="password" required minLength={8} value={googleKey} onChange={(e) => setGoogleKey(e.target.value)} /></label>
          <button className="button-subtle">Save Google key</button>
        </form>
      </div>

      <div className="card create-card">
        <h3>Website / landing page webhooks</h3>
        <form className="inline-form" onSubmit={(e) => void createWebhook(e)}>
          <label>Name<input required value={whName} onChange={(e) => setWhName(e.target.value)} /></label>
          <label>Header secret<input type="password" required minLength={8} value={whSecret} onChange={(e) => setWhSecret(e.target.value)} /></label>
          <label>Default specialty<input value={whSpecialty} onChange={(e) => setWhSpecialty(e.target.value)} /></label>
          <button className="button-primary">Add webhook</button>
        </form>
        <ul>{webhooks.map((w) => <li key={w.id}>{w.name} — <code>/api/hooks/{w.clinic_key}/lead</code></li>)}</ul>
      </div>

      <WhatsAppSettings />

      <div className="card table-wrap">
        <h3>Source attribution report</h3>
        <table>
          <thead><tr><th>Source</th><th>Campaign</th><th>Leads</th><th>Connected</th><th>Booked</th><th>Visited</th></tr></thead>
          <tbody>
            {sources.map((s) => (
              <tr key={`${s.source}-${s.campaign}`}>
                <td className="strong">{s.source}</td>
                <td>{s.campaign}</td>
                <td>{s.leads}</td>
                <td>{s.connected}</td>
                <td>{s.booked}</td>
                <td>{s.visited}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

