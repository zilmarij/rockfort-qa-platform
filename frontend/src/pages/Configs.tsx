import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Rocket } from "lucide-react";
import { useState } from "react";
import { Badge, Button, Card, ErrorBox, Field, Input, Modal, PageHeader, Select, Spinner, Table, Td } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate } from "../lib/format";
import type { CriteriaVersion, EvalConfig, PromptVersion, VersionedParent } from "../lib/types";

function usePublishedVersions() {
  const prompts = useQuery({
    queryKey: ["prompt-versions-all"],
    queryFn: async () => {
      const list = await api<{ id: string; name: string }[]>("/prompts");
      const details = await Promise.all(list.map((t) => api<VersionedParent<PromptVersion>>(`/prompts/${t.id}`)));
      return details.flatMap((d) => d.versions.map((v) => ({ ...v, parent: d.name })));
    },
  });
  const criteria = useQuery({
    queryKey: ["criteria-versions-all"],
    queryFn: async () => {
      const list = await api<{ id: string; name: string }[]>("/criteria-sets");
      const details = await Promise.all(list.map((t) => api<VersionedParent<CriteriaVersion>>(`/criteria-sets/${t.id}`)));
      return details.flatMap((d) => d.versions.map((v) => ({ ...v, parent: d.name })));
    },
  });
  return { prompts: prompts.data ?? [], criteria: criteria.data ?? [] };
}

function CreateConfig({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const { prompts, criteria } = usePublishedVersions();
  const [f, setF] = useState({ name: "", provider: "gemini", model: "gemini-3.1-flash-lite", prompt_version_id: "", criteria_version_id: "", max_evidence_chunks: 12, cosine_floor: "", fallback_model: "", input_per_1m: 0.1, output_per_1m: 0.4 });
  const set = (k: string, v: any) => setF({ ...f, [k]: v });
  const m = useMutation({
    mutationFn: () => api("/evaluation-configs", { method: "POST", body: {
      name: f.name, provider: f.provider, model: f.model, prompt_version_id: f.prompt_version_id, criteria_version_id: f.criteria_version_id,
      settings: { max_evidence_chunks: Number(f.max_evidence_chunks), per_query_k: 3, cosine_floor: f.cosine_floor === "" ? null : Number(f.cosine_floor), fallback_model: f.fallback_model || null },
      pricing: { input_per_1m: Number(f.input_per_1m), output_per_1m: Number(f.output_per_1m) } } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["configs"] }); onClose(); },
  });
  return (
    <Modal open={open} onClose={onClose} title="New evaluation config">
      <div className="grid grid-cols-2 gap-3">
        <div className="col-span-2"><Field label="Name"><Input value={f.name} onChange={(e) => set("name", e.target.value)} /></Field></div>
        <Field label="Provider"><Select className="w-full" value={f.provider} onChange={(e) => set("provider", e.target.value)}><option value="gemini">Gemini</option><option value="mock">Mock</option></Select></Field>
        <Field label="Model"><Input value={f.model} onChange={(e) => set("model", e.target.value)} /></Field>
        <div className="col-span-2"><Field label="Prompt version (published)"><Select className="w-full" value={f.prompt_version_id} onChange={(e) => set("prompt_version_id", e.target.value)}><option value="">Choose…</option>{prompts.filter((v) => v.status === "published").map((v) => <option key={v.id} value={v.id}>{v.parent} v{v.version}</option>)}</Select></Field></div>
        <div className="col-span-2"><Field label="Criteria version (published)"><Select className="w-full" value={f.criteria_version_id} onChange={(e) => set("criteria_version_id", e.target.value)}><option value="">Choose…</option>{criteria.filter((v) => v.status === "published").map((v) => <option key={v.id} value={v.id}>{v.parent} v{v.version}</option>)}</Select></Field></div>
        <Field label="Max evidence chunks"><Input type="number" value={f.max_evidence_chunks} onChange={(e) => set("max_evidence_chunks", e.target.value)} /></Field>
        <Field label="Cosine floor" hint="blank = default"><Input value={f.cosine_floor} onChange={(e) => set("cosine_floor", e.target.value)} /></Field>
        <div className="col-span-2"><Field label="Fallback model (optional)"><Input value={f.fallback_model} onChange={(e) => set("fallback_model", e.target.value)} /></Field></div>
        <Field label="$ per 1M input tokens"><Input type="number" step="0.001" value={f.input_per_1m} onChange={(e) => set("input_per_1m", e.target.value)} /></Field>
        <Field label="$ per 1M output tokens"><Input type="number" step="0.001" value={f.output_per_1m} onChange={(e) => set("output_per_1m", e.target.value)} /></Field>
      </div>
      <p className="mt-3 text-xs text-slate-500">Configs can't be edited after creation, so a config id always means the same thing. New configs start as candidates.</p>
      <div className="mt-3"><ErrorBox error={m.error} /></div>
      <div className="mt-3 flex justify-end"><Button loading={m.isPending} disabled={!f.name || !f.prompt_version_id || !f.criteria_version_id} onClick={() => m.mutate()}>Create</Button></div>
    </Modal>
  );
}

export default function Configs() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [create, setCreate] = useState(false);
  const { data, isLoading } = useQuery({ queryKey: ["configs"], queryFn: () => api<EvalConfig[]>("/evaluation-configs") });
  const promote = useMutation({ mutationFn: (id: string) => api(`/evaluation-configs/${id}/promote`, { method: "POST" }), onSuccess: () => qc.invalidateQueries({ queryKey: ["configs"] }) });
  return (
    <>
      <PageHeader title="Evaluation configs" subtitle="Model + published prompt version + published criteria version + retrieval settings"
        actions={can("prompt:manage") && <Button onClick={() => setCreate(true)}><Plus className="h-4 w-4" /> New config</Button>} />
      {promote.error && <div className="mb-3"><ErrorBox error={promote.error} /></div>}
      {promote.isSuccess && <div className="mb-3 rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-700">Promoted: the gate's thresholds were met.</div>}
      <Card>
        {isLoading ? <Spinner /> : (
          <Table head={["Config", "Status", "Provider / model", "Settings", "Price / 1M", "Created", ""]}>
            {data?.map((c) => (
              <tr key={c.id}>
                <Td className="font-medium">{c.name}</Td>
                <Td><Badge tone={c.status === "active" ? "green" : c.status === "retired" ? "slate" : "blue"}>{c.status}</Badge></Td>
                <Td className="text-xs">{c.provider} · {c.model}</Td>
                <Td className="text-xs text-slate-500">chunks {c.settings.max_evidence_chunks ?? 12}{c.settings.cosine_floor != null ? ` · floor ${c.settings.cosine_floor}` : ""}{c.settings.fallback_model ? ` · fallback ${c.settings.fallback_model}` : ""}</Td>
                <Td className="text-xs text-slate-500">${c.pricing.input_per_1m ?? 0} in · ${c.pricing.output_per_1m ?? 0} out</Td>
                <Td className="text-xs text-slate-500">{fmtDate(c.created_at)}</Td>
                <Td>{can("config:promote") && c.status !== "active" && <Button size="sm" variant="secondary" loading={promote.isPending && promote.variables === c.id} onClick={() => promote.mutate(c.id)}><Rocket className="h-3.5 w-3.5" /> Promote</Button>}</Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
      <CreateConfig open={create} onClose={() => setCreate(false)} />
    </>
  );
}
