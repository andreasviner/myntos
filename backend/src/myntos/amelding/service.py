"""A-melding orchestration service: preview, A02 XML, submission, A03 polling, A07, Sammenstilling.

Every query filters explicitly on ``company.id`` (docs/company-isolation.md).
Nothing here commits; the API request owns the transaction boundary.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.amelding import builder, jsonwriter, reconcile, xmlwriter
from myntos.amelding.builder import AmeldingPayload
from myntos.amelding.elsewhere import (
    _employee_count_for_month as _employee_count_for_month,
)
from myntos.amelding.elsewhere import (
    extract_confirmed_months as extract_confirmed_months,
)
from myntos.amelding.elsewhere import (
    parse_period_ym as parse_period_ym,
)
from myntos.amelding.elsewhere import (
    record_filed_elsewhere as record_filed_elsewhere,
)
from myntos.amelding.elsewhere import (
    sync_elsewhere_from_a07_months as sync_elsewhere_from_a07_months,
)
from myntos.amelding.elsewhere import (
    withdraw_filed_elsewhere as withdraw_filed_elsewhere,
)
from myntos.amelding.errors import (
    AmeldingAlreadyClosedError,
    AmeldingNotAvailableError,
    AmeldingNotFoundError,
    AmeldingNotReadyError,
    AmeldingRemoteError,
)
from myntos.amelding.models import AmeldingReconciliation, AmeldingStatus, AmeldingSubmission
from myntos.amelding.reconcile import ReconciliationResult
from myntos.amelding.sammenstilling import (
    SammenstillingEmployeeSummary as SammenstillingEmployeeSummary,
)
from myntos.amelding.sammenstilling import (
    list_sammenstilling as list_sammenstilling,
)
from myntos.amelding.sammenstilling import (
    render_sammenstilling_for_employee as render_sammenstilling_for_employee,
)
from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.core.clock import oslo_today as oslo_today
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.formatting import filename_orgnr
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.posting import ZERO
from myntos.integrations.altinn import dialogporten, systemregister
from myntos.integrations.skatteetaten import amelding as ske_amelding
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)


def is_amelding_available(settings: Settings | None = None) -> bool:
    """Whether Maskinporten and Skatteetaten A-melding API are configured."""
    cfg = settings or get_settings()
    has_mp_key = cfg.maskinporten_key_material is not None or cfg.maskinporten_key_file is not None
    return bool(
        (cfg.maskinporten_client_id or "").strip()
        and has_mp_key
        and ske_amelding.is_configured(cfg)
    )


async def list_submissions(
    db: AsyncSession,
    company: Company,
    *,
    year: int | None = None,
    include_withdrawn: bool = False,
) -> list[AmeldingSubmission]:
    query = (
        select(AmeldingSubmission)
        .where(AmeldingSubmission.company_id == company.id)
        .order_by(
            AmeldingSubmission.year.desc(),
            AmeldingSubmission.month.desc(),
            AmeldingSubmission.id.desc(),
        )
    )
    if year is not None:
        query = query.where(AmeldingSubmission.year == year)
    if not include_withdrawn:
        query = query.where(AmeldingSubmission.status != AmeldingStatus.OPPHEVET.value)
    return list(await db.scalars(query))


async def get_submission(
    db: AsyncSession, company: Company, amelding_id: int
) -> AmeldingSubmission:
    row = await db.scalar(
        select(AmeldingSubmission).where(
            AmeldingSubmission.id == amelding_id,
            AmeldingSubmission.company_id == company.id,
        )
    )
    if row is None:
        raise AmeldingNotFoundError("finner ikke a-meldingen")
    return row


async def preview(db: AsyncSession, *, company: Company, year: int, month: int) -> AmeldingPayload:
    """Build a JSON-safe preview payload (masked fnr only)."""
    return await builder.build_amelding(
        db, company=company, year=year, month=month, include_fnr=False
    )


def _standing_elsewhere_error(year: int, month: int, *, has_external_id: bool) -> str:
    period = f"{year:04d}-{month:02d}"
    if has_external_id:
        return (
            f"A-melding for {period} er merket som sendt fra et annet program. Angre merkingen "
            "først hvis du vil sende en erstatningsmelding fra Myntos (erstatterMeldingsId er "
            "lagret og vil bli brukt automatisk)."
        )
    return (
        f"A-melding for {period} er merket som sendt fra et annet program uten meldingsId. "
        "Skal du sende en erstatningsmelding fra Myntos, må du først angre merkingen og oppgi "
        "det andre programmets meldingsId (fra A07/Altinn) slik at Skatteetaten ikke teller "
        "begge a-meldingene dobbelt."
    )


async def _latest_active_meldings_id(
    db: AsyncSession, company: Company, *, year: int, month: int
) -> str | None:
    """Return the latest ``meldingsId`` accepted, submitted, external, or uncertainly in-flight.

    Skatteetaten adds A-meldinger together within the same calendar month unless
    subsequent submissions carry ``erstatterMeldingsId``. Priority order:

    1. **Confirmed / submitted / known at Skatteetaten:** the newest ``godkjent``
       or ``sendt`` row, or a withdrawn ``opphevet`` row carrying an external
       ``meldingsId`` in ``forsendelses_id``. Preferring this tier guarantees
       that when a *replacement* attempt failed or never arrived at Skatteetaten,
       the next replacement targets the latest accepted/submitted a-melding
       instead of the failed replacement.
    2. **Uncertain in-flight original (only when no Tier 1 row exists):** the
       newest ``utkast`` / ``feilet`` row with non-null ``submitted_at`` (an
       initial send whose reply was lost), so retrying an uncertain first
       submission still links ``erstatterMeldingsId`` instead of sending a
       duplicate original. Pre-send Maskinporten failures and definitive 4xx
       rejections leave ``submitted_at = None`` so they do not pollute the chain.
    """
    confirmed = (
        await db.execute(
            select(
                AmeldingSubmission.status,
                AmeldingSubmission.idempotency_key,
                AmeldingSubmission.forsendelses_id,
            )
            .where(
                AmeldingSubmission.company_id == company.id,
                AmeldingSubmission.year == year,
                AmeldingSubmission.month == month,
                or_(
                    AmeldingSubmission.status.in_(
                        (AmeldingStatus.GODKJENT.value, AmeldingStatus.SENDT.value)
                    ),
                    (
                        (AmeldingSubmission.status == AmeldingStatus.OPPHEVET.value)
                        & AmeldingSubmission.forsendelses_id.is_not(None)
                    ),
                ),
            )
            .order_by(AmeldingSubmission.id.desc())
            .limit(1)
        )
    ).first()
    if confirmed is not None:
        confirmed_status, confirmed_idem, confirmed_ext_id = confirmed
        if confirmed_status == AmeldingStatus.OPPHEVET.value:
            return str(confirmed_ext_id) if confirmed_ext_id else None
        return str(confirmed_idem)

    uncertain_original = await db.scalar(
        select(AmeldingSubmission.idempotency_key)
        .where(
            AmeldingSubmission.company_id == company.id,
            AmeldingSubmission.year == year,
            AmeldingSubmission.month == month,
            AmeldingSubmission.status.in_(
                (AmeldingStatus.UTKAST.value, AmeldingStatus.FEILET.value)
            ),
            AmeldingSubmission.submitted_at.is_not(None),
        )
        .order_by(AmeldingSubmission.id.desc())
        .limit(1)
    )
    return str(uncertain_original) if uncertain_original else None


async def build_preview_xml(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month: int,
    settings: Settings | None = None,
) -> tuple[str, str]:
    """Generate canonical A02 XML for human download (never open to agent keys)."""
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    standing_elsewhere = (
        await db.execute(
            select(AmeldingSubmission.id, AmeldingSubmission.forsendelses_id)
            .where(
                AmeldingSubmission.company_id == company.id,
                AmeldingSubmission.year == year,
                AmeldingSubmission.month == month,
                AmeldingSubmission.status == AmeldingStatus.ANNET_PROGRAM.value,
            )
            .order_by(AmeldingSubmission.id.desc())
            .limit(1)
        )
    ).first()
    if standing_elsewhere is not None:
        raise AmeldingAlreadyClosedError(
            _standing_elsewhere_error(year, month, has_external_id=bool(standing_elsewhere[1]))
        )

    payload = await builder.build_amelding(
        db, company=company, year=year, month=month, include_fnr=True, settings=settings
    )
    if not payload.submittable:
        first_msg = next(f.message for f in payload.findings if f.blocking)
        raise AmeldingNotReadyError(first_msg)
    prior_meldings_id = await _latest_active_meldings_id(db, company, year=year, month=month)
    ref = f"myntos-{orgnr}-{payload.period}-utkast"
    xml = xmlwriter.build_a02_xml(payload, meldings_id=ref, erstatter_meldings_id=prior_meldings_id)
    filename = f"amelding-{orgnr}-{payload.period}.xml"
    return xml, filename


async def submit(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    year: int,
    month: int,
    user_id: int | None,
    settings: Settings | None = None,
) -> AmeldingSubmission:
    """Build A02 XML, archive it, and submit to Skatteetaten via Maskinporten systembruker."""
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    cfg = settings or get_settings()
    if not is_amelding_available(cfg):
        raise AmeldingNotAvailableError(
            "Skatteetaten A-melding API er ikke konfigurert i denne installasjonen. "
            "Du kan laste ned A02 XML og levere manuelt i Altinn."
        )
    sysuser = await systemuser_service.approved_for_resource(
        db, company, systemregister.AMELDING_RESOURCE
    )
    if sysuser is None:
        raise AmeldingNotAvailableError(
            "Selskapet mangler godkjent Altinn-systembruker med tilgang til «A-melding». "
            "Opprett eller oppdater systembruker under Innstillinger for selskapet → "
            "Altinn-tilkobling."
        )

    # Serialize concurrent A-melding submissions per company BEFORE checking
    # standing_elsewhere / _latest_active_meldings_id and inserting the in-flight
    # UTKAST row, so two simultaneous clicks cannot both send unlinked originals.
    # The row lock is released by db.commit() strictly BEFORE the HTTP call to
    # Skatteetaten.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())

    standing_elsewhere = (
        await db.execute(
            select(AmeldingSubmission.id, AmeldingSubmission.forsendelses_id)
            .where(
                AmeldingSubmission.company_id == company.id,
                AmeldingSubmission.year == year,
                AmeldingSubmission.month == month,
                AmeldingSubmission.status == AmeldingStatus.ANNET_PROGRAM.value,
            )
            .order_by(AmeldingSubmission.id.desc())
            .limit(1)
        )
    ).first()
    if standing_elsewhere is not None:
        raise AmeldingAlreadyClosedError(
            _standing_elsewhere_error(year, month, has_external_id=bool(standing_elsewhere[1]))
        )

    payload = await builder.build_amelding(
        db, company=company, year=year, month=month, include_fnr=True, settings=cfg
    )
    if not payload.submittable:
        first_msg = next(f.message for f in payload.findings if f.blocking)
        raise AmeldingNotReadyError(first_msg)
    assert payload.virksomhet_orgnr is not None  # noqa: S101

    prior_meldings_id = await _latest_active_meldings_id(db, company, year=year, month=month)
    is_replacement = prior_meldings_id is not None
    idempotency_key = str(uuid.uuid4())
    now = utc_now()
    xml_str = xmlwriter.build_a02_xml(
        payload,
        meldings_id=idempotency_key,
        erstatter_meldings_id=prior_meldings_id,
        leveringstidspunkt=now,
    )
    json_payload = jsonwriter.build_a02_json(
        payload,
        meldings_id=idempotency_key,
        erstatter_meldings_id=prior_meldings_id,
        leveringstidspunkt=now,
    )

    xml_key = await storage.save(
        content=xml_str.encode("utf-8"),
        filename=f"amelding-{orgnr}-{payload.period}.xml",
        content_type="application/xml",
    )

    company_id = company.id
    external_ref = sysuser.external_ref
    period = payload.period

    row = AmeldingSubmission(
        company_id=company_id,
        year=year,
        month=month,
        period=period,
        status=AmeldingStatus.UTKAST.value,
        idempotency_key=idempotency_key,
        is_replacement=is_replacement,
        opplysningspliktig_orgnr=orgnr,
        virksomhet_orgnr=payload.virksomhet_orgnr,
        total_gross=payload.total_gross,
        total_forskuddstrekk=payload.total_forskuddstrekk,
        total_aga=payload.total_aga,
        total_aga_basis=payload.total_aga_basis,
        employee_count=len(payload.inntektsmottakere),
        betaling_kontonummer=payload.payment_account,
        forskuddstrekk_forfall=payload.expected_forskuddstrekk_due_date,
        aga_forfall=payload.expected_aga_due_date,
        a02_xml_storage_key=xml_key,
        created_at=now,
        created_by_user_id=user_id,
    )
    db.add(row)
    await db.flush()
    row_id = row.id

    try:
        token = await get_token_provider().get_access_token(
            [ske_amelding.SCOPE],
            systemuser_org=orgnr,
            external_ref=external_ref,
        )
    except MaskinportenError as err:
        row.status = AmeldingStatus.FEILET.value
        row.error_message = "Klarte ikke å hente tilgangstoken fra Maskinporten for a-melding."
        row.submitted_at = None
        # Persist the FEILET audit row before raising so the request rollback does not
        # discard the record and orphan the archived A02 XML blob in document storage.
        await db.commit()
        logger.warning(
            "Maskinporten token failed for A-melding submit (company=%s period=%s)",
            company_id,
            period,
        )
        raise AmeldingRemoteError(row.error_message) from err

    # Commit the in-flight submission row (with meldingsId and submitted_at set)
    # BEFORE calling Skatteetaten so a lost response, timeout, or worker crash
    # leaves a durable trace and every retry links erstatterMeldingsId instead of
    # sending a duplicate original (which Skatteetaten would add together).
    row.submitted_at = utc_now()
    row.submitted_by_user_id = user_id
    await db.commit()

    try:
        receipt = await ske_amelding.submit_amelding(
            token,
            periode=period,
            opplysningspliktig=orgnr,
            json_payload=json_payload,
            idempotency_key=idempotency_key,
            settings=cfg,
        )
    except ske_amelding.SkatteetatenAmeldingError as err:
        persisted = await db.scalar(
            select(AmeldingSubmission).where(
                AmeldingSubmission.id == row_id,
                AmeldingSubmission.company_id == company_id,
            )
        )
        if persisted is not None:
            persisted.status = AmeldingStatus.FEILET.value
            persisted.error_message = err.message[:1000]
            # Only clear submitted_at when Skatteetaten definitively rejected
            # the request with a non-timeout/non-conflict 4xx; on transport
            # errors, timeouts, 408/409, or 5xx keep submitted_at non-null so
            # the next attempt replaces this meldingsId.
            definitive_unaccepted = (
                err.status_code is not None
                and 400 <= err.status_code < 500
                and err.status_code not in (408, 409)
            )
            if definitive_unaccepted:
                persisted.submitted_at = None
            await db.commit()
        logger.warning(
            "Skatteetaten A-melding submit failed (company=%s period=%s status=%s code=%s)",
            company_id,
            period,
            err.status_code,
            err.code or "-",
        )
        raise AmeldingRemoteError(err.message) from err

    persisted_ok = await db.scalar(
        select(AmeldingSubmission).where(
            AmeldingSubmission.id == row_id,
            AmeldingSubmission.company_id == company_id,
        )
    )
    assert persisted_ok is not None  # noqa: S101
    persisted_ok.forsendelses_id = receipt.forsendelses_id[:128]
    persisted_ok.dialog_id = receipt.dialog_id[:128] if receipt.dialog_id else None
    persisted_ok.status = receipt.status
    persisted_ok.submitted_at = utc_now()
    persisted_ok.submitted_by_user_id = user_id
    if receipt.status == AmeldingStatus.GODKJENT.value:
        persisted_ok.confirmed_at = persisted_ok.submitted_at
    await db.flush()
    return persisted_ok


async def poll_a03_feedback(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    amelding_id: int,
    settings: Settings | None = None,
) -> AmeldingSubmission:
    """Fetch A03 processing feedback and payment details (KID, account, due dates)."""
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    cfg = settings or get_settings()
    row = await get_submission(db, company, amelding_id)
    if row.status in (AmeldingStatus.ANNET_PROGRAM.value, AmeldingStatus.OPPHEVET.value):
        raise AmeldingNotReadyError(
            "a-meldingen ble ikke sendt fra Myntos og kan ikke oppdateres med A03 fra Skatteetaten"
        )
    if not row.forsendelses_id:
        raise AmeldingNotReadyError(
            "a-meldingen mangler forsendelsesId og kan ikke oppdateres fra Skatteetaten"
        )
    if not is_amelding_available(cfg):
        raise AmeldingNotAvailableError(
            "Skatteetaten A-melding API er ikke konfigurert i denne installasjonen"
        )
    sysuser = await systemuser_service.approved_for_resource(
        db, company, systemregister.AMELDING_RESOURCE
    )
    if sysuser is None:
        raise AmeldingNotAvailableError(
            "Selskapet mangler godkjent Altinn-systembruker for «A-melding»"
        )

    # Resolve the A03 feedback transmission ID via Dialogporten when dialog_id is
    # a canonical UUID. Skatteetaten posts A03 feedback as a separate transmission
    # on the dialog with an API attachment URL pointing at ameldingtilbakemelding.
    target_forsendelse_id = row.forsendelses_id
    if row.dialog_id and dialogporten.parse_dialog_uuid(row.dialog_id) is not None:
        try:
            dp_token = await get_token_provider().get_access_token(
                [dialogporten.SCOPE],
                systemuser_org=orgnr,
                external_ref=sysuser.external_ref,
            )
            dialog = await dialogporten.get_dialog(dp_token, dialog_id=row.dialog_id, settings=cfg)
        except (MaskinportenError, dialogporten.DialogportenError) as err:
            logger.warning(
                "Dialogporten A03 lookup unavailable for company=%s (%s); trying direct poll",
                company.id,
                type(err).__name__,
            )
            dialog = None
        if dialog is not None and dialogporten.party_matches_orgnr(dialog.party, orgnr):
            fb_id, has_feedback = ske_amelding.extract_dialog_a03_forsendelse_id(
                dialog,
                submission_forsendelse_id=row.forsendelses_id,
                trusted_base_url=ske_amelding.tilbakemelding_base_url(cfg),
            )
            if not has_feedback:
                # Skatteetaten has not posted the A03 feedback transmission yet.
                return row
            if fb_id:
                target_forsendelse_id = fb_id

    try:
        token = await get_token_provider().get_access_token(
            [ske_amelding.SCOPE],
            systemuser_org=orgnr,
            external_ref=sysuser.external_ref,
        )
        feedback = await ske_amelding.fetch_a03_feedback(
            token,
            forsendelses_id=target_forsendelse_id,
            meldings_id=row.idempotency_key,
            settings=cfg,
        )
    except MaskinportenError as err:
        logger.warning("Maskinporten token failed for A03 poll (company=%s)", company.id)
        raise AmeldingRemoteError(
            "Klarte ikke å hente tilgangstoken fra Maskinporten for A03-tilbakemelding."
        ) from err
    except ske_amelding.SkatteetatenAmeldingError as err:
        logger.warning(
            "Skatteetaten A03 poll failed (company=%s status=%s code=%s)",
            company.id,
            err.status_code,
            err.code or "-",
        )
        raise AmeldingRemoteError(err.message) from err

    a03_key = await storage.save(
        content=feedback.raw_bytes,
        filename=f"amelding-a03-{orgnr}-{row.period}.json",
        content_type="application/json",
    )

    row.status = feedback.status
    row.a03_status_code = feedback.status_code[:64] if feedback.status_code else None
    row.a03_messages = list(feedback.messages)
    row.a03_storage_key = a03_key
    if feedback.payment.kontonummer:
        row.betaling_kontonummer = feedback.payment.kontonummer[:32]
    if feedback.payment.forskuddstrekk_kid:
        row.forskuddstrekk_kid = feedback.payment.forskuddstrekk_kid[:64]
    if feedback.payment.forskuddstrekk_forfall:
        row.forskuddstrekk_forfall = feedback.payment.forskuddstrekk_forfall
    if feedback.payment.aga_kid:
        row.aga_kid = feedback.payment.aga_kid[:64]
    if feedback.payment.aga_forfall:
        row.aga_forfall = feedback.payment.aga_forfall
    if feedback.status == AmeldingStatus.GODKJENT.value:
        row.confirmed_at = utc_now()
    elif feedback.status == AmeldingStatus.AVVIST.value and feedback.messages:
        row.error_message = "; ".join(
            m.get("beskrivelse", "") for m in feedback.messages if m.get("beskrivelse")
        )[:1000]

    await db.flush()
    return row


async def get_submission_xml(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    amelding_id: int,
) -> tuple[bytes, str]:
    """Read archived A02 XML for a submission (restricted to human users, never keys)."""
    row = await get_submission(db, company, amelding_id)
    if not row.a02_xml_storage_key:
        raise AmeldingNotFoundError("finner ikke lagret A02 XML for denne a-meldingen")
    try:
        xml_bytes = await storage.load(row.a02_xml_storage_key)
    except ObjectNotFoundError as err:
        logger.exception("Archived A02 XML missing from storage for amelding %s", row.id)
        raise AmeldingNotFoundError("finner ikke lagret A02 XML i dokumentlageret") from err
    slug = filename_orgnr(company.orgnr, company_id=company.id)
    return xml_bytes, f"amelding-{slug}-{row.period}-id{row.id}.xml"


# --- A07 Reconciliation -----------------------------------------------------------------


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
) -> tuple[ReconciliationResult, AmeldingReconciliation, list[AmeldingSubmission]]:
    """Fetch official A07 avstemmingsrapport from Skatteetaten and reconcile against LONN ledger.

    Also records any unclosed past calendar months confirmed by Skatteetaten in
    A07's ``innsendinger`` list as ``annet_program`` (source ``"a07"``) so
    migrated companies immediately see those months as delivered and clear false
    overdue A-melding deadlines without re-submitting from Myntos.
    """
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    cfg = settings or get_settings()
    # Validate period range first.
    ledger = await reconcile.ledger_payroll_totals(
        db, company=company, year=year, month_from=month_from, month_to=month_to
    )
    if not is_amelding_available(cfg):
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

    try:
        token = await get_token_provider().get_access_token(
            [ske_amelding.SCOPE],
            systemuser_org=orgnr,
            external_ref=sysuser.external_ref,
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
        logger.warning("Maskinporten token failed for A07 fetch (company=%s)", company.id)
        raise AmeldingRemoteError(
            "Klarte ikke å hente tilgangstoken fra Maskinporten for A07-avstemming."
        ) from err
    except ske_amelding.SkatteetatenAmeldingError as err:
        logger.warning(
            "Skatteetaten A07 fetch failed (company=%s status=%s code=%s)",
            company.id,
            err.status_code,
            err.code or "-",
        )
        raise AmeldingRemoteError(err.message) from err

    result = reconcile.compare_figures(
        year=year,
        month_from=month_from,
        month_to=month_to,
        source="a07",
        a07_reference=report.reference,
        reported_gross=report.sum_gross,
        reported_forskuddstrekk=report.sum_forskuddstrekk,
        reported_aga=report.sum_aga,
        reported_aga_basis=report.sum_aga_basis,
        ledger=ledger,
    )
    rec = AmeldingReconciliation(
        company_id=company.id,
        year=year,
        month_from=month_from,
        month_to=month_to,
        a07_reference=report.reference[:128] if report.reference else None,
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
        company=company,
        months=report.months,
        a07_reference=report.reference,
        user_id=user_id,
        today=today,
    )
    return result, rec, synced
