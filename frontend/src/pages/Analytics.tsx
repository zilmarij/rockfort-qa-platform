import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Badge, Card, Empty, Field, Input, PageHeader, Select, Spinner, Table, Tabs, Td } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDay, fmtMs, fmtNum, fmtPct, fmtScore, fmtUsd, label } from "../lib/format";
import type { EvalConfig } from "../lib/types";

type Tab = "quality-trends" | "recurring-complaints" | "compliance-issues" | "review-disagreement" | "costs" | "model-performance";

export default function Analytics() {
  const { can } = useAuth();
  const [tab, setTab] = useState<Tab>("quality-trends");
  const [f, setF] = useState({ date_from: "", date_to: "", channel: "", criterion: "", config_id: "" });
  const configs = useQuery({ queryKey: ["configs"], queryFn: () => api<EvalConfig[]>("/evaluation-configs") });
  const query = { ...f, date_from: f.date_from ? `${f.date_from}T00:00:00Z` : "", date_to: f.date_to ? `${f.date_to}T23:59:59Z` : "" };
  const { data, isLoading } = useQuery({ queryKey: ["analytics", tab, query], queryFn: () => api<any>(`/analytics/${tab}`, { query }) });
  const tabs: { value: Tab; label: string }[] = [
    { value: "quality-trends", label: "Quality trends" }, { value: "recurring-complaints", label: "Recurring complaints" },
    { value: "compliance-issues", label: "Compliance issues" }, { value: "review-disagreement", label: "Review disagreement" },
    ...(can("cost:read") ? [{ value: "costs" as Tab, label: "AI costs" }] : []), { value: "model-performance", label: "Model performance" },
  ];
  return (
    <>
      <PageHeader title="Analytics" subtitle="Production evaluations; filter by date, channel, criterion and config" />
      <Card className="mb-4">
        <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
          <Field label="From"><Input type="date" value={f.date_from} onChange={(e) => setF({ ...f, date_from: e.target.value })} /></Field>
          <Field label="To"><Input type="date" value={f.date_to} onChange={(e) => setF({ ...f, date_to: e.target.value })} /></Field>
          <Field label="Channel"><Select className="w-full" value={f.channel} onChange={(e) => setF({ ...f, channel: e.target.value })}><option value="">All</option><option value="chat">Chat</option><option value="email">Email</option><option value="phone">Phone</option></Select></Field>
          <Field label="Criterion"><Select className="w-full" value={f.criterion} onChange={(e) => setF({ ...f, criterion: e.target.value })}><option value="">All</option>{["response_accuracy", "policy_compliance", "identity_verification", "recording_disclosure", "communication_quality", "problem_resolution"].map((c) => <option key={c} value={c}>{label(c)}</option>)}</Select></Field>
          <Field label="Config"><Select className="w-full" value={f.config_id} onChange={(e) => setF({ ...f, config_id: e.target.value })}><option value="">All</option>{configs.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</Select></Field>
        </div>
      </Card>
      <Tabs value={tab} onChange={setTab} tabs={tabs} />
      <Card>
        {isLoading || !data ? <Spinner /> : (
          <>
            {tab === "quality-trends" && (!data.length ? <Empty>No data.</Empty> : (
              <>
                <ResponsiveContainer width="100%" height={240}>
                  <BarChart data={data}><CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" /><XAxis dataKey="date" tickFormatter={fmtDay} fontSize={12} /><YAxis domain={[0, 100]} fontSize={12} /><Tooltip labelFormatter={(v) => fmtDay(String(v))} /><Bar dataKey="average_score" name="Avg score" fill="#6366f1" radius={[4, 4, 0, 0]} /></BarChart>
                </ResponsiveContainer>
                <Table head={["Date", "Evaluations", "Avg score", "Pass rate", "Violations", ...(f.criterion ? [`${label(f.criterion)} avg`] : [])]}>
                  {data.map((r: any) => <tr key={r.date}><Td>{r.date}</Td><Td>{r.evaluations}</Td><Td>{fmtScore(r.average_score)}</Td><Td>{fmtPct(r.pass_rate)}</Td><Td>{r.violations}</Td>{f.criterion && <Td>{fmtScore(r.criterion_average)}</Td>}</tr>)}
                </Table>
              </>
            ))}
            {tab === "recurring-complaints" && (
              <Table head={["Topic", "Conversations", "Avg score", "Fail rate", "Violations"]}>
                {data.map((r: any) => <tr key={r.topic}><Td className="font-medium">{r.topic}</Td><Td>{r.conversations}</Td><Td>{fmtScore(r.average_score)}</Td><Td>{fmtPct(r.fail_rate)}</Td><Td>{r.violations}</Td></tr>)}
              </Table>
            )}
            {tab === "compliance-issues" && (
              <div className="grid gap-6 md:grid-cols-2">
                <div><h3 className="mb-2 text-sm font-semibold">Most failed criteria</h3><Table head={["Criterion", "Failed", "Rate"]}>{data.failed_criteria.map((r: any) => <tr key={r.criterion}><Td>{label(r.criterion)}</Td><Td>{r.count}</Td><Td>{fmtPct(r.rate)}</Td></tr>)}</Table></div>
                <div><h3 className="mb-2 text-sm font-semibold">Most breached policy sections</h3><Table head={["Policy section", "Claims"]}>{data.most_breached_policies.map((r: any) => <tr key={r.policy_section}><Td>{r.policy_section}</Td><Td>{r.count}</Td></tr>)}</Table>
                  <h3 className="mb-2 mt-4 text-sm font-semibold">Claim verdicts</h3><div className="flex flex-wrap gap-2">{Object.entries(data.claim_verdicts).map(([k, v]: any) => <Badge key={k}>{label(k)}: {v}</Badge>)}</div></div>
              </div>
            )}
            {tab === "review-disagreement" && (
              <>
                <div className="mb-4 flex flex-wrap gap-3 text-sm">
                  <Badge>{data.reviewed} reviewed</Badge><Badge tone="green">{data.approved} approved</Badge><Badge tone="amber">{data.corrected} corrected</Badge><Badge tone="red">{data.rejected} rejected</Badge>
                  <span>pass/fail agreement <b>{fmtPct(data.pass_fail_agreement)}</b></span><span>kappa <b>{data.cohens_kappa ?? "–"}</b></span><span>claims accepted <b>{fmtPct(data.claim_acceptance_rate)}</b></span>
                </div>
                <Table head={["Criterion", "Reviewed", "Override rate", "Avg gap (1–5)", "Direction"]}>
                  {data.criteria.map((c: any) => <tr key={c.key}><Td>{label(c.key)}</Td><Td>{c.reviewed}</Td><Td>{fmtPct(c.override_rate)}</Td><Td>{c.mean_abs_gap.toFixed(2)}</Td><Td>{c.mean_signed_gap > 0 ? <Badge tone="amber">AI too lenient</Badge> : c.mean_signed_gap < 0 ? <Badge tone="blue">AI too harsh</Badge> : "–"}</Td></tr>)}
                </Table>
              </>
            )}
            {tab === "costs" && (
              <div className="grid gap-6 md:grid-cols-2">
                <div><h3 className="mb-2 text-sm font-semibold">By model</h3><Table head={["Model", "Runs", "Tokens", "Cost", "Failed"]}>{data.by_model.map((r: any) => <tr key={r.model}><Td className="text-xs">{r.model}</Td><Td>{r.executions}</Td><Td>{fmtNum(r.tokens)}</Td><Td>{fmtUsd(r.cost_usd)}</Td><Td>{r.failed}</Td></tr>)}</Table></div>
                <div><h3 className="mb-2 text-sm font-semibold">By purpose</h3><Table head={["Purpose", "Runs", "Tokens in", "Tokens out", "Cost"]}>{Object.entries(data.summary.by_purpose).map(([k, v]: any) => <tr key={k}><Td>{k}</Td><Td>{v.executions}</Td><Td>{fmtNum(v.tokens_in)}</Td><Td>{fmtNum(v.tokens_out)}</Td><Td>{fmtUsd(v.cost_usd)}</Td></tr>)}</Table></div>
              </div>
            )}
            {tab === "model-performance" && (
              <Table head={["Config", "Status", "Evaluations", "Avg score", "Pass rate", "Latency", "Cost", "Human agreement", "Latest regression"]}>
                {data.map((r: any) => (
                  <tr key={r.config_id}><Td className="font-medium">{r.config}<div className="text-xs text-slate-400">{r.model}</div></Td><Td><Badge tone={r.status === "active" ? "green" : "slate"}>{r.status}</Badge></Td><Td>{r.production_evaluations}</Td><Td>{fmtScore(r.average_score)}</Td><Td>{fmtPct(r.pass_rate)}</Td><Td>{fmtMs(r.avg_latency_ms)}</Td><Td>{fmtUsd(r.avg_cost_usd)}</Td><Td>{fmtPct(r.human_agreement)}</Td>
                    <Td className="text-xs">{r.latest_regression ? <>{r.latest_regression.gate_passed ? <Badge tone="green">gate PASS</Badge> : <Badge tone="red">gate BLOCKED</Badge>} recall {fmtPct(r.latest_regression.violation_recall)}</> : "–"}</Td></tr>
                ))}
              </Table>
            )}
          </>
        )}
      </Card>
    </>
  );
}
