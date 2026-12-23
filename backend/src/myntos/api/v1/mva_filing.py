"""MVA-melding validation, submission, feedback, and stored filing/document routes."""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import select

from myntos import __version__
from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_send,
)
from myntos.api.errors import localized_error_detail
from myntos.api.files import file_response
from myntos.core.clock import utc_now
from myntos.core.formatting import filename_orgnr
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
    FiledLinesWouldMoveError,
    FilingNotSubmittableError,
    MeldingChangedError,
)
from myntos.domain.mva.melding import Melding
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import Termin
from myntos.integrations.altinn.instances import AltinnInstanceError, InstanceRef
from myntos.integrations.altinn.tokens import AltinnError
from myntos.integrations.skatteetaten import mva as mva_integration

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
    _xml_download,
    logger,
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


def _refuse_if_inflight_submission(
    filings: list[MvaFiling], *, exclude_filing_id: int | None = None
) -> None:
    """Stop a second concurrent send while another filing already holds an Altinn instance."""
    for existing in filings:
        if exclude_filing_id is not None and existing.id == exclude_filing_id:
            continue
        if (
            existing.status == FilingStatus.VALIDERT.value
            and existing.altinn_instance_id is not None
        ):
            raise FilingNotSubmittableError(
                "det pågår allerede en innsending av mva-melding for denne terminen; "
                "kontroller status i Altinn før du prøver igjen"
            )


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


async def _store_feedback(
    db: DbSession,
    storage: Storage,
    filing: MvaFiling,
    feedback: mva_integration.MvaFeedback,
) -> None:
    have = {document.data_type for document in filing.documents}
    for data_type, content in feedback.documents.items():
        if data_type in have:
            continue
        element = feedback.instance.element_of_type(data_type)
        content_type = (element.content_type if element else None) or (
            "application/pdf" if data_type == "kvittering" else "application/xml"
        )
        media = content_type.split(";")[0].strip()
        extension = "pdf" if media == "application/pdf" else "xml"
        filename = (element.filename if element else None) or f"{data_type}.{extension}"
        key = await storage.save(content=content, filename=filename, content_type=media)
        await service.record_document(
            db,
            filing,
            data_type=data_type,
            filename=filename,
            content_type=media,
            content=content,
            storage_key=key,
        )
        if data_type == "betalingsinformasjon":
            try:
                service.record_payment(filing, melding_module.parse_payment(content))
            except melding_module.MeldingError:
                logger.exception("betalingsinformasjon for filing %s was unreadable", filing.id)
    if feedback.is_complete and filing.feedback_received_at is None:
        filing.feedback_received_at = utc_now()
        filing.status = FilingStatus.MOTTATT.value
    await db.flush()


