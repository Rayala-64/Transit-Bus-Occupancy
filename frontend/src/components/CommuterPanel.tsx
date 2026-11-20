"use client";

import { api } from "@/lib/api";
import { isComplete, type TripSelection } from "@/lib/selection";
import { usePolling } from "@/lib/usePolling";
import type { Route } from "@/types/transit";
import { BusRow } from "./BusRow";
import { TripPicker } from "./TripPicker";

interface Props {
  routes: Route[];
  selection: TripSelection;
  onSelection: (selection: TripSelection) => void;
  selectedBusId: string | null;
  onSelectBus: (vehicleId: string) => void;
}

/** The commuter's side panel: pick a trip, then see the buses you can catch and the ones already ahead of you. */
export function CommuterPanel({ routes, selection, onSelection, selectedBusId, onSelectBus }: Props) {
  const complete = isComplete(selection);
  const key = complete ? `${selection.routeId}|${selection.directionId}|${selection.fromSeq}|${selection.toSeq}` : null;
  const trip = usePolling(
    () => (complete ? api.trip(selection.routeId, selection.directionId, selection.fromSeq, selection.toSeq) : Promise.reject(new Error("incomplete"))),
    3000,
    key,
  );

  return (
    <div className="space-y-4">
      <TripPicker routes={routes} selection={selection} onChange={onSelection} />

      {!complete && (
        <p className="rounded-md bg-accent-soft p-3 text-sm">
          Choose a bus route, then the stop where you get on and the stop where you get off. The map will show your stretch of the route and the buses on it.
        </p>
      )}

      {complete && trip.error && !trip.data && <p className="rounded-md border border-line bg-surface p-3 text-sm">{trip.error}</p>}
      {complete && trip.loading && !trip.data && <p className="text-sm text-muted">Looking for buses…</p>}

      {complete && trip.data && (
        <>
          <section aria-label="Buses you can catch" className="space-y-2">
            <h2 className="text-base font-semibold">
              Coming to {trip.data.from_stop.name} <span className="font-normal text-muted">({trip.data.approaching.length})</span>
            </h2>
            <p className="text-sm text-muted">These buses have not reached your stop yet, so you can catch them. Nearest first.</p>
            {trip.data.approaching.length === 0 ? (
              <p className="text-sm text-muted">No bus is approaching right now.</p>
            ) : (
              trip.data.approaching.map(({ bus, stops_away }) => (
                <BusRow
                  key={bus.vehicle_id}
                  bus={bus}
                  selected={bus.vehicle_id === selectedBusId}
                  onSelect={onSelectBus}
                  note={`${stops_away} ${stops_away === 1 ? "stop" : "stops"} before you, at ${bus.current_stop_name ?? bus.current_stop_id}`}
                />
              ))
            )}
          </section>

          <section aria-label="Buses already ahead" className="space-y-2">
            <h2 className="text-base font-semibold">
              Already ahead of you <span className="font-normal text-muted">({trip.data.buses_on_leg.length})</span>
            </h2>
            <p className="text-sm text-muted">
              These buses have left {trip.data.from_stop.name} and are on the way to {trip.data.to_stop.name}. You cannot catch them, but they show how crowded the stretch is.
            </p>
            {trip.data.buses_on_leg.length === 0 ? (
              <p className="text-sm text-muted">No bus is on the stretch right now.</p>
            ) : (
              trip.data.buses_on_leg.map((bus) => <BusRow key={bus.vehicle_id} bus={bus} selected={bus.vehicle_id === selectedBusId} onSelect={onSelectBus} />)
            )}
            <p className="text-xs text-muted">Positions and how full each bus is. Arrival times are not available yet.</p>
          </section>
        </>
      )}
    </div>
  );
}
