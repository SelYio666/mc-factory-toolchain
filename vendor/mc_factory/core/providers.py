"""Separated AI provider registry & REAL OpenAI-compatible HTTP transport for MC-Factory.
Cleanly isolates:
- deepseek_official: OpenAI-compatible DeepSeek API (env: DEEPSEEK_API_KEY, real urllib HTTP POST)
- codearts_relay:    Local Foreman dsh_codearts proxy (127.0.0.1:8765)
- mock_provider:     Zero-key offline simulator

Safety guarantees:
- NEVER hardcodes, reads into reports, or prints API keys.
- Separates configuration states: keyConfigured, allowLive, transportImplemented, upstreamVerified.
- Labels character-ratio cost check honestly as 'estimatedPrecheckUsd' (NOT a hard billed cap).
- Tracks 'real', 'loopback', and 'mock' calls in strictly separate buckets.
- Missing upstream 'usage' is stored as null / tokensKnown=false (never fabricated as 0).
- NEVER silently falls back to another provider or paid Codex/OpenAI API.
"""
from __future__ import annotations
import json
import os
import socket
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from core.config import REPORTS_DIR
from core.io_util import FactoryError, read_json, require, write_json_atomic

DEFAULT_PROVIDERS: dict[str, dict[str, Any]] = {
    "deepseek_official": {
        "kind": "openai_compatible",
        "baseUrl": "https://api.deepseek.com/chat/completions",
        "apiKeyEnv": "DEEPSEEK_API_KEY",
        "model": "deepseek-chat",
        "maxOutputTokens": 2048,
        "maxEstimatedPrecheckUsd": 0.05,
        "timeoutSec": 60,
        "inputPricePer1MUsd": 0.27,
        "outputPricePer1MUsd": 1.10,
        "allowLive": False,
        "upstreamVerified": False,
    },
    "codearts_relay": {
        "kind": "foreman_local_proxy",
        "host": "127.0.0.1",
        "port": 8765,
        "foremanAgent": "dsh_codearts",
        "allowLive": False,
    },
    "mock_provider": {
        "kind": "offline_mock",
        "allowLive": True,
    },
}


