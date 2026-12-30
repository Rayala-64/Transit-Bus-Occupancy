"""What the assistant's API sends and receives (mirrored by frontend/src/types/transit.ts)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AgentModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChatRequest(AgentModel):
    thread_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    message: str = Field(min_length=1)  # the maximum length is a setting, checked by the service
    role: Literal["commuter", "operator", "auto"] = "auto"


class ApproveRequest(AgentModel):
    thread_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    decision: Literal["approve", "reject"]


class ToolTrace(AgentModel):
    tool: str
    args: dict[str, Any]
    output: Any  # the tool's result exactly as the model saw it


class PendingAction(AgentModel):
    action_type: Literal["DISPATCH_RESERVE_BUS", "HOLD_AT_STOP_FOR_HEADWAY", "SHORT_TURN_BUS"]
    route_id: str
    route_name: str
    target_vehicle_id: str | None
    target_stop_id: str | None
    target_stop_name: str | None
    rationale: str


class ExecutionEvent(AgentModel):
    node: str
    tools: list[str] = Field(default_factory=list)
    elapsed_ms: float | None = None


class TurnExecution(AgentModel):
    run_id: str
    events: list[ExecutionEvent]
    duration_ms: float | None = None


class ChatResponse(TurnExecution):
    thread_id: str
    reply: str
    delegated_to: Literal["commuter_agent", "operator_agent"]
    status: Literal["DONE", "PENDING_APPROVAL"]
    tool_traces: list[ToolTrace]
    pending_action: PendingAction | None = None
    ungrounded_numbers: list[str] = []  # numbers in the reply that no tool returned (the UI warns about these)


class ApproveResponse(TurnExecution):
    thread_id: str
    reply: str
    status: Literal["DONE"]
    decision: Literal["APPROVED", "REJECTED"]
    action_id: int


class ActionRow(AgentModel):
    action_id: int
    decided_at: datetime
    sim_time: datetime | None
    status: Literal["APPROVED", "REJECTED"]
    action_type: str
    route_id: str
    route_name: str | None
    target_vehicle_id: str | None
    target_stop_id: str | None
    target_stop_name: str | None
    rationale: str
