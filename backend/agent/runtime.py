"""Runs the graph for the API: one conversation thread at a time, with limits, pause/resume and clear errors."""

from __future__ import annotations

import logging
import threading
import time
from uuid import uuid4
from collections import deque
from collections.abc import Callable
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from backend.agent import service
from backend.agent.graph import build_graph, proposal_text, text_of, tool_traces
from backend.agent.llm import NOT_CONFIGURED, AgentBadInput, AgentBusy, AgentConflict, AgentModelFailed, AgentNotConfigured
from backend.agent.schemas import ActionRow, ApproveRequest, ApproveResponse, ChatRequest, ChatResponse, ExecutionEvent
from backend.agent.settings import AgentSettings
from backend.db import Database
from backend.schemas import RouteOut

logger = logging.getLogger(__name__)

RATE_WINDOW_SEC = 60.0
MAX_TRACKED_THREADS = 1000


class AgentRuntime:
    """`llm` is None when no key is configured: the API still starts, and every request answers 503 with how to fix it."""

    def __init__(self, db: Database, catalog_loader: Callable[[], list[RouteOut]], settings: AgentSettings, llm: Any | None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.db, self.settings, self.llm, self._catalog_loader, self._clock = db, settings, llm, catalog_loader, clock
        self._graph: Any = None
        self._checkpointer = InMemorySaver()  # conversations live in memory: they are lost when the API restarts
        self._lock = threading.Lock()
        self._thread_locks: dict[str, threading.Lock] = {}
        self._sent: dict[str, deque[float]] = {}

    # ------------------------------------------------------------ plumbing
    @property
    def available(self) -> bool:
        return self.llm is not None

    def _get_graph(self) -> Any:
        if self.llm is None:
            raise AgentNotConfigured(NOT_CONFIGURED)
        with self._lock:
            if self._graph is None:
                self._graph = build_graph(self.db, self._catalog_loader(), self.settings, self.llm, self._checkpointer)
            return self._graph

    def _thread_lock(self, thread_id: str) -> threading.Lock:
        with self._lock:
            return self._thread_locks.setdefault(thread_id, threading.Lock())

    def _check_rate(self, thread_id: str) -> None:
        """At most `rate_limit_per_minute` questions per thread per minute: protects the free model quota."""
        now = self._clock()
        with self._lock:
            if len(self._sent) > MAX_TRACKED_THREADS:
                self._sent = {t: q for t, q in self._sent.items() if q and now - q[-1] < RATE_WINDOW_SEC}
            sent = self._sent.setdefault(thread_id, deque())
            while sent and now - sent[0] >= RATE_WINDOW_SEC:
                sent.popleft()
            if len(sent) >= self.settings.rate_limit_per_minute:
                raise AgentBusy(f"Too many questions in a minute (the limit is {self.settings.rate_limit_per_minute}). Wait a moment and ask again.")
            sent.append(now)

    @staticmethod
    def _config(thread_id: str, recursion_limit: int) -> dict[str, Any]:
        return {"configurable": {"thread_id": thread_id}, "recursion_limit": recursion_limit}

    @staticmethod
    def _pending_interrupt(snapshot: Any) -> dict[str, Any] | None:
        for task in snapshot.tasks:
            for item in task.interrupts:
                return item.value
        return None

    @staticmethod
    def _execute(graph, payload, config) -> list[ExecutionEvent]:
        started = time.perf_counter()
        events = []
        for update in graph.stream(payload, config, stream_mode="updates"):
            for node, delta in update.items():
                elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
                if node == "__interrupt__":
                    events.append(ExecutionEvent(node="approval_pending", elapsed_ms=elapsed_ms))
                else:
                    names = [m.name for m in delta.get("messages", []) if m.name] if node.endswith("_tools") and delta else []
                    events.append(ExecutionEvent(node=node, tools=names, elapsed_ms=elapsed_ms))
        return events

    # ------------------------------------------------------------ chat
    def chat(self, request: ChatRequest) -> ChatResponse:
        message = request.message.strip()
        if not message:
            raise AgentBadInput("The message is empty.")
        if len(message) > self.settings.max_message_chars:
            raise AgentBadInput(f"The question is too long (the limit is {self.settings.max_message_chars} characters). Please shorten it.")
        graph = self._get_graph()
        config = self._config(request.thread_id, self.settings.recursion_limit)
        with self._thread_lock(request.thread_id):
            if graph.get_state(config).next:
                raise AgentConflict("An action is waiting for your decision. Approve or reject it before asking something else.")
            self._check_rate(request.thread_id)
            started = time.perf_counter()
            try:
                events = self._execute(graph, {"messages": [HumanMessage(content=message)], "role": request.role,
                                               "run_id": uuid4().hex}, config)
            except GraphRecursionError as error:
                raise AgentModelFailed("The assistant went round in circles and stopped. Try asking in a simpler way.") from error
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            return self._chat_response(graph, config, request.thread_id, events, duration_ms)

    def _chat_response(self, graph: Any, config: dict[str, Any], thread_id: str, events: list[ExecutionEvent],
                       duration_ms: float) -> ChatResponse:
        snapshot = graph.get_state(config)
        values = snapshot.values
        interrupt_value = self._pending_interrupt(snapshot)
        if interrupt_value is not None:
            action = interrupt_value["pending_action"]
            return ChatResponse(
                run_id=values["run_id"], events=events, duration_ms=duration_ms,
                thread_id=thread_id, reply=proposal_text(action), delegated_to=values["delegated_to"], status="PENDING_APPROVAL",
                tool_traces=tool_traces(values["messages"]), pending_action=action, ungrounded_numbers=[])
        last = values["messages"][-1]
        reply = text_of(last.content).strip() if isinstance(last, AIMessage) else ""
        return ChatResponse(
            run_id=values["run_id"], events=events, duration_ms=duration_ms,
            thread_id=thread_id, reply=reply or "I could not produce an answer. Please rephrase the question.",
            delegated_to=values["delegated_to"], status="DONE", tool_traces=values.get("tool_traces", []),
            ungrounded_numbers=values.get("ungrounded_numbers", []))

    # ------------------------------------------------------------ approval
    def decide(self, request: ApproveRequest) -> ApproveResponse:
        graph = self._get_graph()
        config = self._config(request.thread_id, self.settings.recursion_limit)
        with self._thread_lock(request.thread_id):
            snapshot = graph.get_state(config)
            if not snapshot.next:
                raise AgentConflict("Nothing is waiting for approval in this conversation (it may already have been decided, or the API was restarted).")
            started = time.perf_counter()
            if self._pending_interrupt(snapshot) is not None:
                events = [ExecutionEvent(node="approval_resumed", elapsed_ms=0),
                          *self._execute(graph, Command(resume=request.decision), config)]
            else:
                events = self._execute(graph, None, config)
            values = graph.get_state(config).values
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
        last = values["messages"][-1]
        return ApproveResponse(
            run_id=values["run_id"], events=events, duration_ms=duration_ms,
            thread_id=request.thread_id, reply=text_of(last.content), status="DONE", decision=values["approval_status"],
            action_id=values["action_id"])

    def actions(self, limit: int = 20) -> list[ActionRow]:
        return [ActionRow(**row) for row in service.recent_actions(self.db, limit)]
