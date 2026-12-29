"""Issuing invoices, posting sales/reversal vouchers, archiving PDFs, and crediting."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today, utc_now
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.faktura import compliance, ehf
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura.errors import (
    AlreadyCreditedError,
    CreditExceedsInvoiceError,
    InvalidDiscountError,
    InvalidLineError,
    InvoiceNotCompliantError,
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
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    OUTPUT_VAT_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    REMINDER_VOUCHER_TYPE,
)
from myntos.domain.ledger.models import Company, Journal, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO
from myntos.integrations import norgesbank
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

from ._assets import (
    LOGO_UNSET as _LOGO_UNSET,
)
from ._assets import (
    archive_document_pdf,
    preload_draft_ehf_attachments_lock_free,
    preload_logo_lock_free,
)
from ._common import (
    LineInput,
    _document_query,
    _normalize_note,
    _require_valid_document_pk,
    get_document,
    logger,
)
from ._vouchers import (
    REVERSE_CHARGE_SALES_TAX_CODE as REVERSE_CHARGE_SALES_TAX_CODE,
)
from ._vouchers import (
    _accounts,
    _build_voucher,
    _voucher_tax_code,
)
from ._vouchers import (
    _sales_journal as _sales_journal,
)
from ._vouchers import (
    _voucher_number as _voucher_number,
)
from .numbering import _next_document_number
from .validation import (
    _build_lines,
    _generate_unique_kid,
    _snapshot_buyer,
    _snapshot_seller,
    _validate_document_discount,
    _validate_issue_date,
    chosen_bank_account_kid_config,
    chosen_bank_account_ocr_enabled,
    lock_draft_with_prefetched_rate,
)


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
    prefetched_fx: norgesbank.Rate | None = None,
    preloaded_logo: logo_service.LogoImage | object | None = _LOGO_UNSET,
    preloaded_attachment_bytes: Mapping[str, bytes] | None = None,
    uploaded_keys: list[str] | None = None,
) -> SalesDocument:
    """Issue a draft: check it, number it, post it, and file it.

    The order is not negotiable. Compliance runs **first**, on the document as it
    stands, because everything after it is irreversible: there is no way to take
    a number back out of the series, and no edit path to fix a posted voucher.

    ``today`` and ``now`` are parameters rather than clock reads so a caller (a
    test, or a future backdated-issue feature) decides what the document's date
    is, and so the e-invoice rule's cutover can be exercised from both sides.
    """
    # Preload company logo and EHF-embeddable attachment blobs OUTSIDE DB locks
    # so R2 GET I/O never runs under SalesDocument/DocumentSeries/Journal locks.
    _require_valid_document_pk(document_pk)
    resolved_logo = await preload_logo_lock_free(
        db, storage, company=company, preloaded_logo=preloaded_logo
    )
    resolved_attachments = await preload_draft_ehf_attachments_lock_free(
        db,
        storage,
        company=company,
        document_pk=document_pk,
        preloaded_attachment_bytes=preloaded_attachment_bytes,
    )

    # Pre-fetch Norges Bank FX rate OUTSIDE SalesDocument FOR UPDATE when the
    # draft needs an automatic rate, then lock the draft and re-verify currency/date.
    document, issue_date, resolved_fx = await lock_draft_with_prefetched_rate(
        db,
        company=company,
        document_pk=document_pk,
        today=today,
        prefetched_fx=prefetched_fx,
    )

    # Re-snapshot seller details on supply / issue date (mval § 15-11) and
    # refresh linked customer details from the party register so edits made
    # after creating the draft (such as adding a missing orgnr or new address)
    # are captured on the immutable issued document and frozen EHF XML.
    snapshot_on = (
        issue_date
        if document.supplements_document_pk is not None
        else (document.delivery_date or issue_date)
    )
    _snapshot_seller(document, company, on=snapshot_on)
    if document.party is not None and document.party.company_id == company.id:
        _snapshot_buyer(document, document.party)

    # Apply NOK=1 or pre-fetched Norges Bank midkurs before compliance (§ 5-1-1 nr. 6).
    if document.currency_code == "NOK":
        if document.exchange_rate is None:
            document.exchange_rate = Decimal("1")
        document.exchange_rate_date = None
    elif (
        document.currency_code in SUPPORTED_CURRENCIES
        and document.exchange_rate is None
        and resolved_fx is not None
    ):
        document.exchange_rate = resolved_fx.kroner_per_unit
        document.exchange_rate_date = resolved_fx.quoted_on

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
        if att.storage_key in resolved_attachments:
            raw_bytes = resolved_attachments[att.storage_key]
        else:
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

    # Verify chart accounts (and auto-seed 3200 on legacy companies) BEFORE
    # locking FinancialYear / DocumentSeries: kontoplan.create_account locks all
    # open FinancialYear rows FOR SHARE in ascending order, so doing this first
    # avoids AB-BA lock inversion with concurrent year closes and fails fast on
    # missing or deactivated accounts before taking series locks.
    needed_accounts = {RECEIVABLES_ACCOUNT, OUTPUT_VAT_ACCOUNT} | {
        line.income_account_number for line in document.lines
    }
    await _accounts(db, company, needed_accounts, require_active=True)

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
    await archive_document_pdf(
        db,
        storage,
        company=company,
        document=document,
        transaction=transaction,
        user_id=user_id,
        attachment_names=[att.filename for att in draft_attachments],
        preloaded_logo=resolved_logo,
        uploaded_keys=uploaded_keys,
    )
    return document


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
    preloaded_logo: logo_service.LogoImage | object | None = _LOGO_UNSET,
    uploaded_keys: list[str] | None = None,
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
    _require_valid_document_pk(document_pk)
    resolved_logo = await preload_logo_lock_free(
        db, storage, company=company, preloaded_logo=preloaded_logo
    )
    await db.execute(
        select(SalesDocument.id)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    original = await get_document(
        db, company=company, document_pk=document_pk, populate_existing=True
    )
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
        await db.scalars(
            _document_query().where(
                SalesDocument.company_id == company.id,
                SalesDocument.credits_document_pk == original.id,
            )
        )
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
        if document_discount_rate is not None or document_discount_amount is not None:
            checked_rate, checked_amount = _validate_document_discount(
                document_discount_rate if document_discount_rate is not None else ZERO,
                document_discount_amount if document_discount_amount is not None else ZERO,
            )
            if checked_rate > ZERO or checked_amount > ZERO:
                raise InvalidDiscountError(
                    "fakturarabatt på kreditnota kan bare oppgis sammen med egne linjer "
                    "(delkreditnota); for full kreditnota kopieres rabatten fra originalfakturaen"
                )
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
            if not strip_illegal_xml_chars(item.description).strip():
                raise InvalidLineError("linjebeskrivelsen kan ikke være tom")
        priced_on = original.delivery_date or original.issue_date or issue_date
        credit_lines = await _build_lines(
            db, company, lines, priced_on=priced_on, require_active_accounts=False
        )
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
        document_number=None,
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

    # Validate totals, NOK restatement, and per-VAT-code caps BEFORE acquiring
    # FinancialYear / DocumentSeries locks so rejected requests never consume
    # a document number or serialize concurrent issuers.
    credit_computed = totals(credit)
    if credit_computed.payable <= ZERO:
        raise InvalidLineError("kreditnotaen må ha et beløp større enn null")
    if credit.currency_code != "NOK":
        credit_nok = nok_restatement(credit, credit_computed)
        if credit_nok is not None and credit_nok.payable_nok <= ZERO:
            raise InvalidLineError("kreditnotaen gir et omregnet beløp på 0,00 kr i NOK")
    credit_categories = {sub.category for sub in credit_computed.subtotals}
    if not original.seller_vat_registered and (
        credit_computed.tax_total > ZERO or VatCategory.STANDARD in credit_categories
    ):
        raise InvalidLineError(
            "selskapet var ikke mva-registrert på fakturaen og kan ikke kreditere merverdiavgift"
        )
    if (
        is_partial_custom
        and not original.seller_vat_registered
        and VatCategory.EXPORT in credit_categories
    ):
        raise InvalidLineError(
            "mva-kode 52 (utførsel) krever at selskapet var registrert i "
            "Merverdiavgiftsregisteret; bruk mva-kode 0 (Ikke mva-registrert)"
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

    # Pre-seed 3200 (if used on a partial credit note) and verify chart accounts
    # BEFORE locking FinancialYear / DocumentSeries so kontoplan.create_account
    # cannot invert FinancialYear FOR SHARE lock order. Partial credit notes
    # allow deactivated revenue accounts so historical invoices stay creditable.
    if is_partial_custom and original.transaction_pk is not None:
        needed_credit_accounts = {RECEIVABLES_ACCOUNT, OUTPUT_VAT_ACCOUNT} | {
            line.income_account_number for line in credit.lines
        }
        await _accounts(db, company, needed_credit_accounts, require_active=False)

    # Canonical lock order: FinancialYear (FOR SHARE) -> DocumentSeries -> Journal(SALG)
    # matching issue() and preventing 3-way deadlocks with period_locks / arsoppgjor.
    financial_year = (
        await ledger_service.ensure_financial_year(db, company, issue_date.year, on=issue_date)
        if original.transaction_pk is not None
        else None
    )
    credit.document_number = await _next_document_number(db, company, issue_date=issue_date)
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
            assert financial_year is not None  # noqa: S101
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
    else:  # pragma: no cover - unreachable through the public API
        voucher = None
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

    if voucher is not None:
        await archive_document_pdf(
            db,
            storage,
            company=company,
            document=credit,
            transaction=voucher,
            user_id=user_id,
            preloaded_logo=resolved_logo,
            uploaded_keys=uploaded_keys,
        )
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
