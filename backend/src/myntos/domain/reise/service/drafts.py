"""Draft travel claim creation, editing, AutoPASS CSV import, and deletion."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import as_utc
from myntos.db.session import release_db_before_io
from myntos.domain.ledger.chart import NO_VAT_CODE, TRAVEL_NON_REPORTABLE_ACCOUNT
from myntos.domain.ledger.errors import CompanyNotFoundError, InvalidAmountError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.lonn.service import employees as lonn_employees
from myntos.domain.oppgjor.common import load_accounts_by_number as _company_accounts
from myntos.domain.reise import autopass as autopass_parser
from myntos.domain.reise.errors import (
    ClaimNotDeletableError,
    ClaimNotEditableError,
    InvalidTravelClaimError,
)
from myntos.domain.reise.models import (
    ClaimStatus,
    ClaimType,
    ItemKind,
    TrackingSource,
    TravelClaim,
)
from myntos.domain.reise.rates import DiettType, RateScheme
from myntos.domain.timer.models import Project

from ._common import (
    MAX_CLAIMANT_NAME,
    MAX_DESCRIPTION,
    MAX_DESTINATION,
    MAX_PLACE,
    MAX_PURPOSE,
    MAX_TITLE,
    AppendTripInput,
    AutopassImportResult,
    ClaimInput,
    ClaimItemInput,
    ClaimUpdateInput,
    _check_positive_money,
    _clean_text,
    _is_valid_pg_int32,
    _normalize_utc,
    _reload_open_company,
    is_enk,
)
from ._common import (
    _has_open_attestering as _has_open_attestering,
)
from .items import (
    _apply_totals,
    _build_item,
    _fx_lookup_pairs,
    _resolve_fx_item,
    prefetch_fx_rates,
)
from .queries import _claim_query, get_claim, get_claim_row

_NB_MONTHS = (
    "",
    "januar",
    "februar",
    "mars",
    "april",
    "mai",
    "juni",
    "juli",
    "august",
    "september",
    "oktober",
    "november",
    "desember",
)


async def _validate_project_ids(
    db: AsyncSession, company: Company, items: tuple[ClaimItemInput, ...]
) -> None:
    """Verify every optional ``project_id`` belongs to ``company.id``."""
    project_ids = {item.project_id for item in items if item.project_id is not None}
    if not project_ids:
        return
    if any(not _is_valid_pg_int32(pid) for pid in project_ids):
        raise InvalidTravelClaimError("valgt prosjekt finnes ikke i dette selskapet")
    found = set(
        await db.scalars(
            select(Project.id).where(Project.company_id == company.id, Project.id.in_(project_ids))
        )
    )
    if found != project_ids:
        raise InvalidTravelClaimError("valgt prosjekt finnes ikke i dette selskapet")


async def _next_claim_number(db: AsyncSession, company: Company) -> int:
    locked = await db.scalar(
        select(Company.id)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
    )
    if locked is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    highest = await db.scalar(
        select(func.max(TravelClaim.claim_number)).where(TravelClaim.company_id == company.id)
    )
    return int(highest or 0) + 1


_resolve_employee_id = lonn_employees.resolve_employee_id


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

    departure_at = _normalize_utc(data.departure_at)
    return_at = _normalize_utc(data.return_at)
    if departure_at and return_at and return_at < departure_at:
        raise InvalidTravelClaimError("hjemkomsttidspunkt kan ikke være før avreisetidspunkt")
    if not data.items:
        raise InvalidTravelClaimError("kravet må ha minst en linje")

    resolved_employee_id = await _resolve_employee_id(db, company, data.employee_id)
    if resolved_employee_id is not None and data.claim_type is ClaimType.KJOREBOK:
        raise InvalidTravelClaimError("ENK kjørebok kan ikke kobles til en ansatt i lønn")

    await _validate_project_ids(db, company, data.items)
    prefetched_rates = None
    if _fx_lookup_pairs(data.items):
        # Release the read transaction before Norges Bank HTTP so no pooled DB
        # connection sits idle-in-transaction during external FX lookups.
        await release_db_before_io(db)
        prefetched_rates = await prefetch_fx_rates(data.items)
        # Re-read Company with populate_existing=True and re-verify FKs after
        # I/O so concurrent closure, VAT edits, or deletions never slip through.
        company = await _reload_open_company(db, company)
        resolved_employee_id = await _resolve_employee_id(db, company, data.employee_id)
        await _validate_project_ids(db, company, data.items)
    accounts = await _company_accounts(db, company)
    resolved_items = [
        await _resolve_fx_item(item_in, prefetched_rates=prefetched_rates) for item_in in data.items
    ]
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
        departure_at=departure_at,
        return_at=return_at,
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
    prefetched_rates = None
    if data.items is not None:
        if not data.items:
            raise InvalidTravelClaimError("kravet må ha minst en linje")
        if _fx_lookup_pairs(data.items):
            # Pre-check editability unlocked and release the DB connection before
            # Norges Bank HTTP so TravelClaim FOR UPDATE is never held across I/O.
            pre_claim = await get_claim_row(db, company=company, claim_id=claim_id)
            if pre_claim.payroll_run_id is not None or pre_claim.status != ClaimStatus.UTKAST.value:
                raise ClaimNotEditableError(
                    "bare utkast kan endres. Et godkjent eller bokført krav må ikke endres direkte"
                )
            if await _has_open_attestering(db, company, pre_claim.id):
                raise ClaimNotEditableError(
                    "kravet ligger til attestering og kan ikke endres før forespørselen er trukket "
                    "tilbake eller avvist"
                )
            await release_db_before_io(db)
            prefetched_rates = await prefetch_fx_rates(data.items)
            company = await _reload_open_company(db, company)

    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.payroll_run_id is not None or claim.status != ClaimStatus.UTKAST.value:
        raise ClaimNotEditableError(
            "bare utkast kan endres. Et godkjent eller bokført krav må ikke endres direkte"
        )
    if await _has_open_attestering(db, company, claim.id):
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
        claim.departure_at = _normalize_utc(data.departure_at)
    if data.clear_return_at:
        claim.return_at = None
    elif data.return_at is not None:
        claim.return_at = _normalize_utc(data.return_at)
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
        await _validate_project_ids(db, company, data.items)
        accounts = await _company_accounts(db, company)
        resolved_items = [
            await _resolve_fx_item(item_in, prefetched_rates=prefetched_rates)
            for item_in in data.items
        ]
        # Validate and build all replacement items BEFORE clearing existing items
        # so an error never leaves claim.items empty inside the active session.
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
        _apply_totals(claim, rebuilt)
        claim.items.clear()
        await db.flush()
        claim.items = rebuilt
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
                started_at=existing.started_at,
                ended_at=existing.ended_at,
                odometer_start=existing.odometer_start,
                odometer_end=existing.odometer_end,
                tracking_source=TrackingSource(existing.tracking_source),
                project_id=existing.project_id,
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
        _apply_totals(claim, rebuilt)
        claim.items.clear()
        await db.flush()
        claim.items = rebuilt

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
    company = await _reload_open_company(db, company)
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.payroll_run_id is not None or claim.status != ClaimStatus.UTKAST.value:
        raise ClaimNotEditableError(
            "bare utkast kan motta AutoPASS-import. Et godkjent eller bokført krav kan ikke endres"
        )
    if await _has_open_attestering(db, company, claim.id):
        raise ClaimNotEditableError(
            "kravet ligger til attestering og kan ikke endres før forespørselen er trukket "
            "tilbake eller avvist"
        )
    if ClaimType(claim.claim_type) is ClaimType.KJOREBOK:
        raise InvalidTravelClaimError(
            "ENK kjørebok inneholder bare kjørelinjer. Opprett en reiseregning eller "
            "utleggsrapport for å importere AutoPASS-bompenger"
        )

    parsed = autopass_parser.parse_autopass_csv(content)
    if len(claim.items) + len(parsed.rows) > autopass_parser.MAX_AUTOPASS_CSV_ROWS:
        raise InvalidTravelClaimError(
            f"AutoPASS CSV-filen inneholder mer enn {autopass_parser.MAX_AUTOPASS_CSV_ROWS} "
            "rader. Del opp filen i mindre perioder før import"
        )
    accounts = await _company_accounts(db, company)
    next_line_no = max((item.line_no for item in claim.items), default=0) + 1
    new_items = [
        _build_item(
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
        for offset, row in enumerate(parsed.rows)
    ]
    added_amount = sum((item.gross_amount for item in new_items), start=ZERO)
    _apply_totals(claim, [*claim.items, *new_items])
    claim.items.extend(new_items)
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


async def append_kjoring_trip(
    db: AsyncSession,
    *,
    company: Company,
    data: AppendTripInput,
    created_by_user_id: int | None,
) -> TravelClaim:
    """Append one business drive (GPS or manual) to a monthly ENK draft or create an AS draft.

    - For ENK when ``claim_id`` is omitted: locates the newest open ``utkast``
      ``kjorebok`` titled ``Kjørebok - <måned> <år>`` (skipping claims under
      attestering) and appends the trip line, or creates that monthly draft.
    - For AS when ``claim_id`` is omitted: creates a new ``utkast``
      ``reiseregning`` (plus an optional VAT-free toll outlay line on 7140 when
      ``toll_amount`` > 0).
    - When ``claim_id`` is provided: appends the trip line to that specific
      ``utkast`` ``kjorebok`` or ``reiseregning`` (refused if locked or wrong
      claim type).
    """
    company_is_enk = is_enk(company)
    claimant_name = _clean_text(
        data.claimant_name,
        field="navn på innsender",
        max_len=MAX_CLAIMANT_NAME,
        required=True,
    )
    from_place = _clean_text(data.from_place, field="fra-adresse", max_len=MAX_PLACE, required=True)
    to_place = _clean_text(data.to_place, field="til-adresse", max_len=MAX_PLACE, required=True)
    purpose = _clean_text(data.purpose, field="formål", max_len=MAX_DESCRIPTION, required=True)
    assert claimant_name is not None and from_place is not None  # noqa: S101
    assert to_place is not None and purpose is not None  # noqa: S101

    toll_amount: Decimal | None = None
    if data.toll_amount is not None:
        if not isinstance(data.toll_amount, Decimal) or not data.toll_amount.is_finite():
            raise InvalidAmountError("bompenger må være et gyldig desimaltall")
        if data.toll_amount < ZERO:
            raise InvalidAmountError("bompenger kan ikke være negativt")
        if data.toll_amount > ZERO:
            toll_amount = _check_positive_money(data.toll_amount, field="bompenger")

    trip_item = ClaimItemInput(
        item_kind=ItemKind.KJORING,
        occurred_on=data.occurred_on,
        description=purpose,
        from_place=from_place,
        to_place=to_place,
        vehicle_reg=data.vehicle_reg,
        km=data.km,
        started_at=data.started_at,
        ended_at=data.ended_at,
        odometer_start=data.odometer_start,
        odometer_end=data.odometer_end,
        tracking_source=data.tracking_source,
        project_id=data.project_id,
        passengers=data.passengers,
        trailer=data.trailer,
        off_road=data.off_road,
    )
    items_to_add: list[ClaimItemInput] = [trip_item]
    if toll_amount is not None:
        if company_is_enk and data.claim_id is None:
            raise InvalidTravelClaimError(
                "ENK kjørebok inneholder bare kjørelinjer. Før bompenger som eget utlegg."
            )
        toll_desc = f"Bompenger ({from_place} - {to_place})"[:MAX_TITLE]
        items_to_add.append(
            ClaimItemInput(
                item_kind=ItemKind.UTLEGG,
                occurred_on=data.occurred_on,
                description=toll_desc,
                gross_amount=toll_amount,
                currency="NOK",
                tax_code=NO_VAT_CODE,
                account_number=TRAVEL_NON_REPORTABLE_ACCOUNT,
                project_id=data.project_id,
            )
        )
    await _validate_project_ids(db, company, tuple(items_to_add))

    if data.claim_id is not None:
        claim = await get_claim_row(db, company=company, claim_id=data.claim_id, for_update=True)
        if claim.payroll_run_id is not None or claim.status != ClaimStatus.UTKAST.value:
            raise ClaimNotEditableError(
                "bare utkast kan endres. Et godkjent eller bokført krav må ikke endres direkte"
            )
        if await _has_open_attestering(db, company, claim.id):
            raise ClaimNotEditableError(
                "kravet ligger til attestering og kan ikke endres før forespørselen er trukket "
                "tilbake eller avvist"
            )
        claim_type = ClaimType(claim.claim_type)
        if claim_type is ClaimType.UTLEGG:
            raise InvalidTravelClaimError(
                "en utleggsrapport kan bare inneholde utleggslinjer (item_kind='utlegg'). "
                "Bruk reiseregning når kjøring eller diett inngår"
            )
        accounts = await _company_accounts(db, company)
        next_line_no = max((item.line_no for item in claim.items), default=0) + 1
        new_items = [
            _build_item(
                company=company,
                claim_type=claim_type,
                rate_scheme=RateScheme(claim.rate_scheme),
                claim_purpose=claim.purpose,
                line_no=next_line_no + offset,
                item=item_in,
                accounts=accounts,
            )
            for offset, item_in in enumerate(items_to_add)
        ]
        _apply_totals(claim, [*claim.items, *new_items])
        claim.items.extend(new_items)
        await db.flush()
        return claim

    if company_is_enk:
        if data.employee_id is not None:
            raise InvalidTravelClaimError("ENK kjørebok kan ikke kobles til en ansatt i lønn")
        if data.rate_scheme is not RateScheme.SKATTEETATEN_TREKKFRI:
            raise InvalidTravelClaimError(
                "kjørebok for ENK bruker alltid Skatteetatens sats (3,50 kr/km pluss "
                "skattefrie tillegg), ikke statens reiseregulativ"
            )
        # Lock Company before TravelClaim and order TravelClaim ASC so ENK trip
        # logging follows the same lock order as payroll drafts (Company -> TravelClaim ASC).
        locked_company = await db.scalar(
            select(Company.id)
            .where(Company.id == company.id, Company.closed_at.is_(None))
            .with_for_update()
        )
        if locked_company is None:
            raise CompanyNotFoundError("finner ikke selskapet")
        month_name = _NB_MONTHS[data.occurred_on.month]
        monthly_title = f"Kjørebok - {month_name} {data.occurred_on.year}"
        existing_rows = list(
            await db.scalars(
                _claim_query()
                .where(
                    TravelClaim.company_id == company.id,
                    TravelClaim.claim_type == ClaimType.KJOREBOK.value,
                    TravelClaim.status == ClaimStatus.UTKAST.value,
                    TravelClaim.payroll_run_id.is_(None),
                    TravelClaim.title == monthly_title,
                )
                .order_by(TravelClaim.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        for existing in reversed(existing_rows):
            if not await _has_open_attestering(db, company, existing.id):
                accounts = await _company_accounts(db, company)
                next_line_no = max((item.line_no for item in existing.items), default=0) + 1
                built = _build_item(
                    company=company,
                    claim_type=ClaimType.KJOREBOK,
                    rate_scheme=RateScheme.SKATTEETATEN_TREKKFRI,
                    claim_purpose=existing.purpose or purpose,
                    line_no=next_line_no,
                    item=trip_item,
                    accounts=accounts,
                )
                _apply_totals(existing, [*existing.items, built])
                existing.items.append(built)
                await db.flush()
                return existing

        return await create_claim(
            db,
            company=company,
            data=ClaimInput(
                claim_type=ClaimType.KJOREBOK,
                claimant_name=data.claimant_name,
                title=monthly_title,
                purpose=purpose,
                rate_scheme=RateScheme.SKATTEETATEN_TREKKFRI,
                items=(trip_item,),
            ),
            created_by_user_id=created_by_user_id,
        )

    trip_title = f"Kjøring: {from_place} - {to_place}"[:MAX_TITLE]
    return await create_claim(
        db,
        company=company,
        data=ClaimInput(
            claim_type=ClaimType.REISEREGNING,
            claimant_name=data.claimant_name,
            employee_id=data.employee_id,
            title=trip_title,
            purpose=purpose,
            departure_at=data.started_at,
            return_at=data.ended_at,
            destination=to_place[:MAX_DESTINATION],
            rate_scheme=data.rate_scheme,
            items=tuple(items_to_add),
        ),
        created_by_user_id=created_by_user_id,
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
    if await _has_open_attestering(db, company, claim.id):
        raise ClaimNotDeletableError(
            "kravet ligger til attestering og kan ikke slettes før forespørselen er trukket "
            "tilbake eller avvist"
        )
    await db.delete(claim)
    await db.flush()
