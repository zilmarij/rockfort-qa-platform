import { Badge, cx } from "./ui";
import { fmtDate } from "../lib/format";
import type { VersionBase } from "../lib/types";

export function VersionList<V extends VersionBase>({ versions, selected, onSelect }: { versions: V[]; selected?: string; onSelect: (v: V) => void }) {
  return (
    <div className="space-y-1">
      {[...versions].reverse().map((v) => (
        <button key={v.id} onClick={() => onSelect(v)} className={cx("w-full rounded-lg px-3 py-2 text-left text-sm", selected === v.id ? "bg-brand-50 ring-1 ring-brand-100" : "hover:bg-slate-50")}>
          <div className="flex items-center justify-between">
            <span className="font-medium">v{v.version}</span>
            <Badge tone={v.status === "published" ? "green" : "amber"}>{v.status}</Badge>
          </div>
          <div className="truncate text-xs text-slate-500">{v.change_note ?? "–"}</div>
          <div className="text-[11px] text-slate-400">{fmtDate(v.published_at ?? v.created_at)}</div>
        </button>
      ))}
    </div>
  );
}
