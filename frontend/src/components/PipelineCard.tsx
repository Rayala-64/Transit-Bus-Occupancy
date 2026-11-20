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

/** For the operator and for the viva: is the data pipeline keeping up? */
export function PipelineCard() {
  const metrics = usePolling(() => api.metrics(), 5000, "pipeline");
  const data = metrics.data;
  const kafka = data?.kafka;
  const byPartition = kafka?.partitions ?? [];

  return (
    <section className="rounded-lg border border-line bg-surface p-4" aria-label="Data pipeline">
      <h2 className="mb-2 text-base font-semibold">Data pipeline</h2>
      {!data ? (
        <p className="text-sm text-muted">{metrics.error ?? "Loading…"}</p>
      ) : (
        <div className="space-y-3 text-sm">
          <div>
            <p className="font-medium">Stored in the database</p>
            {data.database.status === "down" ? (
              <p className="text-muted">The database cannot be reached.</p>
            ) : (
              <dl className="mt-1 grid grid-cols-2 gap-x-4 gap-y-0.5">
                {Object.entries(data.database.rows).map(([table, count]) => (
                  <div key={table} className="flex justify-between gap-2">
                    <dt className="text-muted">{ROW_LABELS[table] ?? table}</dt>
                    <dd className="font-medium">{count.toLocaleString()}</dd>
                  </div>
                ))}
              </dl>
            )}
          </div>
          <div>
            <p className="font-medium">Is Spark keeping up?</p>
            {kafka?.status === "ok" ? (
              <>
                <p className="text-muted">
                  {kafka.total_lag === 0 ? "Yes: Spark has processed every message." : `Spark is ${kafka.total_lag} messages behind (a short delay is normal).`}
                </p>
                <ul className="mt-1 space-y-0.5">
                  {byPartition.map((p) => (
                    <li key={`${p.topic}-${p.partition}`} className="flex justify-between text-muted">
                      <span>
                        {p.topic} · partition {p.partition}
                      </span>
                      <span className="font-medium text-ink">{p.lag ?? "?"} behind</span>
                    </li>
                  ))}
                </ul>
              </>
            ) : (
              <p className="text-muted">
                {kafka?.status === "no_checkpoint" ? "The streaming job has not run yet." : "The message broker cannot be reached, so the lag is unknown."}
              </p>
            )}
          </div>
          <p>
            <span className="font-medium">Rejected events:</span> <span className="text-muted">{data.quarantine_count} set aside because they were invalid.</span>
          </p>
        </div>
      )}
    </section>
  );
}
