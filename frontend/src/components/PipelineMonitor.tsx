"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { api } from "@/lib/api";
import { addSample, averageRate, chartRows, describeDelay, sparkDelaySeconds, toSample, type Sample } from "@/lib/pipeline";
import type { PipelineTopics, TopicInfo } from "@/types/transit";
import { StoredDataCard } from "./StoredDataCard";
import { AccountControls } from "./AccountControls";

const POLL_MS = 2000;
const COLOURS = ["var(--color-accent)", "var(--chart-cyan)", "var(--chart-amber)", "var(--summary-low)", "var(--chart-pink)"]; // one per topic; red is not used so it never looks like "very crowded"

const PURPOSE: Record<string, string> = {
  "vehicle-telemetry": "GPS position of each bus (from the simulator)",
  "passenger-flow": "People boarding and leaving at each stop (from the simulator)",
  "occupancy-state": "How full each bus is (written by Spark)",
  predictions: "Forecast for the next stop (written by Spark)",
  alerts: "Overcrowding alerts (written by Spark)",
};

/** Statement shown at the top: is Kafka reachable, is Spark running, how far behind is it. */
export function statusLine(answer: PipelineTopics | null, error: string | null, delaySec: number | null): { tone: "ok" | "warn"; text: string } {
  if (error && !answer) return { tone: "warn", text: error };
  if (!answer) return { tone: "ok", text: "Loading…" };
  if (answer.status === "unavailable") return { tone: "warn", text: "Kafka cannot be reached. Start it with: docker compose up -d" };
  if (answer.spark_batch === null) return { tone: "warn", text: "Kafka is running, but Spark has not processed anything yet (no progress file found)." };
  const lag = answer.topics.reduce((sum, t) => sum + (t.total_lag ?? 0), 0);
  return {
    tone: "ok",
    text: lag === 0 ? `Kafka is running and Spark is keeping up (last batch ${answer.spark_batch}).` : `Kafka is running. Spark is ${lag.toLocaleString()} messages behind, an estimated delay of ${describeDelay(delaySec)} (last batch ${answer.spark_batch}).`,
  };
}

