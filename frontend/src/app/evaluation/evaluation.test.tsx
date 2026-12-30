import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { EvaluationDashboard } from "@/components/EvaluationDashboard";
import type { EvaluationReport } from "@/lib/evaluation";

afterEach(cleanup);

async function upload(value: unknown) {
  render(<EvaluationDashboard initialReport={null} />);
  fireEvent.change(screen.getByLabelText("Open an evaluation report"), {
    target: { files: [{ text: async () => JSON.stringify(value) }] },
  });
}

it("shows a readable error for an unrelated JSON file", async () => {
  await upload({ cases: [] });
  expect(await screen.findByRole("alert")).toBeTruthy();
});

it("labels scripted reports and keeps unassessed metrics visible", async () => {
  const empty = { numerator: 0, denominator: 0, percent: null };
  await upload({
    schema_version: 1, mode: "scripted", model: "ScriptedChat", started_at: "2026-12-10", catalog_size: 60,
    summary: { metrics: Object.fromEntries(["tool_use","grounding","unsupported","intervention","commuter","operator"].map(k => [k, empty])),
      counts: { skipped: 1 }, timed_requests: 0, mean_latency_ms: null },
    cases: [{ case: { id: "C01", role: "commuter", family: "Corridor", prompt: "Which direction?", expected: "Kadugodi", fixture: "baseline" }, status: "skipped", reason: "Database unavailable" }],
  });
  expect(await screen.findByText(/Scripted workflow check/)).toBeTruthy();
  expect(screen.getByText("Database unavailable")).toBeTruthy();
  const metrics = screen.getByRole("region", { name: "Run metrics" });
  expect(within(metrics).getAllByText("N/A")).toHaveLength(4);
  expect(within(metrics).getAllByText("0 assessed")).toHaveLength(4);
});

it("renders measured metrics and agent comparison from a saved run", () => {
  const report: EvaluationReport = {
    schema_version: 1, mode: "gemini", model: "measured model", started_at: "2026-12-10", catalog_size: 60,
    summary: {
      metrics: {
        tool_use: { numerator: 3, denominator: 4 }, precision: { numerator: 7, denominator: 10 },
        recall: { numerator: 7, denominator: 8 }, f1: { numerator: 14, denominator: 18 },
        grounding: { numerator: 5, denominator: 6 }, unsupported: { numerator: 1, denominator: 6 },
        intervention: { numerator: 1, denominator: 2 }, commuter: { numerator: 1, denominator: 1 },
        operator: { numerator: 0, denominator: 1 },
      },
      counts: { passed: 1, failed: 1 }, timed_requests: 1, mean_latency_ms: 2100,
    },
    cases: [
      { case: { id: "C01", role: "commuter", family: "Corridor", prompt: "Which direction?", expected: "Kadugodi", fixture: "baseline" }, status: "passed" },
      { case: { id: "O01", role: "operator", family: "Fleet", prompt: "How many buses?", expected: "Two", fixture: "baseline" }, status: "failed", http_status: 429, reason: "Quota limited" },
    ],
  };
  render(<EvaluationDashboard initialReport={report} />);
  expect(screen.getByText("75.0%")).toBeTruthy();
  expect(screen.getByText("70.0%")).toBeTruthy();
  expect(screen.getByText("87.5%")).toBeTruthy();
  expect(screen.getByText("77.8%")).toBeTruthy();
  expect(screen.getByText("83.3%")).toBeTruthy();
  expect(screen.getByText("2.10 s")).toBeTruthy();
  expect(within(screen.getByRole("row", { name: /commuter/i })).getByText("100.0%")).toBeTruthy();
  expect(screen.getByText(/1 request reached/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Role"), { target: { value: "operator" } });
  expect(screen.getByRole("heading", { name: "How many buses?" })).toBeTruthy();
  expect(screen.getByText("Quota limited")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Outcome"), { target: { value: "passed" } });
  expect(screen.getByText("No matching cases.")).toBeTruthy();
});
