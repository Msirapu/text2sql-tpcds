"""
LLM Client Factory
==================
Unified LLM interface with:
1. Robust JSON extraction (extract_json) — no json_mode by default
2. Per-call max_tokens — each caller sets realistic output budget
3. Smart retry on rate limits — parses Groq's retry-after value and
   waits exactly that long, then retries transparently. The user sees
   the Streamlit spinner; the system waits and retries rather than
   failing or degrading to a fallback.

Why no json_mode by default:
  Groq with json_mode=True returns 400 error if output is truncated.
  Without it we get the partial response and can extract gracefully.
  Each caller uses extract_json() which handles partial/wrapped JSON.

Why per-call max_tokens:
  The global LLM_MAX_TOKENS was 8192 which Groq counts against TPM
  even if the model only produces 100 tokens of actual output.
  Each call now declares its realistic output size:
    Planner:    500  (small JSON)
    Tree nav:   300  (tiny node list)
    SQL gen:    2000 (complex SQL)
    Critic:     300  (small JSON)
    Repair:     2000 (fixed SQL)
  Total TPM per happy-path query: ~6,060 (well under 8,000 limit)
"""

import asyncio
import contextvars
import json
import logging
import re
import time
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ── PER-REQUEST TOKEN ACCUMULATOR ───────────────────────────────
# Task-local (not a plain module global) so concurrent requests each
# get their own isolated running total under asyncio, even though
# every call_llm() invocation — planner, tree nav, sql gen, critic,
# repair — funnels through this one function regardless of which
# pipeline (Business query or Analyst DDL preview) is calling it.
_token_accumulator: "contextvars.ContextVar[Optional[Dict[str, int]]]" = (
    contextvars.ContextVar("llm_token_accumulator", default=None)
)


def reset_token_accumulator() -> None:
    """Start a fresh per-request token accumulator. Call once at the
    top of a pipeline run, before any call_llm() calls happen."""
    _token_accumulator.set({"input": 0, "output": 0})


def get_token_accumulator() -> Dict[str, int]:
    """Read the current accumulator without resetting it. Returns
    zeros if reset_token_accumulator() was never called in this
    context (e.g. call_llm used outside a tracked pipeline run)."""
    acc = _token_accumulator.get()
    if acc is None:
        return {"input": 0, "output": 0}
    return dict(acc)


def _accumulate_tokens(input_tokens: int, output_tokens: int) -> None:
    acc = _token_accumulator.get()
    if acc is None:
        return
    acc["input"] += input_tokens
    acc["output"] += output_tokens


