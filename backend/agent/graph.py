"""The LangGraph workflow (Coordinator - Worker - Delegator):

    coordinator --(role)--> commuter_agent <-> commuter_tools --> finish
                       \\--> operator_agent <-> operator_tools --> finish
                                  \\--(a proposal was made)--> await_approval  [PAUSES here] --> execute_fleet_action --> finish

The coordinator uses no model call (the dashboard's Commuter/Operator toggle decides, or a keyword rule for 'auto'), which keeps a
question to about 2-3 model calls: the free Gemini quota allows only a few requests a minute.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import interrupt

from backend.agent import service
from backend.agent.grounding import ungrounded
from backend.agent.llm import AgentBusy, classify_model_error, is_busy
from backend.agent.prompts import COMMUTER_PROMPT, OPERATOR_PROMPT, classify_role
from backend.agent.settings import AgentSettings
from backend.agent.state import BusPulseAgentState
from backend.agent.tools import PROPOSE_TOOL, make_tools
from backend.db import Database
from backend.schemas import RouteOut

logger = logging.getLogger(__name__)

HISTORY_MESSAGES = 16  # how much of the conversation the model sees each time (keeps requests small)
RETRY_WAIT_SEC = 3.0


def text_of(content: Any) -> str:
    """A message's text. Gemini may return a list of parts instead of one string."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part if isinstance(part, str) else part.get("text", "") for part in content if isinstance(part, (str, dict)))
    return str(content)


def recent_history(messages: list[BaseMessage], limit: int = HISTORY_MESSAGES) -> list[BaseMessage]:
    """The last `limit` messages, starting at a user message (a tool result without its tool call would be rejected)."""
    window = messages[-limit:]
    for index, message in enumerate(window):
        if isinstance(message, HumanMessage):
            return window[index:]
    return window[-1:] if window else []


def this_turn(messages: list[BaseMessage]) -> list[BaseMessage]:
    """The messages since the user's latest question."""
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], HumanMessage):
            return messages[index:]
    return messages


def parse_tool_output(message: ToolMessage) -> Any:
    try:
        return json.loads(text_of(message.content))
    except (ValueError, TypeError):
        return text_of(message.content)


def tool_traces(messages: list[BaseMessage]) -> list[dict[str, Any]]:
    """Pair each tool call of this turn with its result, in order."""
    turn = this_turn(messages)
    results = {m.tool_call_id: parse_tool_output(m) for m in turn if isinstance(m, ToolMessage)}
    traces = []
    for message in turn:
        if isinstance(message, AIMessage):
            for call in message.tool_calls:
                traces.append({"tool": call["name"], "args": call["args"], "output": results.get(call["id"], {"ok": False, "message": "no result"})})
    return traces


def proposal_text(action: dict[str, Any]) -> str:
    label = {"DISPATCH_RESERVE_BUS": "Dispatch a reserve bus", "HOLD_AT_STOP_FOR_HEADWAY": "Hold a bus at a stop to restore spacing",
             "SHORT_TURN_BUS": "Short-turn a bus"}[action["action_type"]]
    target = ", ".join(part for part in (
        f"bus {action['target_vehicle_id']}" if action.get("target_vehicle_id") else None,
        f"stop {action['target_stop_name']}" if action.get("target_stop_name") else None, f"route {action['route_name']}") if part)
    return f"Proposed action, waiting for your decision: {label} ({target}). Reason: {action['rationale']}"


