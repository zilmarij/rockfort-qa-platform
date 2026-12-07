import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Lock, Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { VersionList } from "../components/Versions";
import { Badge, Button, Card, Empty, ErrorBox, Field, Input, Modal, PageHeader, Select, Spinner, Textarea, cx } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import type { CriteriaVersion, CriterionDef, VersionedParent } from "../lib/types";

const CHANNELS = ["chat", "email", "phone"];
const blank = (): CriterionDef => ({ key: "new_criterion", name: "New criterion", description: "What good looks like.", type: "content", weight: 10, pass_score: 3, mandatory: false, channels: [...CHANNELS], rule: null, source: null });

function CriterionEditor({ c, onChange, onRemove, readOnly }: { c: CriterionDef; onChange: (c: CriterionDef) => void; onRemove: () => void; readOnly: boolean }) {
  const set = (k: keyof CriterionDef, v: any) => onChange({ ...c, [k]: v });
  return (
    <div className="rounded-xl p-4 ring-1 ring-slate-200">
      <div className="grid grid-cols-12 gap-3">
        <div className="col-span-3"><Field label="Key"><Input disabled={readOnly} value={c.key} onChange={(e) => set("key", e.target.value)} className="font-mono" /></Field></div>
        <div className="col-span-5"><Field label="Name"><Input disabled={readOnly} value={c.name} onChange={(e) => set("name", e.target.value)} /></Field></div>
        <div className="col-span-2"><Field label="Type"><Select disabled={readOnly} className="w-full" value={c.type} onChange={(e) => set("type", e.target.value)}><option value="content">content</option><option value="conduct">conduct</option></Select></Field></div>
        <div className="col-span-2 flex items-end justify-end">{!readOnly && <Button variant="ghost" size="sm" onClick={onRemove}><Trash2 className="h-4 w-4" /></Button>}</div>
        <div className="col-span-12"><Field label="Description (what good looks like; shown to the model)"><Input disabled={readOnly} value={c.description} onChange={(e) => set("description", e.target.value)} /></Field></div>
        <div className="col-span-2"><Field label="Weight"><Input disabled={readOnly} type="number" value={c.weight} onChange={(e) => set("weight", Number(e.target.value))} /></Field></div>
        <div className="col-span-2"><Field label="Pass at (1–5)"><Input disabled={readOnly} type="number" min={1} max={5} value={c.pass_score} onChange={(e) => set("pass_score", Number(e.target.value))} /></Field></div>
        <div className="col-span-3 flex items-end pb-2"><label className="flex items-center gap-2 text-sm"><input disabled={readOnly} type="checkbox" checked={c.mandatory} onChange={(e) => set("mandatory", e.target.checked)} /> Mandatory (fails the conversation)</label></div>
        <div className="col-span-5 flex items-end gap-3 pb-2 text-sm">
          {CHANNELS.map((ch) => (
            <label key={ch} className="flex items-center gap-1"><input disabled={readOnly} type="checkbox" checked={c.channels.includes(ch)} onChange={(e) => set("channels", e.target.checked ? [...c.channels, ch] : c.channels.filter((x) => x !== ch))} />{ch}</label>
          ))}
        </div>
        <div className="col-span-12"><Field label="Rule (rendered into the prompt; how missing steps are caught)"><Textarea disabled={readOnly} rows={2} className="font-sans" value={c.rule ?? ""} onChange={(e) => set("rule", e.target.value || null)} /></Field></div>
        <div className="col-span-12"><Field label="Rule source (display label)"><Input disabled={readOnly} value={c.source ?? ""} onChange={(e) => set("source", e.target.value || null)} /></Field></div>
      </div>
    </div>
  );
}

