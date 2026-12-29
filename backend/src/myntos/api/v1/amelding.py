"""A-melding (A02/A03/A07) and annual Sammenstillingsoppgave API routes.

- ``GET  /companies/{company_id}/amelding``: list submissions + systembruker status.
- ``GET  /companies/{company_id}/amelding/forhandsvis``: JSON-safe preview (masked fnr).
- ``GET  /companies/{company_id}/amelding/xml``: canonical A02 XML download (contains
  plaintext employee fnr, so CLOSED to agent keys; human ``ledger:write`` only!).
- ``POST /companies/{company_id}/amelding/send``: direct submission to Skatteetaten
  via Maskinporten systembruker (``key_send``).
- ``POST /companies/{company_id}/amelding/annet-program``: record a past month as
  submitted from another payroll program or Altinn (``key_write``).
- ``GET  /companies/{company_id}/amelding/innsendinger/{amelding_id}``: inspect one submission.
- ``POST /companies/{company_id}/amelding/innsendinger/{amelding_id}/oppdater``: poll A03
  feedback & payment details (``7694 05 24802``, KID, due dates) (``key_send``).
- ``POST /companies/{company_id}/amelding/innsendinger/{amelding_id}/angre``: withdraw
  a «Sendt fra et annet program» statement (``key_write``).
- ``GET  /companies/{company_id}/amelding/innsendinger/{amelding_id}/xml``: archived A02 XML
  download (CLOSED to agent keys; human ``ledger:write`` only!).
- ``GET  /companies/{company_id}/amelding/avstemming``: compare A07/submitted figures against
  ``LONN`` ledger accounts ``5000``, ``2600``, ``2770``.
- ``POST /companies/{company_id}/amelding/avstemming/hent``: fetch official A07 report from
  Skatteetaten and reconcile against ``LONN`` ledger (``key_send``).
- ``POST /companies/{company_id}/amelding/import-a07/hent``: fetch detailed A07 with
  ``inntektsmottakere`` from Skatteetaten and bootstrap employees, employments, payroll
  settings, and an optional read-only A07 reconciliation snapshot (``key_send``).
- ``POST /companies/{company_id}/amelding/import-a07/fil``: parse an uploaded A07 JSON or
  XML file from Altinn and bootstrap employees, employments, settings, and an optional
  read-only A07 reconciliation snapshot (``key_post``).
- ``GET  /companies/{company_id}/amelding/sammenstilling``: annual employee summary list.
- ``GET  /companies/{company_id}/amelding/sammenstilling/{employee_id}/pdf``: annual
  Sammenstillingsoppgave PDF (skatteforvaltningsloven § 7-12, zero fnr printed).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Query, Response, UploadFile, status

from myntos.amelding import a07_import, service
from myntos.amelding.errors import InvalidAmeldingDataError
from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
    key_send,
    key_write,
)
from myntos.api.files import file_response
from myntos.core.error_messages_en import localize_text
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.lonn import aga
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten.amelding import MAX_A07_FILE_BYTES

from .amelding_helpers import (
    _FILED_ON_DATE_ERROR,
    PgIdPath,
    _a07_import_response,
    _capture_post_io_caller,
    _parse_month,
    _parse_year,
    _reconciliation_response,
    _submission_response,
)
from .amelding_schemas import (
    A07ImportResponse,
    AmeldingAgaLineResponse,
    AmeldingArbeidsforholdResponse,
    AmeldingFindingResponse,
    AmeldingInntektResponse,
    AmeldingOverviewResponse,
    AmeldingPreviewResponse,
    AmeldingRecipientResponse,
    AmeldingSubmissionResponse,
    FetchA07Request,
    ImportA07FetchRequest,
    ReconciliationResponse,
    RecordAmeldingElsewhereRequest,
    SammenstillingEmployeeResponse,
    SammenstillingListResponse,
    SubmitAmeldingRequest,
    WithdrawAmeldingElsewhereRequest,
)
from .lonn_helpers import (
    _AMOUNT_ERROR,
    _parse_employment_date,
    _parse_optional_decimal,
)

router = APIRouter(tags=["amelding"])


# --- Routes -----------------------------------------------------------------------------


@router.get("/companies/{company_id}/amelding", openapi_extra=KEY_READ)
async def list_amelding_submissions(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2020, le=2100)] = None,
    include_withdrawn: Annotated[bool, Query()] = False,
) -> AmeldingOverviewResponse:
    """List the company's A-melding submissions and Maskinporten systembruker readiness.

    Returns whether this deployment has Skatteetaten's A-melding API configured,
    whether the company holds approved Altinn 3 systembruker rights for
    ``ske-innrapportering-amelding`` and ``ske-avstemmingsinformasjon-amelding``,
    Skatteetaten's direct payment account (``76940524802``), and every stored
    submission (including months marked «Sendt fra et annet program» manually or
    confirmed via Skatteetaten A07) with A03 payment details (KID and due dates).
    Withdrawn (``opphevet``) statements are hidden by default; pass
    ``include_withdrawn=true`` to inspect audit history. Needs ``ledger:read``;
    keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    avail = service.is_amelding_available()
    sys_sub = (
        await systemuser_service.approved_for_resource(
            db, context.company, systemregister.AMELDING_RESOURCE
        )
        if avail
        else None
    )
    sys_a07 = (
        await systemuser_service.approved_for_resource(
            db, context.company, systemregister.AMELDING_AVSTEMMING_RESOURCE
        )
        if avail
        else None
    )
    subs = await service.list_submissions(
        db, context.company, year=year, include_withdrawn=include_withdrawn
    )
    return AmeldingOverviewResponse(
        company_id=context.company.id,
        amelding_available=avail,
        systembruker_amelding_klar=avail and sys_sub is not None,
        systembruker_avstemming_klar=avail and sys_a07 is not None,
        skatteetaten_payment_account=aga.SKATTEETATEN_PAYMENT_ACCOUNT,
        submissions=[_submission_response(s) for s in subs],
    )


