"""OpenAI-compatible LLM client with retry/back-off.

One function, ``chat(messages)``, used for everything: conversation replies,
channel summarization, and fact extraction. Callers build the message list;
this module only handles transport and retries.
"""

import json
import os
import threading
import time

import httpx
from dotenv import load_dotenv

from utils import metrics
from utils.logger import logger

load_dotenv()

BASE_URL = os.environ.get("LLM_BASE_URL", "http://localhost:3002/v1")
API_KEY = os.environ.get("LLM_API_KEY", "freellmapi")
MODEL = os.environ.get("LLM_MODEL", "auto")
FAST_MODEL = os.environ.get("LLM_FAST_MODEL", "").strip() or MODEL
FALLBACK_MODELS = [
    m.strip() for m in os.environ.get("LLM_FALLBACK_MODEL", "").split(",") if m.strip()
]
STREAM_ENABLED = os.environ.get("LLM_STREAM", "1").strip().lower() not in ("0", "false", "no")

_current_model = MODEL


def get_model() -> str:
    """Return the active chat model (runtime override if set, else env default)."""
    return _current_model


def set_model(model_id: str, *, persist: bool = True) -> str:
    """Override the active chat model at runtime and optionally persist it in SQLite."""
    global _current_model
    _current_model = str(model_id).strip()
    if persist:
        try:
            from memory import store
            store.set_setting("llm_model", _current_model)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed persisting llm_model: %s", exc)
    return _current_model


def reset_model(*, persist: bool = True) -> str:
    """Revert the active chat model to the env default ``MODEL``."""
    global _current_model
    _current_model = MODEL
    if persist:
        try:
            from memory import store
            store.delete_setting("llm_model")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed clearing persisted llm_model: %s", exc)
    return _current_model


def load_persisted_model() -> str:
    """Restore a previously saved ``llm_model`` from SQLite, if any."""
    global _current_model
    try:
        from memory import store
        saved = store.get_setting("llm_model")
        if saved:
            _current_model = saved
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed loading persisted llm_model: %s", exc)
    return _current_model

_MAX_RETRIES = 3


def _is_retryable_status(status_code: int) -> bool:
    """Retry only transient statuses: 408, 429, and 5xx."""
    return status_code in (408, 429) or status_code >= 500


def _retry_delay(attempt: int, resp: httpx.Response | None = None) -> float:
    """Honor Retry-After header (capped at 30s), else exponential backoff."""
    if resp is not None:
        ra = resp.headers.get("retry-after")
        if ra:
            try:
                val = float(ra.strip())
                if val > 0:
                    return min(val, 30.0)
            except ValueError:
                pass
    return float(2 ** attempt)


def _candidate_models(model: str | None) -> list[str]:
    """Return primary model followed by configured fallback models (deduplicated)."""
    primary = model or get_model()
    seen = {primary}
    out = [primary]
    for fb in FALLBACK_MODELS:
        if fb and fb not in seen:
            seen.add(fb)
            out.append(fb)
    return out

_client_lock = threading.Lock()
_client: httpx.Client | None = None


def _get_client() -> httpx.Client:
    """Return a shared pooled httpx.Client (lazy-initialized, thread-safe)."""
    global _client
    if _client is None or _client.is_closed:
        with _client_lock:
            if _client is None or _client.is_closed:
                _client = httpx.Client(
                    limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
                )
    return _client


def close_client() -> None:
    """Close the shared HTTP client cleanly (e.g. on shutdown)."""
    global _client
    with _client_lock:
        if _client is not None and not _client.is_closed:
            _client.close()
        _client = None


def chat(messages, *, model=None, timeout=60, temperature=None) -> str | None:
    """Send a chat-completions request. Returns assistant text, or None on failure."""
    msg = chat_message(messages, model=model, timeout=timeout, temperature=temperature)
    return None if msg is None else msg.get("content")


