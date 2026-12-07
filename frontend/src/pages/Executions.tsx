import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Badge, Card, Empty, PageHeader, Select, Spinner, Table, Td } from "../components/ui";
import { api } from "../lib/api";
import { fmtDate, fmtMs, fmtNum, fmtUsd } from "../lib/format";

export default function Executions() {
  const [status, setStatus] = useState("");
  const { data, isLoading } = useQuery({ queryKey: ["executions", status], queryFn: () => api<any[]>("/executions", { query: { status, limit: 100 } }) });
  return (
    <>
      <PageHeader title="Executions" subtitle="Every evaluation attempt: model, prompt version, stages, tokens, cost and errors" />
      <Card>
        <div className="mb-3"><Select value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All</option><option value="succeeded">Succeeded</option><option value="failed">Failed</option><option value="running">Running</option></Select></div>
        {isLoading ? <Spinner /> : !data?.length ? <Empty>No executions.</Empty> : (
          <Table head={["Execution", "Status", "Model", "Attempt", "Latency", "Tokens", "Cost", "Error", "Started"]}>
            {data.map((x) => (
              <tr key={x.id} className="hover:bg-slate-50">
                <Td><Link to={`/executions/${x.id}`} className="font-mono text-xs text-brand-700 hover:underline">{x.id.slice(0, 8)}</Link></Td>
                <Td><Badge tone={x.status === "succeeded" ? "green" : x.status === "failed" ? "red" : "blue"}>{x.status}</Badge></Td>
                <Td className="text-xs">{x.model}</Td>
                <Td>{x.attempt}</Td>
                <Td className="text-xs">{fmtMs(x.latency_ms)}</Td>
                <Td className="text-xs">{fmtNum(x.tokens_in + x.tokens_out)}</Td>
                <Td className="text-xs">{fmtUsd(x.cost_usd)}</Td>
                <Td className="max-w-xs truncate text-xs text-rose-600">{x.error_type}</Td>
                <Td className="whitespace-nowrap text-xs text-slate-500">{fmtDate(x.started_at)}</Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
    </>
  );
}
