"""Share identical upstream reads only while their fetch is pending."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Hashable


@dataclass
class _Pending:
    event: threading.Event = field(default_factory=threading.Event)
    value: Any = None
    error: BaseException | None = None


_lock = threading.Lock()
_pending: dict[Hashable, _Pending] = {}


def singleflight(key: Hashable, fetch: Callable[[], Any]) -> Any:
    with _lock:
        pending = _pending.get(key)
        leader = pending is None
        if leader:
            pending = _Pending()
            _pending[key] = pending

    if not leader:
        pending.event.wait()
        if pending.error is not None:
            raise pending.error
        return pending.value

    try:
        value = fetch()
    except BaseException as exc:
        with _lock:
            _pending.pop(key, None)
            pending.error = exc
            pending.event.set()
        raise
    with _lock:
        _pending.pop(key, None)
        pending.value = value
        pending.event.set()
    return value


# Speed review #14 (2026-12-21): a short-lived result for display reads that several routes repeat within seconds
# (the wallet drawer and the DEC panel both read balances and decstaked when they open). Cleared whole by
# `forget_recent()` on every observed transaction lookup and every write request, so a value read before an
# action is never served after it. A fetch that started before a clear is neither stored nor joined by a later reader.
_recent: dict[Hashable, tuple[float, Any]] = {}
_recent_generation = 0
_RECENT_MAX = 512


def recent(key: Hashable, fetch: Callable[[], Any], ttl: float) -> Any:
    import time

    now = time.monotonic()
    with _lock:
        hit = _recent.get(key)
        if hit is not None and hit[0] > now:
            return hit[1]
        generation = _recent_generation
    value = singleflight((key, generation), fetch)  # the generation keeps a post-clear reader off a pre-clear fetch
    with _lock:
        if generation == _recent_generation:
            if len(_recent) >= _RECENT_MAX:
                _recent.clear()
            _recent[key] = (time.monotonic() + ttl, value)
    return value


def forget_recent() -> None:
    global _recent_generation
    with _lock:
        _recent.clear()
        _recent_generation += 1
