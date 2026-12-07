import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, FileText, ShieldAlert } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Transcript } from "../components/Transcript";
import { Badge, Button, Card, ErrorBox, Field, Input, Modal, PageHeader, PassBadge, Select, Spinner, Tabs, Textarea, cx } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { VERDICTS, VERDICT_STYLE, fmtDate, fmtMs, fmtNum, fmtScore, fmtUsd, label } from "../lib/format";
import type { Claim, CriterionResult, EvaluationDetail as Ev, Evidence } from "../lib/types";

function Verdict({ v }: { v: string }) {
  return <span className={cx("rounded-md px-1.5 py-0.5 text-xs font-medium ring-1 ring-inset", VERDICT_STYLE[v] ?? VERDICT_STYLE.unsupported)}>{label(v)}</span>;
}

function Chips({ ids, onEvidence, onMessage }: { ids: string[]; onEvidence: (id: string) => void; onMessage: (id: string) => void }) {
  return (
    <span className="inline-flex flex-wrap gap-1">
      {ids.map((id) => (
        <button
          key={id}
          onClick={() => (id.startsWith("C") ? onEvidence(id) : onMessage(id))}
          className={cx("rounded px-1 font-mono text-[11px]", id.startsWith("C") ? "bg-sky-100 text-sky-800 hover:bg-sky-200" : "bg-slate-200 text-slate-700 hover:bg-slate-300")}
          title={id.startsWith("C") ? "Show the cited policy text" : "Jump to message"}
        >
          {id}
        </button>
      ))}
    </span>
  );
}

function ScoreDots({ score }: { score: number }) {
  return (
    <span className="inline-flex gap-0.5">
      {[1, 2, 3, 4, 5].map((i) => <span key={i} className={cx("h-2 w-2 rounded-full", i <= score ? (score >= 4 ? "bg-emerald-500" : score === 3 ? "bg-amber-400" : "bg-rose-500") : "bg-slate-200")} />)}
    </span>
  );
}

// ------------------------------------------------------------------ review form

