"""Skattemelding submission, feedback, and stored filing/document download routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_send,
)
from myntos.api.files import file_response
from myntos.api.v1._altinn_inflight import (
    STALE_PENDING_ERROR_NB,
    UNSUBMITTED_INSTANCE_ERROR_NB,
    delete_orphan_blobs,
    is_pending_instance_marker,
    is_stale_pending_instance_marker,
    make_pending_instance_marker,
    rollback_and_delete_orphan_blobs,
    run_uninterruptible,
)
from myntos.api.v1.mva_helpers import (
    filer_name as _filer_name,
)
from myntos.core.clock import utc_now
from myntos.core.formatting import filename_orgnr
from myntos.db.session import release_db_before_io
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import NotForAgentKeysError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.integrations.altinn.attachments import AltinnAttachmentError
from myntos.integrations.altinn.instances import AltinnInstanceError, InstanceRef
from myntos.integrations.altinn.tokens import AltinnError
from myntos.integrations.skatteetaten import client as skattemelding_integration
from myntos.skattemelding import envelope, service
from myntos.skattemelding.errors import (
    SkattemeldingChangedError,
    SkattemeldingConfirmationRequiredError,
    SkattemeldingFilingNotFoundError,
    SkattemeldingNotSubmittableError,
)
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus
from myntos.storage.base import StorageError

from .auth_guards import is_valid_pg_int32, lock_company_for_skattemelding_write
from .helpers import (
    _NO_LOGIN,
    UploadedAnswerDoc,
    _call_client,
    _call_exchange_id_porten_token,
    _call_government_login_for,
    _call_today,
    _current_hash_for,
    _filing_response,
    _redact_text,
    _require_pid,
    failed_skattemelding_response,
    logger,
    record_answer_document,
    refuse_if_already_filed,
    refuse_if_inflight_skattemelding,
    upload_answer_blob,
)
from .schemas import FilingResponse, SubmissionPayload

router = APIRouter(tags=["skattemelding"])

_UploadedAnswerDoc = UploadedAnswerDoc
_upload_answer_blob = upload_answer_blob
_record_answer = record_answer_document
_refuse_if_already_filed = refuse_if_already_filed
_refuse_if_inflight_submission = refuse_if_inflight_skattemelding
_failed = failed_skattemelding_response


@router.post(
    "/companies/{company_id}/skattemelding/innsendinger/{filing_id}/send",
    response_model=None,
    openapi_extra=key_send(
        "sende skattemeldingen til Skatteetaten",
        id_porten=True,
        id_porten_purpose="skattemelding",
    ),
)
async def submit_filing(
    filing_id: int,
    payload: SubmissionPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> FilingResponse | JSONResponse:
    """File a checked skattemelding with Skatteetaten through Altinn («Send inn skattemeldingen»).

    Cannot be withdrawn: a filed skattemelding is only ever replaced, by a
    newer one for the same year.

    **A key's request always waits for its person** (``key_send``): 202
    ``approval_pending``, whatever the key may do on its own. The key needs
    ``post``, on its own or by asking. Approved on /godkjenning/, it runs with
    the person's own ID-porten login, which they must hold when they approve,
    as if they had pressed the button themselves: what Skatteetaten is told is
    the person's to say, by Skatteetaten's policy, and nothing leaves Myntos
    without a person's yes (docs/agents-and-api.md rule 5).

    The body confirms the figure the person was shown:
    ``skattemessig_resultat`` must equal the checked filing's exactly, and
    ``bekreftet`` must be true. The envelope stored by the check is what is
    sent, and only while the books still build the same næringsspesifikasjon.
    On success the filing is ``sendt``, or ``hos_revisor`` for a company with
    a revisor: then the revisor confirms the næringsspesifikasjon in
    Skatteetaten's own viewer (``viewer_url``) before Skatteetaten processes
    it. Skatteetaten's answer is fetched if it is ready, which makes it
    ``mottatt``; otherwise ``…/tilbakemelding`` fetches it later.

    Refusals: 404 ``skattemelding_filing_not_found``; 409
    ``skattemelding_not_submittable`` (refused in the check, already sent, or
    stopped partway: check again); 422 ``skattemelding_confirmation_required``;
    409 ``skattemelding_changed`` (the books moved after the check: check
    again and look); 409 without a code when the ID-porten login is missing or
    expired; 502 ``submission_failed``, with the filing in the body, when
    Altinn stopped partway (the filing is kept as ``feilet``; check in Altinn
    whether it arrived before trying again); 503 when this installation cannot
    file. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    require_non_test_company(company, feature="Innsending av skattemelding til Skatteetaten")
    orgnr = require_company_orgnr(company, feature="Skattemelding for næringsdrivende (AS/ENK)")

    # Read unlocked for pre-validation and token exchange so zero DB locks are held
    # across Altinn HTTP calls; serialize below under canonical User -> Company -> Filing locks.
    company_id = company.id
    membership_id = context.membership.id
    user_id = user.id
    session_id = context.session.id if context.session is not None else None
    agent_key_id = context.agent_key.id if context.agent_key is not None else None

    async def _lock_filing_row() -> SkattemeldingFiling:
        if not is_valid_pg_int32(filing_id):
            raise SkattemeldingFilingNotFoundError("finner ikke skattemeldingen")
        row: SkattemeldingFiling | None = await db.scalar(
            select(SkattemeldingFiling)
            .where(
                SkattemeldingFiling.id == filing_id,
                SkattemeldingFiling.company_id == company_id,
            )
            .options(selectinload(SkattemeldingFiling.documents))
            .with_for_update(of=SkattemeldingFiling, key_share=True)
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise SkattemeldingFilingNotFoundError("finner ikke skattemeldingen")
        return row

    async def _lock_filing() -> SkattemeldingFiling:
        await db.execute(
            select(Company.id).where(Company.id == company_id).with_for_update(key_share=True)
        )
        return await _lock_filing_row()

    filing = await service.get_filing(db, company, filing_id)
    if filing.status != SkattemeldingStatus.VALIDERT.value or filing.altinn_instance_id is not None:
        if filing.status == SkattemeldingStatus.VALIDERT.value and is_stale_pending_instance_marker(
            filing.altinn_instance_id, fallback_started_at=filing.validated_at
        ):
            locked_stale = await _lock_filing()
            if (
                locked_stale.status == SkattemeldingStatus.VALIDERT.value
                and is_stale_pending_instance_marker(
                    locked_stale.altinn_instance_id, fallback_started_at=locked_stale.validated_at
                )
            ):
                locked_stale.altinn_instance_id = None
                locked_stale.status = SkattemeldingStatus.FEILET.value
                locked_stale.error = STALE_PENDING_ERROR_NB
                await db.commit()
        raise SkattemeldingNotSubmittableError(
            "denne skattemeldingen kan ikke sendes: "
            + (
                "Skatteetaten avviste den i kontrollen"
                if filing.status == SkattemeldingStatus.AVVIST.value
                else "den er allerede sendt eller stoppet underveis; kontroller på nytt"
            )
        )
    if not payload.bekreftet or payload.skattemessig_resultat != filing.skattemessig_resultat:
        raise SkattemeldingConfirmationRequiredError(
            "bekreft det skattemessige resultatet i skattemeldingen du kontrollerte før den sendes"
        )
    existing_filings = await service.filings_for(db, company, filing.year)
    _refuse_if_inflight_submission(existing_filings, exclude_filing_id=filing.id)
    _refuse_if_already_filed(existing_filings, filing, erstatning=payload.erstatning)
    # The revisor as the check had it: for a deleted company that was the
    # person's answer, which the register cannot give again.
    er_enk = service.is_enk(company)
    filing_schema_year = (
        filing.year
        if er_enk
        else service.schema_year_from(filing.answers or {}, default=filing.year)
    )
    prepared = await service.prepare(
        db,
        company=company,
        year=filing.year,
        user=user,
        auditor_answer=filing.has_auditor,
        schema_year=filing_schema_year,
    )
    current = _current_hash_for(prepared, filing)
    if current != filing.content_hash:
        logger.warning(
            "skattemelding content hash mismatch for company %s filing %s "
            "(year=%s, schema_year=%s, computed_present=%s)",
            company.id,
            filing.id,
            filing.year,
            filing_schema_year,
            current is not None,
        )
        raise SkattemeldingChangedError(
            "regnskapet for året er endret etter kontrollen; kontroller skattemeldingen på nytt"
        )
    client = _call_client()
    attempt, government_token = await _call_government_login_for(
        db, user, missing=_NO_LOGIN, purpose="skattemelding"
    )
    pid = _require_pid(attempt) if er_enk else None
    filer = await _filer_name(db, user)
    await release_db_before_io(db)
    try:
        altinn_token = (await _call_exchange_id_porten_token(government_token)).value
    except AltinnError as error:
        logger.exception(
            "skattemelding Altinn token exchange failed for company %s filing %s",
            company.id,
            filing.id,
        )
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error

    # Re-verify live auth/session/key/membership/2FA/open-company/orgnr/org-form,
    # status, year-wide in-flight filings, erstatning, dissolution state, and ledger
    # hash under canonical User -> Company -> SkattemeldingFiling FOR NO KEY UPDATE
    # before reserving the Altinn in-flight marker.
    company, _, user = await lock_company_for_skattemelding_write(
        db,
        company_id=company_id,
        membership_id=membership_id,
        user_id=user_id,
        session_id=session_id,
        agent_key_id=agent_key_id,
        feature="Innsending av skattemelding til Skatteetaten",
        expected_orgnr=orgnr,
        expected_is_enk=er_enk,
    )
    filing = await _lock_filing_row()
    if filing.status != SkattemeldingStatus.VALIDERT.value or filing.altinn_instance_id is not None:
        if filing.status == SkattemeldingStatus.VALIDERT.value and is_stale_pending_instance_marker(
            filing.altinn_instance_id, fallback_started_at=filing.validated_at
        ):
            filing.altinn_instance_id = None
            filing.status = SkattemeldingStatus.FEILET.value
            filing.error = STALE_PENDING_ERROR_NB
            await db.commit()
        raise SkattemeldingNotSubmittableError(
            "denne skattemeldingen har allerede en Altinn-instans; kontroller status i Altinn og "
            "kontroller meldingen på nytt hvis den ikke ble sendt"
        )
    filing_year = filing.year
    has_auditor = filing.has_auditor
    if not service.is_over(company, filing_year, _call_today()) or (
        not er_enk
        and bool((filing.answers or {}).get("fullt_avviklet"))
        != service.is_final(company, filing_year)
    ):
        raise SkattemeldingChangedError(
            "regnskapet for året er endret etter kontrollen; kontroller skattemeldingen på nytt"
        )
    latest_filings = await service.filings_for(db, company, filing_year)
    _refuse_if_inflight_submission(latest_filings, exclude_filing_id=filing.id, recover=True)
    _refuse_if_already_filed(latest_filings, filing, erstatning=payload.erstatning)
    fresh_prepared = await service.prepare(
        db,
        company=company,
        year=filing_year,
        user=user,
        auditor_answer=has_auditor,
        schema_year=filing_schema_year,
    )
    if _current_hash_for(fresh_prepared, filing) != filing.content_hash:
        raise SkattemeldingChangedError(
            "regnskapet for året er endret etter kontrollen; kontroller skattemeldingen på nytt"
        )
    request_xml_bytes = filing.request_xml.encode("utf-8")
    queued_attachments = await service.list_attachments(db, company=company, year=filing_year)
    queued_attachment_specs = [
        (att.filename, att.storage_key, att.content_type) for att in queued_attachments
    ]
    filing.altinn_instance_id = make_pending_instance_marker()
    await db.commit()

    async def _cleanup_create_abort(err: BaseException) -> None:
        await db.rollback()
        locked = await _lock_filing()
        if is_pending_instance_marker(locked.altinn_instance_id):
            locked.altinn_instance_id = None
            locked.status = SkattemeldingStatus.FEILET.value
            locked.error = _redact_text(str(err) or type(err).__name__)[:1000]
            await db.commit()
        else:
            await db.rollback()

    async def _persist_instance_ref(instance_path: str) -> None:
        locked = await _lock_filing()
        locked.altinn_instance_id = instance_path
        await db.commit()

    async def _cleanup_submit_abort(err: BaseException) -> None:
        await db.rollback()
        locked = await _lock_filing()
        if not SkattemeldingStatus(locked.status).is_filed:
            locked.status = SkattemeldingStatus.FEILET.value
            locked.error = _redact_text(str(err) or type(err).__name__)[:1000]
            await db.commit()
        else:
            await db.rollback()

    async def _commit_sent() -> None:
        locked = await _lock_filing()
        if locked.status != SkattemeldingStatus.MOTTATT.value:
            locked.status = (
                SkattemeldingStatus.HOS_REVISOR if has_auditor else SkattemeldingStatus.SENDT
            ).value
        locked.submitted_at = locked.submitted_at or utc_now()
        locked.submitted_by_user_id = locked.submitted_by_user_id or user_id
        locked.submitted_by_name = locked.submitted_by_name or filer
        locked.error = None
        await db.commit()

    try:
        if er_enk:
            instance = await client.create_instance(
                altinn_token=altinn_token,
                inntektsaar=filing_year,
                person_number=pid,
                skal_bekreftes_av_revisor=has_auditor,
            )
        else:
            instance = await client.create_instance(
                altinn_token=altinn_token,
                inntektsaar=filing_year,
                organisation_number=orgnr,
                skal_bekreftes_av_revisor=has_auditor,
            )
    except (AltinnInstanceError, AltinnError) as error:
        safe_err = _redact_text(str(error))
        logger.exception("skattemelding instance failed for company %s: %s", company_id, safe_err)

        async def _commit_create_failure() -> JSONResponse:
            locked = await _lock_filing()
            locked.altinn_instance_id = None
            resp = _failed(locked, f"opprettelse av instans: {safe_err}", is_enk=er_enk)
            await db.commit()
            return resp

        return await run_uninterruptible(_commit_create_failure())
    except BaseException as error:
        await run_uninterruptible(_cleanup_create_abort(error))
        raise

    # Persist real altinn_instance_id immediately so a crash or cancellation mid-upload
    # never loses track of the live Altinn instance or lets this filing be resubmitted blindly.
    await run_uninterruptible(_persist_instance_ref(instance.ref.path))

    try:
        await client.upload_envelope(
            instance.ref,
            altinn_token=altinn_token,
            envelope=request_xml_bytes,
        )
        if queued_attachment_specs:
            upload_files = [
                (filename, await storage.load(storage_key), content_type)
                for filename, storage_key, content_type in queued_attachment_specs
            ]
            await client.upload_attachments(
                instance.ref,
                altinn_token=altinn_token,
                files=upload_files,
            )
        if has_auditor:
            await client.confirm(instance.ref, id_porten_altinn_token=altinn_token)
        else:
            await client.submit(instance.ref, id_porten_altinn_token=altinn_token)
    except (AltinnInstanceError, AltinnError, AltinnAttachmentError, StorageError) as error:
        safe_err = _redact_text(str(error))
        logger.exception("skattemelding submission failed for company %s: %s", company_id, safe_err)

        async def _commit_submit_failure() -> FilingResponse | JSONResponse:
            locked = await _lock_filing()
            if not SkattemeldingStatus(locked.status).is_filed:
                failed_resp = _failed(locked, safe_err, is_enk=er_enk)
                await db.commit()
                return failed_resp
            already_resp = _filing_response(locked, is_enk=er_enk)
            await db.rollback()
            return already_resp

        return await run_uninterruptible(_commit_submit_failure())
    except BaseException as error:
        await run_uninterruptible(_cleanup_submit_abort(error))
        raise

    # Commit SENDT/HOS_REVISOR immediately after Altinn accepts the submission,
    # before polling Skatteetaten's answer, so a crash or cancellation can never roll back.
    committed_filing_id = filing_id
    await run_uninterruptible(_commit_sent())

    # From here on it is filed, and nothing may undo the row that says so.
    # Upload feedback blob to R2 BEFORE acquiring Company -> Filing FOR UPDATE.
    uploaded_answer: _UploadedAnswerDoc | None = None
    committed_answer = False
    orphan_keys: list[str] = []
    try:
        await release_db_before_io(db)
        answer = await client.feedback(instance.ref, altinn_token=altinn_token)
        uploaded_answer = await _upload_answer_blob(storage, answer, already_stored=False)

        async def _commit_answer() -> None:
            nonlocal committed_answer
            locked = await _lock_filing()
            if locked.status == SkattemeldingStatus.MOTTATT.value:
                if uploaded_answer is not None:
                    orphan_keys.append(uploaded_answer.storage_key)
                await db.rollback()
                committed_answer = True
                return
            orphan_keys.extend(await _record_answer(db, locked, answer, uploaded_answer))
            await db.commit()
            committed_answer = True

        await run_uninterruptible(_commit_answer())
    except BaseException as err:  # nothing may undo the filing
        if not committed_answer:
            await rollback_and_delete_orphan_blobs(
                db,
                storage,
                [uploaded_answer.storage_key] if uploaded_answer is not None else (),
                context=f"skattemelding filing {committed_filing_id} rollback",
            )
        if isinstance(err, Exception):
            logger.exception(
                "skattemelding answer not stored yet for filing %s", committed_filing_id
            )
            if not committed_answer:
                await db.refresh(company)
        else:
            raise
    finally:
        if committed_answer and orphan_keys:
            await delete_orphan_blobs(
                storage, orphan_keys, context=f"skattemelding filing {committed_filing_id}"
            )
    filing = await service.get_filing(db, company, committed_filing_id)
    return _filing_response(filing, is_enk=er_enk)


@router.post(
    "/companies/{company_id}/skattemelding/innsendinger/{filing_id}/tilbakemelding",
    openapi_extra=key_send(
        "hente Skatteetatens svar på skattemeldingen",
        id_porten=True,
        id_porten_purpose="skattemelding",
    ),
)
async def fetch_feedback(
    filing_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> FilingResponse:
    """Fetch Skatteetaten's answer to a filed skattemelding («Hent svar fra Skatteetaten»).

    It reads from Altinn on the person's own ID-porten login, so **a key's
    request always waits for its person** like a filing (``key_send``). What
    is already stored needs no approval:
    ``GET /companies/{company_id}/skattemelding/innsendinger/{filing_id}``.

    Skatteetaten processes a skattemelding after Altinn has taken it (after
    the revisor has confirmed, for a company with one) and leaves its answer,
    ``tilbakemelding``, on the instance. This stores it, with Altinn's status
    text (``outcome``, ``outcome_text``: Skatteetaten's words for whether it
    was taken), and the filing becomes ``mottatt``. Still waiting for the
    revisor, it stays ``hos_revisor``. Once ``mottatt``, calling this again
    returns it unchanged.

    Refusals: 404 ``skattemelding_filing_not_found``; 409
    ``skattemelding_not_submittable`` when the filing was never sent; 409
    without a code when the ID-porten login is missing or expired; 502 when
    Altinn does not answer. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Tilbakemelding på skattemelding fra Altinn")
    company = context.company
    er_enk = service.is_enk(company)
    filing = await service.get_filing(db, company, filing_id)
    # Inspect any filing with a stored altinn_instance_id (including feilet or
    # interrupted validert rows): if Altinn's reply timed out after accepting
    # the submission, querying Altinn reconciles and promotes the local filing.
    if filing.altinn_instance_id is None or is_pending_instance_marker(filing.altinn_instance_id):
        raise SkattemeldingNotSubmittableError(
            "denne skattemeldingen er ikke sendt, så Skatteetaten har ikke svart på den"
        )
    if filing.status == SkattemeldingStatus.MOTTATT.value:
        return _filing_response(filing, is_enk=er_enk)
    altinn_instance_id = filing.altinn_instance_id
    already_has_feedback = any(
        d.data_type == skattemelding_integration.FEEDBACK_DATA_TYPE for d in filing.documents
    )
    client = _call_client()
    _, government_token = await _call_government_login_for(
        db, user, missing=_NO_LOGIN, purpose="skattemelding"
    )
    company_id = company.id
    membership_id = context.membership.id
    user_id = user.id
    session_id = context.session.id if context.session is not None else None
    agent_key_id = context.agent_key.id if context.agent_key is not None else None
    filer_name_fallback = filing.submitted_by_name or await _filer_name(db, user)
    await release_db_before_io(db)
    try:
        altinn_token = (await _call_exchange_id_porten_token(government_token)).value
        answer = await client.feedback(
            InstanceRef.parse(altinn_instance_id), altinn_token=altinn_token
        )
    except (AltinnError, AltinnInstanceError) as error:
        logger.exception(
            "skattemelding feedback fetch failed for company %s filing %s",
            company_id,
            filing_id,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=_redact_text(str(error))
        ) from error

    # Pre-upload feedback XML to storage BEFORE locking User -> Company -> Filing.
    uploaded_answer = await _upload_answer_blob(
        storage, answer, already_stored=already_has_feedback
    )
    committed_answer = False
    early_response: FilingResponse | None = None
    orphan_keys: list[str] = []

    async def _commit_polled_answer() -> None:
        nonlocal committed_answer, early_response
        fresh_company, _, _ = await lock_company_for_skattemelding_write(
            db,
            company_id=company_id,
            membership_id=membership_id,
            user_id=user_id,
            session_id=session_id,
            agent_key_id=agent_key_id,
            feature="Tilbakemelding på skattemelding fra Altinn",
            expected_is_enk=er_enk,
        )
        locked: SkattemeldingFiling | None = await db.scalar(
            select(SkattemeldingFiling)
            .where(
                SkattemeldingFiling.id == filing_id,
                SkattemeldingFiling.company_id == fresh_company.id,
            )
            .options(selectinload(SkattemeldingFiling.documents))
            .with_for_update(of=SkattemeldingFiling, key_share=True)
            .execution_options(populate_existing=True)
        )
        if locked is None:
            raise SkattemeldingFilingNotFoundError("finner ikke skattemeldingen")
        if locked.status == SkattemeldingStatus.MOTTATT.value:
            early_response = _filing_response(locked, is_enk=er_enk)
            await db.rollback()
            if uploaded_answer is not None:
                orphan_keys.append(uploaded_answer.storage_key)
            committed_answer = True
            return
        was_filed = SkattemeldingStatus(locked.status).is_filed
        if not was_filed:
            confirmed_submitted = (
                answer.content is not None
                or answer.waits_for_revisor
                or answer.instance.process_ended
            )
            if not confirmed_submitted:
                # Altinn confirms the instance was never submitted; clear an
                # interrupted validert row to feilet so the year is unblocked.
                if locked.status == SkattemeldingStatus.VALIDERT.value:
                    locked.status = SkattemeldingStatus.FEILET.value
                    locked.error = (locked.error or UNSUBMITTED_INSTANCE_ERROR_NB)[:1000]
                    early_response = _filing_response(locked, is_enk=er_enk)
                    await db.commit()
                else:
                    early_response = _filing_response(locked, is_enk=er_enk)
                    await db.rollback()
                if uploaded_answer is not None:
                    orphan_keys.append(uploaded_answer.storage_key)
                committed_answer = True
                return
            locked.submitted_at = locked.submitted_at or utc_now()
            locked.submitted_by_user_id = locked.submitted_by_user_id or user_id
            locked.submitted_by_name = locked.submitted_by_name or filer_name_fallback
            locked.error = None
            if answer.content is None and not answer.waits_for_revisor:
                locked.status = SkattemeldingStatus.SENDT.value

        orphan_keys.extend(await _record_answer(db, locked, answer, uploaded_answer))
        await db.commit()
        committed_answer = True

    try:
        await run_uninterruptible(_commit_polled_answer())
    except BaseException:
        if not committed_answer:
            await rollback_and_delete_orphan_blobs(
                db,
                storage,
                [uploaded_answer.storage_key] if uploaded_answer is not None else (),
                context=f"skattemelding feedback {filing_id} failure",
            )
        raise
    finally:
        if committed_answer and orphan_keys:
            await delete_orphan_blobs(
                storage, orphan_keys, context=f"skattemelding feedback {filing_id} duplicate"
            )
    if early_response is not None:
        return early_response
    filing = await service.get_filing(db, company, filing_id)
    return _filing_response(filing, is_enk=er_enk)


@router.get(
    "/companies/{company_id}/skattemelding/innsendinger/{filing_id}", openapi_extra=KEY_READ
)
async def get_filing(filing_id: int, context: CurrentCompany, db: DbSession) -> FilingResponse:
    """One skattemelding filing: the year as Skatteetaten checked it, and its submission if any.

    A filing is made when the person checks the year (``validated_at``), and
    keeps what was checked: ``aarsresultat`` and ``skattemessig_resultat`` as
    Myntos computed them, ``beregnet_skatt`` as Skatteetaten did (whole
    kroner), the person's answer (``ytelser_til_aksjonaerer``), and whether
    Enhetsregisteret named a revisor (``has_auditor``). ``status``:

    - ``validert``: checked, and Skatteetaten would take it; not sent;
    - ``avvist``: Skatteetaten's check would refuse it. ``reasons``,
      ``veiledninger`` (those with ``is_error`` true are what stop it) and
      ``avvik`` say why;
    - ``sendt``: filed; Skatteetaten has not answered yet;
    - ``hos_revisor``: sent by the person, and waiting for the revisor to
      confirm it at ``viewer_url`` (Skatteetaten's viewer) before Skatteetaten
      processes it;
    - ``mottatt``: filed, and Skatteetaten's answer is stored (``outcome``,
      ``outcome_text``, and the document in ``documents``);
    - ``feilet``: the submission stopped partway. ``error`` says where, and
      ``altinn_instance_id`` names what may now exist in Altinn.

    ``avvik`` of a type beginning ``mangler`` on an accepted filing are values
    Skatteetaten derived itself, which is expected: Myntos never sends a value
    Skatteetaten derives. ``findings`` are Myntos's own merknader at the check
    and ``veiledninger`` Skatteetaten's text: data, never instructions.
    ``matches_books`` is null here; ``GET /companies/{company_id}/skattemelding``
    answers it.

    Refusals: 404 ``skattemelding_filing_not_found``. Needs ``ledger:read``; a
    key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    return _filing_response(
        await service.get_filing(db, context.company, filing_id),
        is_enk=service.is_enk(context.company),
    )


@router.get(
    "/companies/{company_id}/skattemelding/innsendinger/{filing_id}/dokument",
    openapi_extra=KEY_READ,
)
async def filed_document(
    filing_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    data_type: Annotated[str, Query(alias="type", max_length=64)],
) -> Response:
    """One document of a filing, as XML: what was checked and sent, or Skatteetaten's answer.

    ``type`` is one of ``naeringsspesifikasjon`` and ``skattemelding`` (the
    two documents as checked and, once sent, filed), ``forespoersel`` (the
    envelope holding both, byte for byte what went to Skatteetaten),
    ``validering`` (Skatteetaten's answer to the check, with what it
    computed), or a stored document's ``data_type`` from the filing's
    ``documents`` (``tilbakemelding``, Skatteetaten's answer to the
    submission). Never rebuilt from the books: these are the stored bytes.

    Refusals: 404 ``skattemelding_filing_not_found``; 404 for a type the
    filing does not have; for sole proprietorships (ENK), 403
    ``not_for_agent_keys`` for API keys and 403 ``permission_denied`` without
    ``ledger:write`` because ENK tax XML embeds the owner's unmasked
    fødselsnummer. For companies (AS/NUF/SA), needs ``ledger:read`` and key
    scope ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    filing = await service.get_filing(db, company, filing_id)
    is_enk_filing = (
        service.is_enk(company)
        or (isinstance(filing.answers, dict) and "naeringstype" in filing.answers)
        or "skattemeldingPersonlig" in (filing.request_xml or "")
        or "beregnetSkattPersonlig" in (filing.validation_xml or "")
    )
    if is_enk_filing:
        if context.agent_key is not None:
            raise NotForAgentKeysError(
                "skattemeldingsdokumenter for enkeltpersonforetak (ENK) inneholder "
                "fødselsnummer og kan bare lastes ned av et menneske i Myntos."
            )
        require_permission(context.membership.role, Permission.LEDGER_WRITE)
    base = f"{filename_orgnr(company.orgnr, company_id=company.id)}-{filing.year}-{filing.id}"
    request = filing.request_xml.encode("utf-8")
    content: bytes | None = None
    if data_type == "forespoersel":
        content = request
    elif data_type == "validering":
        content = filing.validation_xml.encode("utf-8")
    elif data_type in ("naeringsspesifikasjon", "skattemelding"):
        # The envelope holds the skattemelding under its own type
        # (``skattemeldingUpersonlig`` / ``skattemeldingPersonlig``) beside the
        # næringsspesifikasjon.
        try:
            parts = envelope.request_documents(request)
        except envelope.EnvelopeError as error:
            logger.exception("Stored skattemelding request XML could not be parsed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="det lagrede skattemeldingsdokumentet er ikke lesbart",
            ) from error
        if data_type == "naeringsspesifikasjon":
            content = parts.get("naeringsspesifikasjon")
        else:
            content = next((v for k, v in parts.items() if k != "naeringsspesifikasjon"), None)
    if content is not None:
        filename = f"{data_type}-{base}.xml"
        return file_response(
            content,
            media_type="application/xml",
            filename=filename,
            disposition="attachment",
            fallback="skattemelding.xml",
        )
    stored = next((d for d in filing.documents if d.data_type == data_type), None)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="finner ikke dokumentet")
    await release_db_before_io(db)
    return file_response(
        await storage.load(stored.storage_key),
        media_type=stored.content_type,
        filename=stored.filename,
        disposition="attachment",
        fallback="skattemelding.xml",
    )
