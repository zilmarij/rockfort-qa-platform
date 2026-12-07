import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Search, Upload } from "lucide-react";
import { useState } from "react";
import { Badge, Button, Card, Empty, ErrorBox, Field, Input, Modal, PageHeader, Select, Spinner, Table, Td } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, label } from "../lib/format";

const TYPES = ["policy", "faq", "product_doc", "refund_guideline", "other"];

export default function Knowledge() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [docType, setDocType] = useState("policy");
  const [q, setQ] = useState("");
  const docs = useQuery({ queryKey: ["kb-docs"], queryFn: () => api<any[]>("/knowledge/documents") });
  const upload = useMutation({
    mutationFn: () => { const f = new FormData(); f.append("file", file!); f.append("doc_type", docType); if (title) f.append("title", title); return api("/knowledge/documents", { method: "POST", form: f }); },
    onSuccess: () => { setOpen(false); setFile(null); setTitle(""); qc.invalidateQueries({ queryKey: ["kb-docs"] }); },
  });
  const del = useMutation({ mutationFn: (id: string) => api(`/knowledge/documents/${id}`, { method: "DELETE" }), onSuccess: () => qc.invalidateQueries({ queryKey: ["kb-docs"] }) });
  const reindex = useMutation({ mutationFn: (id: string) => api(`/knowledge/documents/${id}/reindex`, { method: "POST" }), onSuccess: () => qc.invalidateQueries({ queryKey: ["kb-docs"] }) });
  const search = useMutation({ mutationFn: () => api<any[]>("/knowledge/search", { method: "POST", body: { query: q, k: 6 } }) });
  return (
    <>
      <PageHeader title="Knowledge base" subtitle="Policies, FAQs and product documents used as evidence" actions={can("kb:manage") && <Button onClick={() => setOpen(true)}><Upload className="h-4 w-4" /> Upload</Button>} />
      <div className="grid gap-4 xl:grid-cols-5">
        <Card title="Documents" className="xl:col-span-3">
          {docs.isLoading ? <Spinner /> : !docs.data?.length ? <Empty>No documents.</Empty> : (
            <Table head={["Title", "Type", "Status", "Chunks", "Uploaded", ""]}>
              {docs.data.map((d) => (
                <tr key={d.id}>
                  <Td><div className="font-medium">{d.title}</div><div className="text-xs text-slate-400">{d.filename}</div></Td>
                  <Td><Badge>{label(d.doc_type)}</Badge></Td>
                  <Td><Badge tone={d.status === "ready" ? "green" : d.status === "failed" ? "red" : "blue"}>{d.status}</Badge>{d.error && <div className="mt-1 max-w-xs text-xs text-rose-600">{d.error}</div>}</Td>
                  <Td>{d.chunk_count}</Td>
                  <Td className="text-xs text-slate-500">{fmtDate(d.created_at)}</Td>
                  <Td className="whitespace-nowrap">{can("kb:manage") && <>
                    {d.status === "failed" && <Button size="sm" variant="secondary" onClick={() => reindex.mutate(d.id)}>Retry</Button>}
                    <Button size="sm" variant="ghost" onClick={() => del.mutate(d.id)}>Remove</Button>
                  </>}</Td>
                </tr>
              ))}
            </Table>
          )}
        </Card>
        <Card title="Try retrieval" className="xl:col-span-2">
          <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); search.mutate(); }}>
            <Input placeholder="e.g. how long does a refund take?" value={q} onChange={(e) => setQ(e.target.value)} />
            <Button disabled={q.length < 2} loading={search.isPending}><Search className="h-4 w-4" /></Button>
          </form>
          <p className="mt-2 text-xs text-slate-500">The same hybrid search (meaning + keywords) the evaluator uses. Cosine = meaning match.</p>
          <ErrorBox error={search.error} />
          <div className="mt-3 space-y-2">
            {search.data?.map((r) => (
              <div key={r.chunk_id} className="rounded-lg bg-slate-50 p-2 text-sm">
                <div className="flex justify-between text-xs"><span className="font-medium">{r.document_title}{r.section ? ` › ${r.section}` : ""}</span><span className="text-slate-500">cos {r.cosine_score?.toFixed(2) ?? "–"} · kw {r.keyword_score?.toFixed(1) ?? "–"}</span></div>
                <div className="mt-1 line-clamp-3 text-slate-600">{r.text}</div>
              </div>
            ))}
          </div>
        </Card>
      </div>
      <Modal open={open} onClose={() => setOpen(false)} title="Upload document">
        <div className="space-y-3">
          <Input type="file" accept=".pdf,.docx,.md,.txt" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          <Field label="Title (optional; defaults to the file name)"><Input value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
          <Field label="Type"><Select className="w-full" value={docType} onChange={(e) => setDocType(e.target.value)}>{TYPES.map((t) => <option key={t} value={t}>{label(t)}</option>)}</Select></Field>
          <ErrorBox error={upload.error} />
          <div className="flex justify-end"><Button disabled={!file} loading={upload.isPending} onClick={() => upload.mutate()}>Upload</Button></div>
        </div>
      </Modal>
    </>
  );
}