@router.get("/companies/{company_id}/amelding/forhandsvis", openapi_extra=KEY_READ)
async def preview_amelding(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int, Query(ge=2020, le=2100)],
    month: Annotated[int, Query(ge=1, le=12)],
) -> AmeldingPreviewResponse:
    """Preview the A-melding for one month with masked employee identifiers and findings.

    Aggregates posted ``LONN`` payroll runs and active employments for
    ``(year, month)``, reports ``forskuddstrekk`` as a negative amount per
    Skatteetaten's specification, summarizes AGA per zone, and checks blocking
    preconditions such as ``underenhet_orgnr``. Never exposes plaintext
    fødselsnummer. Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    payload = await service.preview(db, company=context.company, year=year, month=month)
    return AmeldingPreviewResponse(
        company_id=payload.company_id,
        company_name=payload.company_name,
        year=payload.year,
        month=payload.month,
        period=payload.period,
        opplysningspliktig_orgnr=payload.opplysningspliktig_orgnr,
        virksomhet_orgnr=payload.virksomhet_orgnr,
        run_ids=list(payload.run_ids),
        submittable=payload.submittable,
        inntektsmottakere=[
            AmeldingRecipientResponse(
                employee_id=r.employee_id,
                full_name=r.full_name,
                fnr_masked=r.fnr_masked,
                arbeidsforhold=[
                    AmeldingArbeidsforholdResponse(
                        arbeidsforhold_id=a.arbeidsforhold_id,
                        employment_type=a.employment_type,
                        start_date=a.start_date,
                        end_date=a.end_date,
                        end_reason=a.end_reason,
                        occupation_code=a.occupation_code,
                        fte_percent=a.fte_percent,
                        hours_per_week=a.hours_per_week,
                        remuneration_type=a.remuneration_type,
                        working_time_scheme=a.working_time_scheme,
                    )
                    for a in r.arbeidsforhold
                ],
                inntekter=[
                    AmeldingInntektResponse(
                        beskrivelse=inc.beskrivelse,
                        beloep=inc.beloep,
                        utloeser_arbeidsgiveravgift=inc.utloeser_arbeidsgiveravgift,
                        inngaar_i_feriepengegrunnlag=inc.inngaar_i_feriepengegrunnlag,
                        trekkpliktig=inc.trekkpliktig,
                        fordel=inc.fordel,
                        antall=inc.antall,
                    )
                    for inc in r.inntekter
                ],
                forskuddstrekk=r.forskuddstrekk,
                gross_total=r.gross_total,
                holiday_pay_payout=r.holiday_pay_payout,
                otp_amount=r.otp_amount,
            )
            for r in payload.inntektsmottakere
        ],
        arbeidsgiveravgift=[
            AmeldingAgaLineResponse(
                sone=a.sone,
                beregningsregel=a.beregningsregel,
                sats=a.sats,
                avgiftsgrunnlag=a.avgiftsgrunnlag,
                beregnet_avgift=a.beregnet_avgift,
            )
            for a in payload.arbeidsgiveravgift
        ],
        nav_refund_aga_basis=payload.nav_refund_aga_basis,
        nav_refund_aga_amount=payload.nav_refund_aga_amount,
        total_gross=payload.total_gross,
        total_forskuddstrekk=payload.total_forskuddstrekk,
        total_aga_basis=payload.total_aga_basis,
        total_aga=payload.total_aga,
        total_otp=payload.total_otp,
        expected_forskuddstrekk_due_date=payload.expected_forskuddstrekk_due_date,
        expected_aga_due_date=payload.expected_aga_due_date,
        payment_account=payload.payment_account,
        findings=[
            AmeldingFindingResponse(
                code=f.code, blocking=f.blocking, message=localize_text(f.message)
            )
            for f in payload.findings
        ],
    )


@router.get("/companies/{company_id}/amelding/xml")
async def download_preview_amelding_xml(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int, Query(ge=2020, le=2100)],
    month: Annotated[int, Query(ge=1, le=12)],
) -> Response:
    """Download canonical A02 XML for manual inspection or upload to Altinn.

    Contains unmasked employee fødselsnummer as required by Skatteetaten's A02
    schema. Closed to API keys (returns 403 ``not_for_agent_keys``) and requires
    a signed-in user with ``ledger:write``. Refusals: 409 ``amelding_not_ready``
    when blocking findings exist.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    xml_str, filename = await service.build_preview_xml(
        db, company=context.company, year=year, month=month
    )
    return file_response(
        xml_str.encode("utf-8"),
        media_type="application/xml; charset=utf-8",
        filename=filename,
        fallback="a-melding.xml",
        extra_headers={"Cache-Control": "private, no-store"},
    )


