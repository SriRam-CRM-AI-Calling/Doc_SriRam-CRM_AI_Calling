import { FormEvent, useEffect, useState } from "react";
import { api, ApiError } from "./api";

type LedgerRow = {
  id: string;
  entry_type: string;
  amount_paise: number;
  balance_after_paise: number;
  note: string | null;
  created_at: string;
};

type UsageDay = { date: string; calls: number; duration_sec: number; billed_paise: number };

type WalletSummary = {
  balance_paise: number;
  available_minutes: number;
  low_balance: boolean;
  price_plan: { name: string; per_second_paise: number; whatsapp_paise: number };
  ledger: LedgerRow[];
  usage_by_day: UsageDay[];
};

type OwnerWallet = {
  clinic_id: string;
  clinic_name: string;
  balance_paise: number;
  low_balance: boolean;
  per_second_paise: number;
  plan_name: string;
};

type CostReportRow = {
  clinic_id: string;
  clinic_name: string;
  calls: number;
  duration_sec: number;
  clinic_billed_paise: number;
  provider_cost_paise: number;
  margin_paise: number;
};

function fmtRs(paise: number) {
  return `₹${(paise / 100).toFixed(2)}`;
}

export function ClinicWalletPanel() {
  const [data, setData] = useState<WalletSummary | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    void api<WalletSummary>("/api/clinic/wallet")
      .then(setData)
      .catch((cause) => setError(cause instanceof ApiError ? cause.message : "Could not load wallet."));
  }, []);

  return (
    <section className="content-area" aria-label="Clinic wallet and billing">
      <div className="section-heading">
        <div>
          <p className="eyebrow">PREPAID WALLET</p>
          <h2>Wallet &amp; billing</h2>
        </div>
        {data && <span className="count-pill">{fmtRs(data.balance_paise)} ({data.available_minutes} min)</span>}
      </div>
      {error && <p className="notice-error" role="alert">{error}</p>}
      {data?.low_balance && (
        <p className="notice-error" role="status">
          Low wallet balance: recharge with your account manager to avoid outbound call pause.
        </p>
      )}
      {data && (
        <>
          <div className="card">
            <p className="muted">Plan: {data.price_plan.name} · {data.price_plan.per_second_paise}p/sec voice · {data.price_plan.whatsapp_paise}p WhatsApp</p>
          </div>
          <div className="card">
            <h3>Usage by day</h3>
            <table>
              <thead><tr><th>Date</th><th>Calls</th><th>Duration</th><th>Billed</th></tr></thead>
              <tbody>
                {data.usage_by_day.map((u) => (
                  <tr key={u.date}><td>{u.date}</td><td>{u.calls}</td><td>{u.duration_sec}s</td><td>{fmtRs(u.billed_paise)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="card">
            <h3>Ledger</h3>
            <table>
              <thead><tr><th>Type</th><th>Amount</th><th>Balance</th><th>Note</th></tr></thead>
              <tbody>
                {data.ledger.map((l) => (
                  <tr key={l.id}><td>{l.entry_type}</td><td>{fmtRs(l.amount_paise)}</td><td>{fmtRs(l.balance_after_paise)}</td><td>{l.note ?? "—"}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}

export function OwnerBillingPanel() {
  const [wallets, setWallets] = useState<OwnerWallet[]>([]);
  const [report, setReport] = useState<{ items: CostReportRow[]; totals: { clinic_billed_paise: number; provider_cost_paise: number; margin_paise: number } } | null>(null);
  const [clinicId, setClinicId] = useState("");
  const [amountRs, setAmountRs] = useState("1000");
  const [note, setNote] = useState("");
  const [statusMsg, setStatusMsg] = useState("");
  const [error, setError] = useState("");

  async function reload() {
    try {
      const [wRes, rRes] = await Promise.all([
        api<{ items: OwnerWallet[] }>("/api/owner/wallets"),
        api<{ items: CostReportRow[]; totals: { clinic_billed_paise: number; provider_cost_paise: number; margin_paise: number } }>("/api/owner/cost-report"),
      ]);
      setWallets(wRes.items);
      if (wRes.items.length > 0) setClinicId((prev) => prev || wRes.items[0].clinic_id);
      setReport(rRes);
      setError("");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not load billing data.");
    }
  }

  useEffect(() => {
    void reload();
  }, []);

  async function addCredit(e: FormEvent) {
    e.preventDefault();
    if (!clinicId) return;
    try {
      const paise = Math.round(Number(amountRs) * 100);
      await api(`/api/owner/clinics/${encodeURIComponent(clinicId)}/wallet/credit`, "POST", {
        amount_paise: paise,
        entry_type: "credit",
        note,
      });
      setNote("");
      setStatusMsg("Wallet credited.");
      await reload();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Could not credit wallet.");
    }
  }

  return (
    <div className="card">
      <h3>Prepaid wallets &amp; margin</h3>
      {error && <p className="notice-error" role="alert">{error}</p>}
      {statusMsg && <p role="status">{statusMsg}</p>}
      <form className="inline-form" onSubmit={(e) => void addCredit(e)}>
        <select aria-label="Wallet clinic" value={clinicId} onChange={(e) => setClinicId(e.target.value)}>
          {wallets.map((w) => <option key={w.clinic_id} value={w.clinic_id}>{w.clinic_name} ({fmtRs(w.balance_paise)})</option>)}
        </select>
        <input aria-label="Credit INR" type="number" min={1} value={amountRs} onChange={(e) => setAmountRs(e.target.value)} />
        <input aria-label="Credit note" required placeholder="Manual top-up note" value={note} onChange={(e) => setNote(e.target.value)} />
        <button className="button-primary">Add credit</button>
      </form>
      {report && (
        <table>
          <thead><tr><th>Clinic</th><th>Calls</th><th>Clinic billed</th><th>Provider cost</th><th>Margin</th></tr></thead>
          <tbody>
            {report.items.map((r) => (
              <tr key={r.clinic_id}><td>{r.clinic_name}</td><td>{r.calls}</td><td>{fmtRs(r.clinic_billed_paise)}</td><td>{fmtRs(r.provider_cost_paise)}</td><td>{fmtRs(r.margin_paise)}</td></tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
