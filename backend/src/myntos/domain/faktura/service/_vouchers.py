"""Sales journal, revenue/VAT voucher construction, and tax-code lookup helpers."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura.models import SalesDocument, SalesDocumentLine
from myntos.domain.faktura.totals import DocumentTotals, allocate_amount, nok_restatement
from myntos.domain.faktura.vat import VatCategory, category_for
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    EXEMPT_SALES_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    SALES_JOURNAL_DESCRIPTION,
    SALES_JOURNAL_ID,
    SALES_JOURNAL_TYPE,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.errors import (
    ChartIncompleteError,
    InactiveAccountError,
    UnknownTaxCodeError,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    TaxCode,
    TaxRate,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO

REVERSE_CHARGE_SALES_TAX_CODE = "51"


async def _sales_journal(db: AsyncSession, company: Company) -> Journal:
    stmt = select(Journal).where(
        Journal.company_id == company.id, Journal.journal_id == SALES_JOURNAL_ID
    )
    journal = await db.scalar(stmt)
    if journal is not None:
        return journal
    try:
        async with db.begin_nested():
            journal = Journal(
                company_id=company.id,
                journal_id=SALES_JOURNAL_ID,
                description=SALES_JOURNAL_DESCRIPTION,
                journal_type=SALES_JOURNAL_TYPE,
            )
            db.add(journal)
            await db.flush()
            return journal
    except IntegrityError:
        concurrent = await db.scalar(stmt)
        assert concurrent is not None  # noqa: S101
        return concurrent


async def _accounts(
    db: AsyncSession,
    company: Company,
    numbers: set[str],
    *,
    require_active: bool = True,
) -> dict[str, Account]:
    found = await db.scalars(
        select(Account).where(Account.company_id == company.id, Account.account_number.in_(numbers))
    )
    accounts = {account.account_number: account for account in found}
    missing = numbers - accounts.keys()
    if EXEMPT_SALES_ACCOUNT in missing:
        accounts[EXEMPT_SALES_ACCOUNT] = await kontoplan.ensure_seeded_account(
            db, company=company, number=EXEMPT_SALES_ACCOUNT
        )
        missing = numbers - accounts.keys()
    if missing:
        raise ChartIncompleteError(
            f"kontoplanen mangler konto {', '.join(sorted(missing))}, som fakturaen skal føres på"
        )
    if require_active:
        for number in sorted(numbers):
            if not accounts[number].is_active:
                raise InactiveAccountError(
                    f"konto {number} er deaktivert. Aktiver den i kontoplanen før bokføring"
                )
    return accounts


def _voucher_tax_code(document: SalesDocument, line: SalesDocumentLine) -> str:
    """Resolve the SAF-T / MVA tax code posted on the ledger revenue line.

    A reverse-charge sales invoice (``document.reverse_charge=True``) charges
    0 % VAT even when lines carry a standard domestic code such as ``3``.
    Posting those lines under code ``3`` with rate ``0`` misreports reverse-
    charge turnover in the MVA-melding; Norwegian SAF-T/MVA reports seller-side
    reverse-charge sales under code ``51`` instead (except when an unregistered
    seller explicitly uses code ``0``).
    """
    if document.reverse_charge and (document.seller_vat_registered or line.tax_code != "0"):
        return REVERSE_CHARGE_SALES_TAX_CODE
    return line.tax_code


async def _tax_codes(db: AsyncSession, company: Company, codes: set[str]) -> dict[str, TaxCode]:
    found = await db.scalars(
        select(TaxCode).where(
            TaxCode.company_id == company.id,
            TaxCode.code.in_(codes),
        )
    )
    resolved = {tax.code: tax for tax in found}
    missing = codes - resolved.keys()
    if REVERSE_CHARGE_SALES_TAX_CODE in missing:
        seed = TAX_CODES_BY_CODE[REVERSE_CHARGE_SALES_TAX_CODE]
        try:
            async with db.begin_nested():
                tax = TaxCode(
                    company_id=company.id,
                    code=seed.code,
                    description=seed.description,
                    standard_tax_code=seed.standard_tax_code,
                )
                tax.rates = [TaxRate(valid_from=date(2000, 1, 1), rate=seed.rate)]
                db.add(tax)
                await db.flush()
        except IntegrityError:
            concurrent_tax = await db.scalar(
                select(TaxCode).where(TaxCode.company_id == company.id, TaxCode.code == seed.code)
            )
            assert concurrent_tax is not None  # noqa: S101
            tax = concurrent_tax
        resolved[seed.code] = tax
        missing = codes - resolved.keys()
    if missing:
        raise UnknownTaxCodeError(
            f"mva-kodene {', '.join(sorted(missing))} finnes ikke for dette selskapet"
        )
    return resolved


async def _voucher_number(db: AsyncSession, journal: Journal, year: int) -> str:
    """The next bilagsnummer in the sales journal, matching the register's format."""
    return await ledger_service._next_voucher_number(db, journal.id, year)


