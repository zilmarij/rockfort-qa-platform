import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Badge, Card, Empty, PageHeader, PassBadge, Spinner, Table, Td } from "../components/ui";
import { api } from "../lib/api";
import { fmtDate, fmtScore } from "../lib/format";

export default function ReviewQueue() {
  const { data, isLoading } = useQuery({ queryKey: ["review-queue"], queryFn: () => api<any[]>("/reviews/queue") });
  return (
    <>
      <PageHeader title="Review queue" subtitle="Pending production evaluations, riskiest first" />
      <Card>
        {isLoading ? <Spinner /> : !data?.length ? <Empty>Nothing to review. 🎉</Empty> : (
          <Table head={["Why", "Conversation", "Channel", "Agent", "AI result", "Model", "Evaluated"]}>
            {data.map((q) => (
              <tr key={q.evaluation_id} className="hover:bg-slate-50">
                <Td><Badge tone={q.injection_detected ? "red" : q.policy_violation_count ? "red" : q.passed ? "slate" : "amber"}>{q.priority_reason}</Badge></Td>
                <Td><Link to={`/evaluations/${q.evaluation_id}`} className="font-medium text-brand-700 hover:underline">{q.external_id ?? q.conversation_id.slice(0, 8)}</Link></Td>
                <Td><Badge>{q.channel}</Badge></Td>
                <Td>{q.agent_name ?? "–"}</Td>
                <Td><PassBadge passed={q.passed} /> <span className="ml-1 text-slate-500">{fmtScore(q.overall_score)}</span></Td>
                <Td className="text-xs">{q.model}</Td>
                <Td className="text-xs text-slate-500">{fmtDate(q.created_at)}</Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
    </>
  );
}
