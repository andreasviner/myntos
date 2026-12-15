"""CRUD operations and general-ledger booking for customs declarations."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import extract, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.ledger import period_locks, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import OUTPUT_VAT_ACCOUNT
from myntos.domain.ledger.errors import InactiveAccountError
from myntos.domain.ledger.models import Account, Company, Transaction, TransactionLine
from myntos.domain.mva.errors import NotVatRegisteredError
from myntos.domain.skatt_ekstra._common import (
    ZERO,
    check_money,
    ensure_bilag_journal,
    ensure_import_vat_account,
)
from myntos.domain.skatt_ekstra.errors import (
    CustomsDeclarationNotFoundError,
    CustomsDeclarationStateError,
    DuplicateCustomsDeclarationError,
    InvalidCustomsDeclarationError,
)
from myntos.domain.skatt_ekstra.models import CUSTOMS_STATUSES, CustomsDeclaration
from myntos.domain.skatt_ekstra.toll.types import (
    CUSTOMS_VOUCHER_TYPE,
    DEDUCTIBLE_CUSTOMS_CODES,
    _validate_currency,
    compute_customs_vat,
    validate_customs_code,
)


async def list_declarations(
    db: AsyncSession,
    *,
    company: Company,
    year: int | None = None,
    status: str | None = None,
) -> list[CustomsDeclaration]:
    """List customs declarations strictly scoped to ``company``."""
    query = select(CustomsDeclaration).where(CustomsDeclaration.company_id == company.id)
    if year is not None:
        query = query.where(extract("year", CustomsDeclaration.declaration_date) == year)
    if status is not None and status.strip():
        cleaned_status = status.strip()
        if cleaned_status not in CUSTOMS_STATUSES:
            raise InvalidCustomsDeclarationError(f"ugyldig statusfilter: {status!r}")
        query = query.where(CustomsDeclaration.status == cleaned_status)
    rows = await db.scalars(
        query.order_by(CustomsDeclaration.declaration_date.desc(), CustomsDeclaration.id.desc())
    )
    return list(rows)


async def get_declaration(
    db: AsyncSession, *, company: Company, declaration_id: int
) -> CustomsDeclaration:
    """Fetch one customs declaration belonging to ``company``, or 404."""
    row = await db.scalar(
        select(CustomsDeclaration).where(
            CustomsDeclaration.id == declaration_id,
            CustomsDeclaration.company_id == company.id,
        )
    )
    if row is None:
        raise CustomsDeclarationNotFoundError("finner ikke tolldeklarasjonen")
    return row


async def create_declaration(
    db: AsyncSession,
    *,
    company: Company,
    declaration_number: str,
    declaration_date: date,
    supplier_name: str,
    currency: str = "NOK",
    customs_value_nok: Decimal,
    mva_code: str,
    freight_duty_nok: Decimal = ZERO,
    created_by_user_id: int | None = None,
) -> CustomsDeclaration:
    """Register a manual customs declaration before booking its import VAT voucher."""
    cleaned_number = declaration_number.strip()
    if not cleaned_number:
        raise InvalidCustomsDeclarationError("deklarasjonsnummer kan ikke være tomt")
    cleaned_supplier = supplier_name.strip()
    if not cleaned_supplier:
        raise InvalidCustomsDeclarationError("leverandørnavn kan ikke være tomt")
    checked_currency = _validate_currency(currency)
    checked_code = validate_customs_code(mva_code)
    try:
        checked_value = check_money(customs_value_nok, field_name="tollverdi", allow_zero=False)
        checked_freight = check_money(freight_duty_nok, field_name="frakt og toll", allow_zero=True)
    except ValueError as error:
        raise InvalidCustomsDeclarationError(str(error)) from error

    vat_amount = compute_customs_vat(checked_value, checked_code)
    row = CustomsDeclaration(
        company_id=company.id,
        declaration_number=cleaned_number[:64],
        declaration_date=declaration_date,
        supplier_name=cleaned_supplier[:255],
        currency=checked_currency,
        customs_value_nok=checked_value,
        mva_code=checked_code,
        vat_amount_nok=vat_amount,
        freight_duty_nok=checked_freight,
        status="registrert",
        transaction_pk=None,
        created_by_user_id=created_by_user_id,
        created_at=utc_now(),
    )
    db.add(row)
    try:
        await db.flush()
    except IntegrityError as error:
        raise DuplicateCustomsDeclarationError(
            f"tolldeklarasjon {cleaned_number!r} er allerede registrert for dette selskapet"
        ) from error
    return row


def _require_active_account(accounts: dict[str, Account], number: str, label: str) -> Account:
    cleaned = number.strip()
    account = accounts.get(cleaned)
    if account is None:
        raise InvalidCustomsDeclarationError(f"{label} {cleaned!r} finnes ikke i kontoplanen")
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen, eller velg en annen"
        )
    return account


async def book_declaration(
    db: AsyncSession,
    *,
    company: Company,
    declaration_id: int,
    cost_account_number: str = "4000",
    contra_account_number: str = "2400",
    created_by_user_id: int | None = None,
) -> tuple[CustomsDeclaration, Transaction]:
    """Post a balanced ``BILAG`` reverse-charge import VAT voucher for a customs declaration.

    Enforces period locks, open financial year, and VAT registration status on
    ``declaration_date``. Uses ``2711`` / ``2700`` for deductible import VAT
    (codes 81 and 83), ``cost_account`` / ``2700`` for non-deductible import VAT
    (codes 82 and 84), and a memo basis pair carrying SAF-T ``TaxInformation`` so
    the MVA-melding picks up codes 81-85 accurately without inflating cost of goods.
    """
    decl = await get_declaration(db, company=company, declaration_id=declaration_id)
    if decl.status != "registrert":
        raise CustomsDeclarationStateError(
            f"tolldeklarasjon {decl.declaration_number} har status «{decl.status}» og kan "
            "ikke bokføres på nytt"
        )
    if not vatstatus.registered_on(company, decl.declaration_date):
        raise NotVatRegisteredError(
            f"selskapet var ikke mva-registrert {decl.declaration_date.isoformat()}, og kan "
            "ikke bokføre innførselsmva med kode 81-85"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, decl.declaration_date.year, on=decl.declaration_date
    )
    await period_locks.require_period_open(db, company=company, on=decl.declaration_date)

    accounts = await ledger_service._accounts_by_number(db, company)
    cost_account = _require_active_account(accounts, cost_account_number, "kostnadskonto")
    output_vat = _require_active_account(accounts, OUTPUT_VAT_ACCOUNT, "utgående mva-konto")

    tax_code = await ledger_service._resolve_tax_code(db, company, decl.mva_code)
    rate = posting.rate_on(tax_code, decl.declaration_date)
    vat_amount = posting.compute_tax(decl.customs_value_nok, rate)

    text = f"Innførselsmva deklarasjon {decl.declaration_number} ({decl.supplier_name})"[:255]
    basis_line = TransactionLine(
        record_id="1",
        account=cost_account,
        description=f"Tollgrunnlag kode {decl.mva_code}: {decl.declaration_number}"[:255],
        debit=decl.customs_value_nok,
        credit=ZERO,
    )
    posting.set_tax_information(
        basis_line,
        tax_code=tax_code,
        rate=rate,
        basis=decl.customs_value_nok,
        amount=vat_amount,
    )
    # Memo clearing credit on the same cost account so the foreign supplier
    # invoice's cost booking is not doubled in P&L.
    memo_clear_line = TransactionLine(
        record_id="2",
        account=cost_account,
        description=f"Motpost tollgrunnlag {decl.declaration_number}"[:255],
        debit=ZERO,
        credit=decl.customs_value_nok,
    )

    lines: list[TransactionLine] = [basis_line, memo_clear_line]
    next_rec = 3

    if vat_amount > ZERO:
        if decl.mva_code in DEDUCTIBLE_CUSTOMS_CODES:
            input_import_vat = await ensure_import_vat_account(db, company)
            lines.append(
                TransactionLine(
                    record_id=str(next_rec),
                    account=input_import_vat,
                    description=f"Fradrag innførselsmva kode {decl.mva_code}"[:255],
                    debit=vat_amount,
                    credit=ZERO,
                )
            )
            next_rec += 1
        else:
            lines.append(
                TransactionLine(
                    record_id=str(next_rec),
                    account=cost_account,
                    description=(f"Ikke fradragsberettiget innførselsmva kode {decl.mva_code}")[
                        :255
                    ],
                    debit=vat_amount,
                    credit=ZERO,
                )
            )
            next_rec += 1

        lines.append(
            TransactionLine(
                record_id=str(next_rec),
                account=output_vat,
                description=f"Beregnet innførselsmva kode {decl.mva_code}"[:255],
                debit=ZERO,
                credit=vat_amount,
            )
        )
        next_rec += 1

    if decl.freight_duty_nok > ZERO:
        contra_account = _require_active_account(accounts, contra_account_number, "motkonto")
        lines.append(
            TransactionLine(
                record_id=str(next_rec),
                account=cost_account,
                description=f"Toll og fraktavgift, deklarasjon {decl.declaration_number}"[:255],
                debit=decl.freight_duty_nok,
                credit=ZERO,
            )
        )
        next_rec += 1
        lines.append(
            TransactionLine(
                record_id=str(next_rec),
                account=contra_account,
                description=f"Skyldig toll/frakt, deklarasjon {decl.declaration_number}"[:255],
                debit=ZERO,
                credit=decl.freight_duty_nok,
            )
        )

    journal = await ensure_bilag_journal(db, company)
    tx_no = await ledger_service._next_voucher_number(db, journal.id, financial_year.year)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=tx_no,
        financial_year=financial_year.year,
        period=decl.declaration_date.month,
        transaction_date=decl.declaration_date,
        gl_posting_date=decl.declaration_date,
        description=text,
        voucher_type=CUSTOMS_VOUCHER_TYPE,
        source_document_id=decl.declaration_number,
        created_by_user_id=created_by_user_id,
    )
    tx.lines = lines
    posting.post(tx)
    db.add(tx)
    await db.flush()

    decl.vat_amount_nok = vat_amount
    decl.status = "bokfort"
    decl.transaction_pk = tx.id
    await db.flush()
    return decl, tx
