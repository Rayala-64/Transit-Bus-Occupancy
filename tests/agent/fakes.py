"""A stand-in for the language model: it returns pre-written answers in order, so every test is free, fast and repeatable.

`ScriptedChat([...])` takes AIMessages (or functions of the messages it was shown). It records each request, so a test can
check what the model was shown (for example that the conversation memory arrived).
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult

_ids = itertools.count(1)


def call(name: str, **args: Any) -> AIMessage:
    """An AI message that asks for one tool call."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{next(_ids)}", "type": "tool_call"}])


def calls(*requests: tuple[str, dict[str, Any]]) -> AIMessage:
    """An AI message that asks for several tool calls at once (parallel tool calling)."""
    return AIMessage(content="", tool_calls=[{"name": n, "args": a, "id": f"call_{next(_ids)}", "type": "tool_call"} for n, a in requests])


def say(text: str) -> AIMessage:
    return AIMessage(content=text)


class ScriptedChat(BaseChatModel):
    script: list[Any]
    seen: list[list[BaseMessage]] = []
    bound_tools: list[str] = []

    def __init__(self, script: Sequence[AIMessage | Callable[[list[BaseMessage]], AIMessage] | Exception], **kwargs: Any) -> None:
        super().__init__(script=list(script), seen=[], bound_tools=[], **kwargs)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> ScriptedChat:
        # every worker shares this object, so keep every tool name that was ever offered
        self.bound_tools = sorted({*self.bound_tools, *(getattr(t, "name", str(t)) for t in tools)})
        return self

    def _generate(self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
        self.seen.append(list(messages))
        if not self.script:
            raise AssertionError("the scripted model was asked for more answers than the test prepared")
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        message = step(messages) if callable(step) else step
        return ChatResult(generations=[ChatGeneration(message=message)])

    @property
    def calls_made(self) -> int:
        return len(self.seen)
