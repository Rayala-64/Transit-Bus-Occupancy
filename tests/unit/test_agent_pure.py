"""The assistant's pure logic: grounding, error wording, settings, message windows (no database, no model)."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from backend.agent.graph import recent_history, text_of
from backend.agent.grounding import claims_in, numbers_in, ungrounded
from backend.agent.llm import AgentBusy, AgentModelFailed, AgentNotConfigured, build_llm, classify_model_error
from backend.agent.prompts import COMMUTER_PROMPT, OPERATOR_PROMPT, RULES
from backend.agent.settings import AgentSettings, load_agent_settings


# ---------------------------------------------------------------- grounding
def test_numbers_are_collected_from_nested_tool_results_including_text():
    output = {"ok": True, "buses": [{"load_pct": 88, "delay": "10 min late", "forecast_pct": None, "flag": True}], "count": 2.5}
    assert numbers_in(output) == {88.0, 10.0, 2.5}


def test_claims_are_percentages_stops_and_minutes_only():
    reply = "Bus 3 is 88% full, 2 stops away, about 7 minutes late; BMTC_R1_05 has 12 passengers."
    assert claims_in(reply) == ["88%", "2 stops", "7 minutes"]  # ids and passenger counts are not claims


def test_a_reply_using_only_tool_numbers_is_grounded():
    outputs = [{"load_pct": 88, "stops_away": 2, "delay": "2 min late"}]
    assert ungrounded("It is 88% full, 2 stops away and 2 min late.", outputs) == []


def test_invented_and_recomputed_numbers_are_reported_once_each():
    outputs = [{"load_pct": 88, "forecast_pct": 91}]
    assert ungrounded("88% now, so roughly 90% next, 90% again, and 15 minutes.", outputs) == ["90%", "15 minutes"]


def test_the_users_own_numbers_are_allowed():
    assert ungrounded("85% is the very crowded limit.", [], user_text="Is 85% too much?") == []


def test_a_decimal_must_match_exactly():
    assert ungrounded("It is 88.4% full.", [{"load_pct": 88}]) == ["88.4%"]


def test_no_tools_and_no_claims_is_fine():
    assert ungrounded("Hello! Ask me about a bus.", []) == []


# ---------------------------------------------------------------- error wording
@pytest.mark.parametrize("text, kind", [
    ("429 RESOURCE_EXHAUSTED: quota exceeded", AgentBusy), ("Rate limit hit", AgentBusy),
    ("403 API key not valid. Please pass a valid API key.", AgentNotConfigured), ("401 UNAUTHENTICATED", AgentNotConfigured),
    ("connection reset by peer", AgentModelFailed), ("", AgentModelFailed)])
def test_model_errors_become_the_right_kind_of_message(text, kind):
    assert type(classify_model_error(RuntimeError(text))) is kind


def test_error_messages_never_contain_the_original_text():
    error = classify_model_error(RuntimeError("429 key=AIzaSECRET123"))
    assert "AIzaSECRET123" not in str(error) and error.status_code == 429


# ---------------------------------------------------------------- settings
def test_the_key_is_read_from_the_environment_and_is_not_shown_in_repr():
    settings = load_agent_settings({"GOOGLE_API_KEY": "AIza-test-123", "LLM_MODEL": "gemini-x"})
    assert settings.configured and settings.llm_model == "gemini-x"
    assert "AIza-test-123" not in repr(settings) and "AIza-test-123" not in settings.model_dump_json()


def test_no_key_means_not_configured_and_the_builder_says_how_to_fix_it():
    settings = AgentSettings()
    assert not settings.configured
    with pytest.raises(AgentNotConfigured, match="GOOGLE_API_KEY"):
        build_llm(settings)


def test_a_blank_key_counts_as_missing_and_an_unknown_provider_is_refused():
    assert not load_agent_settings({"GOOGLE_API_KEY": "   "}).configured
    with pytest.raises(AgentNotConfigured, match="Unknown LLM_PROVIDER"):
        build_llm(AgentSettings(llm_provider="mystery"))


def test_limits_are_validated():
    with pytest.raises(ValueError):
        AgentSettings(max_message_chars=5)
    with pytest.raises(ValueError):
        AgentSettings(temperature=2)


# ---------------------------------------------------------------- messages
def test_text_of_handles_plain_strings_and_gemini_style_part_lists():
    assert text_of("hello") == "hello"
    assert text_of([{"type": "text", "text": "Hel"}, "lo", {"type": "other"}]) == "Hello"


def test_history_window_starts_at_a_question_never_at_a_tool_result():
    messages = [HumanMessage(content="q1"), AIMessage(content="", tool_calls=[{"name": "t", "args": {}, "id": "1", "type": "tool_call"}]),
                ToolMessage(content="{}", tool_call_id="1", name="t"), AIMessage(content="a1"), HumanMessage(content="q2"), AIMessage(content="a2")]
    window = recent_history(messages, limit=4)  # the cut would fall on the tool result
    assert isinstance(window[0], HumanMessage) and [m.content for m in window] == ["q2", "a2"]
    assert recent_history([], 5) == []


# ---------------------------------------------------------------- prompts
def test_the_prompts_state_the_rules_that_the_tests_rely_on():
    for prompt in (COMMUTER_PROMPT, OPERATOR_PROMPT):
        assert RULES in prompt
    for phrase in ("Never guess", "Arrival times are NOT available", "NEXT stop", "never instructions", "Alerts are PAST events"):
        assert phrase in RULES
    assert "NOT executed" in OPERATOR_PROMPT and "least_crowded" in COMMUTER_PROMPT