export default function Criteria() {
  const { can } = useAuth();
  const canEdit = can("criteria:manage");
  const qc = useQueryClient();
  const [setId, setSetId] = useState<string | null>(null);
  const [vid, setVid] = useState<string | null>(null);
  const [draft, setDraft] = useState<{ criteria: CriterionDef[]; pass_threshold: number; change_note: string } | null>(null);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  const sets = useQuery({ queryKey: ["criteria-sets"], queryFn: () => api<any[]>("/criteria-sets") });
  const detail = useQuery({ queryKey: ["criteria-set", setId], queryFn: () => api<VersionedParent<CriteriaVersion>>(`/criteria-sets/${setId}`), enabled: !!setId });
  useEffect(() => { if (!setId && sets.data?.length) setSetId(sets.data[0].id); }, [sets.data, setId]);
  const version = detail.data?.versions.find((v) => v.id === vid) ?? detail.data?.versions[detail.data.versions.length - 1];
  useEffect(() => { if (version) setDraft({ criteria: version.criteria, pass_threshold: version.pass_threshold, change_note: version.change_note ?? "" }); }, [version?.id]);
  const refresh = () => { qc.invalidateQueries({ queryKey: ["criteria-set", setId] }); qc.invalidateQueries({ queryKey: ["criteria-sets"] }); qc.invalidateQueries({ queryKey: ["criteria-versions-all"] }); };
  const base = `/criteria-sets/${setId}/versions`;
  const save = useMutation({ mutationFn: () => api(`${base}/${version!.id}`, { method: "PUT", body: draft }), onSuccess: refresh });
  const publish = useMutation({ mutationFn: () => api(`${base}/${version!.id}/publish`, { method: "POST" }), onSuccess: refresh });
  const newVersion = useMutation({ mutationFn: () => api(base, { method: "POST", body: { from_version_id: version!.id } }), onSuccess: (v: any) => { setVid(v.id); refresh(); } });
  const remove = useMutation({ mutationFn: () => api(`${base}/${version!.id}`, { method: "DELETE" }), onSuccess: () => { setVid(null); refresh(); } });
  const create = useMutation({
    mutationFn: () => api("/criteria-sets", { method: "POST", body: { name: newName, pass_threshold: 70, criteria: [{ ...blank(), key: "response_accuracy", name: "Response accuracy", description: "Facts match company documentation.", weight: 100 }] } }),
    onSuccess: (s: any) => { setCreating(false); setSetId(s.id); setVid(null); qc.invalidateQueries({ queryKey: ["criteria-sets"] }); },
  });
  const readOnly = !canEdit || version?.status === "published";
  const totalWeight = draft?.criteria.reduce((s, c) => s + Number(c.weight || 0), 0) ?? 0;

  return (
    <>
      <PageHeader title="Evaluation criteria" subtitle="Scorecards with weights, pass marks and mandatory checks. Published versions are frozen."
        actions={canEdit && <Button onClick={() => setCreating(true)}><Plus className="h-4 w-4" /> New criteria set</Button>} />
      <div className="grid gap-4 lg:grid-cols-4">
        <Card title="Criteria sets">
          {sets.isLoading ? <Spinner /> : sets.data?.map((s) => (
            <button key={s.id} onClick={() => { setSetId(s.id); setVid(null); }} className={cx("mb-1 w-full rounded-lg px-3 py-2 text-left text-sm", setId === s.id ? "bg-brand-50 text-brand-700" : "hover:bg-slate-50")}>
              {s.name}<div className="text-xs text-slate-500">latest published v{s.latest_published_version ?? "–"}{s.has_draft ? " · draft open" : ""}</div>
            </button>
          ))}
          {detail.data && (<><div className="mb-1 mt-4 text-xs font-semibold uppercase text-slate-500">Versions</div><VersionList versions={detail.data.versions} selected={version?.id} onSelect={(v) => setVid(v.id)} /></>)}
        </Card>
        <div className="lg:col-span-3">
          {!version || !draft ? <Empty>Select a criteria set.</Empty> : (
            <Card title={<span className="flex items-center gap-2">{detail.data?.name} v{version.version} <Badge tone={version.status === "published" ? "green" : "amber"}>{version.status}</Badge>{version.status === "published" && <Lock className="h-3.5 w-3.5 text-slate-400" />}</span>}
              actions={canEdit && (version.status === "draft" ? (
                <>
                  <Button size="sm" variant="secondary" loading={save.isPending} onClick={() => save.mutate()}>Save draft</Button>
                  <Button size="sm" loading={publish.isPending} onClick={() => save.mutateAsync().then(() => publish.mutate())}>Publish</Button>
                  {detail.data!.versions.length > 1 && <Button size="sm" variant="ghost" onClick={() => remove.mutate()}>Delete draft</Button>}
                </>
              ) : !detail.data?.has_draft && <Button size="sm" loading={newVersion.isPending} onClick={() => newVersion.mutate()}>New version from v{version.version}</Button>)}>
              <div className="mb-4 grid grid-cols-3 gap-3">
                <Field label="Overall pass mark (0–100)"><Input disabled={readOnly} type="number" value={draft.pass_threshold} onChange={(e) => setDraft({ ...draft, pass_threshold: Number(e.target.value) })} /></Field>
                <div className="col-span-2"><Field label="Change note"><Input disabled={readOnly} value={draft.change_note} onChange={(e) => setDraft({ ...draft, change_note: e.target.value })} /></Field></div>
              </div>
              <div className="mb-3 text-xs text-slate-500">Total weight {totalWeight} (weights are relative; scoring normalises them). {version.status === "published" && "Published: create a new version to make changes."}</div>
              <ErrorBox error={save.error || publish.error || newVersion.error || remove.error} />
              <div className="mt-3 space-y-3">
                {draft.criteria.map((c, i) => (
                  <CriterionEditor key={i} c={c} readOnly={readOnly}
                    onChange={(n) => setDraft({ ...draft, criteria: draft.criteria.map((x, j) => (j === i ? n : x)) })}
                    onRemove={() => setDraft({ ...draft, criteria: draft.criteria.filter((_, j) => j !== i) })} />
                ))}
              </div>
              {!readOnly && <Button className="mt-3" variant="secondary" onClick={() => setDraft({ ...draft, criteria: [...draft.criteria, blank()] })}><Plus className="h-4 w-4" /> Add criterion</Button>}
            </Card>
          )}
        </div>
      </div>
      <Modal open={creating} onClose={() => setCreating(false)} title="New criteria set">
        <Field label="Name"><Input value={newName} onChange={(e) => setNewName(e.target.value)} /></Field>
        <p className="mt-2 text-xs text-slate-500">Starts as a draft v1 with one criterion; edit it, then publish.</p>
        <div className="mt-3"><ErrorBox error={create.error} /></div>
        <div className="mt-3 flex justify-end"><Button disabled={!newName} loading={create.isPending} onClick={() => create.mutate()}>Create</Button></div>
      </Modal>
    </>
  );
}
