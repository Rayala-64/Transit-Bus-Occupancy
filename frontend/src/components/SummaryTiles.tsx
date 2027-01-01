import type { Bus } from "@/types/transit";

export function SummaryTiles({ buses, routeName }: { buses: Bus[]; routeName: string | null }) {
  const tiles = [
    { label: "Live buses", detail: "All load levels", value: buses.length, color: "var(--chart-cyan)" },
    {
      label: "Low-load buses",
      detail: "Under 50% full",
      value: buses.filter((bus) => bus.crowding_level === "LOW").length,
      color: "var(--summary-low)",
    },
    {
      label: "Crowded buses",
      detail: "At least 85% full",
      value: buses.filter((bus) => bus.crowding_level === "HIGH").length,
      color: "var(--summary-high)",
    },
  ];
  return (
    <section aria-labelledby="fleet-summary" className="space-y-2">
      <div className="flex flex-wrap items-baseline justify-between gap-x-2">
        <h2 id="fleet-summary" className="text-base font-semibold">Global Fleet Summary</h2>
        <span className="text-sm text-muted">{routeName ? `Route ${routeName}` : "All routes"}</span>
      </div>
      <div className="grid grid-cols-3 gap-2">
        {tiles.map((tile) => (
          <div key={tile.label} role="group" aria-label={tile.label} className="tile rounded-lg border border-line p-2">
            <p className="text-2xl font-bold tabular-nums" style={{ color: tile.color }}>
              {tile.value}
            </p>
            <p className="text-xs font-medium">{tile.label}</p>
            <p className="text-xs text-muted">{tile.detail}</p>
          </div>
        ))}
      </div>
    </section>
  );
}
