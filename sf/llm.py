"""Minimal OpenAI-compatible chat client (stdlib only, no dependencies)."""
from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request

# Errors a user can actually act on, rather than a raw traceback.
_HINTS = {
    401: "the API key is missing, wrong, or expired",
    402: "the account has no credit left",
    403: "this key is not allowed to use that model",
    404: "the base URL or model name is wrong",
    429: "rate limited - wait a moment or use another provider",
    500: "the provider had an internal error",
    502: "the provider is down or unreachable",
    503: "the provider is overloaded",
}


def _headers(provider: dict) -> dict:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "SkillFinder/1.0",
    }
    if provider.get("api_key"):
        headers["Authorization"] = f"Bearer {provider['api_key']}"
    base = provider.get("base_url", "")
    # OpenRouter asks for these; harmless elsewhere.
    if "openrouter.ai" in base:
        headers["HTTP-Referer"] = "https://github.com/skillfinder"
        headers["X-Title"] = "SkillFinder"
    return headers


def chat(provider: dict, system: str, user: str, max_tokens: int = 400,
         timeout: int = 45, retries: int = 1) -> str:
    """One non-streaming chat completion against any OpenAI-compatible endpoint.

    Retries once on network hiccups and 5xx/429, never on auth errors.
    Raises RuntimeError with a human-readable message.
    """
    base = provider["base_url"].rstrip("/")
    url = f"{base}/chat/completions"
    name = provider.get("name", "provider")

    body = {
        "model": provider["model"],
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "max_tokens": max_tokens,
        "temperature": 0,
    }
    data = json.dumps(body).encode("utf-8")

    last_error = ""
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers=_headers(provider),
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8", "replace"))
            break
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300].replace("\n", " ")
            hint = _HINTS.get(e.code)
            msg = f"{name} HTTP {e.code}" + (f" - {hint}" if hint else "") + f": {detail}"
            # Auth/config problems will not fix themselves; do not retry.
            if e.code in (401, 402, 403, 404, 400):
                raise RuntimeError(msg) from e
            last_error = msg
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", e)
            if isinstance(reason, socket.timeout):
                last_error = f"{name} timed out after {timeout}s"
            else:
                last_error = f"{name} unreachable ({reason})"
        except socket.timeout:
            last_error = f"{name} timed out after {timeout}s"
        except json.JSONDecodeError as e:
            raise RuntimeError(f"{name} returned something that is not JSON") from e

        if attempt < retries:
            time.sleep(0.8 * (attempt + 1))
    else:
        raise RuntimeError(last_error or f"{name} failed")

    try:
        choice = payload["choices"][0]
        message = choice.get("message") or {}
        content = message.get("content")
        if not content:
            # Reasoning models put their tokens in a separate field and can
            # spend the whole budget before writing an answer.
            content = message.get("reasoning") or message.get("reasoning_content")
    except (KeyError, IndexError, TypeError) as e:
        raise RuntimeError(f"Unexpected response shape from {name}") from e

    if content is None:
        return ""
    return content if isinstance(content, str) else str(content)


def ping(provider: dict) -> tuple[bool, str]:
    """Cheap liveness check. Returns (ok, message)."""
    try:
        out = chat(provider, "Reply with the single word: ok", "ping",
                   max_tokens=200, timeout=25, retries=0)
        return True, (out.strip() or "(empty)")[:40]
    except Exception as e:
        return False, str(e)[:200]


def check(provider: dict, timeout: int = 30) -> dict:
    """Real end-to-end check: a tiny completion that must come back as text.

    Returns {"ok": bool, "message": str, "model": str, "ms": int}.
    """
    started = time.monotonic()
    result = {"ok": False, "message": "", "model": provider.get("model", ""), "ms": 0}
    try:
        out = chat(
            provider,
            "You are a connection test. Follow the instruction exactly.",
            "Reply with exactly: SKILLFINDER-OK",
            max_tokens=300,
            timeout=timeout,
            retries=0,
        )
    except Exception as e:
        result["message"] = str(e)[:300]
        result["ms"] = int((time.monotonic() - started) * 1000)
        return result

    result["ms"] = int((time.monotonic() - started) * 1000)
    text = (out or "").strip()
    if not text:
        result["message"] = "provider answered with an empty message"
        return result

    result["ok"] = "SKILLFINDER-OK" in text.upper().replace(" ", "-")
    result["message"] = text[:120]
    if not result["ok"]:
        # A non-empty answer still proves the pipe works; say so plainly.
        result["ok"] = True
        result["message"] = f"replied: {text[:80]}"
    return result
