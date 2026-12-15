"""Travel claim approval, ledger booking, payout, reversal, and receipt attachment."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import Attachment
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
from myntos.domain.reise.errors import (
    ClaimNotApprovableError,
    ClaimNotBookableError,
    ClaimNotPayableError,
    ClaimNotReversibleError,
    InvalidTravelClaimError,
)
from myntos.domain.reise.models import ClaimStatus, ClaimType, ItemKind, TravelClaim
from myntos.storage.base import DocumentStorage

from ._common import MAX_EXPLANATION, MIN_EXPLANATION, _company_accounts, is_enk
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
    if claim.status != ClaimStatus.UTKAST.value:
        raise ClaimNotApprovableError("bare krav med status «utkast» kan godkjennes")
    if not claim.items or claim.total_amount <= ZERO:
        raise InvalidTravelClaimError("kravet må ha minst en linje med positivt beløp")
    if not _via_attestering:
        from myntos.domain.attestering import service as attestering_service
        from myntos.domain.attestering.errors import ApprovalRequiredBeforePaymentError

        matched = await attestering_service.active_rule_for_travel_claim(db, company, claim)
        if matched is not None:
            raise ApprovalRequiredBeforePaymentError(
                f"krav nr. {claim.claim_number} omfattes av attesteringsregel «{matched.name}» "
                "og må godkjennes via attestering i stedet for direkte godkjenning"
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
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=REISE_JOURNAL_ID,
            description=REISE_JOURNAL_DESCRIPTION,
            journal_type=REISE_JOURNAL_TYPE,
        )
        db.add(journal)
        await db.flush()
    return journal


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
        return claim.return_at.date()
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
        parts.append(f"Samlet kjørelengde: {total_km:.2f} km etter 3,50 kr/km (konto 7080/2060).")
    else:
        parts.append(
            f"Sum: {claim.total_amount:.2f} kr "
            f"(trekkfri del {claim.tax_free_amount:.2f} kr, "
            f"trekkpliktig del {claim.taxable_amount:.2f} kr)."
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

    if not claim.items or claim.total_amount <= ZERO:
        raise InvalidTravelClaimError("kravet må ha minst en linje med positivt beløp")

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
            km_label = f"{item.km:.2f} km" if item.km is not None else ""
            line_desc = f"{item.occurred_on.isoformat()} {route}{reg_suffix} {km_label}".strip()[
                :255
            ]
            lines.append(
                TransactionLine(
                    account=car_account,
                    description=line_desc,
                    debit=item.gross_amount,
                    credit=ZERO,
                )
            )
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
                lines.append(
                    TransactionLine(
                        account=cost_account,
                        description=item.description[:255],
                        debit=item.gross_amount,
                        credit=ZERO,
                    )
                )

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
    if claim.status != ClaimStatus.BOKFORT.value or claim.payout_transaction_pk is not None:
        raise ClaimNotPayableError(
            "bare bokførte krav som ikke allerede er utbetalt kan registreres som utbetalt"
        )

    from myntos.domain.attestering import service as attestering_service

    await attestering_service.assert_travel_claim_approved_for_booking_or_payout(db, company, claim)

    pay_date = paid_on or today
    if payment_method is PaymentMethod.KREDITTKORT:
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

    # Validate every target period and financial year before posting any reversal
    # so a locked month or closed year never leaves a half-reversed claim.
    for _, original in targets:
        await ledger_service.ensure_financial_year(
            db, company, original.financial_year, on=original.gl_posting_date
        )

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
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.transaction_pk is None:
        raise ClaimNotBookableError(
            "kravet må bokføres før kvitteringer kan legges i bilagsarkivet"
        )
    tx = await ledger_service.get_voucher(db, company=company, voucher_pk=claim.transaction_pk)
    return await bilag_service.attach_document(
        db,
        storage,
        company=company,
        transaction=tx,
        content=content,
        filename=filename,
        uploaded_by_user_id=uploaded_by_user_id,
    )
