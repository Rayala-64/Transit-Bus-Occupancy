"""The grounding check: every number the assistant says must have come from a tool (Phase 5 "zero LLM arithmetic").

After each reply we collect the figures it mentions (percentages, "N stops", "N min") and look for each one in the tool
results of the same turn (and in the user's own message, so "is 85% a lot?" is not flagged). Anything left over is reported
to the dashboard, which shows a warning next to that reply. This catches a model that invents or recomputes a figure.
"""

from __future__ import annotations

import re
from typing import Any

CLAIM_PATTERNS = (
    re.compile(r"(\d+(?:\.\d+)?)\s*%"),
    re.compile(r"(\d+(?:\.\d+)?)\s+stops?\b"),
    re.compile(r"(\d+(?:\.\d+)?)\s*(?:min\b|mins\b|minutes?\b)"),
)
NUMBER = re.compile(r"\d+(?:\.\d+)?")


def numbers_in(value: Any) -> set[float]:
    """Every number inside a tool result, including those written in its text ("10 min late")."""
    found: set[float] = set()
    if isinstance(value, bool) or value is None:
        return found
    if isinstance(value, (int, float)):
        found.add(float(value))
    elif isinstance(value, str):
        found.update(float(n) for n in NUMBER.findall(value))
    elif isinstance(value, dict):
        for item in value.values():
            found |= numbers_in(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            found |= numbers_in(item)
    return found


def claims_in(reply: str) -> list[str]:
    """The figures the reply states, as they were written (e.g. '88%', '3 stops')."""
    out: list[str] = []
    for pattern in CLAIM_PATTERNS:
        for match in pattern.finditer(reply):
            out.append(match.group(0).strip())
    return out


def ungrounded(reply: str, tool_outputs: list[Any], user_text: str = "") -> list[str]:
    """Figures in `reply` that appear in no tool output and not in the user's message. Empty list = fully grounded."""
    allowed = numbers_in(user_text)
    for output in tool_outputs:
        allowed |= numbers_in(output)
    missing: list[str] = []
    for claim in claims_in(reply):
        value = float(NUMBER.search(claim).group(0))  # type: ignore[union-attr]
        if value not in allowed and claim not in missing:
            missing.append(claim)
    return missing
