import { describe, expect, it } from "vitest";

import { makeAlert, makeBus, STATUS } from "@/test/fixtures";
import { initialLiveState, liveReducer, type LiveState } from "./liveFleet";

const frame = (state: LiveState, f: Parameters<typeof liveReducer>[1] extends infer A ? (A extends { frame: infer F } ? F : never) : never, at = 1000) =>
  liveReducer(state, { type: "FRAME", frame: f, at });

const snapshot = (buses = [makeBus("A"), makeBus("B")], alerts = [makeAlert("a2"), makeAlert("a1")]) =>
  frame(initialLiveState, { v: 1, type: "SNAPSHOT", data: { buses, alerts, status: STATUS } });

describe("liveReducer", () => {
  it("a snapshot replaces everything", () => {
    const state = snapshot();
    expect(Object.keys(state.buses)).toEqual(["A", "B"]);
    expect(state.alerts.map((a) => a.alert_id)).toEqual(["a2", "a1"]);
    expect(state.status?.buses_reporting).toBe(2);
    const again = frame(state, { v: 1, type: "SNAPSHOT", data: { buses: [makeBus("C")], alerts: [], status: STATUS } });
    expect(Object.keys(again.buses)).toEqual(["C"]); // the old buses are gone
  });

  it("a fleet update changes only the buses it names and removes the ones it lists", () => {
    const next = frame(snapshot(), { v: 1, type: "FLEET_UPDATE", data: { buses: [makeBus("A", { stop_sequence: 9 }), makeBus("C")], removed: ["B"] } });
    expect(Object.keys(next.buses).sort()).toEqual(["A", "C"]);
    expect(next.buses.A.stop_sequence).toBe(9);
  });

  it("a new alert goes to the top, and the same alert is never added twice", () => {
    const state = snapshot();
    const once = frame(state, { v: 1, type: "NEW_ALERT", data: makeAlert("a3") });
    expect(once.alerts.map((a) => a.alert_id)).toEqual(["a3", "a2", "a1"]);
    expect(frame(once, { v: 1, type: "NEW_ALERT", data: makeAlert("a3") })).toBe(once);
  });

  it("keeps at most 100 alerts", () => {
    let state = snapshot([], []);
    for (let i = 0; i < 120; i++) state = frame(state, { v: 1, type: "NEW_ALERT", data: makeAlert(`n${i}`) });
    expect(state.alerts).toHaveLength(100);
    expect(state.alerts[0].alert_id).toBe("n119");
  });

  it("a status frame updates the status and the receive time; a connection change keeps the data", () => {
    const state = snapshot();
    const status = frame(state, { v: 1, type: "STATUS", data: { ...STATUS, db: "down" } }, 5000);
    expect(status.status?.db).toBe("down");
    expect(status.receivedAt).toBe(5000);
    const closed = liveReducer(status, { type: "CONNECTION", connection: "closed" });
    expect(closed.connection).toBe("closed");
    expect(Object.keys(closed.buses)).toEqual(["A", "B"]); // the last known picture stays on screen
  });
});
