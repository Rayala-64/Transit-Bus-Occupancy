"use client";

import { useCallback, useEffect, useReducer, useRef, useState } from "react";

import { api, ApiError } from "@/lib/api";
import { chatReducer, emptyChat, EXAMPLES, isStalePending, newThreadId, type Chats } from "@/lib/agent";
import type { AgentStatus, AssistantRole } from "@/types/transit";
import { ApprovalCard } from "./ApprovalCard";
import { ExecutionTimeline } from "./ExecutionTimeline";

const ROLE_TEXT: Record<AssistantRole, string> = {
  commuter: "Commuter: ask about buses, stops and how full they are.",
  operator: "Operator: ask about crowding, alerts and spacing; it can propose actions for your approval.",
};

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong. Please try again.";
}

/** A 404 for the assistant's address means the API is an old copy that started before the assistant existed. */
export function statusProblem(error: unknown): string {
  if (error instanceof ApiError && error.status === 404) {
    return "The API running on your computer is an older version without the assistant. Stop it (Ctrl+C in its terminal) and start it again, then reopen this panel.";
  }
  return errorText(error);
}

/** The AI assistant. It answers as the person chosen in the top toggle; each of the two has its own conversation. */
export function AssistantDrawer({ open, role, onClose }: { open: boolean; role: AssistantRole; onClose: () => void }) {
  const [chats, dispatch] = useReducer(chatReducer, undefined, (): Chats => ({ commuter: emptyChat(newThreadId()), operator: emptyChat(newThreadId()) }));
  const [status, setStatus] = useState<AgentStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  const chat = chats[role];
  const limit = status?.max_message_chars ?? 500;

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    api.agentStatus().then((s) => !cancelled && (setStatus(s), setStatusError(null))).catch((e) => !cancelled && setStatusError(statusProblem(e)));
    return () => {
      cancelled = true;
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "end" });
  }, [chat.items.length, chat.busy]);

  const send = useCallback(
    async (text: string) => {
      const message = text.trim();
      if (!message || chat.busy || chat.pending) return;
      setDraft("");
      dispatch({ type: "SEND", role, text: message });
      try {
        dispatch({ type: "REPLY", role, response: await api.agentChat(chat.threadId, message, role) });
      } catch (error) {
        dispatch({ type: "FAILED", role, message: errorText(error) });
      }
    },
    [chat.busy, chat.pending, chat.threadId, role],
  );

  const decide = useCallback(
    async (decision: "approve" | "reject") => {
      dispatch({ type: "DECIDING", role });
      try {
        dispatch({ type: "DECIDED", role, response: await api.agentDecide(chat.threadId, decision) });
      } catch (error) {
        const message = errorText(error);
        dispatch({ type: "DECISION_FAILED", role, message });
        if (isStalePending(message)) dispatch({ type: "RESET", role, threadId: newThreadId() }); // the proposal is gone: start clean
      }
    },
    [chat.threadId, role],
  );

  if (!open) return null;
  const unavailable = status !== null && !status.available;
  const inputBlocked = unavailable || chat.busy || chat.pending !== null || statusError !== null && status === null;

  return (
    <aside className="fixed inset-y-0 right-0 z-[1000] flex w-[420px] max-w-full flex-col border-l border-line bg-surface shadow-lg" aria-label="AI assistant">
      <div className="flex items-center justify-between border-b border-line px-4 py-3">
        <div>
          <h2 className="text-base font-semibold">AI assistant</h2>
          <p className="text-xs text-muted">Answering as: {role === "commuter" ? "Commuter" : "Operator"} (change it with the toggle at the top)</p>
        </div>
        <div className="flex gap-1">
          <button
            onClick={() => dispatch({ type: "RESET", role, threadId: newThreadId() })}
            disabled={chat.busy || chat.pending !== null || chat.items.length === 0}
            className="rounded px-2 py-1 text-sm text-muted hover:bg-bg disabled:opacity-40"
          >
            New chat
          </button>
          <button onClick={onClose} className="rounded px-2 py-1 text-sm text-muted hover:bg-bg" aria-label="Close the AI assistant">
            Close
          </button>
        </div>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto p-4" aria-live="polite">
        {unavailable && (
          <p className="rounded-md bg-warn-soft p-3 text-sm" role="alert">
            The assistant is not set up yet. Put a free Google AI Studio key in the <code>.env</code> file as <code>GOOGLE_API_KEY</code> and restart the API.
          </p>
        )}
        {statusError && status === null && <p className="rounded-md bg-warn-soft p-3 text-sm" role="alert">{statusError}</p>}

        {chat.items.length === 0 && !unavailable && (
          <div className="space-y-3">
            <p className="rounded-md bg-accent-soft p-3 text-sm">{ROLE_TEXT[role]} Every number it gives comes from the live data, and you can see which data under each answer.</p>
            <h3 className="text-sm font-medium text-muted">Try one of these</h3>
            <ul className="space-y-2">
              {EXAMPLES[role].map((text) => (
                <li key={text}>
                  <button onClick={() => void send(text)} disabled={inputBlocked} className="w-full rounded-md border border-line px-3 py-2 text-left text-sm hover:bg-bg disabled:opacity-50">
                    {text}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}

        {chat.items.map((item) => {
          if (item.kind === "user") {
            return (
              <div key={item.id} className="ml-8 rounded-md bg-accent px-3 py-2 text-sm text-white">
                {item.text}
              </div>
            );
          }
          if (item.kind === "error") {
            return (
              <p key={item.id} className="rounded-md border border-line bg-warn-soft p-3 text-sm" role="alert">
                {item.text}
              </p>
            );
          }
          const { response } = item;
          return (
            <div key={item.id} className="mr-4">
              <p className="whitespace-pre-wrap rounded-md border border-line bg-bg px-3 py-2 text-sm">{response.reply}</p>
              {response.ungrounded_numbers.length > 0 && (
                <p className="mt-1 rounded bg-warn-soft p-2 text-xs" role="alert">
                  Check these figures on the dashboard: {response.ungrounded_numbers.join(", ")}. They were not in the data the assistant looked up.
                </p>
              )}
              <ExecutionTimeline response={response} decision={item.decision} />
              {response.status === "PENDING_APPROVAL" && response.pending_action && (
                <ApprovalCard action={response.pending_action} decision={item.decision} error={item.decisionError} deciding={chat.deciding} onDecide={decide} />
              )}
            </div>
          );
        })}

        {chat.busy && <p className="text-sm text-muted">Thinking… this can take a few seconds.</p>}
        <div ref={endRef} />
      </div>

      <form
        className="border-t border-line p-3"
        onSubmit={(event) => {
          event.preventDefault();
          void send(draft);
        }}
      >
        <textarea
          value={draft}
          onChange={(event) => setDraft(event.target.value.slice(0, limit))}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void send(draft);
            }
          }}
          disabled={inputBlocked}
          rows={2}
          placeholder={chat.pending ? "Approve or reject the action above first" : unavailable ? "The assistant is not set up" : "Ask a question…"}
          aria-label="Your question"
          className="w-full resize-none rounded-md border border-line bg-surface px-3 py-2 text-sm disabled:cursor-not-allowed disabled:bg-bg"
        />
        <div className="mt-1 flex items-center justify-between">
          <span className="text-xs text-muted">{draft.length}/{limit} · Enter to send</span>
          <button type="submit" disabled={inputBlocked || draft.trim() === ""} className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50">
            Send
          </button>
        </div>
      </form>
    </aside>
  );
}
