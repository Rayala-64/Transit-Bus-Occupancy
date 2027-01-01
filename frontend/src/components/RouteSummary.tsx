"use client";

import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { api } from "@/lib/api";
import { usePolling } from "@/lib/usePolling";
import { localTime } from "@/lib/localTime";

/** Five-minute summaries of one route: how full its buses were on average, and how many people got on and off. */
export function RouteSummary({ routeId, routeName }: { routeId: string; routeName: string }) {
  const analytics = usePolling(() => api.analytics(routeId, 12), 10_000, routeId);
  const windows = analytics.data?.windows ?? [];
  const rows = windows.map((w) => ({ time: localTime(w.window_start), load: Math.round(w.avg_occupancy_pct), on: w.total_boardings, off: w.total_alightings }));
  const boardings = windows.reduce((sum, w) => sum + w.total_boardings, 0);
  const alightings = windows.reduce((sum, w) => sum + w.total_alightings, 0);

  return (
    <section className="rounded-lg border border-line bg-surface p-4" aria-label={`Route ${routeName} summary`}>
      <h2 className="mb-1 text-base font-semibold">Route {routeName}: last hour</h2>
      {rows.length === 0 ? (
        <p className="text-sm text-muted">{analytics.error ?? (analytics.loading ? "Loading…" : "No five-minute summaries yet for this route.")}</p>
      ) : (
        <>
          <p className="mb-2 text-sm text-muted">
            {boardings} people got on and {alightings} got off in these {rows.length} windows of 5 minutes.
          </p>
          <div className="h-40">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={rows} margin={{ top: 4, right: 4, bottom: 0, left: -20 }}>
                <CartesianGrid stroke="var(--color-line)" vertical={false} />
                <XAxis dataKey="time" tick={{ fontSize: 11 }} />
                <YAxis domain={[0, 100]} tick={{ fontSize: 11 }} unit="%" />
                <Tooltip formatter={(value, name) => (name === "load" ? [`${value}%`, "Average load"] : [value, String(name)])} />
                <Bar dataKey="load" fill="#8b5cf6" isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <p className="text-xs text-muted">Average load of the route&apos;s buses in 5-minute intervals (local time).</p>
        </>
      )}
    </section>
  );
}
