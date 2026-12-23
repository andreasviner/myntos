"""Oslo AIS slot scheduling and consecutive-failure backoff for ZTL background sweeps."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from weakref import WeakKeyDictionary
from zoneinfo import ZoneInfo

from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.schedule import seconds_until_aligned_tick
from myntos.integrations import ztl_service

logger = logging.getLogger("myntos.integrations.ztl_sync")

_OSLO_TZ = ZoneInfo("Europe/Oslo")
_DEFAULT_AUTO_SYNC_OFFSET_MINUTES = 15
_SLOT_WAKEUP_BUFFER_SECONDS = 5.0
_SLOT_MIN_GAP_BUFFER = timedelta(hours=1, minutes=30)

# Exponential backoff bounds for persistently failing connected bank accounts
# so a broken consent or upstream bank outage is never hammered every hour.
_AIS_FAILURE_BASE_BACKOFF = timedelta(hours=2)
_AIS_FAILURE_MAX_BACKOFF = timedelta(hours=48)

# Per-session-factory failure counters & cooldown deadlines:
# sessions -> {connected_account_id: (consecutive_failures, next_retry_utc)}.
# Scoping by ``sessions`` (WeakKeyDictionary) isolates separate databases in tests
# while retaining full exponential backoff across sweeps in production.
_ais_failure_backoff_by_sessions: WeakKeyDictionary[Any, dict[int, tuple[int, datetime]]] = (
    WeakKeyDictionary()
)
_default_ais_failure_backoff: dict[int, tuple[int, datetime]] = {}


def _backoff_bucket(sessions: Any | None) -> dict[int, tuple[int, datetime]]:
    if sessions is None:
        return _default_ais_failure_backoff
    try:
        bucket = _ais_failure_backoff_by_sessions.get(sessions)
        if bucket is None:
            bucket = {}
            _ais_failure_backoff_by_sessions[sessions] = bucket
        return bucket
    except TypeError:
        return _default_ais_failure_backoff


def is_ais_in_failure_backoff(
    acct_id: int, ref_now: datetime, *, sessions: Any | None = None
) -> bool:
    """Return True when ``acct_id`` is still inside its consecutive-failure cooldown."""
    state = _backoff_bucket(sessions).get(acct_id)
    if state is None:
        return False
    _, next_retry_utc = state
    return as_utc(ref_now) < next_retry_utc


def record_ais_failure(
    acct_id: int, ref_now: datetime, *, sessions: Any | None = None
) -> tuple[int, datetime]:
    """Increment consecutive failure count for ``acct_id`` and return ``(count, next_retry)``."""
    bucket = _backoff_bucket(sessions)
    prev_count = bucket.get(acct_id, (0, ref_now))[0]
    count = prev_count + 1
    delay = min(_AIS_FAILURE_MAX_BACKOFF, _AIS_FAILURE_BASE_BACKOFF * (2 ** (count - 1)))
    next_retry = as_utc(ref_now) + delay
    bucket[acct_id] = (count, next_retry)
    return count, next_retry


def clear_ais_failure_backoff(acct_id: int, *, sessions: Any | None = None) -> None:
    """Clear consecutive failure backoff state for ``acct_id`` after a successful sync."""
    _backoff_bucket(sessions).pop(acct_id, None)


def reset_ais_failure_backoff(*, sessions: Any | None = None) -> None:
    """Reset in-process AIS failure backoff entries (primarily for tests)."""
    if sessions is None:
        _default_ais_failure_backoff.clear()
        _ais_failure_backoff_by_sessions.clear()
    else:
        _backoff_bucket(sessions).clear()


def _default_auto_sync_slots(max_per_day: int) -> tuple[time, ...]:
    """Derive evenly spaced ``Europe/Oslo`` wall-clock slots anchored at ``00:15``.

    Anchoring 15 minutes past midnight (``00:15`` and ``12:15`` for the default
    2/day) gives banks time to book ``00:00`` settlements before the overnight
    unattended AIS sync runs.
    """
    if max_per_day <= 0:
        return ()
    count = min(max_per_day, 24)
    step_minutes = 1440 // count
    minutes = sorted(
        {(_DEFAULT_AUTO_SYNC_OFFSET_MINUTES + idx * step_minutes) % 1440 for idx in range(count)}
    )
    return tuple(time(m // 60, m % 60) for m in minutes)


def _resolve_auto_sync_slots(max_per_day: int, raw_times: str | None) -> tuple[time, ...]:
    """Resolve configured ``Europe/Oslo`` unattended AIS sync wall-clock slots.

    - ``None`` derives ``max_per_day`` slots starting at ``00:15`` (default ``00:15``, ``12:15``).
    - Empty/whitespace string disables fixed wall-clock slots (pure interval pacing).
    - Comma-separated ``HH:MM`` tokens parse into sorted unique Oslo times; invalid
      values log a warning and fall back to derived defaults rather than crashing sweeps.
    """
    if max_per_day <= 0:
        return ()
    if raw_times is None:
        return _default_auto_sync_slots(max_per_day)
    cleaned = raw_times.strip()
    if not cleaned:
        return ()
    parsed: list[time] = []
    for token in cleaned.split(","):
        part = token.strip()
        if not part:
            continue
        bits = part.split(":")
        if len(bits) != 2 or not (bits[0].isdigit() and bits[1].isdigit()):
            logger.warning("Ignoring invalid ZTL_AUTO_SYNC_TIMES_OSLO value; using default slots")
            return _default_auto_sync_slots(max_per_day)
        hour, minute = int(bits[0]), int(bits[1])
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            logger.warning(
                "Ignoring out-of-range ZTL_AUTO_SYNC_TIMES_OSLO value; using default slots"
            )
            return _default_auto_sync_slots(max_per_day)
        parsed.append(time(hour, minute))
    if not parsed:
        return _default_auto_sync_slots(max_per_day)
    return tuple(sorted(set(parsed)))


def _slot_dt_utc(local_day: date, slot: time) -> datetime:
    """Convert one ``Europe/Oslo`` calendar date + wall-clock slot into UTC."""
    return datetime(
        local_day.year,
        local_day.month,
        local_day.day,
        slot.hour,
        slot.minute,
        tzinfo=_OSLO_TZ,
        fold=0,
    ).astimezone(UTC)


def _current_day_slot_utc(ref_now: datetime, slots: tuple[time, ...]) -> datetime | None:
    """Return the latest Oslo slot on ``ref_now``'s Oslo date that is ``<= ref_now``."""
    utc_ref = as_utc(ref_now)
    oslo_day = ztl_service.oslo_now(utc_ref).date()
    today_slots = [_slot_dt_utc(oslo_day, slot) for slot in slots]
    eligible = [dt for dt in today_slots if dt <= utc_ref]
    return max(eligible) if eligible else None