@router.post(
    "/companies/{company_id}/amelding/send",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_send("sende a-melding til Skatteetaten"),
)
async def submit_amelding(
    payload: SubmitAmeldingRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> AmeldingSubmissionResponse:
    """Submit a monthly A-melding (A02) directly to Skatteetaten via systembruker.

    Generates canonical A02 XML with a unique ``idempotencyKey``, archives the
    XML in document storage, and sends it to Skatteetaten's A-melding API using
    the company's approved Altinn 3 systembruker (``ske-innrapportering-amelding``).
    Marks ``is_replacement=true`` automatically if an accepted submission
    already exists for the month. Always pauses for human approval when called
    with an agent key (``key_send``). Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Innsending av A-melding til Skatteetaten")
    row = await service.submit(
        db,
        storage,
        company=context.company,
        year=_parse_year(payload.year),
        month=_parse_month(payload.month),
        user_id=user.id,
        caller_access=_capture_post_io_caller(context),
    )
    return _submission_response(row)


@router.post(
    "/companies/{company_id}/amelding/annet-program",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("merke en a-melding som sendt fra et annet program"),
)
async def record_amelding_filed_elsewhere(
    payload: RecordAmeldingElsewhereRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AmeldingSubmissionResponse:
    """Record that a monthly A-melding was submitted from another program or Altinn.

    Use when migrating a Norwegian employer to Myntos mid-year (or after manual
    Altinn filing) so past months stop showing as overdue on «Frister» and
    cannot be accidentally re-submitted from Myntos. Nothing is sent to
    Skatteetaten and no ledger voucher is posted. Amounts (``total_gross``,
    ``total_forskuddstrekk``, ``total_aga``) are optional decimal strings; any
    omitted figure defaults to the month's posted ``LONN`` ledger balance (or
    ``"0.00"``).

    The stored row has status ``annet_program`` (optionally carrying the other
    program's ``external_meldings_id`` in ``forsendelses_id`` so a future
    replacement from Myntos links ``erstatterMeldingsId``) and is undoable via
    ``POST /companies/{company_id}/amelding/innsendinger/{amelding_id}/angre``.
    Needs ``ledger:write``; keys need ``write``. Refusals: 409
    ``company_orgnr_required``; 409 ``amelding_already_closed`` if the month is
    already accepted in Myntos or already marked ``annet_program``; 422
    ``invalid_amelding_data`` on a future month, future ``filed_on``, invalid
    ``external_meldings_id``, or negative amount.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    filed_on = _parse_employment_date(
        payload.filed_on, error_message=_FILED_ON_DATE_ERROR, error_cls=InvalidAmeldingDataError
    )
    row = await service.record_filed_elsewhere(
        db,
        company=context.company,
        year=_parse_year(payload.year),
        month=_parse_month(payload.month),
        filed_on=filed_on,
        total_gross=_parse_optional_decimal(
            payload.total_gross, error_message=_AMOUNT_ERROR, error_cls=InvalidAmeldingDataError
        ),
        total_forskuddstrekk=_parse_optional_decimal(
            payload.total_forskuddstrekk,
            error_message=_AMOUNT_ERROR,
            error_cls=InvalidAmeldingDataError,
        ),
        total_aga=_parse_optional_decimal(
            payload.total_aga, error_message=_AMOUNT_ERROR, error_cls=InvalidAmeldingDataError
        ),
        external_meldings_id=payload.external_meldings_id,
        source="manuell",
        note=payload.note,
        user_id=user.id,
    )
    return _submission_response(row)


