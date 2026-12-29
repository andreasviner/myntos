"""Travel claim approval, ledger booking, payout, reversal, and receipt attachment."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import OSLO, as_utc, utc_now
from myntos.core.formatting import format_decimal as _fmt_dec
from myntos.core.formatting import format_kroner as _fmt_kr
from myntos.db.session import release_db_before_io
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import Attachment
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import kontoplan, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    EMPLOYEE_PAYABLES_ACCOUNT,
    ENK_PRIVATE_CAR_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    NO_VAT_CODE,
    PRIVATE_ACCOUNT,
    REISE_ACCOUNTS_BY_NUMBER,
    REISE_CLAIM_VOUCHER_TYPE,
    REISE_JOURNAL_DESCRIPTION,
    REISE_JOURNAL_ID,
    REISE_JOURNAL_TYPE,
    REISE_KJOREBOK_VOUCHER_TYPE,
    REISE_OUTLAY_VOUCHER_TYPE,
    REISE_PAYOUT_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    InactiveAccountError,
    InvalidAccountNumberError,
    TaxCodeNotAllowedError,
)
from myntos.domain.ledger.lookups import write_voucher_explanation as _write_explanation
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.oppgjor.common import load_accounts_by_number as _company_accounts
from myntos.domain.reise import rates as rate_rules
from myntos.domain.reise.errors import (
    ClaimNotApprovableError,
    ClaimNotBookableError,
    ClaimNotPayableError,
    ClaimNotReversibleError,
    InvalidTravelClaimError,
    TravelClaimNotFoundError,
)
from myntos.domain.reise.models import ClaimStatus, ClaimType, ItemKind, TravelClaim
from myntos.domain.reise.rates import LATEST_CONFIRMED_YEAR
from myntos.storage.base import DocumentStorage

from ._common import (
    MAX_EXPLANATION,
    MIN_EXPLANATION,
    _has_open_attestering,
    _is_valid_pg_int32,
    _reject_nul,
    is_enk,
)
from .queries import _enforce_enk_km_cap, get_claim_row


async def approve_claim(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    approved_by_user_id: int | None,
    _via_attestering: bool = False,
) -> TravelClaim:
    """Approve a draft claim so it is ready for booking."""
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.payroll_run_id is not None or claim.status != ClaimStatus.UTKAST.value:
        raise ClaimNotApprovableError("bare krav med status «utkast» kan godkjennes")
    if not claim.items or claim.total_amount <= ZERO:
        raise InvalidTravelClaimError("kravet må ha minst en linje med positivt beløp")
    if not _via_attestering:
        if await _has_open_attestering(db, company, claim.id):
            raise ClaimNotApprovableError(
                "kravet ligger til attestering og kan ikke godkjennes direkte før forespørselen "
                "er behandlet eller trukket tilbake"
            )
        from myntos.domain.attestering import service as attestering_service
        from myntos.domain.attestering.errors import ApprovalRequiredBeforePaymentError

        matched = await attestering_service.active_rule_for_travel_claim(db, company, claim)
        if matched is not None:
            raise ApprovalRequiredBeforePaymentError(
                f"krav nr. {claim.claim_number} omfattes av attesteringsregel «{matched.name}» "
                "og må godkjennes via attestering i stedet for direkte godkjenning"
            )
        if approved_by_user_id is not None:
            emp_user_id: int | None = None
            if claim.employee_id is not None:
                from myntos.domain.lonn.models import Employee

                emp_user_id = await db.scalar(
                    select(Employee.user_id).where(
                        Employee.id == claim.employee_id,
                        Employee.company_id == company.id,
                    )
                )
            is_claimant = emp_user_id == approved_by_user_id
            is_creator = claim.created_by_user_id == approved_by_user_id
            if is_claimant or is_creator:
                from myntos.domain.identity.access import Permission, has_permission
                from myntos.domain.identity.errors import PermissionDeniedError
                from myntos.domain.identity.models import CompanyMembership, User

                # Exclude the linked claimant when the creator approves a colleague's
                # claim so a 2-manager company (where manager A enters manager B's claim)
                # never deadlocks, while still blocking B from self-approving and
                # blocking A whenever an independent manager exists (including when
                # employee_id has no linked user_id).
                excluded_ids: set[int] = {approved_by_user_id}
                if emp_user_id is not None and not is_claimant:
                    excluded_ids.add(emp_user_id)
                other_managers = list(
                    await db.scalars(
                        select(CompanyMembership)
                        .join(User, User.id == CompanyMembership.user_id)
                        .where(
                            CompanyMembership.company_id == company.id,
                            CompanyMembership.user_id.notin_(excluded_ids),
                            User.is_active.is_(True),
                            User.deleted_at.is_(None),
                        )
                    )
                )
                if any(has_permission(m.role, Permission.LEDGER_CLOSE) for m in other_managers):
                    raise PermissionDeniedError(
                        "du kan ikke godkjenne ditt eget reise- eller utleggskrav når "
                        "selskapet har en annen leder"
                    )
    if ClaimType(claim.claim_type) is ClaimType.KJOREBOK:
        await _enforce_enk_km_cap(db, company, claim)

    claim.status = ClaimStatus.GODKJENT.value
    claim.approved_by_user_id = approved_by_user_id
    claim.approved_at = utc_now()
    await db.flush()
    return claim


async def _reise_journal(db: AsyncSession, company: Company) -> Journal:
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company.id, Journal.journal_id == REISE_JOURNAL_ID
        )
    )
    if journal is not None:
        return journal
    journal = Journal(
        company_id=company.id,
        journal_id=REISE_JOURNAL_ID,
        description=REISE_JOURNAL_DESCRIPTION,
        journal_type=REISE_JOURNAL_TYPE,
    )
    try:
        async with db.begin_nested():
            db.add(journal)
            await db.flush()
        return journal
    except IntegrityError:
        existing = await db.scalar(
            select(Journal).where(
                Journal.company_id == company.id, Journal.journal_id == REISE_JOURNAL_ID
            )
        )
        if existing is not None:
            return existing
        raise


async def _ensure_account(
    db: AsyncSession, company: Company, accounts: dict[str, Account], number: str
) -> Account:
    account = accounts.get(number)
    if account is None and number in REISE_ACCOUNTS_BY_NUMBER:
        account = await kontoplan.ensure_seeded_account(db, company=company, number=number)
        accounts[number] = account
    if account is None:
        raise AccountNotFoundError(f"kontoplanen har ingen konto {number}")
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {number} er deaktivert. Aktiver den i kontoplanen før bokføring"
        )
    return account


async def _resolve_tax_code(db: AsyncSession, company: Company, code: str) -> TaxCode:
    tax = await db.scalar(
        select(TaxCode)
        .options(selectinload(TaxCode.rates))
        .where(TaxCode.company_id == company.id, TaxCode.code == code)
    )
    if tax is None:
        raise InvalidTravelClaimError(f"selskapet har ingen mva-kode {code}")
    return tax


def _default_posting_date(claim: TravelClaim, today: date) -> date:
    if claim.return_at is not None:
        return as_utc(claim.return_at).astimezone(OSLO).date()
    if claim.items:
        return max(item.occurred_on for item in claim.items)
    return today


def _booking_explanation(claim: TravelClaim) -> str:
    kind_names = {
        ClaimType.REISEREGNING.value: "Reiseregning",
        ClaimType.UTLEGG.value: "Utleggsrapport",
        ClaimType.KJOREBOK.value: "ENK kjørebok",
    }
    label = kind_names.get(claim.claim_type, "Reisekrav")
    parts = [f"{label} nr. {claim.claim_number}: {claim.title} (innsender: {claim.claimant_name})"]
    if claim.purpose:
        parts.append(f"Formål: {claim.purpose}")
    if claim.claim_type == ClaimType.KJOREBOK.value:
        total_km = sum((item.km or ZERO for item in claim.items), start=ZERO)
        claim_year = claim.items[0].occurred_on.year if claim.items else LATEST_CONFIRMED_YEAR
        km_rate_str = f"{rate_rules.rates_for_year(claim_year).km_tax_free:.2f}".replace(".", ",")
        parts.append(
            f"Samlet kjørelengde: {_fmt_dec(total_km, max_decimals=2)} km etter "
            f"{km_rate_str} kr/km (konto 7080/2060)."
        )
    else:
        parts.append(
            f"Sum: {_fmt_kr(claim.total_amount)} kr "
            f"(trekkfri del {_fmt_kr(claim.tax_free_amount)} kr, "
            f"trekkpliktig del {_fmt_kr(claim.taxable_amount)} kr)."
        )
    return " ".join(parts)


async def book_claim(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    today: date,
    posting_date: date | None = None,
    booked_by_user_id: int | None = None,
) -> tuple[TravelClaim, Transaction]:
    """Post a balanced double-entry voucher in the ``REISE`` journal for the claim."""
    # Guard INT32 before pre-checking claim_type so out-of-range claim_id never
    # crashes PostgreSQL INT4 before get_claim_row runs.
    if not _is_valid_pg_int32(claim_id):
        raise TravelClaimNotFoundError("finner ikke reiseregningen eller kjøreboken")
    # For ENK kjørebok, serialize per-company bookings before locking the claim so
    # concurrent bookings cannot both read YTD km < 6 000 and bypass the cap.
    # Locking Company before TravelClaim also preserves canonical lock order.
    pre_claim_type = await db.scalar(
        select(TravelClaim.claim_type).where(
            TravelClaim.id == claim_id, TravelClaim.company_id == company.id
        )
    )
    if pre_claim_type == ClaimType.KJOREBOK.value:
        await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.payroll_run_id is not None:
        raise ClaimNotBookableError(
            "kravet er koblet til en lønnskjøring og bokføres sammen med lønnskjøringen"
        )
    ctype = ClaimType(claim.claim_type)

    if ctype is ClaimType.KJOREBOK:
        if claim.status not in (ClaimStatus.UTKAST.value, ClaimStatus.GODKJENT.value):
            raise ClaimNotBookableError(
                "kjøreboken er allerede bokført eller reversert og kan ikke bokføres på nytt"
            )
    else:
        if claim.status == ClaimStatus.UTKAST.value:
            raise ClaimNotBookableError("reiseregningen eller utlegget må godkjennes før bokføring")
        if claim.status != ClaimStatus.GODKJENT.value:
            raise ClaimNotBookableError("kravet er allerede bokført, utbetalt eller reversert")

    if claim.transaction_pk is not None:
        raise ClaimNotBookableError("kravet er allerede bokført, utbetalt eller reversert")
    if not claim.items or claim.total_amount <= ZERO:
        raise InvalidTravelClaimError("kravet må ha minst en linje med positivt beløp")
    if await _has_open_attestering(db, company, claim.id):
        raise ClaimNotBookableError(
            "kravet ligger til attestering og kan ikke bokføres før forespørselen er godkjent "
            "eller trukket tilbake"
        )

    from myntos.domain.attestering import service as attestering_service

    await attestering_service.assert_travel_claim_approved_for_booking_or_payout(db, company, claim)

    if ctype is ClaimType.KJOREBOK:
        if not is_enk(company):
            raise InvalidTravelClaimError("ENK kjørebok kan bare bokføres på enkeltpersonforetak")
        await _enforce_enk_km_cap(db, company, claim)

    book_date = posting_date or _default_posting_date(claim, today)
    financial_year = await ledger_service.ensure_financial_year(
        db, company, book_date.year, on=book_date
    )

    accounts = await _company_accounts(db, company)
    lines: list[TransactionLine] = []
    # Map each item's project_id to its unified SAF-T PROSJEKT dimension value
    # so drives and travel expenses linked to a project (web or myntos-mobile)
    # flow directly into project profitability and SAF-T <Analysis>.
    project_dim_cache: dict[int, list[int]] = {}

    async def _allocate_item_project(
        cost_line: TransactionLine, item_project_id: int | None
    ) -> None:
        if item_project_id is None:
            return
        if item_project_id not in project_dim_cache:
            from myntos.domain.timer import project_dimension

            _, dim_ids = await project_dimension.resolve_project_dimension_ids(
                db,
                company=company,
                project_id=item_project_id,
                require_active=False,
            )
            project_dim_cache[item_project_id] = dim_ids
        dim_ids = project_dim_cache[item_project_id]
        if dim_ids:
            # Resolve via get_value so booking a travel claim logged before a
            # project was finished/deactivated still preserves project attribution.
            resolved_vals = [
                await dimension_service.get_value(db, company=company, value_pk=dim_id)
                for dim_id in dim_ids
            ]
            dimension_service.allocate(cost_line, resolved_vals)

    if ctype is ClaimType.KJOREBOK:
        car_account = await _ensure_account(db, company, accounts, ENK_PRIVATE_CAR_ACCOUNT)
        equity_account = await _ensure_account(db, company, accounts, PRIVATE_ACCOUNT)
        for item in claim.items:
            route = (
                f"{item.from_place} til {item.to_place}"
                if item.from_place and item.to_place
                else item.description
            )
            reg_suffix = f" ({item.vehicle_reg})" if item.vehicle_reg else ""
            km_label = f"{_fmt_dec(item.km, max_decimals=2)} km" if item.km is not None else ""
            line_desc = f"{item.occurred_on.isoformat()} {route}{reg_suffix} {km_label}".strip()[
                :255
            ]
            car_line = TransactionLine(
                account=car_account,
                description=line_desc,
                debit=item.gross_amount,
                credit=ZERO,
            )
            await _allocate_item_project(car_line, item.project_id)
            lines.append(car_line)
        lines.append(
            TransactionLine(
                account=equity_account,
                description=f"ENK kjørebok nr. {claim.claim_number}: {claim.title}"[:255],
                debit=ZERO,
                credit=claim.total_amount,
            )
        )
        voucher_type = REISE_KJOREBOK_VOUCHER_TYPE
    else:
        payable_account = await _ensure_account(db, company, accounts, EMPLOYEE_PAYABLES_ACCOUNT)
        vat_registered = vatstatus.registered_on(company, book_date)
        for item in claim.items:
            cost_account = await _ensure_account(db, company, accounts, item.account_number)
            item_tax_code = (item.tax_code or NO_VAT_CODE).strip() or NO_VAT_CODE
            if item.item_kind == ItemKind.UTLEGG.value and item_tax_code != NO_VAT_CODE:
                if not vat_registered:
                    raise TaxCodeNotAllowedError(
                        f"selskapet var ikke mva-registrert {book_date.isoformat()}, så mva-kode "
                        f"{item_tax_code} kan ikke gi mva-fradrag ved bokføring"
                    )
                if not vatstatus.registered_on(company, item.occurred_on):
                    raise TaxCodeNotAllowedError(
                        f"selskapet var ikke mva-registrert {item.occurred_on.isoformat()}, så "
                        f"mva-kode {item_tax_code} kan ikke gi fradrag på utlegg. Bruk kode 0."
                    )
                tax = await _resolve_tax_code(db, company, item_tax_code)
                rate = posting.rate_on(tax, book_date)
                net, vat = posting.split_gross(item.gross_amount, rate)
                if net == ZERO:
                    net, vat = item.gross_amount, ZERO
                basis_line = TransactionLine(
                    account=cost_account,
                    description=item.description[:255],
                    debit=net,
                    credit=ZERO,
                )
                posting.set_tax_information(
                    basis_line, tax_code=tax, rate=rate, basis=net, amount=vat
                )
                await _allocate_item_project(basis_line, item.project_id)
                lines.append(basis_line)
                if vat > ZERO:
                    input_vat = await _ensure_account(db, company, accounts, INPUT_VAT_ACCOUNT)
                    lines.append(
                        TransactionLine(
                            account=input_vat,
                            description=f"Inngående mva kode {item_tax_code} ({item.description})"[
                                :255
                            ],
                            debit=vat,
                            credit=ZERO,
                        )
                    )
            else:
                cost_line = TransactionLine(
                    account=cost_account,
                    description=item.description[:255],
                    debit=item.gross_amount,
                    credit=ZERO,
                )
                await _allocate_item_project(cost_line, item.project_id)
                lines.append(cost_line)

        lines.append(
            TransactionLine(
                account=payable_account,
                description=(
                    f"Gjeld til ansatt ({claim.claimant_name}), krav nr. {claim.claim_number}"
                )[:255],
                debit=ZERO,
                credit=claim.total_amount,
            )
        )
        voucher_type = (
            REISE_OUTLAY_VOUCHER_TYPE if ctype is ClaimType.UTLEGG else REISE_CLAIM_VOUCHER_TYPE
        )

    for idx, line in enumerate(lines, start=1):
        line.record_id = str(idx)

    journal = await _reise_journal(db, company)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=book_date.month,
        transaction_date=book_date,
        gl_posting_date=book_date,
        description=f"{claim.title} ({claim.claimant_name})"[:255],
        voucher_type=voucher_type,
        source_document_id=f"REISE-{claim.claim_number}",
        created_by_user_id=booked_by_user_id,
    )
    tx.lines = lines
    posting.post(tx)
    db.add(tx)
    await db.flush()
    await _write_explanation(db, company, tx, _booking_explanation(claim))

    if claim.approved_at is None:
        claim.approved_by_user_id = booked_by_user_id
        claim.approved_at = utc_now()
    claim.status = ClaimStatus.BOKFORT.value
    claim.transaction_pk = tx.id
    await db.flush()
    return claim, tx


async def payout_claim(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    today: date,
    paid_on: date | None = None,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    paid_by_user_id: int | None = None,
) -> tuple[TravelClaim, Transaction]:
    """Record payout of a booked reiseregning or utlegg: Dr 2910 / Cr 1920 (or 1900)."""
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.payroll_run_id is not None:
        raise ClaimNotPayableError(
            "kravet er koblet til en lønnskjøring og gjøres opp via lønnsutbetalingen (kan ikke "
            "utbetales separat her for å unngå dobbeltutbetaling)"
        )
    if ClaimType(claim.claim_type) is ClaimType.KJOREBOK:
        raise ClaimNotPayableError(
            "ENK kjørebok gjøres opp mot privatkonto (2060) ved bokføring og skal ikke "
            "utbetales som ansattgjeld"
        )
    if (
        claim.status in (ClaimStatus.UTBETALT.value, ClaimStatus.REVERSERT.value)
        or claim.payout_transaction_pk is not None
    ):
        raise ClaimNotPayableError(
            "bare bokførte krav som ikke allerede er utbetalt kan registreres som utbetalt"
        )
    # Any taxable (trekkpliktig) travel allowance excess (for example Statens
    # reiseregulativ above Skatteetaten's tax-free rates) is subject to
    # forskuddstrekk, arbeidsgiveravgift (AGA), and A-melding reporting and MUST
    # be settled through a payroll run (/lonn/), never via direct untaxed payout.
    taxable = max(
        claim.taxable_amount,
        sum((item.taxable_amount for item in claim.items), start=ZERO),
    )
    if taxable > ZERO:
        raise ClaimNotPayableError(
            f"kravet har trekkpliktig del på {_fmt_kr(taxable)} kr og kan ikke utbetales "
            "direkte her uten forskuddstrekk, arbeidsgiveravgift og A-melding. "
            "Koble kravet til en lønnskjøring under Lønn for å utbetale det"
        )
    if claim.status != ClaimStatus.BOKFORT.value or claim.total_amount <= ZERO:
        raise ClaimNotPayableError(
            "bare bokførte krav som ikke allerede er utbetalt kan registreres som utbetalt"
        )
    if await _has_open_attestering(db, company, claim.id):
        raise ClaimNotPayableError(
            "kravet ligger til attestering og kan ikke utbetales før forespørselen er godkjent "
            "eller trukket tilbake"
        )

    from myntos.domain.attestering import service as attestering_service

    await attestering_service.assert_travel_claim_approved_for_booking_or_payout(db, company, claim)

    pay_date = paid_on or today
    if payment_method not in (PaymentMethod.BANK, PaymentMethod.KONTANT):
        raise InvalidAccountNumberError(
            "utbetaling av reiseregning eller utlegg må føres mot bankkonto eller kontant, "
            "ikke kredittkort"
        )
    financial_year = await ledger_service.ensure_financial_year(
        db, company, pay_date.year, on=pay_date
    )

    accounts = await _company_accounts(db, company)
    payable_account = await _ensure_account(db, company, accounts, EMPLOYEE_PAYABLES_ACCOUNT)
    cash_account = await _ensure_account(db, company, accounts, payment_method.account_number)

    desc = f"Utbetaling krav nr. {claim.claim_number} til {claim.claimant_name}"[:255]
    journal = await _reise_journal(db, company)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=pay_date.month,
        transaction_date=pay_date,
        gl_posting_date=pay_date,
        description=desc,
        voucher_type=REISE_PAYOUT_VOUCHER_TYPE,
        source_document_id=f"REISE-{claim.claim_number}",
        created_by_user_id=paid_by_user_id,
    )
    tx.lines = [
        TransactionLine(
            record_id="1",
            account=payable_account,
            description=desc,
            debit=claim.total_amount,
            credit=ZERO,
        ),
        TransactionLine(
            record_id="2",
            account=cash_account,
            description=desc,
            debit=ZERO,
            credit=claim.total_amount,
        ),
    ]
    posting.post(tx)
    db.add(tx)
    await db.flush()
    await _write_explanation(
        db,
        company,
        tx,
        f"Utbetaling av krav nr. {claim.claim_number} ({claim.title}) til "
        f"{claim.claimant_name}, beløp {claim.total_amount:.2f} kr over konto "
        f"{payment_method.account_number}.",
    )

    claim.status = ClaimStatus.UTBETALT.value
    claim.payout_transaction_pk = tx.id
    await db.flush()
    return claim, tx


async def reverse_claim(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    explanation: str,
    created_by_user_id: int | None,
) -> tuple[TravelClaim, list[Transaction]]:
    """Reverse posted booking (and payout, if paid) vouchers with a written reason."""
    _reject_nul(explanation)
    reason = explanation.strip()
    if len(reason) < MIN_EXPLANATION:
        raise InvalidTravelClaimError(
            f"begrunnelsen for reversering må være minst {MIN_EXPLANATION} tegn "
            "(bokføringsforskriften § 5-12)"
        )
    if len(reason) > MAX_EXPLANATION:
        raise InvalidTravelClaimError(f"begrunnelsen kan være høyst {MAX_EXPLANATION} tegn")

    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.payroll_run_id is not None:
        raise ClaimNotReversibleError(
            "kravet er koblet til en lønnskjøring. Reverser lønnskjøringen under Lønn først"
        )
    if claim.status not in (ClaimStatus.BOKFORT.value, ClaimStatus.UTBETALT.value):
        raise ClaimNotReversibleError("bare bokførte eller utbetalte krav kan reverseres")
    if claim.transaction_pk is None or claim.reversal_transaction_pk is not None:
        raise ClaimNotReversibleError("kravet har ingen u-reverserte bilag å reversere")

    targets: list[tuple[str, Transaction]] = []
    if claim.payout_transaction_pk is not None and claim.payout_reversal_transaction_pk is None:
        payout_tx = await ledger_service.get_voucher(
            db, company=company, voucher_pk=claim.payout_transaction_pk
        )
        targets.append(("payout", payout_tx))
    booking_tx = await ledger_service.get_voucher(
        db, company=company, voucher_pk=claim.transaction_pk
    )
    targets.append(("booking", booking_tx))

    # Pre-lock distinct (financial_year, gl_posting_date) pairs in ascending
    # order BEFORE acquiring any Journal locks so cross-year reversals (e.g.
    # Dec booking + Jan payout) never invert FinancialYear lock order against
    # year-end closing (arsoppgjor) or leave a half-reversed claim.
    for fy_year, fy_date in sorted(
        {(original.financial_year, original.gl_posting_date) for _, original in targets}
    ):
        await ledger_service.ensure_financial_year(db, company, fy_year, on=fy_date)

    reversals: list[Transaction] = []
    for role, original in targets:
        reversal = posting.build_reversal(
            original,
            transaction_id=await ledger_service._next_voucher_number(
                db, original.journal_id, original.financial_year
            ),
            gl_posting_date=original.gl_posting_date,
            period=original.period,
            financial_year=original.financial_year,
            description=f"Reversering av {original.transaction_id} (krav nr. {claim.claim_number})",
        )
        reversal.reverses_transaction_pk = original.id
        reversal.created_by_user_id = created_by_user_id
        posting.post(reversal)
        db.add(reversal)
        await db.flush()
        await _write_explanation(db, company, reversal, reason)
        reversals.append(reversal)
        if role == "payout":
            claim.payout_reversal_transaction_pk = reversal.id
        else:
            claim.reversal_transaction_pk = reversal.id

    claim.status = ClaimStatus.REVERSERT.value
    await db.flush()
    return claim, reversals


async def attach_receipt(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    claim_id: int,
    content: bytes,
    filename: str,
    uploaded_by_user_id: int | None,
) -> Attachment:
    """Attach a receipt PDF or image to a booked claim's ledger voucher."""
    bilag_service.validate_document(content)
    pre_claim = await get_claim_row(db, company=company, claim_id=claim_id, populate_existing=True)
    if pre_claim.transaction_pk is None:
        raise ClaimNotBookableError(
            "kravet må bokføres før kvitteringer kan legges i bilagsarkivet"
        )

    await release_db_before_io(db)
    prepared = await bilag_service.prepare_attachment(
        storage,
        content=content,
        filename=filename,
    )
    try:
        claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
        if claim.transaction_pk is None:
            raise ClaimNotBookableError(
                "kravet må bokføres før kvitteringer kan legges i bilagsarkivet"
            )
        tx = await ledger_service.get_voucher(db, company=company, voucher_pk=claim.transaction_pk)
        return await bilag_service.link_prepared_attachment(
            db,
            company=company,
            transaction=tx,
            prepared=prepared,
            uploaded_by_user_id=uploaded_by_user_id,
        )
    except BaseException:
        await bilag_service.cleanup_orphan_blobs(db, storage, [prepared.storage_key])
        raise