def chat_message(messages, *, model=None, timeout=60, temperature=None, tools=None,
                 tool_choice=None) -> dict | None:
    """Like ``chat`` but returns the full assistant message dict (so callers can
    inspect ``tool_calls``). Returns None on failure. When ``tools`` is given the
    request advertises them; ``tool_choice`` defaults to 'auto' in that case.
    """
    client = _get_client()
    candidates = _candidate_models(model)
    t0 = time.monotonic()

    for idx, candidate in enumerate(candidates):
        payload = {"model": candidate, "messages": messages}
        if temperature is not None:
            payload["temperature"] = temperature
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice or "auto"

        for attempt in range(1, _MAX_RETRIES + 1):
            try:
                resp = client.post(
                    f"{BASE_URL}/chat/completions",
                    json=payload,
                    headers={"Authorization": f"Bearer {API_KEY}"},
                    timeout=timeout,
                )
                if resp.status_code == 429:
                    if attempt >= _MAX_RETRIES:
                        logger.warning("Rate limited on %s (%s/%s)", candidate, attempt, _MAX_RETRIES)
                        break
                    wait = _retry_delay(attempt, resp)
                    logger.warning("Rate limited; retry in %ss (%s/%s)", wait, attempt, _MAX_RETRIES)
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
                body = resp.json()
                usage = body.get("usage") or {}
                metrics.record_llm(
                    (time.monotonic() - t0) * 1000.0,
                    prompt_tokens=usage.get("prompt_tokens", 0),
                    completion_tokens=usage.get("completion_tokens", 0),
                    ok=True,
                )
                return body["choices"][0]["message"]
            except httpx.HTTPStatusError as e:
                code = e.response.status_code
                if not _is_retryable_status(code):
                    logger.warning("Non-retryable HTTP %s on model %s", code, candidate)
                    break
                if attempt >= _MAX_RETRIES:
                    logger.warning("HTTP %s on %s (%s/%s)", code, candidate, attempt, _MAX_RETRIES)
                    break
                wait = _retry_delay(attempt, e.response)
                logger.warning("HTTP %s; retry in %ss (%s/%s)", code, wait, attempt, _MAX_RETRIES)
                time.sleep(wait)
            except Exception as e:  # noqa: BLE001 - transport errors are non-fatal, we retry
                logger.error("LLM error: %s", e)
                if attempt >= _MAX_RETRIES:
                    break
                time.sleep(2 ** attempt)

        if idx + 1 < len(candidates):
            logger.warning("Model %s failed; trying fallback model %s", candidate, candidates[idx + 1])

    metrics.record_llm((time.monotonic() - t0) * 1000.0, ok=False)
    logger.error("Max retries reached for LLM API.")
    return None


