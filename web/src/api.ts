import { useEffect, useState } from "react";
import type { Overview, RangeKey } from "./types";

export function useOverview(range: RangeKey, refreshMs = 30000) {
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    let live = true;
    const load = async () => {
      setLoading(true);
      try {
        const r = await fetch(`/api/overview?range=${range}`);
        if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
        const j = (await r.json()) as Overview;
        if (live) { setData(j); setError(null); }
      } catch (e) {
        if (live) setError(String(e));
      } finally {
        if (live) setLoading(false);
      }
    };
    load();
    const t = setInterval(load, refreshMs);
    return () => { live = false; clearInterval(t); };
  }, [range, refreshMs]);
  return { data, error, loading };
}
