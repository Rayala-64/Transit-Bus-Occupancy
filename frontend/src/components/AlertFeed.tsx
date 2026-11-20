import { busLabel } from "@/lib/crowding";
import type { Alert } from "@/types/transit";

/** "2026-11-09T08:12:05Z" -> "08:12". Times in this system are the simulator's clock, not the computer's. */
export function simClock(iso: string): string {
  return iso.length >= 16 ? iso.slice(11, 16) : iso;
}

export function alertSentence(alert: Alert): string {
  const where = alert.stop_name ?? alert.stop_id;
  return alert.alert_type === "PREDICTED_OVERCROWDING"
    ? `Forecast to be ${Math.round(alert.predicted_occupancy_pct ?? alert.occupancy_pct)}% full after ${where}`
    : `${Math.round(alert.occupancy_pct)}% full at ${where}`;
}

export function AlertFeed({ alerts, onSelectBus, selectedBusId }: { alerts: Alert[]; onSelectBus: (vehicleId: string) => void; selectedBusId: string | null }) {
  return (
    <section className="rounded-lg border border-line bg-surface p-4" aria-label="Crowding alerts">
      <h2 className="mb-2 text-base font-semibold">
        Crowding alerts <span className="font-normal text-muted">({alerts.length})</span>
      </h2>
      {alerts.length === 0 ? (
        <p className="text-sm text-muted">No bus has become very crowded yet. New alerts appear here as they happen.</p>
      ) : (
        <ul className="max-h-60 space-y-1 overflow-y-auto">
          {alerts.map((alert) => (
            <li key={alert.alert_id}>
              <button
                onClick={() => onSelectBus(alert.vehicle_id)}
                className={`flex w-full items-start gap-3 rounded-md px-2 py-1.5 text-left text-sm hover:bg-bg ${alert.vehicle_id === selectedBusId ? "bg-accent-soft" : ""}`}
              >
                <span className="mt-1.5 inline-block h-2.5 w-2.5 shrink-0 rounded-full bg-[#dc2626]" aria-hidden />
                <span>
                  <span className="font-medium">
                    {busLabel(alert.vehicle_id)} · {alert.route_name ?? alert.route_id}
                  </span>
                  <span className="block text-muted">{alertSentence(alert)}</span>
                </span>
                <span className="ml-auto shrink-0 text-xs text-muted" title="Simulator clock">
                  {simClock(alert.created_at)}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