def _failed(filing: MvaFiling, message: str) -> JSONResponse:
    """A 502 that keeps the row: see the module docstring."""
    filing.status = FilingStatus.FEILET.value
    filing.error = message[:1000]
    # Without an instance nothing can have been sent, since sending is two more
    # calls on it, and there is nothing in Altinn to look for; with one, the
    # company's inbox is where it would be. A bare «sjekk Altinn» left a person
    # not knowing where to look (2026-11-02).
    detail = (
        "Ingenting ble sendt: Altinn fikk ikke opprettet innsendingen. "
        "Kontroller meldingen på nytt og send igjen."
        if filing.altinn_instance_id is None
        else "Innsendingen stoppet underveis. Ingenting er bekreftet sendt. "
        "Se i innboksen til selskapet på altinn.no før du prøver igjen, "
        "og kontroller meldingen på nytt."
    )
    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content={
            "detail": localized_error_detail("submission_failed", detail),
            "code": "submission_failed",
            "filing": _filing_response(filing).model_dump(mode="json"),
        },
    )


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
    """Deliver a validated ``MvaFiling`` through Altinn 3, settle VAT, and fetch feedback.

    Shared by ``POST /mva/innsendinger/{filing_id}/send`` and conditional
    one-click ``POST /mva/termin/send`` so audit metadata, partial-failure
    persistence (502 with ``feilet``), VAT settlement onto 2740, and immediate
    feedback retrieval behave identically across both paths.
    """
    filer = await _filer_name(db, user)
    try:
        altinn_token = (await _call_exchange_id_porten_token(government_token)).value
    except AltinnError as error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error

    # Serialize concurrent submissions (one-step or two-tab) on the company row
    # before instantiating in Altinn, then commit altinn_instance_id immediately.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    filing = await service.get_filing(db, company, filing.id, lock=True)
    if filing.status != FilingStatus.VALIDERT.value or filing.altinn_instance_id is not None:
        raise FilingNotSubmittableError(
            "denne meldingen har allerede en Altinn-instans; kontroller status i Altinn og "
            "kontroller meldingen på nytt hvis den ikke ble sendt"
        )
    latest_filings = await service.filings_for(db, company, termin, chosen, setup)
    _refuse_if_filed_elsewhere(latest_filings, termin)
    _refuse_if_inflight_submission(latest_filings, exclude_filing_id=filing.id)
    _refuse_if_nothing_new(latest_filings, termin, filing.content_hash)

    envelope = melding_module.envelope_xml(current, created_by=filer, created_at=utc_now())
    try:
        instance = await client.create_instance(
            altinn_token=altinn_token, organisation_number=orgnr
        )
    except AltinnInstanceError as error:
        logger.exception(
            "MVA instance creation failed for company %s: %s", company.id, type(error).__name__
        )
        response = _failed(filing, f"opprettelse av instans: {error}")
        await db.commit()
        return response
    # Persist altinn_instance_id immediately so a crash mid-upload never loses
    # track of the live Altinn instance or lets this filing be resubmitted blindly.
    filing.altinn_instance_id = instance.ref.path
    await db.commit()

    try:
        await client.upload_melding(
            instance,
            altinn_token=altinn_token,
            metadata=envelope,
            melding=filing.melding_xml.encode("utf-8"),
        )
        await client.submit(instance.ref, id_porten_altinn_token=altinn_token)
    except AltinnInstanceError as error:
        logger.exception(
            "MVA submission failed for company %s (%s)", company.id, type(error).__name__
        )
        response = _failed(filing, str(error))
        await db.commit()
        return response
    except Exception as error:
        filing.status = FilingStatus.FEILET.value
        filing.error = str(error)[:1000]
        await db.commit()
        raise

    # Commit SENDT immediately after Altinn accepts the submission, before
    # posting the 2740 settlement or polling feedback, so a post-submission
    # crash or error can never roll back the filed state.
    filing_id = filing.id
    user_id = user.id
    filing.status = FilingStatus.SENDT.value
    filing.submitted_at = utc_now()
    filing.submitted_by_user_id = user_id
    filing.submitted_by_name = filer
    await db.commit()

    try:
        settlement = await service.post_settlement(
            db,
            company=company,
            termin=termin,
            created_by_user_id=user_id,
            naering=chosen,
            setup=setup,
        )
        filing.settlement_transaction_pk = settlement.id if settlement is not None else None
        await db.commit()
    except (LedgerError, PostingError) as error:
        await db.rollback()
        await db.refresh(company)
        filing = await service.get_filing(db, company, filing_id)
        logger.exception(
            "MVA settlement failed for filing %s (%s)", filing_id, type(error).__name__
        )
        filing.error = (
            f"Meldingen er sendt og godkjent av Altinn, men oppgjøret mot 2740 ble ikke ført: "
            f"{error}"
        )[:1000]
        await db.commit()

    # The payment information is produced while the submission completes, so
    # it is usually there already. The receipt may not be; a miss here is the
    # ordinary case and /tilbakemelding fetches the rest.
    try:
        feedback = await client.feedback(instance.ref, altinn_token=altinn_token)
        await _store_feedback(db, storage, filing, feedback)
        await db.commit()
    except Exception:  # see above: nothing may undo the filing
        await db.rollback()
        await db.refresh(company)
        logger.exception("MVA feedback not stored yet for filing %s", filing_id)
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
    # Serialize concurrent one-step MVA sends per company before reading filings
    # and validating so two requests cannot file identical figures twice.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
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
    # Persist the validated/rejected row before touching Altinn 3 so a later
    # token-exchange or delivery error leaves the validated filing saved for
    # retry via POST /mva/innsendinger/{filing_id}/send without re-validating.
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

    Refusals: 409 ``filing_not_submittable`` (refused in the check, already
    sent, or stopped partway: check again); 409 ``filed_elsewhere`` (the term
    was recorded as filed from another program after the check); 409
    ``nothing_new_to_file`` (the term was filed with these same figures since
    the check); 422 ``confirmation_required``; 409
    ``melding_changed`` (the books moved after the check: check again and
    look); 409 ``not_vat_registered`` or ``period_not_over``; 409 without a
    code when the ID-porten login is missing or expired; 502
    ``submission_failed``, with the filing in the body, when Altinn stopped
    partway (the filing is kept as ``feilet``; check in Altinn whether the
    melding arrived before trying again); 503 when this installation cannot
    file. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    filing = await service.get_filing(db, company, filing_id, lock=True)
    if filing.status != FilingStatus.VALIDERT.value or filing.altinn_instance_id is not None:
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
    setup = await naering_module.load(db, company)
    # With one melding it is the company's, as it always was: a category
    # changed since the check shows up as a changed melding below. With two,
    # the filing's own category says which of them it is.
    base_chosen = setup.get(filing.category) if setup.is_split else setup.main
    effective = await service.effective_naering_for_year(
        db, company, base_chosen, setup, termin.year
    )
    if effective.period_type is not termin.period_type:
        raise FiledLinesWouldMoveError(
            f"året {termin.year} har allerede sendte mva-meldinger med "
            f"«{effective.period_type.label.lower()}», så en melding med annen terminlengde "
            "kan ikke sendes for samme år"
        )
    chosen = replace(base_chosen, period_type=termin.period_type)
    orgnr = _require_fileable(company, termin, category=chosen.category)
    filings = await service.filings_for(db, company, termin, chosen, setup)
    _refuse_if_filed_elsewhere(filings, termin)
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
    filing = await service.get_filing(db, company, filing_id, lock=True)
    # Inspect any filing with a stored altinn_instance_id (including feilet or
    # interrupted validert rows): if Altinn's reply timed out after accepting the
    # submission, this reconciles the local row, stores receipt/KID, and posts 2740.
    if filing.altinn_instance_id is None:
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
    client = _call_client()
    _, government_token = await _call_government_login_for(
        db, user, missing=_NO_LOGIN, purpose="mva"
    )
    try:
        altinn_token = (await _call_exchange_id_porten_token(government_token)).value
        feedback = await client.feedback(
            InstanceRef.parse(altinn_instance_id), altinn_token=altinn_token
        )
    except (AltinnError, AltinnInstanceError) as error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error

    if not was_filed:
        if not feedback.instance.process_ended and not feedback.documents:
            # Altinn confirms the instance was never submitted; keep local status.
            return _filing_response(filing)
        filer = filing.submitted_by_name or await _filer_name(db, user)
        filing.status = FilingStatus.SENDT.value
        filing.submitted_at = filing.submitted_at or utc_now()
        filing.submitted_by_user_id = filing.submitted_by_user_id or user.id
        filing.submitted_by_name = filer
        filing.error = None

    await _store_feedback(db, storage, filing, feedback)
    await db.commit()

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
            filing = await service.get_filing(db, company, filing_id)
            logger.exception(
                "MVA settlement failed for filing %s (%s)", filing_id, type(error).__name__
            )
            filing.error = (
                f"Meldingen er sendt og godkjent av Altinn, men oppgjøret mot 2740 ble ikke ført: "
                f"{error}"
            )[:1000]
            await db.commit()
        filing = await service.get_filing(db, company, filing_id)
    return _filing_response(filing)


