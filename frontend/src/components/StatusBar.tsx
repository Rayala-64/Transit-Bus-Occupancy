import type { LiveState } from "@/store/liveFleet";

const STALE_AFTER_SEC = 20; // no new bus events for this long: the simulator or Spark is probably stopped

export function connectionSummary(live: LiveState): { label: string; detail: string; color: string } {
  if (live.connection !== "open") {
    return {
      label: live.connection === "connecting" ? "Connecting" : "Offline",
      detail: live.connection === "connecting" ? "Reaching the server…" : "Cannot reach the server. Retrying automatically.",
      color: live.connection === "connecting" ? "#d97706" : "#dc2626",
    };
  }
  if (live.status?.db === "down") return { label: "Database down", detail: "The server is running but cannot read the database.", color: "#dc2626" };
  if (live.status && live.status.data_age_sec > STALE_AFTER_SEC) {
    return { label: "No new data", detail: `No new bus events for ${Math.round(live.status.data_age_sec)} s. Is the simulator running?`, color: "#d97706" };
  }
  return { label: "Live", detail: "Receiving bus events", color: "#16a34a" };
}

export function StatusBar({ live }: { live: LiveState }) {
  const summary = connectionSummary(live);
  const buses = live.status?.buses_reporting ?? Object.keys(live.buses).length;
  return (
    <div className="flex items-center gap-4 text-sm" role="status" aria-live="polite">
      <span className="inline-flex items-center gap-2" title={summary.detail}>
        <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ backgroundColor: summary.color }} aria-hidden />
        <span className="font-medium">{summary.label}</span>
      </span>
      <span className="text-muted">{buses} buses reporting</span>
    </div>
  );
}
