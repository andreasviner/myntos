"""Aksjeeierbok year overview, share classes, shareholders, and corporate events routes."""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from myntos.aksjonaer import compute, register_prefill, service
from myntos.aksjonaer.codes import mask_national_id
from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_write,
)
from myntos.core.clock import as_utc
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger import service as ledger_service
from myntos.integrations.altinn import systemregister

from .helpers import (
    _call_today,
    _codes_response,
    _contact_role_default,
    _default_year,
    _event_response,
    _filing_response,
    _finding,
    _holdings_by_holder,
    _PgIdPath,
    _register_prefill_response,
    _share_class_response,
    _shareholder_response,
    _snapshot,
    _snapshot_str,
    _YearQuery,
    is_submission_available,
)
from .schemas import (
    AksjonaerYearResponse,
    BookedDividendHintResponse,
    CreateShareClassBody,
    CreateShareEventBody,
    CreateShareholderBody,
    ShareClassResponse,
    ShareClassYearResponse,
    ShareEventResponse,
    ShareholderHoldingResponse,
    ShareholderResponse,
    UpdateShareClassBody,
    UpdateShareholderBody,
)

router = APIRouter(tags=["aksjonaer"])


# --- Year overview ----------------------------------------------------------------


@router.get("/companies/{company_id}/aksjonaer", openapi_extra=KEY_READ)
async def get_aksjonaer_year(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    aar: _YearQuery = None,
) -> AksjonaerYearResponse:
    """Read the company's aksjeeierbok and computed RF-1086 statement for one income year.

    Returns every share class with its opening (01.01) and closing (31.12)
    share count, par value, share capital, paid-in capital and paid-in premium,
    every shareholder with opening/closing share count, ownership percentage
    and dividends (national IDs are masked as ``DDMMYY *****``), all corporate
    and transfer events in ``aar``, a cross-check against ledger account 2000
    (Aksjekapital), all pre-flight findings (``feil`` blocks submission;
    ``merknad`` is advisory), Altinn 3 systembruker readiness, past RF-1086
    filings for the year, cached Brønnøysundregistrene prefill data
    (``register_prefill`` with registered share capital, share count, derived
    par value, founding date, and active board/management role candidates),
    auto-filled contact defaults (email, name, role from Enhetsregisteret, and
    phone), and resolved AS dividends from ``/laan/`` decided in ``aar``
    (``booked_dividends``) so they can be pre-filled into RF-1086.

    ``aar`` defaults to last year in January through June (for the 31 January
    deadline) and the current year from July through December. Needs
    ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    year = aar if aar is not None else _default_year(_call_today())

    classes = await service.list_share_classes(db, company)
    shareholders = await service.list_shareholders(db, company)
    ledger_cap = await service.ledger_share_capital_for_year(db, company, year)
    filings = await service.list_filings(db, company, year=year)
    prev_email, prev_name = await service.latest_filing_contact(db, company)
    booked_dividends = await service.list_booked_dividends_for_year(db, company, year)
    sysuser = await systemuser_service.approved_for_resource(
        db, company, systemregister.AKSJONAERREGISTER_RESOURCE
    )
    snapshot = await ledger_service.get_register_snapshot(db, company=company)
    built_prefill = (
        register_prefill.build_register_prefill(
            unit=snapshot.unit,
            roles=snapshot.roles,
            fetched_at=as_utc(snapshot.fetched_at),
            year=year,
        )
        if snapshot is not None
        else None
    )
    reg_prefill = _register_prefill_response(built_prefill) if built_prefill is not None else None

    snapshot_unit = snapshot.unit if snapshot is not None else None
    contact_email_default = (
        company.email or prev_email or user.email or _snapshot_str(snapshot_unit, "email") or ""
    ).strip() or None
    contact_name_default = (user.full_name or prev_name or "").strip() or None
    contact_role_default = _contact_role_default(contact_name_default, built_prefill)
    contact_phone_default = (
        company.phone or _snapshot_str(snapshot_unit, "mobile", "phone") or ""
    ).strip()[:30] or None
    computed = compute.compute_year(
        company=company,
        year=year,
        share_classes=classes,
        shareholders=shareholders,
        contact_email=contact_email_default,
        ledger_share_capital=ledger_cap,
    )

    holdings_map = _holdings_by_holder(classes)
    holder_names = {h.id: h.name for h in shareholders}

    year_events: list[ShareEventResponse] = []
    class_responses: list[ShareClassYearResponse] = []
    for csc in computed.classes:
        sc = csc.share_class
        for ev, _, _ in csc.year_events:
            year_events.append(
                _event_response(ev, share_class_code=sc.code, holder_names=holder_names)
            )
        class_responses.append(
            ShareClassYearResponse(
                id=sc.id,
                company_id=sc.company_id,
                code=sc.code,
                name=sc.name,
                isin=sc.isin,
                opening_year=sc.opening_year,
                opening_shares=sc.opening_shares,
                opening_par_value=sc.opening_par_value,
                opening_share_capital=sc.opening_share_capital,
                opening_paid_in_capital=sc.opening_paid_in_capital,
                opening_paid_in_premium=sc.opening_paid_in_premium,
                opening=_snapshot(csc.opening),
                closing=_snapshot(csc.closing),
                liquidated=csc.liquidated,
                blocked=csc.blocked,
                findings=[_finding(f) for f in csc.findings],
                shareholders=[
                    ShareholderHoldingResponse(
                        shareholder_id=hs.shareholder.id,
                        kind=hs.shareholder.kind,
                        name=hs.shareholder.name,
                        national_id_masked=mask_national_id(hs.shareholder.national_id),
                        has_national_id=bool(hs.shareholder.national_id),
                        orgnr=hs.shareholder.orgnr,
                        foreign_id=hs.shareholder.foreign_id,
                        country_code=hs.shareholder.country_code,
                        is_own_shares=hs.shareholder.is_own_shares,
                        opening_shares=hs.opening_shares,
                        closing_shares=hs.closing_shares,
                        ownership_percent=hs.ownership_percent,
                        dividends_total=hs.dividends_total,
                    )
                    for hs in csc.shareholders
                ],
            )
        )

    year_events.sort(key=lambda e: (e.event_date, e.id))

    return AksjonaerYearResponse(
        company_id=company.id,
        company_name=company.name,
        orgnr=company.orgnr,
        organisation_form=company.organisation_form,
        year=year,
        submission_available=is_submission_available() and not company.is_test,
        systembruker_approved=sysuser is not None,
        contact_email_default=contact_email_default,
        contact_name_default=contact_name_default,
        contact_role_default=contact_role_default,
        contact_phone_default=contact_phone_default,
        company_opening_capital=computed.company_opening_capital,
        company_closing_capital=computed.company_closing_capital,
        ledger_share_capital=computed.ledger_share_capital,
        classes=class_responses,
        shareholders=[_shareholder_response(h, holdings_map) for h in shareholders],
        events=year_events,
        findings=[_finding(f) for f in computed.findings],
        blocked=computed.blocked,
        filings=[_filing_response(f) for f in filings],
        codes=_codes_response(),
        register_prefill=reg_prefill,
        booked_dividends=[
            BookedDividendHintResponse(
                id=d.id,
                decision_date=d.decision_date,
                fiscal_year=d.fiscal_year,
                kind=d.kind,
                total_amount=d.total_amount,
                notes=d.notes,
            )
            for d in booked_dividends
        ],
    )


# --- Share classes ----------------------------------------------------------------


@router.post(
    "/companies/{company_id}/aksjonaer/aksjeklasser",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette en aksjeklasse"),
)
async def create_share_class(
    body: CreateShareClassBody,
    context: CurrentCompany,
    db: DbSession,
) -> ShareClassResponse:
    """Create a share class (aksjeklasse) in the company's aksjeeierbok.

    ``code`` follows Skatteetaten's ``KodelisteAksjeklasse`` (``01`` Ordinære
    aksjer through ``13`` J-aksjer). Most Norwegian AS companies have a single
    class ``01``. If the company existed before the first year recorded in
    Myntos, supply ``opening_year`` (e.g. ``2025`` for opening balances on
    01.01.2026) together with ``opening_shares``, ``opening_par_value``,
    ``opening_share_capital``, ``opening_paid_in_capital``, and
    ``opening_paid_in_premium``.

    Refusals: 409 ``duplicate_share_class`` if ``code`` already exists; 422
    ``invalid_aksjonaer_data``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    sc = await service.create_share_class(
        db,
        company=context.company,
        code=body.code,
        name=body.name,
        isin=body.isin,
        opening_year=body.opening_year,
        opening_shares=body.opening_shares,
        opening_par_value=body.opening_par_value,
        opening_share_capital=body.opening_share_capital,
        opening_paid_in_capital=body.opening_paid_in_capital,
        opening_paid_in_premium=body.opening_paid_in_premium,
    )
    return _share_class_response(sc)


