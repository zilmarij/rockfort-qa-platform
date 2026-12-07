import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Upload } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Badge, Button, Card, Empty, ErrorBox, Field, Input, Modal, PageHeader, Select, Spinner, Table, Td } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate } from "../lib/format";
import type { Conversation } from "../lib/types";

function UploadDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [channel, setChannel] = useState("");
  const m = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.append("file", file!);
      if (channel) form.append("default_channel", channel);
      return api("/conversations/import", { method: "POST", form });
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["conversations"] }),
  });
  const r: any = m.data;
  return (
    <Modal open={open} onClose={() => { m.reset(); setFile(null); onClose(); }} title="Import conversations">
      <div className="space-y-4">
        <p className="text-sm text-slate-500">JSON, CSV (one row per message) or TXT transcripts. Duplicates are skipped automatically.</p>
        <Input type="file" accept=".json,.csv,.txt" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        <Field label="Channel for files that don't state one (optional)">
          <Select value={channel} onChange={(e) => setChannel(e.target.value)} className="w-full">
            <option value="">—</option>
            <option value="chat">Chat</option>
            <option value="email">Email</option>
            <option value="phone">Phone</option>
          </Select>
        </Field>
        <ErrorBox error={m.error} />
        {r && (
          <div className="rounded-lg bg-slate-50 p-3 text-sm">
            <div className="flex gap-3">
              <Badge tone="green">{r.imported} imported</Badge>
              <Badge>{r.duplicates} duplicates</Badge>
              <Badge tone={r.failed ? "red" : "slate"}>{r.failed} failed</Badge>
            </div>
            {[...r.errors, ...r.warnings].slice(0, 8).map((e: any, i: number) => (
              <div key={i} className="mt-1 text-xs text-slate-600">
                {e.index >= 0 ? `#${e.index} ${e.external_id ?? ""}: ` : ""}{e.error ?? e.warning}
              </div>
            ))}
          </div>
        )}
        <div className="flex justify-end">
          <Button onClick={() => m.mutate()} disabled={!file} loading={m.isPending}>
            <Upload className="h-4 w-4" /> Import
          </Button>
        </div>
      </div>
    </Modal>
  );
}

export default function Conversations() {
  const { can } = useAuth();
  const [search, setSearch] = useState("");
  const [channel, setChannel] = useState("");
  const [page, setPage] = useState(0);
  const [upload, setUpload] = useState(false);
  const query = { search, channel, limit: 25, offset: page * 25 };
  const { data, isLoading } = useQuery({
    queryKey: ["conversations", query],
    queryFn: () => api<{ items: Conversation[]; total: number }>("/conversations", { query }),
  });
  return (
    <>
      <PageHeader
        title="Conversations"
        subtitle={data ? `${data.total} conversations` : undefined}
        actions={can("conversation:upload") && <Button onClick={() => setUpload(true)}><Upload className="h-4 w-4" /> Import</Button>}
      />
      <Card>
        <div className="mb-3 flex gap-2">
          <Input placeholder="Search subject, id or customer…" value={search} onChange={(e) => { setSearch(e.target.value); setPage(0); }} className="max-w-xs" />
          <Select value={channel} onChange={(e) => { setChannel(e.target.value); setPage(0); }}>
            <option value="">All channels</option>
            <option value="chat">Chat</option>
            <option value="email">Email</option>
            <option value="phone">Phone</option>
          </Select>
        </div>
        {isLoading ? <Spinner /> : !data?.items.length ? <Empty>No conversations.</Empty> : (
          <Table head={["Conversation", "Channel", "Customer", "Agent", "Messages", "Started"]}>
            {data.items.map((c) => (
              <tr key={c.id} className="hover:bg-slate-50">
                <Td>
                  <Link to={`/conversations/${c.id}`} className="font-medium text-brand-700 hover:underline">{c.subject ?? c.external_id ?? c.id.slice(0, 8)}</Link>
                  <div className="text-xs text-slate-400">{c.external_id}</div>
                </Td>
                <Td><Badge>{c.channel}</Badge></Td>
                <Td>{c.customer_name ?? "–"}</Td>
                <Td>{c.agent_name ?? <span className="text-slate-400">{c.agent_ref ?? "unassigned"}</span>}</Td>
                <Td>{c.message_count}</Td>
                <Td className="whitespace-nowrap text-slate-500">{fmtDate(c.started_at)}</Td>
              </tr>
            ))}
          </Table>
        )}
        {data && data.total > 25 && (
          <div className="mt-3 flex items-center justify-end gap-2 text-sm">
            <Button variant="secondary" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</Button>
            <span className="text-slate-500">Page {page + 1} of {Math.ceil(data.total / 25)}</span>
            <Button variant="secondary" size="sm" disabled={(page + 1) * 25 >= data.total} onClick={() => setPage(page + 1)}>Next</Button>
          </div>
        )}
      </Card>
      <UploadDialog open={upload} onClose={() => setUpload(false)} />
    </>
  );
}