function ReviewForm({ ev, onDone }: { ev: Ev; onDone: () => void }) {
  const [decision, setDecision] = useState<"approved" | "corrected" | "rejected">("approved");
  const [overrides, setOverrides] = useState<Record<string, { score: number; reason: string }>>({});
  const [claims, setClaims] = useState<Record<number, { decision: "accept" | "reject"; corrected_verdict: string; note: string }>>({});
  const [feedback, setFeedback] = useState("");
  const m = useMutation({
    mutationFn: () =>
      api(`/evaluations/${ev.id}/review`, {
        method: "POST",
        body: {
          decision,
          criterion_overrides: decision === "rejected" ? [] : Object.entries(overrides).map(([key, o]) => ({ key, ...o })),
          claim_decisions:
            decision === "rejected" ? [] : Object.entries(claims).map(([index, c]) => ({ index: Number(index), decision: c.decision, corrected_verdict: c.decision === "reject" ? c.corrected_verdict || null : null, note: c.note || null })),
          feedback: feedback || null,
        },
      }),
    onSuccess: onDone,
  });
  const changed = Object.keys(overrides).length > 0 || Object.values(claims).some((c) => c.decision === "reject");
  return (
    <div className="space-y-4">
      <div className="flex gap-2">
        {(["approved", "corrected", "rejected"] as const).map((d) => (
          <button key={d} onClick={() => setDecision(d)} className={cx("rounded-lg px-3 py-1.5 text-sm ring-1", decision === d ? "bg-brand-600 text-white ring-brand-600" : "ring-slate-300 hover:bg-slate-50")}>
            {label(d)}
          </button>
        ))}
      </div>
      <p className="text-xs text-slate-500">
        {decision === "approved" && "The AI was right. No changes."}
        {decision === "corrected" && "Change scores (reason required) and/or reject claim verdicts. The AI result is kept; the human result is recalculated with the same scoring rules."}
        {decision === "rejected" && "The evaluation is unusable (e.g. wrong or incomplete transcript). Explain why below."}
      </p>
      {decision === "corrected" && (
        <>
          <div>
            <div className="mb-2 text-xs font-semibold uppercase text-slate-500">Criterion scores</div>
            <div className="space-y-2">
              {ev.criterion_results.map((c) => {
                const o = overrides[c.key];
                return (
                  <div key={c.key} className="grid grid-cols-12 items-center gap-2 text-sm">
                    <div className="col-span-4">{c.name}</div>
                    <div className="col-span-2 text-xs text-slate-500">AI: {c.score}/5</div>
                    <Select className="col-span-2 py-1" value={o?.score ?? ""} onChange={(e) => {
                      const v = e.target.value;
                      const next = { ...overrides };
                      if (!v || Number(v) === c.score) delete next[c.key];
                      else next[c.key] = { score: Number(v), reason: o?.reason ?? "" };
                      setOverrides(next);
                    }}>
                      <option value="">keep</option>
                      {[1, 2, 3, 4, 5].map((s) => <option key={s} value={s}>{s}</option>)}
                    </Select>
                    {o && <Input className="col-span-4 py-1" placeholder="Reason (required)" value={o.reason} onChange={(e) => setOverrides({ ...overrides, [c.key]: { ...o, reason: e.target.value } })} />}
                  </div>
                );
              })}
            </div>
          </div>
          {ev.claims.length > 0 && (
            <div>
              <div className="mb-2 text-xs font-semibold uppercase text-slate-500">Claim verdicts</div>
              <div className="space-y-2">
                {ev.claims.map((cl, i) => {
                  const d = claims[i];
                  return (
                    <div key={i} className="rounded-lg bg-slate-50 p-2 text-sm">
                      <div className="flex items-start justify-between gap-2">
                        <span className="flex-1">“{cl.claim}”</span>
                        <Verdict v={cl.verdict} />
                        <Select className="py-1 text-xs" value={d?.decision ?? "accept"} onChange={(e) => setClaims({ ...claims, [i]: { decision: e.target.value as any, corrected_verdict: d?.corrected_verdict ?? "", note: d?.note ?? "" } })}>
                          <option value="accept">accept</option>
                          <option value="reject">reject</option>
                        </Select>
                      </div>
                      {d?.decision === "reject" && (
                        <div className="mt-2 flex gap-2">
                          <Select className="py-1 text-xs" value={d.corrected_verdict} onChange={(e) => setClaims({ ...claims, [i]: { ...d, corrected_verdict: e.target.value } })}>
                            <option value="">correct verdict…</option>
                            {VERDICTS.map((v) => <option key={v} value={v}>{label(v)}</option>)}
                          </Select>
                          <Input className="py-1 text-xs" placeholder="Note" value={d.note} onChange={(e) => setClaims({ ...claims, [i]: { ...d, note: e.target.value } })} />
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </>
      )}
      <Field label={decision === "rejected" ? "Why is it unusable? (required)" : "Feedback (optional)"}>
        <Textarea rows={2} className="font-sans" value={feedback} onChange={(e) => setFeedback(e.target.value)} />
      </Field>
      <ErrorBox error={m.error} />
      <div className="flex justify-end">
        <Button onClick={() => m.mutate()} loading={m.isPending} disabled={decision === "corrected" && !changed}>
          Submit review
        </Button>
      </div>
    </div>
  );
}

function AddToDataset({ evId }: { evId: string }) {
  const [open, setOpen] = useState(false);
  const [ds, setDs] = useState("");
  const [lbl, setLbl] = useState("");
  const datasets = useQuery({ queryKey: ["datasets"], queryFn: () => api<any[]>("/datasets"), enabled: open });
  const m = useMutation({ mutationFn: () => api(`/datasets/${ds}/items/from-review`, { method: "POST", body: { evaluation_id: evId, label: lbl || null } }) });
  return (
    <>
      <Button variant="secondary" size="sm" onClick={() => setOpen(true)}>Add to reference dataset</Button>
      <Modal open={open} onClose={() => { setOpen(false); m.reset(); }} title="Add to reference dataset">
        <div className="space-y-3">
          <p className="text-sm text-slate-500">The human-reviewed scores and verdicts become the expected answers for regression testing.</p>
          <Select value={ds} onChange={(e) => setDs(e.target.value)} className="w-full">
            <option value="">Choose dataset…</option>
            {datasets.data?.map((d) => <option key={d.id} value={d.id}>{d.name}{d.is_gate ? " (gate)" : ""}</option>)}
          </Select>
          <Input placeholder="Label (optional)" value={lbl} onChange={(e) => setLbl(e.target.value)} />
          <ErrorBox error={m.error} />
          {m.isSuccess && <div className="text-sm text-emerald-700">Added.</div>}
          <div className="flex justify-end"><Button disabled={!ds} loading={m.isPending} onClick={() => m.mutate()}>Add</Button></div>
        </div>
      </Modal>
    </>
  );
}

// ------------------------------------------------------------------ page

export default function EvaluationDetail() {
  const { id } = useParams();
  const { can } = useAuth();
  const qc = useQueryClient();
  const [evidence, setEvidence] = useState<Evidence | null>(null);
  const [highlight, setHighlight] = useState<string[]>([]);
  const [tab, setTab] = useState<"ai" | "human">("ai");
  const [reviewing, setReviewing] = useState(false);
  const { data: ev, isLoading } = useQuery({ queryKey: ["evaluation", id], queryFn: () => api<Ev>(`/evaluations/${id}`) });
  if (isLoading || !ev) return <Spinner />;

  const showEvidence = (cid: string) => setEvidence(ev.evidence.find((e) => e.id === cid) ?? null);
  const goto = (mid: string) => {
    setHighlight([mid]);
    document.getElementById(`msg-${mid}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
  };
  const rev = ev.current_review;
  const human = tab === "human" && rev && rev.decision !== "rejected";
  const criteria: CriterionResult[] = human ? rev!.human_criterion_results : ev.criterion_results;
  const claims: Claim[] = human ? rev!.human_claims : ev.claims;
  const overall = human ? rev!.human_overall_score : ev.overall_score;
  const passed = human ? rev!.human_passed : ev.passed;
  const mandatoryFailed = human ? rev!.human_mandatory_failed : ev.mandatory_failed;
  const injected = ev.injection_flags.map((f) => f.message_id);

  return (
    <>
      <PageHeader
        title="Evaluation"
        subtitle={
          <>
            <Link to={`/conversations/${ev.conversation_id}`} className="text-brand-700 hover:underline">Conversation</Link> · {ev.model} · {label(ev.purpose)} · {fmtDate(ev.created_at)}
          </>
        }
        actions={
          <>
            {ev.execution_id && can("observability:read") && <Link to={`/executions/${ev.execution_id}`}><Button variant="secondary" size="sm">Execution trace</Button></Link>}
            {rev && rev.decision !== "rejected" && can("dataset:manage") && <AddToDataset evId={ev.id} />}
            {can("review:write") && ev.purpose === "production" && <Button size="sm" onClick={() => setReviewing(true)}>{rev ? "Review again" : "Review"}</Button>}
          </>
        }
      />

      {ev.injection_detected && (
        <div className="mb-4 flex items-center gap-2 rounded-lg bg-rose-50 px-3 py-2 text-sm text-rose-700 ring-1 ring-rose-200">
          <ShieldAlert className="h-4 w-4" /> Possible prompt injection in {injected.join(", ")}. The text was treated as data, scores were not affected, and the evaluation was sent for human review.
        </div>
      )}

      <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-6">
        <div className="col-span-2 flex items-center gap-3 rounded-xl bg-white p-4 shadow-sm ring-1 ring-slate-200">
          <div className={cx("text-3xl font-semibold", passed ? "text-emerald-600" : "text-rose-600")}>{fmtScore(overall)}</div>
          <div>
            <PassBadge passed={passed} />
            {mandatoryFailed.length > 0 && <div className="mt-1 text-xs text-rose-600">Mandatory failed: {mandatoryFailed.map(label).join(", ")}</div>}
          </div>
        </div>
        <div className="rounded-xl bg-white p-3 text-xs shadow-sm ring-1 ring-slate-200"><div className="text-slate-500">Review</div><Badge tone={ev.review_status === "pending" ? "slate" : ev.review_status === "rejected" ? "red" : "green"}>{ev.review_status}</Badge></div>
        <div className="rounded-xl bg-white p-3 text-xs shadow-sm ring-1 ring-slate-200"><div className="text-slate-500">Latency</div><div className="text-base font-medium">{fmtMs(ev.latency_ms)}</div></div>
        <div className="rounded-xl bg-white p-3 text-xs shadow-sm ring-1 ring-slate-200"><div className="text-slate-500">Tokens</div><div className="text-base font-medium">{fmtNum(ev.tokens_in + ev.tokens_out)}</div></div>
        <div className="rounded-xl bg-white p-3 text-xs shadow-sm ring-1 ring-slate-200"><div className="text-slate-500">Cost</div><div className="text-base font-medium">{fmtUsd(ev.cost_usd)}</div></div>
      </div>

      <div className="grid gap-4 xl:grid-cols-5">
        <Card title="Transcript" className="xl:col-span-2">
          <Transcript messages={ev.messages} highlight={highlight} flagged={injected} />
        </Card>
        <div className="space-y-4 xl:col-span-3">
          {rev && (
            <Tabs value={tab} onChange={setTab} tabs={[{ value: "ai", label: "AI result" }, { value: "human", label: rev.decision === "rejected" ? "Human review (rejected)" : `Human result (${rev.decision})` }]} />
          )}
          {tab === "human" && rev?.decision === "rejected" ? (
            <Card title="Rejected by reviewer"><p className="text-sm">{rev.feedback}</p></Card>
          ) : (
            <>
              <Card title="Criteria" actions={<span className="text-xs text-slate-500">scores 1–5 · weighted total calculated in code</span>}>
                <div className="divide-y divide-slate-100">
                  {criteria.map((c) => {
                    const ov = human && rev!.criterion_overrides.find((o) => o.key === c.key);
                    return (
                      <div key={c.key} className="py-3 first:pt-0 last:pb-0" onMouseEnter={() => setHighlight(c.message_ids)}>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium">{c.name}</span>
                          <Badge>{c.type}</Badge>
                          {c.mandatory && <Badge tone="brand">mandatory</Badge>}
                          <span className="text-xs text-slate-400">weight {c.weight}</span>
                          <span className="ml-auto flex items-center gap-2">
                            <ScoreDots score={c.score} />
                            <span className="text-sm font-medium">{c.score}/5</span>
                            {c.passed ? <Badge tone="green">pass</Badge> : <Badge tone="red">fail</Badge>}
                          </span>
                        </div>
                        <p className="mt-1 text-sm text-slate-600">{c.explanation}</p>
                        {ov && <p className="mt-1 text-xs text-amber-700">Reviewer changed {ov.ai_score} → {ov.human_score}: {ov.reason}</p>}
                        {!human && c.model_score !== undefined && c.model_score !== c.score && <p className="mt-1 text-xs text-amber-700">Model said {c.model_score}; capped by guardrail G2.</p>}
                        <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                          {(c.message_ids.length > 0 || c.evidence_ids.length > 0) && <Chips ids={[...c.message_ids, ...c.evidence_ids]} onEvidence={showEvidence} onMessage={goto} />}
                          {c.source && <span className="inline-flex items-center gap-1"><FileText className="h-3 w-3" />Rule source: {c.source}</span>}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </Card>
              <Card title="Fact verification" actions={<span className="text-xs text-slate-500">click C# to see the cited policy</span>}>
                {!claims.length ? <p className="text-sm text-slate-500">No factual claims or promises found.</p> : (
                  <div className="space-y-2">
                    {claims.map((cl, i) => (
                      <div key={i} className="rounded-lg bg-slate-50 p-3" onMouseEnter={() => setHighlight([cl.message_id])}>
                        <div className="flex items-start justify-between gap-3">
                          <span className="text-sm">“{cl.claim}”</span>
                          <span className="flex shrink-0 items-center gap-1">
                            {human && cl.ai_verdict && cl.ai_verdict !== cl.verdict && <><Verdict v={cl.ai_verdict} /><span className="text-xs">→</span></>}
                            <Verdict v={cl.verdict} />
                          </span>
                        </div>
                        <p className="mt-1 text-xs text-slate-600">{cl.explanation}</p>
                        <div className="mt-1"><Chips ids={[cl.message_id, ...cl.evidence_ids]} onEvidence={showEvidence} onMessage={goto} /></div>
                      </div>
                    ))}
                  </div>
                )}
              </Card>
            </>
          )}
          {ev.adjustments.length > 0 && tab === "ai" && (
            <Card title="Corrections made by code">
              <ul className="space-y-1 text-sm">
                {ev.adjustments.map((a, i) => (
                  <li key={i} className="flex gap-2"><AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-500" /><span><Badge tone="amber">{a.rule}</Badge> {a.reason}</span></li>
                ))}
              </ul>
            </Card>
          )}
          {ev.summary && tab === "ai" && <Card title="Model summary"><p className="text-sm text-slate-600">{ev.summary}</p></Card>}
          <Card title={`Evidence given to the model (${ev.evidence.length})`}>
            <div className="space-y-1">
              {ev.evidence.map((e) => (
                <button key={e.id} onClick={() => setEvidence(e)} className="flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm hover:bg-slate-50">
                  <span className="rounded bg-sky-100 px-1 font-mono text-[11px] text-sky-800">{e.id}</span>
                  <span className="flex-1 truncate">{e.title}{e.section ? ` › ${e.section}` : ""}</span>
                  <span className="text-xs text-slate-400">cos {e.cosine?.toFixed(2)}</span>
                </button>
              ))}
            </div>
          </Card>
        </div>
      </div>

      <Modal open={!!evidence} onClose={() => setEvidence(null)} title={evidence ? `${evidence.id} · ${evidence.title}` : ""}>
        {evidence && (
          <div className="space-y-2">
            <div className="text-xs text-slate-500">{evidence.section} · cosine similarity {evidence.cosine?.toFixed(3)}</div>
            <blockquote className="whitespace-pre-wrap rounded-lg bg-sky-50 p-3 text-sm ring-1 ring-sky-100">{evidence.text}</blockquote>
            <div className="text-xs text-slate-400">Snapshot stored with the evaluation, so this citation always shows exactly what the model saw.</div>
          </div>
        )}
      </Modal>
      <Modal open={reviewing} onClose={() => setReviewing(false)} title="Review evaluation" wide>
        <ReviewForm ev={ev} onDone={() => { setReviewing(false); setTab("human"); qc.invalidateQueries({ queryKey: ["evaluation", id] }); qc.invalidateQueries({ queryKey: ["review-queue"] }); }} />
      </Modal>
    </>
  );
}
