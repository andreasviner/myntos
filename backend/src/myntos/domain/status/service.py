"""Live service readiness probes, 90-day uptime aggregation, and incident lifecycle.

Every field produced by this module is strictly zero-PII and safe to return
publicly from ``GET /api/v1/status``: live component health, latency in
milliseconds, daily uptime rollups over the last 90 Oslo calendar days, active
and recent public incident notices, and high-level boolean encryption posture
flags (never key material, hostnames, or customer identifiers).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.auth import totp
from myntos.auth.idporten import vault as idporten_vault
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.field_crypto import is_field_encryption_configured
from myntos.core.schedule import seconds_until_aligned_tick
from myntos.domain.lonn import pii as payroll_pii
from myntos.domain.status.errors import InvalidStatusIncidentError, StatusIncidentNotFoundError
from myntos.domain.status.models import (
    IncidentImpact,
    IncidentStatus,
    ServiceHealth,
    StatusCheck,
    StatusIncident,
)
from myntos.domain.webhooks import service as webhooks_service
from myntos.integrations import ademico
from myntos.storage import StorageNotConfiguredError, _r2_access, resolve_storage_cipher
from myntos.storage.base import StorageError
from myntos.storage.crypto import is_storage_encryption_configured

logger = logging.getLogger(__name__)

_OSLO = ZoneInfo("Europe/Oslo")
_DB_DEGRADED_MS = 1500
_HISTORY_DAYS = 90
_STARTUP_CHECK_DELAY_SECONDS = 15

# Cache public status responses past Neon's 5-minute scale-to-zero window so
# external uptime monitors hitting GET /api/v1/status do not keep serverless
# Postgres awake continuously.
PUBLIC_STATUS_CACHE_TTL_SECONDS = 360
_PUBLIC_STATUS_ERROR_CACHE_TTL_SECONDS = 15
_public_status_cache_version = 0


def public_status_cache_version() -> int:
    """Return the monotonic invalidation counter for cached public status snapshots."""
    return _public_status_cache_version


def invalidate_public_status_cache() -> None:
    """Bump the invalidation counter so the next ``GET /api/v1/status`` refreshes."""
    global _public_status_cache_version
    _public_status_cache_version += 1


# Allowlisted component identifiers shown on /status/ and selectable on incidents.
KNOWN_COMPONENTS: tuple[str, ...] = (
    "api",
    "database",
    "storage",
    "auth",
    "peppol",
    "government",
    "ki",
)

_SEVERITY_ORDER: dict[str, int] = {
    ServiceHealth.OPERATIONAL.value: 0,
    ServiceHealth.MAINTENANCE.value: 1,
    ServiceHealth.DEGRADED.value: 2,
    ServiceHealth.OUTAGE.value: 3,
}


@dataclass(frozen=True)
class ComponentStatus:
    id: str
    status: str
    latency_ms: int | None = None


@dataclass(frozen=True)
class DailyUptimePoint:
    day: date
    status: str  # "operational" | "degraded" | "outage" | "maintenance" | "no_data"
    uptime_percent: float | None
    checks_total: int
    checks_ok: int
    avg_latency_ms: int | None


@dataclass(frozen=True)
class EncryptionPosture:
    transport_tls: bool
    documents_at_rest: bool
    working_files_at_rest: bool
    sensitive_fields_at_rest: bool
    payroll_pii: bool
    government_tokens: bool
    totp_secrets: bool
    webhook_secrets: bool


@dataclass(frozen=True)
class LiveProbeResult:
    checked_at: datetime
    overall: str
    db_ok: bool
    db_latency_ms: int | None
    storage_ok: bool
    components: tuple[ComponentStatus, ...]


@dataclass(frozen=True)
class PublicStatusSnapshot:
    status: str
    checked_at: datetime
    uptime_90d_percent: float | None
    checks_90d_total: int
    components: tuple[ComponentStatus, ...]
    daily_history: tuple[DailyUptimePoint, ...]
    active_incidents: tuple[StatusIncident, ...]
    recent_incidents: tuple[StatusIncident, ...]
    encryption: EncryptionPosture


def _worst_health(*states: str) -> str:
    best = ServiceHealth.OPERATIONAL.value
    for state in states:
        if _SEVERITY_ORDER.get(state, 0) > _SEVERITY_ORDER.get(best, 0):
            best = state
    return best


def _impact_to_health(impact: str) -> str:
    if impact == IncidentImpact.MAJOR.value:
        return ServiceHealth.OUTAGE.value
    if impact == IncidentImpact.MINOR.value:
        return ServiceHealth.DEGRADED.value
    if impact == IncidentImpact.MAINTENANCE.value:
        return ServiceHealth.MAINTENANCE.value
    return ServiceHealth.OPERATIONAL.value


def _storage_ready(settings: Settings) -> bool:
    """Verify configured storage credentials and cipher without external R2 traffic."""
    try:
        resolve_storage_cipher(settings)
    except StorageError:
        return False
    if settings.storage_backend == "local":
        return True
    try:
        _r2_access(settings, bucket_setting="R2_BUCKET", bucket=settings.r2_bucket)
    except StorageNotConfiguredError:
        return False
    return True


def encryption_posture(settings: Settings | None = None) -> EncryptionPosture:
    """Return high-level boolean encryption status flags for the running deployment."""
    cfg = settings or get_settings()
    storage_enc = is_storage_encryption_configured(cfg)
    return EncryptionPosture(
        transport_tls=True,
        documents_at_rest=storage_enc,
        working_files_at_rest=storage_enc,
        sensitive_fields_at_rest=is_field_encryption_configured(cfg),
        payroll_pii=payroll_pii.is_pii_encryption_configured(cfg),
        government_tokens=idporten_vault.is_configured(cfg),
        totp_secrets=totp.is_totp_configured(cfg),
        webhook_secrets=webhooks_service.is_webhooks_configured(cfg),
    )


async def run_live_probe(
    db: AsyncSession,
    *,
    settings: Settings | None = None,
) -> LiveProbeResult:
    """Run fast, zero-amplification readiness checks against core Myntos components."""
    cfg = settings or get_settings()
    now = utc_now()

    db_ok = True
    db_latency_ms: int | None = None
    db_status = ServiceHealth.OPERATIONAL.value
    t0 = time.perf_counter()
    try:
        await db.execute(text("SELECT 1"))
        db_latency_ms = max(1, round((time.perf_counter() - t0) * 1000))
        if db_latency_ms > _DB_DEGRADED_MS:
            db_status = ServiceHealth.DEGRADED.value
    except Exception:
        db_ok = False
        db_status = ServiceHealth.OUTAGE.value
        logger.warning("Status readiness probe failed on database check", exc_info=True)

    storage_ok = _storage_ready(cfg)
    storage_status = ServiceHealth.OPERATIONAL.value if storage_ok else ServiceHealth.DEGRADED.value

    components: list[ComponentStatus] = [
        ComponentStatus(id="api", status=ServiceHealth.OPERATIONAL.value),
        ComponentStatus(id="database", status=db_status, latency_ms=db_latency_ms),
        ComponentStatus(id="storage", status=storage_status),
        ComponentStatus(id="auth", status=db_status),
    ]

    if ademico.is_configured():
        components.append(ComponentStatus(id="peppol", status=ServiceHealth.OPERATIONAL.value))

    if bool((cfg.idporten_client_id or "").strip()) or bool(
        (cfg.maskinporten_client_id or "").strip()
    ):
        gov_status = (
            ServiceHealth.OPERATIONAL.value
            if idporten_vault.is_configured(cfg)
            else ServiceHealth.DEGRADED.value
        )
        components.append(ComponentStatus(id="government", status=gov_status))

    if ext.health_features().get("ki", False):
        components.append(ComponentStatus(id="ki", status=ServiceHealth.OPERATIONAL.value))

    overall = _worst_health(*(c.status for c in components))
    return LiveProbeResult(
        checked_at=now,
        overall=overall,
        db_ok=db_ok,
        db_latency_ms=db_latency_ms,
        storage_ok=storage_ok,
        components=tuple(components),
    )


async def record_status_check(
    db: AsyncSession,
    *,
    settings: Settings | None = None,
) -> StatusCheck:
    """Execute one live probe and persist a zero-PII ``status_check`` row."""
    probe = await run_live_probe(db, settings=settings)
    row = StatusCheck(
        checked_at=probe.checked_at,
        overall=probe.overall,
        db_ok=probe.db_ok,
        db_latency_ms=probe.db_latency_ms,
        storage_ok=probe.storage_ok,
        components={c.id: c.status for c in probe.components},
    )
    db.add(row)
    await db.flush()
    invalidate_public_status_cache()
    return row


async def purge_old_checks(db: AsyncSession, *, retention_days: int = _HISTORY_DAYS) -> int:
    """Delete status check snapshots older than ``retention_days``."""
    cutoff = utc_now() - timedelta(days=max(1, retention_days))
    result = await db.execute(delete(StatusCheck).where(StatusCheck.checked_at < cutoff))
    deleted = int(result.rowcount or 0)  # type: ignore[attr-defined]
    if deleted:
        invalidate_public_status_cache()
    return deleted


async def record_regularly(sessions_factory: Callable[[], AsyncSession]) -> None:
    """Background lifespan task recording periodic health checks for 90-day uptime."""
    interval = get_settings().status_check_interval_seconds
    if interval <= 0:
        return
    await asyncio.sleep(_STARTUP_CHECK_DELAY_SECONDS)
    while True:
        try:
            async with sessions_factory() as db:
                await record_status_check(db)
                await db.commit()
        except asyncio.CancelledError:
            raise
        except Exception:
            # Never log at ERROR from the monitor loop itself, so transient DB
            # hiccups do not recurse into the error recorder.
            logger.warning("Periodic status check recording failed", exc_info=True)
        await asyncio.sleep(
            seconds_until_aligned_tick(max(30, get_settings().status_check_interval_seconds))
        )


def _oslo_day(dt: datetime) -> date:
    return as_utc(dt).astimezone(_OSLO).date()


async def build_public_status(
    db: AsyncSession,
    *,
    settings: Settings | None = None,
    days: int = _HISTORY_DAYS,
) -> PublicStatusSnapshot:
    """Assemble live status, 90-day daily uptime bars, incidents, and encryption flags."""
    cfg = settings or get_settings()
    probe = await run_live_probe(db, settings=cfg)
    today_oslo = _oslo_day(probe.checked_at)
    start_day = today_oslo - timedelta(days=days - 1)
    cutoff_utc = probe.checked_at - timedelta(days=days + 1)

    checks: list[tuple[datetime, str, int | None]] = []
    incidents: list[StatusIncident] = []
    if probe.db_ok:
        check_rows = (
            await db.execute(
                select(
                    StatusCheck.checked_at,
                    StatusCheck.overall,
                    StatusCheck.db_latency_ms,
                )
                .where(StatusCheck.checked_at >= cutoff_utc)
                .order_by(StatusCheck.checked_at.asc())
            )
        ).all()
        checks = [
            (checked_at, overall_val, latency_ms)
            for checked_at, overall_val, latency_ms in check_rows
        ]
        incidents = list(
            (
                await db.execute(
                    select(StatusIncident)
                    .where(
                        (StatusIncident.status != IncidentStatus.RESOLVED.value)
                        | (StatusIncident.started_at >= cutoff_utc)
                    )
                    .order_by(StatusIncident.started_at.desc(), StatusIncident.id.desc())
                    .limit(100)
                )
            )
            .scalars()
            .all()
        )

    active_incidents = tuple(
        inc for inc in incidents if inc.status != IncidentStatus.RESOLVED.value
    )
    recent_incidents = tuple(
        inc for inc in incidents if inc.status == IncidentStatus.RESOLVED.value
    )

    # Apply active non-resolved incidents to affected components & overall status.
    comp_map: dict[str, ComponentStatus] = {c.id: c for c in probe.components}
    overall = probe.overall
    for inc in active_incidents:
        inc_health = _impact_to_health(inc.impact)
        if inc.status != IncidentStatus.SCHEDULED.value:
            overall = _worst_health(overall, inc_health)
            for cid in inc.affected_components:
                if cid in comp_map:
                    existing = comp_map[cid]
                    comp_map[cid] = ComponentStatus(
                        id=existing.id,
                        status=_worst_health(existing.status, inc_health),
                        latency_ms=existing.latency_ms,
                    )

    # Group status checks by Oslo calendar day (scalar projection skips JSONB components).
    by_day: dict[date, list[tuple[str, int | None]]] = {}
    for checked_at, check_overall, check_latency_ms in checks:
        d = _oslo_day(checked_at)
        if start_day <= d <= today_oslo:
            by_day.setdefault(d, []).append((check_overall, check_latency_ms))

    # Map incidents that occurred over each calendar day so manual outage records
    # show honestly on the 90-day bar even if the server was unreachable then.
    incident_day_health: dict[date, str] = {}
    for inc in incidents:
        if inc.status == IncidentStatus.SCHEDULED.value or inc.impact == IncidentImpact.NONE.value:
            continue
        inc_health = _impact_to_health(inc.impact)
        inc_start = max(start_day, _oslo_day(inc.started_at))
        inc_end = min(
            today_oslo,
            _oslo_day(inc.resolved_at) if inc.resolved_at is not None else today_oslo,
        )
        cur = inc_start
        while cur <= inc_end:
            prev = incident_day_health.get(cur, ServiceHealth.OPERATIONAL.value)
            incident_day_health[cur] = _worst_health(prev, inc_health)
            cur += timedelta(days=1)

    daily: list[DailyUptimePoint] = []
    total_checks_90d = 0
    total_ok_90d = 0
    for offset in range(days):
        day = start_day + timedelta(days=offset)
        day_checks = by_day.get(day, [])
        inc_state = incident_day_health.get(day)
        if not day_checks:
            if inc_state is not None:
                daily.append(
                    DailyUptimePoint(
                        day=day,
                        status=inc_state,
                        uptime_percent=None,
                        checks_total=0,
                        checks_ok=0,
                        avg_latency_ms=None,
                    )
                )
            else:
                daily.append(
                    DailyUptimePoint(
                        day=day,
                        status="no_data",
                        uptime_percent=None,
                        checks_total=0,
                        checks_ok=0,
                        avg_latency_ms=None,
                    )
                )
            continue

        day_total = len(day_checks)
        day_ok = sum(
            1 for check_overall, _ in day_checks if check_overall != ServiceHealth.OUTAGE.value
        )
        total_checks_90d += day_total
        total_ok_90d += day_ok
        latencies = [latency_ms for _, latency_ms in day_checks if latency_ms is not None]
        avg_latency = round(sum(latencies) / len(latencies)) if latencies else None
        day_health = _worst_health(*(check_overall for check_overall, _ in day_checks))
        if inc_state is not None:
            day_health = _worst_health(day_health, inc_state)
        uptime_pct = round(100.0 * day_ok / day_total, 2)
        daily.append(
            DailyUptimePoint(
                day=day,
                status=day_health,
                uptime_percent=uptime_pct,
                checks_total=day_total,
                checks_ok=day_ok,
                avg_latency_ms=avg_latency,
            )
        )

    uptime_90d = round(100.0 * total_ok_90d / total_checks_90d, 2) if total_checks_90d > 0 else None

    return PublicStatusSnapshot(
        status=overall,
        checked_at=probe.checked_at,
        uptime_90d_percent=uptime_90d,
        checks_90d_total=total_checks_90d,
        components=tuple(comp_map.values()),
        daily_history=tuple(daily),
        active_incidents=active_incidents,
        recent_incidents=recent_incidents,
        encryption=encryption_posture(cfg),
    )


# --- Operator incident CRUD -------------------------------------------------------------


def _validate_components(raw: list[str]) -> list[str]:
    cleaned: list[str] = []
    for item in raw:
        cid = item.strip().lower()
        if cid not in KNOWN_COMPONENTS:
            raise InvalidStatusIncidentError(f"ukjent komponent i driftsmelding: {item!r}")
        if cid not in cleaned:
            cleaned.append(cid)
    return cleaned


async def list_incidents(db: AsyncSession, *, limit: int = 100) -> list[StatusIncident]:
    return list(
        (
            await db.execute(
                select(StatusIncident)
                .order_by(StatusIncident.started_at.desc(), StatusIncident.id.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )


async def create_incident(
    db: AsyncSession,
    *,
    title: str,
    body: str,
    status: IncidentStatus,
    impact: IncidentImpact,
    affected_components: list[str],
    started_at: datetime | None = None,
) -> StatusIncident:
    clean_title = title.strip()
    clean_body = body.strip()
    if not clean_title or len(clean_title) > 200:
        raise InvalidStatusIncidentError("tittel på driftsmelding må være mellom 1 og 200 tegn")
    if not clean_body or len(clean_body) > 4000:
        raise InvalidStatusIncidentError("tekst på driftsmelding må være mellom 1 og 4000 tegn")
    components = _validate_components(affected_components)
    now = utc_now()
    incident = StatusIncident(
        title=clean_title,
        body=clean_body,
        status=status.value,
        impact=impact.value,
        affected_components=components,
        started_at=as_utc(started_at) if started_at is not None else now,
        resolved_at=now if status == IncidentStatus.RESOLVED else None,
        created_at=now,
        updated_at=now,
    )
    db.add(incident)
    await db.flush()
    invalidate_public_status_cache()
    return incident


async def update_incident(
    db: AsyncSession,
    incident_id: int,
    *,
    title: str | None = None,
    body: str | None = None,
    status: IncidentStatus | None = None,
    impact: IncidentImpact | None = None,
    affected_components: list[str] | None = None,
) -> StatusIncident:
    incident = await db.get(StatusIncident, incident_id)
    if incident is None:
        raise StatusIncidentNotFoundError("fant ikke driftsmeldingen")

    if title is not None:
        clean_title = title.strip()
        if not clean_title or len(clean_title) > 200:
            raise InvalidStatusIncidentError("tittel på driftsmelding må være mellom 1 og 200 tegn")
        incident.title = clean_title
    if body is not None:
        clean_body = body.strip()
        if not clean_body or len(clean_body) > 4000:
            raise InvalidStatusIncidentError("tekst på driftsmelding må være mellom 1 og 4000 tegn")
        incident.body = clean_body
    if affected_components is not None:
        incident.affected_components = _validate_components(affected_components)
    if impact is not None:
        incident.impact = impact.value
    if status is not None:
        incident.status = status.value
        if status == IncidentStatus.RESOLVED:
            if incident.resolved_at is None:
                incident.resolved_at = utc_now()
        else:
            incident.resolved_at = None

    incident.updated_at = utc_now()
    await db.flush()
    invalidate_public_status_cache()
    return incident


async def delete_incident(db: AsyncSession, incident_id: int) -> None:
    incident = await db.get(StatusIncident, incident_id)
    if incident is None:
        raise StatusIncidentNotFoundError("fant ikke driftsmeldingen")
    await db.delete(incident)
    await db.flush()
    invalidate_public_status_cache()
