"""Monthly Peppol EHF fair-use quota tracking and anti-abuse safeguard."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.core.clock import as_utc, utc_now
from myntos.domain.peppol.errors import EhfMonthlyLimitError
from myntos.domain.peppol.models import (
    PeppolIncomingDocument,
    PeppolTransmission,
    TransmissionStatus,
)

_OSLO = ZoneInfo("Europe/Oslo")

_MONTHS_NB = (
    "januar",
    "februar",
    "mars",
    "april",
    "mai",
    "juni",
    "juli",
    "august",
    "september",
    "oktober",
    "november",
    "desember",
)


@dataclass(frozen=True)
class EhfMonthlyQuota:
    """Monthly Peppol EHF fair-use usage and cap for one company."""

    used: int
    sent: int
    received: int
    limit: int | None
    resets_at: datetime
    plan_code: str | None

    @property
    def remaining(self) -> int | None:
        if self.limit is None:
            return None
        return max(self.limit - self.used, 0)

    @property
    def exceeded(self) -> bool:
        return self.limit is not None and self.used >= self.limit


def month_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Start and end (UTC) of the current Norwegian calendar month."""
    moment = as_utc(now or utc_now()).astimezone(_OSLO)
    start_local = datetime(moment.year, moment.month, 1, tzinfo=_OSLO)
    if moment.month == 12:
        next_local = datetime(moment.year + 1, 1, 1, tzinfo=_OSLO)
    else:
        next_local = datetime(moment.year, moment.month + 1, 1, tzinfo=_OSLO)
    return start_local.astimezone(UTC), next_local.astimezone(UTC)


def _format_norwegian_day(day: date) -> str:
    return f"{day.day}. {_MONTHS_NB[day.month - 1]} {day.year}"


def _format_nb_int(value: int) -> str:
    return f"{value:,}".replace(",", " ")


async def monthly_ehf_quota(
    db: AsyncSession, company_id: int, *, now: datetime | None = None
) -> EhfMonthlyQuota:
    """Count sent (non-failed) + received EHFs this Norwegian calendar month against the tier cap.

    Incoming EHFs are always stored (never dropped) and count toward the
    company's monthly fair-use total; outgoing sends enforce the cap. When no
    plan plugin is installed, ``limit`` is ``None`` (unlimited).
    """
    moment = as_utc(now or utc_now())
    month_start, month_end = month_bounds(moment)

    sent_count = int(
        (
            await db.scalar(
                select(func.count(PeppolTransmission.id)).where(
                    PeppolTransmission.company_id == company_id,
                    PeppolTransmission.status != TransmissionStatus.FAILED,
                    PeppolTransmission.sent_at >= month_start,
                    PeppolTransmission.sent_at < month_end,
                )
            )
        )
        or 0
    )
    received_count = int(
        (
            await db.scalar(
                select(func.count(PeppolIncomingDocument.id)).where(
                    PeppolIncomingDocument.company_id == company_id,
                    PeppolIncomingDocument.created_at >= month_start,
                    PeppolIncomingDocument.created_at < month_end,
                )
            )
        )
        or 0
    )

    policy = await ext.ehf_plan_policy(db, company_id, now=moment)
    return EhfMonthlyQuota(
        used=sent_count + received_count,
        sent=sent_count,
        received=received_count,
        limit=policy.limit,
        resets_at=month_end,
        plan_code=policy.plan_code,
    )


async def require_ehf_monthly_quota(
    db: AsyncSession, company_id: int, *, now: datetime | None = None
) -> EhfMonthlyQuota:
    """Raise :class:`EhfMonthlyLimitError` if the company has reached its monthly EHF safeguard."""
    moment = as_utc(now or utc_now())
    quota = await monthly_ehf_quota(db, company_id, now=moment)
    if quota.exceeded and quota.limit is not None:
        reset_day = _format_norwegian_day(quota.resets_at.astimezone(_OSLO).date())
        used_txt = _format_nb_int(quota.used)
        limit_txt = _format_nb_int(quota.limit)
        brand = ext.brand()
        if quota.plan_code is None:
            raise EhfMonthlyLimitError(
                f"selskapet har nådd standard sikkerhetssperre mot misbruk for EHF ({used_txt} av "
                f"{limit_txt} sendte og mottatte EHF denne måneden). EHF over Peppol er 100 % "
                f"gratis i {brand.name} uten EHF-grense: send en e-post til {brand.contact_email}, "
                f"så fjerner vi sperren kostnadsfritt. Sperren nullstilles også automatisk "
                f"{reset_day}, og du kan alltid laste ned PDF- og EHF-filen selv"
            )
        policy = await ext.ehf_plan_policy(db, company_id, now=moment)
        plan_label = policy.plan_label or quota.plan_code
        raise EhfMonthlyLimitError(
            f"selskapet har nådd en sikkerhetssperre for EHF på {plan_label} ({used_txt} av "
            f"{limit_txt} sendte og mottatte EHF denne måneden). Sperren nullstilles "
            f"{reset_day}. Send en e-post til {brand.contact_email} dersom du trenger å fjerne "
            "sperren, eller last ned PDF- og EHF-filen selv"
        )
    return quota
