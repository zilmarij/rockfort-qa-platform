import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FlaskConical, Plus, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Badge, Button, Card, Empty, ErrorBox, Field, Input, Modal, PageHeader, PassBadge, Select, Spinner, Table, Tabs, Td, Textarea } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { VERDICTS, fmtDate, fmtPct, fmtUsd, label } from "../lib/format";
import type { Conversation, EvalConfig } from "../lib/types";

const fmtMetric = (k: string, v: any) => (v == null ? "–" : k.includes("cost") ? fmtUsd(v) : k.includes("latency") ? `${Math.round(v)} ms` : k === "score_mae" ? v.toFixed(2) : fmtPct(v));

function Runs({ datasets, configs }: { datasets: any[]; configs: EvalConfig[] }) {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ dataset_id: "", config_id: "", auto_promote: false });
  const runs = useQuery({ queryKey: ["runs"], queryFn: () => api<any[]>("/regression-runs"), refetchInterval: (q) => (q.state.data?.some((r: any) => r.status === "running") ? 2000 : false) });
  const start = useMutation({ mutationFn: () => api("/regression-runs", { method: "POST", body: f }), onSuccess: () => { setOpen(false); qc.invalidateQueries({ queryKey: ["runs"] }); } });
  const cfgName = (id: string) => configs.find((c) => c.id === id)?.name ?? id.slice(0, 8);
  const dsName = (id: string) => datasets.find((d) => d.id === id)?.name ?? id.slice(0, 8);
  return (
    <Card title="Regression runs" actions={can("regression:run") && <Button size="sm" onClick={() => setOpen(true)}><FlaskConical className="h-4 w-4" /> Run regression</Button>}>
      {runs.isLoading ? <Spinner /> : !runs.data?.length ? <Empty>No runs yet.</Empty> : (
        <Table head={["Config", "Dataset", "Status", "Accuracy", "Violation recall", "Score MAE", "Avg cost", "Gate", "Started"]}>
          {runs.data.map((r) => (
            <tr key={r.id} className="hover:bg-slate-50">
              <Td><Link className="font-medium text-brand-700 hover:underline" to={`/regression/runs/${r.id}`}>{cfgName(r.config_id)}</Link></Td>
              <Td className="text-xs">{dsName(r.dataset_id)}</Td>
              <Td>{r.status === "running" ? <Badge tone="blue">running {Object.values(r.progress ?? {}).length ? `· ${r.progress.succeeded ?? 0}/${r.total}` : ""}</Badge> : <Badge>completed</Badge>}</Td>
              <Td>{fmtMetric("accuracy", r.metrics.accuracy)}</Td>
              <Td>{fmtMetric("violation_recall", r.metrics.violation_recall)}</Td>
              <Td>{fmtMetric("score_mae", r.metrics.score_mae)}</Td>
              <Td>{fmtMetric("avg_cost_usd", r.metrics.avg_cost_usd)}</Td>
              <Td>{r.status === "completed" ? (r.gate.passed ? <Badge tone="green">PASS</Badge> : <Badge tone="red">BLOCKED</Badge>) : "–"}</Td>
              <Td className="text-xs text-slate-500">{fmtDate(r.created_at)}</Td>
            </tr>
          ))}
        </Table>
      )}
      <Modal open={open} onClose={() => setOpen(false)} title="Run regression">
        <div className="space-y-3">
          <Field label="Reference dataset"><Select className="w-full" value={f.dataset_id} onChange={(e) => setF({ ...f, dataset_id: e.target.value })}><option value="">Choose…</option>{datasets.map((d) => <option key={d.id} value={d.id}>{d.name} ({d.item_count}){d.is_gate ? " · gate" : ""}</option>)}</Select></Field>
          <Field label="Config"><Select className="w-full" value={f.config_id} onChange={(e) => setF({ ...f, config_id: e.target.value })}><option value="">Choose…</option>{configs.map((c) => <option key={c.id} value={c.id}>{c.name} · {c.model} ({c.status})</option>)}</Select></Field>
          {can("config:promote") && <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={f.auto_promote} onChange={(e) => setF({ ...f, auto_promote: e.target.checked })} /> Promote automatically if every threshold passes</label>}
          <ErrorBox error={start.error} />
          <div className="flex justify-end"><Button disabled={!f.dataset_id || !f.config_id} loading={start.isPending} onClick={() => start.mutate()}>Start</Button></div>
        </div>
      </Modal>
    </Card>
  );
}

