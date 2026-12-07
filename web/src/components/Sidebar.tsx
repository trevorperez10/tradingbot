import type { Health } from "../types";
import { ago } from "../format";

const NAV = ["Overview", "Strategies", "Backtests", "Paper Trading", "Live Trading", "Markets", "Analytics", "Data", "Execution", "Risk"];
const ICON: Record<string, string> = {
  Overview: "M3 12l9-8 9 8M5 10v10h14V10", Strategies: "M4 6h16M4 12h10M4 18h6", Backtests: "M12 8v4l3 2M21 12a9 9 0 11-18 0 9 9 0 0118 0",
  "Paper Trading": "M7 3h7l5 5v13H7zM14 3v5h5", "Live Trading": "M3 17l6-6 4 4 8-8", Markets: "M4 20V10M10 20V4M16 20v-7M22 20H2",
  Analytics: "M4 19h16M7 16V9M12 16V5M17 16v-4", Data: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zm0 0v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6",
  Execution: "M13 2L4 14h7l-1 8 9-12h-7z", Risk: "M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7z",
};

export default function Sidebar({ health }: { health: Health | undefined }) {
  const feeds = health?.feeds ?? [];
  const bad = feeds.filter((f) => !f.ok);
  const svcBad = health?.services ? Object.entries(health.services).filter(([, s]) => s !== "active") : [];
  const healthy = feeds.length > 0 && bad.length === 0 && svcBad.length === 0;
  return (
    <aside className="hidden lg:flex w-[208px] shrink-0 flex-col border-r border-line bg-[#0d121b]">
      <div className="flex items-center gap-2 px-4 py-4">
        <div className="grid h-7 w-7 place-items-center rounded-md bg-[#3b82f6]/20 text-[#60a5fa]">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M3 17l6-6 4 4 8-8" /></svg>
        </div>
        <div className="text-[14px] font-semibold">Tradingbot</div>
      </div>
      <nav className="flex-1 px-2">
        {NAV.map((n) => {
          const active = n === "Overview";
          return (
            <div key={n} title={active ? undefined : "Not built yet"}
              className={`mb-0.5 flex items-center gap-2.5 rounded-md px-3 py-2 text-[13px] ${active ? "bg-panel2 text-ink" : "text-muted/60 cursor-not-allowed"}`}>
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={ICON[n]} /></svg>
              {n}
            </div>
          );
        })}
      </nav>
      <div className="m-3 rounded-lg border border-line bg-panel p-3 text-[11px]">
        <div className={`mb-1.5 flex items-center gap-2 font-semibold ${!feeds.length ? "text-muted" : healthy ? "text-pos" : "text-[#f59e0b]"}`}>
          <span className={`h-2 w-2 rounded-full ${!feeds.length ? "bg-muted" : healthy ? "bg-pos" : "bg-[#f59e0b]"}`} />
          {!feeds.length ? "No status data" : healthy ? "System healthy" : "Needs attention"}
        </div>
        {feeds.map((f) => (
          <div key={f.name} className="flex justify-between gap-2 text-muted">
            <span className="truncate">{f.name.split(" (")[0].replace(" + trader", "")}</span>
            <span className={f.ok ? "" : "text-[#f59e0b]"}>{ago(f.age_s)}</span>
          </div>
        ))}
        {svcBad.map(([s, st]) => <div key={s} className="text-neg">{s}: {st}</div>)}
      </div>
    </aside>
  );
}
