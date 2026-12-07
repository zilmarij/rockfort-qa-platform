import { useQuery } from "@tanstack/react-query";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Card, Empty, PageHeader, Select, Spinner, Stat } from "../components/ui";
import { useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDay, fmtMs, fmtNum, fmtPct, fmtScore, fmtUsd, label } from "../lib/format";

function Personal({ d }: { d: any }) {
  return (
    <>
      <PageHeader title="My quality" subtitle="Results a reviewer has checked for your conversations" />
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label="My conversations" value={d.my_conversations} />
        <Stat label="Reviewed evaluations" value={d.reviewed_evaluations} />
        <Stat label="Average score" value={fmtScore(d.average_score)} />
        <Stat label="Pass rate" value={fmtPct(d.pass_rate)} />
      </div>
      <Card title="Criteria to improve" className="mt-4">
        {d.criteria_to_improve.length ? (
          <ul className="space-y-1 text-sm">
            {d.criteria_to_improve.map(([k, n]: [string, number]) => (
              <li key={k} className="flex justify-between">
                <span>{label(k)}</span>
                <span className="text-slate-500">{n}× below the pass mark</span>
              </li>
            ))}
          </ul>
        ) : (
          <Empty>Nothing to improve yet. Nice work.</Empty>
        )}
      </Card>
    </>
  );
}

export default function Dashboard() {
  const { can } = useAuth();
  const [channel, setChannel] = useState("");
  const q = { channel };
  const dash = useQuery({ queryKey: ["dashboard", q], queryFn: () => api("/dashboard", { query: q }) });
  const trends = useQuery({ queryKey: ["trends", q], queryFn: () => api<any[]>("/analytics/quality-trends", { query: q }), enabled: can("analytics:org") });
  const issues = useQuery({ queryKey: ["issues", q], queryFn: () => api("/analytics/compliance-issues", { query: q }), enabled: can("analytics:org") });

  if (dash.isLoading) return <Spinner />;
  const d: any = dash.data;
  if (!d) return null;
  if (d.scope === "personal") return <Personal d={d} />;
  const acc = d.ai_accuracy;

  return (
    <>
      <PageHeader
        title="Dashboard"
        subtitle="Production evaluations only; rejected evaluations are excluded from quality numbers"
        actions={
          <Select value={channel} onChange={(e) => setChannel(e.target.value)}>
            <option value="">All channels</option>
            <option value="chat">Chat</option>
            <option value="email">Email</option>
            <option value="phone">Phone</option>
          </Select>
        }
      />
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
        <Stat label="Conversations" value={fmtNum(d.total_conversations)} hint={`${d.evaluated_conversations} evaluated`} />
        <Stat label="Avg quality score" value={fmtScore(d.average_quality_score)} hint={`pass rate ${fmtPct(d.pass_rate)}`} />
        <Stat label="Policy violations" value={d.potential_policy_violations} tone={d.potential_policy_violations ? "red" : undefined} hint="evaluations with ≥1 violation" />
        <Stat label="Pending reviews" value={d.pending_reviews} tone={d.flagged_for_review ? "amber" : undefined} hint={`${d.flagged_for_review} flagged (e.g. injection)`} />
        <Stat label="Human-reviewed" value={d.human_reviewed_evaluations} />
        <Stat label="AI ↔ human agreement" value={fmtPct(acc.pass_fail_agreement)} hint={`kappa ${acc.cohens_kappa ?? "–"} · claims accepted ${fmtPct(acc.claim_acceptance_rate)}`} />
        <Stat label="Avg score gap (AI vs human)" value={fmtScore(acc.mean_abs_overall_gap)} hint="points on 0–100" />
        <Stat label="Avg evaluation latency" value={fmtMs(d.average_evaluation_latency_ms)} />
        {d.tokens && <Stat label="Tokens" value={fmtNum(d.tokens.input + d.tokens.output)} hint={`${fmtNum(d.tokens.input)} in · ${fmtNum(d.tokens.output)} out`} />}
        {d.estimated_cost_usd != null && (
          <Stat label="Estimated AI cost" value={fmtUsd(d.estimated_cost_usd)} hint={Object.entries(d.cost_by_purpose ?? {}).map(([k, v]: any) => `${k} ${fmtUsd(v.cost_usd)}`).join(" · ")} />
        )}
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card title="Quality trend" className="lg:col-span-2">
          {trends.data?.length ? (
            <ResponsiveContainer width="100%" height={260}>
              <LineChart data={trends.data.map((t) => ({ ...t, pass_rate: t.pass_rate == null ? null : t.pass_rate * 100 }))}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="date" tickFormatter={fmtDay} fontSize={12} />
                <YAxis domain={[0, 100]} fontSize={12} />
                <Tooltip labelFormatter={(v) => fmtDay(String(v))} />
                <Legend />
                <Line type="monotone" dataKey="average_score" name="Avg score" stroke="#4f46e5" strokeWidth={2} dot={false} />
                <Line type="monotone" dataKey="pass_rate" name="Pass rate %" stroke="#10b981" strokeWidth={2} dot={false} />
              </LineChart>
            </ResponsiveContainer>
          ) : (
            <Empty>No evaluations yet.</Empty>
          )}
        </Card>
        <Card title="Top compliance issues">
          {issues.data?.failed_criteria?.length ? (
            <ul className="space-y-2 text-sm">
              {issues.data.failed_criteria.slice(0, 6).map((c: any) => (
                <li key={c.criterion}>
                  <div className="flex justify-between">
                    <span>{label(c.criterion)}</span>
                    <span className="text-slate-500">{fmtPct(c.rate)}</span>
                  </div>
                  <div className="mt-1 h-1.5 rounded bg-slate-100">
                    <div className="h-1.5 rounded bg-rose-400" style={{ width: `${Math.round(c.rate * 100)}%` }} />
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <Empty>No failed criteria.</Empty>
          )}
          {issues.data?.most_breached_policies?.length > 0 && (
            <div className="mt-4 border-t border-slate-100 pt-3">
              <div className="mb-1 text-xs font-medium text-slate-500">Most breached policy sections</div>
              {issues.data.most_breached_policies.slice(0, 4).map((p: any) => (
                <div key={p.policy_section} className="flex justify-between text-xs">
                  <span className="truncate pr-2">{p.policy_section}</span>
                  <span className="text-slate-500">{p.count}</span>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>
    </>
  );
}
