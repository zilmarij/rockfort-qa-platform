import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router-dom";
import { Badge, Card, ErrorBox, PageHeader, Spinner, Table, Td } from "../components/ui";
import { api } from "../lib/api";
import { fmtDate, fmtMs, fmtNum, fmtUsd } from "../lib/format";

export default function ExecutionDetail() {
  const { id } = useParams();
  const { data: x } = useQuery({ queryKey: ["execution", id], queryFn: () => api<any>(`/executions/${id}`) });
  if (!x) return <Spinner />;
  const total = Math.max(1, x.stages.reduce((s: number, st: any) => s + (st.duration_ms ?? 0), 0));
  return (
    <>
      <PageHeader title={`Execution ${x.id.slice(0, 8)}`} subtitle={`${x.provider} · ${x.model} · attempt ${x.attempt} · ${fmtDate(x.started_at)}`} actions={<Badge tone={x.status === "succeeded" ? "green" : "red"}>{x.status}</Badge>} />
      {x.error_message && <div className="mb-4"><ErrorBox error={`[${x.error_type}] ${x.error_message}`} /></div>}
      <div className="mb-4 grid grid-cols-2 gap-3 text-sm md:grid-cols-4">
        <Card><div className="text-xs text-slate-500">Latency</div><div className="text-lg font-semibold">{fmtMs(x.latency_ms)}</div></Card>
        <Card><div className="text-xs text-slate-500">Tokens</div><div className="text-lg font-semibold">{fmtNum(x.tokens_in)} in · {fmtNum(x.tokens_out)} out</div></Card>
        <Card><div className="text-xs text-slate-500">Estimated cost</div><div className="text-lg font-semibold">{fmtUsd(x.cost_usd)}</div></Card>
        <Card><div className="text-xs text-slate-500">Versions</div><div className="font-mono text-xs">prompt {x.prompt_version_id?.slice(0, 8)}<br />criteria {x.criteria_version_id?.slice(0, 8)}</div></Card>
      </div>
      <Card title="Stages" className="mb-4">
        <div className="space-y-2">
          {x.stages.map((s: any) => (
            <div key={s.name}>
              <div className="flex items-center gap-3 text-sm">
                <span className="w-20 font-medium">{s.name}</span>
                <div className="h-2 flex-1 rounded bg-slate-100"><div className={`h-2 rounded ${s.status === "error" ? "bg-rose-500" : "bg-brand-500"}`} style={{ width: `${Math.max(1, ((s.duration_ms ?? 0) / total) * 100)}%` }} /></div>
                <span className="w-16 text-right text-xs text-slate-500">{fmtMs(s.duration_ms)}</span>
              </div>
              {Object.keys(s.detail ?? {}).length > 0 && (
                <details className="ml-20 mt-1"><summary className="cursor-pointer text-xs text-slate-500">details</summary><pre className="mt-1 overflow-auto rounded bg-slate-50 p-2 text-[11px]">{JSON.stringify(s.detail, null, 2)}</pre></details>
              )}
            </div>
          ))}
        </div>
      </Card>
      <Card title="Model calls">
        <Table head={["Kind", "Model", "Tokens in", "Tokens out", "Latency", "Error"]}>
          {x.llm_calls.map((c: any, i: number) => (
            <tr key={i}><Td><Badge>{c.kind}</Badge></Td><Td className="text-xs">{c.model ?? x.model}</Td><Td>{fmtNum(c.tokens_in)}</Td><Td>{fmtNum(c.tokens_out)}</Td><Td>{fmtMs(c.latency_ms)}</Td><Td className="text-xs text-rose-600">{c.error}</Td></tr>
          ))}
        </Table>
      </Card>
    </>
  );
}
