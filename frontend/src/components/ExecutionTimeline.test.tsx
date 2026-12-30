import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import type { ChatResponse } from "@/types/transit";
import { ExecutionTimeline } from "./ExecutionTimeline";

afterEach(cleanup);

const trace = { tool: "analyze_occupancy_and_predictions", args: { vehicle_id: "BMTC_R9_01" }, output: { load_pct: 88 } };
const response: ChatResponse = {
  thread_id: "thread001", run_id: "run001", reply: "The bus is 88% full.", delegated_to: "commuter_agent",
  status: "DONE", pending_action: null, ungrounded_numbers: [], duration_ms: 410,
  events: [
    { node: "coordinator", tools: [], elapsed_ms: 5 },
    { node: "commuter_agent", tools: [], elapsed_ms: 110 },
    { node: "commuter_tools", tools: [trace.tool], elapsed_ms: 205 },
    { node: "commuter_agent", tools: [], elapsed_ms: 399 },
    { node: "finish", tools: [], elapsed_ms: 406 },
  ],
  tool_traces: [trace],
};

it("highlights observed transitions and lets a node selection focus its observations", () => {
  render(<ExecutionTimeline response={response} expanded />);
  const graph = screen.getByRole("region", { name: "LangGraph workflow" });
  const timeline = screen.getByRole("region", { name: "Execution timeline" });
  expect(within(graph).getByRole("img", { name: "Coordinator to Commuter Agent, executed" })).toBeTruthy();
  expect(within(graph).getByRole("img", { name: "Coordinator to Operator Agent, not executed" })).toBeTruthy();
  expect(within(graph).getByRole("img", { name: "Commuter ToolNode to Commuter Agent, executed" })).toBeTruthy();
  expect(screen.getByText("410 ms")).toBeTruthy();
  const tool = within(graph).getByRole("button", { name: "Commuter ToolNode" });
  fireEvent.click(tool);
  expect(tool.getAttribute("aria-pressed")).toBe("true");
  expect(within(timeline).queryByText("Grounding & finish")).toBeNull();
  expect(within(timeline).getByText("+205 ms from start")).toBeTruthy();
  fireEvent.click(within(timeline).getByText(trace.tool));
  expect(within(timeline).getByText(/vehicle id: BMTC_R9_01/)).toBeTruthy();
  expect(within(timeline).getByLabelText("Tool observation").textContent).toContain('"load_pct": 88');
  fireEvent.click(within(timeline).getByRole("button", { name: "Show all steps" }));
  expect(within(timeline).getByText("Grounding & finish")).toBeTruthy();
});

it("shows the actual approval state and timing across pause and resume", () => {
  const pending: ChatResponse = {
    ...response, status: "PENDING_APPROVAL", delegated_to: "operator_agent", tool_traces: [], events: [
      { node: "coordinator", tools: [] }, { node: "operator_agent", tools: [] },
      { node: "operator_tools", tools: [] }, { node: "approval_pending", tools: [] },
    ],
  };
  const { rerender } = render(<ExecutionTimeline response={pending} expanded />);
  expect(screen.getByText("Awaiting approval")).toBeTruthy();
  expect(screen.getByText("Runtime check skipped at approval")).toBeTruthy();
  expect(screen.getByRole("img", { name: "Operator ToolNode to Human approval (HITL), executed" })).toBeTruthy();
  expect(screen.getByRole("img", { name: "Human approval (HITL) to Record decision, not executed" })).toBeTruthy();
  rerender(<ExecutionTimeline response={pending} expanded decision={{
    thread_id: pending.thread_id, run_id: pending.run_id, status: "DONE", decision: "REJECTED", action_id: 34,
    reply: "Rejected.", duration_ms: 60, events: [
      { node: "approval_resumed", tools: [], elapsed_ms: 0 }, { node: "await_approval", tools: [], elapsed_ms: 4 },
      { node: "execute_fleet_action", tools: [], elapsed_ms: 53 }, { node: "finish", tools: [], elapsed_ms: 59 },
    ],
  }} />);
  expect(screen.getByText("Rejected · action #34")).toBeTruthy();
  expect(screen.getByText("60 ms to process decision")).toBeTruthy();
  expect(screen.getByRole("img", { name: "Human approval (HITL) to Record decision, executed" })).toBeTruthy();
  expect(screen.getByText("+53 ms after resume")).toBeTruthy();
});

it("uses measured request latency and keeps unmatched observations on older traces", () => {
  render(<ExecutionTimeline response={{ ...response, events: undefined, duration_ms: undefined }}
    requestLatency={2800} expanded reviewedClaims={[{ text: "88%", supported: true, evidence: "tool" }]} />);
  expect(screen.getByText("2.80 s (request)")).toBeTruthy();
  expect(screen.getByText("1/1 claims supported")).toBeTruthy();
  expect(screen.getByText("This response has no recorded workflow steps.")).toBeTruthy();
  expect(screen.getByLabelText("Tool observation").textContent).toContain('"load_pct": 88');
});
