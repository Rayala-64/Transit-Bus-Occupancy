// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import * as fleet from "@/store/liveFleet";
import { makeBus } from "@/test/fixtures";
import { Dashboard } from "./Dashboard";
import { SummaryTiles } from "./SummaryTiles";

vi.mock("next/dynamic", () => ({ default: () => () => null }));
vi.mock("@/lib/usePolling", () => ({ usePolling: () => ({ data: null, error: null, loading: false }) }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function expectCounts(live: number, low: number, crowded: number) {
  expect(within(screen.getByLabelText("Live buses")).getByText(String(live))).toBeTruthy();
  expect(within(screen.getByLabelText("Low-load buses")).getByText(String(low))).toBeTruthy();
  expect(within(screen.getByLabelText("Crowded buses")).getByText(String(crowded))).toBeTruthy();
}

describe("SummaryTiles", () => {
  it("includes buses without occupancy data only in the live total", () => {
    render(
      <SummaryTiles
        routeName={null}
        buses={[
          makeBus("BMTC_R1_01", { crowding_level: "LOW" }),
          makeBus("BMTC_R1_02", { crowding_level: "LOW" }),
          makeBus("BMTC_R1_03", { crowding_level: "HIGH" }),
          makeBus("BMTC_R1_04", { crowding_level: null }),
        ]}
      />,
    );
    expectCounts(4, 2, 1);
    expect(screen.getByText("Under 50% full")).toBeTruthy();
    expect(screen.getByText("At least 85% full")).toBeTruthy();
  });

  it("keeps commuters on their trip planner without operator links or a view switch", async () => {
    vi.spyOn(api, "routes").mockResolvedValue([
      { route_id: "1097", short_name: "V-335E", long_name: null, directions: [] },
    ]);
    vi.spyOn(fleet, "useLiveFleet").mockReturnValue(fleet.initialLiveState);
    render(<Dashboard email="rider@example.test" view="commuter" />);
    expect(await screen.findByText("Plan your trip")).toBeTruthy();
    expect(screen.queryByText("Global Fleet Summary")).toBeNull();
    expect(screen.queryByText("Operator")).toBeNull();
    expect(screen.queryByText("Evaluation")).toBeNull();
    expect(screen.queryByText("Pipeline")).toBeNull();
    expect(screen.queryByRole("tablist", { name: "Choose a view" })).toBeNull();
  });

  it("shows only operators the route totals and keeps them when a bus is selected", async () => {
    vi.spyOn(api, "routes").mockResolvedValue([
      { route_id: "1097", short_name: "V-335E", long_name: null, directions: [] },
      { route_id: "200", short_name: "500-D", long_name: null, directions: [] },
    ]);
    const buses = [
      makeBus("BMTC_R1_01", { crowding_level: "LOW", occupancy_pct: 40 }),
      makeBus("BMTC_R1_02"),
      makeBus("BMTC_R2_09", { route_id: "200", route_name: "500-D", crowding_level: "HIGH", occupancy_pct: 85 }),
    ];
    vi.spyOn(fleet, "useLiveFleet").mockReturnValue({
      ...fleet.initialLiveState,
      buses: Object.fromEntries(buses.map((bus) => [bus.vehicle_id, bus])),
    });
    render(<Dashboard email="staff@example.test" view="operator" />);
    expect(await screen.findByRole("tab", { name: "V-335E" })).toBeTruthy();
    expect(screen.queryByText("Commuter")).toBeNull();
    expect(screen.getByRole("link", { name: "Pipeline" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Evaluation" })).toBeTruthy();
    const summary = within(screen.getByRole("region", { name: "Global Fleet Summary" }));
    expect(summary.getByText("All routes")).toBeTruthy();
    expectCounts(3, 1, 1);

    fireEvent.click(screen.getByRole("tab", { name: "V-335E" }));
    expect(summary.getByText("Route V-335E")).toBeTruthy();
    expectCounts(2, 1, 0);
    fireEvent.click(screen.getByRole("button", { name: /R1 · 01/ }));
    expect(screen.getByLabelText("Bus BMTC_R1_01")).toBeTruthy();
    expectCounts(2, 1, 0);

    fireEvent.click(screen.getByRole("tab", { name: "500-D" }));
    expect(summary.getByText("Route 500-D")).toBeTruthy();
    expectCounts(1, 0, 1);
    fireEvent.click(screen.getByRole("tab", { name: "All routes" }));
    expectCounts(3, 1, 1);
  });
});
