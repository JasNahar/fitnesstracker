"""Gemini chat models via LangChain, tried in order (free-tier models are often briefly overloaded)."""
import logging
import os
import time

from .rag import google_key

log = logging.getLogger("fitdhaba.llm")

GEMINI_MODELS = [m.strip() for m in os.getenv(
    "GEMINI_MODELS", "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.5-flash").split(",") if m.strip()]


def make_llms(temperature: float = 0.3) -> list[tuple[str, object]]:
    if not google_key():
        return []
    from langchain_google_genai import ChatGoogleGenerativeAI

    llms = []
    for model in GEMINI_MODELS:
        kwargs = {} if "lite" in model else {"temperature": temperature}  # lite models ignore temperature
        llms.append((model, ChatGoogleGenerativeAI(model=model, google_api_key=google_key(), max_retries=0,
                                                   timeout=25, **kwargs)))
    return llms


LLMS = make_llms()
COOLDOWN_SECONDS = 90
_failed_at: dict[str, float] = {}


def invoke_with_fallback(build, messages):
    """``build(llm)`` returns a runnable (e.g. ``llm.bind_tools(...)``); try each model until one answers.
    Returns (model_name, response)."""
    errors = []
    now = time.time()
    # Models that failed recently go to the back of the queue instead of being retried first.
    ordered = sorted(LLMS, key=lambda item: now - _failed_at.get(item[0], 0) < COOLDOWN_SECONDS)
    for name, llm in ordered:
        try:
            response = build(llm).invoke(messages)
            _failed_at.pop(name, None)
            return name, response
        except Exception as exc:  # rate limit, overload, timeout... try the next model
            _failed_at[name] = time.time()
            log.warning("Model %s failed: %s", name, str(exc)[:200])
            errors.append(f"{name}: {str(exc)[:120]}")
    raise RuntimeError("All Gemini models failed. " + " | ".join(errors))


def text_of(msg) -> str:
    content = msg.content
    if isinstance(content, list):
        return "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    return content or ""