@router.patch(
    "/companies/{company_id}/aksjonaer/aksjeklasser/{share_class_id}",
    openapi_extra=key_write("oppdatere en aksjeklasse"),
)
async def update_share_class(
    share_class_id: _PgIdPath,
    body: UpdateShareClassBody,
    context: CurrentCompany,
    db: DbSession,
) -> ShareClassResponse:
    """Update a share class's name, ISIN, or opening capital figures.

    ``opening_year`` names the prior year whose 31.12 closing balance is used
    as the 01.01 opening balance of ``opening_year + 1`` (for example ``2025``
    for 01.01.2026). Pass ``"opening_year": null`` (or ``clear_opening_year:
    true``) to clear it when recording history from ``stiftelse``; omit the
    field to leave it unchanged. The same applies to ``isin``.

    Refusals: 404 ``share_class_not_found``; 422 ``invalid_aksjonaer_data``.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    clear_isin = body.clear_isin or ("isin" in body.model_fields_set and body.isin is None)
    clear_opening_year = body.clear_opening_year or (
        "opening_year" in body.model_fields_set and body.opening_year is None
    )
    sc = await service.update_share_class(
        db,
        company=context.company,
        share_class_id=share_class_id,
        name=body.name,
        isin=body.isin,
        clear_isin=clear_isin,
        opening_year=body.opening_year,
        clear_opening_year=clear_opening_year,
        opening_shares=body.opening_shares,
        opening_par_value=body.opening_par_value,
        opening_share_capital=body.opening_share_capital,
        opening_paid_in_capital=body.opening_paid_in_capital,
        opening_paid_in_premium=body.opening_paid_in_premium,
    )
    return _share_class_response(sc)


@router.delete(
    "/companies/{company_id}/aksjonaer/aksjeklasser/{share_class_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette en aksjeklasse"),
)
async def delete_share_class(
    share_class_id: _PgIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Delete a share class that has no events or RF-1086 filings.

    Refusals: 404 ``share_class_not_found``; 409 ``share_class_in_use``.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_share_class(db, company=context.company, share_class_id=share_class_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Shareholders -----------------------------------------------------------------


@router.post(
    "/companies/{company_id}/aksjonaer/aksjonaerer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("legge til en aksjonær i aksjeeierboken"),
)
async def create_shareholder(
    body: CreateShareholderBody,
    context: CurrentCompany,
    db: DbSession,
) -> ShareholderResponse:
    """Add a shareholder (aksjonær) to the company's aksjeeierbok.

    ``kind`` is ``person`` (Norwegian individual identified by 11-digit
    fødselsnummer or D-nummer, mod-11 validated), ``selskap`` (Norwegian
    company identified by 9-digit organisasjonsnummer), or ``utenlandsk``
    (foreign shareholder identified by Skatteetaten ``UTL`` + 9 digits, or
    name and ISO-2 ``country_code``). Optional ``opening_holdings`` maps
    ``share_class_id`` to the shareholder's opening share count.

    Refusals: 404 ``share_class_not_found``; 422 ``invalid_aksjonaer_data``.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    holder = await service.create_shareholder(
        db,
        company=context.company,
        kind=body.kind,
        name=body.name,
        national_id=body.national_id,
        orgnr=body.orgnr,
        foreign_id=body.foreign_id,
        address=body.address,
        postal_code=body.postal_code,
        city=body.city,
        country_code=body.country_code,
        email=body.email,
        is_own_shares=body.is_own_shares,
        opening_holdings=body.opening_holdings,
    )
    classes = await service.list_share_classes(db, context.company, populate_existing=True)
    return _shareholder_response(holder, _holdings_by_holder(classes))


