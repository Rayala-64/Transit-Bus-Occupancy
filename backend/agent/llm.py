"""Building the language model, and turning its failures into messages a person can act on."""

from __future__ import annotations

from typing import Any

from backend.agent.settings import AgentSettings


class AgentError(RuntimeError):
    """Base of the errors the API maps to HTTP statuses."""

    status_code = 500


class AgentBadInput(AgentError):
    status_code = 422


class AgentNotConfigured(AgentError):
    status_code = 503


class AgentBusy(AgentError):
    """The model's quota or our own rate limit is used up for now."""

    status_code = 429


class AgentModelFailed(AgentError):
    status_code = 502


class AgentConflict(AgentError):
    """The request does not fit the conversation's state (for example an approval when nothing is pending)."""

    status_code = 409


NOT_CONFIGURED = "The AI assistant is not configured. Put a free Google AI Studio key in .env as GOOGLE_API_KEY and restart the API."


def build_llm(settings: AgentSettings) -> Any:
    """The chat model. Only Google Gemini is wired up; the provider name is a setting so another can be added here."""
    if settings.llm_provider != "google":
        raise AgentNotConfigured(f"Unknown LLM_PROVIDER '{settings.llm_provider}'. Supported: google.")
    if not settings.configured:
        raise AgentNotConfigured(NOT_CONFIGURED)
    from langchain_google_genai import ChatGoogleGenerativeAI  # imported here so tests and the API start without the key

    return ChatGoogleGenerativeAI(
        model=settings.llm_model, google_api_key=settings.google_api_key.get_secret_value(),  # type: ignore[union-attr]
        temperature=settings.temperature, max_retries=0, timeout=60)


def classify_model_error(error: Exception) -> AgentError:
    """Turn whatever the model library raised into one of our errors, without leaking the key or a stack trace."""
    text = str(error)
    lowered = text.lower()
    if any(word in lowered for word in ("429", "resource_exhausted", "quota", "rate limit", "rate-limit")):
        return AgentBusy("The free AI quota is busy right now. Wait about a minute and ask again.")
    if any(word in lowered for word in ("api key", "api_key", "401", "403", "permission", "unauthenticated", "invalid argument: api")):
        return AgentNotConfigured("The AI service rejected the API key. Check GOOGLE_API_KEY in .env.")
    return AgentModelFailed("The AI service failed to answer. Try again in a moment.")


def is_busy(error: Exception) -> bool:
    return isinstance(classify_model_error(error), AgentBusy)
