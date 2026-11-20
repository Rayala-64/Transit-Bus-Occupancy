"""The AI assistant's endpoints. The work is done by backend/agent/runtime.py; this file only connects it to HTTP."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from backend.agent.runtime import AgentRuntime
from backend.agent.schemas import ActionRow, ApproveRequest, ApproveResponse, ChatRequest, ChatResponse

router = APIRouter(prefix="/api/agent", tags=["agent"])


def get_agent(request: Request) -> AgentRuntime:
    return request.app.state.agent


@router.get("/status")
def status(agent: AgentRuntime = Depends(get_agent)):
    """Lets the dashboard say 'not configured' up front. Never includes the key."""
    return {"available": agent.available, "provider": agent.settings.llm_provider, "model": agent.settings.llm_model,
            "max_message_chars": agent.settings.max_message_chars}


@router.post("/chat", response_model=ChatResponse)
def chat(body: ChatRequest, agent: AgentRuntime = Depends(get_agent)):
    """Ask a question. Answers 200 with status DONE, or with PENDING_APPROVAL when the operator specialist proposed an action."""
    return agent.chat(body)


@router.post("/approve", response_model=ApproveResponse)
def approve(body: ApproveRequest, agent: AgentRuntime = Depends(get_agent)):
    """Approve or reject the action a conversation is waiting on. 409 when nothing is waiting."""
    return agent.decide(body)


@router.get("/actions", response_model=list[ActionRow])
def actions(limit: Annotated[int, Query(ge=1, le=100)] = 20, agent: AgentRuntime = Depends(get_agent)):
    """The audit log of operator decisions, newest first."""
    return agent.actions(limit)
