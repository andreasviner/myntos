"""Draft travel claim creation, editing, AutoPASS CSV import, and deletion."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import as_utc
from myntos.domain.ledger.chart import NO_VAT_CODE, TRAVEL_NON_REPORTABLE_ACCOUNT
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.lonn.errors import EmployeeNotFoundError
from myntos.domain.lonn.models import Employee
from myntos.domain.reise import autopass as autopass_parser
from myntos.domain.reise.errors import (
    ClaimNotDeletableError,
    ClaimNotEditableError,
    InvalidTravelClaimError,
)
from myntos.domain.reise.models import ClaimStatus, ClaimType, ItemKind, TravelClaim
from myntos.domain.reise.rates import DiettType, RateScheme

from ._common import (
    MAX_CLAIMANT_NAME,
    MAX_DESTINATION,
    MAX_PURPOSE,
    MAX_TITLE,
    AutopassImportResult,
    ClaimInput,
    ClaimItemInput,
    ClaimUpdateInput,
    _clean_text,
    _company_accounts,
)
from .items import _apply_totals, _build_item, _resolve_fx_item
from .queries import get_claim, get_claim_row


async def _next_claim_number(db: AsyncSession, company: Company) -> int:
    highest = await db.scalar(
        select(func.max(TravelClaim.claim_number)).where(TravelClaim.company_id == company.id)
    )
    return int(highest or 0) + 1


async def _resolve_employee_id(
    db: AsyncSession, company: Company, employee_id: int | None
) -> int | None:
    if employee_id is None:
        return None
    found = await db.scalar(
        select(Employee.id).where(Employee.id == employee_id, Employee.company_id == company.id)
    )
    if found is None:
        raise EmployeeNotFoundError("finner ikke den ansatte i dette selskapet")
    return int(found)


async def create_claim(
    db: AsyncSession,
    *,
    company: Company,
    data: ClaimInput,
    created_by_user_id: int | None,
) -> TravelClaim:
    """Create a new draft travel claim, outlay report, or ENK kjørebok."""
    claimant = _clean_text(
        data.claimant_name, field="navn på innsender", max_len=MAX_CLAIMANT_NAME, required=True
    )
    title = _clean_text(data.title, field="tittel", max_len=MAX_TITLE, required=True)
    purpose = _clean_text(data.purpose, field="formål", max_len=MAX_PURPOSE, required=False)
    destination = _clean_text(
        data.destination, field="reisemål", max_len=MAX_DESTINATION, required=False
    )
    assert claimant is not None and title is not None  # noqa: S101

    if data.departure_at and data.return_at and as_utc(data.return_at) < as_utc(data.departure_at):
        raise InvalidTravelClaimError("hjemkomsttidspunkt kan ikke være før avreisetidspunkt")
    if not data.items:
        raise InvalidTravelClaimError("kravet må ha minst en linje")

    resolved_employee_id = await _resolve_employee_id(db, company, data.employee_id)
    if resolved_employee_id is not None and data.claim_type is ClaimType.KJOREBOK:
        raise InvalidTravelClaimError("ENK kjørebok kan ikke kobles til en ansatt i lønn")

    accounts = await _company_accounts(db, company)
    resolved_items = [await _resolve_fx_item(item_in) for item_in in data.items]
    built_items = [
        _build_item(
            company=company,
            claim_type=data.claim_type,
            rate_scheme=data.rate_scheme,
            claim_purpose=purpose,
            line_no=idx,
            item=item_in,
            accounts=accounts,
        )
        for idx, item_in in enumerate(resolved_items, start=1)
    ]

    claim = TravelClaim(
        company_id=company.id,
        claim_number=await _next_claim_number(db, company),
        claim_type=data.claim_type.value,
        status=ClaimStatus.UTKAST.value,
        employee_id=resolved_employee_id,
        claimant_name=claimant,
        title=title,
        purpose=purpose,
        departure_at=data.departure_at,
        return_at=data.return_at,
        destination=destination,
        rate_scheme=data.rate_scheme.value,
        created_by_user_id=created_by_user_id,
    )
    claim.items = built_items
    _apply_totals(claim, built_items)
    db.add(claim)
    await db.flush()
    return claim


async def update_claim(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    data: ClaimUpdateInput,
) -> TravelClaim:
    """Edit a draft (utkast) travel claim and recompute its totals."""
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.status != ClaimStatus.UTKAST.value:
        raise ClaimNotEditableError(
            "bare utkast kan endres. Et godkjent eller bokført krav må ikke endres direkte"
        )
    # Prevent four-eyes approval bypass: once a draft claim is submitted to
    # attestering, editing its lines or amount would let the claimant inflate
    # the claim after rules were evaluated or step-1 was signed.
    from myntos.domain.attestering.models import (
        AttesteringRequest,
        DocumentKind,
        RequestStatus,
    )

    open_approval = await db.scalar(
        select(AttesteringRequest.id).where(
            AttesteringRequest.company_id == company.id,
            AttesteringRequest.document_kind == DocumentKind.REISE.value,
            AttesteringRequest.document_id == claim.id,
            AttesteringRequest.status.in_(
                (RequestStatus.VENTER.value, RequestStatus.DELVIS_GODKJENT.value)
            ),
        )
    )
    if open_approval is not None:
        raise ClaimNotEditableError(
            "kravet ligger til attestering og kan ikke endres før forespørselen er trukket tilbake "
            "eller avvist"
        )

    if data.claimant_name is not None:
        cleaned = _clean_text(
            data.claimant_name,
            field="navn på innsender",
            max_len=MAX_CLAIMANT_NAME,
            required=True,
        )
        assert cleaned is not None  # noqa: S101
        claim.claimant_name = cleaned
    if data.clear_employee_id:
        claim.employee_id = None
    elif data.employee_id is not None:
        if ClaimType(claim.claim_type) is ClaimType.KJOREBOK:
            raise InvalidTravelClaimError("ENK kjørebok kan ikke kobles til en ansatt i lønn")
        claim.employee_id = await _resolve_employee_id(db, company, data.employee_id)
    if data.title is not None:
        cleaned = _clean_text(data.title, field="tittel", max_len=MAX_TITLE, required=True)
        assert cleaned is not None  # noqa: S101
        claim.title = cleaned
    if data.clear_purpose:
        claim.purpose = None
    elif data.purpose is not None:
        claim.purpose = _clean_text(
            data.purpose, field="formål", max_len=MAX_PURPOSE, required=False
        )
    if data.clear_departure_at:
        claim.departure_at = None
    elif data.departure_at is not None:
        claim.departure_at = data.departure_at
    if data.clear_return_at:
        claim.return_at = None
    elif data.return_at is not None:
        claim.return_at = data.return_at
    if data.clear_destination:
        claim.destination = None
    elif data.destination is not None:
        claim.destination = _clean_text(
            data.destination, field="reisemål", max_len=MAX_DESTINATION, required=False
        )
    if (
        claim.departure_at
        and claim.return_at
        and as_utc(claim.return_at) < as_utc(claim.departure_at)
    ):
        raise InvalidTravelClaimError("hjemkomsttidspunkt kan ikke være før avreisetidspunkt")

    new_scheme = data.rate_scheme or RateScheme(claim.rate_scheme)
    claim.rate_scheme = new_scheme.value

    if data.items is not None:
        if not data.items:
            raise InvalidTravelClaimError("kravet må ha minst en linje")
        accounts = await _company_accounts(db, company)
        resolved_items = [await _resolve_fx_item(item_in) for item_in in data.items]
        claim.items.clear()
        await db.flush()
        rebuilt = [
            _build_item(
                company=company,
                claim_type=ClaimType(claim.claim_type),
                rate_scheme=new_scheme,
                claim_purpose=claim.purpose,
                line_no=idx,
                item=item_in,
                accounts=accounts,
            )
            for idx, item_in in enumerate(resolved_items, start=1)
        ]
        claim.items = rebuilt
        _apply_totals(claim, rebuilt)
    elif data.rate_scheme is not None:
        # Rate scheme changed without sending new items: recalculate existing items.
        accounts = await _company_accounts(db, company)
        existing_inputs = [
            ClaimItemInput(
                item_kind=ItemKind(existing.item_kind),
                occurred_on=existing.occurred_on,
                description=existing.description,
                from_place=existing.from_place,
                to_place=existing.to_place,
                vehicle_reg=existing.vehicle_reg,
                km=existing.km,
                passengers=existing.passengers,
                trailer=existing.trailer,
                off_road=existing.off_road,
                diett_type=DiettType(existing.diett_type) if existing.diett_type else None,
                country_code=existing.country_code,
                quantity=existing.quantity,
                breakfast_covered=existing.breakfast_covered,
                lunch_covered=existing.lunch_covered,
                dinner_covered=existing.dinner_covered,
                gross_amount=existing.gross_amount,
                currency=existing.currency,
                foreign_amount=existing.foreign_amount,
                exchange_rate=existing.exchange_rate,
                tax_code=existing.tax_code,
                account_number=existing.account_number,
            )
            for existing in claim.items
        ]
        claim.items.clear()
        await db.flush()
        rebuilt = [
            _build_item(
                company=company,
                claim_type=ClaimType(claim.claim_type),
                rate_scheme=new_scheme,
                claim_purpose=claim.purpose,
                line_no=idx,
                item=item_in,
                accounts=accounts,
            )
            for idx, item_in in enumerate(existing_inputs, start=1)
        ]
        claim.items = rebuilt
        _apply_totals(claim, rebuilt)

    await db.flush()
    return claim


async def import_autopass_csv(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    content: bytes,
) -> AutopassImportResult:
    """Parse an AutoPASS / Fremtind / Flyt / bompenger CSV and append outlays to a draft claim."""
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.status != ClaimStatus.UTKAST.value:
        raise ClaimNotEditableError(
            "bare utkast kan motta AutoPASS-import. Et godkjent eller bokført krav kan ikke endres"
        )
    if ClaimType(claim.claim_type) is ClaimType.KJOREBOK:
        raise InvalidTravelClaimError(
            "ENK kjørebok inneholder bare kjørelinjer. Opprett en reiseregning eller "
            "utleggsrapport for å importere AutoPASS-bompenger"
        )

    parsed = autopass_parser.parse_autopass_csv(content)
    accounts = await _company_accounts(db, company)
    next_line_no = max((item.line_no for item in claim.items), default=0) + 1
    added_amount = ZERO

    for offset, row in enumerate(parsed.rows):
        built = _build_item(
            company=company,
            claim_type=ClaimType(claim.claim_type),
            rate_scheme=RateScheme(claim.rate_scheme),
            claim_purpose=claim.purpose,
            line_no=next_line_no + offset,
            item=ClaimItemInput(
                item_kind=ItemKind.UTLEGG,
                occurred_on=row.occurred_on,
                description=row.description,
                gross_amount=row.amount,
                currency="NOK",
                tax_code=NO_VAT_CODE,
                account_number=TRAVEL_NON_REPORTABLE_ACCOUNT,
            ),
            accounts=accounts,
        )
        claim.items.append(built)
        added_amount += built.gross_amount

    _apply_totals(claim, claim.items)
    await db.flush()
    view = await get_claim(db, company=company, claim_id=claim.id)
    return AutopassImportResult(
        claim_id=claim.id,
        imported_count=len(parsed.rows),
        skipped_count=parsed.skipped_count,
        added_amount=added_amount.quantize(ORE),
        warnings=parsed.warnings,
        claim=view,
    )


async def delete_claim(db: AsyncSession, *, company: Company, claim_id: int) -> None:
    """Delete an unposted claim (utkast or godkjent); refuse posted/paid/reversed."""
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.payroll_run_id is not None:
        raise ClaimNotDeletableError(
            "kravet er koblet til en lønnskjøring og kan ikke slettes. Slett eller reverser "
            "lønnskjøringen først"
        )
    if claim.status not in (ClaimStatus.UTKAST.value, ClaimStatus.GODKJENT.value):
        raise ClaimNotDeletableError(
            "et bokført, utbetalt eller reversert krav kan ikke slettes (bokføringsloven). "
            "Bruk reversering hvis bokføringen var feil"
        )
    await db.delete(claim)
    await db.flush()
