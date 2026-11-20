import { delayText } from "@/lib/crowding";
import type { Bus, Route } from "@/types/transit";
import { BusRow } from "./BusRow";

/** Fullest buses first, so the ones that need attention are at the top. Buses with no passenger count yet go last. */
export function sortByLoad(buses: Bus[]): Bus[] {
  return [...buses].sort((a, b) => (b.occupancy_pct ?? -1) - (a.occupancy_pct ?? -1) || a.vehicle_id.localeCompare(b.vehicle_id));
}

export function FleetList({
  routes, buses, routeFilter, onRouteFilter, selectedBusId, onSelectBus,
}: {
  routes: Route[];
  buses: Bus[];
  routeFilter: string | null;
  onRouteFilter: (routeId: string | null) => void;
  selectedBusId: string | null;
  onSelectBus: (vehicleId: string) => void;
}) {
  const shown = sortByLoad(routeFilter ? buses.filter((b) => b.route_id === routeFilter) : buses);
  const tabs: { id: string | null; label: string }[] = [{ id: null, label: "All routes" }, ...routes.map((r) => ({ id: r.route_id, label: r.short_name }))];

  return (
    <section className="space-y-2 rounded-lg border border-line bg-surface p-4" aria-label="Fleet">
      <h2 className="text-base font-semibold">
        Fleet <span className="font-normal text-muted">({shown.length} buses, fullest first)</span>
      </h2>
      <div className="flex flex-wrap gap-1" role="tablist" aria-label="Filter by route">
        {tabs.map((tab) => (
          <button
            key={tab.label}
            role="tab"
            aria-selected={routeFilter === tab.id}
            onClick={() => onRouteFilter(tab.id)}
            className={`rounded-md px-2.5 py-1 text-sm ${routeFilter === tab.id ? "bg-accent text-white" : "border border-line text-muted hover:bg-bg"}`}
          >
            {tab.label}
          </button>
        ))}
      </div>
      {shown.length === 0 ? (
        <p className="text-sm text-muted">No buses are reporting. Start the simulator and the streaming job to see them here.</p>
      ) : (
        <div className="max-h-96 space-y-1 overflow-y-auto">
          {shown.map((bus) => (
            <BusRow
              key={bus.vehicle_id}
              bus={bus}
              selected={bus.vehicle_id === selectedBusId}
              onSelect={onSelectBus}
              note={`${bus.current_stop_name ?? bus.current_stop_id} · ${delayText(bus.delay_sec)}`}
            />
          ))}
        </div>
      )}
    </section>
  );
}