@router.post(
    "/companies/{company_id}/amelding/innsendinger/{amelding_id}/angre",
    openapi_extra=key_write("angre merking av a-melding som sendt fra et annet program"),
)
async def withdraw_amelding_filed_elsewhere(
    amelding_id: PgIdPath,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: WithdrawAmeldingElsewhereRequest | None = None,
) -> AmeldingSubmissionResponse:
    """Withdraw a «Sendt fra et annet program» mark on a monthly A-melding.

    Moves the ``annet_program`` row to ``opphevet`` (kept for audit history
    rather than deleted). Because Skatteetaten adds multiple original
    A-meldinger for the same month together, withdrawing requires either an
    external ``meldingsId`` already stored on the row (from A07 or
    ``external_meldings_id``) or passed in ``replacement_meldings_id`` (which
    subsequent Myntos submissions automatically link as
    ``erstatterMeldingsId``), OR ``confirm_not_filed_at_skatteetaten=true`` to
    confirm the mark was created by mistake and never sent to Skatteetaten.
    Nothing is sent to Skatteetaten. Needs ``ledger:write``; keys need
    ``write``. Refusals: 404 ``amelding_not_found``; 409
    ``amelding_not_filed_elsewhere`` if the row is a real Myntos submission or
    was already withdrawn; 422 ``invalid_amelding_data`` if neither an external
    ``meldingsId`` nor ``confirm_not_filed_at_skatteetaten=true`` is present.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.withdraw_filed_elsewhere(
        db,
        company=context.company,
        amelding_id=amelding_id,
        user_id=user.id,
        replacement_meldings_id=payload.replacement_meldings_id if payload is not None else None,
        confirm_not_filed_at_skatteetaten=(
            payload.confirm_not_filed_at_skatteetaten if payload is not None else False
        ),
    )
    return _submission_response(row)


@router.get("/companies/{company_id}/amelding/innsendinger/{amelding_id}", openapi_extra=KEY_READ)
async def get_amelding_submission(
    amelding_id: PgIdPath, context: CurrentCompany, db: DbSession
) -> AmeldingSubmissionResponse:
    """Read one stored A-melding submission, its A03 feedback, and payment details.

    Refusals: 404 ``amelding_not_found``. Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = await service.get_submission(db, context.company, amelding_id)
    return _submission_response(row)


