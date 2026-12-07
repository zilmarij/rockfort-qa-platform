import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Rocket } from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { Badge, Button, Card, ErrorBox, PageHeader, PassBadge, Spinner, Stat, Table, Td } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, fmtMs, fmtPct, fmtUsd, label } from "../lib/format";
import type { EvalConfig } from "../lib/types";

export default function RunDetail() {
  const { id } = useParams();
  const { can } = useAuth();
  const qc = useQueryClient();
  const run = useQuery({ queryKey: ["run", id], queryFn: () => api<any>(`/regression-runs/${id}`), refetchInterval: (q) => (q.state.data?.status === "running" ? 2000 : false) });
  const configs = useQuery({ queryKey: ["configs"], queryFn: () => api<EvalConfig[]>("/evaluation-configs") });
  const promote = useMutation({ mutationFn: () => api(`/evaluation-configs/${run.data.config_id}/promote`, { method: "POST" }), onSuccess: () => qc.invalidateQueries({ queryKey: ["configs"] }) });
  const r = run.data;
  if (!r) return <Spinner />;
  const cfg = configs.data?.find((c) => c.id === r.config_id);
  const m = r.metrics;
  return (
    <>
      <PageHeader title={`Regression run · ${cfg?.name ?? ""}`} subtitle={<>{cfg?.model} · {fmtDate(r.created_at)} · <Link to="/regression" className="text-brand-700 hover:underline">all runs</Link></>}
        actions={r.status === "completed" && can("config:promote") && cfg?.status !== "active" && <Button onClick={() => promote.mutate()} loading={promote.isPending}><Rocket className="h-4 w-4" /> Promote this config</Button>} />
      {promote.error && <div className="mb-3"><ErrorBox error={promote.error} /></div>}
      {promote.isSuccess && <div className="mb-3 rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-700">Promoted. This config is now active for production evaluations.</div>}
      {r.status === "running" ? <Card><div className="text-sm">Running… {r.progress.succeeded ?? 0} of {r.total} done</div></Card> : (
        <>
          <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-5">
            <Stat label="Accuracy" value={fmtPct(m.accuracy)} />
            <Stat label="Violation recall" value={fmtPct(m.violation_recall)} tone={m.violation_recall != null && m.violation_recall < 0.9 ? "red" : undefined} />
            <Stat label="Violation precision" value={fmtPct(m.violation_precision)} />
            <Stat label="Score MAE" value={m.score_mae?.toFixed(2) ?? "–"} />
            <Stat label="Avg cost / latency" value={fmtUsd(m.avg_cost_usd)} hint={fmtMs(m.avg_latency_ms)} />
          </div>
          <Card title="Gate checks" className="mb-4" actions={r.gate.passed ? <Badge tone="green">PASS</Badge> : <Badge tone="red">BLOCKED</Badge>}>
            <Table head={["Metric", "Value", "Required", "Result"]}>
              {r.gate.checks.map((c: any) => (
                <tr key={c.metric}><Td>{label(c.metric)}</Td><Td>{c.value ?? "–"}</Td><Td>{c.op} {c.threshold}</Td><Td>{c.note ? <span className="text-xs text-slate-500">{c.note}</span> : c.passed ? "✅" : "❌"}</Td></tr>
              ))}
            </Table>
            {r.promotion?.attempted && <div className="mt-2 text-sm">Auto-promotion: {r.promotion.promoted ? "promoted" : `blocked (${JSON.stringify(r.promotion.reason?.reasons ?? r.promotion.reason)})`}</div>}
          </Card>
          <Card title={`Per-item results (${r.item_results.length})`}>
            <Table head={["Item", "Expected", "AI", "Match", "Findings", "Detail"]}>
              {r.item_results.map((it: any) => (
                <tr key={it.item_id} className={it.pass_match === false || it.ai_violation !== it.expected_violation ? "bg-rose-50/50" : ""}>
                  <Td className="max-w-xs">{it.label ?? it.external_id}</Td>
                  <Td><PassBadge passed={it.expected_passed} />{it.expected_violation && <Badge tone="red" className="ml-1">violation</Badge>}</Td>
                  <Td>{it.status === "ok" ? <><PassBadge passed={it.ai_passed} />{it.ai_violation && <Badge tone="red" className="ml-1">violation</Badge>}</> : <Badge tone="red">error</Badge>}</Td>
                  <Td>{it.pass_match === null ? "–" : it.pass_match && it.ai_violation === it.expected_violation ? "✅" : "❌"}</Td>
                  <Td className="text-xs">{it.findings?.map((f: any, i: number) => <div key={i}>{f.matched ? "✅" : "❌"} {f.claim_contains ?? f.message_id} → {label(f.verdict)}</div>)}</Td>
                  <Td>{it.evaluation_id && <Link to={`/evaluations/${it.evaluation_id}`} className="text-xs text-brand-700 hover:underline">open →</Link>}</Td>
                </tr>
              ))}
            </Table>
          </Card>
        </>
      )}
    </>
  );
}
