import type { ToolTraceItem } from "@/types/transit";

const TOOL_LABEL: Record<string, string> = {
  get_route_corridor_info: "Looked up the route and stops",
  compare_upcoming_buses_at_stop: "Compared the next buses at the stop",
  analyze_occupancy_and_predictions: "Checked load and forecast",
  analyze_headway_and_delays: "Checked spacing and delays",
  get_active_operational_alerts: "Read the crowding alerts",
  propose_fleet_intervention: "Proposed an action for approval",
};

function argsText(args: Record<string, unknown>): string {
  const parts = Object.entries(args).filter(([, value]) => value !== null && value !== undefined && value !== "").map(([key, value]) => `${key.replace(/_/g, " ")}: ${String(value)}`);
  return parts.length ? parts.join(", ") : "no details";
}

export function ToolObservation({ trace }: { trace: ToolTraceItem }) {
  return <div className="min-w-0">
    <p className="font-medium">{TOOL_LABEL[trace.tool] ?? trace.tool}</p>
    <p className="break-all text-xs text-muted">{trace.tool}({argsText(trace.args)})</p>
    <pre className="mt-1 max-h-48 overflow-auto rounded border border-line bg-surface p-2 text-xs" aria-label="Tool observation">{JSON.stringify(trace.output, null, 2)}</pre>
  </div>;
}

/** Shows which data the answer was built from. This is what lets a reader check that the assistant did not make anything up. */
export function ToolTrace({ traces }: { traces: ToolTraceItem[] }) {
  if (traces.length === 0) return <p className="mt-1 text-xs text-muted">No data was looked up for this answer.</p>;
  return (
    <details className="mt-2 rounded-md border border-line bg-bg text-sm">
      <summary className="cursor-pointer select-none px-2 py-1 font-medium">
        How I got this answer <span className="font-normal text-muted">({traces.length} {traces.length === 1 ? "lookup" : "lookups"})</span>
      </summary>
      <ol className="space-y-2 border-t border-line p-2">
        {traces.map((trace, index) => (
          <li key={`${trace.tool}-${index}`}>
            <ToolObservation trace={trace} />
          </li>
        ))}
      </ol>
    </details>
  );
}
