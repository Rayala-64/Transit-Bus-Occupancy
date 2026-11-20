import { describe, expect, it } from "vitest";

import { makeBus } from "@/test/fixtures";
import type { Direction, Route, Stop } from "@/types/transit";
import { busesForSelection, chooseFrom, chooseRoute, chooseTo, destinationNames, EMPTY_SELECTION, isComplete, resolveLeg, stopNames } from "./selection";

const stop = (sequence: number, name: string): Stop => ({ sequence, stop_id: `${name}-${sequence}`, name, lat: 0, lon: 0, cum_dist_m: sequence * 100 });
const leg = (id: 0 | 1, names: string[]): Direction => ({ direction_id: id, headsign: names[names.length - 1], shape_id: `s${id}`, polyline: [], stops: names.map((n, i) => stop(i + 1, n)) });

// Direction 0 runs A B C D E; direction 1 runs back E D X B A (X exists only on the way back).
const ROUTE: Route = { route_id: "1097", short_name: "V-335E", long_name: null, directions: [leg(0, ["A", "B", "C", "D", "E"]), leg(1, ["E", "D", "X", "B", "A"])] };
const ROUTES = [ROUTE];

describe("stop lists", () => {
  it("lists every stop name of the route once, A to Z", () => {
    expect(stopNames(ROUTE)).toEqual(["A", "B", "C", "D", "E", "X"]);
  });
  it("offers only stops that come after From in some direction", () => {
    expect(destinationNames(ROUTE, "A")).toEqual(["B", "C", "D", "E"]); // A ends the way back, so X (only on the way back) is not offered
    expect(destinationNames(ROUTE, "C")).toEqual(["D", "E"]); // C is only on the way out
    expect(destinationNames(ROUTE, "X")).toEqual(["A", "B"]);
  });
});

describe("working out the direction from the two stops", () => {
  it("finds the direction in which From comes before To, with the stop numbers", () => {
    expect(resolveLeg(ROUTE, "B", "D")).toEqual({ directionId: 0, fromSeq: 2, toSeq: 4 });
    expect(resolveLeg(ROUTE, "D", "B")).toEqual({ directionId: 1, fromSeq: 2, toSeq: 4 });
    expect(resolveLeg(ROUTE, "X", "B")).toEqual({ directionId: 1, fromSeq: 3, toSeq: 4 });
  });
  it("is null when there is no such direction", () => {
    expect(resolveLeg(ROUTE, "C", "B")).toBeNull();
    expect(resolveLeg(ROUTE, "B", "B")).toBeNull();
    expect(resolveLeg(ROUTE, "C", "Nowhere")).toBeNull();
  });
});

describe("choosing a trip", () => {
  it("is complete only after route, From and To are chosen", () => {
    const route = chooseRoute("1097");
    expect(isComplete(route)).toBe(false);
    const from = chooseFrom(ROUTES, route, "B");
    expect(isComplete(from)).toBe(false);
    const trip = chooseTo(ROUTES, from, "D");
    expect(isComplete(trip)).toBe(true);
    expect(trip).toMatchObject({ directionId: 0, fromSeq: 2, toSeq: 4 });
  });
  it("changing the route starts over", () => {
    const trip = chooseTo(ROUTES, chooseFrom(ROUTES, chooseRoute("1097"), "B"), "D");
    expect(chooseRoute("1066")).toEqual({ ...EMPTY_SELECTION, routeId: "1066" });
    expect(trip.routeId).toBe("1097");
  });
  it("keeps To when it is still reachable from the new From, and drops it otherwise", () => {
    const trip = chooseTo(ROUTES, chooseFrom(ROUTES, chooseRoute("1097"), "A"), "D");
    expect(chooseFrom(ROUTES, trip, "B").toName).toBe("D"); // B -> D still works
    expect(chooseFrom(ROUTES, trip, "E")).toMatchObject({ toName: "D", directionId: 1 }); // E -> D works on the way back
    const toB = chooseTo(ROUTES, chooseFrom(ROUTES, chooseRoute("1097"), "A"), "B");
    expect(chooseFrom(ROUTES, toB, "C")).toMatchObject({ toName: null, directionId: null, fromSeq: null }); // nothing after C leads to B
  });
  it("clears the direction again when To is cleared", () => {
    const trip = chooseTo(ROUTES, chooseFrom(ROUTES, chooseRoute("1097"), "B"), "D");
    expect(chooseTo(ROUTES, trip, null)).toMatchObject({ toName: null, directionId: null, fromSeq: null, toSeq: null });
  });
  it("ignores To until From is chosen", () => {
    const route = chooseRoute("1097");
    expect(chooseTo(ROUTES, route, "D")).toBe(route);
  });
});

describe("buses shown on the map", () => {
  it("shows only the chosen route, and only the resolved direction once it is known", () => {
    const buses = [makeBus("A"), makeBus("B", { direction_id: 1 }), makeBus("C", { route_id: "1066" })];
    expect(busesForSelection(buses, EMPTY_SELECTION)).toHaveLength(3);
    expect(busesForSelection(buses, chooseRoute("1097")).map((b) => b.vehicle_id)).toEqual(["A", "B"]);
    const trip = chooseTo(ROUTES, chooseFrom(ROUTES, chooseRoute("1097"), "B"), "D");
    expect(busesForSelection(buses, trip).map((b) => b.vehicle_id)).toEqual(["A"]);
  });
});
