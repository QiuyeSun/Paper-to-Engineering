"""Direct HTTP client for scripted single calls (no SDK dependency; stdlib urllib only).

Two wire protocols cover every registered vendor:
  openai-chat  POST {base_url}/chat/completions   Authorization: Bearer <key>
  anthropic    POST {base_url}/v1/messages        x-api-key: <key>, anthropic-version: 2023-06-01

    from providers.http_client import call
    r = call("deepseek", "deepseek-flash", "Reply with OK.", protocol="openai-chat", max_tokens=8)
    r.text, r.usage, r.status

Usage is normalised to {input_tokens, cached_input_tokens, output_tokens, total_tokens}.  Sampling parameters
(temperature / top_p / top_k) are never sent: current Anthropic models reject them with HTTP 400.
Retries follow the registry's harness_defaults (429, 5xx, connection errors).
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .registry import Registry, load_registry

ANTHROPIC_VERSION = "2023-06-01"
RETRY_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}


@dataclass
class CallResult:
    provider: str
    model: str
    protocol: str
    status: int | None             # HTTP status (None: no response)
    ok: bool
    text: str = ""
    usage: dict = field(default_factory=dict)
    stop_reason: str | None = None
    error: str | None = None
    wall_s: float = 0.0
    attempts: int = 0


def build_request(protocol: str, base_url: str, key: str, model: str, prompt: str, max_tokens: int,
                  system: str | None = None, auth: str = "auto") -> tuple[str, dict, bytes]:
    """(url, headers, body) for one single-turn request."""
    msgs = [{"role": "user", "content": prompt}]
    if protocol == "openai-chat":
        if system:
            msgs.insert(0, {"role": "system", "content": system})
        body = {"model": model, "messages": msgs, "max_tokens": max_tokens}
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        return f"{base_url}/chat/completions", headers, json.dumps(body).encode()
    if protocol == "anthropic":
        body = {"model": model, "max_tokens": max_tokens, "messages": msgs}
        if system:
            body["system"] = system
        headers = {"anthropic-version": ANTHROPIC_VERSION, "content-type": "application/json"}
        # x-api-key is Anthropic's native header; vendor endpoints and gateways usually accept Bearer as well
        headers.update({"Authorization": f"Bearer {key}"} if auth == "bearer" else {"x-api-key": key})
        return f"{base_url}/v1/messages", headers, json.dumps(body).encode()
    raise ValueError(f"single-call client supports openai-chat and anthropic, not {protocol}")


def parse_response(protocol: str, payload: dict) -> tuple[str, dict, str | None]:
    """(text, normalised usage, stop reason)."""
    if protocol == "openai-chat":
        ch = (payload.get("choices") or [{}])[0]
        text = (ch.get("message") or {}).get("content") or ""
        u = payload.get("usage") or {}
        cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens", u.get("prompt_cache_hit_tokens"))
        usage = {"input_tokens": u.get("prompt_tokens"), "cached_input_tokens": cached,
                 "output_tokens": u.get("completion_tokens"), "total_tokens": u.get("total_tokens")}
        return text, usage, ch.get("finish_reason")
    text = "".join(b.get("text", "") for b in payload.get("content", []) if b.get("type") == "text")
    u = payload.get("usage") or {}
    inp, out = u.get("input_tokens"), u.get("output_tokens")
    usage = {"input_tokens": inp, "cached_input_tokens": u.get("cache_read_input_tokens"),
             "output_tokens": out, "total_tokens": (inp or 0) + (out or 0) if inp is not None else None}
    return text, usage, payload.get("stop_reason")


def call(provider: str, model: str, prompt: str, protocol: str | None = None, max_tokens: int = 1024,
         system: str | None = None, registry: Registry | None = None, timeout_s: float | None = None,
         retries: int | None = None, auth: str = "auto", opener=urllib.request.urlopen) -> CallResult:
    reg = registry or load_registry()
    prov = reg.provider(provider)
    if protocol is None:
        protocol = "openai-chat" if "openai-chat" in prov["endpoints"] else "anthropic"
    ep = reg.endpoint(provider, protocol)
    key = reg.api_key(provider)
    res = CallResult(provider, model, protocol, None, False)
    if not key:
        res.error = f"no key: set one of {', '.join(prov['key_env'])}"
        return res
    if auth == "auto" and protocol == "anthropic" and provider == "anthropic" \
            and reg.key_env_set(provider) == "ANTHROPIC_AUTH_TOKEN":
        auth = "bearer"
    d = reg.data.get("harness_defaults", {})
    timeout_s = float(timeout_s or d.get("timeout_s", 600))
    retries = int(d.get("retries", 3) if retries is None else retries)
    backoff = list(d.get("backoff_s", [2, 8, 30])) or [2]
    url, headers, body = build_request(protocol, ep.base_url, key, model, prompt, max_tokens, system, auth)
    t0 = time.monotonic()
    for attempt in range(retries + 1):
        res.attempts = attempt + 1
        try:
            with opener(urllib.request.Request(url, data=body, headers=headers, method="POST"),
                        timeout=timeout_s) as r:
                res.status = r.status
                payload = json.loads(r.read().decode("utf-8"))
            res.text, res.usage, res.stop_reason = parse_response(protocol, payload)
            res.ok, res.error = True, None
            break
        except urllib.error.HTTPError as e:
            res.status = e.code
            detail = e.read().decode("utf-8", "replace")[:300]
            res.error = f"HTTP {e.code}: {detail}"
            if e.code not in RETRY_STATUS:
                break
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            res.error = f"connection: {e!r}"[:300]
        except ValueError as e:  # bad JSON
            res.error = f"bad response: {e!r}"[:300]
            break
        if attempt < retries:
            time.sleep(backoff[min(attempt, len(backoff) - 1)])
    res.wall_s = round(time.monotonic() - t0, 3)
    if res.error and key in res.error:  # never echo a key back
        res.error = res.error.replace(key, "<key>")
    return res
