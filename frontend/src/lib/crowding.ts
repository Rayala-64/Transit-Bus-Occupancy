import type { Bus, CrowdingLevel } from "@/types/transit";

// The same thresholds as the backend (config/pipeline_config.yaml): LOW below 50 %, MODERATE 50-84 %, HIGH from 85 %.
export const LEVEL_COLOR: Record<CrowdingLevel, string> = { LOW: "#16a34a", MODERATE: "#d97706", HIGH: "#dc2626" };
export const LEVEL_LABEL: Record<CrowdingLevel, string> = { LOW: "Seats available", MODERATE: "Getting full", HIGH: "Very crowded" };
export const NO_DATA_COLOR = "#94a3b8";

export function levelColor(level: CrowdingLevel | null): string {
  return level ? LEVEL_COLOR[level] : NO_DATA_COLOR;
}

export function levelFromPct(pct: number): CrowdingLevel {
  return pct >= 85 ? "HIGH" : pct >= 50 ? "MODERATE" : "LOW";
}

export function pctText(value: number | null): string {
  return value === null ? "no data yet" : `${Math.round(value)}%`;
}

/** "BMTC_R1_07" -> "R1 07": the short name shown in lists. */
export function busLabel(vehicleId: string): string {
  const match = /^BMTC_(R\d)_(\d{2})$/.exec(vehicleId);
  return match ? `${match[1]} · ${match[2]}` : vehicleId;
}

export function delayText(seconds: number): string {
  if (Math.abs(seconds) < 60) return "on time";
  const minutes = Math.round(Math.abs(seconds) / 60);
  return seconds > 0 ? `${minutes} min late` : `${minutes} min early`;
}

/** Plain-language advice for one bus: what it is like now and what is forecast at its next stop. */
export function adviceText(bus: Bus): string {
  if (bus.occupancy_pct === null) return "No passenger count yet: the bus has not reached a stop since it started reporting.";
  const now = `${Math.round(bus.occupancy_pct)}% full now`;
  if (bus.predicted_occupancy_pct === null || !bus.predicted_next_stop_name) return `${now}. No forecast for the next stop.`;
  return `${now}; forecast ${Math.round(bus.predicted_occupancy_pct)}% at ${bus.predicted_next_stop_name}.`;
}