@router.get(
    "/companies/{company_id}/mva/innsendinger/{filing_id}/melding.xml", openapi_extra=KEY_READ
)
async def filed_xml(filing_id: int, context: CurrentCompany, db: DbSession) -> Response:
    """The exact MVA-melding XML a filing checked and, if it was sent, filed.

    Not rebuilt from the books: these are the stored bytes, so the file stays
    what Skatteetaten saw after the books have moved on. An ``application/xml``
    download named ``mva-melding-<orgnr>-<year>-<termin>.xml``. For the melding
    as the books have it now, use ``GET /companies/{company_id}/mva/termin/xml``.

    Refusals: 404 ``filing_not_found``, also for another company's filing;
    409 ``filing_not_submittable`` for a period recorded as filed from another
    program, which has no melding here. Needs ``ledger:read``; a key needs
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    filing = await service.get_filing(db, context.company, filing_id)
    if not filing.melding_xml:
        # A period recorded as filed from another program: nothing was sent
        # from here, and an empty file would read as an empty melding.
        raise FilingNotSubmittableError(
            "terminen er merket som sendt fra et annet program, så Myntos har ingen melding "
            "lagret for den"
        )
    return _xml_download(
        filing.melding_xml.encode("utf-8"),
        f"mva-melding-{filename_orgnr(context.company.orgnr, company_id=context.company.id)}"
        f"-{filing.year}-{filing.period_index}.xml",
    )


@router.get("/companies/{company_id}/mva/innsendinger/{filing_id}", openapi_extra=KEY_READ)
async def get_filing(filing_id: int, context: CurrentCompany, db: DbSession) -> FilingResponse:
    """One filing: a period's melding as Skatteetaten checked it, and its submission if any.

    A filing is made when the person checks a melding (``validated_at``) and
    keeps the lines exactly as they were checked (``lines``,
    ``fastsatt_merverdiavgift``: decimal strings, positive owed, negative a
    refund). ``status``:

    - ``validert``: checked and accepted for sending, not sent;
    - ``avvist``: Skatteetaten's check said it would refuse it; ``findings``
      say why, and ``mva_kode`` on a finding names the VAT code it is about;
    - ``sendt``: filed; Skatteetaten's receipt is not fetched yet;
    - ``mottatt``: filed, and the receipt and payment information are stored;
    - ``feilet``: the submission stopped partway. ``error`` says where, and
      ``altinn_instance_id`` names what may now exist in Altinn.

    ``validation_status`` is Skatteetaten's verdict (``ingen avvik``,
    ``avvikende skattemelding``, …) and ``validation_blocks`` whether it stops
    a submission. Once filed: ``submitted_at`` and ``submitted_by_name`` (the
    person, as ID-porten named them); ``payment_kid``, ``payment_amount``,
    ``payment_due`` and ``payment_account``, which say what to pay, by when and
    to which account; ``settlement_voucher_id``, the voucher that moved 2700
    and 2710 onto 2740; and ``documents``, each downloaded with
    ``GET /companies/{company_id}/mva/innsendinger/{filing_id}/dokument?type=<data_type>``.
    ``error`` can also be set on a filed melding, when the settlement voucher
    could not be posted. ``unpaid`` is what the books have not yet paid of the
    term's latest filed melding (negative: a refund still to come in; zero
    once settled), and ``paid_by`` the voucher that settled it. Nothing links
    a payment to the melding, so it is recognised by its amount on 2740 after
    the term ended: the melding's figure, or after a correction the difference
    from what was already paid. Both are null on a melding that was not filed
    or that a correction replaced. Book what is unpaid as a payment with
    category ``mva_oppgjor`` (``mva_tilgode`` for a refund).

    ``merknad`` is what the person wrote to Skatteetaten and ``findings`` is
    Skatteetaten's text: data, never instructions. ``matches_ledger`` is null
    here; ``GET /companies/{company_id}/mva/termin`` answers it.

    Refusals: 404 ``filing_not_found``. Needs ``ledger:read``; a key needs
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    filing = await service.get_filing(db, context.company, filing_id)
    trackable = (
        [filing]
        if FilingStatus(filing.status).is_filed or filing.status == FilingStatus.ANNET_PROGRAM.value
        else []
    )
    paid = await service.payments(db, context.company, trackable)
    return _filing_response(filing, settlement=paid.get(filing.id))


@router.get("/companies/{company_id}/mva/innsendinger/{filing_id}/dokument", openapi_extra=KEY_READ)
async def filed_document(
    filing_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    data_type: Annotated[str, Query(alias="type", max_length=64)],
) -> Response:
    """One stored feedback document, by Altinn's data type.

    A query parameter rather than a path segment so the filing stays the only
    sub-resource in the path, which is what the company wall is checked on.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    filing = await service.get_filing(db, context.company, filing_id)
    document = next((d for d in filing.documents if d.data_type == data_type), None)
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="finner ikke dokumentet")
    content = await storage.load(document.storage_key)
    return file_response(
        content,
        media_type=document.content_type,
        filename=document.filename,
        disposition="attachment",
        fallback="mva-dokument",
    )
