"""Issuing invoices, posting sales/reversal vouchers, archiving PDFs, and crediting."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today, utc_now
from myntos.domain.bilag import service as bilag_service
from myntos.domain.faktura import compliance, ehf, pdf
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura.errors import (
    AlreadyCreditedError,
    CreditExceedsInvoiceError,
    InvalidLineError,
    InvoiceNotCompliantError,
    InvoiceNotFoundError,
    NotCreditableError,
)
from myntos.domain.faktura.models import (
    DEFAULT_PDF_STYLE,
    SUPPORTED_CURRENCIES,
    DocumentType,
    InvoiceStatus,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.portal_errors import InvalidInvoiceAttachmentError
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.faktura.totals import DocumentTotals, allocate_amount, nok_restatement, totals
from myntos.domain.faktura.vat import VatCategory, category_for
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    EXEMPT_SALES_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    REMINDER_VOUCHER_TYPE,
    SALES_JOURNAL_DESCRIPTION,
    SALES_JOURNAL_ID,
    SALES_JOURNAL_TYPE,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.errors import ChartIncompleteError, UnknownTaxCodeError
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
from myntos.integrations import norgesbank
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

from ._common import (
    LineInput,
    _assert_draft,
    _document_query,
    _normalize_note,
    get_document,
    logger,
)
from .numbering import _next_document_number
from .validation import (
    _build_lines,
    _generate_unique_kid,
    _snapshot_seller,
    _validate_document_discount,
    _validate_issue_date,
    chosen_bank_account_kid_config,
    chosen_bank_account_ocr_enabled,
)


async def _sales_journal(db: AsyncSession, company: Company) -> Journal:
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company.id, Journal.journal_id == SALES_JOURNAL_ID
        )
    )
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=SALES_JOURNAL_ID,
            description=SALES_JOURNAL_DESCRIPTION,
            journal_type=SALES_JOURNAL_TYPE,
        )
        db.add(journal)
        await db.flush()
    return journal


async def _accounts(db: AsyncSession, company: Company, numbers: set[str]) -> dict[str, Account]:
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
    return accounts


REVERSE_CHARGE_SALES_TAX_CODE = "51"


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
    accounts = await _accounts(db, company, numbers)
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
        tax = TaxCode(
            company_id=company.id,
            code=seed.code,
            description=seed.description,
            standard_tax_code=seed.standard_tax_code,
        )
        tax.rates = [TaxRate(valid_from=date(2000, 1, 1), rate=seed.rate)]
        db.add(tax)
        await db.flush()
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


async def issue(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    user_id: int | None = None,
    today: date | None = None,
    now: datetime | None = None,
    peppol_setup_required: bool = False,
) -> SalesDocument:
    """Issue a draft: check it, number it, post it, and file it.

    The order is not negotiable. Compliance runs **first**, on the document as it
    stands, because everything after it is irreversible: there is no way to take
    a number back out of the series, and no edit path to fix a posted voucher.

    ``today`` and ``now`` are parameters rather than clock reads so a caller (a
    test, or a future backdated-issue feature) decides what the document's date
    is, and so the e-invoice rule's cutover can be exercised from both sides.
    """
    # Lock the draft row before checking status or calling Norges Bank so two
    # concurrent issue() calls cannot both pass _assert_draft and allocate two
    # invoice numbers / duplicate SALG vouchers.
    locked = await db.scalar(
        select(SalesDocument)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    if locked is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")
    document = await get_document(db, company=company, document_pk=document_pk)
    _assert_draft(document)

    issue_date = _validate_issue_date(today or document.issue_date or oslo_today())
    # Re-snapshot: the company may have been corrected since the draft started,
    # and the document has to say what is true on the supply / issue date.
    # For a supplemental VAT invoice (etterfakturering), registration status is
    # evaluated on issue_date (mval § 15-11) even when delivery_date was a few
    # days earlier.
    snapshot_on = (
        issue_date
        if document.supplements_document_pk is not None
        else (document.delivery_date or issue_date)
    )
    _snapshot_seller(document, company, on=snapshot_on)

    # Lock an exchange rate before compliance runs so foreign-currency invoices
    # automatically use Norges Bank's midkurs on/before issue_date when the user
    # did not supply a rate manually. If Norges Bank cannot be reached, leaving
    # exchange_rate=None makes compliance.check() refuse under § 5-1-1 nr. 6.
    if document.currency_code == "NOK":
        if document.exchange_rate is None:
            document.exchange_rate = Decimal("1")
        document.exchange_rate_date = None
    elif document.currency_code in SUPPORTED_CURRENCIES and document.exchange_rate is None:
        try:
            fetched = await norgesbank.rate_for(document.currency_code, on=issue_date)
        except norgesbank.RateUnavailableError:
            pass
        else:
            document.exchange_rate = fetched.kroner_per_unit
            document.exchange_rate_date = fetched.quoted_on

    draft_attachments = list(
        await db.scalars(
            select(InvoiceExtraAttachment)
            .where(
                InvoiceExtraAttachment.company_id == company.id,
                InvoiceExtraAttachment.sales_document_id == document.id,
            )
            .order_by(InvoiceExtraAttachment.id)
        )
    )

    violations = compliance.check(
        document,
        today=issue_date,
        peppol_setup_required=peppol_setup_required,
        attachments=draft_attachments,
        seller_bank_account_ocr_enabled=chosen_bank_account_ocr_enabled(document, company),
        seller_bank_account_kid_config=chosen_bank_account_kid_config(document, company),
    )
    blocking = compliance.blocking(violations)
    if blocking:
        raise InvoiceNotCompliantError(blocking)

    # Load all EHF-compatible attachment payloads from storage BEFORE allocating
    # a document number or posting to the ledger, so a missing blob cannot leave
    # a half-built invoice or consume a number from the gapless series.
    embedded_rows: list[InvoiceExtraAttachment] = []
    ehf_attachments: list[ehf.EhfAttachment] = []
    for att in draft_attachments:
        if att.content_type not in ehf.EHF_ALLOWED_MIME_TYPES:
            continue
        try:
            raw_bytes = await storage.load(att.storage_key)
        except ObjectNotFoundError as exc:
            logger.exception("Missing draft invoice attachment blob %s at issue", att.id)
            raise InvalidInvoiceAttachmentError(
                f"vedlegget «{att.filename}» ble ikke funnet i lagringen; fjern det eller last "
                f"det opp på nytt før utstedelse"
            ) from exc
        embedded_rows.append(att)
        ehf_attachments.append(
            ehf.EhfAttachment(
                id=f"VEDLEGG-{len(ehf_attachments) + 1}",
                filename=att.filename,
                mime_type=att.content_type,
                content=raw_bytes,
                description=att.description,
            )
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, issue_date.year, on=issue_date
    )
    document.document_number = await _next_document_number(db, company, issue_date=issue_date)
    document.issue_date = issue_date
    document.issued_at = now or utc_now()
    document.status = InvoiceStatus.UTSTEDT

    # The KID, now that there is a number for it to carry. Here rather than in
    # the API layer because it has to be set before the EHF and the PDF are
    # rendered below: a payment reference the printed invoice does not show is
    # a payment nobody can reconcile.
    if document.payment_reference_auto and not getattr(company, "is_test", False):
        kid_cfg = chosen_bank_account_kid_config(document, company)
        document.payment_reference = await _generate_unique_kid(
            db,
            company=company,
            document_number=document.document_number,
            issue_date=issue_date,
            config=kid_cfg,
        )
    elif getattr(company, "is_test", False):
        document.payment_reference = None

    computed = totals(document)
    journal = await _sales_journal(db, company)
    transaction = await _build_voucher(
        db,
        company=company,
        document=document,
        computed=computed,
        journal=journal,
        voucher_no=await _voucher_number(db, journal, financial_year.year),
        financial_year=financial_year.year,
        created_by_user_id=user_id,
    )
    posting.post(transaction, now=document.issued_at)
    db.add(transaction)
    await db.flush()
    document.transaction_pk = transaction.id

    # Frozen here, not regenerated on download: from 2027 this XML *is* the sales
    # document for a business customer, and a document that is rebuilt on every
    # request is one that can quietly change after it was sent. Private
    # individuals without a 9-digit orgnr cannot issue Peppol/EHF XML.
    if (
        document.seller_orgnr
        and not document.seller_is_private
        and not getattr(company, "is_test", False)
    ):
        document.ehf_xml = ehf.render(document, attachments=ehf_attachments)
        for att in embedded_rows:
            att.included_in_ehf = True
    else:
        document.ehf_xml = None
    await _archive_pdf(
        db,
        storage,
        company=company,
        document=document,
        transaction=transaction,
        user_id=user_id,
        attachment_names=[att.filename for att in draft_attachments],
    )
    await db.flush()
    return document


async def _archive_pdf(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document: SalesDocument,
    transaction: Transaction,
    user_id: int | None,
    attachment_names: Sequence[str] = (),
) -> None:
    """File the rendered PDF in the append-only bilag archive.

    The sales document has to be kept for five years in a form that can be read
    (bokføringsloven § 13). The EHF XML is kept on the row, but XML is not what a
    person opens in 2031, so the readable copy goes into the same archive as
    every uploaded bilag, attached to the voucher it documents.

    The voucher is passed in rather than reached through
    ``document.transaction``: that relationship is lazy, and touching a lazy
    relationship on an async session raises rather than loading it.
    """
    logo = await logo_service.load_logo(storage, company=company)
    await bilag_service.attach_document(
        db,
        storage,
        company=company,
        transaction=transaction,
        content=pdf.render(
            document,
            logo=logo,
            attachment_names=attachment_names,
            is_test=bool(getattr(company, "is_test", False)),
        ),
        filename=pdf.filename_for(document),
        uploaded_by_user_id=user_id,
    )


# --- Crediting -------------------------------------------------------------------------


def _net_and_vat_by_tax_code(
    document: SalesDocument,
    computed: DocumentTotals | None = None,
) -> dict[str, tuple[Decimal, Decimal]]:
    """Compute ``{tax_code: (net_amount, vat_amount)}`` in document currency after discounts.

    Mirrors the EN 16931 / § 5-1-5 bucket allocation in :func:`_build_voucher` so
    partial credit notes can be validated per VAT code, preventing a caller from
    crediting more VAT (or net under a given VAT code) than was originally
    invoiced even when the gross total fits under ``remaining_creditable``.
    """
    doc_totals = computed if computed is not None else totals(document)
    bucket_lines: dict[tuple[str, Decimal], list[SalesDocumentLine]] = {}
    for line in document.lines:
        treatment = category_for(line.tax_code, reverse_charge=document.reverse_charge)
        rate = line.tax_rate if treatment.category is VatCategory.STANDARD else ZERO
        bucket_lines.setdefault((treatment.category.value, rate), []).append(line)

    allowance_by_bucket = {
        (item.category.value, item.rate): item.amount for item in doc_totals.allowances
    }
    by_code: dict[str, tuple[Decimal, Decimal]] = {}
    for subtotal in doc_totals.subtotals:
        bucket_key = (subtotal.category.value, subtotal.rate)
        group = bucket_lines.get(bucket_key, [])
        if not group:
            continue
        subgroups: dict[str, Decimal] = {}
        for line in group:
            code = _voucher_tax_code(document, line)
            subgroups[code] = subgroups.get(code, ZERO) + line.net_amount
        ordered = sorted(subgroups.items())
        bases = [basis for _, basis in ordered]
        bucket_allowance = allowance_by_bucket.get(bucket_key, ZERO)
        alloc_allowances = allocate_amount(bucket_allowance, bases, caps=bases)
        nets = [basis - allow for basis, allow in zip(bases, alloc_allowances, strict=True)]
        vats = allocate_amount(subtotal.tax_amount, nets)
        for (code, _), net_amt, vat_amt in zip(ordered, nets, vats, strict=True):
            prev_net, prev_vat = by_code.get(code, (ZERO, ZERO))
            by_code[code] = (prev_net + net_amt, prev_vat + vat_amt)
    return by_code


async def credit_note(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    note: str | None = None,
    lines: Sequence[LineInput] | None = None,
    document_discount_rate: Decimal | None = None,
    document_discount_amount: Decimal | None = None,
    user_id: int | None = None,
    today: date | None = None,
    now: datetime | None = None,
    release_time_entries: bool = True,
) -> SalesDocument:
    """Credit an issued faktura in full or in part with a kreditnota (§ 5-2-7).

    When ``lines`` is omitted, issues a 1-click full credit note mirroring the
    original invoice and reversing its voucher through
    :func:`~myntos.domain.ledger.posting.build_reversal` (keeping
    ``reverses_transaction_pk`` set).

    When ``lines`` is supplied, issues a partial (or custom-line) credit note
    provided the cumulative gross credited across all credit notes for this
    invoice never exceeds the original invoice's payable total. The partial
    credit note posts a balanced ``SALG`` voucher crediting 1500 and debiting
    revenue + output VAT to the exact øre.
    """
    await db.execute(
        select(SalesDocument.id)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    original = await get_document(db, company=company, document_pk=document_pk)
    if original.is_credit_note:
        raise NotCreditableError("en kreditnota kan ikke krediteres")
    if not original.is_issued:
        raise NotCreditableError(
            "fakturaen er ikke utstedt ennå; et utkast slettes i stedet for å krediteres"
        )

    from myntos.domain.faktura import payments as faktura_payments

    settlement = await faktura_payments.settlement_of(db, company=company, document=original)
    if settlement is not None and (
        settlement.written_off > ZERO or settlement.state is faktura_payments.PaymentState.TAPSFORT
    ):
        voucher_note = (
            f" (bilag {settlement.write_off_voucher_no})" if settlement.write_off_voucher_no else ""
        )
        raise NotCreditableError(
            f"faktura {original.document_number} er tapsført{voucher_note} og kan ikke krediteres. "
            "Reverser tapsføringsbilaget først før du utsteder kreditnota, ellers blir "
            "kundefordring og mva tilbakeført to ganger (merverdiavgiftsloven § 4-7)"
        )

    existing_credits = list(
        await db.scalars(_document_query().where(SalesDocument.credits_document_pk == original.id))
    )
    original_total = totals(original).payable
    credited_so_far = sum((totals(cn).payable for cn in existing_credits), start=ZERO)
    remaining_creditable = original_total - credited_so_far
    if remaining_creditable <= ZERO:
        raise AlreadyCreditedError("fakturaen er allerede kreditert")

    issue_date = _validate_issue_date(today or oslo_today())
    issued_at = now or utc_now()
    is_partial_custom = lines is not None

    unit_label = "kr" if original.currency_code == "NOK" else original.currency_code
    if not is_partial_custom:
        if existing_credits:
            raise CreditExceedsInvoiceError(
                f"faktura {original.document_number} er allerede delvis kreditert med "
                f"{credited_so_far:.2f} {unit_label}; oppgi egne linjer for å kreditere "
                f"restbeløpet på {remaining_creditable:.2f} {unit_label}"
            )
        credit_lines = [
            SalesDocumentLine(
                line_no=line.line_no,
                description=line.description,
                quantity=line.quantity,
                unit_code=line.unit_code,
                unit_price=line.unit_price,
                discount_rate=line.discount_rate,
                tax_code=line.tax_code,
                tax_rate=line.tax_rate,
                income_account_number=line.income_account_number,
                net_amount=line.net_amount,
                vat_amount=line.vat_amount,
            )
            for line in original.lines
        ]
        credit_doc_rate = original.document_discount_rate
        credit_doc_amount = original.document_discount_amount
    else:
        if not lines:
            raise InvalidLineError("kreditnotaen må ha minst en linje")
        for item in lines:
            if not item.description.strip():
                raise InvalidLineError("linjebeskrivelsen kan ikke være tom")
        priced_on = original.delivery_date or original.issue_date or issue_date
        credit_lines = await _build_lines(db, company, lines, priced_on=priced_on)
        credit_doc_rate, credit_doc_amount = _validate_document_discount(
            document_discount_rate if document_discount_rate is not None else ZERO,
            document_discount_amount if document_discount_amount is not None else ZERO,
            lines=credit_lines,
        )

    default_note = (
        f"Credit note for invoice {original.document_number}"
        if original.language == "en"
        else f"Kreditering av faktura {original.document_number}"
    )

    credit = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.KREDITNOTA,
        status=InvoiceStatus.UTSTEDT,
        document_number=await _next_document_number(db, company, issue_date=issue_date),
        issue_date=issue_date,
        issued_at=issued_at,
        credits_document_pk=original.id,
        party_id=original.party_id,
        buyer_name=original.buyer_name,
        buyer_orgnr=original.buyer_orgnr,
        buyer_address_line=original.buyer_address_line,
        buyer_postal_code=original.buyer_postal_code,
        buyer_city=original.buyer_city,
        buyer_country=original.buyer_country,
        buyer_is_business=original.buyer_is_business,
        seller_name=original.seller_name,
        seller_orgnr=original.seller_orgnr,
        seller_address_line=original.seller_address_line,
        seller_postal_code=original.seller_postal_code,
        seller_city=original.seller_city,
        seller_country=original.seller_country,
        seller_vat_registered=original.seller_vat_registered,
        seller_in_foretaksregisteret=original.seller_in_foretaksregisteret,
        seller_organisation_form=original.seller_organisation_form,
        seller_bank_account=original.seller_bank_account,
        seller_iban=original.seller_iban,
        seller_bic=original.seller_bic,
        bank_account_id=original.bank_account_id,
        delivery_date=original.delivery_date,
        delivery_place=original.delivery_place,
        currency_code=original.currency_code,
        exchange_rate=original.exchange_rate,
        exchange_rate_date=original.exchange_rate_date,
        buyer_reference=original.buyer_reference,
        order_reference=original.order_reference,
        sales_order_reference=original.sales_order_reference,
        project_reference=original.project_reference,
        project_id=original.project_id,
        dimension_value_ids_json=original.dimension_value_ids_json,
        payment_reference_auto=False,
        reverse_charge=original.reverse_charge,
        document_discount_rate=credit_doc_rate,
        document_discount_amount=credit_doc_amount,
        language=original.language,
        pdf_style=getattr(original, "pdf_style", DEFAULT_PDF_STYLE) or DEFAULT_PDF_STYLE,
        note=_normalize_note(note) or default_note,
    )
    credit.lines = credit_lines

    credit_computed = totals(credit)
    if credit_computed.payable <= ZERO:
        raise InvalidLineError("kreditnotaen må ha et beløp større enn null")
    if not original.seller_vat_registered and credit_computed.tax_total > ZERO:
        raise InvalidLineError(
            "selskapet var ikke mva-registrert på fakturaen og kan ikke kreditere merverdiavgift"
        )
    if credit_computed.payable > remaining_creditable:
        raise CreditExceedsInvoiceError(
            f"kreditnotaen ({credit_computed.payable:.2f} {unit_label}) overstiger gjenstående "
            f"krediterbart beløp ({remaining_creditable:.2f} {unit_label}) på faktura "
            f"{original.document_number}"
        )
    if is_partial_custom:
        orig_by_code = _net_and_vat_by_tax_code(original)
        prior_by_code: dict[str, tuple[Decimal, Decimal]] = {}
        for prior_cn in existing_credits:
            for code, (p_net, p_vat) in _net_and_vat_by_tax_code(prior_cn).items():
                acc_net, acc_vat = prior_by_code.get(code, (ZERO, ZERO))
                prior_by_code[code] = (acc_net + p_net, acc_vat + p_vat)
        new_by_code = _net_and_vat_by_tax_code(credit, credit_computed)
        for code in sorted(new_by_code):
            new_net, new_vat = new_by_code[code]
            if new_net <= ZERO and new_vat <= ZERO:
                continue
            orig_net, orig_vat = orig_by_code.get(code, (ZERO, ZERO))
            prior_net, prior_vat = prior_by_code.get(code, (ZERO, ZERO))
            rem_net = max(ZERO, orig_net - prior_net)
            rem_vat = max(ZERO, orig_vat - prior_vat)
            if new_vat > rem_vat:
                raise CreditExceedsInvoiceError(
                    f"kreditnotaen krediterer {new_vat:.2f} {unit_label} i mva under mva-kode "
                    f"{code}, som overstiger gjenstående fakturert mva ({rem_vat:.2f} "
                    f"{unit_label}) på faktura {original.document_number}"
                )
            if new_net > rem_net:
                raise CreditExceedsInvoiceError(
                    f"kreditnotaen krediterer {new_net:.2f} {unit_label} eks. mva under "
                    f"mva-kode {code}, som overstiger gjenstående fakturert grunnlag "
                    f"({rem_net:.2f} {unit_label}) på faktura {original.document_number}"
                )

    db.add(credit)
    await db.flush()

    if original.transaction_pk is not None:
        if not is_partial_custom:
            voucher = await _reverse_voucher(
                db,
                company=company,
                original_pk=original.transaction_pk,
                on=issue_date,
                created_by_user_id=user_id,
            )
        else:
            financial_year = await ledger_service.ensure_financial_year(
                db, company, issue_date.year, on=issue_date
            )
            journal = await _sales_journal(db, company)
            # Ensure credit.party is attached for voucher creation without lazy-loading.
            credit.party = original.party
            voucher = await _build_voucher(
                db,
                company=company,
                document=credit,
                computed=credit_computed,
                journal=journal,
                voucher_no=await _voucher_number(db, journal, financial_year.year),
                financial_year=financial_year.year,
                created_by_user_id=user_id,
                is_credit=True,
            )
        posting.post(voucher, now=issued_at)
        db.add(voucher)
        await db.flush()
        credit.transaction_pk = voucher.id
        credit.ehf_xml = (
            ehf.render(credit, original)
            if credit.seller_orgnr
            and not credit.seller_is_private
            and not getattr(company, "is_test", False)
            else None
        )
        await _archive_pdf(
            db, storage, company=company, document=credit, transaction=voucher, user_id=user_id
        )
    else:  # pragma: no cover - unreachable through the public API
        credit.ehf_xml = (
            ehf.render(credit, original)
            if credit.seller_orgnr
            and not credit.seller_is_private
            and not getattr(company, "is_test", False)
            else None
        )
    await db.flush()

    is_now_fully_credited = (
        not is_partial_custom or (credited_so_far + credit_computed.payable) >= original_total
    )
    if is_now_fully_credited:
        await _reverse_standing_reminder_vouchers(
            db,
            company=company,
            document_pk=original.id,
            on=issue_date,
            issued_at=issued_at,
            created_by_user_id=user_id,
        )
        if release_time_entries:
            from myntos.domain.timer.entries import release_entries_for_credited_invoice

            await release_entries_for_credited_invoice(
                db, company_id=company.id, document_id=original.id
            )
            await db.flush()
    return credit


async def _reverse_standing_reminder_vouchers(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    on: date,
    issued_at: datetime,
    created_by_user_id: int | None = None,
) -> list[Transaction]:
    """Reverse all non-reversed reminder fee/interest vouchers when an invoice is fully credited.

    Ensures booked purregebyr (3900) and forsinkelsesrente (8050) are not left
    hanging on account 1500 after the underlying invoice is cancelled in full.
    """
    rows = (
        await db.execute(
            select(Transaction.id, Transaction.reverses_transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.voucher_type == REMINDER_VOUCHER_TYPE,
                TransactionLine.settles_document_pk == document_pk,
            )
            .distinct()
            .order_by(Transaction.id.asc())
        )
    ).all()
    if not rows:
        return []
    already_reversed = {
        int(row.reverses_transaction_pk) for row in rows if row.reverses_transaction_pk is not None
    }
    standing_ids = [
        int(row.id)
        for row in rows
        if row.reverses_transaction_pk is None and int(row.id) not in already_reversed
    ]
    reversals: list[Transaction] = []
    for voucher_pk in standing_ids:
        reversal = await _reverse_voucher(
            db,
            company=company,
            original_pk=voucher_pk,
            on=on,
            created_by_user_id=created_by_user_id,
        )
        posting.post(reversal, now=issued_at)
        db.add(reversal)
        await db.flush()
        reversals.append(reversal)
    return reversals


async def _reverse_voucher(
    db: AsyncSession,
    *,
    company: Company,
    original_pk: int,
    on: date,
    created_by_user_id: int | None = None,
) -> Transaction:
    """Build the reversing voucher for the invoice's ledger entry.

    Dated on the credit note's own date rather than the invoice's: unlike a
    mistyped payment, a credited invoice is not an error being erased but a
    change that happened later, and backdating it into a period that may already
    have been reported would restate an MVA-melding that was correct when filed.
    """
    original = await ledger_service.get_voucher(db, company=company, voucher_pk=original_pk)
    financial_year = await ledger_service.ensure_financial_year(db, company, on.year, on=on)
    journal = await _sales_journal(db, company)
    reversal = posting.build_reversal(
        original,
        transaction_id=await _voucher_number(db, journal, financial_year.year),
        gl_posting_date=on,
        period=on.month,
        financial_year=financial_year.year,
    )
    reversal.transaction_date = on
    reversal.reverses_transaction_pk = original.id
    # The person crediting, not the person who invoiced. Those differ often
    # enough (a colleague credits what somebody else sent) that copying the
    # original's author would misattribute the correction.
    reversal.created_by_user_id = created_by_user_id
    return reversal
