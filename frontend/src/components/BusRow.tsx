import { busLabel } from "@/lib/crowding";
import type { Bus } from "@/types/transit";
import { LevelPill } from "./LevelPill";

/** One bus in a list: who it is, where it is, how full it is now and the forecast for its next stop. */
export function BusRow({ bus, selected, note, boarding, turnaround, onSelect }: {
  bus: Bus;
  selected: boolean;
  note?: string;
  boarding?: string;
  turnaround?: boolean;
  onSelect: (vehicleId: string) => void;
}) {
  return (
    <button
      onClick={() => onSelect(bus.vehicle_id)}
      aria-pressed={selected}
      className={`flex w-full items-center justify-between gap-3 rounded-md border px-3 py-2 text-left ${selected ? "border-accent bg-accent-soft" : "border-line bg-surface hover:bg-bg"}`}
    >
      <span className="min-w-0">
        <span className="block font-medium">
          {busLabel(bus.vehicle_id)} <span className="font-normal text-muted">· {bus.route_name}</span>
        </span>
        {boarding && <span className="block text-sm font-medium text-cyan-300">{boarding}</span>}
        <span className="block truncate text-sm text-muted">{note ?? `At ${bus.current_stop_name ?? bus.current_stop_id}`}</span>
      </span>
      {turnaround ? (
        <span className="w-28 shrink-0 text-right text-xs text-muted">Outbound crowding unknown</span>
      ) : (
        <span className="flex shrink-0 flex-col items-end gap-1">
          <LevelPill level={bus.crowding_level} pct={bus.occupancy_pct} />
          {bus.predicted_occupancy_pct !== null && <span className="text-xs text-muted">next stop: {Math.round(bus.predicted_occupancy_pct)}%</span>}
        </span>
      )}
    </button>
  );
}
