"""The data that travels through the graph and is remembered per conversation thread."""

from __future__ import annotations

from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class BusPulseAgentState(TypedDict, total=False):
    run_id: str
    messages: Annotated[list[AnyMessage], add_messages]  # the whole conversation (this is the memory)
    role: Literal["commuter", "operator", "auto"]  # chosen by the dashboard toggle
    delegated_to: Literal["commuter_agent", "operator_agent"]
    tool_traces: list[dict[str, Any]]  # tools called THIS turn, with their results (shown in the UI)
    ungrounded_numbers: list[str]
    pending_action: dict[str, Any] | None  # set when the operator specialist proposes an intervention
    approval_status: Literal["PENDING", "APPROVED", "REJECTED"] | None
    action_id: int | None
