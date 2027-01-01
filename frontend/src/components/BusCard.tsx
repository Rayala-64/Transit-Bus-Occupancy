"use client";

import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { adviceText, busLabel, delayText, levelColor } from "@/lib/crowding";
import { api } from "@/lib/api";
import { buildChartRows } from "@/lib/chart";
import { usePolling } from "@/lib/usePolling";
import type { Bus } from "@/types/transit";
import { LevelPill } from "./LevelPill";

/** Details of one selected bus. The numbers at the top come from the live feed; the chart is fetched every 5 seconds. */
export function BusCard({ vehicleId, liveBus, onClose }: { vehicleId: string; liveBus: Bus | undefined; onClose: () => void }) {
  const detail = usePolling(() => api.vehicle(vehicleId), 5000, vehicleId);
  const bus = liveBus ?? detail.data?.bus;
  const rows = detail.data ? buildChartRows(detail.data) : [];

  return (
    <section className="rounded-lg border border-line bg-surface p-4" aria-label={`Bus ${vehicleId}`}>
      <div className="mb-3 flex items-start justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold">Bus {busLabel(vehicleId)}</h2>
          {bus && <p className="text-sm text-muted">Route {bus.route_name}</p>}
        </div>
        <button onClick={onClose} className="rounded px-2 py-1 text-sm text-muted hover:bg-bg" aria-label="Close bus details">
          Close
        </button>
      </div>

      {!bus ? (
        <p className="text-sm text-muted">{detail.error ?? "Loading…"}</p>
      ) : (
        <>
          <p className="mb-3 text-sm">{adviceText(bus)}</p>
          <div className="mb-3 h-2 overflow-hidden rounded-full bg-bg" aria-hidden>
            <div className="h-full rounded-full" style={{ width: `${Math.min(bus.occupancy_pct ?? 0, 100)}%`, backgroundColor: levelColor(bus.crowding_level) }} />
          </div>
          <dl className="mb-4 grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
            <div>
              <dt className="text-muted">Passengers now</dt>
              <dd className="font-medium">{bus.current_occupancy === null ? "no data yet" : `${bus.current_occupancy} of ${bus.capacity ?? "?"}`}</dd>
            </div>
            <div>
              <dt className="text-muted">Load now</dt>
              <dd>
                <LevelPill level={bus.crowding_level} pct={bus.occupancy_pct} withWord />
              </dd>
            </div>
            <div>
              <dt className="text-muted">Forecast at next stop</dt>
              <dd>
                <LevelPill level={bus.predicted_crowding_level} pct={bus.predicted_occupancy_pct} />
              </dd>
            </div>
            <div>
              <dt className="text-muted">Next stop</dt>
              <dd className="font-medium">{bus.next_stop_name ?? "end of route"}</dd>
            </div>
            <div>
              <dt className="text-muted">Last stop</dt>
              <dd className="font-medium">{bus.current_stop_name ?? bus.current_stop_id}</dd>
            </div>
            <div>
              <dt className="text-muted">Speed · timing</dt>
              <dd className="font-medium">
                {Math.round(bus.speed_kmph)} km/h · {delayText(bus.delay_sec)}
              </dd>
            </div>
          </dl>

          <h3 className="mb-1 text-sm font-medium">Load at recent stops</h3>
          {rows.length === 0 ? (
            <p className="text-sm text-muted">{detail.loading ? "Loading…" : "The chart appears after the bus has stopped at a few stops."}</p>
          ) : (
            <div className="h-48">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: -20 }}>
                  <CartesianGrid stroke="var(--color-line)" vertical={false} />
                  <XAxis dataKey="stop" tick={{ fontSize: 11 }} interval="preserveStartEnd" tickFormatter={(name: string) => (name.length > 10 ? name.slice(0, 9) + "…" : name)} />
                  <YAxis domain={[0, 100]} tick={{ fontSize: 11 }} unit="%" />
                  <Tooltip formatter={(value) => (typeof value === "number" ? `${Math.round(value)}%` : String(value))} />
                  <ReferenceLine y={85} stroke="#dc2626" strokeDasharray="4 4" label={{ value: "very crowded", fontSize: 10, fill: "#dc2626", position: "insideTopLeft" }} />
                  <Line name="Actual load" dataKey="actual" stroke="var(--color-accent)" strokeWidth={2} dot={{ r: 3 }} connectNulls isAnimationActive={false} />
                  <Line name="Forecast" dataKey="forecast" stroke="var(--chart-cyan)" strokeWidth={2} strokeDasharray="5 4" dot={{ r: 3 }} connectNulls isAnimationActive={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
          <p className="mt-1 text-xs text-muted">Solid line: counted load. Dashed line: forecast made one stop ahead.</p>
        </>
      )}
    </section>
  );
}
