import { useQuery } from "@tanstack/react-query";
import {
  Activity, BookOpen, ClipboardCheck, FileCog, FlaskConical, Gauge, GitCompare, LogOut, MessageSquare, ScrollText,
  Settings2, SlidersHorizontal, BarChart3,
} from "lucide-react";
import type { ReactNode } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { api, session } from "../lib/api";
import { useAuth } from "../lib/auth";
import { label } from "../lib/format";
import { cx } from "./ui";

const NAV: { to: string; text: string; icon: ReactNode; perm: string[] }[] = [
  { to: "/", text: "Dashboard", icon: <Gauge />, perm: ["analytics:org", "analytics:personal"] },
  { to: "/conversations", text: "Conversations", icon: <MessageSquare />, perm: ["conversation:view_all", "conversation:view_own"] },
  { to: "/evaluations", text: "Evaluations", icon: <ClipboardCheck />, perm: ["eval:view_all", "eval:view_own_reviewed"] },
  { to: "/reviews", text: "Review queue", icon: <ScrollText />, perm: ["review:write"] },
  { to: "/playground", text: "Playground", icon: <GitCompare />, perm: ["playground:use"] },
  { to: "/regression", text: "Regression & gate", icon: <FlaskConical />, perm: ["regression:run", "config:promote", "dataset:manage"] },
  { to: "/analytics", text: "Analytics", icon: <BarChart3 />, perm: ["analytics:org"] },
  { to: "/knowledge", text: "Knowledge base", icon: <BookOpen />, perm: ["kb:read"] },
  { to: "/criteria", text: "Criteria", icon: <SlidersHorizontal />, perm: ["criteria:read"] },
  { to: "/prompts", text: "Prompts", icon: <FileCog />, perm: ["prompt:read"] },
  { to: "/configs", text: "Configs", icon: <Settings2 />, perm: ["eval:view_all", "playground:use"] },
  { to: "/executions", text: "Executions", icon: <Activity />, perm: ["observability:read"] },
];

function OrgSwitcher() {
  const { data } = useQuery({ queryKey: ["orgs"], queryFn: () => api<{ id: string; name: string }[]>("/organizations") });
  return (
    <select
      className="w-full rounded-lg bg-slate-800 px-2 py-1.5 text-xs text-slate-100 outline-none"
      value={session.org() ?? ""}
      onChange={(e) => {
        session.setOrg(e.target.value || null);
        window.location.reload();
      }}
    >
      <option value="">Choose organization…</option>
      {data?.map((o) => (
        <option key={o.id} value={o.id}>
          {o.name}
        </option>
      ))}
    </select>
  );
}

export function Layout() {
  const { me, can, logout } = useAuth();
  const navigate = useNavigate();
  const isSuper = me?.role === "super_admin";
  const noOrg = isSuper && !session.org();
  return (
    <div className="flex min-h-screen">
      <aside className="fixed inset-y-0 left-0 flex w-60 flex-col bg-slate-900 text-slate-300">
        <div className="flex items-center gap-2 px-5 py-5">
          <div className="grid h-8 w-8 place-items-center rounded-lg bg-brand-600 text-white">
            <svg viewBox="0 0 32 32" className="h-5 w-5"><circle cx="14" cy="14" r="7" fill="none" stroke="currentColor" strokeWidth="3" /><path d="M19 19l6 6" stroke="currentColor" strokeWidth="3" strokeLinecap="round" /></svg>
          </div>
          <div>
            <div className="font-semibold text-white">QA Lens</div>
            <div className="text-[11px] text-slate-400">Support quality & compliance</div>
          </div>
        </div>
        {isSuper && (
          <div className="px-4 pb-3">
            <OrgSwitcher />
          </div>
        )}
        <nav className="flex-1 space-y-0.5 overflow-y-auto px-3">
          {!noOrg &&
            NAV.filter((n) => n.perm.some(can)).map((n) => (
              <NavLink
                key={n.to}
                to={n.to}
                end={n.to === "/"}
                className={({ isActive }) =>
                  cx("flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm [&_svg]:h-4 [&_svg]:w-4", isActive ? "bg-slate-800 text-white" : "hover:bg-slate-800/60 hover:text-white")
                }
              >
                {n.icon}
                {n.text}
              </NavLink>
            ))}
        </nav>
        <div className="border-t border-slate-800 px-4 py-3 text-xs">
          <div className="font-medium text-slate-100">{me?.full_name}</div>
          <div className="text-slate-400">
            {label(me?.role ?? "")}
            {me?.org_name ? ` · ${me.org_name}` : ""}
          </div>
          <button
            className="mt-2 inline-flex items-center gap-1.5 text-slate-400 hover:text-white"
            onClick={() => {
              logout();
              navigate("/login");
            }}
          >
            <LogOut className="h-3.5 w-3.5" /> Sign out
          </button>
        </div>
      </aside>
      <main className="ml-60 flex-1 p-6">
        {noOrg ? (
          <div className="mx-auto mt-20 max-w-md rounded-xl bg-white p-6 text-center shadow-sm ring-1 ring-slate-200">
            <h2 className="font-semibold">Choose an organization</h2>
            <p className="mt-1 text-sm text-slate-500">Super admins act inside one organization at a time (every access is audited). Use the selector in the sidebar.</p>
          </div>
        ) : (
          <Outlet />
        )}
      </main>
    </div>
  );
}