@router.patch(
    "/companies/{company_id}/aksjonaer/aksjonaerer/{shareholder_id}",
    openapi_extra=key_write("oppdatere en aksjonær i aksjeeierboken"),
)
async def update_shareholder(
    shareholder_id: _PgIdPath,
    body: UpdateShareholderBody,
    context: CurrentCompany,
    db: DbSession,
) -> ShareholderResponse:
    """Update a shareholder's details, identifier, or opening share holdings.

    Omit ``national_id`` when editing other fields to preserve the stored
    fødselsnummer without re-entering it.

    Refusals: 404 ``shareholder_not_found`` or ``share_class_not_found``; 422
    ``invalid_aksjonaer_data``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    holder = await service.update_shareholder(
        db,
        company=context.company,
        shareholder_id=shareholder_id,
        kind=body.kind,
        name=body.name,
        national_id=body.national_id,
        orgnr=body.orgnr,
        foreign_id=body.foreign_id,
        address=body.address,
        postal_code=body.postal_code,
        city=body.city,
        country_code=body.country_code,
        email=body.email,
        is_own_shares=body.is_own_shares,
        opening_holdings=body.opening_holdings,
    )
    classes = await service.list_share_classes(db, context.company, populate_existing=True)
    return _shareholder_response(holder, _holdings_by_holder(classes))


@router.delete(
    "/companies/{company_id}/aksjonaer/aksjonaerer/{shareholder_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette en aksjonær fra aksjeeierboken"),
)
async def delete_shareholder(
    shareholder_id: _PgIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Delete a shareholder who does not appear on any recorded event.

    Refusals: 404 ``shareholder_not_found``; 409 ``shareholder_in_use``.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_shareholder(db, company=context.company, shareholder_id=shareholder_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Corporate & shareholder events ----------------------------------------------


@router.post(
    "/companies/{company_id}/aksjonaer/hendelser",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("registrere en aksjehendelse"),
)
async def create_share_event(
    body: CreateShareEventBody,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ShareEventResponse:
    """Record a corporate or shareholder event in the aksjeeierbok.

    Supported ``event_type`` values: ``stiftelse``, ``nyemisjon``,
    ``overdragelse``, ``utbytte``, ``splitt``, ``spleis``, ``fondsemisjon``,
    ``kapitalforhoyelse_palydende``, ``kapitalnedsettelse``, ``likvidasjon``,
    ``fusjon_tilgang``, ``fisjon_tilgang``, ``fusjon_avgang``,
    ``fisjon_avgang``, ``utfisjonering_palydende``, ``klasseendring``,
    ``tilbakebetaling_kapital``.
    Each per-shareholder entry in ``lines`` names a ``shareholder_id`` in the
    same company and its ``role`` (``mottaker`` or ``avgiver``), ``shares``,
    and optional ``amount``, ``paid_in_premium``, withholding tax, or
    continuity counterparty ID.

    Refusals: 404 ``share_class_not_found`` or ``shareholder_not_found``; 422
    ``invalid_aksjonaer_data``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    sc = await service.get_share_class(db, context.company, body.share_class_id)
    event = await service.create_event(
        db,
        company=context.company,
        share_class_id=body.share_class_id,
        event_type=body.event_type,
        subtype=body.subtype,
        event_date=body.event_date,
        description=body.description,
        total_shares=body.total_shares,
        par_value_after=body.par_value_after,
        total_amount=body.total_amount,
        premium_amount=body.premium_amount,
        amount_per_share=body.amount_per_share,
        details=body.details,
        lines=[
            service.EventLineInput(
                shareholder_id=line.shareholder_id,
                role=line.role,
                shares=line.shares,
                amount=line.amount,
                paid_in_premium=line.paid_in_premium,
                withholding_tax=line.withholding_tax,
                withholding_tax_rate=line.withholding_tax_rate,
                withholding_tax_country=line.withholding_tax_country,
                counterparty_national_id=line.counterparty_national_id,
                counterparty_orgnr=line.counterparty_orgnr,
            )
            for line in body.lines
        ],
        created_by_user_id=user.id,
    )
    holders = await service.list_shareholders(db, context.company)
    holder_names = {h.id: h.name for h in holders}
    return _event_response(event, share_class_code=sc.code, holder_names=holder_names)


@router.delete(
    "/companies/{company_id}/aksjonaer/hendelser/{event_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette en aksjehendelse"),
)
async def delete_share_event(
    event_id: _PgIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Delete a corporate or shareholder event from the aksjeeierbok.

    Refusals: 404 ``share_event_not_found``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_event(db, company=context.company, event_id=event_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
