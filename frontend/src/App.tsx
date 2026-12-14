import { useEffect, useState } from "react";

type HealthState = "loading" | "healthy" | "unavailable";

export default function App() {
  const [health, setHealth] = useState<HealthState>("loading");

  useEffect(() => {
    const controller = new AbortController();
    const apiBase = import.meta.env.VITE_API_BASE_URL ?? "";

    fetch(apiBase + "/api/health", { signal: controller.signal })
      .then((response) => {
        if (!response.ok) throw new Error("health request failed");
        return response.json() as Promise<{ status?: string }>;
      })
      .then((result) => setHealth(result.status === "ok" ? "healthy" : "unavailable"))
      .catch((error: unknown) => {
        if (error instanceof Error && error.name === "AbortError") return;
        setHealth("unavailable");
      });

    return () => controller.abort();
  }, []);

  const statusText = {
    loading: "Checking backend health…",
    healthy: "Backend API is healthy",
    unavailable: "Backend API is unavailable",
  }[health];

  return (
    <main className="page-shell mx-auto max-w-5xl px-7 py-16">
      <header className="page-header mb-8">
        <span className="eyebrow">CLINIC OPERATIONS</span>
        <h1>Doctor CRM AI Calling</h1>
        <p>Clinic, patient and appointment workspace</p>
      </header>
      <section className="status-card flex items-center gap-4 rounded-xl border p-6 shadow-sm" aria-label="System status">
        <div className={"status-indicator status-" + health} aria-hidden="true" />
        <div>
          <h2>Backend status</h2>
          <p role="status" aria-live="polite">{statusText}</p>
        </div>
      </section>
      <footer>Private clinic workspace · India</footer>
    </main>
  );
}
