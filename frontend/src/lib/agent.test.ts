import { describe, expect, it } from "vitest";

import type { ApproveResponse, ChatResponse, PendingAction } from "@/types/transit";
import { chatReducer, emptyChat, isStalePending, newThreadId, type Chats } from "./agent";

const START: Chats = { commuter: emptyChat("thr_commuter000"), operator: emptyChat("thr_operator0000") };

const ACTION: PendingAction = {
  action_type: "SHORT_TURN_BUS", route_id: "1097", route_name: "V-335E", target_vehicle_id: "BMTC_R1_01", target_stop_id: null, target_stop_name: null, rationale: "Very crowded.",
};
const reply = (patch: Partial<ChatResponse> = {}): ChatResponse => ({
  thread_id: "thr_operator0000", reply: "Hello", delegated_to: "operator_agent", status: "DONE", tool_traces: [], pending_action: null, ungrounded_numbers: [], ...patch,
});
const decided: ApproveResponse = { thread_id: "thr_operator0000", reply: "Approved and recorded as action #3.", status: "DONE", decision: "APPROVED", action_id: 3 };

describe("chat reducer", () => {
  it("shows the question at once and marks the chat busy until the answer arrives", () => {
    const sent = chatReducer(START, { type: "SEND", role: "commuter", text: "hi" });
    expect(sent.commuter.busy).toBe(true);
    expect(sent.commuter.items).toEqual([{ id: 1, kind: "user", text: "hi" }]);
    const answered = chatReducer(sent, { type: "REPLY", role: "commuter", response: reply() });
    expect(answered.commuter.busy).toBe(false);
    expect(answered.commuter.items.map((i) => i.kind)).toEqual(["user", "assistant"]);
  });

  it("keeps the commuter and operator conversations apart", () => {
    const next = chatReducer(START, { type: "SEND", role: "operator", text: "why?" });
    expect(next.commuter.items).toEqual([]);
    expect(next.operator.items).toHaveLength(1);
  });

  it("a failed request adds an error line and frees the input", () => {
    const failed = chatReducer(chatReducer(START, { type: "SEND", role: "commuter", text: "hi" }), { type: "FAILED", role: "commuter", message: "Quota busy" });
    expect(failed.commuter.busy).toBe(false);
    expect(failed.commuter.items[1]).toMatchObject({ kind: "error", text: "Quota busy" });
  });

  it("a proposal makes the chat wait for a decision", () => {
    const proposed = chatReducer(START, { type: "REPLY", role: "operator", response: reply({ status: "PENDING_APPROVAL", pending_action: ACTION }) });
    expect(proposed.operator.pending).toEqual(ACTION);
  });

  it("approving attaches the outcome to the proposal and clears the pause", () => {
    let state = chatReducer(START, { type: "REPLY", role: "operator", response: reply({ status: "PENDING_APPROVAL", pending_action: ACTION }) });
    state = chatReducer(state, { type: "DECIDING", role: "operator" });
    expect(state.operator.deciding).toBe(true);
    state = chatReducer(state, { type: "DECIDED", role: "operator", response: decided });
    expect(state.operator.pending).toBeNull();
    expect(state.operator.deciding).toBe(false);
    expect(state.operator.items[0]).toMatchObject({ kind: "assistant", decision: { decision: "APPROVED", action_id: 3 } });
  });

  it("a failed decision keeps the buttons and shows why", () => {
    let state = chatReducer(START, { type: "REPLY", role: "operator", response: reply({ status: "PENDING_APPROVAL", pending_action: ACTION }) });
    state = chatReducer(state, { type: "DECIDING", role: "operator" });
    state = chatReducer(state, { type: "DECISION_FAILED", role: "operator", message: "Database unavailable" });
    expect(state.operator.pending).toEqual(ACTION);
    expect(state.operator.deciding).toBe(false);
    expect(state.operator.items[0]).toMatchObject({ decisionError: "Database unavailable", decision: null });
  });

  it("a new chat starts with a fresh thread and no history", () => {
    const used = chatReducer(START, { type: "SEND", role: "commuter", text: "hi" });
    const fresh = chatReducer(used, { type: "RESET", role: "commuter", threadId: "thr_new0000000" });
    expect(fresh.commuter).toEqual(emptyChat("thr_new0000000"));
    expect(fresh.operator).toBe(used.operator);
  });
});

describe("helpers", () => {
  it("makes thread ids the backend accepts (8-64 letters, digits, _ or -)", () => {
    const id = newThreadId();
    expect(id).toMatch(/^[A-Za-z0-9_-]{8,64}$/);
    expect(newThreadId()).not.toBe(id);
  });
  it("recognises the answer that means the proposal is gone", () => {
    expect(isStalePending("Nothing is waiting for approval in this conversation (it may already have been decided).")).toBe(true);
    expect(isStalePending("Database unavailable")).toBe(false);
  });
});
