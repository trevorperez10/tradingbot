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

// Research pages: fetched once on mount, refreshed every 5 minutes (the paper account is rebuilt about every 5 minutes).
export function useJson<T>(url: string, refreshMs = 300000) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    const load = async () => {
      try {
        const r = await fetch(url);
        if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
        const j = (await r.json()) as T;
        if (live) { setData(j); setError(null); }
      } catch (e) {
        if (live) setError(String(e));
      }
    };
    load();
    const t = setInterval(load, refreshMs);
    return () => { live = false; clearInterval(t); };
  }, [url, refreshMs]);
  return { data, error };
}
