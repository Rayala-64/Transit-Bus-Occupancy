import type { Alert, Bus, LiveStatus } from "@/types/transit";

export function makeBus(vehicleId: string, overrides: Partial<Bus> = {}): Bus {
  return {
    vehicle_id: vehicleId, route_id: "1097", route_name: "V-335E", direction_id: 0, latitude: 12.97, longitude: 77.59,
    speed_kmph: 20, delay_sec: 0, vehicle_status: "IN_TRANSIT", telemetry_time: "2026-11-09T08:00:00Z", stop_sequence: 5,
    current_stop_id: "S5", current_stop_name: "Stop five", next_stop_id: "S6", next_stop_name: "Stop six",
    current_occupancy: 30, capacity: 60, occupancy_pct: 50, crowding_level: "MODERATE", headway_sec: null,
    occupancy_time: "2026-11-09T08:00:00Z", predicted_occupancy_pct: 60, predicted_crowding_level: "MODERATE",
    predicted_next_stop_id: "S6", predicted_next_stop_name: "Stop six", prediction_time: "2026-11-09T08:00:00Z",
    ...overrides,
  };
}

export function makeAlert(id: string, overrides: Partial<Alert> = {}): Alert {
  return {
    alert_id: id, created_at: "2026-11-09T08:00:00Z", route_id: "1097", route_name: "V-335E", vehicle_id: "BMTC_R1_01",
    stop_id: "S5", stop_name: "Stop five", alert_type: "OVERCROWDING", severity: "HIGH", occupancy_pct: 88,
    predicted_occupancy_pct: null, message: "Bus is nearly full", ...overrides,
  };
}

export const STATUS: LiveStatus = {
  db: "up", buses_reporting: 2, latest_event_time: "2026-11-09T08:00:00Z", data_age_sec: 1, clients: 1, server_time: "2026-11-19T10:00:00Z",
};
