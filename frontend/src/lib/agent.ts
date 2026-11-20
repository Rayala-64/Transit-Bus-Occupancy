import type { ActionType, ApproveResponse, AssistantRole, ChatResponse, PendingAction } from "@/types/transit";

export const ACTION_LABEL: Record<ActionType, string> = {
  DISPATCH_RESERVE_BUS: "Send a reserve bus",
  HOLD_AT_STOP_FOR_HEADWAY: "Hold a bus at a stop to restore spacing",
  SHORT_TURN_BUS: "Short-turn a bus",
};

export const EXAMPLES: Record<AssistantRole, string[]> = {
  commuter: [
    "I am waiting at Domlur on V-335E. Should I take the next bus or wait for the following one?",
    "How crowded are the buses on route 500-D right now?",
    "Which direction of V-335E goes from Domlur to Kempegowda Bus Station?",
  ],
  operator: [
    "Why is route V-335E crowded right now?",
    "Which buses are forecast to be very crowded soon?",
    "Recommend an action to relieve crowding on V-335E.",
  ],
};

export function newThreadId(): string {
  const random = typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}${Math.random().toString(16).slice(2)}`;
  return `thr_${random.replace(/[^A-Za-z0-9]/g, "")}`.slice(0, 40);
}

export type ChatItem =
  | { id: number; kind: "user"; text: string }
  | { id: number; kind: "assistant"; response: ChatResponse; decision: ApproveResponse | null; decisionError: string | null }
  | { id: number; kind: "error"; text: string };

export interface ChatState {
  threadId: string;
  items: ChatItem[];
  busy: boolean; // a request is in flight
  deciding: boolean; // an approve/reject request is in flight
  pending: PendingAction | null; // the action waiting for a person
  nextId: number;
}

export type Chats = Record<AssistantRole, ChatState>;

export function emptyChat(threadId: string): ChatState {
  return { threadId, items: [], busy: false, deciding: false, pending: null, nextId: 1 };
}

export type ChatAction =
  | { type: "SEND"; role: AssistantRole; text: string }
  | { type: "REPLY"; role: AssistantRole; response: ChatResponse }
  | { type: "FAILED"; role: AssistantRole; message: string }
  | { type: "DECIDING"; role: AssistantRole }
  | { type: "DECIDED"; role: AssistantRole; response: ApproveResponse }
  | { type: "DECISION_FAILED"; role: AssistantRole; message: string }
  | { type: "RESET"; role: AssistantRole; threadId: string };

/** Pure: the whole chat screen's data. Each persona (commuter / operator) has its own conversation. */
export function chatReducer(state: Chats, action: ChatAction): Chats {
  const chat = state[action.role];
  const put = (next: ChatState): Chats => ({ ...state, [action.role]: next });
  switch (action.type) {
    case "SEND":
      return put({ ...chat, busy: true, items: [...chat.items, { id: chat.nextId, kind: "user", text: action.text }], nextId: chat.nextId + 1 });
    case "REPLY":
      return put({
        ...chat,
        busy: false,
        pending: action.response.status === "PENDING_APPROVAL" ? action.response.pending_action : null,
        items: [...chat.items, { id: chat.nextId, kind: "assistant", response: action.response, decision: null, decisionError: null }],
        nextId: chat.nextId + 1,
      });
    case "FAILED":
      return put({ ...chat, busy: false, items: [...chat.items, { id: chat.nextId, kind: "error", text: action.message }], nextId: chat.nextId + 1 });
    case "DECIDING":
      return put({ ...chat, deciding: true });
    case "DECIDED":
      return put({
        ...chat,
        deciding: false,
        pending: null,
        items: chat.items.map((item) => (item.kind === "assistant" && item.response.status === "PENDING_APPROVAL" && item.decision === null ? { ...item, decision: action.response, decisionError: null } : item)),
      });
    case "DECISION_FAILED":
      return put({
        ...chat,
        deciding: false,
        items: chat.items.map((item) => (item.kind === "assistant" && item.response.status === "PENDING_APPROVAL" && item.decision === null ? { ...item, decisionError: action.message } : item)),
      });
    case "RESET":
      return put(emptyChat(action.threadId));
  }
}

/** After a "that is no longer pending" answer the card can never succeed, so stop showing the buttons. */
export function isStalePending(message: string): boolean {
  return /nothing is waiting/i.test(message);
}
