"""Wall-clock alignment helpers for periodic background sweeps.

Myntos runs several low-frequency maintenance loops (status snapshots, Peppol
reconciliation, notification sweeps, recurring invoices, Open Banking syncs, and
plugin billing). When each loop sleeps a fixed ``interval`` after its own
startup delay, their wakeups gradually drift apart and hit the database every
few minutes around the clock — defeating serverless PostgreSQL scale-to-zero
(e.g. Neon's 5-minute idle suspend) even overnight when zero users are active.

Aligning periodic sleeps onto shared UTC wall-clock boundaries (such as ``:00``
and ``:30`` for 30-minute loops and ``:00`` for hourly loops) coalesces all due
sweeps into one short burst so the database stays suspended between windows.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from myntos.core.clock import as_utc, utc_now

_OSLO_TZ = ZoneInfo("Europe/Oslo")
_MIN_ALIGN_INTERVAL_SECONDS = 60


def seconds_until_aligned_tick(
    interval_seconds: int,
    *,
    now: datetime | None = None,
    min_sleep: float = 1.0,
) -> float:
    """Return seconds until the next UTC wall-clock multiple of ``interval_seconds``.

    Short intervals (< 60 s, typically used in unit tests) sleep the exact
    interval unchanged. For production intervals (>= 60 s), snaps onto the next
    epoch-aligned boundary (for example ``:00`` / ``:30`` for 1800 s, ``:00``
    for 3600 s) so independent background loops wake the database together.
    If the next boundary is closer than ``min_sleep`` seconds away, skips to
    the following boundary so a fast sweep never double-fires on the same tick.
    """
    interval = max(1, int(interval_seconds))
    if interval < _MIN_ALIGN_INTERVAL_SECONDS:
        return float(interval)

    ref_now = as_utc(now) if now is not None else utc_now()
    ts = ref_now.timestamp()
    remainder = ts % interval
    wait = float(interval) - remainder
    if wait < min_sleep:
        wait += float(interval)
    return wait


def is_oslo_quiet_hours(
    now: datetime | None = None,
    *,
    start_hour: int = 22,
    end_hour: int = 7,
) -> bool:
    """Return True when ``now`` falls inside Norwegian overnight quiet hours.

    Default window ``22:00``-``06:59:59 Europe/Oslo`` matches Myntos's daytime
    notification rules: no statutory deadline, overdue invoice, or bill due
    reminder starts overnight, so skipping DB polls during this window avoids
    waking serverless Postgres for guaranteed no-op sweeps.
    """
    ref_now = as_utc(now) if now is not None else utc_now()
    hour = ref_now.astimezone(_OSLO_TZ).hour
    if start_hour > end_hour:
        return hour >= start_hour or hour < end_hour
    return start_hour <= hour < end_hour
