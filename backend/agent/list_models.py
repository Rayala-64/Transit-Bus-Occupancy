"""Which Gemini models can your key use?   Run:  python -m backend.agent.list_models   (with the project's .venv)

Put the name you want in .env as LLM_MODEL (without the "models/" prefix). Prefer a "flash" model: fast and the most generous free quota.
"""

from __future__ import annotations

import sys

from backend.agent.settings import load_agent_settings


def main() -> int:
    settings = load_agent_settings()
    if not settings.configured:
        print("No key found. Put GOOGLE_API_KEY=... in .env first (free key: https://aistudio.google.com/apikey).", file=sys.stderr)
        return 1
    from google import genai  # installed with langchain-google-genai

    try:
        client = genai.Client(api_key=settings.google_api_key.get_secret_value())  # type: ignore[union-attr]
        names = sorted(
            model.name.removeprefix("models/") for model in client.models.list()
            if "generateContent" in (getattr(model, "supported_actions", None) or ["generateContent"]))
    except Exception as error:  # a rejected key, no network ...
        print(f"Could not list the models: {type(error).__name__}. Check the key and the internet connection.", file=sys.stderr)
        return 1
    print(f"Models that can generate text for this key ({len(names)}):")
    for name in names:
        print(("  * " if "flash" in name else "    ") + name)
    print(f"\nCurrently selected: LLM_MODEL={settings.llm_model}  (change it in .env)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
