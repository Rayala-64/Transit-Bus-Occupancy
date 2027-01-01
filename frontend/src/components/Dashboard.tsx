"use client";

import dynamic from "next/dynamic";
import { useCallback, useEffect, useState } from "react";

import { api } from "@/lib/api";
import { busesForSelection, EMPTY_SELECTION, isComplete, type TripSelection } from "@/lib/selection";
import { useLiveFleet } from "@/store/liveFleet";
import type { Route } from "@/types/transit";
import { BusCard } from "./BusCard";
import { CommuterPanel } from "./CommuterPanel";
import { AssistantDrawer } from "./AssistantDrawer";
import { Header, type View } from "./Header";
import { OperatorPanel } from "./OperatorPanel";
import { SummaryTiles } from "./SummaryTiles";
import { connectionSummary } from "./StatusBar";

// Leaflet needs the browser, so the map is loaded on the client only.
const TransitMap = dynamic(() => import("./TransitMap"), { ssr: false, loading: () => <div className="grid h-full place-items-center text-muted">Loading map…</div> });

export function Dashboard({ email, view }: { email: string; view: View }) {
  const live = useLiveFleet();
  const [routes, setRoutes] = useState<Route[]>([]);
  const [routesError, setRoutesError] = useState<string | null>(null);
  const [selection, setSelection] = useState<TripSelection>(EMPTY_SELECTION);
  const [routeFilter, setRouteFilter] = useState<string | null>(null);
  const [selectedBusId, setSelectedBusId] = useState<string | null>(null);
  const [assistantOpen, setAssistantOpen] = useState(false);

  const loadRoutes = useCallback(() => {
    setRoutesError(null);
    api.routes().then(setRoutes).catch((error: Error) => setRoutesError(error.message));
  }, []);
  useEffect(loadRoutes, [loadRoutes]);

  const allBuses = Object.values(live.buses);
  const mapBuses = view === "commuter" ? busesForSelection(allBuses, selection) : routeFilter ? allBuses.filter((b) => b.route_id === routeFilter) : allBuses;

  return (
    <div className="flex h-screen flex-col">
      <Header email={email} view={view} live={live} onOpenAssistant={() => setAssistantOpen(true)} />

      {live.connection === "closed" && (
        <p className="border-b border-line bg-warn-soft px-4 py-2 text-sm" role="alert">
          The connection to the server was lost. The screen shows the last data received and will update again when the server is back.
        </p>
      )}

      <main className="grid min-h-0 flex-1 grid-rows-[50%_1fr] md:grid-cols-[min(400px,47vw)_1fr] md:grid-rows-1">
        <aside className="space-y-4 overflow-y-auto border-r border-line p-4" aria-label={view === "commuter" ? "Trip planner" : "Operations panel"}>
          {view === "operator" && (
            <SummaryTiles
              buses={mapBuses}
              routeName={routes.find((route) => route.route_id === routeFilter)?.short_name ?? routeFilter}
            />
          )}
          {selectedBusId && <BusCard vehicleId={selectedBusId} liveBus={live.buses[selectedBusId]} onClose={() => setSelectedBusId(null)} />}

          {routesError ? (
            <div className="rounded-md border border-line bg-surface p-3 text-sm" role="alert">
              <p className="mb-2">{routesError}</p>
              <button onClick={loadRoutes} className="rounded-md border border-line px-3 py-1 hover:bg-bg">
                Try again
              </button>
            </div>
          ) : routes.length === 0 ? (
            <p className="text-sm text-muted">Loading routes…</p>
          ) : view === "commuter" ? (
            <CommuterPanel routes={routes} selection={selection} onSelection={setSelection}
              selectedBusId={selectedBusId} onSelectBus={setSelectedBusId} stale={connectionSummary(live).label !== "Live"} />
          ) : (
            <OperatorPanel routes={routes} live={live} routeFilter={routeFilter} onRouteFilter={setRouteFilter} selectedBusId={selectedBusId} onSelectBus={setSelectedBusId} />
          )}
        </aside>

        <div className="relative min-h-0" aria-label="Map">
          <TransitMap
            routes={routes}
            buses={mapBuses}
            selection={view === "commuter" ? selection : EMPTY_SELECTION}
            highlightRouteId={view === "operator" ? routeFilter : isComplete(selection) ? null : selection.routeId}
            selectedBusId={selectedBusId}
            onSelectBus={setSelectedBusId}
          />
          <Legend />
        </div>
      </main>

      <AssistantDrawer open={assistantOpen} role={view} onClose={() => setAssistantOpen(false)} />
    </div>
  );
}

function Legend() {
  const items = [
    { color: "#16a34a", text: "Under 50% full" },
    { color: "#d97706", text: "50–84% full" },
    { color: "#dc2626", text: "85% or more" },
    { color: "#94a3b8", text: "No count yet" },
  ];
  return (
    <div className="absolute bottom-6 left-3 z-[500] rounded-md border border-line bg-surface px-3 py-2 text-sm shadow-sm" aria-label="Map legend">
      <p className="mb-1 font-medium">Bus colour: how full it is</p>
      <ul className="space-y-0.5">
        {items.map((item) => (
          <li key={item.text} className="flex items-center gap-2">
            <span className="inline-block h-3 w-3 rounded-full" style={{ backgroundColor: item.color }} aria-hidden />
            {item.text}
          </li>
        ))}
      </ul>
    </div>
  );
}
