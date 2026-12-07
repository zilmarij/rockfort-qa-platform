import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Transcript } from "../components/Transcript";
import { Badge, Button, Card, Empty, ErrorBox, PageHeader, PassBadge, Select, Spinner, Table, Td } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, fmtScore } from "../lib/format";
import type { EvalConfig, EvaluationSummary, Job } from "../lib/types";

export default function ConversationDetail() {
  const { id } = useParams();
  const { can } = useAuth();
  const qc = useQueryClient();
  const [configId, setConfigId] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);
  const conv = useQuery({ queryKey: ["conversation", id], queryFn: () => api(`/conversations/${id}`) });
  const evals = useQuery({
    queryKey: ["evaluations", { conversation_id: id }],
    queryFn: () => api<{ items: EvaluationSummary[] }>("/evaluations", { query: { conversation_id: id } }),
  });
  const configs = useQuery({ queryKey: ["configs"], queryFn: () => api<EvalConfig[]>("/evaluation-configs"), enabled: can("eval:run") });
  const job = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => api<Job>(`/evaluation-jobs/${jobId}`),
    enabled: !!jobId && can("eval:view_all"),
    refetchInterval: (q) => (q.state.data && ["queued", "running"].includes(q.state.data.status) ? 1500 : false),
  });
  const run = useMutation({
    mutationFn: (force: boolean) => api("/evaluations", { method: "POST", body: { conversation_id: id, config_id: configId || undefined, force } }),
    onSuccess: (r: any) => {
      if (r.jobs[0]) setJobId(r.jobs[0].id);
      qc.invalidateQueries({ queryKey: ["evaluations"] });
    },
  });
  if (job.data?.status === "succeeded" && evals.data && !evals.data.items.find((e) => e.id === job.data?.evaluation_id))
    qc.invalidateQueries({ queryKey: ["evaluations"] });

  if (conv.isLoading) return <Spinner />;
  const c: any = conv.data;
  const skipped = (run.data as any)?.skipped?.[0]?.reason;
  return (
    <>
      <PageHeader
        title={c.subject ?? c.external_id}
        subtitle={<>{c.external_id} · <Badge>{c.channel}</Badge> · {c.customer_name} · agent {c.agent_name ?? c.agent_ref ?? "unassigned"} · {fmtDate(c.started_at)}</>}
      />
      <div className="grid gap-4 lg:grid-cols-5">
        <Card title="Transcript" className="lg:col-span-3">
          <Transcript messages={c.messages.map((m: any) => ({ id: `M${m.seq}`, role: m.speaker_role, name: m.speaker_name, timestamp: m.timestamp, text: m.text }))} />
        </Card>
        <div className="space-y-4 lg:col-span-2">
          {can("eval:run") && (
            <Card title="Evaluate">
              <div className="space-y-3">
                <Select value={configId} onChange={(e) => setConfigId(e.target.value)} className="w-full">
                  <option value="">Active config (default)</option>
                  {configs.data?.map((cf) => (
                    <option key={cf.id} value={cf.id}>{cf.name} · {cf.model}{cf.status === "active" ? " (active)" : ""}</option>
                  ))}
                </Select>
                <div className="flex gap-2">
                  <Button onClick={() => run.mutate(false)} loading={run.isPending}><Play className="h-4 w-4" /> Evaluate</Button>
                  <Button variant="secondary" onClick={() => run.mutate(true)}>Re-evaluate (force)</Button>
                </div>
                <ErrorBox error={run.error} />
                {skipped && <div className="text-sm text-amber-700">Skipped: {skipped}</div>}
                {job.data && (
                  <div className="text-sm">
                    Job <Badge tone={job.data.status === "succeeded" ? "green" : job.data.status === "failed" ? "red" : "blue"}>{job.data.status}</Badge>
                    {job.data.attempts > 1 && <span className="ml-2 text-slate-500">attempt {job.data.attempts}/{job.data.max_attempts}</span>}
                    {job.data.last_error && <div className="mt-1 text-xs text-rose-600">{job.data.last_error}</div>}
                    {job.data.evaluation_id && <Link to={`/evaluations/${job.data.evaluation_id}`} className="ml-2 text-brand-700 hover:underline">Open result →</Link>}
                  </div>
                )}
              </div>
            </Card>
          )}
          <Card title="Evaluations">
            {!evals.data?.items.length ? <Empty>Not evaluated yet.</Empty> : (
              <Table head={["Result", "Score", "Model", "Review", "When"]}>
                {evals.data.items.map((e) => (
                  <tr key={e.id}>
                    <Td><Link to={`/evaluations/${e.id}`}><PassBadge passed={e.passed} /></Link></Td>
                    <Td>{fmtScore(e.overall_score)}</Td>
                    <Td className="text-xs">{e.model}</Td>
                    <Td><Badge>{e.review_status}</Badge></Td>
                    <Td className="text-xs text-slate-500">{fmtDate(e.created_at)}</Td>
                  </tr>
                ))}
              </Table>
            )}
          </Card>
        </div>
      </div>
    </>
  );
}
