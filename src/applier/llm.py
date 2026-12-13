"""One LLM entry point with provider fallback: Gemini -> TokenRouter -> GitHub Models -> OpenRouter -> Groq (all OpenAI-compatible)."""

import json
import os
import re
import time

from openai import OpenAI

# (name, base_url, key env var, smart model, fast model)
PROVIDERS = [
    ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/", "GOOGLE_API_KEY",
     "gemini-3.8-flash", "gemini-3.5-flash-lite"),
    ("tokenrouter", "https://api.tokenrouter.com/v1", "TOKEN_ROUTER_API_KEY",
     "deepseek/deepseek-v4.1-flash-1017-free", "deepseek/deepseek-v4.1-flash-1017-free"),
    # free with any GitHub account (Actions: GITHUB_TOKEN + permissions models: read); free tier caps output at 4k tokens
    ("github", "https://models.github.ai/inference", "GITHUB_TOKEN", "openai/gpt-4.1-mini", "openai/gpt-4.1-nano"),
    ("openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY",
     "nvidia/nemotron-3-ultra-550b-a55b:free", "nvidia/nemotron-3.5-lightning:free"),
    ("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY",
     "openai/gpt-oss-120b", "openai/gpt-oss-20b"),
]


_COOLDOWN: dict[str, float] = {}  # provider -> monotonic time until which it is skipped
RATE_LIMIT_PAUSE, SLOW_PAUSE, CALL_TIMEOUT, MAX_WAIT = 60, 300, 30, 30


def _bench(name: str, err: Exception) -> None:
    """A rate-limited or timing-out provider would cost every later call its full wait: skip it for a while."""
    text = str(err)
    if re.search(r"\b429\b|rate.?limit|too many requests", text, re.I):
        wait = re.search(r"try again in ([\d.]+)s", text)  # providers say when the token window reopens
        _COOLDOWN[name] = time.monotonic() + (min(float(wait[1]) + 1, RATE_LIMIT_PAUSE) if wait else RATE_LIMIT_PAUSE)
    elif "timed out" in text.lower() or "timeout" in text.lower():
        _COOLDOWN[name] = time.monotonic() + SLOW_PAUSE


def chat(messages: list[dict], tier: str = "fast", json_mode: bool = False,
         exclude: tuple[str, ...] = ()) -> tuple[str, str]:
    """Return (text, provider_name). `exclude` lets a second judge pick a different provider."""
    try:
        return _chat_once(messages, tier, json_mode, exclude)
    except RuntimeError:
        # every provider benched or failing: if one reopens within MAX_WAIT seconds, wait for it and try once more
        now = time.monotonic()
        waits = [t - now for n, t in _COOLDOWN.items() if t > now and n not in exclude]
        if not waits or min(waits) > MAX_WAIT:
            raise
        time.sleep(min(waits))
        return _chat_once(messages, tier, json_mode, exclude)


def _chat_once(messages, tier, json_mode, exclude):
    errors = []
    for name, base_url, key_env, smart, fast in PROVIDERS:
        key = os.getenv(key_env)
        if not key or name in exclude or _COOLDOWN.get(name, 0) > time.monotonic():
            continue
        try:
            client = OpenAI(api_key=key, base_url=base_url, timeout=CALL_TIMEOUT)
            kwargs = {"response_format": {"type": "json_object"}} if json_mode else {}
            # Reasoning models spend tokens thinking; leave room so content isn't empty.
            resp = client.chat.completions.create(
                model=smart if tier == "smart" else fast, messages=messages,
                max_tokens=4000, **kwargs)
            text = (resp.choices[0].message.content or "").strip()
            if text:
                return text, name
            errors.append(f"{name}: empty response")
        except Exception as e:  # try the next provider
            errors.append(f"{name}: {e}")
            _bench(name, e)
    raise RuntimeError("All LLM providers failed: " + " | ".join(errors))


def chat_json(messages: list[dict], tier: str = "fast", exclude: tuple[str, ...] = ()) -> tuple[dict, str]:
    """Like chat(), but invalid/truncated/non-object JSON counts as a provider failure: try the next provider."""
    skipped = tuple(exclude)
    while True:
        text, name = chat(messages, tier=tier, json_mode=True, exclude=skipped)  # raises when none are left
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return data, name
        except ValueError:
            pass
        skipped += (name,)
