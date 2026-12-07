import type { ReactNode } from "react";
import { EVIDENCE } from "../format";
import type { Evidence } from "../types";

export function Badge({ ev, small }: { ev: Evidence; small?: boolean }) {
  const e = EVIDENCE[ev];
  return (
    <span className={`inline-flex items-center gap-1 rounded border px-1.5 ${small ? "py-0 text-[10px]" : "py-0.5 text-[11px]"} font-medium`}
      style={{ color: e.color, borderColor: e.color + "55", background: e.color + "14" }}>
      <span className="h-1.5 w-1.5 rounded-full" style={{ background: e.color }} />
      {e.label}
    </span>
  );
}

export function Panel({ title, right, children, className = "" }: { title: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`panel flex flex-col min-w-0 ${className}`}>
      <div className="panel-h"><div className="flex items-center gap-2">{title}</div>{right}</div>
      <div className="flex-1 min-h-0">{children}</div>
    </section>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="px-4 py-6 text-center text-[12px] text-muted">{children}</div>;
}

export function Tabs<T extends string>({ value, options, onChange }: { value: T; options: { key: T; label: string }[]; onChange: (v: T) => void }) {
  return (
    <div className="flex rounded-md border border-line bg-panel2 p-0.5 text-[11px]">
      {options.map((o) => (
        <button key={o.key} onClick={() => onChange(o.key)}
          className={`rounded px-2 py-1 ${value === o.key ? "bg-line text-ink" : "text-muted hover:text-ink"}`}>{o.label}</button>
      ))}
    </div>
  );
}

export function Bar({ frac, color }: { frac: number; color: string }) {
  const f = Math.max(0, Math.min(1, frac));
  return <div className="h-1.5 w-full rounded bg-line"><div className="h-1.5 rounded" style={{ width: `${f * 100}%`, background: color }} /></div>;
}
