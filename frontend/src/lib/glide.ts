// How long a bus icon takes to slide to its new position. New positions reach the screen in bursts, about every
// 3 s on a laptop (one Spark micro-batch), so the slide has to last about as long as the gap between updates.
// A fixed 0.9 s made every bus move, stop and wait.

export const MIN_GLIDE_SEC = 0.9;
export const MAX_GLIDE_SEC = 8;
const MARGIN = 1.15; // slightly longer than the gap: a late update then does not leave the bus standing
const BREAK_MS = 15_000; // a longer silence (simulator paused, reconnect) says nothing about the normal gap

export interface Glide {
  reading: string; // telemetry time of the position now shown
  at: number; // when it reached the screen (ms)
  gapMs: number | null; // smoothed gap between readings
  seconds: number;
}

export function nextGlide(previous: Glide | undefined, reading: string, now: number): Glide {
  if (previous?.reading === reading) return previous;
  const gap = previous ? now - previous.at : null;
  if (!previous || gap === null || gap > BREAK_MS) return { reading, at: now, gapMs: null, seconds: MIN_GLIDE_SEC };
  const gapMs = previous.gapMs === null ? gap : (previous.gapMs + gap) / 2;
  const seconds = Math.min(MAX_GLIDE_SEC, Math.max(MIN_GLIDE_SEC, (gapMs * MARGIN) / 1000));
  return { reading, at: now, gapMs, seconds };
}
