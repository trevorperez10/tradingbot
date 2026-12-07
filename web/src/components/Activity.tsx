import { useState } from "react";
import { Badge, Empty, Panel, Tabs } from "./ui";
import { utc } from "../format";
import type { Overview } from "../types";

type K = "all" | "order" | "settlement" | "warn";
const LEVEL = { info: "text-muted", warn: "text-[#f59e0b]", error: "text-neg" } as const;

export default function Activity({ o }: { o: Overview }) {
  const [k, setK] = useState<K>("all");
  const rows = o.activity.filter((a) => k === "all" || (k === "warn" ? a.level !== "info" : a.kind === k));
  return (
    <Panel title="Activity log" right={<Tabs value={k} onChange={setK} options={[{ key: "all", label: "All" }, { key: "order", label: "Orders" }, { key: "settlement", label: "Settlements" }, { key: "warn", label: "Warnings & errors" }]} />}>
      {!rows.length ? <Empty>Nothing in the last 3 days.</Empty> : (
        <div className="max-h-[300px] overflow-auto">
          <table className="t">
            <tbody>
              {rows.map((a, i) => (
                <tr key={i}>
                  <td className="num text-muted">{utc(a.ts)}</td>
                  <td>{a.mode === "live" ? <Badge ev="real" small /> : a.mode === "shadow" ? <Badge ev="shadow" small /> : <span className="text-[10px] text-muted">{a.source}</span>}</td>
                  <td className="max-w-[200px] truncate" title={a.title ?? ""}>{a.title ?? a.source}</td>
                  <td className={`max-w-[420px] truncate ${LEVEL[a.level]}`} title={a.message}>{a.message}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
