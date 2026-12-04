import type { Bus } from "@/types/transit";

/** Three headline numbers, all counted from the buses already on the live feed. */
export function SummaryTiles({ buses }: { buses: Bus[] }) {
  const tiles = [
    { label: "Buses live", value: buses.length, color: "#22d3ee" },
    { label: "Seats available", value: buses.filter((b) => b.crowding_level === "LOW").length, color: "#4ade80" },
    { label: "Very crowded", value: buses.filter((b) => b.crowding_level === "HIGH").length, color: "#f87171" },
  ];
  return (
    <div className="grid grid-cols-3 gap-2">
      {tiles.map((tile) => (
        <div key={tile.label} role="group" aria-label={tile.label} className="tile rounded-lg border border-line px-3 py-2">
          <p className="text-2xl font-bold" style={{ color: tile.color }}>
            {tile.value}
          </p>
          <p className="text-xs text-muted">{tile.label}</p>
        </div>
      ))}
    </div>
  );
}