def extract_json(text: str) -> Optional[Dict]:
    """
    Robustly extract JSON from LLM output.
    Handles: clean JSON, markdown-wrapped, trailing text, partial JSON.
    Never raises — returns None if extraction fails.
    """
    if not text:
        return None

    # Strip markdown code blocks
    text = re.sub(r'```(?:json)?\s*', '', text)
    text = re.sub(r'```\s*$', '', text)
    text = text.strip()

    # Try direct parse
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Find first { and try from there
    start = text.find('{')
    if start == -1:
        return None

    # Try progressively shorter substrings (handles truncated JSON)
    for end in range(len(text), start, -1):
        try:
            return json.loads(text[start:end])
        except json.JSONDecodeError:
            continue

    return None


def _parse_retry_after(error_str: str) -> int:
    """
    Parse the retry-after wait time from a Groq rate limit error message.

    Groq error messages contain text like:
      "Please try again in 30m39.456s"
      "Please try again in 5.2s"
      "Please try again in 1m0s"

    Returns wait time in seconds. Falls back to 30 seconds if unparseable.
    """
    # Match "Xm Y.Zs" format (minutes and seconds)
    match = re.search(r'try again in (\d+)m(\d+(?:\.\d+)?)s', error_str)
    if match:
        minutes = int(match.group(1))
        seconds = float(match.group(2))
        total = int(minutes * 60 + seconds) + 2  # +2s buffer
        return total

    # Match "X.Ys" format (seconds only)
    match = re.search(r'try again in (\d+(?:\.\d+)?)s', error_str)
    if match:
        seconds = float(match.group(1))
        return max(int(seconds) + 2, 5)  # at least 5s, +2s buffer

    return 30  # default fallback


async def call_llm(
    messages: List[Dict[str, str]],
    settings,
    json_mode: bool = False,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None
) -> Tuple[str, int, int]:
    """
    Call the configured LLM provider.
    Returns: (response_text, input_tokens, output_tokens)
    Auto-retries on rate limits, parsing the exact wait time from the error.
    """
    provider = settings.llm_provider.lower()
    model = settings.llm_model_name
    temp = temperature if temperature is not None else settings.llm_temperature
    max_tok = max_tokens if max_tokens is not None else settings.llm_max_tokens

    if provider == "groq":
        text, input_tokens, output_tokens = await _call_groq(
            messages, settings.groq_api_key, model, temp, max_tok, json_mode
        )
    elif provider == "openai":
        text, input_tokens, output_tokens = await _call_openai(
            messages, settings.openai_api_key, model, temp, max_tok, json_mode
        )
    else:
        raise ValueError(f"Unknown LLM provider: {provider}")

    _accumulate_tokens(input_tokens, output_tokens)
    return text, input_tokens, output_tokens


async def _call_groq(
    messages: List[Dict],
    api_key: str,
    model: str,
    temperature: float,
    max_tokens: int,
    json_mode: bool
) -> Tuple[str, int, int]:
    try:
        from groq import AsyncGroq
    except ImportError:
        raise ImportError("groq package not installed. Run: pip install groq")

    client = AsyncGroq(api_key=api_key)
    kwargs = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}

    max_retries = 5
    for attempt in range(max_retries):
        try:
            start = time.time()
            response = await client.chat.completions.create(**kwargs)
            latency = (time.time() - start) * 1000

            text = response.choices[0].message.content or ""
            input_tokens = response.usage.prompt_tokens if response.usage else 0
            output_tokens = response.usage.completion_tokens if response.usage else 0

            logger.debug(
                f"Groq: model={model} in={input_tokens} out={output_tokens} "
                f"TPM_billed={input_tokens+output_tokens} latency={latency:.0f}ms"
            )
            return text, input_tokens, output_tokens

        except Exception as e:
            error_str = str(e)
            is_rate_limit = "429" in error_str or "rate_limit" in error_str.lower()
            is_server_error = "500" in error_str or "502" in error_str or "503" in error_str

            if (is_rate_limit or is_server_error) and attempt < max_retries - 1:
                if is_rate_limit:
                    # Parse exact wait time from Groq's error message
                    wait_seconds = _parse_retry_after(error_str)
                else:
                    # Server errors: exponential backoff
                    wait_seconds = 5 * (attempt + 1)

                logger.warning(
                    f"Groq {'rate limit' if is_rate_limit else 'server error'} "
                    f"(attempt {attempt + 1}/{max_retries}) — "
                    f"waiting {wait_seconds}s before retry"
                )
                await asyncio.sleep(wait_seconds)
                continue

            logger.error(f"Groq API call failed after {attempt + 1} attempts: {e}")
            raise

    raise RuntimeError("Groq API call failed after all retries")


async def _call_openai(
    messages: List[Dict],
    api_key: str,
    model: str,
    temperature: float,
    max_tokens: int,
    json_mode: bool
) -> Tuple[str, int, int]:
    try:
        from openai import AsyncOpenAI
    except ImportError:
        raise ImportError("openai package not installed. Run: pip install openai")

    client = AsyncOpenAI(api_key=api_key)
    kwargs = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}

    max_retries = 5
    for attempt in range(max_retries):
        try:
            start = time.time()
            response = await client.chat.completions.create(**kwargs)
            latency = (time.time() - start) * 1000

            text = response.choices[0].message.content or ""
            input_tokens = response.usage.prompt_tokens if response.usage else 0
            output_tokens = response.usage.completion_tokens if response.usage else 0

            logger.debug(
                f"OpenAI: model={model} in={input_tokens} out={output_tokens} "
                f"latency={latency:.0f}ms"
            )
            return text, input_tokens, output_tokens

        except Exception as e:
            error_str = str(e)
            is_rate_limit = "429" in error_str or "rate_limit" in error_str.lower()
            if is_rate_limit and attempt < max_retries - 1:
                wait_seconds = _parse_retry_after(error_str)
                logger.warning(
                    f"OpenAI rate limit (attempt {attempt + 1}/{max_retries}) — "
                    f"waiting {wait_seconds}s before retry"
                )
                await asyncio.sleep(wait_seconds)
                continue
            logger.error(f"OpenAI API call failed: {e}")
            raise

    raise RuntimeError("OpenAI API call failed after all retries")