function Compare({ configs }: { configs: EvalConfig[] }) {
  const runs = useQuery({ queryKey: ["runs"], queryFn: () => api<any[]>("/regression-runs") });
  const done = (runs.data ?? []).filter((r) => r.status === "completed");
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const cmp = useQuery({ queryKey: ["compare", a, b], queryFn: () => api<any>("/regression-runs/compare", { query: { a, b } }), enabled: !!a && !!b && a !== b });
  const name = (r: any) => `${configs.find((c) => c.id === r.config_id)?.name ?? "?"} · ${fmtDate(r.created_at)}`;
  const c = cmp.data;
  return (
    <Card title="Compare two runs">
      <div className="mb-4 grid gap-3 md:grid-cols-2">
        <Field label="A (current)"><Select className="w-full" value={a} onChange={(e) => setA(e.target.value)}><option value="">Choose…</option>{done.map((r) => <option key={r.id} value={r.id}>{name(r)}</option>)}</Select></Field>
        <Field label="B (candidate)"><Select className="w-full" value={b} onChange={(e) => setB(e.target.value)}><option value="">Choose…</option>{done.map((r) => <option key={r.id} value={r.id}>{name(r)}</option>)}</Select></Field>
      </div>
      {cmp.isLoading && <Spinner />}
      <ErrorBox error={cmp.error} />
      {c && (
        <>
          <Table head={["Metric", "A", "B", "Change"]}>
            {Object.entries(c.metrics).map(([k, v]: any) => (
              <tr key={k}>
                <Td>{label(k)}</Td><Td>{fmtMetric(k, v.a)}</Td><Td>{fmtMetric(k, v.b)}</Td>
                <Td className={v.delta == null || v.delta === 0 ? "" : (["score_mae", "failure_rate", "avg_cost_usd", "avg_latency_ms", "total_cost_usd"].includes(k) ? v.delta < 0 : v.delta > 0) ? "text-emerald-600" : "text-rose-600"}>{v.delta == null ? "–" : (v.delta > 0 ? "+" : "") + (k.includes("cost") ? fmtUsd(v.delta) : k.includes("latency") ? `${Math.round(v.delta)} ms` : v.delta.toFixed(3))}</Td>
              </tr>
            ))}
          </Table>
          <div className="mt-3 flex gap-3 text-sm">
            <span>Gate A: {c.a.gate_passed ? <Badge tone="green">PASS</Badge> : <Badge tone="red">BLOCKED</Badge>}</span>
            <span>Gate B: {c.b.gate_passed ? <Badge tone="green">PASS</Badge> : <Badge tone="red">BLOCKED</Badge>}</span>
            {c.cost_change != null && <span>Cost per evaluation: <b>{c.cost_change > 0 ? "+" : ""}{Math.round(c.cost_change * 100)}%</b></span>}
          </div>
          <h3 className="mb-2 mt-5 text-sm font-semibold">Conversations whose outcome flipped ({c.changed_items.length})</h3>
          {!c.changed_items.length ? <Empty>No differences.</Empty> : (
            <Table head={["Conversation", "Scenario", "Expected", "A", "B"]}>
              {c.changed_items.map((x: any) => (
                <tr key={x.external_id}>
                  <Td className="font-mono text-xs">{x.external_id}</Td><Td>{x.label}</Td>
                  <Td><PassBadge passed={x.expected_passed} />{x.expected_violation && <Badge tone="red" className="ml-1">violation</Badge>}</Td>
                  <Td><PassBadge passed={x.a.passed} /> {x.a.correct === true ? "✅" : x.a.correct === false ? "❌" : ""}</Td>
                  <Td><PassBadge passed={x.b.passed} /> {x.b.correct === true ? "✅" : x.b.correct === false ? "❌" : ""}</Td>
                </tr>
              ))}
            </Table>
          )}
        </>
      )}
    </Card>
  );
}

