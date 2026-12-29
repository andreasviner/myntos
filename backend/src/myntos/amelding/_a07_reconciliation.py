"""A07 avstemmingsrapport reconciliation orchestration against posted LONN ledger.

Extracted from :mod:`myntos.amelding.service` to keep both modules cohesive and
modular. Public functions are re-exported from :mod:`myntos.amelding.service`
and resolve ``is_amelding_available`` and ``get_token_provider`` via that
module so test monkeypatches on ``myntos.amelding.service`` continue to work.
"""

from __future__ import annotations

import logging
import sys
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.amelding import reconcile
from myntos.amelding._post_io import (
    AmeldingPostIoCaller,
    clean_db_text,
    verify_amelding_post_io_access,
)
from myntos.amelding.elsewhere import sync_elsewhere_from_a07_months
from myntos.amelding.errors import (
    AmeldingNotAvailableError,
    AmeldingRemoteError,
)
from myntos.amelding.models import AmeldingReconciliation, AmeldingStatus, AmeldingSubmission
from myntos.amelding.reconcile import ReconciliationResult
from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.db.session import release_db_before_io
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.posting import ZERO
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import amelding as ske_amelding

logger = logging.getLogger("myntos.amelding.service")


def _is_available(cfg: Settings) -> bool:
    svc = sys.modules.get("myntos.amelding.service")
    fn = getattr(svc, "is_amelding_available", None)
    if callable(fn):
        return bool(fn(cfg))
    has_mp_key = cfg.maskinporten_key_material is not None or cfg.maskinporten_key_file is not None
    return bool(
        (cfg.maskinporten_client_id or "").strip()
        and has_mp_key
        and ske_amelding.is_configured(cfg)
    )


def _token_provider() -> Any:
    svc = sys.modules.get("myntos.amelding.service")
    fn = getattr(svc, "get_token_provider", get_token_provider)
    return fn()


async def get_reconciliation(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month_from: int = 1,
    month_to: int = 12,
) -> tuple[ReconciliationResult, AmeldingReconciliation | None]:
    """Compare latest A07 snapshot (or accepted A-melding submissions) against LONN ledger."""
    ledger = await reconcile.ledger_payroll_totals(
        db, company=company, year=year, month_from=month_from, month_to=month_to
    )
    latest_a07 = await db.scalar(
        select(AmeldingReconciliation)
        .where(
            AmeldingReconciliation.company_id == company.id,
            AmeldingReconciliation.year == year,
            AmeldingReconciliation.month_from == month_from,
            AmeldingReconciliation.month_to == month_to,
        )
        .order_by(AmeldingReconciliation.created_at.desc(), AmeldingReconciliation.id.desc())
        .limit(1)
    )
    if latest_a07 is not None:
        result = reconcile.compare_figures(
            year=year,
            month_from=month_from,
            month_to=month_to,
            source="a07",
            a07_reference=latest_a07.a07_reference,
            reported_gross=latest_a07.a07_gross,
            reported_forskuddstrekk=latest_a07.a07_forskuddstrekk,
            reported_aga=latest_a07.a07_aga,
            reported_aga_basis=latest_a07.a07_aga_basis,
            ledger=ledger,
        )
        return result, latest_a07

    # Fallback when no A07 has been fetched yet: sum latest accepted or filed-elsewhere
    # submission per month.
    subs = list(
        await db.scalars(
            select(AmeldingSubmission)
            .where(
                AmeldingSubmission.company_id == company.id,
                AmeldingSubmission.year == year,
                AmeldingSubmission.month >= month_from,
                AmeldingSubmission.month <= month_to,
                AmeldingSubmission.status.in_(
                    (AmeldingStatus.GODKJENT.value, AmeldingStatus.ANNET_PROGRAM.value)
                ),
            )
            .order_by(AmeldingSubmission.month.asc(), AmeldingSubmission.id.desc())
        )
    )
    latest_by_month: dict[int, AmeldingSubmission] = {}
    for sub in subs:
        if sub.month not in latest_by_month:
            latest_by_month[sub.month] = sub

    rep_gross = sum((s.total_gross for s in latest_by_month.values()), ZERO)
    rep_tax = sum((s.total_forskuddstrekk for s in latest_by_month.values()), ZERO)
    rep_aga = sum((s.total_aga for s in latest_by_month.values()), ZERO)
    rep_aga_basis = sum((s.total_aga_basis for s in latest_by_month.values()), ZERO)

    result = reconcile.compare_figures(
        year=year,
        month_from=month_from,
        month_to=month_to,
        source="innsendte_ameldinger",
        a07_reference=None,
        reported_gross=rep_gross,
        reported_forskuddstrekk=rep_tax,
        reported_aga=rep_aga,
        reported_aga_basis=rep_aga_basis,
        ledger=ledger,
    )
    return result, None


