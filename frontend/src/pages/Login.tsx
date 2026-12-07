import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button, ErrorBox, Field, Input } from "../components/ui";
import { useAuth } from "../lib/auth";

const DEMO = [
  ["Quality manager", "qm@acme-retail.com"],
  ["Reviewer", "reviewer1@acme-retail.com"],
  ["Org admin", "admin@acme-retail.com"],
  ["Support agent", "agent1@acme-retail.com"],
  ["Super admin", "super@qaplatform.dev"],
];

export default function Login() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState("qm@acme-retail.com");
  const [password, setPassword] = useState("Password123!");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email, password);
      navigate("/");
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid min-h-screen place-items-center bg-gradient-to-br from-slate-900 via-slate-800 to-brand-700 p-6">
      <div className="w-full max-w-sm rounded-2xl bg-white p-7 shadow-2xl">
        <div className="mb-6">
          <div className="text-2xl font-semibold">QA Lens</div>
          <p className="text-sm text-slate-500">AI quality assurance for customer support</p>
        </div>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Email">
            <Input value={email} onChange={(e) => setEmail(e.target.value)} autoFocus />
          </Field>
          <Field label="Password">
            <Input type="password" value={password} onChange={(e) => setPassword(e.target.value)} />
          </Field>
          <ErrorBox error={error} />
          <Button className="w-full" loading={busy}>
            Sign in
          </Button>
        </form>
        <div className="mt-6 border-t border-slate-100 pt-4">
          <div className="mb-2 text-xs font-medium text-slate-500">Demo accounts (password Password123!)</div>
          <div className="flex flex-wrap gap-1.5">
            {DEMO.map(([r, e]) => (
              <button key={e} type="button" onClick={() => setEmail(e)} className="rounded-md bg-slate-100 px-2 py-1 text-xs text-slate-700 hover:bg-slate-200">
                {r}
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