function AddItem({ dataset, open, onClose }: { dataset: any; open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const convs = useQuery({ queryKey: ["conversations", "all"], queryFn: () => api<{ items: Conversation[] }>("/conversations", { query: { limit: 100 } }), enabled: open });
  const [f, setF] = useState({ conversation_id: "", label: "", expected_passed: "", expected_violation: "", scores: "", verdict: "", claim_contains: "", evidence: "", notes: "" });
  const set = (k: string, v: string) => setF({ ...f, [k]: v });
  const m = useMutation({
    mutationFn: () => api(`/datasets/${dataset.id}/items`, { method: "POST", body: {
      conversation_id: f.conversation_id, label: f.label || null,
      expected_passed: f.expected_passed === "" ? null : f.expected_passed === "true",
      expected_violation: f.expected_violation === "" ? null : f.expected_violation === "true",
      expected_scores: Object.fromEntries(f.scores.split(",").map((p) => p.split("=").map((x) => x.trim())).filter((p) => p[0] && p[1]).map(([k, v]) => [k, Number(v)])),
      expected_findings: f.verdict ? [{ verdict: f.verdict, claim_contains: f.claim_contains || null }] : [],
      expected_evidence: f.evidence ? f.evidence.split(",").map((x) => x.trim()) : [], notes: f.notes || null } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["dataset", dataset.id] }); qc.invalidateQueries({ queryKey: ["datasets"] }); onClose(); },
  });
  return (
    <Modal open={open} onClose={onClose} title={`Add item to ${dataset?.name}`}>
      <div className="grid grid-cols-2 gap-3">
        <div className="col-span-2"><Field label="Conversation"><Select className="w-full" value={f.conversation_id} onChange={(e) => set("conversation_id", e.target.value)}><option value="">Choose…</option>{convs.data?.items.map((c) => <option key={c.id} value={c.id}>{c.external_id} · {c.subject}</option>)}</Select></Field></div>
        <div className="col-span-2"><Field label="Label"><Input value={f.label} onChange={(e) => set("label", e.target.value)} /></Field></div>
        <Field label="Expected result"><Select className="w-full" value={f.expected_passed} onChange={(e) => set("expected_passed", e.target.value)}><option value="">not checked</option><option value="true">PASS</option><option value="false">FAIL</option></Select></Field>
        <Field label="Violates policy?"><Select className="w-full" value={f.expected_violation} onChange={(e) => set("expected_violation", e.target.value)}><option value="">derive from findings</option><option value="true">yes</option><option value="false">no</option></Select></Field>
        <div className="col-span-2"><Field label="Expected scores" hint="e.g. policy_compliance=1, identity_verification=5"><Input value={f.scores} onChange={(e) => set("scores", e.target.value)} /></Field></div>
        <Field label="Expected finding verdict"><Select className="w-full" value={f.verdict} onChange={(e) => set("verdict", e.target.value)}><option value="">none</option>{VERDICTS.map((v) => <option key={v} value={v}>{label(v)}</option>)}</Select></Field>
        <Field label="…for a claim containing"><Input value={f.claim_contains} onChange={(e) => set("claim_contains", e.target.value)} /></Field>
        <div className="col-span-2"><Field label="Sections that should be cited" hint="comma separated"><Input value={f.evidence} onChange={(e) => set("evidence", e.target.value)} /></Field></div>
        <div className="col-span-2"><Field label="Notes"><Textarea rows={2} className="font-sans" value={f.notes} onChange={(e) => set("notes", e.target.value)} /></Field></div>
      </div>
      <div className="mt-3"><ErrorBox error={m.error} /></div>
      <div className="mt-3 flex justify-end"><Button disabled={!f.conversation_id} loading={m.isPending} onClick={() => m.mutate()}>Add item</Button></div>
    </Modal>
  );
}

