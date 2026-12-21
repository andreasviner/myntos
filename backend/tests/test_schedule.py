"""Tests for wall-clock sweep alignment and overnight quiet-hours helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from myntos.core.config import Settings
from myntos.core.schedule import is_oslo_quiet_hours, seconds_until_aligned_tick

OSLO = ZoneInfo("Europe/Oslo")


def test_seconds_until_aligned_tick_snaps_to_shared_utc_boundaries() -> None:
    # 02:13:20 UTC with 1800s (30 min) interval -> next boundary is 02:30:00 UTC (1000s).
    now = datetime(2026, 12, 17, 2, 13, 20, tzinfo=UTC)
    assert seconds_until_aligned_tick(1800, now=now) == pytest.approx(1000.0)
    # 3600s (1 hour) interval from the same moment -> 03:00:00 UTC (2800s).
    assert seconds_until_aligned_tick(3600, now=now) == pytest.approx(2800.0)


def test_seconds_until_aligned_tick_avoids_double_fire_near_boundary() -> None:
    # 0.2s before 03:00:00 -> skips to 03:30:00 (1800.2s) instead of firing twice in 1s.
    almost_boundary = datetime(2026, 12, 17, 2, 59, 59, 800_000, tzinfo=UTC)
    wait = seconds_until_aligned_tick(1800, now=almost_boundary)
    assert wait == pytest.approx(1800.2, abs=0.05)

    # Exactly on a boundary -> waits one full interval.
    exact = datetime(2026, 12, 17, 3, 0, 0, tzinfo=UTC)
    assert seconds_until_aligned_tick(1800, now=exact) == pytest.approx(1800.0)


def test_seconds_until_aligned_tick_keeps_short_test_intervals_unchanged() -> None:
    now = datetime(2026, 12, 17, 2, 13, 20, tzinfo=UTC)
    assert seconds_until_aligned_tick(30, now=now) == 30.0
    assert seconds_until_aligned_tick(5, now=now) == 5.0


def test_is_oslo_quiet_hours_spans_2200_to_0700_local_time() -> None:
    assert is_oslo_quiet_hours(datetime(2026, 12, 17, 21, 59, 59, tzinfo=OSLO)) is False
    assert is_oslo_quiet_hours(datetime(2026, 12, 17, 22, 0, 0, tzinfo=OSLO)) is True
    assert is_oslo_quiet_hours(datetime(2026, 12, 18, 3, 30, 0, tzinfo=OSLO)) is True
    assert is_oslo_quiet_hours(datetime(2026, 12, 18, 6, 59, 59, tzinfo=OSLO)) is True
    assert is_oslo_quiet_hours(datetime(2026, 12, 18, 7, 0, 0, tzinfo=OSLO)) is False


def test_default_background_sweep_intervals_allow_serverless_scale_to_zero() -> None:
    """Default intervals must exceed Neon's 5-minute (300 s) scale-to-zero threshold."""
    fields = Settings.model_fields
    assert int(fields["status_check_interval_seconds"].default) >= 1800
    assert int(fields["peppol_sweep_interval_seconds"].default) >= 1800
    assert int(fields["notification_sweep_interval_seconds"].default) >= 1800
    assert int(fields["recurring_invoice_sweep_interval_seconds"].default) >= 1800
    assert int(fields["ztl_sweep_interval_seconds"].default) >= 3600
