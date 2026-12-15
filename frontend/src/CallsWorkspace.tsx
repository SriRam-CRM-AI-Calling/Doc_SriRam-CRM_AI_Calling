import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "./api";

type CallItem = {
  id: string;
  direction: string;
  call_type: string;
  status: string;
  duration_sec: number;
  recording_key: string | null;
  outcome: string | null;
  emergency_flagged: boolean;
  created_at: string;
};

type CallDetail = CallItem & {
  summary: string | null;
  extracted: Record<string, unknown>;
  score_reason: string | null;
  transcript: { speaker?: string; text?: string }[];
  tool_logs: { tool?: string; args?: Record<string, unknown>; ms?: number }[];
};

export function CallsWorkspace() {
  const [calls, setCalls] = useState<CallItem[]>([]);
  const [detail, setDetail] = useState<CallDetail | null>(null);
  const [outcome, setOutcome] = useState("");
  const [score, setScore] = useState("");
  const [campaign, setCampaign] = useState("");
  const [error, setError] = useState("");

  const loadCalls = useCallback(async () => {
    const params = new URLSearchParams();
    if (outcome) params.set("outcome", outcome);
    if (score) params.set("score", score);
    if (campaign) params.set("campaign", campaign);
    const qs = params.toString();
    try {
      const res = await api<{ items: CallItem[] }>(`/api/clinic/calls${qs ? `?${qs}` : ""}`);
      setCalls(res.items);
      setError("");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not load calls.");
    }
  }, [campaign, outcome, score]);

  useEffect(() => {
    void loadCalls();
  }, [loadCalls]);

  async function openCall(callId: string) {
    try {
      setDetail(await api<CallDetail>(`/api/clinic/calls/${encodeURIComponent(callId)}`));
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not load call details.");
    }
  }

  return (
    <section className="content-area" aria-label="Calls workspace">
      <div className="section-heading">
        <div>
          <p className="eyebrow">CALL INTELLIGENCE</p>
          <h2>Calls</h2>
        </div>
        <div className="inline-form">
          <select aria-label="Filter outcome" value={outcome} onChange={(e) => setOutcome(e.target.value)}>
            <option value="">All outcomes</option>
            {["booked", "interested", "callback", "not_interested", "wrong_number", "emergency", "no_answer"].map((o) => (
              <option key={o} value={o}>{o}</option>
            ))}
          </select>
          <select aria-label="Filter score" value={score} onChange={(e) => setScore(e.target.value)}>
            <option value="">All scores</option>
            <option value="hot">hot</option>
            <option value="warm">warm</option>
            <option value="cold">cold</option>
          </select>
          <input aria-label="Filter campaign" placeholder="Campaign" value={campaign} onChange={(e) => setCampaign(e.target.value)} />
        </div>
      </div>
      {error && <p className="notice-error" role="alert">{error}</p>}

      <div className="card table-wrap">
        <table>
          <thead><tr><th>Direction</th><th>Type</th><th>Status</th><th>Outcome</th><th>Duration</th><th>Actions</th></tr></thead>
          <tbody>
            {calls.map((c) => (
              <tr key={c.id}>
                <td>{c.direction}</td>
                <td>{c.call_type}</td>
                <td>{c.status}</td>
                <td>{c.outcome || "—"}</td>
                <td>{c.duration_sec}s</td>
                <td><button className="button-subtle" onClick={() => void openCall(c.id)}>Inspect</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {detail && (
        <aside className="card modal-card" aria-label="Call detail">
          <div className="section-heading">
            <h3>Call {detail.id.slice(0, 8)} — {detail.outcome || detail.status}</h3>
            <button className="button-subtle" onClick={() => setDetail(null)}>Close</button>
          </div>
          {detail.recording_key && <p className="muted">Recording key: <code>{detail.recording_key}</code></p>}
          {detail.summary && (
            <div>
              <h4>Summary</h4>
              <pre>{detail.summary}</pre>
            </div>
          )}
          <h4>Extracted fields</h4>
          <pre>{JSON.stringify(detail.extracted, null, 2)}</pre>
          <h4>Transcript</h4>
          <ul>{detail.transcript.map((t, i) => <li key={i}><strong>{t.speaker || "speaker"}:</strong> {t.text}</li>)}</ul>
          <h4>Tools used ({detail.tool_logs.length})</h4>
          <ul>{detail.tool_logs.map((tl, i) => <li key={i}>{tl.tool} ({tl.ms ?? 0} ms)</li>)}</ul>
        </aside>
      )}
    </section>
  );
}
