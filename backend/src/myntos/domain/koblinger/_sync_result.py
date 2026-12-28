"""What one sync of a connection did, shared by the settlement and the bank side."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SyncResult:
    """Summary of one manual, scheduled, or webhook-triggered ingestion run."""

    fetched_count: int
    created_count: int
    duplicate_count: int
    auto_booked_count: int
    needs_review_count: int
    event_ids: tuple[int, ...] = ()
    statement_ids: tuple[int, ...] = ()
    skipped_unbooked_count: int = 0
    warnings: tuple[str, ...] = ()