async def _build_voucher(
    db: AsyncSession,
    *,
    company: Company,
    document: SalesDocument,
    computed: DocumentTotals,
    journal: Journal,
    voucher_no: str,
    financial_year: int,
    created_by_user_id: int | None = None,
    is_credit: bool = False,
) -> Transaction:
    """The double entry behind an issued invoice or partial credit note.

    For an invoice: debit 1500 kundefordringer with gross, credit each revenue
    account with its net (after document allowance), credit 2700 utgående mva
    with the tax. For a credit note (``is_credit=True``): the exact mirror
    (credit 1500, debit each revenue account with debit tax information, debit
    2700) so MVA-melding and kundereskontro net to the exact øre.

    Lines are grouped by the exact EN 16931 VAT breakdown bucket used in
    :func:`myntos.domain.faktura.totals.totals`, then split across
    ``(tax_code, income_account_number)`` via :func:`allocate_amount` so
    voucher net and VAT totals agree with ``computed`` to the exact øre even
    with document-level discounts and custom product revenue accounts.
    """
    assert document.issue_date is not None  # noqa: S101 - set before this
    nok = nok_restatement(document, computed)
    if nok is None:  # pragma: no cover - compliance checks exchange_rate before issue
        raise posting.PostingError(
            f"mangler gyldig valutakurs for {document.currency_code} ved bokføring"
        )
    is_foreign = document.currency_code != "NOK"

    bucket_lines: dict[tuple[str, Decimal], list[SalesDocumentLine]] = {}
    all_tax_codes: set[str] = set()
    for line in document.lines:
        treatment = category_for(line.tax_code, reverse_charge=document.reverse_charge)
        rate = line.tax_rate if treatment.category is VatCategory.STANDARD else ZERO
        bucket_lines.setdefault((treatment.category.value, rate), []).append(line)
        all_tax_codes.add(_voucher_tax_code(document, line))

    numbers = {RECEIVABLES_ACCOUNT, OUTPUT_VAT_ACCOUNT} | {
        line.income_account_number for line in document.lines
    }
    accounts = await _accounts(db, company, numbers, require_active=not is_credit)
    tax_codes = await _tax_codes(db, company, all_tax_codes)

    party = document.party
    kind_label = "Kreditnota" if is_credit else "Faktura"
    label = f"{kind_label} {document.document_number}"

    receivable = TransactionLine(
        record_id="1",
        account=accounts[RECEIVABLES_ACCOUNT],
        party=party,
        description=f"{label}, {document.buyer_name}",
        debit=ZERO if is_credit else nok.payable_nok,
        credit=nok.payable_nok if is_credit else ZERO,
        currency_code=document.currency_code,
        currency_amount=computed.payable if is_foreign else None,
        exchange_rate=nok.exchange_rate if is_foreign else None,
    )
    lines = [receivable]

    # Resolve analytical dimensions (including any linked project's PROSJEKT
    # dimension value) once so every 3xxx revenue line carries the exact same
    # SAF-T <Analysis> allocation without touching 1500 receivable or 2700 VAT.
    dim_ids = document.get_dimension_value_ids()
    if document.project_id is not None:
        from myntos.domain.timer import project_dimension

        _, dim_ids = await project_dimension.resolve_project_dimension_ids(
            db,
            company=company,
            project_id=document.project_id,
            dimension_value_ids=dim_ids,
            require_active=False,
        )
    resolved_dims = (
        [
            await dimension_service.get_value(db, company=company, value_pk=dim_id)
            for dim_id in dim_ids
        ]
        if dim_ids
        else []
    )

    allowance_by_bucket = {
        (item.category.value, item.rate): item.amount for item in computed.allowances
    }
    vat_total = ZERO
    next_record_id = 2

    for subtotal, nok_subtotal in zip(computed.subtotals, nok.subtotals, strict=True):
        bucket_key = (subtotal.category.value, subtotal.rate)
        group = bucket_lines.get(bucket_key, [])
        if not group:
            continue

        subgroups: dict[tuple[str, str], Decimal] = {}
        for line in group:
            sg_key = (_voucher_tax_code(document, line), line.income_account_number)
            subgroups[sg_key] = subgroups.get(sg_key, ZERO) + line.net_amount

        ordered_sg = sorted(subgroups.items())
        sg_bases = [basis for _, basis in ordered_sg]
        bucket_allowance = allowance_by_bucket.get(bucket_key, ZERO)
        sg_allowances = allocate_amount(bucket_allowance, sg_bases, caps=sg_bases)
        sg_nets = [basis - allow for basis, allow in zip(sg_bases, sg_allowances, strict=True)]
        if is_foreign:
            sg_nets_nok = allocate_amount(nok_subtotal.taxable_amount_nok, sg_nets)
            sg_vats_nok = allocate_amount(nok_subtotal.tax_amount_nok, sg_nets_nok)
        else:
            sg_nets_nok = sg_nets
            sg_vats_nok = allocate_amount(subtotal.tax_amount, sg_nets)

        for (tax_code, account_number), net_foreign, net_nok, vat_nok in zip(
            [k for k, _ in ordered_sg], sg_nets, sg_nets_nok, sg_vats_nok, strict=True
        ):
            if net_nok == ZERO:
                continue
            vat_total += vat_nok
            income = TransactionLine(
                record_id=str(next_record_id),
                account=accounts[account_number],
                party=party,
                description=label,
                debit=net_nok if is_credit else ZERO,
                credit=ZERO if is_credit else net_nok,
                currency_code=document.currency_code,
                currency_amount=net_foreign if is_foreign else None,
                exchange_rate=nok.exchange_rate if is_foreign else None,
            )
            posting.set_tax_information(
                income,
                tax_code=tax_codes[tax_code],
                rate=subtotal.rate,
                basis=net_nok,
                amount=vat_nok,
            )
            if resolved_dims:
                dimension_service.allocate(income, resolved_dims)
            lines.append(income)
            next_record_id += 1

    if vat_total != nok.tax_total_nok:  # pragma: no cover - guards a partition bug
        raise posting.PostingError(
            f"merverdiavgiften i bilaget ({vat_total}) er ikke den samme som på "
            f"dokumentet ({nok.tax_total_nok})"
        )
    if vat_total > ZERO:
        lines.append(
            TransactionLine(
                record_id=str(next_record_id),
                account=accounts[OUTPUT_VAT_ACCOUNT],
                description=f"Utgående mva, {label}",
                debit=vat_total if is_credit else ZERO,
                credit=ZERO if is_credit else vat_total,
            )
        )

    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=voucher_no,
        financial_year=financial_year,
        period=document.issue_date.month,
        transaction_date=document.issue_date,
        gl_posting_date=document.issue_date,
        description=f"{label}, {document.buyer_name}",
        voucher_type=document.document_type.value,
        # SAF-T SourceDocumentID: the invoice/credit note number this entry documents.
        source_document_id=document.document_number,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = lines
    return transaction
