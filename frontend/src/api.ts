export type Role = "platform_owner" | "clinic_admin" | "receptionist" | "doctor";
export type Clinic = { id: string; name: string; slug: string; enabled: boolean };
export type User = { id: string; email: string; role: Role };
export type Session = { user: Pick<User, "id" | "email">; clinic: Clinic | null; role: Role };

const base = import.meta.env.VITE_API_BASE_URL ?? "";

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

function csrfToken(): string | undefined {
  const cookie = document.cookie.split("; ").find((part) => part.startsWith("doccrm_csrf="));
  return cookie ? decodeURIComponent(cookie.slice("doccrm_csrf=".length)) : undefined;
}

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const csrf = method !== "GET" && path !== "/api/auth/login" ? csrfToken() : undefined;
  const response = await fetch(base + path, {
    method,
    credentials: "include",
    headers: {
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      ...(csrf ? { "X-CSRF-Token": csrf } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const data = await response.json() as { detail?: string | { msg?: string }[] };
      if (typeof data.detail === "string") message = data.detail;
    } catch { /* Keep the HTTP status when the response has no JSON body. */ }
    throw new ApiError(response.status, message);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export async function apiUpload<T>(path: string, file: File): Promise<T> {
  const csrf = csrfToken();
  const form = new FormData();
  form.append("file", file);
  const response = await fetch(base + path, {
    method: "POST",
    credentials: "include",
    headers: csrf ? { "X-CSRF-Token": csrf } : {},
    body: form,
  });
  if (!response.ok) {
    let message = `Upload failed (${response.status})`;
    try {
      const data = (await response.json()) as { detail?: string };
      if (typeof data.detail === "string") message = data.detail;
    } catch { /* Ignore non-JSON error bodies. */ }
    throw new ApiError(response.status, message);
  }
  return response.json() as Promise<T>;
}
