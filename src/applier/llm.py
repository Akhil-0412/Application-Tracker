"""One LLM entry point with provider fallback: Gemini -> TokenRouter -> Groq (all OpenAI-compatible)."""

import json
import os

from openai import OpenAI

# (name, base_url, key env var, smart model, fast model)
PROVIDERS = [
    ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/", "GOOGLE_API_KEY",
     "gemini-3.8-flash", "gemini-3.5-flash-lite"),
    ("tokenrouter", "https://api.tokenrouter.com/v1", "TOKEN_ROUTER_API_KEY",
     "deepseek/deepseek-v4.1-flash-1017-free", "deepseek/deepseek-v4.1-flash-1017-free"),
    ("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY",
     "openai/gpt-oss-120b", "openai/gpt-oss-20b"),
]


def chat(messages: list[dict], tier: str = "fast", json_mode: bool = False,
         exclude: tuple[str, ...] = ()) -> tuple[str, str]:
    """Return (text, provider_name). `exclude` lets a second judge pick a different provider."""
    errors = []
    for name, base_url, key_env, smart, fast in PROVIDERS:
        key = os.getenv(key_env)
        if not key or name in exclude:
            continue
        try:
            client = OpenAI(api_key=key, base_url=base_url, timeout=60)
            kwargs = {"response_format": {"type": "json_object"}} if json_mode else {}
            # Reasoning models spend tokens thinking; leave room so content isn't empty.
            resp = client.chat.completions.create(
                model=smart if tier == "smart" else fast, messages=messages,
                max_tokens=4096, **kwargs)
            text = (resp.choices[0].message.content or "").strip()
            if text:
                return text, name
            errors.append(f"{name}: empty response")
        except Exception as e:  # try the next provider
            errors.append(f"{name}: {e}")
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
