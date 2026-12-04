import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import { addSample, averageRate, chartRows, describeDelay, MAX_SAMPLES, ratePerSecond, sparkDelaySeconds, toSample, type Sample } from "@/lib/pipeline";
import type { PipelineTopics, SystemMetrics, TopicInfo } from "@/types/transit";
import { PipelineMonitor, statusLine } from "./PipelineMonitor";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...actual, api: { pipelineTopics: vi.fn(), metrics: vi.fn() } };
});
const mocked = vi.mocked(api, true);

const topic = (name: string, end: number, lag: number | null): TopicInfo => ({
  name,
  tracked_by_spark: lag !== null,
  partitions: [{ partition: 0, start_offset: 0, end_offset: end, messages: end, spark_offset: lag === null ? null : end - lag, lag }],
  total_messages: end,
  total_end_offset: end,
  total_lag: lag,
});
const answer = (patch: Partial<PipelineTopics> = {}): PipelineTopics => ({
  status: "ok", spark_batch: 12, server_time: "2026-11-20T10:00:00Z", topics: [topic("vehicle-telemetry", 1000, 40), topic("alerts", 5, null)], ...patch,
});
const sample = (at: number, end: number, lag: number | null = 0): Sample => ({ at, ends: { t: end }, lags: { t: lag } });

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});
const metrics = (patch: Partial<SystemMetrics> = {}): SystemMetrics => ({
  database: { status: "up", rows: { vehicle_telemetry: 10800, predictions: 329 }, latest_event_time: null, buses_reporting: 30 },
  kafka: { status: "ok", batch: 12, partitions: [], total_lag: 0 },
  quarantine_count: 7,
  ...patch,
});
beforeEach(() => {
  mocked.pipelineTopics.mockResolvedValue(answer());
  mocked.metrics.mockResolvedValue(metrics());
});

describe("throughput arithmetic", () => {
  it("is the change in the newest offset divided by the seconds between readings", () => {
    expect(ratePerSecond(sample(0, 100), sample(2000, 160), "t")).toBe(30);
  });
  it("counts a drop (topic re-created) as zero and an unknown topic or no time as unknown", () => {
    expect(ratePerSecond(sample(0, 500), sample(2000, 10), "t")).toBe(0);
    expect(ratePerSecond(sample(0, 1), sample(2000, 2), "missing")).toBeNull();
    expect(ratePerSecond(sample(5, 1), sample(5, 2), "t")).toBeNull();
  });
  it("averages over the whole history and needs two readings", () => {
    expect(averageRate([sample(0, 0)], "t")).toBeNull();
    expect(averageRate([sample(0, 0), sample(1000, 10), sample(4000, 40)], "t")).toBe(10);
  });
});

describe("history", () => {
  it("ignores a reading that is not newer and keeps only the latest ones", () => {
    expect(addSample([sample(10, 1)], sample(10, 2))).toHaveLength(1);
    let history: Sample[] = [];
    for (let i = 1; i <= MAX_SAMPLES + 5; i++) history = addSample(history, sample(i, i));
    expect(history).toHaveLength(MAX_SAMPLES);
    expect(history[0].at).toBe(6);
  });
  it("turns an answer into one reading per topic and builds chart rows from neighbouring readings", () => {
    const a = toSample(answer(), 0);
    const b = toSample(answer({ topics: [topic("vehicle-telemetry", 1100, 20), topic("alerts", 5, null)] }), 2000);
    expect(a.ends).toEqual({ "vehicle-telemetry": 1000, alerts: 5 });
    const { throughput, lag } = chartRows([a, b], ["vehicle-telemetry", "alerts"]);
    expect(throughput).toHaveLength(1);
    expect(throughput[0]["vehicle-telemetry"]).toBe(50);
    expect(throughput[0].alerts).toBe(0);
    expect(lag[0]["vehicle-telemetry"]).toBe(20);
    expect(lag[0].alerts).toBeNull();
  });
});

describe("delay estimate", () => {
  it("is lag divided by the incoming rate, zero when nothing is behind, unknown when nothing arrives", () => {
    expect(sparkDelaySeconds(100, 25)).toBe(4);
    expect(sparkDelaySeconds(0, null)).toBe(0);
    expect(sparkDelaySeconds(10, 0)).toBeNull();
    expect(sparkDelaySeconds(null, 5)).toBeNull();
  });
  it("is worded plainly", () => {
    expect(describeDelay(0.2)).toBe("under 1 second");
    expect(describeDelay(3.6)).toBe("about 4 seconds");
    expect(describeDelay(null)).toBe("not available");
  });
});

describe("status line", () => {
  it("covers a dead API, a dead broker, a Spark that has not started, keeping up and falling behind", () => {
    expect(statusLine(null, "Cannot reach the server.", null).tone).toBe("warn");
    expect(statusLine(answer({ status: "unavailable", topics: [] }), null, null).text).toMatch(/Kafka cannot be reached/);
    expect(statusLine(answer({ spark_batch: null }), null, null).text).toMatch(/Spark has not processed anything/);
    expect(statusLine(answer({ topics: [topic("vehicle-telemetry", 10, 0)] }), null, 0).text).toMatch(/keeping up/);
    expect(statusLine(answer(), null, 4).text).toMatch(/40 messages behind.*about 4 seconds/);
  });
});

describe("PipelineMonitor page", () => {
  it("shows every topic with its partitions, offsets and Spark progress", async () => {
    render(<PipelineMonitor />);
    expect(await screen.findByLabelText("Topic vehicle-telemetry")).toBeTruthy();
    expect(screen.getByLabelText("Topic alerts")).toBeTruthy();
    expect(screen.getAllByText("1,000").length).toBeGreaterThan(0); // newest offset (also the messages kept)
    expect(screen.getByText("960")).toBeTruthy(); // Spark has read up to
    expect(screen.getByText("not tracked")).toBeTruthy(); // alerts is not read by Spark
    expect(screen.getByRole("status").textContent).toMatch(/40 messages behind/);
  });
  it("says so when the API cannot be reached", async () => {
    mocked.pipelineTopics.mockImplementation(async () => {
      throw new Error("Cannot reach the server.");
    });
    render(<PipelineMonitor />);
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/Cannot reach the server/));
  });
  it("says so when Kafka is down", async () => {
    mocked.pipelineTopics.mockResolvedValue(answer({ status: "unavailable", topics: [] }));
    render(<PipelineMonitor />);
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/Kafka cannot be reached/));
  });
  it("shows the rows stored per table and the rejected events (moved here from the operator panel)", async () => {
    render(<PipelineMonitor />);
    const stored = await screen.findByLabelText("Stored in the database");
    await waitFor(() => expect(stored.textContent).toMatch(/GPS events\s*10,800/));
    expect(stored.textContent).toMatch(/Forecasts\s*329/);
    expect(stored.textContent).toMatch(/7 set aside because they were invalid/);
  });
  it("says so when the database is down", async () => {
    mocked.metrics.mockResolvedValue(metrics({ database: { status: "down", rows: {}, latest_event_time: null, buses_reporting: 0 } }));
    render(<PipelineMonitor />);
    const stored = await screen.findByLabelText("Stored in the database");
    await waitFor(() => expect(stored.textContent).toMatch(/database cannot be reached/));
  });
});