function TopicTable({ topic, rate }: { topic: TopicInfo; rate: number | null }) {
  return (
    <section className="rounded-lg border border-line bg-surface p-4" aria-label={`Topic ${topic.name}`}>
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-base font-semibold">{topic.name}</h3>
        <p className="text-sm text-muted">
          {PURPOSE[topic.name] ?? "Kafka topic"} · {topic.partitions.length} partitions · {rate === null ? "…" : `${rate.toFixed(1)} messages/second`}
        </p>
      </div>
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-muted">
            <th className="py-1 font-medium">Partition</th>
            <th className="py-1 text-right font-medium">First offset</th>
            <th className="py-1 text-right font-medium">Newest offset</th>
            <th className="py-1 text-right font-medium">Messages kept</th>
            <th className="py-1 text-right font-medium">Spark has read up to</th>
            <th className="py-1 text-right font-medium">Behind</th>
          </tr>
        </thead>
        <tbody>
          {topic.partitions.map((p) => (
            <tr key={p.partition} className="border-t border-line">
              <td className="py-1">{p.partition}</td>
              <td className="py-1 text-right">{p.start_offset.toLocaleString()}</td>
              <td className="py-1 text-right">{p.end_offset.toLocaleString()}</td>
              <td className="py-1 text-right">{p.messages.toLocaleString()}</td>
              <td className="py-1 text-right">{p.spark_offset === null ? <span className="text-muted">not tracked</span> : p.spark_offset.toLocaleString()}</td>
              <td className="py-1 text-right font-medium">{p.lag === null ? <span className="font-normal text-muted">–</span> : p.lag.toLocaleString()}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function RateChart({ title, note, data, topics, unit }: { title: string; note: string; data: Record<string, number | string | null>[]; topics: string[]; unit: string }) {
  return (
    <section className="rounded-lg border border-line bg-surface p-4" aria-label={title}>
      <h3 className="text-base font-semibold">{title}</h3>
      <p className="mb-2 text-xs text-muted">{note}</p>
      <div className="h-56">
        {data.length < 2 ? (
          <p className="text-sm text-muted">Collecting readings… the chart appears after a few seconds.</p>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
              <CartesianGrid stroke="var(--color-line)" vertical={false} />
              <XAxis dataKey="time" tick={{ fontSize: 11 }} minTickGap={40} />
              <YAxis tick={{ fontSize: 11 }} width={44} unit={unit} />
              <Tooltip />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              {topics.map((name, i) => (
                <Line key={name} type="monotone" dataKey={name} stroke={COLOURS[i % COLOURS.length]} strokeWidth={2} dot={false} isAnimationActive={false} connectNulls />
              ))}
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>
    </section>
  );
}

export function PipelineMonitor({ email }: { email?: string }) {
  const [answer, setAnswer] = useState<PipelineTopics | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [history, setHistory] = useState<Sample[]>([]);

  useEffect(() => {
    let cancelled = false;
    const run = async () => {
      try {
        const next = await api.pipelineTopics();
        if (cancelled) return;
        setAnswer(next);
        setError(null);
        if (next.status === "ok") setHistory((previous) => addSample(previous, toSample(next, Date.now())));
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : "Request failed");
      }
    };
    void run();
    const timer = setInterval(run, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, []);

  const names = useMemo(() => (answer?.topics ?? []).map((t) => t.name), [answer]);
  const { throughput, lag } = useMemo(() => chartRows(history, names), [history, names]);
  const inputRate = averageRate(history, "vehicle-telemetry");
  const totalLag = (answer?.topics ?? []).reduce((sum, t) => sum + (t.total_lag ?? 0), 0);
  const status = statusLine(answer, error, sparkDelaySeconds(totalLag, inputRate));

  return (
    <div className="min-h-screen">
      <header className="flex min-h-14 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface px-4 py-2">
        <div className="flex items-center gap-4">
          <h1 className="text-base font-semibold">Pipeline monitor</h1>
          <span className="hidden text-sm text-muted lg:inline">Kafka topics, partitions, offsets, throughput and lag</span>
        </div>
        <Link href="/" className="rounded-md border border-line px-3 py-1.5 text-sm hover:bg-bg">
          ← Back to the dashboard
        </Link>
        <AccountControls email={email} />
      </header>

      <main className="mx-auto max-w-5xl space-y-4 p-4">
        <p className={`rounded-md p-3 text-sm ${status.tone === "ok" ? "bg-accent-soft" : "bg-warn-soft"}`} role="status">
          {status.text}
        </p>

        <section className="rounded-lg border border-line bg-surface p-4 text-sm" aria-label="How to read this page">
          <h2 className="mb-1 text-base font-semibold">How to read this page</h2>
          <ul className="list-disc space-y-1 pl-5 text-muted">
            <li><b className="text-ink">Topic</b>: a named stream of messages. Each topic is split into <b className="text-ink">partitions</b> so work can be shared; all messages of one bus go to the same partition.</li>
            <li><b className="text-ink">Offset</b>: the number of a message inside its partition (0, 1, 2 …). The newest offset grows as new messages arrive.</li>
            <li><b className="text-ink">Spark has read up to</b>: the offset Spark finished processing. <b className="text-ink">Behind</b> = newest offset − that number; near 0 means the pipeline keeps up.</li>
            <li><b className="text-ink">Throughput</b> is measured here: change in the newest offset divided by the seconds between two readings. The <b className="text-ink">delay</b> is an estimate (messages behind ÷ messages per second), not a measured latency.</li>
          </ul>
        </section>

        <div className="grid gap-4 md:grid-cols-2">
          <RateChart title="Throughput" note="Messages per second written to each topic" data={throughput} topics={names} unit="" />
          <RateChart title="Spark lag" note="Messages Spark has not processed yet (only the two topics Spark reads)" data={lag} topics={names.filter((n) => answer?.topics.find((t) => t.name === n)?.tracked_by_spark)} unit="" />
        </div>

        {(answer?.topics ?? []).map((topic) => (
          <TopicTable key={topic.name} topic={topic} rate={averageRate(history, topic.name)} />
        ))}

        <StoredDataCard />
      </main>
    </div>
  );
}