def _next_slot_utc(ref_now: datetime, slots: tuple[time, ...]) -> datetime:
    """Return the earliest ``Europe/Oslo`` slot strictly after ``ref_now`` (in UTC)."""
    utc_ref = as_utc(ref_now)
    oslo_day = ztl_service.oslo_now(utc_ref).date()
    candidates = [
        _slot_dt_utc(oslo_day + timedelta(days=day_offset), slot)
        for day_offset in (0, 1)
        for slot in slots
    ]
    return min(dt for dt in candidates if dt > utc_ref)


def _min_auto_sync_gap(max_per_day: int, slots: tuple[time, ...]) -> timedelta | None:
    """Return the minimum rolling gap between unattended AIS attempts for one account."""
    if max_per_day <= 0:
        return None
    if not slots:
        return timedelta(seconds=86400 // max_per_day)
    slot_minutes = [s.hour * 60 + s.minute for s in slots]
    if len(slot_minutes) == 1:
        shortest_minutes = 1440
    else:
        gaps = [slot_minutes[idx + 1] - slot_minutes[idx] for idx in range(len(slot_minutes) - 1)]
        gaps.append((1440 - slot_minutes[-1]) + slot_minutes[0])
        shortest_minutes = min(gaps)
    return max(timedelta(minutes=30), timedelta(minutes=shortest_minutes) - _SLOT_MIN_GAP_BUFFER)


def _next_sweep_sleep_seconds(interval: int, *, now: datetime | None = None) -> float:
    """Return seconds to sleep until the next aligned sweep or Oslo AIS slot, whichever is first."""
    ref_now = as_utc(now or utc_now())
    base = seconds_until_aligned_tick(interval, now=ref_now)
    settings = get_settings()
    slots = _resolve_auto_sync_slots(
        settings.ztl_auto_sync_max_per_day,
        settings.ztl_auto_sync_times_oslo,
    )
    if not slots:
        return base
    next_slot = _next_slot_utc(ref_now, slots)
    until_slot = (next_slot - ref_now).total_seconds() + _SLOT_WAKEUP_BUFFER_SECONDS
    if 0 < until_slot < base:
        return until_slot
    return base
