"use client";

import { api } from "@/lib/api";
import { usePolling } from "@/lib/usePolling";

const ROW_LABELS: Record<string, string> = {
  vehicle_telemetry: "GPS events",
  passenger_flow: "Passenger counts",
  occupancy_state: "Bus loads",
  predictions: "Forecasts",
  alerts: "Alerts",
  window_aggregate: "5-minute summaries",
};

/** Pipeline page: what Spark has stored in TimescaleDB, and how many invalid events it set aside.
 *  (Kafka lag is not repeated here: the topic tables on the same page already show it.) */
export function StoredDataCard() {
  const metrics = usePolling(() => api.metrics(), 5000, "stored-data");
  const data = metrics.data;

  return (
    <section className="rounded-lg border border-line bg-surface p-4 text-sm" aria-label="Stored in the database">
      <h3 className="text-base font-semibold">Stored in the database</h3>
      <p className="mb-2 text-xs text-muted">Rows Spark has written to TimescaleDB, per table</p>
      {!data ? (
        <p className="text-muted">{metrics.error ?? "Loading…"}</p>
      ) : (
        <div className="space-y-3">
          {data.database.status === "down" ? (
            <p className="text-muted">The database cannot be reached.</p>
          ) : (
            <dl className="grid grid-cols-2 gap-x-6 gap-y-0.5 md:grid-cols-3">
              {Object.entries(data.database.rows).map(([table, count]) => (
                <div key={table} className="flex justify-between gap-2">
                  <dt className="text-muted">{ROW_LABELS[table] ?? table}</dt>
                  <dd className="font-medium">{count.toLocaleString()}</dd>
                </div>
              ))}
            </dl>
          )}
          <p>
            <span className="font-medium">Rejected events:</span>{" "}
            <span className="text-muted">{data.quarantine_count.toLocaleString()} set aside because they were invalid.</span>
          </p>
        </div>
      )}
    </section>
  );
}
