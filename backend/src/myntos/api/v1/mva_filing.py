"""MVA-melding validation, submission, and feedback routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import JSONResponse

from myntos import __version__
from myntos.api.deps import (
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_send,
)
from myntos.api.v1._altinn_inflight import (
    STALE_PENDING_ERROR_NB,
    delete_orphan_blobs,
    is_pending_instance_marker,
    is_stale_pending_instance_marker,
    make_pending_instance_marker,
    rollback_and_delete_orphan_blobs,
    run_uninterruptible,
)
from myntos.core.clock import utc_now
from myntos.db.session import release_db_before_io
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.models import User
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import PostingError
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.mva import melding as melding_module
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import service
from myntos.domain.mva import settlement as settlement_module
from myntos.domain.mva.errors import (
    ConfirmationRequiredError,
    FilingNotSubmittableError,
    MeldingChangedError,
)
from myntos.domain.mva.melding import Melding
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import Termin
from myntos.integrations.altinn.instances import AltinnInstanceError, InstanceRef
from myntos.integrations.altinn.tokens import AltinnError
from myntos.integrations.skatteetaten import mva as mva_integration

from .mva_feedback import (
    failed_mva_response,
    persist_polled_feedback,
    record_feedback_documents,
    refuse_if_inflight_mva_submission,
    upload_feedback_blobs,
)
from .mva_helpers import (
    _NO_LOGIN,
    _call_client,
    _call_exchange_id_porten_token,
    _call_government_login_for,
    _filer_name,
    _filing_response,
    _refuse_if_filed_elsewhere,
    _refuse_if_nothing_new,
    _require_fileable,
    lock_company_and_mva_filing,
    logger,
    resolve_locked_mva_target,
    resolve_settlement_target,
)
from .mva_schemas import (
    DirectSubmissionPayload,
    FilingResponse,
    SubmissionPayload,
    ValidationPayload,
)

router = APIRouter()


async def _validate_and_record(
    db: DbSession,
    *,
    company: Company,
    user: User,
    melding: Melding,
    merknad: str | None,
    client: mva_integration.MvaMeldingClient,
    government_token: str,
) -> tuple[MvaFiling, melding_module.Valideringsresultat]:
    """Serialize ``melding``, validate at Skatteetaten, and persist the ``MvaFiling`` row."""
    reference = str(uuid.uuid4())
    xml = melding_module.melding_xml(
        melding, reference=reference, system_version=__version__, merknad=merknad
    )
    await release_db_before_io(db)
    try:
        answer = await client.validate(xml, id_porten_token=government_token)
    except mva_integration.MvaError as error:
        # At ERROR, as every failure on the way to Skatteetaten in this file:
        # it is what puts it on the operator's page and in their mail
        # (docs/operator.md). On 2026-11-02 a melding stopped at Altinn with a
        # 500 logged as a warning, and the operator heard of it from the person.
        logger.exception(
            "MVA validation failed for company %s (%s)", company.id, type(error).__name__
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Skatteetatens kontroll av mva-meldingen svarte ikke. Prøv igjen om litt.",
        ) from error

    result = melding_module.parse_validation(answer.content)
    filing = await service.record_validation(
        db,
        company=company,
        melding=melding,
        reference=reference,
        xml=xml,
        validation_xml=answer.content,
        result=result,
        merknad=merknad,
        user_id=user.id,
    )
    return filing, result


_failed = failed_mva_response
_refuse_if_inflight_submission = refuse_if_inflight_mva_submission


@router.post(
    "/companies/{company_id}/mva/termin/kontroll",
    openapi_extra=key_send(
        "sende mva-meldingen til kontroll hos Skatteetaten",
        id_porten=True,
        id_porten_purpose="mva",
    ),
)
async def validate_period(
    payload: ValidationPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FilingResponse:
    """Have Skatteetaten check a period's melding («Kontroller hos Skatteetaten»). Files nothing.

    **A key's request always waits for its person** (``key_send``): 202
    ``approval_pending``, whatever the key may do on its own. The key needs
    ``post``, on its own or by asking. Approved on /godkjenning/, it runs with
    the person's own ID-porten login, which they must hold when they approve,
    as if they had pressed the button themselves: what Skatteetaten is told is
    the person's to say, by Skatteetaten's policy, and nothing leaves Myntos
    without a person's yes (docs/agents-and-api.md rule 5).

    It builds the melding as the books have it now, sends it to Skatteetaten's
    validation with ``merknad`` (optional free text, which the check asks for
    when a figure needs explaining), and stores the exact XML with the answer
    as a new filing. The filing is ``validert`` when it may be sent (verdict
    ``ingen avvik``, or ``avvikende skattemelding``: may be sent, may be
    followed up) and ``avvist`` when Skatteetaten would refuse it, with
    ``findings`` saying why; then the books are corrected and the period
    checked again. A submission later sends exactly these bytes.

    ``naering`` picks the melding for a company that files two
    (``alminnelig`` or ``primaernaering``); the main one when left out.

    Refusals: 409 ``not_vat_registered``; 409 ``period_not_over``; 409
    ``filed_elsewhere`` (the term is recorded as filed from another program:
    take that back first if a new melding from Myntos is really meant); 409
    ``nothing_new_to_file`` (the term is filed and the books still say exactly
    what was filed: a correction is checked and sent the same way, once the
    books for the term have changed); 422
    ``melding_not_buildable`` (a VAT code the melding cannot carry); 422
    ``invalid_period``; 422 ``unknown_naering``; 409 without a code when the person has no valid
    ID-porten login (log in again on the page); 502 when Skatteetaten does not
    answer (try again later); 503 when this installation cannot file. Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    setup = await naering_module.load(db, company)
    chosen = await service.effective_naering_for_year(
        db, company, setup.get(payload.naering), setup, payload.aar
    )
    period_ = chosen.termin(payload.aar, payload.termin)
    _require_fileable(company, period_, category=chosen.category)
    filings = await service.filings_for(db, company, period_, chosen, setup)
    _refuse_if_filed_elsewhere(filings, period_)
    melding = await service.build_melding(db, company, period_, chosen, setup)
    _refuse_if_nothing_new(filings, period_, service.content_hash(melding))
    client = _call_client()

    merknad = (payload.merknad or "").strip() or None
    _, government_token = await _call_government_login_for(
        db, user, missing=_NO_LOGIN, purpose="mva"
    )
    filing, _ = await _validate_and_record(
        db,
        company=company,
        user=user,
        melding=melding,
        merknad=merknad,
        client=client,
        government_token=government_token,
    )
    return _filing_response(filing)