def build_graph(db: Database, catalog: list[RouteOut], settings: AgentSettings, llm: Any, checkpointer: Any | None = None):
    """Compile the workflow. `llm` is any chat model that supports bind_tools (Gemini, or a scripted fake in tests)."""
    tools = make_tools(db, catalog, settings)
    models = {role: llm.bind_tools(role_tools) for role, role_tools in tools.items()}
    prompts = {"commuter": SystemMessage(content=COMMUTER_PROMPT), "operator": SystemMessage(content=OPERATOR_PROMPT)}

    def coordinator(state: BusPulseAgentState) -> dict[str, Any]:
        role = state.get("role", "auto")
        if role == "auto":
            last = next((text_of(m.content) for m in reversed(state["messages"]) if isinstance(m, HumanMessage)), "")
            role = classify_role(last)
        return {"delegated_to": "operator_agent" if role == "operator" else "commuter_agent",
                "pending_action": None, "approval_status": None, "action_id": None, "tool_traces": [], "ungrounded_numbers": []}

    def make_worker(role: str):
        def worker(state: BusPulseAgentState) -> dict[str, Any]:
            window = [prompts[role], *recent_history(state["messages"])]
            for attempt in (1, 2):
                try:
                    return {"messages": [models[role].invoke(window)]}
                except Exception as error:  # the model library raises many kinds of errors
                    if attempt == 1 and is_busy(error):
                        logger.info("model busy, retrying once in %.0f s", RETRY_WAIT_SEC)
                        time.sleep(RETRY_WAIT_SEC)
                        continue
                    raise classify_model_error(error) from error
            raise AgentBusy("The free AI quota is busy right now. Wait about a minute and ask again.")  # not reached

        return worker

    def route_by_role(state: BusPulseAgentState) -> str:
        return state["delegated_to"]

    def after_worker(role: str):
        def decide(state: BusPulseAgentState) -> str:
            last = state["messages"][-1]
            return f"{role}_tools" if isinstance(last, AIMessage) and last.tool_calls else "finish"

        return decide

    def after_tools(role: str):
        def decide(state: BusPulseAgentState) -> str:
            """A successful proposal pauses the graph for a human. Everything else goes back to the model."""
            for message in reversed(this_turn(state["messages"])):
                if isinstance(message, ToolMessage) and message.name == PROPOSE_TOOL:
                    result = parse_tool_output(message)
                    if isinstance(result, dict) and result.get("ok"):
                        return "await_approval"
                    break
            return f"{role}_agent"

        return decide

    def await_approval(state: BusPulseAgentState) -> dict[str, Any]:
        proposal = next(parse_tool_output(m) for m in reversed(this_turn(state["messages"])) if isinstance(m, ToolMessage) and m.name == PROPOSE_TOOL)
        action = proposal["pending_action"]
        decision = interrupt({"type": "approval", "pending_action": action})  # the graph stops here until the person decides
        return {"pending_action": action, "approval_status": "APPROVED" if decision == "approve" else "REJECTED"}

    def execute_fleet_action(state: BusPulseAgentState, config: RunnableConfig) -> dict[str, Any]:
        """Runs only after a human decision. 'Executing' means writing the decision to the audit log (simulated action)."""
        action = state["pending_action"]
        approved = state["approval_status"] == "APPROVED"
        thread_id = config["configurable"]["thread_id"]
        saved = service.record_decision(db, "approve" if approved else "reject", action, thread_id)
        if approved:
            reply = f"Approved and recorded as action #{saved['action_id']}. This is a simulated action: nothing in the running system was changed."
        else:
            reply = f"Rejected. Nothing was changed. The refusal is recorded as action #{saved['action_id']}."
        return {"messages": [AIMessage(content=reply)], "action_id": saved["action_id"]}

    def finish(state: BusPulseAgentState) -> dict[str, Any]:
        """Collect what the tools returned this turn and check that every figure in the answer came from them."""
        messages = state["messages"]
        traces = tool_traces(messages)
        last = messages[-1]
        reply = text_of(last.content) if isinstance(last, AIMessage) else ""
        question = next((text_of(m.content) for m in reversed(messages) if isinstance(m, HumanMessage)), "")
        flagged = [] if state.get("approval_status") else ungrounded(reply, [t["output"] for t in traces], question)
        return {"tool_traces": traces, "ungrounded_numbers": flagged}

    graph = StateGraph(BusPulseAgentState)
    graph.add_node("coordinator", coordinator)
    graph.add_node("finish", finish)
    graph.add_node("await_approval", await_approval)
    graph.add_node("execute_fleet_action", execute_fleet_action)
    for role in ("commuter", "operator"):
        graph.add_node(f"{role}_agent", make_worker(role))
        graph.add_node(f"{role}_tools", ToolNode(tools[role]))
        graph.add_conditional_edges(f"{role}_agent", after_worker(role), {f"{role}_tools": f"{role}_tools", "finish": "finish"})
    graph.add_edge(START, "coordinator")
    graph.add_conditional_edges("coordinator", route_by_role, {"commuter_agent": "commuter_agent", "operator_agent": "operator_agent"})
    graph.add_conditional_edges("commuter_tools", after_tools("commuter"), {"commuter_agent": "commuter_agent", "await_approval": "await_approval"})
    graph.add_conditional_edges("operator_tools", after_tools("operator"), {"operator_agent": "operator_agent", "await_approval": "await_approval"})
    graph.add_edge("await_approval", "execute_fleet_action")
    graph.add_edge("execute_fleet_action", "finish")
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=checkpointer or InMemorySaver())