@router.post(
    "/companies/{company_id}/amelding/innsendinger/{amelding_id}/oppdater",
    openapi_extra=key_send("hente tilbakemelding (A03) fra Skatteetaten for a-melding"),
)
async def poll_amelding_a03(
    amelding_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> AmeldingSubmissionResponse:
    """Poll Skatteetaten for A03 processing feedback, KID numbers, and due dates.

    Updates the stored submission's status (e.g. ``godkjent`` or ``avvist``),
    archives the raw A03 response, and stores Skatteetaten's payment account
    (``76940524802``), forskuddstrekk KID/due date (next business day after
    payday), and AGA KID/due date. Contacts Skatteetaten, so agent keys wait on
    ``/godkjenning/`` (``key_send``). Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(
        context.company, feature="Henting av tilbakemelding (A03) fra Skatteetaten"
    )
    row = await service.poll_a03_feedback(
        db,
        storage,
        company=context.company,
        amelding_id=amelding_id,
        caller_access=_capture_post_io_caller(context),
    )
    return _submission_response(row)


@router.get("/companies/{company_id}/amelding/innsendinger/{amelding_id}/xml")
async def download_submission_xml(
    amelding_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> Response:
    """Download the archived A02 XML that was submitted to Skatteetaten.

    Contains unmasked employee fødselsnummer. Closed to API keys (returns 403
    ``not_for_agent_keys``) and requires a signed-in user with ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    xml_bytes, filename = await service.get_submission_xml(
        db,
        storage,
        company=context.company,
        amelding_id=amelding_id,
        caller_access=_capture_post_io_caller(context, human_only=True),
    )
    return file_response(
        xml_bytes,
        media_type="application/xml; charset=utf-8",
        filename=filename,
        fallback="a-melding.xml",
        extra_headers={"Cache-Control": "private, no-store"},
    )


@router.get("/companies/{company_id}/amelding/avstemming", openapi_extra=KEY_READ)
async def get_amelding_reconciliation(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int, Query(ge=2020, le=2100)],
    month_from: Annotated[int, Query(ge=1, le=12)] = 1,
    month_to: Annotated[int, Query(ge=1, le=12)] = 12,
) -> ReconciliationResponse:
    """Reconcile A07 (or accepted A-melding figures) against ``LONN`` ledger accounts.

    Compares reported gross salary, forskuddstrekk, and AGA against posted
    ``LONN`` journal totals on accounts ``5000``, ``2600``, and ``2770``,
    flagging any discrepancy down to 0.01 kr (1 øre). Read-only; does not
    contact Skatteetaten. Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    result, row = await service.get_reconciliation(
        db, company=context.company, year=year, month_from=month_from, month_to=month_to
    )
    return _reconciliation_response(result, row)


@router.post(
    "/companies/{company_id}/amelding/avstemming/hent",
    openapi_extra=key_send("hente avstemmingsrapport (A07) fra Skatteetaten"),
)
async def fetch_a07_reconciliation(
    payload: FetchA07Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ReconciliationResponse:
    """Fetch official A07 avstemmingsrapport from Skatteetaten and reconcile with ledger.

    Uses the company's approved Altinn 3 systembruker covering
    ``ske-avstemmingsinformasjon-amelding``, stores the A07 snapshot, compares
    it against ``LONN`` accounts ``5000``, ``2600``, and ``2770``, and
    idempotently records any unclosed past months confirmed in Skatteetaten's
    A07 ``innsendinger`` list as ``annet_program`` (source ``"a07"``) so
    historical deadlines on «Frister» clear automatically. Contacts Skatteetaten,
    so agent keys wait on ``/godkjenning/`` (``key_send``). Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(
        context.company, feature="Henting av avstemmingsrapport (A07) fra Skatteetaten"
    )
    result, row, synced = await service.fetch_and_reconcile_a07(
        db,
        company=context.company,
        year=_parse_year(payload.year),
        month_from=_parse_month(payload.month_from),
        month_to=_parse_month(payload.month_to),
        user_id=user.id,
        caller_access=_capture_post_io_caller(context),
    )
    return _reconciliation_response(result, row, synced_external_count=len(synced))