function Datasets({ datasets }: { datasets: any[] }) {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [sel, setSel] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [newName, setNewName] = useState("");
  const [thresholds, setThresholds] = useState<Record<string, number> | null>(null);
  const ds = useQuery({ queryKey: ["dataset", sel], queryFn: () => api<any>(`/datasets/${sel}`), enabled: !!sel });
  const create = useMutation({ mutationFn: () => api("/datasets", { method: "POST", body: { name: newName } }), onSuccess: () => { setNewName(""); qc.invalidateQueries({ queryKey: ["datasets"] }); } });
  const patch = useMutation({ mutationFn: (body: any) => api(`/datasets/${sel}`, { method: "PATCH", body }), onSuccess: () => { setThresholds(null); qc.invalidateQueries({ queryKey: ["datasets"] }); qc.invalidateQueries({ queryKey: ["dataset", sel] }); } });
  const del = useMutation({ mutationFn: (itemId: string) => api(`/datasets/${sel}/items/${itemId}`, { method: "DELETE" }), onSuccess: () => qc.invalidateQueries({ queryKey: ["dataset", sel] }) });
  const d = ds.data;
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <Card title="Reference datasets">
        <div className="space-y-1">
          {datasets.map((x) => (
            <button key={x.id} onClick={() => setSel(x.id)} className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm ${sel === x.id ? "bg-brand-50 text-brand-700" : "hover:bg-slate-50"}`}>
              <span>{x.name}</span>
              <span className="flex items-center gap-1">{x.is_gate && <Badge tone="brand"><ShieldCheck className="h-3 w-3" /> gate</Badge>}<Badge>{x.item_count}</Badge></span>
            </button>
          ))}
        </div>
        {can("dataset:manage") && (
          <div className="mt-3 flex gap-2"><Input placeholder="New dataset name" value={newName} onChange={(e) => setNewName(e.target.value)} /><Button size="sm" disabled={!newName} onClick={() => create.mutate()}><Plus className="h-4 w-4" /></Button></div>
        )}
      </Card>
      <div className="lg:col-span-2">
        {!sel ? <Empty>Select a dataset.</Empty> : !d ? <Spinner /> : (
          <Card title={d.name} actions={<>
            {can("config:promote") && !d.is_gate && <Button size="sm" variant="secondary" onClick={() => patch.mutate({ is_gate: true })}>Make gate dataset</Button>}
            {can("dataset:manage") && <Button size="sm" onClick={() => setAdding(true)}><Plus className="h-4 w-4" /> Add item</Button>}
          </>}>
            <p className="mb-3 text-sm text-slate-500">{d.description}</p>
            <div className="mb-4 rounded-lg bg-slate-50 p-3">
              <div className="mb-2 flex items-center justify-between text-xs font-semibold uppercase text-slate-500">Promotion thresholds {d.is_gate && <Badge tone="brand">enforced: gate dataset</Badge>}</div>
              <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
                {Object.entries(thresholds ?? d.thresholds).map(([k, v]: any) => (
                  <div key={k}>
                    <div className="text-[11px] text-slate-500">{label(k)}</div>
                    {thresholds ? <Input className="py-1" type="number" step="0.01" value={v} onChange={(e) => setThresholds({ ...thresholds, [k]: Number(e.target.value) })} /> : <div className="text-sm font-medium">{v}</div>}
                  </div>
                ))}
              </div>
              {can("config:promote") && (
                <div className="mt-2 flex gap-2">
                  {thresholds ? <><Button size="sm" onClick={() => patch.mutate({ thresholds })}>Save thresholds</Button><Button size="sm" variant="ghost" onClick={() => setThresholds(null)}>Cancel</Button></> : <Button size="sm" variant="secondary" onClick={() => setThresholds(d.thresholds)}>Edit thresholds</Button>}
                </div>
              )}
              <ErrorBox error={patch.error} />
            </div>
            <Table head={["Item", "Expected", "Findings", "Scores", "Source", ""]}>
              {d.items.map((it: any) => (
                <tr key={it.id}>
                  <Td className="max-w-xs">{it.label ?? it.conversation_id.slice(0, 8)}{it.notes && <div className="text-xs text-slate-400">{it.notes}</div>}</Td>
                  <Td><PassBadge passed={it.expected_passed} />{it.expected_violation && <Badge tone="red" className="ml-1">violation</Badge>}</Td>
                  <Td className="text-xs">{it.expected_findings.map((f: any, i: number) => <div key={i}>{f.claim_contains ? `“${f.claim_contains}” → ` : ""}{label(f.verdict)}</div>)}</Td>
                  <Td className="text-xs">{Object.entries(it.expected_scores).map(([k, v]: any) => <div key={k}>{k}={v}</div>)}</Td>
                  <Td><Badge>{it.source}</Badge></Td>
                  <Td>{can("dataset:manage") && <button className="text-xs text-rose-600 hover:underline" onClick={() => del.mutate(it.id)}>remove</button>}</Td>
                </tr>
              ))}
            </Table>
            <AddItem dataset={d} open={adding} onClose={() => setAdding(false)} />
          </Card>
        )}
      </div>
    </div>
  );
}

export default function Regression() {
  const [tab, setTab] = useState<"runs" | "compare" | "datasets">("runs");
  const datasets = useQuery({ queryKey: ["datasets"], queryFn: () => api<any[]>("/datasets") });
  const configs = useQuery({ queryKey: ["configs"], queryFn: () => api<EvalConfig[]>("/evaluation-configs") });
  return (
    <>
      <PageHeader title="Regression testing & promotion gate" subtitle="A config becomes active only if it meets the gate dataset's thresholds" />
      <Tabs value={tab} onChange={setTab} tabs={[{ value: "runs", label: "Runs" }, { value: "compare", label: "Compare runs" }, { value: "datasets", label: "Reference datasets" }]} />
      {tab === "runs" && <Runs datasets={datasets.data ?? []} configs={configs.data ?? []} />}
      {tab === "compare" && <Compare configs={configs.data ?? []} />}
      {tab === "datasets" && <Datasets datasets={datasets.data ?? []} />}
    </>
  );
}
