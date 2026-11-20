import { describe, expect, it } from "vitest";

import { makeBus } from "@/test/fixtures";
import type { VehicleDetail } from "@/types/transit";
import { liveSocketUrl } from "./api";
import { buildChartRows } from "./chart";
import { adviceText, busLabel, delayText, levelColor, levelFromPct, pctText } from "./crowding";
import { backoffDelayMs } from "./ws";

describe("reconnect backoff", () => {
  it("doubles from 1 s and stops at 10 s", () => {
    expect([0, 1, 2, 3, 4, 10].map(backoffDelayMs)).toEqual([1000, 2000, 4000, 8000, 10000, 10000]);
  });
});

describe("crowding helpers", () => {
  it("uses the backend thresholds 50 and 85", () => {
    expect([0, 49.9, 50, 84.9, 85, 100].map(levelFromPct)).toEqual(["LOW", "LOW", "MODERATE", "MODERATE", "HIGH", "HIGH"]);
  });
  it("shows grey when there is no data", () => {
    expect(levelColor(null)).toBe("#94a3b8");
    expect(pctText(null)).toBe("no data yet");
    expect(pctText(61.6)).toBe("62%");
  });
  it("shortens bus ids and words delays", () => {
    expect(busLabel("BMTC_R1_07")).toBe("R1 · 07");
    expect(busLabel("weird")).toBe("weird");
    expect([0, 59, 120, -300].map(delayText)).toEqual(["on time", "on time", "2 min late", "5 min early"]);
  });
  it("gives plain advice, and says so when there is no count or no forecast", () => {
    expect(adviceText(makeBus("A", { occupancy_pct: 40, predicted_occupancy_pct: 62, predicted_next_stop_name: "Domlur" }))).toBe(
      "40% full now; forecast 62% at Domlur.",
    );
    expect(adviceText(makeBus("A", { occupancy_pct: null }))).toContain("No passenger count yet");
    expect(adviceText(makeBus("A", { predicted_occupancy_pct: null }))).toContain("No forecast");
  });
});

describe("live socket address", () => {
  it("turns http into ws and https into wss", () => {
    expect(liveSocketUrl("http://localhost:8000")).toBe("ws://localhost:8000/ws/live");
    expect(liveSocketUrl("https://api.example.org")).toBe("wss://api.example.org/ws/live");
  });
});

describe("bus chart rows", () => {
  const detail: VehicleDetail = {
    bus: makeBus("A"),
    occupancy_history: [
      { time: "t1", stop_id: "S1", stop_name: "One", stop_sequence: 1, current_occupancy: 6, occupancy_pct: 10, crowding_level: "LOW" },
      { time: "t2", stop_id: "S2", stop_name: "Two", stop_sequence: 2, current_occupancy: 12, occupancy_pct: 20, crowding_level: "LOW" },
    ],
    prediction_history: [
      { time: "t1", current_stop_id: "S1", current_stop_name: "One", predicted_next_stop_id: "S2", predicted_next_stop_name: "Two", predicted_occupancy_pct: 18, predicted_crowding_level: "LOW" },
      { time: "t2", current_stop_id: "S2", current_stop_name: "Two", predicted_next_stop_id: "S3", predicted_next_stop_name: "Three", predicted_occupancy_pct: 31, predicted_crowding_level: "LOW" },
    ],
  };
  it("puts each forecast on the stop it is for, and adds the next stop", () => {
    expect(buildChartRows(detail)).toEqual([
      { stop: "One", actual: 10, forecast: null },
      { stop: "Two", actual: 20, forecast: 18 },
      { stop: "Three", actual: null, forecast: 31 },
    ]);
  });
  it("is empty for a bus with no history", () => {
    expect(buildChartRows({ bus: makeBus("A"), occupancy_history: [], prediction_history: [] })).toEqual([]);
  });
});
