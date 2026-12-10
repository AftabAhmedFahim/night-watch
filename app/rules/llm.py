"""The only LLM call site. Owner: Person A.

Provider/model/key come from env: LLM_PROVIDER, LLM_MODEL, LLM_API_KEY. Never hardcode or log keys.
"""
from __future__ import annotations

import os


async def complete(prompt: str, timeout: float) -> str:
    """Send `prompt` (temperature 0, JSON only) and return the raw text reply.
    Raise on timeout or HTTP error; the compiler decides about retries."""
    provider = os.getenv("LLM_PROVIDER")
    raise NotImplementedError(f"LLM provider {provider!r} not wired yet")