async def fetch_and_reconcile_a07(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month_from: int = 1,
    month_to: int = 12,
    user_id: int | None,
    settings: Settings | None = None,
    today: date | None = None,
    caller_access: AmeldingPostIoCaller | None = None,
) -> tuple[ReconciliationResult, AmeldingReconciliation, list[AmeldingSubmission]]:
    """Fetch official A07 avstemmingsrapport from Skatteetaten and reconcile against LONN ledger.

    Also records any unclosed past calendar months confirmed by Skatteetaten in
    A07's ``innsendinger`` list as ``annet_program`` (source ``"a07"``) so
    migrated companies immediately see those months as delivered and clear false
    overdue A-melding deadlines without re-submitting from Myntos.
    """
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    cfg = settings or get_settings()
    # Validate period range before contacting external services (without querying
    # ledger totals pre-I/O, which would become stale across the 20s+ HTTP call).
    reconcile.validate_reconciliation_period(year, month_from, month_to)
    if not _is_available(cfg):
        raise AmeldingNotAvailableError(
            "Skatteetaten A-melding API er ikke konfigurert i denne installasjonen"
        )
    sysuser = await systemuser_service.approved_for_resource(
        db, company, systemregister.AMELDING_AVSTEMMING_RESOURCE
    )
    if sysuser is None:
        raise AmeldingNotAvailableError(
            "Selskapet mangler godkjent Altinn-systembruker med tilgang til "
            "«A-melding avstemmingsinformasjon (A07)»."
        )
    company_id = company.id
    external_ref = sysuser.external_ref
    await release_db_before_io(db)

    try:
        token = await _token_provider().get_access_token(
            [ske_amelding.SCOPE],
            systemuser_org=orgnr,
            external_ref=external_ref,
        )
        report = await ske_amelding.fetch_a07_reconciliation(
            token,
            opplysningspliktig=orgnr,
            year=year,
            month_from=month_from,
            month_to=month_to,
            settings=cfg,
        )
    except MaskinportenError as err:
        logger.warning("Maskinporten token failed for A07 fetch (company=%s)", company_id)
        raise AmeldingRemoteError(
            "Klarte ikke å hente tilgangstoken fra Maskinporten for A07-avstemming."
        ) from err
    except ske_amelding.SkatteetatenAmeldingError as err:
        logger.warning(
            "Skatteetaten A07 fetch failed (company=%s status=%s code=%s)",
            company_id,
            err.status_code,
            err.code or "-",
        )
        raise AmeldingRemoteError(err.message) from err

    # Acquire canonical User -> Company FOR NO KEY UPDATE post-I/O and re-verify
    # live caller auth/session/key/membership/2FA, open non-test company, and orgnr
    # BEFORE inserting AmeldingReconciliation and syncing A07 months.
    locked_company = await verify_amelding_post_io_access(
        db,
        company_id=company_id,
        expected_orgnr=orgnr,
        feature="Henting av avstemmingsrapport (A07) fra Skatteetaten",
        require_non_test=True,
        caller_access=caller_access,
        lock=True,
        orgnr_changed_detail=(
            "Selskapets organisasjonsnummer ble endret under henting av A07. Prøv igjen."
        ),
    )
    clean_ref = clean_db_text(report.reference, max_len=128, scrub_fnr=True)
    ledger = await reconcile.ledger_payroll_totals(
        db, company=locked_company, year=year, month_from=month_from, month_to=month_to
    )
    result = reconcile.compare_figures(
        year=year,
        month_from=month_from,
        month_to=month_to,
        source="a07",
        a07_reference=clean_ref,
        reported_gross=report.sum_gross,
        reported_forskuddstrekk=report.sum_forskuddstrekk,
        reported_aga=report.sum_aga,
        reported_aga_basis=report.sum_aga_basis,
        ledger=ledger,
    )
    rec = AmeldingReconciliation(
        company_id=locked_company.id,
        year=year,
        month_from=month_from,
        month_to=month_to,
        a07_reference=clean_ref,
        a07_gross=result.reported_gross,
        a07_forskuddstrekk=result.reported_forskuddstrekk,
        a07_aga=result.reported_aga,
        a07_aga_basis=result.reported_aga_basis,
        ledger_5000=result.ledger_5000,
        ledger_2600=result.ledger_2600,
        ledger_2770=result.ledger_2770,
        diff_gross=result.diff_gross,
        diff_forskuddstrekk=result.diff_forskuddstrekk,
        diff_aga=result.diff_aga,
        is_balanced=result.is_balanced,
        details=report.raw,
        created_at=utc_now(),
        created_by_user_id=user_id,
    )
    db.add(rec)
    await db.flush()
    synced = await sync_elsewhere_from_a07_months(
        db,
        company=locked_company,
        months=report.months,
        a07_reference=clean_ref,
        user_id=user_id,
        today=today,
    )
    return result, rec, synced
