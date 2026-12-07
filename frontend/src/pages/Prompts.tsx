import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FlaskConical, Lock } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { VersionList } from "../components/Versions";
import { Badge, Button, Card, Empty, ErrorBox, Field, Input, Modal, PageHeader, PassBadge, Select, Spinner, Textarea, cx } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtMs, fmtNum, fmtScore, label } from "../lib/format";
import type { Conversation, EvalConfig, PromptVersion, VersionedParent } from "../lib/types";

function TestPrompt({ templateId, version, open, onClose }: { templateId: string; version: PromptVersion; open: boolean; onClose: () => void }) {
  const [conv, setConv] = useState("");
  const [cfg, setCfg] = useState("");
  const convs = useQuery({ queryKey: ["conversations", "all"], queryFn: () => api<{ items: Conversation[] }>("/conversations", { query: { limit: 100 } }), enabled: open });
  const configs = useQuery({ queryKey: ["configs"], queryFn: () => api<EvalConfig[]>("/evaluation-configs"), enabled: open });
  const t = useMutation({ mutationFn: () => api<any>(`/prompts/${templateId}/versions/${version.id}/test`, { method: "POST", body: { conversation_id: conv, config_id: cfg } }) });
  const r = t.data;
  return (
    <Modal open={open} onClose={() => { t.reset(); onClose(); }} title={`Test prompt v${version.version} (${version.status})`} wide>
      <p className="mb-3 text-sm text-slate-500">Runs the full pipeline with this prompt version (drafts included) on one conversation, using a config's model and criteria. Nothing is saved as an evaluation.</p>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Conversation"><Select className="w-full" value={conv} onChange={(e) => setConv(e.target.value)}><option value="">Choose…</option>{convs.data?.items.map((c) => <option key={c.id} value={c.id}>{c.external_id} · {c.subject}</option>)}</Select></Field>
        <Field label="Model and criteria from config"><Select className="w-full" value={cfg} onChange={(e) => setCfg(e.target.value)}><option value="">Choose…</option>{configs.data?.map((c) => <option key={c.id} value={c.id}>{c.name} · {c.model}</option>)}</Select></Field>
      </div>
      <div className="mt-3 flex justify-end"><Button disabled={!conv || !cfg} loading={t.isPending} onClick={() => t.mutate()}><FlaskConical className="h-4 w-4" /> Run test</Button></div>
      <div className="mt-3"><ErrorBox error={t.error} /></div>
      {r && (
        <div className="mt-4 space-y-3">
          {r.error ? <ErrorBox error={r.error} /> : (
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <PassBadge passed={r.passed} /><span className="font-semibold">{fmtScore(r.overall_score)}</span>
              <span className="text-slate-500">{r.model} · {fmtMs(r.latency_ms)} · {fmtNum(r.tokens_in + r.tokens_out)} tokens · {r.evidence_count} evidence chunks</span>
              {r.repaired && <Badge tone="amber">needed one repair</Badge>}
            </div>
          )}
          {r.criterion_results && (
            <div className="grid grid-cols-2 gap-2 text-sm">
              {r.criterion_results.map((c: any) => <div key={c.key} className="flex justify-between rounded bg-slate-50 px-2 py-1"><span>{c.name}</span><span>{c.score}/5 {c.passed ? "✅" : "❌"}</span></div>)}
            </div>
          )}
          {r.claims?.length > 0 && <div className="text-xs text-slate-600">{r.claims.map((c: any, i: number) => <div key={i}>“{c.claim}” → <b>{label(c.verdict)}</b></div>)}</div>}
          <details><summary className="cursor-pointer text-xs text-brand-700">Show the exact prompt sent to the model</summary>
            <pre className="mt-2 max-h-96 overflow-auto whitespace-pre-wrap rounded bg-slate-900 p-3 text-xs text-slate-100">{`SYSTEM:\n${r.rendered_system}\n\nUSER:\n${r.rendered_user}`}</pre>
          </details>
        </div>
      )}
    </Modal>
  );
}

