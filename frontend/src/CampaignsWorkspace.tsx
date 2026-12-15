import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, ApiError, type Role } from "./api";

type CampaignItem = {
  id: string;
  name: string;
  status: string;
  total_count: number;
  counts: { pending: number; processing: number; completed: number; failed: number; cancelled: number; paused: number };
};

type DndItem = { id: string; phone: string; reason: string | null };

export function CampaignsWorkspace({ role }: { role: Role }) {
  const canWrite = role === "clinic_admin" || role === "receptionist";
  const [campaigns, setCampaigns] = useState<CampaignItem[]>([]);
  const [dnd, setDnd] = useState<DndItem[]>([]);
  const [name, setName] = useState("");
  const [stage, setStage] = useState("");
  const [specialty, setSpecialty] = useState("");
  const [dndPhone, setDndPhone] = useState("");
  const [error, setError] = useState("");

  const loadAll = useCallback(async () => {
    try {
      const [cRes, dRes] = await Promise.all([
        api<{ items: CampaignItem[] }>("/api/clinic/campaigns"),
        api<{ items: DndItem[] }>("/api/clinic/dnd"),
      ]);
      setCampaigns(cRes.items);
      setDnd(dRes.items);
      setError("");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not load campaigns.");
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  async function createCampaign(e: FormEvent) {
    e.preventDefault();
    try {
      await api("/api/clinic/campaigns", "POST", {
        name,
        stage: stage || null,
        specialty: specialty || null,
      });
      setName(""); setStage(""); setSpecialty("");
      await loadAll();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not create campaign.");
    }
  }

  async function control(id: string, action: "start" | "pause" | "stop") {
    try {
      await api(`/api/clinic/campaigns/${encodeURIComponent(id)}/${action}`, "POST");
      await loadAll();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not update campaign.");
    }
  }

  return (
    <section className="content-area" aria-label="Campaigns workspace">
      <div className="section-heading">
        <div>
          <p className="eyebrow">QUEUE &amp; COMPLIANCE</p>
          <h2>Campaigns</h2>
        </div>
      </div>
      {error && <p className="notice-error" role="alert">{error}</p>}

      {canWrite && (
        <div className="card create-card">
          <h3>New calling campaign</h3>
          <form className="inline-form" onSubmit={(e) => void createCampaign(e)}>
            <label>Name<input required value={name} onChange={(e) => setName(e.target.value)} /></label>
            <label>Lead stage<input placeholder="e.g. New" value={stage} onChange={(e) => setStage(e.target.value)} /></label>
            <label>Specialty<input placeholder="e.g. Dental" value={specialty} onChange={(e) => setSpecialty(e.target.value)} /></label>
            <button className="button-primary">Create campaign</button>
          </form>
        </div>
      )}

      <div className="card table-wrap">
        <table>
          <thead><tr><th>Campaign</th><th>Status</th><th>Total</th><th>Pending</th><th>Done</th><th>Actions</th></tr></thead>
          <tbody>
            {campaigns.map((c) => (
              <tr key={c.id}>
                <td className="strong">{c.name}</td>
                <td>{c.status}</td>
                <td>{c.total_count}</td>
                <td>{c.counts.pending + c.counts.paused}</td>
                <td>{c.counts.completed}</td>
                <td className="actions">
                  {canWrite && (
                    <>
                      <button className="button-subtle" onClick={() => void control(c.id, "start")}>Start</button>
                      <button className="button-subtle" onClick={() => void control(c.id, "pause")}>Pause</button>
                      <button className="button-subtle" onClick={() => void control(c.id, "stop")}>Stop</button>
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card create-card">
        <h3>DND numbers ({dnd.length})</h3>
        {canWrite && (
          <form className="inline-form" onSubmit={(e) => {
            e.preventDefault();
            void api("/api/clinic/dnd", "POST", { phone: dndPhone, reason: "Manual DND" }).then(() => { setDndPhone(""); return loadAll(); }).catch((c) => setError(c instanceof ApiError ? c.message : "Failed to add DND."));
          }}>
            <label>Phone<input required value={dndPhone} onChange={(e) => setDndPhone(e.target.value)} /></label>
            <button className="button-subtle">Add DND</button>
          </form>
        )}
        <ul>{dnd.map((d) => <li key={d.id}>{d.phone} — {d.reason}</li>)}</ul>
      </div>
    </section>
  );
}