@router.post(
    "/companies/{company_id}/amelding/import-a07/hent",
    openapi_extra=key_send("hente og importere ansatte og arbeidsforhold fra A07 hos Skatteetaten"),
)
async def import_a07_from_skatteetaten(
    payload: ImportA07FetchRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> A07ImportResponse:
    """Fetch detailed A07 from Skatteetaten to bootstrap employees, employments, and settings.

    Orders Skatteetaten's official A07 avstemmingsrapport with
    ``utenInntektsmottakere=false`` through the company's approved Altinn 3
    systembruker (``ske-avstemmingsinformasjon-amelding``). With
    ``dry_run=true`` (default), returns a full structured preview without
    writing anything to the database. With ``dry_run=false``, idempotently
    creates missing employees (encrypting fødselsnummer with Fernet) and
    employments (preserving exact ``arbeidsforhold_id`` values), fills missing
    payroll settings (``underenhet_orgnr`` and ``aga_zone``), and when
    ``save_reconciliation=true`` (default) stores a read-only A07 reconciliation
    snapshot for the period. Never creates a ``PayrollRun``, payslip, or general
    ledger voucher (historical accounting balances belong in SAF-T or opening
    balances; passing ``import_ytd_payroll=true`` is refused with 422
    ``invalid_amelding_data``). Never returns plaintext fødselsnummer (only
    ``fnr_masked``). Contacts Skatteetaten, so agent keys wait on
    ``/godkjenning/`` (``key_send``). Needs ``ledger:write``.
    Refusals: 422 ``invalid_amelding_data``, 502 ``amelding_remote``, 503
    ``amelding_not_available`` or ``payroll_pii_not_available``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Henting av A07 fra Skatteetaten")
    result = await a07_import.import_a07_from_skatteetaten(
        db,
        company=context.company,
        year=_parse_year(payload.year),
        month_from=_parse_month(payload.month_from),
        month_to=_parse_month(payload.month_to),
        save_reconciliation=payload.save_reconciliation,
        import_ytd_payroll=payload.import_ytd_payroll,
        dry_run=payload.dry_run,
        user_id=user.id,
        caller_access=_capture_post_io_caller(context),
    )
    return _a07_import_response(result)


@router.post(
    "/companies/{company_id}/amelding/import-a07/fil",
    openapi_extra=key_post("importere ansatte og arbeidsforhold fra A07-fil fra Altinn"),
)
async def import_a07_from_file(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    year: Annotated[int | None, Query(ge=2020, le=2100)] = None,
    month_from: Annotated[int | None, Query(ge=1, le=12)] = None,
    month_to: Annotated[int | None, Query(ge=1, le=12)] = None,
    save_reconciliation: Annotated[bool, Query()] = True,
    import_ytd_payroll: Annotated[bool, Query()] = False,
    dry_run: Annotated[bool, Query()] = True,
) -> A07ImportResponse:
    """Import employees, employments, settings, and A07/A-melding data from an Altinn file.

    Accepts a ``multipart/form-data`` upload in the ``file`` field containing an
    Altinn A07 avstemmingsinformasjon report in JSON or XML format, or a
    Skatteetaten / Altinn A-melding PDF (A07, A03, or A02 summary, parsed in an
    isolated subprocess; max 25 MB; XML is parsed with an XXE-hardened Expat
    parser refusing DTDs and entities). Works without an Altinn systembruker.
    Refuses any file whose ``opplysningspliktig`` organisation number does not
    match this company (422 ``invalid_amelding_data``). Pass ``dry_run=true``
    (default) to preview employees, employments, settings changes, confirmed
    months, and reported totals before applying with ``dry_run=false``. When
    ``save_reconciliation=true`` (default), applying also stores a read-only
    A07 reconciliation snapshot and marks confirmed past months as submitted
    from another program (clearing overdue deadlines on «Frister») without
    creating any ``PayrollRun``, payslip, or ledger voucher (passing
    ``import_ytd_payroll=true`` is refused with 422 ``invalid_amelding_data``).
    Never returns plaintext fødselsnummer (only ``fnr_masked``). Needs
    ``ledger:write``; agent keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw_bytes = await file.read(MAX_A07_FILE_BYTES + 1)
    result = await a07_import.import_a07_from_file(
        db,
        company=context.company,
        raw_bytes=raw_bytes,
        year=year,
        month_from=month_from,
        month_to=month_to,
        save_reconciliation=save_reconciliation,
        import_ytd_payroll=import_ytd_payroll,
        dry_run=dry_run,
        user_id=user.id,
        caller_access=_capture_post_io_caller(context),
    )
    return _a07_import_response(result)


@router.get("/companies/{company_id}/amelding/sammenstilling", openapi_extra=KEY_READ)
async def list_sammenstilling(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int, Query(ge=2020, le=2100)],
) -> SammenstillingListResponse:
    """List employees with posted payroll in ``year`` for annual Sammenstillingsoppgave.

    Summarizes gross salary, holiday pay payout, withholding tax, feriepenger
    basis/accrual, and employer OTP per employee (skatteforvaltningsloven § 7-12,
    due 1 February the following year). Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await service.list_sammenstilling(db, company=context.company, year=year)
    return SammenstillingListResponse(
        company_id=context.company.id,
        year=year,
        employees=[
            SammenstillingEmployeeResponse(
                employee_id=item.employee_id,
                employee_name=item.employee_name,
                employee_number=item.employee_number,
                fnr_masked=item.fnr_masked,
                total_gross=item.total_gross,
                total_holiday_pay_payout=item.total_holiday_pay_payout,
                total_vacation_deduction=item.total_vacation_deduction,
                total_forskuddstrekk=item.total_forskuddstrekk,
                total_feriepenger_basis=item.total_feriepenger_basis,
                total_feriepenger_accrued=item.total_feriepenger_accrued,
                total_otp=item.total_otp,
                months_paid=item.months_paid,
            )
            for item in items
        ],
    )


@router.get(
    "/companies/{company_id}/amelding/sammenstilling/{employee_id}/pdf",
    openapi_extra=KEY_READ,
)
async def download_sammenstilling_pdf(
    employee_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int, Query(ge=2020, le=2100)],
) -> Response:
    """Download annual Sammenstillingsoppgave PDF for one employee.

    Produces the statutory employee summary (skatteforvaltningsloven § 7-12) for
    ``year`` with annual totals, active employments, and monthly breakdown. Per
    Norwegian GDPR rules, the PDF NEVER prints the employee's fødselsnummer and
    is NEVER password-protected with fødselsnummer. Needs ``ledger:read``; keys
    need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    pdf_bytes, filename = await service.render_sammenstilling_for_employee(
        db, company=context.company, year=year, employee_id=employee_id
    )
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=filename,
        fallback="sammenstillingsoppgave.pdf",
        extra_headers={"Cache-Control": "private, no-store"},
    )