def _check_tcp(host: str, port: int, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _is_loopback_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and parsed.hostname in ("127.0.0.1", "localhost", "::1")


def get_provider_status(config_overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = {k: dict(v) for k, v in DEFAULT_PROVIDERS.items()}
    if config_overrides:
        for name, upd in config_overrides.items():
            if name in cfg and isinstance(upd, dict):
                cfg[name].update(upd)

    ds = cfg["deepseek_official"]
    key_env = str(ds["apiKeyEnv"])
    key_present = bool(os.environ.get(key_env, "").strip())
    ca = cfg["codearts_relay"]
    relay_up = _check_tcp(str(ca["host"]), int(ca["port"]))

    return {
        "deepseek_official": {
            "kind": ds["kind"],
            "baseUrl": ds["baseUrl"],
            "model": ds["model"],
            "apiKeyEnv": key_env,
            "keyConfigured": key_present,
            "allowLive": bool(ds["allowLive"]),
            "transportImplemented": True,
            "upstreamVerified": bool(ds.get("upstreamVerified", False)),
            "maxOutputTokens": ds["maxOutputTokens"],
            "maxEstimatedPrecheckUsd": ds["maxEstimatedPrecheckUsd"],
            "readyForLive": bool(key_present and ds["allowLive"]),
            "status": (
                "ready" if (key_present and ds["allowLive"])
                else ("key_missing" if not key_present else "live_disabled_by_policy")
            ),
        },
        "codearts_relay": {
            "kind": ca["kind"],
            "endpoint": f"{ca['host']}:{ca['port']}",
            "portListening": relay_up,
            "foremanAgent": ca["foremanAgent"],
            "allowLive": bool(ca["allowLive"]),
            "readyForLive": bool(relay_up and ca["allowLive"]),
            "status": "ready" if (relay_up and ca["allowLive"]) else ("relay_unavailable" if not relay_up else "live_disabled_by_policy"),
        },
        "mock_provider": {
            "kind": "offline_mock",
            "readyForLive": True,
            "status": "ready",
        },
    }


def estimate_precheck_cost_usd(provider_cfg: dict[str, Any], prompt_chars: int, max_output_tokens: int) -> float:
    """Rough pre-call estimate (chars/3.2 heuristic). NOT a hard billed cost cap."""
    est_input_tokens = max(1, int(prompt_chars / 3.2))
    in_cost = (est_input_tokens / 1_000_000.0) * float(provider_cfg.get("inputPricePer1MUsd", 0.0))
    out_cost = (max_output_tokens / 1_000_000.0) * float(provider_cfg.get("outputPricePer1MUsd", 0.0))
    return round(in_cost + out_cost, 6)


def _http_post_openai_compat(base_url: str, api_key: str, payload: dict[str, Any], timeout_sec: float) -> dict[str, Any]:
    """Real stdlib HTTP POST for OpenAI-compatible /chat/completions endpoints (DeepSeek official or loopback)."""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base_url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "MC-Factory/0.2",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw_body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise FactoryError("DeepSeek HTTP 401 Unauthorized (check API key)", category="auth_failed") from exc
        if exc.code == 429:
            raise FactoryError("DeepSeek HTTP 429 Rate Limited (retry later)", category="rate_limited") from exc
        raise FactoryError(f"DeepSeek HTTP {exc.code}", category="http_error") from exc
    except (TimeoutError, socket.timeout) as exc:
        raise FactoryError(f"DeepSeek request timed out after {timeout_sec}s", category="timeout") from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            raise FactoryError(f"DeepSeek request timed out after {timeout_sec}s", category="timeout") from exc
        raise FactoryError(f"DeepSeek network error: {exc.reason}", category="network_error") from exc

    try:
        parsed = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise FactoryError(f"DeepSeek returned invalid JSON: {exc}", category="invalid_json") from exc

    if not isinstance(parsed, dict) or not isinstance(parsed.get("choices"), list) or not parsed["choices"]:
        raise FactoryError("DeepSeek response missing choices[0]", category="invalid_format")

    msg = parsed["choices"][0].get("message", {}) if isinstance(parsed["choices"][0], dict) else {}
    content = msg.get("content", "")
    if not isinstance(content, str) or not content.strip():
        raise FactoryError("DeepSeek response missing message.content", category="invalid_format")

    usage_raw = parsed.get("usage")
    usage: dict[str, int] | None = None
    if isinstance(usage_raw, dict) and isinstance(usage_raw.get("prompt_tokens"), int) and isinstance(usage_raw.get("completion_tokens"), int):
        usage = {
            "prompt_tokens": int(usage_raw["prompt_tokens"]),
            "completion_tokens": int(usage_raw["completion_tokens"]),
        }
    return {"content": content, "usage": usage, "model": parsed.get("model", payload["model"])}


def _record_usage(stats_file: Path, provider: str, mode: str, usage: dict[str, Any] | None) -> None:
    stats = read_json(stats_file) if stats_file.is_file() else {}
    prov = stats.setdefault(provider, {})
    bucket = prov.setdefault(mode, {
        "calls": 0, "tokensKnownCalls": 0, "tokensUnknownCalls": 0,
        "inputTokens": 0, "outputTokens": 0,
    })
    bucket["calls"] += 1
    if isinstance(usage, dict) and isinstance(usage.get("prompt_tokens"), int) and isinstance(usage.get("completion_tokens"), int):
        bucket["tokensKnownCalls"] += 1
        bucket["inputTokens"] += int(usage["prompt_tokens"])
        bucket["outputTokens"] += int(usage["completion_tokens"])
    else:
        bucket["tokensUnknownCalls"] += 1
    write_json_atomic(stats_file, stats)


def invoke_deepseek_chat(
    prompt: str,
    config: dict[str, Any] | None = None,
    transport_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    stats_file: Path | None = None,
    api_key_override: str | None = None,
) -> dict[str, Any]:
    """Invokes DeepSeek official OpenAI-compatible HTTP endpoint, loopback server, or mock transport.
    Strictly separates 'real' vs 'loopback' vs 'mock' usage buckets and rejects missing keys/over-budget.
    """
    cfg = dict(DEFAULT_PROVIDERS["deepseek_official"])
    if config:
        cfg.update(config)

    max_out = int(cfg["maxOutputTokens"])
    max_est = float(cfg.get("maxEstimatedPrecheckUsd", cfg.get("maxCostUsd", 0.05)))
    est = estimate_precheck_cost_usd(cfg, len(prompt), max_out)
    require(est <= max_est,
            f"estimated precheck cost ${est:.6f} exceeds maxEstimatedPrecheckUsd=${max_est:.6f}",
            category="cost_cap_exceeded")

    payload = {
        "model": str(cfg["model"]),
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_out,
        "temperature": 0.0,
    }
    sf = stats_file or (REPORTS_DIR / "provider_usage.json")

    if transport_fn is not None:
        resp = transport_fn(payload)
        content = resp.get("content", "")
        require(isinstance(content, str) and content.strip(), "empty provider response", category="invalid_format")
        usage = resp.get("usage")
        mode = "mock"
        _record_usage(sf, "deepseek_official", mode, usage)
        return {
            "provider": "deepseek_official", "mode": mode, "model": str(cfg["model"]),
            "estimatedPrecheckUsd": est, "tokensKnown": isinstance(usage, dict),
            "content": content, "usage": usage,
        }

    base_url = str(cfg["baseUrl"])
    is_loopback = _is_loopback_url(base_url)
    if is_loopback:
        # Loopback NEVER reads real DEEPSEEK_API_KEY from env (prevents accidental credential exposure!)
        api_key = (api_key_override or "loopback-dummy-no-real-key").strip()
        real_env = os.environ.get(str(cfg["apiKeyEnv"]), "").strip()
        if real_env and api_key == real_env:
            raise FactoryError("Refusing to send real DEEPSEEK_API_KEY to a loopback endpoint", category="policy_blocked")
    else:
        require(bool(cfg.get("allowLive")),
                "deepseek_official live external HTTP calls are disabled (set allowLive=True with user approval)",
                category="policy_blocked")
        api_key = (api_key_override if api_key_override is not None else os.environ.get(str(cfg["apiKeyEnv"]), "")).strip()
        require(bool(api_key),
                f"missing API key in {cfg['apiKeyEnv']} for deepseek_official (no fallback allowed)",
                category="missing_api_key")

    resp = _http_post_openai_compat(base_url, api_key, payload, timeout_sec=float(cfg.get("timeoutSec", 60)))
    mode = "loopback" if is_loopback else "real"
    _record_usage(sf, "deepseek_official", mode, resp["usage"])
    return {
        "provider": "deepseek_official",
        "mode": mode,
        "model": resp["model"],
        "estimatedPrecheckUsd": est,
        "tokensKnown": resp["usage"] is not None,
        "content": resp["content"],
        "usage": resp["usage"],
    }
