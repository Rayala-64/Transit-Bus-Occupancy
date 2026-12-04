import { describe, expect, it } from "vitest";

import { MAX_GLIDE_SEC, MIN_GLIDE_SEC, nextGlide } from "./glide";

/** Feed updates that arrive `gaps` ms apart and return the glide time chosen for the last one. */
function glideAfter(gaps: number[]): number {
  let state = nextGlide(undefined, "t0", 0);
  let now = 0;
  gaps.forEach((gap, i) => {
    now += gap;
    state = nextGlide(state, `t${i + 1}`, now);
  });
  return state.seconds;
}

describe("nextGlide", () => {
  it("starts with the shortest glide, before any gap is known", () => {
    expect(nextGlide(undefined, "t0", 0).seconds).toBe(MIN_GLIDE_SEC);
  });

  it("lasts a little longer than the gap between updates, so the bus does not stand still", () => {
    expect(glideAfter([3000, 3000, 3000])).toBeGreaterThanOrEqual(3);
    expect(glideAfter([3000, 3000, 3000])).toBeLessThan(4);
  });

  it("smooths one uneven gap instead of following it", () => {
    expect(glideAfter([3000, 3000, 5000])).toBeLessThan(5);
    expect(glideAfter([3000, 3000, 5000])).toBeGreaterThan(3.4);
  });

  it("ignores a repeat of the same reading", () => {
    const first = nextGlide(undefined, "t0", 0);
    expect(nextGlide(first, "t0", 2000)).toBe(first);
  });

  it("stays within limits and starts afresh after a long break", () => {
    expect(glideAfter([100])).toBe(MIN_GLIDE_SEC);
    expect(glideAfter([12_000])).toBe(MAX_GLIDE_SEC);
    expect(glideAfter([3000, 60_000])).toBe(MIN_GLIDE_SEC);
  });
});