async def _submit_validated_filing(
    db: DbSession,
    storage: Storage,
    *,
    company: Company,
    user: User,
    filing: MvaFiling,
    current: Melding,
    termin: Termin,
    chosen: naering_module.Naering,
    setup: naering_module.Naeringer,
    orgnr: str,
    client: mva_integration.MvaMeldingClient,
    government_token: str,
) -> FilingResponse | JSONResponse:
    """Deliver a validated ``MvaFiling`` through Altinn 3, settle VAT, and fetch feedback."""
    filer = await _filer_name(db, user)
    filing_id = filing.id
    user_id = user.id
    await release_db_before_io(db)
    try:
        altinn_token = (await _call_exchange_id_porten_token(government_token)).value
    except AltinnError as error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error

    # Serialize concurrent submissions (one-step or two-tab) under canonical
    # Company -> MvaFiling FOR UPDATE, re-verify refreshed company/næring state
    # post-I/O, reserve a timestamped in-flight marker, and commit so zero DB
    # locks are held across Altinn HTTP calls.
    filing = await lock_company_and_mva_filing(db, company, filing_id)
    if filing.status != FilingStatus.VALIDERT.value or filing.altinn_instance_id is not None:
        if filing.status == FilingStatus.VALIDERT.value and is_stale_pending_instance_marker(
            filing.altinn_instance_id, fallback_started_at=filing.validated_at
        ):
            filing.altinn_instance_id = None
            filing.status = FilingStatus.FEILET.value
            filing.error = STALE_PENDING_ERROR_NB
            await db.commit()
        raise FilingNotSubmittableError(
            "denne meldingen har allerede en Altinn-instans; kontroller status i Altinn og "
            "kontroller meldingen på nytt hvis den ikke ble sendt"
        )
    setup, chosen, orgnr = await resolve_locked_mva_target(db, company, filing, termin)
    latest_filings = await service.filings_for(db, company, termin, chosen, setup)
    _refuse_if_filed_elsewhere(latest_filings, termin)
    _refuse_if_inflight_submission(latest_filings, exclude_filing_id=filing.id, recover=True)
    _refuse_if_nothing_new(latest_filings, termin, filing.content_hash)
    fresh_melding = await service.build_melding(db, company, termin, chosen, setup)
    if service.content_hash(fresh_melding) != filing.content_hash:
        raise MeldingChangedError(
            "regnskapet for terminen er endret etter kontrollen; kontroller meldingen på nytt"
        )
    melding_bytes = filing.melding_xml.encode("utf-8")
    envelope = melding_module.envelope_xml(fresh_melding, created_by=filer, created_at=utc_now())
    filing.altinn_instance_id = make_pending_instance_marker()
    await db.commit()

    async def _cleanup_create_abort(err: BaseException) -> None:
        await db.rollback()
        await db.refresh(company)
        locked = await lock_company_and_mva_filing(db, company, filing_id)
        if is_pending_instance_marker(locked.altinn_instance_id):
            locked.altinn_instance_id = None
            locked.status = FilingStatus.FEILET.value
            locked.error = (str(err) or type(err).__name__)[:1000]
            await db.commit()
        else:
            await db.rollback()

    async def _persist_instance_ref(instance_path: str) -> None:
        locked = await lock_company_and_mva_filing(db, company, filing_id)
        locked.altinn_instance_id = instance_path
        await db.commit()

    async def _cleanup_submit_abort(err: BaseException) -> None:
        await db.rollback()
        await db.refresh(company)
        locked = await lock_company_and_mva_filing(db, company, filing_id)
        if not FilingStatus(locked.status).is_filed:
            locked.status = FilingStatus.FEILET.value
            locked.error = (str(err) or type(err).__name__)[:1000]
            await db.commit()
        else:
            await db.rollback()

    async def _commit_sent() -> None:
        locked = await lock_company_and_mva_filing(db, company, filing_id)
        if locked.status != FilingStatus.MOTTATT.value:
            locked.status = FilingStatus.SENDT.value
        locked.submitted_at = locked.submitted_at or utc_now()
        locked.submitted_by_user_id = locked.submitted_by_user_id or user_id
        locked.submitted_by_name = locked.submitted_by_name or filer
        locked.error = None
        await db.commit()

    try:
        instance = await client.create_instance(
            altinn_token=altinn_token, organisation_number=orgnr
        )
    except AltinnInstanceError as error:
        logger.exception(
            "MVA instance creation failed for company %s: %s", company.id, type(error).__name__
        )
        filing = await lock_company_and_mva_filing(db, company, filing_id)
        filing.altinn_instance_id = None
        response = _failed(filing, f"opprettelse av instans: {error}")
        await db.commit()
        return response
    except BaseException as error:
        await run_uninterruptible(_cleanup_create_abort(error))
        raise

    # Persist real altinn_instance_id immediately so an abort never loses it.
    await run_uninterruptible(_persist_instance_ref(instance.ref.path))

    try:
        await client.upload_melding(
            instance,
            altinn_token=altinn_token,
            metadata=envelope,
            melding=melding_bytes,
        )
        await client.submit(instance.ref, id_porten_altinn_token=altinn_token)
    except AltinnInstanceError as error:
        logger.exception(
            "MVA submission failed for company %s (%s)", company.id, type(error).__name__
        )
        filing = await lock_company_and_mva_filing(db, company, filing_id)
        if not FilingStatus(filing.status).is_filed:
            response = _failed(filing, str(error))
            await db.commit()
            return response
        resp = _filing_response(filing)
        await db.rollback()
        return resp
    except BaseException as error:
        await run_uninterruptible(_cleanup_submit_abort(error))
        raise

    # Commit SENDT immediately after Altinn accepts the submission so a crash
    # or cancellation can never roll back the filed state.
    await run_uninterruptible(_commit_sent())

    try:
        filing = await lock_company_and_mva_filing(db, company, filing_id)
        if filing.settlement_transaction_pk is None:
            settlement_setup, settlement_chosen = await resolve_settlement_target(
                db, company, filing, termin
            )
            settlement = await service.post_settlement(
                db,
                company=company,
                termin=termin,
                created_by_user_id=user_id,
                naering=settlement_chosen,
                setup=settlement_setup,
            )
            if settlement is not None:
                filing.settlement_transaction_pk = settlement.id
            await db.commit()
        else:
            await db.rollback()
            await db.refresh(company)
    except (LedgerError, PostingError) as error:
        await db.rollback()
        await db.refresh(company)
        filing = await lock_company_and_mva_filing(db, company, filing_id)
        logger.exception(
            "MVA settlement failed for filing %s (%s)", filing_id, type(error).__name__
        )
        if filing.settlement_transaction_pk is None:
            filing.error = (
                f"Meldingen er sendt og godkjent av Altinn, men oppgjøret mot 2740 ble ikke ført: "
                f"{error}"
            )[:1000]
            await db.commit()
        else:
            await db.rollback()
            await db.refresh(company)

    # The payment information is produced while the submission completes, so
    # it is usually there already. Upload feedback blobs BEFORE locking Company.
    uploaded_feedback = []
    committed_feedback = False
    orphan_keys: list[str] = []
    try:
        await release_db_before_io(db)
        feedback = await client.feedback(instance.ref, altinn_token=altinn_token)
        uploaded_feedback = await upload_feedback_blobs(storage, feedback, skip_types=set())

        async def _commit_feedback() -> None:
            nonlocal committed_feedback
            locked = await lock_company_and_mva_filing(db, company, filing_id)
            orphan_keys.extend(
                await record_feedback_documents(db, locked, feedback, uploaded_feedback)
            )
            await db.commit()
            committed_feedback = True

        await run_uninterruptible(_commit_feedback())
    except BaseException as err:  # see above: nothing may undo the filing
        if not committed_feedback:
            await rollback_and_delete_orphan_blobs(
                db,
                storage,
                [doc.storage_key for doc in uploaded_feedback],
                context=f"mva filing {filing_id} rollback",
            )
        if isinstance(err, Exception):
            logger.exception("MVA feedback not stored yet for filing %s", filing_id)
            if not committed_feedback:
                await db.refresh(company)
        else:
            raise
    finally:
        if committed_feedback and orphan_keys:
            await delete_orphan_blobs(storage, orphan_keys, context=f"mva filing {filing_id}")
    filing = await service.get_filing(db, company, filing_id)
    return _filing_response(filing)


