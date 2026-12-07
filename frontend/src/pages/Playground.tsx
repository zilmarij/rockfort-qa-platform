import { useMutation, useQuery } from "@tanstack/react-query";
import { GitCompare } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Badge, Button, Card, Empty, ErrorBox, Field, PageHeader, PassBadge, Select, Spinner, Td, cx } from "../components/ui";
import { api } from "../lib/api";
import { VERDICT_STYLE, fmtMs, fmtNum, fmtScore, fmtUsd, label } from "../lib/format";
import type { Conversation, EvalConfig } from "../lib/types";

export default function Playground() {
  const [conversation, setConversation] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [runId, setRunId] = useState<string | null>(null);
  const convs = useQuery({ queryKey: ["conversations", "all"], queryFn: () => api<{ items: Conversation[] }>("/conversations", { query: { limit: 100 } }) });
  const configs = useQuery({ queryKey: ["configs"], queryFn: () => api<EvalConfig[]>("/evaluation-configs") });
  const start = useMutation({
    mutationFn: () => api("/playground/runs", { method: "POST", body: { conversation_id: conversation, config_ids: picked } }),
    onSuccess: (r: any) => setRunId(r.id),
  });
  const run = useQuery({
    queryKey: ["playground", runId],
    queryFn: () => api<any>(`/playground/runs/${runId}`),
    enabled: !!runId,
    refetchInterval: (q) => (q.state.data && !q.state.data.done ? 1500 : false),
  });
  const toggle = (id: string) => setPicked(picked.includes(id) ? picked.filter((x) => x !== id) : picked.length < 4 ? [...picked, id] : picked);
  const r = run.data;
  const keys: string[] = r ? Array.from(new Set(r.results.flatMap((x: any) => Object.keys(x.scores ?? {})))) : [];
  const diff = new Set((r?.criteria_differences ?? []).map((d: any) => d.criterion));

  return (
    <>
      <PageHeader title="Model comparison playground" subtitle="Same conversation, different models or prompt versions, side by side. Never counted in dashboards." />
      <Card>
        <div className="grid gap-4 md:grid-cols-3">
          <Field label="Conversation">
            <Select className="w-full" value={conversation} onChange={(e) => setConversation(e.target.value)}>
              <option value="">Choose…</option>
              {convs.data?.items.map((c) => <option key={c.id} value={c.id}>{c.external_id} · {c.subject}</option>)}
            </Select>
          </Field>
          <div className="md:col-span-2">
            <div className="mb-1 text-xs font-medium text-slate-600">Configs to compare (2–4)</div>
            <div className="flex flex-wrap gap-2">
              {configs.data?.map((c) => (
                <button key={c.id} onClick={() => toggle(c.id)} className={cx("rounded-lg px-2.5 py-1.5 text-xs ring-1", picked.includes(c.id) ? "bg-brand-600 text-white ring-brand-600" : "ring-slate-300 hover:bg-slate-50")}>
                  {c.name} <span className="opacity-70">· {c.model}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
        <div className="mt-4 flex items-center gap-3">
          <Button disabled={!conversation || picked.length < 2} loading={start.isPending} onClick={() => start.mutate()}><GitCompare className="h-4 w-4" /> Compare</Button>
          <ErrorBox error={start.error} />
        </div>
      </Card>

      {runId && (
        <Card title="Results" className="mt-4" actions={r && !r.done && <Badge tone="blue">running…</Badge>}>
          {!r ? <Spinner /> : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-slate-200 text-left text-xs text-slate-500">
                    <th className="px-3 py-2"></th>
                    {r.results.map((x: any) => <th key={x.config_id} className="px-3 py-2 font-semibold text-slate-800">{x.config_name}<div className="font-normal text-slate-500">{x.model_used ?? x.model}</div></th>)}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  <tr><Td className="text-slate-500">Status</Td>{r.results.map((x: any) => <Td key={x.config_id}><Badge tone={x.job_status === "succeeded" ? "green" : x.job_status === "failed" ? "red" : "blue"}>{x.job_status}</Badge>{x.error && <div className="mt-1 text-xs text-rose-600">{x.error}</div>}</Td>)}</tr>
                  <tr><Td className="text-slate-500">Result</Td>{r.results.map((x: any) => <Td key={x.config_id}>{x.passed !== undefined && <><PassBadge passed={x.passed} /> <span className="ml-1 font-semibold">{fmtScore(x.overall_score)}</span></>}</Td>)}</tr>
                  {keys.map((k) => (
                    <tr key={k} className={diff.has(k) ? "bg-amber-50/60" : ""}>
                      <Td className="text-slate-500">{label(k)}{diff.has(k) && <span className="ml-1 text-xs text-amber-700">differs</span>}</Td>
                      {r.results.map((x: any) => <Td key={x.config_id}>{x.scores?.[k] ?? "–"}/5</Td>)}
                    </tr>
                  ))}
                  <tr><Td className="text-slate-500">Claim verdicts</Td>{r.results.map((x: any) => <Td key={x.config_id}><div className="flex flex-wrap gap-1">{Object.entries(x.verdict_counts ?? {}).map(([v, n]: any) => <span key={v} className={cx("rounded px-1.5 py-0.5 text-xs ring-1", VERDICT_STYLE[v])}>{label(v)} {n}</span>)}</div></Td>)}</tr>
                  <tr><Td className="text-slate-500">Latency</Td>{r.results.map((x: any) => <Td key={x.config_id}>{fmtMs(x.latency_ms)}</Td>)}</tr>
                  <tr><Td className="text-slate-500">Tokens</Td>{r.results.map((x: any) => <Td key={x.config_id}>{fmtNum((x.tokens_in ?? 0) + (x.tokens_out ?? 0))}</Td>)}</tr>
                  <tr><Td className="text-slate-500">Est. cost</Td>{r.results.map((x: any) => <Td key={x.config_id}>{fmtUsd(x.cost_usd)}</Td>)}</tr>
                  <tr><Td className="text-slate-500">Detail</Td>{r.results.map((x: any) => <Td key={x.config_id}>{x.evaluation_id && <Link className="text-brand-700 hover:underline" to={`/evaluations/${x.evaluation_id}`}>open →</Link>}</Td>)}</tr>
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
      {!runId && <Empty>Pick a conversation and at least two configs.</Empty>}
    </>
  );
}
