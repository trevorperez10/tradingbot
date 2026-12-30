import type { Health } from "../types";
import { ago, isNum } from "../format";

const NAV = ["Overview", "Strategies", "Shadow Test", "Backtests", "Paper Trading", "Live Trading", "Markets", "Analytics", "Data", "Execution", "Risk"];
const ICON: Record<string, string> = {
  Overview: "M3 12l9-8 9 8M5 10v10h14V10", Strategies: "M4 6h16M4 12h10M4 18h6", "Shadow Test": "M7 7h13l-4-4M17 17H4l4 4", Backtests: "M12 8v4l3 2M21 12a9 9 0 11-18 0 9 9 0 0118 0",
  "Paper Trading": "M7 3h7l5 5v13H7zM14 3v5h5", "Live Trading": "M3 17l6-6 4 4 8-8", Markets: "M4 20V10M10 20V4M16 20v-7M22 20H2",
  Analytics: "M4 19h16M7 16V9M12 16V5M17 16v-4", Data: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zm0 0v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6",
  Execution: "M13 2L4 14h7l-1 8 9-12h-7z", Risk: "M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7z",
};

const DOT: Record<string, string> = { ok: "bg-pos", idle: "bg-muted", info: "bg-muted", stale: "bg-[#f59e0b]", down: "bg-neg", unknown: "bg-line" };
const GROUPS: [string, string][] = [["feed", "Feeds (heartbeat)"], ["data", "Data written"], ["service", "Services"], ["job", "Scheduled jobs"], ["strategy", "Strategies"]];

// Trading-system health from /api/overview. "Healthy" needs every required component confirmed ok: a component the API
// couldn't check is "unknown", never green. The API answering says nothing about the trading system.
const LINKS: Record<string, [string, string]> = { Overview: ["#/", "overview"], Strategies: ["#/research", "research"], "Shadow Test": ["#/hedged", "hedged"] };

export default function Sidebar({ health, apiError, route = "overview" }: { health: Health | undefined; apiError?: boolean; route?: string }) {
  const st = apiError ? "api" : health?.status ?? "none";
  const head: Record<string, [string, string]> = {
    healthy: ["System healthy", "text-pos"], degraded: ["Needs attention", "text-[#f59e0b]"], unknown: ["Health unknown", "text-muted"],
    api: ["API unreachable", "text-neg"], none: ["No status data", "text-muted"],
  };
  const [title, cls] = head[st];
  const comps = health?.components ?? [];
  return (
    <aside className="hidden lg:flex w-[208px] shrink-0 flex-col border-r border-line bg-[#0d121b]">
      <div className="flex items-center gap-2 px-4 py-4">
        <div className="grid h-7 w-7 place-items-center rounded-md bg-[#3b82f6]/20 text-[#60a5fa]">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M3 17l6-6 4 4 8-8" /></svg>
        </div>
        <div className="text-[14px] font-semibold">Tradingbot</div>
      </div>
      <nav className="px-2">
        {NAV.map((n) => {
          const link = LINKS[n];
          const active = link && (link[1] === route || (link[1] === "research" && (route === "paper" || route === "maker")));
          const icon = <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={ICON[n]} /></svg>;
          return link ? (
            <a key={n} href={link[0]} className={`mb-0.5 flex items-center gap-2.5 rounded-md px-3 py-2 text-[13px] ${active ? "bg-panel2 text-ink" : "text-muted hover:text-ink"}`}>
              {icon}{n === "Strategies" ? "Research" : n}
            </a>
          ) : (
            <div key={n} title="Not built yet" className="mb-0.5 flex cursor-not-allowed items-center gap-2.5 rounded-md px-3 py-2 text-[13px] text-muted/60">
              {icon}{n}
            </div>
          );
        })}
      </nav>
      <div className="m-3 mt-auto max-h-[60vh] overflow-y-auto rounded-lg border border-line bg-panel p-3 text-[11px]">
        <div className={`mb-1 flex items-center gap-2 font-semibold ${cls}`}>{title}</div>
        <div className="mb-2 text-[10px] text-muted">API: {apiError ? "not responding" : health ? "responding" : "—"}</div>
        {GROUPS.map(([g, label]) => {
          const cs = comps.filter((c) => c.group === g);
          if (!cs.length) return null;
          return (
            <div key={g} className="mb-2">
              <div className="label mb-0.5">{label}</div>
              {cs.map((c) => (
                <div key={c.name} className="flex items-center justify-between gap-2 text-muted"
                  title={[c.detail, c.last_error && `last: ${c.last_error}`, isNum(c.errors) && `${c.errors} errors since start`].filter(Boolean).join(" · ")}>
                  <span className="flex min-w-0 items-center gap-1.5">
                    <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${DOT[c.status]}`} />
                    <span className="truncate">{c.name.replace(": last order sent", "").replace(": last order", "").replace(": last trade", "")}</span>
                  </span>
                  <span className={`shrink-0 ${c.status === "stale" || c.status === "down" ? "text-[#f59e0b]" : ""}`}>
                    {c.status === "unknown" ? "?" : c.status === "down" ? "down" : c.status === "idle" ? "idle" : isNum(c.age_s) ? ago(c.age_s) : c.group === "strategy" && c.detail ? c.detail.split(" ")[0] : "—"}
                  </span>
                </div>
              ))}
            </div>
          );
        })}
      </div>
    </aside>
  );
}
