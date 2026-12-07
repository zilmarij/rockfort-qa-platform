import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Badge, Card, Empty, PageHeader, PassBadge, Select, Spinner, Table, Td } from "../components/ui";
import { api } from "../lib/api";
import { fmtDate, fmtMs, fmtScore, fmtUsd } from "../lib/format";
import type { EvaluationSummary } from "../lib/types";

export default function Evaluations() {
  const [purpose, setPurpose] = useState("production");
  const [passed, setPassed] = useState("");
  const [review, setReview] = useState("");
  const [page, setPage] = useState(0);
  const query = { purpose, passed, review_status: review, limit: 25, offset: page * 25 };
  const { data, isLoading } = useQuery({ queryKey: ["evaluations", query], queryFn: () => api<{ items: EvaluationSummary[]; total: number }>("/evaluations", { query }) });
  return (
    <>
      <PageHeader title="Evaluations" subtitle={data ? `${data.total} results` : undefined} />
      <Card>
        <div className="mb-3 flex flex-wrap gap-2">
          <Select value={purpose} onChange={(e) => { setPurpose(e.target.value); setPage(0); }}>
            <option value="production">Production</option>
            <option value="playground">Playground</option>
            <option value="regression">Regression</option>
          </Select>
          <Select value={passed} onChange={(e) => { setPassed(e.target.value); setPage(0); }}>
            <option value="">Pass & fail</option>
            <option value="true">Passed</option>
            <option value="false">Failed</option>
          </Select>
          <Select value={review} onChange={(e) => { setReview(e.target.value); setPage(0); }}>
            <option value="">Any review status</option>
            {["pending", "approved", "corrected", "rejected"].map((s) => <option key={s} value={s}>{s}</option>)}
          </Select>
        </div>
        {isLoading ? <Spinner /> : !data?.items.length ? <Empty>No evaluations.</Empty> : (
          <Table head={["Result", "Score", "Flags", "Model", "Review", "Latency", "Cost", "When"]}>
            {data.items.map((e) => (
              <tr key={e.id} className="hover:bg-slate-50">
                <Td><Link to={`/evaluations/${e.id}`} className="flex items-center gap-2"><PassBadge passed={e.passed} /><span className="text-xs text-brand-700 hover:underline">open</span></Link></Td>
                <Td className="font-medium">{fmtScore(e.overall_score)}</Td>
                <Td className="space-x-1">
                  {e.policy_violation_count > 0 && <Badge tone="red">{e.policy_violation_count} violation</Badge>}
                  {e.mandatory_failed.length > 0 && <Badge tone="amber">mandatory failed</Badge>}
                  {e.injection_detected && <Badge tone="red">injection</Badge>}
                </Td>
                <Td className="text-xs">{e.model}</Td>
                <Td><Badge tone={e.review_status === "pending" ? "slate" : e.review_status === "rejected" ? "red" : "green"}>{e.review_status}</Badge></Td>
                <Td className="text-xs">{fmtMs(e.latency_ms)}</Td>
                <Td className="text-xs">{fmtUsd(e.cost_usd)}</Td>
                <Td className="whitespace-nowrap text-xs text-slate-500">{fmtDate(e.created_at)}</Td>
              </tr>
            ))}
          </Table>
        )}
        {data && data.total > 25 && (
          <div className="mt-3 flex justify-end gap-2 text-sm">
            <button className="text-brand-700 disabled:text-slate-300" disabled={page === 0} onClick={() => setPage(page - 1)}>← Previous</button>
            <button className="text-brand-700 disabled:text-slate-300" disabled={(page + 1) * 25 >= data.total} onClick={() => setPage(page + 1)}>Next →</button>
          </div>
        )}
      </Card>
    </>
  );
}
