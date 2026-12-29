"""Push notification triggers and sweep for the MVA registration threshold (50 000 / 140 000 kr).

Notifies eligible company members (with ``ledger:read`` and the ``mva_threshold``
preference enabled) when an unregistered business reaches 80 % of its statutory
12-month taxable turnover threshold (``approaching``) or crosses it
(``crossed``). All payloads carry zero amounts or PII, matching Myntos's
privacy guarantee for APNs/FCM/Expo push transport.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

if TYPE_CHECKING:
    from fastapi import BackgroundTasks, Request

from myntos.core.clock import OSLO, as_utc, oslo_today, utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.i18n import normalize_language
from myntos.domain.identity.models import CompanyMembership, User
from myntos.domain.ledger.models import Company
from myntos.domain.mva.registration import (
    ThresholdStatus,
    compute_threshold_snapshot,
)
from myntos.domain.notifications.models import (
    DeliveryStatus,
    NotificationCategory,
    NotificationPreference,
    PushDevice,
)
from myntos.domain.notifications.service._common import (
    _category_enabled,
    _pkg_attr,
    _role_has_ledger_read,
    logger,
)
from myntos.domain.notifications.service.dispatch import (
    _eligible_company_recipients,
    dispatch_to_recipient,
    snapshot_devices,
)
from myntos.domain.notifications.service.events import (
    _company_has_active_device,
    _resolve_sessions,
)
from myntos.domain.notifications.transport import PushPayload, brand_display_name


def build_mva_threshold_payload(
    *,
    company_id: int,
    milestone: str,
    language: str,
) -> PushPayload:
    """Build a zero-PII push notification for an approaching or crossed VAT threshold."""
    lang = normalize_language(language)
    brand = brand_display_name()
    if milestone == "crossed":
        if lang == "en":
            title = "Ready for VAT registration"
            body = (
                "Taxable turnover has passed the VAT registration threshold. "
                f"Open {brand} to start registration, supplemental VAT invoicing, "
                "and § 8-6 deduction."
            )
        else:
            title = "Klar for mva-registrering"
            body = (
                f"Avgiftspliktig omsetning har passert mva-grensen. "
                f"Åpne {brand} for registrering, etterfakturering og tilbakegående oppgjør."
            )
    elif lang == "en":
        title = "Approaching VAT threshold"
        body = (
            f"Taxable turnover has reached 80 % of the VAT registration threshold. "
            f"Open {brand} to track progress."
        )
    else:
        title = "Nærmer seg mva-grensen"
        body = (
            f"Avgiftspliktig omsetning har nådd 80 % av mva-grensen. "
            f"Åpne {brand} for å se fremdriften."
        )

    return PushPayload(
        title=title,
        body=body,
        category=NotificationCategory.MVA_THRESHOLD.value,
        event_type=f"mva_threshold_{milestone}",
        channel_id="deadlines",
        time_sensitive=(milestone == "crossed"),
        data={
            "type": "mva_threshold",
            "milestone": milestone,
            "company_id": company_id,
            "route": "/frister/mva-registrering",
        },
    )


async def notify_mva_threshold_for_company(
    db: AsyncSession,
    *,
    company: Company,
    as_of: date | None = None,
    settings: Settings | None = None,
) -> int:
    """Evaluate rolling 12-month turnover for ``company`` and push-notify if at 80 % or crossed."""
    if (
        company.closed_at is not None
        or bool(getattr(company, "is_test", False))
        or company.orgnr is None
        or company.vat_registered
        or bool(getattr(company, "vat_registration_goal_hidden", False))
    ):
        return 0

    snap = await compute_threshold_snapshot(
        db, company=company, as_of=as_of or oslo_today(), include_drafts=False
    )
    if snap.status is ThresholdStatus.PASSERT:
        milestone = "crossed"
        # Stable deduplication bucket per company + threshold level (50 000 /
        # 140 000 kr) rather than ``snap.crossed_on``: in a sliding 12-month
        # window, older invoices dropping off shifts ``crossed_on`` forward and
        # would otherwise re-fire the "VAT limit passed" push repeatedly.
        bucket = str(int(snap.threshold_amount))
    elif snap.status is ThresholdStatus.NAERMER_SEG:
        milestone = "approaching"
        half = 1 if snap.as_of.month <= 6 else 2
        bucket = f"{snap.as_of.year}-H{half}"
    else:
        return 0

    recipients = await _eligible_company_recipients(
        db,
        company.id,
        category=NotificationCategory.MVA_THRESHOLD,
    )
    if not recipients:
        return 0

    company_id = company.id
    work_items = [
        (
            rec.user.id,
            snapshot_devices(rec.devices),
            build_mva_threshold_payload(
                company_id=company_id,
                milestone=milestone,
                language=rec.user.preferred_language,
            ),
            f"user:{rec.user.id}:mva_threshold:{company_id}:{milestone}:{bucket}",
        )
        for rec in recipients
    ]
    dispatch_fn = _pkg_attr("dispatch_to_recipient", dispatch_to_recipient)
    sent = 0
    for uid, devices, payload, dedupe_key in work_items:
        status = await dispatch_fn(
            db,
            user_id=uid,
            company_id=company_id,
            devices=devices,
            payload=payload,
            category=NotificationCategory.MVA_THRESHOLD,
            dedupe_key=dedupe_key,
            settings=settings,
        )
        if status is DeliveryStatus.SENT:
            sent += 1
    return sent


async def notify_mva_threshold_bg(
    sessions: async_sessionmaker[AsyncSession],
    *,
    company_id: int,
) -> None:
    """Fire-and-forget background check after issuing an invoice or booking revenue."""
    try:
        async with sessions() as db:
            company = await db.scalar(
                select(Company).where(
                    Company.id == company_id,
                    Company.closed_at.is_(None),
                    Company.is_test.is_(False),
                )
            )
            if company is None:
                return
            await notify_mva_threshold_for_company(db, company=company)
            await db.commit()
    except Exception as exc:
        logger.warning(
            "MVA threshold push dispatch failed for company %d: %s",
            company_id,
            type(exc).__name__,
        )


async def schedule_mva_threshold_push(
    db: AsyncSession,
    request: Request,
    background: BackgroundTasks,
    *,
    company: Company,
) -> None:
    """Queue an MVA threshold push check for unregistered businesses with active devices."""
    if (
        company.closed_at is not None
        or bool(getattr(company, "is_test", False))
        or company.orgnr is None
        or company.vat_registered
        or bool(getattr(company, "vat_registration_goal_hidden", False))
    ):
        return
    company_id = company.id
    if not await _company_has_active_device(db, company_id):
        return
    await db.commit()
    background.add_task(
        notify_mva_threshold_bg,
        _resolve_sessions(request),
        company_id=company_id,
    )


async def sweep_mva_thresholds(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> int:
    """Periodic safety-net sweep for unregistered companies that crossed the VAT threshold."""
    cfg = settings or get_settings()
    if not cfg.push_notifications_enabled:
        return 0

    active_user_ids = list(
        await db.scalars(
            select(PushDevice.user_id)
            .join(User, User.id == PushDevice.user_id)
            .where(
                PushDevice.is_active.is_(True),
                User.is_active.is_(True),
                User.deleted_at.is_(None),
            )
            .distinct()
        )
    )
    if not active_user_ids:
        return 0

    prefs_by_user = {
        row.user_id: row
        for row in await db.scalars(
            select(NotificationPreference).where(
                NotificationPreference.user_id.in_(active_user_ids)
            )
        )
    }
    eligible_user_ids = [
        uid
        for uid in active_user_ids
        if _category_enabled(prefs_by_user.get(uid), NotificationCategory.MVA_THRESHOLD)
    ]
    if not eligible_user_ids:
        return 0

    membership_rows = (
        await db.execute(
            select(CompanyMembership.company_id, CompanyMembership.role)
            .join(Company, Company.id == CompanyMembership.company_id)
            .where(
                CompanyMembership.user_id.in_(eligible_user_ids),
                Company.closed_at.is_(None),
                Company.is_test.is_(False),
                Company.orgnr.is_not(None),
                Company.vat_registered.is_(False),
                Company.vat_registration_goal_hidden.is_(False),
            )
        )
    ).all()
    company_ids = sorted(
        {int(cid) for cid, role_str in membership_rows if _role_has_ledger_read(role_str)}
    )
    if not company_ids:
        return 0

    ref_day = as_utc(now or utc_now()).astimezone(OSLO).date()
    sent_total = 0
    for cid in company_ids:
        try:
            company = await db.scalar(select(Company).where(Company.id == cid))
            if company is None:
                continue
            sent_for_company = await notify_mva_threshold_for_company(
                db, company=company, as_of=ref_day, settings=cfg
            )
            await db.commit()
            sent_total += sent_for_company
        except Exception as exc:
            await db.rollback()
            logger.warning(
                "MVA threshold sweep failed for company %d: %s",
                cid,
                type(exc).__name__,
                exc_info=True,
            )
    return sent_total
