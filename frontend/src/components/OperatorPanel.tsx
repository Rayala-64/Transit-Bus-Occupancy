"use client";

import type { LiveState } from "@/store/liveFleet";
import type { Route } from "@/types/transit";
import { ActionLog } from "./ActionLog";
import { AlertFeed } from "./AlertFeed";
import { FleetList } from "./FleetList";
import { RouteSummary } from "./RouteSummary";

interface Props {
  routes: Route[];
  live: LiveState;
  routeFilter: string | null;
  onRouteFilter: (routeId: string | null) => void;
  selectedBusId: string | null;
  onSelectBus: (vehicleId: string) => void;
}

/** The operator's side panel, top to bottom: what needs attention (alerts), the fleet, the chosen route, and the action log.
 *  Pipeline health lives on its own page (/pipeline, the "Pipeline" link in the header). */
export function OperatorPanel({ routes, live, routeFilter, onRouteFilter, selectedBusId, onSelectBus }: Props) {
  const route = routes.find((r) => r.route_id === routeFilter);
  return (
    <div className="space-y-4">
      <AlertFeed alerts={live.alerts} onSelectBus={onSelectBus} selectedBusId={selectedBusId} />
      <FleetList routes={routes} buses={Object.values(live.buses)} routeFilter={routeFilter} onRouteFilter={onRouteFilter} selectedBusId={selectedBusId} onSelectBus={onSelectBus} />
      {route && <RouteSummary routeId={route.route_id} routeName={route.short_name} />}
      <ActionLog />
    </div>
  );
}
