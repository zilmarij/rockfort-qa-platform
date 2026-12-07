export const fmtDate = (s: string | null | undefined) =>
  s ? new Date(s).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "–";
export const fmtDay = (s: string) => new Date(s).toLocaleDateString(undefined, { day: "numeric", month: "short" });
export const fmtScore = (n: number | null | undefined) => (n == null ? "–" : n.toFixed(1));
export const fmtPct = (n: number | null | undefined) => (n == null ? "–" : `${Math.round(n * 100)}%`);
export const fmtUsd = (n: number | null | undefined) => (n == null ? "–" : `$${n < 0.01 ? n.toFixed(5) : n.toFixed(3)}`);
export const fmtMs = (n: number | null | undefined) => (n == null ? "–" : n >= 1000 ? `${(n / 1000).toFixed(1)} s` : `${Math.round(n)} ms`);
export const fmtNum = (n: number | null | undefined) => (n == null ? "–" : n.toLocaleString());
export const label = (s: string) => s.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());

export const VERDICT_STYLE: Record<string, string> = {
  verified: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  contradicted: "bg-amber-50 text-amber-800 ring-amber-200",
  policy_violation: "bg-rose-50 text-rose-700 ring-rose-200",
  unsupported: "bg-slate-100 text-slate-700 ring-slate-200",
  insufficient_evidence: "bg-sky-50 text-sky-700 ring-sky-200",
};

export const VERDICTS = ["verified", "unsupported", "contradicted", "policy_violation", "insufficient_evidence"];
