"""Zero-PII database tables for public service status and uptime history.

Neither table references a user, company, IP address, or customer record.
``status_check`` holds periodic automated health snapshots (90-day retention)
used to compute daily uptime bars on ``/status/`` and ``GET /api/v1/status``.
``status_incident`` holds public service announcements, outages, and scheduled
maintenance notices published by the operator via ``/drift/``.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from myntos.core.clock import utc_now
from myntos.db.base import Base


class ServiceHealth(StrEnum):
    OPERATIONAL = "operational"
    DEGRADED = "degraded"
    OUTAGE = "outage"
    MAINTENANCE = "maintenance"


class IncidentStatus(StrEnum):
    INVESTIGATING = "investigating"
    IDENTIFIED = "identified"
    MONITORING = "monitoring"
    RESOLVED = "resolved"
    SCHEDULED = "scheduled"


class IncidentImpact(StrEnum):
    NONE = "none"
    MINOR = "minor"
    MAJOR = "major"
    MAINTENANCE = "maintenance"


class StatusCheck(Base):
    """One periodic automated health snapshot recorded by the backend."""

    __tablename__ = "status_check"
    __table_args__ = (
        CheckConstraint(
            "overall IN ('operational', 'degraded', 'outage')",
            name="status_check_overall",
        ),
        Index("ix_status_check_checked_at", "checked_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    overall: Mapped[str] = mapped_column(String(16), nullable=False)
    db_ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    db_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    storage_ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    components: Mapped[dict[str, str]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=dict,
    )


class StatusIncident(Base):
    """One public service notice, incident, or scheduled maintenance entry."""

    __tablename__ = "status_incident"
    __table_args__ = (
        CheckConstraint(
            "status IN ('investigating', 'identified', 'monitoring', 'resolved', 'scheduled')",
            name="status_incident_status",
        ),
        CheckConstraint(
            "impact IN ('none', 'minor', 'major', 'maintenance')",
            name="status_incident_impact",
        ),
        Index("ix_status_incident_started_at", "started_at"),
        Index("ix_status_incident_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=IncidentStatus.INVESTIGATING.value
    )
    impact: Mapped[str] = mapped_column(
        String(16), nullable=False, default=IncidentImpact.MINOR.value
    )
    affected_components: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=list,
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
