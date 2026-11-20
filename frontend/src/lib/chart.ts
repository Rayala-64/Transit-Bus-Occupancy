import type { VehicleDetail } from "@/types/transit";

export interface ChartRow {
  stop: string;
  actual: number | null;
  forecast: number | null;
}

/**
 * Rows for the bus chart: one per stop the bus has been at (actual load), plus the stop it is forecast for.
 * A forecast is placed on the stop it is FOR, so the line and the dots can be compared stop by stop.
 */
export function buildChartRows(detail: VehicleDetail): ChartRow[] {
  const rows = new Map<string, ChartRow>();
  const row = (stop: string): ChartRow => {
    let existing = rows.get(stop);
    if (!existing) {
      existing = { stop, actual: null, forecast: null };
      rows.set(stop, existing);
    }
    return existing;
  };
  for (const point of detail.occupancy_history) row(point.stop_name ?? point.stop_id).actual = point.occupancy_pct;
  for (const point of detail.prediction_history) {
    row(point.predicted_next_stop_name ?? point.predicted_next_stop_id).forecast = point.predicted_occupancy_pct;
  }
  return [...rows.values()];
}
