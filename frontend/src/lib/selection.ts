import type { Bus, Direction, Route } from "@/types/transit";

/**
 * What the commuter has chosen: a route, then the stop where they get on (From) and the stop where they get off (To).
 * The direction of travel is NOT asked for: it follows from the two stops (the direction in which From comes before To).
 */
export interface TripSelection {
  routeId: string | null;
  fromName: string | null;
  toName: string | null;
  // worked out from the two stop names; null until both are chosen
  directionId: 0 | 1 | null;
  fromSeq: number | null;
  toSeq: number | null;
}

export const EMPTY_SELECTION: TripSelection = { routeId: null, fromName: null, toName: null, directionId: null, fromSeq: null, toSeq: null };

export function isComplete(selection: TripSelection): selection is TripSelection & { routeId: string; directionId: 0 | 1; fromSeq: number; toSeq: number } {
  return selection.routeId !== null && selection.directionId !== null && selection.fromSeq !== null && selection.toSeq !== null && selection.fromSeq < selection.toSeq;
}

export function legOf(routes: Route[], selection: TripSelection): Direction | null {
  const route = routes.find((r) => r.route_id === selection.routeId);
  return route?.directions.find((d) => d.direction_id === selection.directionId) ?? null;
}

const byName = (a: string, b: string) => a.localeCompare(b);

/** Every stop name on the route (both directions), A to Z, so a stop is easy to find in a long list. */
export function stopNames(route: Route): string[] {
  return [...new Set(route.directions.flatMap((d) => d.stops.map((s) => s.name)))].sort(byName);
}

/** Stops you can travel to from `fromName` without changing direction: those that come after it in at least one direction. */
export function destinationNames(route: Route, fromName: string): string[] {
  const names = new Set<string>();
  for (const direction of route.directions) {
    const start = direction.stops.findIndex((s) => s.name === fromName);
    if (start >= 0) direction.stops.slice(start + 1).forEach((s) => names.add(s.name));
  }
  names.delete(fromName);
  return [...names].sort(byName);
}

/** The direction (and stop numbers) in which `fromName` comes before `toName`, or null if there is none. */
export function resolveLeg(route: Route, fromName: string, toName: string): { directionId: 0 | 1; fromSeq: number; toSeq: number } | null {
  for (const direction of route.directions) {
    const from = direction.stops.find((s) => s.name === fromName);
    if (!from) continue;
    const to = direction.stops.find((s) => s.name === toName && s.sequence > from.sequence);
    if (to) return { directionId: direction.direction_id, fromSeq: from.sequence, toSeq: to.sequence };
  }
  return null;
}

export function chooseRoute(routeId: string | null): TripSelection {
  return { ...EMPTY_SELECTION, routeId };
}

/** Choosing a new From keeps the To only while it is still reachable from there. */
export function chooseFrom(routes: Route[], current: TripSelection, fromName: string | null): TripSelection {
  const route = routes.find((r) => r.route_id === current.routeId);
  if (!route || fromName === null) return { ...EMPTY_SELECTION, routeId: current.routeId };
  const keepTo = current.toName !== null && destinationNames(route, fromName).includes(current.toName) ? current.toName : null;
  return withLeg(route, { ...current, fromName, toName: keepTo });
}

export function chooseTo(routes: Route[], current: TripSelection, toName: string | null): TripSelection {
  const route = routes.find((r) => r.route_id === current.routeId);
  if (!route || current.fromName === null) return current;
  return withLeg(route, { ...current, toName });
}

function withLeg(route: Route, selection: TripSelection): TripSelection {
  const leg = selection.fromName && selection.toName ? resolveLeg(route, selection.fromName, selection.toName) : null;
  return { ...selection, directionId: leg?.directionId ?? null, fromSeq: leg?.fromSeq ?? null, toSeq: leg?.toSeq ?? null };
}

/** The buses a commuter should see on the map: only the chosen route (and, once known, direction). */
export function busesForSelection(buses: Bus[], selection: TripSelection): Bus[] {
  if (selection.routeId === null) return buses;
  return buses.filter((bus) => bus.route_id === selection.routeId && (selection.directionId === null || bus.direction_id === selection.directionId));
}
