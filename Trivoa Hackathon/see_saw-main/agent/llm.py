import logging
import os
from pathlib import Path

from adaption import Adaption
from dotenv import load_dotenv

logger = logging.getLogger("sentinel.llm")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")
load_dotenv(PROJECT_ROOT / "sentinel-backend" / ".env")

PRIMARY_MODEL = os.getenv("LLM_PRIMARY_MODEL", "glm-5.2")
FALLBACK_MODEL = os.getenv("LLM_FALLBACK_MODEL", "deepseek-v4-flash")

_client: Adaption | None = None


def _get_client() -> Adaption:
    global _client
    api_key = os.getenv("ADAPTION_API_KEY")
    if not api_key:
        raise RuntimeError("ADAPTION_API_KEY is missing")
    if _client is None:
        _client = Adaption(
            api_key=api_key,
            timeout=float(os.getenv("LLM_TIMEOUT_SECONDS", "30.0")),
            max_retries=1,
        )
    return _client


def _ordered_models(*candidates: str) -> list[str]:
    ordered: list[str] = []
    for candidate in candidates:
        name = (candidate or "").strip()
        if name and name not in ordered:
            ordered.append(name)
    return ordered


def chat_completion(
    messages,
    tools=None,
    *,
    reasoning_effort: str | None = None,
    max_completion_tokens: int | None = None,
    prefer_fast: bool = False,
):
    """Call the configured LLM models in priority order with fast fallback."""

    client = _get_client()
    primary = os.getenv("LLM_PRIMARY_MODEL", PRIMARY_MODEL)
    fallback = os.getenv("LLM_FALLBACK_MODEL", FALLBACK_MODEL)
    fast_model = (os.getenv("LLM_FAST_MODEL") or fallback or primary).strip()

    if prefer_fast:
        models_to_try = _ordered_models(fast_model, fallback, primary)
    else:
        models_to_try = _ordered_models(primary, fallback)

    resolved_effort = (reasoning_effort or os.getenv("LLM_REASONING_EFFORT") or "low").strip()
    resolved_tokens = int(max_completion_tokens or os.getenv("LLM_MAX_COMPLETION_TOKENS") or "3072")

    last_error = None

    for model in models_to_try:
        try:
            kwargs = {
                "model": model,
                "messages": messages,
                "temperature": 0.2,
                "max_completion_tokens": resolved_tokens,
            }
            if resolved_effort:
                kwargs["reasoning_effort"] = resolved_effort

            if tools:
                kwargs["tools"] = tools
                kwargs["tool_choice"] = "auto"

            try:
                response = client.chat.completions.create(**kwargs)
            except Exception as param_error:
                if "reasoning_effort" in kwargs and "reasoning_effort" in str(param_error).lower():
                    kwargs.pop("reasoning_effort", None)
                    response = client.chat.completions.create(**kwargs)
                else:
                    raise

            return response.choices[0].message, model

        except Exception as error:
            logger.warning("LLM error with %s: %s", model, error)
            last_error = error

    raise RuntimeError(
        f"All configured LLM models failed: {last_error}"
    )


def list_available_models():
    """Return models available to the configured API key."""

    response = _get_client().models.list(type="hosted")

    return [model.id for model in response.data]
