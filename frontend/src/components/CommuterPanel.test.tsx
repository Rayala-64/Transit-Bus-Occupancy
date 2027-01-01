import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import { makeBus } from "@/test/fixtures";
import type { Route, Trip } from "@/types/transit";
import { CommuterPanel } from "./CommuterPanel";

const stops = ["Central Silk Board", "Depot", "Hebbala Bridge"].map((name, index) => ({
  name, sequence: index + 1, stop_id: String(index), lat: 0, lon: 0, cum_dist_m: index * 500,
}));
const route: Route = {
  route_id: "1066", short_name: "500-D", long_name: null,
  directions: [{ direction_id: 1, headsign: stops[2].name, shape_id: "return", polyline: [], stops }],
};
const bus = makeBus("BMTC_R2_09", { route_id: route.route_id, route_name: route.short_name });
const props = {
  routes: [route], onSelection: vi.fn(), onSelectBus: vi.fn(), selectedBusId: null,
  selection: { routeId: route.route_id, fromName: stops[0].name, toName: stops[2].name,
    directionId: 1 as const, fromSeq: 1, toSeq: 3 },
};
const trip: Trip = {
  route_id: route.route_id, route_name: route.short_name, direction_id: 1, headsign: stops[2].name,
  from_stop: stops[0], to_stop: stops[2], stops, buses_on_leg: [], approaching: [],
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("shows the terminal wait and hides inbound load until the return trip", async () => {
  vi.spyOn(api, "trip").mockResolvedValue({
    ...trip, approaching: [{ bus, stops_away: 0, eta_minutes: 2, boarding_status: "turnaround" }],
  });
  const { rerender } = render(<CommuterPanel {...props} />);
  fireEvent.click(await screen.findByText("Boards in ~2 min"));
  expect(props.onSelectBus).toHaveBeenCalledWith(bus.vehicle_id);
  expect(screen.getByText("Outbound crowding unknown")).toBeTruthy();
  expect(screen.queryByText("50%")).toBeNull();
  expect(screen.queryByText(/next stop: 60%/)).toBeNull();
  rerender(<CommuterPanel {...props} stale />);
  expect(screen.getByText("ETA unavailable")).toBeTruthy();
});

it("distinguishes boarding now, estimated waits and missing ETAs at a regular stop", async () => {
  vi.spyOn(api, "trip").mockResolvedValue({
    ...trip, from_stop: stops[1], approaching: [
      { bus, stops_away: 0, eta_minutes: 0, boarding_status: "boarding" },
      { bus: makeBus("BMTC_R2_08"), stops_away: 1, eta_minutes: 4, boarding_status: "approaching" },
      { bus: makeBus("BMTC_R2_07"), stops_away: 2, eta_minutes: null, boarding_status: "unavailable" },
    ],
  });
  render(<CommuterPanel {...props} selection={{ ...props.selection, fromName: stops[1].name, fromSeq: 2 }} />);
  expect(await screen.findByText("Boarding now")).toBeTruthy();
  expect(screen.getByText("Boards in ~4 min")).toBeTruthy();
  expect(screen.getByText("ETA unavailable")).toBeTruthy();
  expect(screen.getByText(/2 stops away/)).toBeTruthy();
});
