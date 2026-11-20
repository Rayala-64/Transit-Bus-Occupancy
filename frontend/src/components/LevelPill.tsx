import { LEVEL_LABEL, levelColor } from "@/lib/crowding";
import type { CrowdingLevel } from "@/types/transit";

/** A coloured dot, a percentage and (optionally) a word, so colour is never the only signal. */
export function LevelPill({ level, pct, withWord = false }: { level: CrowdingLevel | null; pct: number | null; withWord?: boolean }) {
  const color = levelColor(level);
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border border-line bg-surface px-2 py-0.5 text-sm">
      <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ backgroundColor: color }} aria-hidden />
      <span className="font-medium">{pct === null ? "no data" : `${Math.round(pct)}%`}</span>
      {withWord && level && <span className="text-muted">{LEVEL_LABEL[level]}</span>}
    </span>
  );
}
