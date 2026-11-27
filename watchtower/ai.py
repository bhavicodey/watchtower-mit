"""AI provider interface. One function: `complete()`.

    AI_PROVIDER=claude    (default) Anthropic Claude Messages API
    AI_PROVIDER=cerebras  Cerebras OpenAI-compatible chat completions

Claude uses the official `anthropic` Python SDK when it is installed
(`pip install -r requirements.txt`). If it is not installed, Watchtower
falls back to calling the same Messages API with the standard library, so
the app still runs. Cerebras always uses the standard library.

Keys come only from .env / the environment (see config.py). They are never
logged or sent to the browser.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"

try:  # optional dependency
    import anthropic  # type: ignore
except Exception:  # pragma: no cover - depends on the user's install
    anthropic = None


class AIError(Exception):
    pass


def _squash(body: str) -> str:
    return re.sub(r"\s+", " ", body or "")[:200]


Delta = Optional[Callable[[str, str], None]]  # on_delta(kind, text), kind = "text" | "thinking"


def complete(settings, system: str, user_text: str, image_data_url: str | None = None,
             max_tokens: int = 4000, on_delta: Delta = None) -> dict:
    """Run one model call. Returns {text, thinking, ms, tokens, model, provider}."""
    provider = settings.provider
    if provider == "cerebras":
        return _cerebras(settings, system, user_text, image_data_url, max_tokens)
    if provider == "claude":
        if not settings.anthropic_key:
            raise AIError("No ANTHROPIC_API_KEY in .env. Add one, or use Demo mode.")
        if anthropic is not None:
            return _claude_sdk(settings, system, user_text, image_data_url, max_tokens, on_delta)
        return _claude_http(settings, system, user_text, image_data_url, max_tokens, on_delta)
    raise AIError(f"Unknown AI_PROVIDER '{provider}'. Use claude or cerebras.")


# ------------------------------------------------------------------ Claude

def split_data_url(url: str) -> tuple:
    m = re.match(r"^data:(image/(?:png|jpeg));base64,(.+)$", url or "", re.S)
    if not m:
        raise AIError("Image must be a PNG or JPEG data URL.")
    return m.group(1), m.group(2)


def claude_request(settings, system: str, user_text: str, image_data_url: str | None, max_tokens: int) -> dict:
    """Request body for the Claude Messages API (shared by SDK and HTTP paths).

    No temperature/top_p: current Claude models reject non-default values.
    Thinking is adaptive with summarized display so the UI can show it.
    """
    content: list = []
    if image_data_url:
        media, data = split_data_url(image_data_url)
        content.append({"type": "image", "source": {"type": "base64", "media_type": media, "data": data}})
    content.append({"type": "text", "text": user_text})
    body = {
        "model": settings.model,
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": content}],
    }
    if settings.show_thinking:
        body["thinking"] = {"type": "adaptive", "display": "summarized"}
    if settings.effort:
        body["output_config"] = {"effort": settings.effort}
    return body


def _claude_sdk(settings, system, user_text, image, max_tokens, on_delta) -> dict:
    client = anthropic.Anthropic(api_key=settings.anthropic_key, max_retries=2, timeout=120)
    body = claude_request(settings, system, user_text, image, max_tokens)
    text, thinking = [], []
    t0 = time.perf_counter()
    try:
        with client.messages.stream(**body) as stream:
            for ev in stream:
                if getattr(ev, "type", "") != "content_block_delta":
                    continue
                d = ev.delta
                if d.type == "text_delta":
                    text.append(d.text)
                    on_delta and on_delta("text", d.text)
                elif d.type == "thinking_delta" and d.thinking:
                    thinking.append(d.thinking)
                    on_delta and on_delta("thinking", d.thinking)
            final = stream.get_final_message()
    except anthropic.APIStatusError as e:  # type: ignore[attr-defined]
        raise AIError(explain_claude(e.status_code, str(getattr(e, "message", e))))
    except anthropic.APIConnectionError as e:  # type: ignore[attr-defined]
        raise AIError(f"Could not reach the Claude API: {e}")
    usage = getattr(final, "usage", None)
    return {"text": "".join(text).strip(), "thinking": "".join(thinking).strip(),
            "ms": round((time.perf_counter() - t0) * 1000),
            "tokens": getattr(usage, "output_tokens", None),
            "model": getattr(final, "model", settings.model), "provider": "claude",
            "stop_reason": getattr(final, "stop_reason", None)}


def parse_sse(lines):
    """Yield JSON payloads from an iterable of SSE byte/str lines."""
    for raw in lines:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            yield json.loads(payload)
        except json.JSONDecodeError:
            continue


def _claude_http(settings, system, user_text, image, max_tokens, on_delta) -> dict:
    body = claude_request(settings, system, user_text, image, max_tokens)
    body["stream"] = True
    req = urllib.request.Request(ANTHROPIC_URL, data=json.dumps(body).encode(), headers={
        "x-api-key": settings.anthropic_key, "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json", "user-agent": "Watchtower/1.0"})
    text, thinking = [], []
    out_tokens, model, stop = None, settings.model, None
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            for ev in parse_sse(r):
                et = ev.get("type")
                if et == "message_start":
                    model = (ev.get("message") or {}).get("model", model)
                elif et == "content_block_delta":
                    d = ev.get("delta") or {}
                    if d.get("type") == "text_delta":
                        text.append(d.get("text", ""))
                        on_delta and on_delta("text", d.get("text", ""))
                    elif d.get("type") == "thinking_delta" and d.get("thinking"):
                        thinking.append(d["thinking"])
                        on_delta and on_delta("thinking", d["thinking"])
                elif et == "message_delta":
                    out_tokens = (ev.get("usage") or {}).get("output_tokens", out_tokens)
                    stop = (ev.get("delta") or {}).get("stop_reason", stop)
                elif et == "error":
                    raise AIError("Claude API error: " + str((ev.get("error") or {}).get("message", ev)))
    except urllib.error.HTTPError as e:
        raise AIError(explain_claude(e.code, e.read().decode("utf-8", "replace")))
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise AIError(f"Could not reach the Claude API: {getattr(e, 'reason', e)}")
    return {"text": "".join(text).strip(), "thinking": "".join(thinking).strip(),
            "ms": round((time.perf_counter() - t0) * 1000), "tokens": out_tokens,
            "model": model, "provider": "claude", "stop_reason": stop}


def explain_claude(code: int, body: str) -> str:
    hint = {401: "The Claude API rejected the key. Check ANTHROPIC_API_KEY in .env.",
            403: "This Claude API key is not allowed to use that model.",
            404: "Model not found. Check AI_MODEL in .env (for example claude-opus-5-5 or claude-haiku-5-5).",
            429: "Claude API rate limit reached. Wait a minute and run again.",
            529: "The Claude API is overloaded right now. Try again shortly."}.get(code)
    return hint or f"Claude API error {code}: {_squash(body)}"


# ------------------------------------------------------------------ Cerebras (optional)

def _cerebras(settings, system, user_text, image, max_tokens) -> dict:
    """Cerebras OpenAI-compatible endpoint. Kept so the team can switch back
    with AI_PROVIDER=cerebras. Model from CEREBRAS_MODEL (default qwen-3.8-27b)."""
    if not settings.cerebras_key:
        raise AIError("No CEREBRAS_API_KEY in .env. Add one, set AI_PROVIDER=claude, or use Demo mode.")
    content = user_text
    if image:
        content = [{"type": "text", "text": user_text}, {"type": "image_url", "image_url": {"url": image}}]
    payload = {"model": settings.cerebras_model, "max_completion_tokens": max_tokens,
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}
    if settings.cerebras_reasoning_effort:
        payload["reasoning_effort"] = settings.cerebras_reasoning_effort
    headers = {"Authorization": f"Bearer {settings.cerebras_key}", "Content-Type": "application/json",
               "User-Agent": "Watchtower/1.0"}

    def send(p):
        req = urllib.request.Request(settings.cerebras_base_url + "/chat/completions",
                                     data=json.dumps(p).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.loads(r.read().decode("utf-8"))

    t0 = time.perf_counter()
    try:
        try:
            data = send(payload)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code == 400 and "reasoning" in body.lower() and "reasoning_effort" in payload:
                payload.pop("reasoning_effort")
                data = send(payload)
            else:
                raise AIError(explain_cerebras(e.code, body))
    except urllib.error.HTTPError as e:
        raise AIError(explain_cerebras(e.code, e.read().decode("utf-8", "replace")))
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise AIError(f"Could not reach Cerebras: {getattr(e, 'reason', e)}")
    try:
        msg = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        raise AIError("Cerebras returned an unexpected response shape.")
    return {"text": (msg.get("content") or "").strip(),
            "thinking": (msg.get("reasoning") or msg.get("reasoning_content") or "").strip(),
            "ms": round((time.perf_counter() - t0) * 1000),
            "tokens": (data.get("usage") or {}).get("completion_tokens"),
            "model": data.get("model") or settings.cerebras_model, "provider": "cerebras"}


def explain_cerebras(code: int, body: str) -> str:
    hint = {401: "Cerebras rejected the API key. Check CEREBRAS_API_KEY in .env.",
            404: "Cerebras model not found. Set CEREBRAS_MODEL in .env.",
            429: "Cerebras rate limit reached. Wait a minute and run again."}.get(code)
    return hint or f"Cerebras error {code}: {_squash(body)}"
