import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { makeAlert, makeBus, STATUS } from "@/test/fixtures";
import { initialLiveState, type LiveState } from "@/store/liveFleet";
import { alertSentence } from "./AlertFeed";
import { localTime } from "@/lib/localTime";
import { LevelPill } from "./LevelPill";
import { sortByLoad } from "./FleetList";
import { connectionSummary } from "./StatusBar";

const live = (patch: Partial<LiveState>): LiveState => ({ ...initialLiveState, ...patch });

describe("connection summary (what the status light says)", () => {
  it("is Live only when connected, the database is up and new data keeps arriving", () => {
    expect(connectionSummary(live({ connection: "open", status: STATUS })).label).toBe("Live");
  });
  it("says Offline when the socket is closed and Connecting at start-up", () => {
    expect(connectionSummary(live({ connection: "closed" })).label).toBe("Offline");
    expect(connectionSummary(live({ connection: "connecting" })).label).toBe("Connecting");
  });
  it("warns when no new bus data has arrived for a while (simulator stopped)", () => {
    const summary = connectionSummary(live({ connection: "open", status: { ...STATUS, data_age_sec: 45 } }));
    expect(summary.label).toBe("No new data");
    expect(summary.detail).toContain("45 s");
  });
  it("reports a database that is down", () => {
    expect(connectionSummary(live({ connection: "open", status: { ...STATUS, db: "down" } })).label).toBe("Database down");
  });
});

describe("fleet list order", () => {
  it("puts the fullest bus first and buses with no count last", () => {
    const sorted = sortByLoad([makeBus("A", { occupancy_pct: 20 }), makeBus("B", { occupancy_pct: null }), makeBus("C", { occupancy_pct: 90 })]);
    expect(sorted.map((b) => b.vehicle_id)).toEqual(["C", "A", "B"]);
  });
});

describe("alert wording", () => {
  it("states where and how full, and shows the alert in local time", () => {
    expect(alertSentence(makeAlert("x", { occupancy_pct: 88.3, stop_name: "Domlur" }))).toBe("88% full at Domlur");
    expect(alertSentence(makeAlert("x", { alert_type: "PREDICTED_OVERCROWDING", predicted_occupancy_pct: 91, stop_name: "Domlur" }))).toBe("Forecast to be 91% full after Domlur");
    const midnight = new Date(2026, 10, 9, 0, 7, 5);
    expect(localTime(midnight.toISOString())).toBe("00:07");
    expect(localTime("2026-11-09T13:42:05+05:30")).toBe(localTime("2026-11-09T08:12:05Z"));
    expect(localTime("invalid")).toBe("—");
  });
});

describe("level pill", () => {
  it("shows the percentage and, when asked, a word, so colour is not the only signal", () => {
    render(<LevelPill level="HIGH" pct={91.2} withWord />);
    expect(screen.getByText("91%")).toBeTruthy();
    expect(screen.getByText("Very crowded")).toBeTruthy();
  });
  it("says no data when there is no count", () => {
    render(<LevelPill level={null} pct={null} />);
    expect(screen.getByText("no data")).toBeTruthy();
  });
});
