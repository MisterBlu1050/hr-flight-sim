"""Single LLM access point. All engine LLM calls go through this module so
tests can stub it.

Verified against Ollama /v1 (2026-06-10):
- `think: false` is NOT honored through the OpenAI-compat layer (output goes
  to a `reasoning` field, content empty).
- `reasoning_effort: "none"` IS honored: clean JSON in content, no reasoning
  tokens. Used on all structured calls, with max_tokens>=1024 as fallback
  headroom per spec.
"""
import json
import logging
import os
from typing import Callable

import httpx

log = logging.getLogger("gold_orac.llm")

LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "http://localhost:11434/v1")
LLM_MODEL = os.environ.get("LLM_MODEL", "gemma4:26b")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "ollama")

TIMEOUT = httpx.Timeout(180.0, connect=10.0)


class LLMUnavailableError(Exception):
    """Endpoint down / network failure — surfaced as a clear UI error."""


class LLMInvalidResponseError(Exception):
    """Structured response failed JSON parse or validation after retry."""


def _post_chat(payload: dict) -> str:
    """Raw chat completion; returns message content. Raises LLMUnavailableError."""
    try:
        resp = httpx.post(
            f"{LLM_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {LLM_API_KEY}"},
            json=payload,
            timeout=TIMEOUT,
        )
        resp.raise_for_status()
    except (httpx.HTTPError, OSError) as e:
        raise LLMUnavailableError(f"LLM endpoint unreachable: {e}") from e
    data = resp.json()
    return data["choices"][0]["message"]["content"]


def npc_reply(messages: list[dict]) -> str:
    """Free-text NPC reply. Temperature 0.7."""
    return _post_chat(
        {
            "model": LLM_MODEL,
            "temperature": 0.7,
            "max_tokens": 1024,
            "reasoning_effort": "none",
            "messages": messages,
        }
    )


def free_text(messages: list[dict]) -> str:
    """Free-text deterministic call (debrief narrative, summaries). Temperature 0.0."""
    return _post_chat(
        {
            "model": LLM_MODEL,
            "temperature": 0.0,
            "max_tokens": 1024,
            "reasoning_effort": "none",
            "messages": messages,
        }
    )


def structured_call(
    messages: list[dict],
    validator: Callable[[dict], str | None],
) -> dict:
    """Structured JSON call: temperature 0, reasoning disabled, json_object mode.

    `validator` receives the parsed dict and returns an error string or None.
    Out-of-range values count as INVALID. Retries once; raises
    LLMInvalidResponseError on second failure (caller applies its fallback).
    """
    payload = {
        "model": LLM_MODEL,
        "temperature": 0.0,
        "max_tokens": 1024,
        "reasoning_effort": "none",
        "response_format": {"type": "json_object"},
        "messages": messages,
    }
    last_err = ""
    for attempt in (1, 2):
        content = _post_chat(payload)
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as e:
            last_err = f"invalid JSON: {e}"
            log.warning("structured call attempt %d: %s", attempt, last_err)
            continue
        err = validator(parsed)
        if err is None:
            return parsed
        last_err = f"validation failed: {err}"
        log.warning("structured call attempt %d: %s", attempt, last_err)
    raise LLMInvalidResponseError(last_err)
