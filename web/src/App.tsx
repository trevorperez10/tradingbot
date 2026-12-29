import { useEffect, useState } from "react";
import { useOverview } from "./api";
import Activity from "./components/Activity";
import Execution from "./components/Execution";
import Kpis from "./components/Kpis";
import Markets from "./components/Markets";
import Performance from "./components/Performance";
import Prematch from "./components/Prematch";
import Risk from "./components/Risk";
import Sidebar from "./components/Sidebar";
import Strategies from "./components/Strategies";
import { Badge } from "./components/ui";
import { utc } from "./format";
import type { Evidence, RangeKey } from "./types";
import ExperimentsPage from "./pages/Experiments";
import PaperHoldPage from "./pages/PaperHold";
import MakerPage from "./pages/Maker";
import HedgedPage from "./pages/Hedged";

// Hash routes: #/ overview, #/research experiment table, #/research/pmus_paper_hold strategy detail, #/research/maker maker tests, #/hedged the hedged quoting shadow test.
function useRoute() {
  const [h, setH] = useState(window.location.hash || "#/");
  useEffect(() => {
    const f = () => setH(window.location.hash || "#/");
    window.addEventListener("hashchange", f);
    return () => window.removeEventListener("hashchange", f);
  }, []);
  return h;
}

const RANGES: { key: RangeKey; label: string }[] = [
  { key: "today", label: "Today" }, { key: "7d", label: "7D" }, { key: "30d", label: "30D" }, { key: "90d", label: "90D" }, { key: "all", label: "All time" },
];
const LEGEND: Evidence[] = ["real", "shadow", "paper", "price_log", "historical_backtest"];

export default function App() {
  const [range, setRange] = useState<RangeKey>("30d");
  const [book, setBook] = useState("pmus_real");
  const { data: o, error, loading } = useOverview(range);
  const route = useRoute();
  const page = route.startsWith("#/hedged") ? "hedged" : route.startsWith("#/research/pmus_paper_hold") ? "paper" : route.startsWith("#/research/maker") ? "maker" : route.startsWith("#/research") ? "research" : "overview";
  if (page !== "overview") {
    return (
      <div className="flex h-full">
        <Sidebar health={o?.health} apiError={!!error} route={page} />
        <main className="flex-1 overflow-y-auto">
          <header className="sticky top-0 z-10 border-b border-line bg-bg/95 px-6 py-3 backdrop-blur">
            <div className="text-[11px] text-muted">{page === "hedged" ? "Live prices, no orders sent" : <a href="#/research" className="hover:text-ink">Research</a>}{page === "paper" && " / Polymarket US in-play paper"}{page === "maker" && " / Maker tests"}</div>
            <h1 className="text-[18px] font-semibold">{page === "hedged" ? "Hedged quoting: shadow test" : page === "paper" ? "Strategy detail" : page === "maker" ? "Resting-order (maker) tests" : "Experiments"}</h1>
          </header>
          {page === "hedged" ? <HedgedPage /> : page === "paper" ? <PaperHoldPage /> : page === "maker" ? <MakerPage /> : <ExperimentsPage />}
        </main>
      </div>
    );
  }
  return (
    <div className="flex h-full">
      <Sidebar health={o?.health} apiError={!!error} route="overview" />
      <main className="flex-1 overflow-y-auto">
        <header className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-3 border-b border-line bg-bg/95 px-6 py-3 backdrop-blur">
          <div>
            <h1 className="text-[18px] font-semibold">Overview</h1>
            <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-muted">
              Evidence levels are kept apart: {LEGEND.map((e) => <Badge key={e} ev={e} small />)}
            </div>
          </div>
          <div className="flex items-center gap-3">
            <span className="text-[11px] text-muted">
              {error ? <span className="text-neg">API error: {error}</span> : o ? <>updated {utc(o.generated_ts, false)}{loading ? " · refreshing" : ""}</> : "loading…"}
            </span>
            <div className="flex rounded-md border border-line bg-panel p-0.5 text-[12px]">
              {RANGES.map((r) => (
                <button key={r.key} onClick={() => setRange(r.key)}
                  className={`rounded px-2.5 py-1 ${range === r.key ? "bg-[#3b82f6] text-white" : "text-muted hover:text-ink"}`}>{r.label}</button>
              ))}
            </div>
          </div>
        </header>
        {!o ? (
          <div className="p-10 text-center text-[13px] text-muted">{error ? "Could not load data from the API." : "Loading…"}</div>
        ) : (
          <div className="space-y-4 p-6">
            <Kpis o={o} book={book} setBook={setBook} />
            <div className="grid gap-4 xl:grid-cols-3">
              <div className="xl:col-span-2"><Performance o={o} /></div>
              <Risk o={o} />
            </div>
            <div className="grid gap-4 xl:grid-cols-3">
              <div className="xl:col-span-2"><Strategies o={o} /></div>
              <Execution o={o} />
            </div>
            <div className="grid gap-4 xl:grid-cols-3">
              <div className="xl:col-span-2"><Markets o={o} /></div>
              <Prematch o={o} />
            </div>
            <Activity o={o} />
          </div>
        )}
      </main>
    </div>
  );
}
