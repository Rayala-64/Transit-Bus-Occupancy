"use client";

import { useEffect, useReducer } from "react";

import { liveSocketUrl } from "@/lib/api";
import { connectLive, type Connection } from "@/lib/ws";
import type { Alert, Bus, LiveFrame, LiveStatus } from "@/types/transit";

const MAX_ALERTS = 100;

export interface LiveState {
  buses: Record<string, Bus>;
  alerts: Alert[]; // newest first
  status: LiveStatus | null;
  connection: Connection;
  receivedAt: number | null; // when the last frame arrived (ms), for "how old is this screen"
}

export const initialLiveState: LiveState = { buses: {}, alerts: [], status: null, connection: "connecting", receivedAt: null };

export type LiveAction = { type: "FRAME"; frame: LiveFrame; at: number } | { type: "CONNECTION"; connection: Connection };

/** Pure: apply one server frame (or a connection change) to the screen's data. */
export function liveReducer(state: LiveState, action: LiveAction): LiveState {
  if (action.type === "CONNECTION") return { ...state, connection: action.connection };
  const { frame, at } = action;
  switch (frame.type) {
    case "SNAPSHOT":
      return {
        ...state,
        buses: Object.fromEntries(frame.data.buses.map((bus) => [bus.vehicle_id, bus])),
        alerts: frame.data.alerts.slice(0, MAX_ALERTS),
        status: frame.data.status,
        receivedAt: at,
      };
    case "FLEET_UPDATE": {
      const buses = { ...state.buses };
      for (const bus of frame.data.buses) buses[bus.vehicle_id] = bus;
      for (const id of frame.data.removed) delete buses[id];
      return { ...state, buses, receivedAt: at };
    }
    case "NEW_ALERT": {
      if (state.alerts.some((alert) => alert.alert_id === frame.data.alert_id)) return state;
      return { ...state, alerts: [frame.data, ...state.alerts].slice(0, MAX_ALERTS), receivedAt: at };
    }
    case "STATUS":
      return { ...state, status: frame.data, receivedAt: at };
  }
}

/** Subscribes to the server's live feed for as long as the component is mounted. */
export function useLiveFleet(): LiveState {
  const [state, dispatch] = useReducer(liveReducer, initialLiveState);
  useEffect(
    () =>
      connectLive(
        liveSocketUrl(),
        (frame) => dispatch({ type: "FRAME", frame, at: Date.now() }),
        (connection) => dispatch({ type: "CONNECTION", connection }),
      ),
    [],
  );
  return state;
}