export default function Prompts() {
  const { can } = useAuth();
  const canEdit = can("prompt:manage");
  const qc = useQueryClient();
  const [tid, setTid] = useState<string | null>(null);
  const [vid, setVid] = useState<string | null>(null);
  const [draft, setDraft] = useState<{ system_prompt: string; user_template: string; change_note: string } | null>(null);
  const [testing, setTesting] = useState(false);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  const list = useQuery({ queryKey: ["prompts"], queryFn: () => api<any[]>("/prompts") });
  const detail = useQuery({ queryKey: ["prompt", tid], queryFn: () => api<VersionedParent<PromptVersion>>(`/prompts/${tid}`), enabled: !!tid });
  useEffect(() => { if (!tid && list.data?.length) setTid(list.data[0].id); }, [list.data, tid]);
  const version = detail.data?.versions.find((v) => v.id === vid) ?? detail.data?.versions[detail.data.versions.length - 1];
  useEffect(() => { if (version) setDraft({ system_prompt: version.system_prompt, user_template: version.user_template, change_note: version.change_note ?? "" }); }, [version?.id]);
  const refresh = () => { qc.invalidateQueries({ queryKey: ["prompt", tid] }); qc.invalidateQueries({ queryKey: ["prompts"] }); qc.invalidateQueries({ queryKey: ["prompt-versions-all"] }); };
  const base = `/prompts/${tid}/versions`;
  const save = useMutation({ mutationFn: () => api(`${base}/${version!.id}`, { method: "PUT", body: draft }), onSuccess: refresh });
  const publish = useMutation({ mutationFn: () => api(`${base}/${version!.id}/publish`, { method: "POST" }), onSuccess: refresh });
  const newVersion = useMutation({ mutationFn: () => api(base, { method: "POST", body: { from_version_id: version!.id } }), onSuccess: (v: any) => { setVid(v.id); refresh(); } });
  const remove = useMutation({ mutationFn: () => api(`${base}/${version!.id}`, { method: "DELETE" }), onSuccess: () => { setVid(null); refresh(); } });
  const create = useMutation({
    mutationFn: () => api("/prompts", { method: "POST", body: { name: newName, system_prompt: version?.system_prompt ?? "", user_template: version?.user_template ?? "{{criteria}} {{evidence}} {{transcript}}" } }),
    onSuccess: (t: any) => { setCreating(false); setTid(t.id); setVid(null); qc.invalidateQueries({ queryKey: ["prompts"] }); },
  });
  const readOnly = !canEdit || version?.status === "published";

  return (
    <>
      <PageHeader title="Prompt management" subtitle="Versioned evaluation prompts. Required blanks: {{criteria}}, {{evidence}}, {{transcript}} (user template only)."
        actions={canEdit && <Button onClick={() => setCreating(true)}>New prompt</Button>} />
      <div className="grid gap-4 lg:grid-cols-4">
        <Card title="Prompts">
          {list.isLoading ? <Spinner /> : list.data?.map((t) => (
            <button key={t.id} onClick={() => { setTid(t.id); setVid(null); }} className={cx("mb-1 w-full rounded-lg px-3 py-2 text-left text-sm", tid === t.id ? "bg-brand-50 text-brand-700" : "hover:bg-slate-50")}>
              {t.name}<div className="text-xs text-slate-500">latest published v{t.latest_published_version ?? "–"}{t.has_draft ? " · draft open" : ""}</div>
            </button>
          ))}
          {detail.data && (<><div className="mb-1 mt-4 text-xs font-semibold uppercase text-slate-500">Versions</div><VersionList versions={detail.data.versions} selected={version?.id} onSelect={(v) => setVid(v.id)} /></>)}
        </Card>
        <div className="lg:col-span-3">
          {!version || !draft ? <Empty>Select a prompt.</Empty> : (
            <Card title={<span className="flex items-center gap-2">{detail.data?.name} v{version.version} <Badge tone={version.status === "published" ? "green" : "amber"}>{version.status}</Badge>{version.status === "published" && <Lock className="h-3.5 w-3.5 text-slate-400" />}</span>}
              actions={<>
                {can("playground:use") && <Button size="sm" variant="secondary" onClick={() => setTesting(true)}><FlaskConical className="h-4 w-4" /> Test</Button>}
                {canEdit && (version.status === "draft" ? (<>
                  <Button size="sm" variant="secondary" loading={save.isPending} onClick={() => save.mutate()}>Save draft</Button>
                  <Button size="sm" loading={publish.isPending} onClick={() => save.mutateAsync().then(() => publish.mutate())}>Publish</Button>
                  {detail.data!.versions.length > 1 && <Button size="sm" variant="ghost" onClick={() => remove.mutate()}>Delete draft</Button>}
                </>) : !detail.data?.has_draft && <Button size="sm" loading={newVersion.isPending} onClick={() => newVersion.mutate()}>New version from v{version.version}</Button>)}
              </>}>
              <div className="space-y-3">
                <ErrorBox error={save.error || publish.error || newVersion.error || remove.error} />
                <Field label="Change note"><Input disabled={readOnly} value={draft.change_note} onChange={(e) => setDraft({ ...draft, change_note: e.target.value })} /></Field>
                <Field label="System prompt (instructions; the transcript is never placed here)"><Textarea disabled={readOnly} rows={14} value={draft.system_prompt} onChange={(e) => setDraft({ ...draft, system_prompt: e.target.value })} /></Field>
                <Field label="User template" hint="Blanks: {{criteria}} {{evidence}} {{transcript}} {{channel}} {{org_name}} {{pass_threshold}}"><Textarea disabled={readOnly} rows={12} value={draft.user_template} onChange={(e) => setDraft({ ...draft, user_template: e.target.value })} /></Field>
                <p className="text-xs text-slate-500">To use a published version, create a <Link to="/configs" className="text-brand-700 hover:underline">config</Link> with it, then compare it in the playground or run a regression before promoting.</p>
              </div>
            </Card>
          )}
        </div>
      </div>
      {version && tid && <TestPrompt templateId={tid} version={version} open={testing} onClose={() => setTesting(false)} />}
      <Modal open={creating} onClose={() => setCreating(false)} title="New prompt">
        <Field label="Name"><Input value={newName} onChange={(e) => setNewName(e.target.value)} /></Field>
        <p className="mt-2 text-xs text-slate-500">Starts as a draft v1, copied from the currently selected version.</p>
        <div className="mt-3"><ErrorBox error={create.error} /></div>
        <div className="mt-3 flex justify-end"><Button disabled={!newName} loading={create.isPending} onClick={() => create.mutate()}>Create</Button></div>
      </Modal>
    </>
  );
}
