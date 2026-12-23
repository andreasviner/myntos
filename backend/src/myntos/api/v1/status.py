"""Public service status endpoint (``GET /api/v1/status``).

Zero authentication, zero PII, zero customer data. Returns live component
readiness, 90-day uptime history, active/recent service notices, and high-level
boolean encryption posture flags for ``/status/``, ``/sikkerhet/``, external
monitors, and API clients.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date as calendar_date
from datetime import datetime
from typing import Final, Literal, cast
from weakref import WeakKeyDictionary

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from myntos.api.deps import NO_KEY_NEEDED, DbSession
from myntos.core.clock import as_utc
from myntos.domain.status import service as status_service
from myntos.domain.status.models import StatusIncident

router = APIRouter(tags=["meta"])

PUBLIC_STATUS_CACHE_TTL_SECONDS: Final[int] = status_service.PUBLIC_STATUS_CACHE_TTL_SECONDS
_PUBLIC_STATUS_ERROR_CACHE_TTL_SECONDS: Final[int] = (
    status_service._PUBLIC_STATUS_ERROR_CACHE_TTL_SECONDS
)


@dataclass(frozen=True)
class _CachedPublicStatus:
    response: PublicStatusResponse
    expires_at: float
    version: int


# Keyed by FastAPI app instance via WeakKeyDictionary so production holds a
# single entry across requests while isolated test apps stay clean and GC-safe.
_PUBLIC_STATUS_CACHE: WeakKeyDictionary[object, _CachedPublicStatus] = WeakKeyDictionary()


def clear_public_status_cache() -> None:
    """Clear the in-memory public status TTL cache immediately."""
    _PUBLIC_STATUS_CACHE.clear()
    status_service.invalidate_public_status_cache()


class StatusComponentView(BaseModel):
    """Live readiness status for one core Myntos service component."""

    id: str = Field(
        description=(
            "Stable component identifier: `api`, `database`, `storage`, `auth`, "
            "`peppol`, `government`, or `ki`."
        )
    )
    status: Literal["operational", "degraded", "outage", "maintenance"] = Field(
        description="Current operational state of this component."
    )
    latency_ms: int | None = Field(
        default=None,
        description="Measured live probe latency in milliseconds where applicable.",
    )


class DailyUptimeView(BaseModel):
    """One Oslo calendar day in the 90-day uptime history strip."""

    date: calendar_date = Field(description="Calendar date in `Europe/Oslo`.")
    status: Literal["operational", "degraded", "outage", "maintenance", "no_data"] = Field(
        description="Worst observed state on this day, or `no_data` before checks existed."
    )
    uptime_percent: float | None = Field(
        default=None,
        description="Percentage of recorded checks without outage on this day, or `null`.",
    )
    checks_total: int = Field(description="Total automated checks recorded on this day.")
    checks_ok: int = Field(description="Checks on this day without outage.")
    avg_latency_ms: int | None = Field(
        default=None,
        description="Mean database probe latency in milliseconds on this day.",
    )


class PublicIncidentView(BaseModel):
    """One public service notice, incident, or scheduled maintenance entry."""

    id: int
    title: str
    body: str
    status: Literal["investigating", "identified", "monitoring", "resolved", "scheduled"]
    impact: Literal["none", "minor", "major", "maintenance"]
    affected_components: list[str]
    started_at: datetime
    resolved_at: datetime | None
    updated_at: datetime


class EncryptionPostureView(BaseModel):
    """High-level boolean flags reporting active encryption controls (zero secrets)."""

    transport_tls: bool = Field(description="HTTPS / TLS encryption in transit.")
    documents_at_rest: bool = Field(
        description="AES-256-GCM application-level envelope encryption for stored documents."
    )
    working_files_at_rest: bool = Field(
        description="Chunked seekable AES-256-GCM encryption for temporary import working copies."
    )
    sensitive_fields_at_rest: bool = Field(
        description=(
            "AES-256-GCM encryption for sensitive database fields (employee bank accounts, "
            "addresses, sick-leave notes, and statutory XML filings)."
        )
    )
    payroll_pii: bool = Field(
        description="Fernet encryption + keyed HMAC for employee fødselsnummer / D-nummer."
    )
    government_tokens: bool = Field(
        description="Fernet encryption for short-lived ID-porten / Altinn filing tokens."
    )
    totp_secrets: bool = Field(
        description="Fernet encryption for two-factor authentication (TOTP) seeds."
    )
    webhook_secrets: bool = Field(
        description="Fernet encryption for outbound webhook HMAC signing secrets."
    )


class PublicStatusResponse(BaseModel):
    """Public live status, 90-day uptime history, incidents, and encryption posture."""

    status: Literal["operational", "degraded", "outage", "maintenance"] = Field(
        description="Overall live service state across all monitored components and incidents."
    )
    checked_at: datetime = Field(description="UTC timestamp of the live readiness check.")
    uptime_90d_percent: float | None = Field(
        default=None,
        description="Aggregate 90-day uptime percentage across recorded checks, or `null`.",
    )
    checks_90d_total: int = Field(
        description="Total automated health checks recorded in the last 90 days."
    )
    components: list[StatusComponentView] = Field(
        description="Current readiness of each active Myntos component."
    )
    daily_history: list[DailyUptimeView] = Field(
        description="90 daily buckets (`Europe/Oslo`) ordered oldest to newest."
    )
    active_incidents: list[PublicIncidentView] = Field(
        description="Currently open incidents or scheduled maintenance notices."
    )
    recent_incidents: list[PublicIncidentView] = Field(
        description="Resolved incidents from the last 90 days."
    )
    encryption: EncryptionPostureView = Field(
        description="Boolean encryption posture flags verified live from deployment configuration."
    )


@router.get("/status", openapi_extra=NO_KEY_NEEDED)
async def get_public_status(request: Request, db: DbSession) -> PublicStatusResponse:
    """Live service status, 90-day uptime history, public incidents, and encryption posture.

    Requires no credentials and returns zero customer or personal data. Unlike
    ``GET /api/v1/health`` (process liveness only), this route actively verifies
    database responsiveness, storage configuration, active encryption controls,
    and recorded 90-day availability for the public ``/status/`` and
    ``/sikkerhet/`` pages, external uptime monitors, and API clients.

    Responses are cached in process memory for 6 minutes (360 seconds, longer
    than Neon's 5-minute scale-to-zero window) and invalidated immediately on
    any operator incident change so frequent uptime polling does not keep
    serverless PostgreSQL awake.
    """
    now_mono = time.monotonic()
    version_before = status_service.public_status_cache_version()
    cached = _PUBLIC_STATUS_CACHE.get(request.app)
    if cached is not None and cached.version == version_before and now_mono < cached.expires_at:
        return cached.response

    snapshot = await status_service.build_public_status(db)

    def _incident_view(inc: StatusIncident) -> PublicIncidentView:
        return PublicIncidentView(
            id=inc.id,
            title=inc.title,
            body=inc.body,
            status=cast(
                Literal["investigating", "identified", "monitoring", "resolved", "scheduled"],
                inc.status,
            ),
            impact=cast(Literal["none", "minor", "major", "maintenance"], inc.impact),
            affected_components=list(inc.affected_components),
            started_at=as_utc(inc.started_at),
            resolved_at=as_utc(inc.resolved_at) if inc.resolved_at is not None else None,
            updated_at=as_utc(inc.updated_at),
        )

    body = PublicStatusResponse(
        status=cast(Literal["operational", "degraded", "outage", "maintenance"], snapshot.status),
        checked_at=as_utc(snapshot.checked_at),
        uptime_90d_percent=snapshot.uptime_90d_percent,
        checks_90d_total=snapshot.checks_90d_total,
        components=[
            StatusComponentView(
                id=c.id,
                status=cast(Literal["operational", "degraded", "outage", "maintenance"], c.status),
                latency_ms=c.latency_ms,
            )
            for c in snapshot.components
        ],
        daily_history=[
            DailyUptimeView(
                date=p.day,
                status=cast(
                    Literal["operational", "degraded", "outage", "maintenance", "no_data"],
                    p.status,
                ),
                uptime_percent=p.uptime_percent,
                checks_total=p.checks_total,
                checks_ok=p.checks_ok,
                avg_latency_ms=p.avg_latency_ms,
            )
            for p in snapshot.daily_history
        ],
        active_incidents=[_incident_view(i) for i in snapshot.active_incidents],
        recent_incidents=[_incident_view(i) for i in snapshot.recent_incidents],
        encryption=EncryptionPostureView(
            transport_tls=snapshot.encryption.transport_tls,
            documents_at_rest=snapshot.encryption.documents_at_rest,
            working_files_at_rest=snapshot.encryption.working_files_at_rest,
            sensitive_fields_at_rest=snapshot.encryption.sensitive_fields_at_rest,
            payroll_pii=snapshot.encryption.payroll_pii,
            government_tokens=snapshot.encryption.government_tokens,
            totp_secrets=snapshot.encryption.totp_secrets,
            webhook_secrets=snapshot.encryption.webhook_secrets,
        ),
    )
    if status_service.public_status_cache_version() == version_before:
        db_outage = any(c.id == "database" and c.status == "outage" for c in body.components)
        ttl = (
            _PUBLIC_STATUS_ERROR_CACHE_TTL_SECONDS if db_outage else PUBLIC_STATUS_CACHE_TTL_SECONDS
        )
        _PUBLIC_STATUS_CACHE[request.app] = _CachedPublicStatus(
            response=body,
            expires_at=time.monotonic() + ttl,
            version=version_before,
        )
    return body
