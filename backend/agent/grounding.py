"""The grounding check: every number the assistant says must have come from a tool (Phase 5 "zero LLM arithmetic").

After each reply we collect the figures it mentions (percentages, "N stops", "N min") and look for each one in the tool
results of the same turn (and in the user's own message, so "is 85% a lot?" is not flagged). Anything left over is reported
to the dashboard, which shows a warning next to that reply. This catches a model that invents or recomputes a figure.
"""

from __future__ import annotations

import re
from typing import Any

MINUTES = re.compile(r"(\d+(?:\.\d+)?)\s*(?:simulated\s+)?(?:mins?|minutes?)\b", re.I)
VEHICLE = re.compile(r"\bBMTC_R\d+_\d+\b", re.I)
CLAIM_PATTERNS = (
    re.compile(r"(\d+(?:\.\d+)?)\s*%"),
    re.compile(r"(\d+(?:\.\d+)?)\s+stops?\b"),
    MINUTES,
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


def unsupported_waits(reply: str, tool_outputs: list[Any]) -> list[str]:
    """Bind boarding waits to the bus in the same sentence, independently of delay numbers."""
    estimates = {}
    for output in tool_outputs:
        if not isinstance(output, dict):
            continue
        for direction in output.get("directions", []):
            for bus in direction.get("buses", []):
                if "eta_minutes" in bus:
                    estimates[bus["vehicle_id"].upper()] = bus["eta_minutes"]

    missing = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n", reply):
        for match in MINUTES.finditer(sentence):
            before = sentence[:match.start()]
            after = sentence[match.end():]
            if re.match(r"\s+(late|early|behind|ahead|delayed|delay|gap|headway|hold)\b", after, re.I):
                continue
            if not estimates and not re.search(r"\b(arriv\w*|board\w*|eta|wait\w*|due|reach\w*)\b", sentence, re.I):
                continue
            vehicles = VEHICLE.findall(before) or VEHICLE.findall(after)
            minutes = float(match.group(1))
            if vehicles:
                supported = estimates.get(vehicles[-1].upper()) == minutes
            else:
                supported = len(estimates) == 1 and minutes in estimates.values()
            if not supported:
                missing.append(match.group(0))
    return missing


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
    return list(dict.fromkeys(missing + unsupported_waits(reply, tool_outputs)))
