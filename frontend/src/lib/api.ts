// Thin fetch wrapper: adds the bearer token, the super admin's selected org, and turns API errors
// (including the promotion gate's 409 body) into readable messages.

const TOKEN_KEY = "qa.token";
const ORG_KEY = "qa.org";

export const session = {
  token: () => localStorage.getItem(TOKEN_KEY),
  setToken: (t: string | null) => (t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY)),
  org: () => localStorage.getItem(ORG_KEY),
  setOrg: (id: string | null) => (id ? localStorage.setItem(ORG_KEY, id) : localStorage.removeItem(ORG_KEY)),
};

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown) {
    super(describe(detail) || `Request failed (${status})`);
    this.status = status;
    this.detail = detail;
  }
}

function describe(detail: unknown): string {
  if (!detail) return "";
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail))
    return detail
      .map((d) => (typeof d === "string" ? d : `${(d.loc ?? []).slice(1).join(".")}: ${d.msg}`))
      .join("; ");
  if (typeof detail === "object") {
    const d = detail as { message?: string; reasons?: string[] };
    if (d.message) return d.reasons?.length ? `${d.message}: ${d.reasons.join("; ")}` : d.message;
  }
  return JSON.stringify(detail);
}

type Opts = { method?: string; body?: unknown; form?: FormData; query?: Record<string, unknown> };

export async function api<T = any>(path: string, opts: Opts = {}): Promise<T> {
  const qs = opts.query
    ? "?" +
      new URLSearchParams(
        Object.entries(opts.query)
          .filter(([, v]) => v !== undefined && v !== null && v !== "")
          .map(([k, v]) => [k, String(v)]),
      ).toString()
    : "";
  const headers: Record<string, string> = {};
  const token = session.token();
  if (token) headers.Authorization = `Bearer ${token}`;
  const org = session.org();
  if (org) headers["X-Org-Id"] = org; // only honoured for super admins; ignored for everyone else
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  const res = await fetch(`/api${path}${qs === "?" ? "" : qs}`, { method: opts.method ?? "GET", headers, body });
  if (res.status === 401 && token) {
    session.setToken(null);
    window.location.href = "/login";
  }
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, data?.detail ?? data);
  return data as T;
}
