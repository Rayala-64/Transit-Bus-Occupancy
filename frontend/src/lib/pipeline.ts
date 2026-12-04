import type { PipelineTopics } from "@/types/transit";

/** One reading of the broker: when we asked, and each topic's newest offset (summed over its partitions) and lag. */
export interface Sample {
  at: number; // milliseconds (Date.now())
  ends: Record<string, number>;
  lags: Record<string, number | null>;
}

export const MAX_SAMPLES = 90; // about 3 minutes at one reading every 2 seconds

export function toSample(answer: PipelineTopics, at: number): Sample {
  const ends: Record<string, number> = {};
  const lags: Record<string, number | null> = {};
  for (const topic of answer.topics) {
    ends[topic.name] = topic.total_end_offset;
    lags[topic.name] = topic.total_lag;
  }
  return { at, ends, lags };
}

/** Adds a reading and forgets the oldest ones. A reading with the same time as the last one is ignored. */
export function addSample(history: Sample[], sample: Sample): Sample[] {
  const last = history[history.length - 1];
  if (last && sample.at <= last.at) return history;
  return [...history, sample].slice(-MAX_SAMPLES);
}

/** Messages per second between two readings. A negative change (topic was deleted and re-created) counts as 0. */
export function ratePerSecond(before: Sample, after: Sample, topic: string): number | null {
  const a = before.ends[topic];
  const b = after.ends[topic];
  const seconds = (after.at - before.at) / 1000;
  if (a === undefined || b === undefined || seconds <= 0) return null;
  return Math.max(b - a, 0) / seconds;
}

export interface ChartPoint {
  time: string;
  [topic: string]: number | string | null;
}

const clock = (ms: number) => new Date(ms).toLocaleTimeString([], { hour12: false });

/** Rows for the throughput chart (messages/second) and the lag chart, one per pair of neighbouring readings. */
export function chartRows(history: Sample[], topics: string[]): { throughput: ChartPoint[]; lag: ChartPoint[] } {
  const throughput: ChartPoint[] = [];
  const lag: ChartPoint[] = [];
  for (let i = 1; i < history.length; i++) {
    const t = clock(history[i].at);
    const tRow: ChartPoint = { time: t };
    const lRow: ChartPoint = { time: t };
    for (const topic of topics) {
      const rate = ratePerSecond(history[i - 1], history[i], topic);
      tRow[topic] = rate === null ? null : Math.round(rate * 10) / 10;
      lRow[topic] = history[i].lags[topic] ?? null;
    }
    throughput.push(tRow);
    lag.push(lRow);
  }
  return { throughput, lag };
}

/** Average rate over the whole history, or null if there is not enough data yet. */
export function averageRate(history: Sample[], topic: string): number | null {
  if (history.length < 2) return null;
  return ratePerSecond(history[0], history[history.length - 1], topic);
}

/** A rough "how long until Spark catches up" in seconds: lag divided by the incoming rate. This is an estimate, not a measured latency. */
export function sparkDelaySeconds(lag: number | null, incomingPerSecond: number | null): number | null {
  if (lag === null) return null;
  if (lag === 0) return 0;
  if (incomingPerSecond === null || incomingPerSecond <= 0) return null;
  return lag / incomingPerSecond;
}

export function describeDelay(seconds: number | null): string {
  if (seconds === null) return "not available";
  if (seconds < 1) return "under 1 second";
  return `about ${Math.round(seconds)} seconds`;
}