def chat_stream(messages, *, model=None, timeout=60, temperature=None, tools=None,
                tool_choice=None, on_delta=None) -> dict | None:
    """Streaming variant of ``chat_message`` using SSE.

    Calls ``on_delta(accumulated_text)`` as content tokens arrive (only when no
    tool calls are present). Returns the assembled assistant message dict in the
    same shape as ``chat_message``, or falls back to ``chat_message`` if the
    provider returns non-SSE JSON or rejects streaming before emitting tokens.
    """
    payload = {"model": model or get_model(), "messages": messages, "stream": True}
    if temperature is not None:
        payload["temperature"] = temperature
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = tool_choice or "auto"

    client = _get_client()
    t0 = time.monotonic()
    for attempt in range(1, _MAX_RETRIES + 1):
        emitted_any = False
        try:
            with client.stream(
                "POST",
                f"{BASE_URL}/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {API_KEY}"},
                timeout=timeout,
            ) as resp:
                if resp.status_code == 429:
                    if attempt >= _MAX_RETRIES:
                        break
                    wait = _retry_delay(attempt, resp)
                    logger.warning("Rate limited (stream); retry in %ss (%s/%s)", wait, attempt, _MAX_RETRIES)
                    time.sleep(wait)
                    continue
                resp.raise_for_status()

                ctype = (resp.headers.get("content-type") or "").lower()
                if "application/json" in ctype:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
                    usage = data.get("usage") or {}
                    metrics.record_llm(
                        (time.monotonic() - t0) * 1000.0,
                        prompt_tokens=usage.get("prompt_tokens", 0),
                        completion_tokens=usage.get("completion_tokens", 0),
                        ok=True,
                    )
                    msg = data["choices"][0]["message"]
                    if on_delta and msg.get("content") and not msg.get("tool_calls"):
                        on_delta(msg["content"])
                    return msg

                content_parts: list[str] = []
                reasoning_parts: list[str] = []
                tool_calls_by_idx: dict[int, dict] = {}
                usage: dict = {}

                for raw_line in resp.iter_lines():
                    if not raw_line:
                        continue
                    line = raw_line.strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(chunk.get("usage"), dict) and chunk["usage"]:
                        usage = chunk["usage"]
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}

                    rc = delta.get("reasoning_content") or delta.get("reasoning")
                    if rc:
                        reasoning_parts.append(rc)

                    for tc in delta.get("tool_calls") or []:
                        idx = tc.get("index", 0)
                        entry = tool_calls_by_idx.setdefault(
                            idx,
                            {"id": "", "type": tc.get("type", "function"), "function": {"name": "", "arguments": ""}},
                        )
                        if tc.get("id"):
                            entry["id"] = tc["id"]
                        if tc.get("type"):
                            entry["type"] = tc["type"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            entry["function"]["name"] += fn["name"]
                        if fn.get("arguments"):
                            entry["function"]["arguments"] += fn["arguments"]

                    text_piece = delta.get("content")
                    if text_piece:
                        content_parts.append(text_piece)
                        emitted_any = True
                        if on_delta is not None and not tool_calls_by_idx:
                            try:
                                on_delta("".join(content_parts))
                            except Exception:  # noqa: BLE001
                                pass

                msg: dict = {
                    "role": "assistant",
                    "content": "".join(content_parts) if content_parts else None,
                }
                if reasoning_parts:
                    msg["reasoning_content"] = "".join(reasoning_parts)
                if tool_calls_by_idx:
                    msg["tool_calls"] = [tool_calls_by_idx[i] for i in sorted(tool_calls_by_idx)]
                metrics.record_llm(
                    (time.monotonic() - t0) * 1000.0,
                    prompt_tokens=usage.get("prompt_tokens", 0),
                    completion_tokens=usage.get("completion_tokens", 0),
                    ok=True,
                )
                return msg
        except httpx.HTTPStatusError as e:
            code = e.response.status_code
            if not emitted_any and code in (400, 404, 422, 501):
                logger.info("Stream rejected (HTTP %s); falling back to chat_message", code)
                return chat_message(
                    messages, model=model, timeout=timeout, temperature=temperature,
                    tools=tools, tool_choice=tool_choice,
                )
            if not _is_retryable_status(code):
                logger.warning("Non-retryable stream HTTP %s", code)
                break
            if attempt >= _MAX_RETRIES:
                break
            wait = _retry_delay(attempt, e.response)
            logger.warning("Stream HTTP %s; retry in %ss (%s/%s)", code, wait, attempt, _MAX_RETRIES)
            time.sleep(wait)
        except Exception as e:  # noqa: BLE001
            logger.error("LLM stream error: %s", e)
            if attempt >= _MAX_RETRIES:
                break
            time.sleep(2 ** attempt)

    logger.error("Max retries reached for LLM stream API; falling back to chat_message.")
    return chat_message(
        messages, model=model, timeout=timeout, temperature=temperature,
        tools=tools, tool_choice=tool_choice,
    )


_ORIGINAL_CHAT_MESSAGE = chat_message
_ORIGINAL_CHAT_STREAM = chat_stream
