import { Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { Spinner } from "./components/ui";
import { useAuth } from "./lib/auth";
import Analytics from "./pages/Analytics";
import Configs from "./pages/Configs";
import ConversationDetail from "./pages/ConversationDetail";
import Conversations from "./pages/Conversations";
import Criteria from "./pages/Criteria";
import Dashboard from "./pages/Dashboard";
import EvaluationDetail from "./pages/EvaluationDetail";
import Evaluations from "./pages/Evaluations";
import ExecutionDetail from "./pages/ExecutionDetail";
import Executions from "./pages/Executions";
import Knowledge from "./pages/Knowledge";
import Login from "./pages/Login";
import Playground from "./pages/Playground";
import Prompts from "./pages/Prompts";
import Regression from "./pages/Regression";
import ReviewQueue from "./pages/ReviewQueue";
import RunDetail from "./pages/RunDetail";

export default function App() {
  const { me, loading } = useAuth();
  if (loading) return <Spinner />;
  if (!me)
    return (
      <Routes>
        <Route path="*" element={<Login />} />
      </Routes>
    );
  return (
    <Routes>
      <Route path="/login" element={<Navigate to="/" replace />} />
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="conversations" element={<Conversations />} />
        <Route path="conversations/:id" element={<ConversationDetail />} />
        <Route path="evaluations" element={<Evaluations />} />
        <Route path="evaluations/:id" element={<EvaluationDetail />} />
        <Route path="reviews" element={<ReviewQueue />} />
        <Route path="playground" element={<Playground />} />
        <Route path="regression" element={<Regression />} />
        <Route path="regression/runs/:id" element={<RunDetail />} />
        <Route path="analytics" element={<Analytics />} />
        <Route path="knowledge" element={<Knowledge />} />
        <Route path="criteria" element={<Criteria />} />
        <Route path="prompts" element={<Prompts />} />
        <Route path="configs" element={<Configs />} />
        <Route path="executions" element={<Executions />} />
        <Route path="executions/:id" element={<ExecutionDetail />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
