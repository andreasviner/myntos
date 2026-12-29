"""In-process rolling-window rate and refusal counters for API & integration keys.

Extracted from :mod:`myntos.auth.agent_keys` (docs/agents-and-api.md rule 10)
and re-exported there so existing callers and tests keep the exact same
symbols and counter stores.
"""

from __future__ import annotations

import math
import re
import time
from collections import deque
from dataclasses import dataclass

from myntos.core.config import get_settings

_WINDOW = 60.0
_REFUSAL_WINDOW = 600.0
_requests: dict[int, deque[float]] = {}
_refusals: dict[int, deque[float]] = {}


@dataclass(frozen=True)
class RateLimitState:
    """Rolling-minute rate-limit state for one API or integration key."""

    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int


def _prune_store(store: dict[int, deque[float]], now: float, window: float) -> None:
    if len(store) <= 512:
        return
    stale = [k for k, q in store.items() if not q or q[-1] <= now - window]
    for k in stale:
        store.pop(k, None)


def _count(store: dict[int, deque[float]], key_id: int, window: float) -> int:
    now = time.monotonic()
    _prune_store(store, now, window)
    seen = store.setdefault(key_id, deque())
    seen.append(now)
    while seen and seen[0] <= now - window:
        seen.popleft()
    return len(seen)


def check_rate_limit(key_id: int) -> RateLimitState:
    """Evaluate and record one request against the key's rolling-minute quota."""
    now = time.monotonic()
    _prune_store(_requests, now, _WINDOW)
    limit = get_settings().agent_key_requests_per_minute
    seen = _requests.setdefault(key_id, deque())
    while seen and seen[0] <= now - _WINDOW:
        seen.popleft()
    if len(seen) >= limit:
        reset = max(1, math.ceil((seen[0] + _WINDOW) - now)) if seen else int(_WINDOW)
        return RateLimitState(allowed=False, limit=limit, remaining=0, reset_seconds=reset)
    seen.append(now)
    remaining = max(0, limit - len(seen))
    reset = max(1, math.ceil((seen[0] + _WINDOW) - now))
    return RateLimitState(allowed=True, limit=limit, remaining=remaining, reset_seconds=reset)


def count_refusal(key_id: int) -> bool:
    """Count one refusal; ``True`` when it is the one that should stop the key."""
    limit = get_settings().agent_key_refusals_before_suspension
    if limit <= 0:
        return False
    return _count(_refusals, key_id, _REFUSAL_WINDOW) >= limit


def forget_counts() -> None:
    """Empty the counters. For the tests, where every database starts its ids at 1."""
    _requests.clear()
    _refusals.clear()


# Products every browser-shaped User-Agent carries, and which therefore say
# nothing about which agent this is. ChatGPT's tools, for one, send a string
# that starts "Mozilla/5.0 AppleWebKit/537.36" and names itself only further in.
_GENERIC_PRODUCTS = frozenset(
    {
        "mozilla",
        "applewebkit",
        "chrome",
        "safari",
        "gecko",
        "firefox",
        "version",
        "mobile",
        "edg",
        "opr",
        "khtml",
    }
)


def client_name(user_agent: str | None) -> str | None:
    """The agent's software, coarsely: the first product its User-Agent names.

    ``python-httpx/0.28.1`` becomes ``python-httpx``, and a browser-shaped
    string from an agent's tool becomes the tool's own name (``ChatGPT-User``)
    rather than ``Mozilla``. Enough for a person to tell their own agent from
    somebody else's, without putting on screen the whole string, which for a
    browser is closer to a fingerprint than a name (docs/gdpr.md, the session
    list).
    """
    if not user_agent:
        return None
    products = [
        word.split("/")[0]
        for word in re.split(r"[\s;()]+", user_agent)
        if "/" in word and not word.startswith(("+", "http"))
    ]
    named = [product for product in products if product.lower() not in _GENERIC_PRODUCTS]
    words = user_agent.split()
    chosen = named[0] if named else (products[0] if products else (words[0] if words else ""))
    return chosen[:64] or None
