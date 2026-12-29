"""A-melding orchestration service: preview, A02 XML, submission, A03 polling, A07, Sammenstilling.

Every query filters explicitly on ``company.id`` (docs/company-isolation.md).
Nothing here commits; the API request owns the transaction boundary.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.amelding import builder, jsonwriter, xmlwriter
from myntos.amelding._a07_reconciliation import (
    fetch_and_reconcile_a07 as fetch_and_reconcile_a07,
)
from myntos.amelding._a07_reconciliation import (
    get_reconciliation as get_reconciliation,
)
from myntos.amelding._post_io import (
    AmeldingPostIoCaller,
    clean_db_text,
    is_valid_pg_int32,
    verify_amelding_post_io_access,
)
from myntos.amelding.builder import AmeldingPayload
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
from myntos.amelding.models import AmeldingStatus, AmeldingSubmission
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
from myntos.db.session import release_db_before_io, run_uninterruptible
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.bilag import service as bilag_service
from myntos.domain.identity import pitr_ledger
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.integrations.altinn import dialogporten, systemregister
from myntos.integrations.skatteetaten import amelding as ske_amelding
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

# Refuse overlapping concurrent A-melding submissions for the same period while
# an in-flight UTKAST row is still uploading/posting (well above the 45 s HTTP
# timeout). Crashed workers leaving an orphaned UTKAST expire after this window
# so a later retry safely links erstatterMeldingsId via Tier 2.
_INFLIGHT_SUBMISSION_GUARD_SECONDS = 120


async def _has_active_inflight_submission(
    db: AsyncSession,
    *,
    company_id: int,
    year: int,
    month: int,
    now: datetime,
) -> bool:
    """Return True if an active in-flight ``UTKAST`` submission is currently running."""
    latest_inflight = await db.scalar(
        select(AmeldingSubmission.submitted_at)
        .where(
            AmeldingSubmission.company_id == company_id,
            AmeldingSubmission.year == year,
            AmeldingSubmission.month == month,
            AmeldingSubmission.status == AmeldingStatus.UTKAST.value,
            AmeldingSubmission.submitted_at.is_not(None),
        )
        .order_by(AmeldingSubmission.id.desc())
        .limit(1)
    )
    if latest_inflight is None:
        return False
    submitted_utc = (
        latest_inflight.astimezone(UTC)
        if latest_inflight.tzinfo is not None
        else latest_inflight.replace(tzinfo=UTC)
    )
    now_utc = now.astimezone(UTC) if now.tzinfo is not None else now.replace(tzinfo=UTC)
    cutoff = now_utc - timedelta(seconds=_INFLIGHT_SUBMISSION_GUARD_SECONDS)
    return submitted_utc >= cutoff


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
    if not is_valid_pg_int32(amelding_id):
        raise AmeldingNotFoundError("finner ikke a-meldingen")
    row = await db.scalar(
        select(AmeldingSubmission)
        .where(
            AmeldingSubmission.id == amelding_id,
            AmeldingSubmission.company_id == company.id,
        )
        .execution_options(populate_existing=True)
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
    caller_access: AmeldingPostIoCaller | None = None,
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

    # Fast-fail unlocked validation before contacting Maskinporten so blocked
    # or unready months never waste external auth traffic or hold DB locks.
    pre_elsewhere = (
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
    if pre_elsewhere is not None:
        raise AmeldingAlreadyClosedError(
            _standing_elsewhere_error(year, month, has_external_id=bool(pre_elsewhere[1]))
        )
    if await _has_active_inflight_submission(
        db, company_id=company.id, year=year, month=month, now=utc_now()
    ):
        raise AmeldingAlreadyClosedError(
            f"En innsending av a-melding for {year:04d}-{month:02d} pågår allerede. "
            "Vent et øyeblikk og oppdater status før du prøver igjen."
        )
    pre_payload = await builder.build_amelding(
        db, company=company, year=year, month=month, include_fnr=True, settings=cfg
    )
    if not pre_payload.submittable:
        first_msg = next(f.message for f in pre_payload.findings if f.blocking)
        raise AmeldingNotReadyError(first_msg)

    company_id = company.id
    external_ref = sysuser.external_ref
    pre_period = pre_payload.period

    # Acquire Maskinporten access token with zero DB locks held.
    await release_db_before_io(db)
    try:
        token = await get_token_provider().get_access_token(
            [ske_amelding.SCOPE],
            systemuser_org=orgnr,
            external_ref=external_ref,
        )
    except MaskinportenError as err:
        logger.warning(
            "Maskinporten token failed for A-melding submit (company=%s period=%s)",
            company_id,
            pre_period,
        )
        raise AmeldingRemoteError(
            "Klarte ikke å hente tilgangstoken fra Maskinporten for a-melding."
        ) from err

    # Acquire canonical User -> Company FOR NO KEY UPDATE post-I/O, re-verifying
    # live caller auth/session/key/membership/2FA, open non-test company, and orgnr
    # BEFORE re-checking standing_elsewhere / _latest_active_meldings_id and
    # committing the in-flight submission row. The Company lock is released by
    # db.commit() strictly BEFORE both R2 upload and the Skatteetaten HTTP call.
    locked_company = await verify_amelding_post_io_access(
        db,
        company_id=company_id,
        expected_orgnr=orgnr,
        feature="Innsending av A-melding til Skatteetaten",
        require_non_test=True,
        caller_access=caller_access,
        lock=True,
        orgnr_changed_detail=(
            "Selskapets organisasjonsnummer ble endret under innsendingen av a-melding. Prøv igjen."
        ),
    )

    standing_elsewhere = (
        await db.execute(
            select(AmeldingSubmission.id, AmeldingSubmission.forsendelses_id)
            .where(
                AmeldingSubmission.company_id == company_id,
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

    now = utc_now()
    if await _has_active_inflight_submission(
        db, company_id=company_id, year=year, month=month, now=now
    ):
        raise AmeldingAlreadyClosedError(
            f"En innsending av a-melding for {year:04d}-{month:02d} pågår allerede. "
            "Vent et øyeblikk og oppdater status før du prøver igjen."
        )

    payload = await builder.build_amelding(
        db, company=locked_company, year=year, month=month, include_fnr=True, settings=cfg
    )
    if not payload.submittable:
        first_msg = next(f.message for f in payload.findings if f.blocking)
        raise AmeldingNotReadyError(first_msg)
    assert payload.virksomhet_orgnr is not None  # noqa: S101

    prior_meldings_id = await _latest_active_meldings_id(db, locked_company, year=year, month=month)
    is_replacement = prior_meldings_id is not None
    idempotency_key = str(uuid.uuid4())
    period = payload.period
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

    # Commit the in-flight submission row (with meldingsId and submitted_at set)
    # BEFORE archiving XML to R2 or calling Skatteetaten so Company FOR UPDATE is
    # never held across external I/O and any retry links erstatterMeldingsId
    # instead of sending a duplicate original (which Skatteetaten would add together).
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
        a02_xml_storage_key=None,
        created_at=now,
        created_by_user_id=user_id,
        submitted_at=now,
        submitted_by_user_id=user_id,
    )
    db.add(row)
    await db.flush()
    row_id = row.id
    await db.commit()

    async def _reset_pre_send_failure() -> None:
        if db.in_transaction() and not db.in_nested_transaction():
            await db.rollback()
        failed = await db.scalar(
            select(AmeldingSubmission)
            .where(
                AmeldingSubmission.id == row_id,
                AmeldingSubmission.company_id == company_id,
            )
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        if failed is not None:
            failed.status = AmeldingStatus.FEILET.value
            failed.submitted_at = None
            failed.a02_xml_storage_key = None
            failed.error_message = "Klarte ikke å arkivere A02 XML i dokumentlageret."
            await db.commit()

    async def _persist_xml_key(saved_key: str) -> None:
        if caller_access is not None:
            await verify_amelding_post_io_access(
                db,
                company_id=company_id,
                expected_orgnr=orgnr,
                feature="Innsending av A-melding til Skatteetaten",
                require_non_test=True,
                caller_access=caller_access,
                lock=False,
                orgnr_changed_detail=(
                    "Selskapets organisasjonsnummer ble endret under innsendingen av a-melding. "
                    "Prøv igjen."
                ),
            )
        archived_row = await db.scalar(
            select(AmeldingSubmission)
            .where(
                AmeldingSubmission.id == row_id,
                AmeldingSubmission.company_id == company_id,
            )
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        if archived_row is None:
            raise AmeldingNotFoundError("finner ikke a-meldingen")
        archived_row.a02_xml_storage_key = saved_key
        await db.commit()

    async def _persist_submit_error(err: ske_amelding.SkatteetatenAmeldingError) -> None:
        persisted = await db.scalar(
            select(AmeldingSubmission)
            .where(
                AmeldingSubmission.id == row_id,
                AmeldingSubmission.company_id == company_id,
            )
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        if persisted is not None:
            persisted.status = AmeldingStatus.FEILET.value
            persisted.error_message = clean_db_text(err.message, max_len=1000, scrub_fnr=True)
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

    async def _commit_accepted_submission(
        accepted: ske_amelding.AmeldingSubmitReceipt,
    ) -> AmeldingSubmission:
        persisted_ok = await db.scalar(
            select(AmeldingSubmission)
            .where(
                AmeldingSubmission.id == row_id,
                AmeldingSubmission.company_id == company_id,
            )
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        assert persisted_ok is not None  # noqa: S101
        persisted_ok.forsendelses_id = clean_db_text(accepted.forsendelses_id, max_len=128)
        persisted_ok.dialog_id = clean_db_text(accepted.dialog_id, max_len=128)
        persisted_ok.status = accepted.status
        persisted_ok.submitted_at = utc_now()
        persisted_ok.submitted_by_user_id = user_id
        if accepted.status == AmeldingStatus.GODKJENT.value:
            persisted_ok.confirmed_at = persisted_ok.submitted_at
        await db.commit()
        return persisted_ok

    xml_key: str | None = None
    try:
        xml_key = await storage.save(
            content=xml_str.encode("utf-8"),
            filename=f"amelding-{orgnr}-{period}.xml",
            content_type="application/xml",
        )
        await run_uninterruptible(_persist_xml_key(xml_key))
    except BaseException:
        # Catch BaseException (incl. CancelledError) across BOTH storage.save
        # and _persist_xml_key so an unsubmitted row never stays with
        # submitted_at != None (poisoning erstatterMeldingsId) and any
        # uploaded unmasked-fnr XML blob is cleaned up from storage.
        try:
            await run_uninterruptible(_reset_pre_send_failure())
        finally:
            if xml_key is not None:
                await bilag_service.cleanup_orphan_blobs(db, storage, [xml_key])
        raise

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
        await run_uninterruptible(_persist_submit_error(err))
        logger.warning(
            "Skatteetaten A-melding submit failed (company=%s period=%s status=%s code=%s)",
            company_id,
            period,
            err.status_code,
            err.code or "-",
        )
        raise AmeldingRemoteError(err.message) from err

    return await run_uninterruptible(_commit_accepted_submission(receipt))


async def poll_a03_feedback(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    amelding_id: int,
    settings: Settings | None = None,
    caller_access: AmeldingPostIoCaller | None = None,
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

    # Snapshot DB prerequisites and release the read transaction strictly BEFORE
    # external Dialogporten / Maskinporten / Skatteetaten / R2 I/O.
    company_id = company.id
    row_id = row.id
    row_period = row.period
    row_forsendelses_id = row.forsendelses_id
    row_dialog_id = row.dialog_id
    row_idempotency_key = row.idempotency_key
    external_ref = sysuser.external_ref
    await release_db_before_io(db)

    # Resolve the A03 feedback transmission ID via Dialogporten when dialog_id is
    # a canonical UUID. Skatteetaten posts A03 feedback as a separate transmission
    # on the dialog with an API attachment URL pointing at ameldingtilbakemelding.
    target_forsendelse_id = row_forsendelses_id
    if row_dialog_id and dialogporten.parse_dialog_uuid(row_dialog_id) is not None:
        try:
            dp_token = await get_token_provider().get_access_token(
                [dialogporten.SCOPE],
                systemuser_org=orgnr,
                external_ref=external_ref,
            )
            dialog = await dialogporten.get_dialog(dp_token, dialog_id=row_dialog_id, settings=cfg)
        except (MaskinportenError, dialogporten.DialogportenError) as err:
            logger.warning(
                "Dialogporten A03 lookup unavailable for company=%s (%s); trying direct poll",
                company_id,
                type(err).__name__,
            )
            dialog = None
        if dialog is not None:
            if not dialogporten.party_matches_orgnr(dialog.party, orgnr):
                logger.warning("Dialogporten A03 party mismatch for company=%s", company_id)
                raise AmeldingRemoteError(
                    "Tilbakemeldingen (A03) i Altinn tilhører et annet organisasjonsnummer."
                )
            fb_id, has_feedback = ske_amelding.extract_dialog_a03_forsendelse_id(
                dialog,
                submission_forsendelse_id=row_forsendelses_id,
                trusted_base_url=ske_amelding.tilbakemelding_base_url(cfg),
            )
            if not has_feedback:
                # Skatteetaten has not posted the A03 feedback transmission yet.
                fresh_company = await verify_amelding_post_io_access(
                    db,
                    company_id=company_id,
                    expected_orgnr=orgnr,
                    feature="Henting av tilbakemelding (A03) fra Skatteetaten",
                    require_non_test=True,
                    caller_access=caller_access,
                    lock=False,
                    orgnr_changed_detail=(
                        "Selskapets organisasjonsnummer ble endret under henting av A03. "
                        "Prøv igjen."
                    ),
                )
                return await get_submission(db, fresh_company, row_id)
            if fb_id:
                target_forsendelse_id = fb_id

    try:
        token = await get_token_provider().get_access_token(
            [ske_amelding.SCOPE],
            systemuser_org=orgnr,
            external_ref=external_ref,
        )
        feedback = await ske_amelding.fetch_a03_feedback(
            token,
            forsendelses_id=target_forsendelse_id,
            meldings_id=row_idempotency_key,
            settings=cfg,
        )
    except MaskinportenError as err:
        logger.warning("Maskinporten token failed for A03 poll (company=%s)", company_id)
        raise AmeldingRemoteError(
            "Klarte ikke å hente tilgangstoken fra Maskinporten for A03-tilbakemelding."
        ) from err
    except ske_amelding.SkatteetatenAmeldingError as err:
        logger.warning(
            "Skatteetaten A03 poll failed (company=%s status=%s code=%s)",
            company_id,
            err.status_code,
            err.code or "-",
        )
        raise AmeldingRemoteError(err.message) from err

    a03_key = await storage.save(
        content=feedback.raw_bytes,
        filename=f"amelding-a03-{orgnr}-{row_period}.json",
        content_type="application/json",
    )

    committed = False
    previous_a03_key: str | None = None
    discard_new_a03_key = False
    try:
        # Acquire canonical User -> Company FOR NO KEY UPDATE before locking
        # AmeldingSubmission, re-verifying live caller auth/2FA/open company/orgnr.
        await verify_amelding_post_io_access(
            db,
            company_id=company_id,
            expected_orgnr=orgnr,
            feature="Henting av tilbakemelding (A03) fra Skatteetaten",
            require_non_test=True,
            caller_access=caller_access,
            lock=True,
            orgnr_changed_detail=(
                "Selskapets organisasjonsnummer ble endret under henting av A03. Prøv igjen."
            ),
        )
        locked = await db.scalar(
            select(AmeldingSubmission)
            .where(
                AmeldingSubmission.id == row_id,
                AmeldingSubmission.company_id == company_id,
            )
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        if locked is None:
            raise AmeldingNotFoundError("finner ikke a-meldingen")
        if locked.status in (AmeldingStatus.ANNET_PROGRAM.value, AmeldingStatus.OPPHEVET.value):
            raise AmeldingNotReadyError(
                "a-meldingen ble ikke sendt fra Myntos og kan ikke oppdateres med A03 fra "
                "Skatteetaten"
            )
        if locked.status in (
            AmeldingStatus.GODKJENT.value,
            AmeldingStatus.AVVIST.value,
        ) and feedback.status in (
            AmeldingStatus.SENDT.value,
            AmeldingStatus.UTKAST.value,
        ):
            # Settled A03 states (GODKJENT / AVVIST) must never be downgraded
            # back to non-terminal sendt/utkast on a stale or transient poll.
            discard_new_a03_key = True
        else:
            previous_a03_key = locked.a03_storage_key
            sanitized_msgs = [
                {
                    "alvorlighetsgrad": clean_db_text(
                        str(m.get("alvorlighetsgrad", "")), max_len=64, scrub_fnr=True
                    )
                    or "info",
                    "kode": clean_db_text(str(m.get("kode", "")), max_len=150, scrub_fnr=True)
                    or "",
                    "beskrivelse": clean_db_text(
                        str(m.get("beskrivelse", "")), max_len=500, scrub_fnr=True
                    )
                    or "",
                }
                for m in feedback.messages
            ]
            locked.status = feedback.status
            locked.a03_status_code = clean_db_text(feedback.status_code, max_len=64, scrub_fnr=True)
            locked.a03_messages = sanitized_msgs
            locked.a03_storage_key = a03_key
            if feedback.payment.kontonummer:
                clean_konto = clean_db_text(feedback.payment.kontonummer, max_len=32)
                if clean_konto:
                    locked.betaling_kontonummer = clean_konto
            if feedback.payment.forskuddstrekk_kid:
                clean_tax_kid = clean_db_text(feedback.payment.forskuddstrekk_kid, max_len=64)
                if clean_tax_kid:
                    locked.forskuddstrekk_kid = clean_tax_kid
            if feedback.payment.forskuddstrekk_forfall:
                locked.forskuddstrekk_forfall = feedback.payment.forskuddstrekk_forfall
            if feedback.payment.aga_kid:
                clean_aga_kid = clean_db_text(feedback.payment.aga_kid, max_len=64)
                if clean_aga_kid:
                    locked.aga_kid = clean_aga_kid
            if feedback.payment.aga_forfall:
                locked.aga_forfall = feedback.payment.aga_forfall
            if feedback.status == AmeldingStatus.GODKJENT.value:
                locked.confirmed_at = locked.confirmed_at or utc_now()
                locked.error_message = None
            elif feedback.status == AmeldingStatus.AVVIST.value and sanitized_msgs:
                joined_err = "; ".join(m["beskrivelse"] for m in sanitized_msgs if m["beskrivelse"])
                locked.error_message = clean_db_text(joined_err, max_len=1000, scrub_fnr=True)

            if not db.in_nested_transaction():

                async def _commit_a03() -> None:
                    nonlocal committed
                    await db.commit()
                    committed = True

                await run_uninterruptible(_commit_a03())
            else:
                await db.flush()
    except BaseException:
        if not committed:
            await bilag_service.cleanup_orphan_blobs(db, storage, [a03_key])
        raise

    if discard_new_a03_key:
        await bilag_service.cleanup_orphan_blobs(db, storage, [a03_key])
        # Query by integer company_id (not company.id) because cleanup_orphan_blobs
        # rolls back non-nested sessions and expires caller-held ORM objects.
        fresh = await db.scalar(
            select(AmeldingSubmission)
            .where(
                AmeldingSubmission.id == row_id,
                AmeldingSubmission.company_id == company_id,
            )
            .execution_options(populate_existing=True)
        )
        if fresh is None:
            raise AmeldingNotFoundError("finner ikke a-meldingen")
        return fresh

    if previous_a03_key and previous_a03_key != a03_key:
        superseded_blob = previous_a03_key

        async def _delete_superseded_a03() -> None:
            try:
                await storage.delete(superseded_blob)
            except Exception:
                logger.warning(
                    "Could not delete superseded A03 blob %s", superseded_blob, exc_info=True
                )

        if committed:
            await run_uninterruptible(_delete_superseded_a03())
        else:
            pitr_ledger.schedule_post_commit(db, _delete_superseded_a03)

    return locked


async def get_submission_xml(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    amelding_id: int,
    caller_access: AmeldingPostIoCaller | None = None,
) -> tuple[bytes, str]:
    """Read archived A02 XML for a submission (restricted to human users, never keys)."""
    row = await get_submission(db, company, amelding_id)
    if not row.a02_xml_storage_key:
        raise AmeldingNotFoundError("finner ikke lagret A02 XML for denne a-meldingen")
    company_id = company.id
    storage_key = row.a02_xml_storage_key
    row_id = row.id
    row_period = row.period
    slug = filename_orgnr(company.orgnr, company_id=company_id)
    await release_db_before_io(db)
    try:
        xml_bytes = await storage.load(storage_key)
    except ObjectNotFoundError as err:
        logger.exception("Archived A02 XML missing from storage for amelding %s", row_id)
        raise AmeldingNotFoundError("finner ikke lagret A02 XML i dokumentlageret") from err
    # Re-verify live human user/session/membership/2FA and open company after R2 I/O
    # before releasing archived A02 XML carrying unmasked employee fødselsnumre.
    await verify_amelding_post_io_access(
        db,
        company_id=company_id,
        feature="Nedlasting av A02 XML",
        require_non_test=False,
        caller_access=caller_access,
        lock=False,
    )
    return xml_bytes, f"amelding-{slug}-{row_period}-id{row_id}.xml"