@router.post(
    "/companies/{company_id}/mva/termin/send",
    response_model=FilingResponse,
    summary="Validate and conditionally submit MVA-melding in one step",
    openapi_extra=key_send(
        "kontrollere og sende mva-meldingen til Skatteetaten",
        id_porten=True,
        id_porten_purpose="mva",
    ),
)
async def validate_and_submit_period(
    payload: DirectSubmissionPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> FilingResponse | JSONResponse:
    """Validate a period's MVA-melding with Skatteetaten and submit immediately if completely clean.

    Conditional one-click delivery («Kontroller og send mva-meldingen»): builds
    the melding from the ledger, validates it against Skatteetaten with the
    person's ID-porten login, saves the filing row, and branches strictly on
    Skatteetaten's validation verdict:

    - **Blocking error** (``ugyldig skattemelding``, ``mangelfull
      skattemelding``, or unreadable XML): stops without touching Altinn 3 and
      returns HTTP 200 with ``status="avvist"`` and ``findings``.
    - **Warnings or non-blocking findings** (``avvikende skattemelding`` or any
      ``avvik`` items): pauses without touching Altinn 3 and returns HTTP 200
      with ``status="validert"`` and ``findings`` so the person can inspect
      them, add a ``merknad``, or explicitly confirm submission via
      ``POST /companies/{company_id}/mva/innsendinger/{filing_id}/send``.
    - **Clean** (``ingen avvik`` and zero findings): immediately delivers the
      validated bytes through Altinn 3, posts the VAT settlement onto 2740, and
      fetches available feedback, returning ``status="sendt"`` or
      ``status="mottatt"``.

    **A key's request always waits for its person** (``key_send``): 202
    ``approval_pending``, whatever the key may do on its own. The key needs
    ``post``, on its own or by asking. Approved on /godkjenning/, it runs with
    the person's own ID-porten login (``purpose="mva"``).

    ``bekreftet`` must be true (422 ``confirmation_required`` otherwise).
    ``fastsatt_merverdiavgift`` (optional) is compared against the freshly built
    melding before validation so a concurrent posting stops the call with 409
    ``melding_changed``. The validated row is committed before Altinn 3 delivery
    starts, so a later Altinn outage leaves the validated filing stored for
    retry via ``POST /companies/{company_id}/mva/innsendinger/{filing_id}/send``.

    Refusals: 422 ``confirmation_required``; 409 ``melding_changed``; 409
    ``not_vat_registered``; 409 ``period_not_over``; 409 ``filed_elsewhere``;
    409 ``nothing_new_to_file``; 422 ``melding_not_buildable``; 422
    ``invalid_period``; 422 ``unknown_naering``; 409 without a code when the
    ID-porten login is missing or expired; 502 when Skatteetaten validation or
    Altinn token exchange fails, or 502 ``submission_failed`` with the filing
    in the body when Altinn stops partway; 503 when this installation cannot
    file. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if not payload.bekreftet:
        raise ConfirmationRequiredError(
            "bekreft at du har gjennomgått mva-meldingen før kontroll og innsending"
        )
    company = context.company
    setup = await naering_module.load(db, company)
    chosen = await service.effective_naering_for_year(
        db, company, setup.get(payload.naering), setup, payload.aar
    )
    period_ = chosen.termin(payload.aar, payload.termin)
    orgnr = _require_fileable(company, period_, category=chosen.category)
    filings = await service.filings_for(db, company, period_, chosen, setup)
    _refuse_if_filed_elsewhere(filings, period_)
    _refuse_if_inflight_submission(filings)
    melding = await service.build_melding(db, company, period_, chosen, setup)
    if (
        payload.fastsatt_merverdiavgift is not None
        and payload.fastsatt_merverdiavgift != melding.fastsatt_merverdiavgift
    ):
        raise MeldingChangedError(
            "regnskapet for terminen er endret siden beløpet ble vist; "
            "last inn terminen på nytt og kontroller tallene før innsending"
        )
    _refuse_if_nothing_new(filings, period_, service.content_hash(melding))
    client = _call_client()

    merknad = (payload.merknad or "").strip() or None
    _, government_token = await _call_government_login_for(
        db, user, missing=_NO_LOGIN, purpose="mva"
    )
    filing, result = await _validate_and_record(
        db,
        company=company,
        user=user,
        melding=melding,
        merknad=merknad,
        client=client,
        government_token=government_token,
    )
    # Persist the validated/rejected row before touching Altinn 3 so retries need not re-validate.
    await db.commit()

    if result.blocks_submission or result.has_findings:
        return _filing_response(filing)

    return await _submit_validated_filing(
        db,
        storage,
        company=company,
        user=user,
        filing=filing,
        current=melding,
        termin=period_,
        chosen=chosen,
        setup=setup,
        orgnr=orgnr,
        client=client,
        government_token=government_token,
    )


@router.post(
    "/companies/{company_id}/mva/innsendinger/{filing_id}/send",
    response_model=None,
    openapi_extra=key_send(
        "sende mva-meldingen til Skatteetaten",
        id_porten=True,
        id_porten_purpose="mva",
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
    """File a checked melding with Skatteetaten through Altinn («Send inn mva-meldingen»).

    Cannot be withdrawn: a filed melding is only ever replaced, by a newer one
    for the same period.

    **A key's request always waits for its person** (``key_send``): 202
    ``approval_pending``, whatever the key may do on its own. The key needs
    ``post``, on its own or by asking. Approved on /godkjenning/, it runs with
    the person's own ID-porten login, which they must hold when they approve,
    as if they had pressed the button themselves: what Skatteetaten is told is
    the person's to say, by Skatteetaten's policy, and nothing leaves Myntos
    without a person's yes (docs/agents-and-api.md rule 5).

    The body confirms the figure the person was shown: ``fastsatt_merverdiavgift``
    must equal the checked filing's exactly, and ``bekreftet`` must be true.
    The XML stored by the check is what is sent, and only while the books still
    say the same. On success the filing is ``sendt``; the period's VAT accounts
    2700 and 2710 are moved onto the settlement account 2740 in a voucher of its
    own (``settlement_voucher_id``; ``error`` says so if that voucher could not
    be posted, while the melding stays filed); and Skatteetaten's receipt and
    payment information are fetched if they are ready, which makes it
    ``mottatt``. Otherwise ``…/tilbakemelding`` fetches them later.

    With two meldinger each is settled in a voucher of its own, onto the same
    2740, and the voucher's text names the melding.

    Refusals: 409 ``filing_not_submittable``, ``filed_elsewhere``,
    ``nothing_new_to_file``, ``melding_changed``, ``not_vat_registered``, or
    ``period_not_over``; 422 ``confirmation_required``; 409 without a code when
    ID-porten login is missing/expired; 502 ``submission_failed`` (persisting
    ``feilet``); 503 when unconfigured. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    filing = await service.get_filing(db, company, filing_id)
    if filing.status != FilingStatus.VALIDERT.value or filing.altinn_instance_id is not None:
        if filing.status == FilingStatus.VALIDERT.value and is_stale_pending_instance_marker(
            filing.altinn_instance_id, fallback_started_at=filing.validated_at
        ):
            locked = await lock_company_and_mva_filing(db, company, filing_id)
            if locked.status == FilingStatus.VALIDERT.value and is_stale_pending_instance_marker(
                locked.altinn_instance_id, fallback_started_at=locked.validated_at
            ):
                locked.altinn_instance_id = None
                locked.status = FilingStatus.FEILET.value
                locked.error = STALE_PENDING_ERROR_NB
                await db.commit()
        raise FilingNotSubmittableError(
            "denne meldingen kan ikke sendes: "
            + (
                "Skatteetaten avviste den i kontrollen"
                if filing.status == FilingStatus.AVVIST.value
                else "den er allerede sendt eller stoppet underveis; kontroller på nytt"
            )
        )
    if not payload.bekreftet or payload.fastsatt_merverdiavgift != filing.fastsatt_merverdiavgift:
        raise ConfirmationRequiredError(
            "bekreft beløpet i meldingen du kontrollerte før den sendes"
        )
    termin = service.termin_of_filing(filing)
    setup, chosen, orgnr = await resolve_locked_mva_target(db, company, filing, termin)
    filings = await service.filings_for(db, company, termin, chosen, setup)
    _refuse_if_filed_elsewhere(filings, termin)
    _refuse_if_inflight_submission(filings, exclude_filing_id=filing.id)
    current = await service.build_melding(db, company, termin, chosen, setup)
    if service.content_hash(current) != filing.content_hash:
        raise MeldingChangedError(
            "regnskapet for terminen er endret etter kontrollen; kontroller meldingen på nytt"
        )
    # A check made before the term was filed, or beside the filing in another
    # tab, is still «validert» afterwards and would file the same figures twice.
    _refuse_if_nothing_new(filings, termin, filing.content_hash)
    client = _call_client()
    _, government_token = await _call_government_login_for(
        db, user, missing=_NO_LOGIN, purpose="mva"
    )
    return await _submit_validated_filing(
        db,
        storage,
        company=company,
        user=user,
        filing=filing,
        current=current,
        termin=termin,
        chosen=chosen,
        setup=setup,
        orgnr=orgnr,
        client=client,
        government_token=government_token,
    )


@router.post(
    "/companies/{company_id}/mva/innsendinger/{filing_id}/tilbakemelding",
    openapi_extra=key_send(
        "hente Skatteetatens svar på mva-meldingen",
        id_porten=True,
        id_porten_purpose="mva",
    ),
)
async def fetch_feedback(
    filing_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> FilingResponse:
    """Fetch Skatteetaten's receipt and payment information for a filed melding («Hent kvittering»).

    It reads from Altinn on the person's own ID-porten login, so **a key's
    request always waits for its person** like a filing (``key_send``). What
    is already stored needs no approval:
    ``GET /companies/{company_id}/mva/innsendinger/{filing_id}`` and
    ``…/dokument``.

    Skatteetaten produces three documents after a submission: the receipt
    (``kvittering``, a PDF), the payment information (``betalingsinformasjon``)
    and the final validation result (``valideringsresultat``). The submission
    tries to fetch them once; this is for later. Each is stored, and the KID,
    amount, due date and account to pay to are read onto the filing. When all
    three are in, the filing is ``mottatt``, and calling this again returns it
    unchanged.

    Refusals: 404 ``filing_not_found``; 409 ``filing_not_submittable`` when the
    filing was never sent; 409 without a code when the ID-porten login is
    missing or expired; 502 when Altinn does not answer. Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Tilbakemelding fra Altinn på MVA-melding")
    company = context.company
    filing = await service.get_filing(db, company, filing_id)
    # Inspect any filing with a stored altinn_instance_id (including feilet or
    # interrupted validert rows): if Altinn's reply timed out after accepting the
    # submission, this reconciles the local row, stores receipt/KID, and posts 2740.
    if filing.altinn_instance_id is None or is_pending_instance_marker(filing.altinn_instance_id):
        raise FilingNotSubmittableError(
            "denne meldingen er ikke sendt, så det finnes ingen kvittering"
        )
    was_filed = FilingStatus(filing.status).is_filed
    altinn_instance_id = filing.altinn_instance_id
    # If settlement onto 2740 failed during submission (e.g. locked year/period),
    # retry posting it now that the books may have been unlocked.
    if was_filed and filing.settlement_transaction_pk is None:
        try:
            await settlement_module.post_settlement_for_filing(
                db, company=company, filing=filing, created_by_user_id=user.id
            )
            await db.commit()
        except (LedgerError, PostingError):
            await db.rollback()
            await db.refresh(company)
        filing = await service.get_filing(db, company, filing_id)
    if filing.status == FilingStatus.MOTTATT.value:
        return _filing_response(filing)
    known_have_types = {doc.data_type for doc in filing.documents}
    client = _call_client()
    _, government_token = await _call_government_login_for(
        db, user, missing=_NO_LOGIN, purpose="mva"
    )
    filer_name_fallback = filing.submitted_by_name or await _filer_name(db, user)
    await release_db_before_io(db)
    try:
        altinn_token = (await _call_exchange_id_porten_token(government_token)).value
        feedback = await client.feedback(
            InstanceRef.parse(altinn_instance_id), altinn_token=altinn_token
        )
    except (AltinnError, AltinnInstanceError) as error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error

    # Pre-upload any new feedback blobs to R2 BEFORE acquiring Company -> Filing FOR UPDATE.
    uploaded_feedback = await upload_feedback_blobs(storage, feedback, skip_types=known_have_types)
    early_response, was_filed = await persist_polled_feedback(
        db,
        storage,
        filing_id=filing_id,
        user_id=user.id,
        filer_name_fallback=filer_name_fallback,
        feedback=feedback,
        uploaded_feedback=uploaded_feedback,
        lock_filing=lambda: lock_company_and_mva_filing(db, company, filing_id),
        record_docs=record_feedback_documents,
    )
    if early_response is not None:
        return early_response

    filing = await service.get_filing(db, company, filing_id)
    if not was_filed and filing.settlement_transaction_pk is None:
        try:
            await settlement_module.post_settlement_for_filing(
                db,
                company=company,
                filing=filing,
                created_by_user_id=filing.submitted_by_user_id or user.id,
            )
            await db.commit()
        except (LedgerError, PostingError) as error:
            await db.rollback()
            await db.refresh(company)
            filing = await lock_company_and_mva_filing(db, company, filing_id)
            logger.exception(
                "MVA settlement failed for filing %s (%s)", filing_id, type(error).__name__
            )
            if filing.settlement_transaction_pk is None:
                filing.error = (
                    f"Meldingen er sendt og godkjent av Altinn, men oppgjøret mot 2740 ble ikke "
                    f"ført: {error}"
                )[:1000]
                await db.commit()
            else:
                await db.rollback()
                await db.refresh(company)
        filing = await service.get_filing(db, company, filing_id)
    return _filing_response(filing)
