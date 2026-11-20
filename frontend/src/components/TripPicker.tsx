import { chooseFrom, chooseRoute, chooseTo, destinationNames, EMPTY_SELECTION, isComplete, legOf, stopNames, type TripSelection } from "@/lib/selection";
import type { Route } from "@/types/transit";

const selectClass = "w-full rounded-md border border-line bg-surface px-2 py-1.5 text-sm disabled:cursor-not-allowed disabled:bg-bg disabled:text-muted";

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-sm font-medium">{label}</span>
      {children}
    </label>
  );
}

/** Three steps: the bus route, the stop where you get on, the stop where you get off. The direction follows from the two stops. */
export function TripPicker({ routes, selection, onChange }: { routes: Route[]; selection: TripSelection; onChange: (selection: TripSelection) => void }) {
  const route = routes.find((r) => r.route_id === selection.routeId);
  const leg = legOf(routes, selection);

  return (
    <section className="space-y-3 rounded-lg border border-line bg-surface p-4" aria-label="Plan your trip">
      <div className="flex items-center justify-between">
        <h2 className="text-base font-semibold">Plan your trip</h2>
        {selection.routeId !== null && (
          <button onClick={() => onChange(EMPTY_SELECTION)} className="rounded px-2 py-1 text-sm text-muted hover:bg-bg">
            Start again
          </button>
        )}
      </div>

      <Field label="Bus route">
        <select className={selectClass} value={selection.routeId ?? ""} onChange={(e) => onChange(chooseRoute(e.target.value || null))}>
          <option value="">Choose a route</option>
          {routes.map((r) => (
            <option key={r.route_id} value={r.route_id}>
              {r.short_name}
              {r.long_name ? ` · ${r.long_name}` : ""}
            </option>
          ))}
        </select>
      </Field>

      <Field label="Where you get on (From)">
        <select className={selectClass} disabled={!route} value={selection.fromName ?? ""} onChange={(e) => onChange(chooseFrom(routes, selection, e.target.value || null))}>
          <option value="">{route ? "Choose a stop" : "Choose a route first"}</option>
          {route && stopNames(route).map((name) => <option key={name} value={name}>{name}</option>)}
        </select>
      </Field>

      <Field label="Where you get off (To)">
        <select className={selectClass} disabled={!selection.fromName} value={selection.toName ?? ""} onChange={(e) => onChange(chooseTo(routes, selection, e.target.value || null))}>
          <option value="">{selection.fromName ? "Choose a stop" : "Choose where you get on first"}</option>
          {route && selection.fromName && destinationNames(route, selection.fromName).map((name) => <option key={name} value={name}>{name}</option>)}
        </select>
      </Field>

      {isComplete(selection) && leg && (
        <p className="text-sm text-muted">
          Buses on this trip are heading towards <span className="font-medium text-ink">{leg.headsign ?? "the end of the line"}</span>.
        </p>
      )}
    </section>
  );
}
