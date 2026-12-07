import { cx } from "./ui";
import { fmtDate } from "../lib/format";

export interface TMsg {
  id: string;
  role: string;
  name?: string | null;
  timestamp?: string | null;
  text: string;
}

export function Transcript({ messages, highlight = [], flagged = [] }: { messages: TMsg[]; highlight?: string[]; flagged?: string[] }) {
  return (
    <div className="space-y-3">
      {messages.map((m) => {
        const agent = m.role === "agent";
        const system = m.role === "system";
        return (
          <div key={m.id} id={`msg-${m.id}`} className={cx("flex", agent ? "justify-end" : "justify-start")}>
            <div
              className={cx(
                "max-w-[85%] rounded-xl px-3 py-2 text-sm ring-1 transition",
                agent ? "bg-brand-50 ring-brand-100" : system ? "bg-slate-100 ring-slate-200" : "bg-white ring-slate-200",
                highlight.includes(m.id) && "ring-2 ring-amber-400",
                flagged.includes(m.id) && "ring-2 ring-rose-400",
              )}
            >
              <div className="mb-0.5 flex items-center gap-2 text-[11px] text-slate-500">
                <span className="rounded bg-slate-900/80 px-1 font-mono text-[10px] text-white">{m.id}</span>
                <span className="font-medium capitalize">{m.role}{m.name ? ` · ${m.name}` : ""}</span>
                {m.timestamp && <span>{fmtDate(m.timestamp)}</span>}
                {flagged.includes(m.id) && <span className="font-medium text-rose-600">possible prompt injection</span>}
              </div>
              <div className="whitespace-pre-wrap">{m.text}</div>
            </div>
          </div>
        );
      })}
    </div>
  );
}
