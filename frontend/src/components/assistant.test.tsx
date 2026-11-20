import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, ApiError } from "@/lib/api";
import type { ApproveResponse, ChatResponse, PendingAction } from "@/types/transit";
import { ApprovalCard } from "./ApprovalCard";
import { AssistantDrawer } from "./AssistantDrawer";
import { ToolTrace } from "./ToolTrace";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...actual, api: { agentStatus: vi.fn(), agentChat: vi.fn(), agentDecide: vi.fn() } };
});
const mocked = vi.mocked(api, true);

const ACTION: PendingAction = {
  action_type: "SHORT_TURN_BUS", route_id: "1097", route_name: "V-335E", target_vehicle_id: "BMTC_R1_01", target_stop_id: "S1", target_stop_name: "Domlur", rationale: "Very crowded and bunched.",
};
const answer = (patch: Partial<ChatResponse> = {}): ChatResponse => ({
  thread_id: "t", reply: "BMTC_R1_01 is 88% full.", delegated_to: "commuter_agent", status: "DONE", tool_traces: [], pending_action: null, ungrounded_numbers: [], ...patch,
});
const approved: ApproveResponse = { thread_id: "t", reply: "Approved and recorded as action #7.", status: "DONE", decision: "APPROVED", action_id: 7 };

beforeEach(() => {
  mocked.agentStatus.mockResolvedValue({ available: true, provider: "google", model: "gemini-2.5-flash", max_message_chars: 500 });
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

async function ask(text: string) {
  fireEvent.change(screen.getByLabelText("Your question"), { target: { value: text } });
  fireEvent.click(screen.getByText("Send"));
}

describe("ToolTrace", () => {
  it("says so when no data was looked up", () => {
    render(<ToolTrace traces={[]} />);
    expect(screen.getByText("No data was looked up for this answer.")).toBeTruthy();
  });
  it("lists each lookup with its arguments and its raw result", () => {
    render(<ToolTrace traces={[{ tool: "analyze_occupancy_and_predictions", args: { vehicle_id: "BMTC_R1_01", route: null }, output: { ok: true, load_pct: 88 } }]} />);
    expect(screen.getByText("Checked load and forecast")).toBeTruthy();
    expect(screen.getByText(/vehicle id: BMTC_R1_01/)).toBeTruthy(); // the empty argument is not shown
    expect(screen.getByText(/"load_pct": 88/)).toBeTruthy();
  });
});

describe("ApprovalCard", () => {
  it("shows what is proposed and calls back with the person's choice", () => {
    const onDecide = vi.fn();
    render(<ApprovalCard action={ACTION} decision={null} error={null} deciding={false} onDecide={onDecide} />);
    expect(screen.getByText("Short-turn a bus")).toBeTruthy();
    expect(screen.getByText("BMTC_R1_01")).toBeTruthy();
    expect(screen.getByText("Very crowded and bunched.")).toBeTruthy();
    fireEvent.click(screen.getByText("Approve"));
    fireEvent.click(screen.getByText("Reject"));
    expect(onDecide.mock.calls).toEqual([["approve"], ["reject"]]);
  });
  it("disables both buttons while a decision is being sent, so it cannot be clicked twice", () => {
    render(<ApprovalCard action={ACTION} decision={null} error={null} deciding onDecide={vi.fn()} />);
    expect((screen.getByText("Working…") as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByText("Reject") as HTMLButtonElement).disabled).toBe(true);
  });
  it("replaces the buttons with the outcome after the decision", () => {
    render(<ApprovalCard action={ACTION} decision={approved} error={null} deciding={false} onDecide={vi.fn()} />);
    expect(screen.getByText("Action approved")).toBeTruthy();
    expect(screen.getByText("Approved and recorded as action #7.")).toBeTruthy();
    expect(screen.queryByText("Approve")).toBeNull();
  });
  it("shows why a decision failed and keeps the buttons", () => {
    render(<ApprovalCard action={ACTION} decision={null} error="Database unavailable" deciding={false} onDecide={vi.fn()} />);
    expect(screen.getByText("Database unavailable")).toBeTruthy();
    expect(screen.getByText("Approve")).toBeTruthy();
  });
});

describe("AssistantDrawer", () => {
  it("renders nothing when closed", () => {
    const { container } = render(<AssistantDrawer open={false} role="commuter" onClose={vi.fn()} />);
    expect(container.innerHTML).toBe("");
  });

  it("explains how to set it up when the server has no key, and blocks the input", async () => {
    mocked.agentStatus.mockResolvedValue({ available: false, provider: "google", model: "m", max_message_chars: 500 });
    render(<AssistantDrawer open role="commuter" onClose={vi.fn()} />);
    await screen.findByText(/GOOGLE_API_KEY/);
    expect((screen.getByLabelText("Your question") as HTMLTextAreaElement).disabled).toBe(true);
  });

  it("says clearly when the API is an old copy without the assistant (404), and blocks the input", async () => {
    mocked.agentStatus.mockRejectedValue(new ApiError(404, "Not Found"));
    render(<AssistantDrawer open role="commuter" onClose={vi.fn()} />);
    await screen.findByText(/older version without the assistant/);
    expect(screen.queryByText("Not Found")).toBeNull();
    expect((screen.getByLabelText("Your question") as HTMLTextAreaElement).disabled).toBe(true);
  });

  it("offers examples for the current persona and sends one when clicked", async () => {
    mocked.agentChat.mockResolvedValue(answer());
    render(<AssistantDrawer open role="operator" onClose={vi.fn()} />);
    fireEvent.click(await screen.findByText("Why is route V-335E crowded right now?"));
    await screen.findByText("BMTC_R1_01 is 88% full.");
    expect(mocked.agentChat).toHaveBeenCalledWith(expect.stringMatching(/^thr_/), "Why is route V-335E crowded right now?", "operator");
  });

  it("shows the answer, the lookups behind it and a warning for figures the data did not contain", async () => {
    mocked.agentChat.mockResolvedValue(answer({ ungrounded_numbers: ["95%"], tool_traces: [{ tool: "get_route_corridor_info", args: { route: "V-335E" }, output: { ok: true } }] }));
    render(<AssistantDrawer open role="commuter" onClose={vi.fn()} />);
    await screen.findByLabelText("Your question");
    await ask("How full is it?");
    await screen.findByText("BMTC_R1_01 is 88% full.");
    expect(screen.getByText(/Check these figures on the dashboard: 95%/)).toBeTruthy();
    expect(screen.getByText(/1 lookup/)).toBeTruthy();
  });

  it("shows a server error as a readable line and lets the user try again", async () => {
    mocked.agentChat.mockRejectedValue(new Error("The free AI quota is busy right now. Wait about a minute and ask again."));
    render(<AssistantDrawer open role="commuter" onClose={vi.fn()} />);
    await screen.findByLabelText("Your question");
    await ask("hi");
    await screen.findByText(/quota is busy/);
    expect((screen.getByLabelText("Your question") as HTMLTextAreaElement).disabled).toBe(false);
  });

  it("a proposal shows the approval card, locks the question box, and Approve records the outcome", async () => {
    mocked.agentChat.mockResolvedValue(answer({ status: "PENDING_APPROVAL", delegated_to: "operator_agent", reply: "Proposed action, waiting for your decision: Short-turn a bus.", pending_action: ACTION }));
    mocked.agentDecide.mockResolvedValue(approved);
    render(<AssistantDrawer open role="operator" onClose={vi.fn()} />);
    await screen.findByLabelText("Your question");
    await ask("Recommend an action");
    await screen.findByText("Approval needed");
    expect((screen.getByLabelText("Your question") as HTMLTextAreaElement).disabled).toBe(true);
    fireEvent.click(screen.getByText("Approve"));
    await screen.findByText("Action approved");
    expect(mocked.agentDecide).toHaveBeenCalledWith(expect.stringMatching(/^thr_/), "approve");
    await waitFor(() => expect((screen.getByLabelText("Your question") as HTMLTextAreaElement).disabled).toBe(false));
  });

  it("Reject sends the reject decision", async () => {
    mocked.agentChat.mockResolvedValue(answer({ status: "PENDING_APPROVAL", pending_action: ACTION, delegated_to: "operator_agent" }));
    mocked.agentDecide.mockResolvedValue({ ...approved, decision: "REJECTED", reply: "Rejected. Nothing was changed." });
    render(<AssistantDrawer open role="operator" onClose={vi.fn()} />);
    await screen.findByLabelText("Your question");
    await ask("Recommend an action");
    fireEvent.click(await screen.findByText("Reject"));
    await screen.findByText("Action rejected");
    expect(mocked.agentDecide).toHaveBeenCalledWith(expect.any(String), "reject");
  });

  it("when the proposal is gone (API restarted) it explains and starts a fresh conversation", async () => {
    mocked.agentChat.mockResolvedValue(answer({ status: "PENDING_APPROVAL", pending_action: ACTION, delegated_to: "operator_agent" }));
    mocked.agentDecide.mockRejectedValue(new Error("Nothing is waiting for approval in this conversation (it may already have been decided, or the API was restarted)."));
    render(<AssistantDrawer open role="operator" onClose={vi.fn()} />);
    await screen.findByLabelText("Your question");
    await ask("Recommend an action");
    fireEvent.click(await screen.findByText("Approve"));
    await waitFor(() => expect(screen.queryByText("Approval needed")).toBeNull()); // the chat was reset
    await screen.findByText(/Try one of these/);
  });

  it("keeps the two personas' conversations separate", async () => {
    mocked.agentChat.mockResolvedValue(answer({ reply: "Commuter answer" }));
    const { rerender } = render(<AssistantDrawer open role="commuter" onClose={vi.fn()} />);
    await screen.findByLabelText("Your question");
    await ask("hi");
    await screen.findByText("Commuter answer");
    rerender(<AssistantDrawer open role="operator" onClose={vi.fn()} />);
    expect(screen.queryByText("Commuter answer")).toBeNull();
    expect(screen.getByText(/Operator: ask about crowding/)).toBeTruthy();
    rerender(<AssistantDrawer open role="commuter" onClose={vi.fn()} />);
    expect(screen.getByText("Commuter answer")).toBeTruthy();
  });

  it("caps the question at the server's limit", async () => {
    mocked.agentStatus.mockResolvedValue({ available: true, provider: "google", model: "m", max_message_chars: 30 });
    render(<AssistantDrawer open role="commuter" onClose={vi.fn()} />);
    await waitFor(() => expect(screen.getByText(/\/30/)).toBeTruthy());
    fireEvent.change(screen.getByLabelText("Your question"), { target: { value: "x".repeat(80) } });
    expect((screen.getByLabelText("Your question") as HTMLTextAreaElement).value).toHaveLength(30);
  });
});
