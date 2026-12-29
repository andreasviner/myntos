"""Creating, updating, deleting, and copying invoice drafts."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today, utc_now
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.faktura.errors import InvoiceNotFoundError, NotACustomerError
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    DEFAULT_PAYMENT_TERM_DAYS,
    DEFAULT_PDF_STYLE,
    DocumentType,
    InvoiceStatus,
    PdfStyle,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.country import validate_country_code
from myntos.domain.ledger.models import (
    Company,
    CompanyBankAccount,
    DimensionType,
    DimensionValue,
    Party,
    PartyType,
)
from myntos.domain.ledger.posting import ZERO
from myntos.storage.base import DocumentStorage

from ._common import (
    _MAX_PG_INT32,
    LineInput,
    _assert_draft,
    _normalize_note,
    _require_valid_document_pk,
    get_document,
    logger,
)
from .validation import (
    _build_lines,
    _clean_optional_buyer_orgnr,
    _clean_optional_text,
    _clean_reference,
    _snapshot_buyer,
    _snapshot_seller,
    _validate_document_discount,
    _validate_exchange_rate,
    _validate_issue_date,
    _validate_pdf_style,
    company_pdf_style_of,
    validate_currency,
    validate_language,
)


async def create_draft(
    db: AsyncSession,
    *,
    company: Company,
    party_pk: int | None = None,
    buyer_name: str | None = None,
    buyer_orgnr: str | None = None,
    buyer_address_line: str | None = None,
    buyer_postal_code: str | None = None,
    buyer_city: str | None = None,
    buyer_country: str | None = None,
    buyer_is_business: bool = True,
    issue_date: date | None = None,
    delivery_date: date | None = None,
    delivery_place: str | None = None,
    due_date: date | None = None,
    buyer_reference: str | None = None,
    order_reference: str | None = None,
    payment_reference: str | None = None,
    payment_reference_auto: bool | None = None,
    bank_account_pk: int | None = None,
    note: str | None = None,
    reverse_charge: bool = False,
    document_discount_rate: Decimal = ZERO,
    document_discount_amount: Decimal = ZERO,
    language: str | None = None,
    pdf_style: str | PdfStyle | None = None,
    currency_code: str = "NOK",
    exchange_rate: Decimal | None = None,
    exchange_rate_date: date | None = None,
    lines: Sequence[LineInput] = (),
    today: date | None = None,
    inherit_party_reference: bool = True,
    sales_order_reference: str | None = None,
    project_reference: str | None = None,
    project_id: int | None = None,
    dimension_value_ids: Sequence[int] = (),
    require_active_project: bool = True,
) -> SalesDocument:
    """Start a new faktura.

    The buyer comes either from a registered customer (``party_pk``) or typed in.
    When ``language`` is omitted and ``party_pk`` names a customer with a default
    ``invoice_language``, that default is carried onto the draft.

    Likewise the customer's standing «Deres referanse» and PO number
    (``Party.default_buyer_reference`` / ``default_order_reference``) when the
    draft is given neither a ``buyer_reference`` nor an ``order_reference``.
    Every path that writes an invoice for a customer (recurring, hours,
    contracts, KI) gets them this way without knowing about it. Our own quote
    number (``sales_order_reference``) and project code (``project_reference``)
    are not references the buyer gave, so they never stand in the way.
    ``inherit_party_reference=False`` is for a caller
    that was told "no reference" explicitly: the API route passes it when the
    request carried either reference key, even as null, so a person who cleared
    the field on the form does not see it come back.
    """
    now = today or oslo_today()
    chosen_issue_date = _validate_issue_date(issue_date) if issue_date is not None else None
    effective_issue_anchor = chosen_issue_date or now
    chosen_party: Party | None = None
    if party_pk is not None:
        chosen_party = await party_service.get_party(db, company=company, party_pk=party_pk)
        if chosen_party.party_type is not PartyType.KUNDE:
            raise NotACustomerError("en faktura kan bare stiles til en kunde")

    resolved_language = validate_language(
        language
        if language is not None
        else (
            chosen_party.invoice_language
            if chosen_party is not None and chosen_party.invoice_language
            else DEFAULT_LANGUAGE
        )
    )
    resolved_pdf_style = (
        _validate_pdf_style(pdf_style)
        if pdf_style is not None
        else company_pdf_style_of(company).value
    )
    resolved_currency = validate_currency(currency_code)
    if (
        inherit_party_reference
        and chosen_party is not None
        and not (buyer_reference or "").strip()
        and not (order_reference or "").strip()
    ):
        buyer_reference = chosen_party.default_buyer_reference
        order_reference = chosen_party.default_order_reference
    if resolved_currency == "NOK":
        resolved_exchange_rate: Decimal | None = Decimal("1")
        resolved_exchange_rate_date: date | None = None
    else:
        resolved_exchange_rate = (
            _validate_exchange_rate(exchange_rate) if exchange_rate is not None else None
        )
        resolved_exchange_rate_date = (
            exchange_rate_date if resolved_exchange_rate is not None else None
        )

    built_lines = await _build_lines(
        db, company, lines, priced_on=delivery_date or effective_issue_anchor
    )
    checked_doc_rate, checked_doc_amount = _validate_document_discount(
        document_discount_rate, document_discount_amount, lines=built_lines
    )

    from myntos.domain.timer import project_dimension
    from myntos.domain.timer.errors import ProjectNotFoundError

    if project_id is not None and (project_id < 1 or project_id > _MAX_PG_INT32):
        raise ProjectNotFoundError("finner ikke prosjektet")
    resolved_project, merged_dim_ids = await project_dimension.resolve_project_dimension_ids(
        db,
        company=company,
        project_id=project_id,
        dimension_value_ids=dimension_value_ids,
        require_active=require_active_project,
    )
    if merged_dim_ids and require_active_project:
        await dimension_service.resolve(db, company=company, value_ids=merged_dim_ids)
    elif merged_dim_ids:
        for dim_id in merged_dim_ids:
            await dimension_service.get_value(db, company=company, value_pk=dim_id)
    resolved_project_ref = _clean_reference(project_reference)
    if resolved_project_ref is None and resolved_project is not None:
        resolved_project_ref = _clean_reference(resolved_project.code)

    chosen_bank: CompanyBankAccount | None = None
    if bank_account_pk is not None:
        chosen_bank = await ledger_service.get_bank_account(
            db, company=company, bank_account_pk=bank_account_pk
        )
        if not chosen_bank.is_invoice_eligible:
            from myntos.domain.ledger.errors import InvalidBankAccountError

            raise InvalidBankAccountError(
                "en aksjemegler- eller annen innskuddskonto kan ikke brukes som "
                "mottakerkonto på faktura"
            )
    primary_bank = company.primary_bank_account
    effective_bank = (
        chosen_bank
        if chosen_bank is not None
        else (
            primary_bank
            if primary_bank is not None and getattr(primary_bank, "is_invoice_eligible", True)
            else None
        )
    )
    resolved_buyer_country = (
        (chosen_party.country or "NO").strip().upper()
        if chosen_party is not None
        else (
            validate_country_code(buyer_country)
            if (buyer_country is not None and buyer_country.strip())
            else "NO"
        )
    )
    is_domestic_nok = (
        (company.country or "NO").strip().upper() == "NO"
        and resolved_buyer_country == "NO"
        and resolved_currency == "NOK"
    )
    cleaned_payment_ref = strip_illegal_xml_chars(payment_reference or "").strip() or None
    if payment_reference_auto is None:
        # Automatic KID only defaults on for domestic NOK invoices when the
        # seller bank account declares an active Nets OCR agreement (otherwise
        # Norwegian banks reject KID payments with INVALID_OCR, and
        # international/IBAN payments cannot carry a Norwegian KID).
        resolved_payment_ref_auto = (
            False
            if cleaned_payment_ref is not None
            else bool(
                is_domestic_nok
                and effective_bank is not None
                and getattr(effective_bank, "ocr_enabled", False)
            )
        )
    else:
        resolved_payment_ref_auto = payment_reference_auto

    document = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTKAST,
        buyer_name=strip_illegal_xml_chars(buyer_name or "").strip(),
        buyer_is_business=buyer_is_business,
        issue_date=chosen_issue_date,
        delivery_date=delivery_date,
        delivery_place=(
            strip_illegal_xml_chars(delivery_place).strip() or None
            if delivery_place is not None
            else None
        ),
        due_date=due_date or effective_issue_anchor + timedelta(days=DEFAULT_PAYMENT_TERM_DAYS),
        currency_code=resolved_currency,
        exchange_rate=resolved_exchange_rate,
        exchange_rate_date=resolved_exchange_rate_date,
        buyer_reference=_clean_reference(buyer_reference),
        order_reference=_clean_reference(order_reference),
        sales_order_reference=_clean_reference(sales_order_reference),
        project_reference=resolved_project_ref,
        project_id=resolved_project.id if resolved_project is not None else None,
        # A manual reference and an automatic one are mutually exclusive.
        payment_reference=None if resolved_payment_ref_auto else cleaned_payment_ref,
        payment_reference_auto=resolved_payment_ref_auto,
        bank_account_id=chosen_bank.id if chosen_bank is not None else None,
        note=_normalize_note(note),
        reverse_charge=reverse_charge,
        document_discount_rate=checked_doc_rate,
        document_discount_amount=checked_doc_amount,
        language=resolved_language,
        pdf_style=resolved_pdf_style,
        # Snapshot placeholders; overwritten immediately below.
        seller_name=company.name,
        seller_orgnr=company.orgnr,
    )
    _snapshot_seller(document, company, on=delivery_date or effective_issue_anchor)

    if chosen_party is not None:
        _snapshot_buyer(document, chosen_party)
    else:
        document.buyer_orgnr = _clean_optional_buyer_orgnr(buyer_orgnr)
        document.buyer_address_line = _clean_optional_text(buyer_address_line)
        document.buyer_postal_code = _clean_optional_text(buyer_postal_code)
        document.buyer_city = _clean_optional_text(buyer_city)
        document.buyer_country = resolved_buyer_country

    document.lines = built_lines
    document.set_dimension_value_ids(merged_dim_ids)
    if resolved_project is not None:
        document.project = resolved_project
    db.add(document)
    await db.flush()
    return document


async def update_draft(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    party_pk: int | None = None,
    buyer_name: str | None = None,
    buyer_orgnr: str | None = None,
    clear_buyer_orgnr: bool = False,
    buyer_address_line: str | None = None,
    clear_buyer_address_line: bool = False,
    buyer_postal_code: str | None = None,
    clear_buyer_postal_code: bool = False,
    buyer_city: str | None = None,
    clear_buyer_city: bool = False,
    buyer_country: str | None = None,
    buyer_is_business: bool | None = None,
    issue_date: date | None = None,
    clear_issue_date: bool = False,
    delivery_date: date | None = None,
    clear_delivery_date: bool = False,
    delivery_place: str | None = None,
    clear_delivery_place: bool = False,
    due_date: date | None = None,
    clear_due_date: bool = False,
    buyer_reference: str | None = None,
    order_reference: str | None = None,
    payment_reference: str | None = None,
    payment_reference_auto: bool | None = None,
    bank_account_pk: int | None = None,
    clear_bank_account: bool = False,
    note: str | None = None,
    reverse_charge: bool | None = None,
    document_discount_rate: Decimal | None = None,
    document_discount_amount: Decimal | None = None,
    language: str | None = None,
    pdf_style: str | PdfStyle | None = None,
    currency_code: str | None = None,
    exchange_rate: Decimal | None = None,
    clear_exchange_rate: bool = False,
    exchange_rate_date: date | None = None,
    clear_exchange_rate_date: bool = False,
    lines: Sequence[LineInput] | None = None,
    today: date | None = None,
    sales_order_reference: str | None = None,
    project_reference: str | None = None,
    project_id: int | None = None,
    clear_project: bool = False,
    dimension_value_ids: Sequence[int] | None = None,
) -> SalesDocument:
    """Change a draft. Refuses once the document has been issued."""
    # Lock the draft row before checking status or calling Norges Bank so two
    # concurrent issue() calls cannot both pass _assert_draft and allocate two
    # invoice numbers / duplicate SALG vouchers.
    _require_valid_document_pk(document_pk)
    locked = await db.scalar(
        select(SalesDocument)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")
    document = await get_document(
        db, company=company, document_pk=document_pk, populate_existing=True
    )
    _assert_draft(document)
    if clear_bank_account:
        document.bank_account_id = None
    elif bank_account_pk is not None:
        chosen = await ledger_service.get_bank_account(
            db, company=company, bank_account_pk=bank_account_pk
        )
        if not chosen.is_invoice_eligible:
            from myntos.domain.ledger.errors import InvalidBankAccountError

            raise InvalidBankAccountError(
                "en aksjemegler- eller annen innskuddskonto kan ikke brukes som "
                "mottakerkonto på faktura"
            )
        document.bank_account_id = chosen.id

    if party_pk is not None:
        party = await party_service.get_party(db, company=company, party_pk=party_pk)
        if party.party_type is not PartyType.KUNDE:
            raise NotACustomerError("en faktura kan bare stiles til en kunde")
        _snapshot_buyer(document, party)
    elif buyer_name is not None:
        detaching_party = document.party_id is not None
        document.party = None
        document.party_id = None
        document.buyer_name = strip_illegal_xml_chars(buyer_name).strip()
        if detaching_party:
            # Switching from a linked customer record to an inline buyer drops
            # the old party's snapshot so stale orgnr/address/country never leak.
            document.buyer_orgnr = _clean_optional_buyer_orgnr(buyer_orgnr)
            document.buyer_address_line = _clean_optional_text(buyer_address_line)
            document.buyer_postal_code = _clean_optional_text(buyer_postal_code)
            document.buyer_city = _clean_optional_text(buyer_city)
            document.buyer_country = (
                validate_country_code(buyer_country)
                if (buyer_country is not None and buyer_country.strip())
                else "NO"
            )
        else:
            if clear_buyer_orgnr:
                document.buyer_orgnr = None
            elif buyer_orgnr is not None:
                document.buyer_orgnr = _clean_optional_buyer_orgnr(buyer_orgnr)
            if clear_buyer_address_line:
                document.buyer_address_line = None
            elif buyer_address_line is not None:
                document.buyer_address_line = _clean_optional_text(buyer_address_line)
            if clear_buyer_postal_code:
                document.buyer_postal_code = None
            elif buyer_postal_code is not None:
                document.buyer_postal_code = _clean_optional_text(buyer_postal_code)
            if clear_buyer_city:
                document.buyer_city = None
            elif buyer_city is not None:
                document.buyer_city = _clean_optional_text(buyer_city)
            if buyer_country is not None:
                document.buyer_country = (
                    validate_country_code(buyer_country) if buyer_country.strip() else "NO"
                )
    elif document.party_id is None:
        if clear_buyer_orgnr:
            document.buyer_orgnr = None
        elif buyer_orgnr is not None:
            document.buyer_orgnr = _clean_optional_buyer_orgnr(buyer_orgnr)
        if clear_buyer_address_line:
            document.buyer_address_line = None
        elif buyer_address_line is not None:
            document.buyer_address_line = _clean_optional_text(buyer_address_line)
        if clear_buyer_postal_code:
            document.buyer_postal_code = None
        elif buyer_postal_code is not None:
            document.buyer_postal_code = _clean_optional_text(buyer_postal_code)
        if clear_buyer_city:
            document.buyer_city = None
        elif buyer_city is not None:
            document.buyer_city = _clean_optional_text(buyer_city)
        if buyer_country is not None:
            document.buyer_country = (
                validate_country_code(buyer_country) if buyer_country.strip() else "NO"
            )
    elif document.party is not None and document.party.company_id == company.id:
        # Refresh linked customer details on save so corrections made in the
        # party register (e.g. adding a missing orgnr or updated address) reach
        # existing drafts the same way seller edits do.
        _snapshot_buyer(document, document.party)

    if buyer_is_business is not None:
        document.buyer_is_business = buyer_is_business
    if clear_issue_date:
        document.issue_date = None
    elif issue_date is not None:
        document.issue_date = _validate_issue_date(issue_date)
    if clear_delivery_date:
        document.delivery_date = None
    elif delivery_date is not None:
        document.delivery_date = delivery_date
    effective_anchor = (
        (document.issue_date or today or oslo_today())
        if document.supplements_document_pk is not None
        else (document.delivery_date or document.issue_date or today or oslo_today())
    )
    _snapshot_seller(document, company, on=effective_anchor)
    if clear_delivery_place:
        document.delivery_place = None
    elif delivery_place is not None:
        document.delivery_place = strip_illegal_xml_chars(delivery_place).strip() or None
    if clear_due_date:
        document.due_date = None
    elif due_date is not None:
        document.due_date = due_date
    # An empty string is how a form clears a reference; ``None`` leaves it.
    if buyer_reference is not None:
        document.buyer_reference = _clean_reference(buyer_reference)
    if order_reference is not None:
        document.order_reference = _clean_reference(order_reference)
    if sales_order_reference is not None:
        document.sales_order_reference = _clean_reference(sales_order_reference)
    if project_reference is not None:
        document.project_reference = _clean_reference(project_reference)
    if clear_project or project_id is not None or dimension_value_ids is not None:
        from myntos.domain.timer import project_dimension

        old_project_dim_id: int | None = None
        if document.project is not None:
            old_project_dim_id = document.project.dimension_value_id

        base_dims = (
            list(dimension_value_ids)
            if dimension_value_ids is not None
            else document.get_dimension_value_ids()
        )
        if clear_project:
            if old_project_dim_id is not None and dimension_value_ids is None:
                base_dims = [d for d in base_dims if d != old_project_dim_id]
            document.project_id = None
            document.project = None
            if base_dims:
                await dimension_service.resolve(db, company=company, value_ids=base_dims)
            document.set_dimension_value_ids(base_dims)
        elif project_id is not None:
            from myntos.domain.timer.errors import ProjectNotFoundError

            if project_id < 1 or project_id > _MAX_PG_INT32:
                raise ProjectNotFoundError("finner ikke prosjektet")
            if old_project_dim_id is not None and dimension_value_ids is None:
                base_dims = [d for d in base_dims if d != old_project_dim_id]
            resolved_project, merged_dims = await project_dimension.resolve_project_dimension_ids(
                db,
                company=company,
                project_id=project_id,
                dimension_value_ids=base_dims,
            )
            if merged_dims:
                await dimension_service.resolve(db, company=company, value_ids=merged_dims)
            document.project_id = resolved_project.id if resolved_project is not None else None
            document.project = resolved_project
            document.set_dimension_value_ids(merged_dims)
            if (
                project_reference is None
                and document.project_reference is None
                and resolved_project is not None
            ):
                document.project_reference = _clean_reference(resolved_project.code)
        else:
            effective_dims = list(base_dims)
            preserved_proj_dim_id: int | None = None
            if document.project_id is not None:
                (
                    linked_project,
                    effective_dims,
                ) = await project_dimension.resolve_project_dimension_ids(
                    db,
                    company=company,
                    project_id=document.project_id,
                    dimension_value_ids=effective_dims,
                    require_active=False,
                )
                if (
                    linked_project is not None
                    and not linked_project.active
                    and linked_project.dimension_value_id is not None
                ):
                    preserved_proj_dim_id = linked_project.dimension_value_id
            if preserved_proj_dim_id is not None:
                # Preserve an already-linked inactive project's PROSJEKT dimension
                # while still enforcing full active/unique/type checks on caller choices.
                if len(set(effective_dims)) != len(effective_dims):
                    raise dimension_service.InvalidDimensionError(
                        "den samme verdien er valgt to ganger på én linje"
                    )
                if len(effective_dims) > dimension_service.MAX_PER_LINE:
                    raise dimension_service.InvalidDimensionError(
                        f"en linje kan ha høyst {dimension_service.MAX_PER_LINE} dimensjoner"
                    )
                caller_dims = [d for d in effective_dims if d != preserved_proj_dim_id]
                resolved_caller = (
                    await dimension_service.resolve(db, company=company, value_ids=caller_dims)
                    if caller_dims
                    else ()
                )
                proj_dim_val = await dimension_service.get_value(
                    db, company=company, value_pk=preserved_proj_dim_id
                )
                if any(
                    val.dimension_type_id == proj_dim_val.dimension_type_id
                    for val in resolved_caller
                ):
                    raise dimension_service.InvalidDimensionError(
                        f"en linje kan ha bare en verdi for "
                        f"«{proj_dim_val.dimension_type.description}». Er beløpet delt "
                        "mellom to, før det som to linjer"
                    )
            elif effective_dims:
                await dimension_service.resolve(db, company=company, value_ids=effective_dims)
            document.set_dimension_value_ids(effective_dims)
    if payment_reference is not None:
        document.payment_reference = strip_illegal_xml_chars(payment_reference).strip() or None
        document.payment_reference_auto = False
    if payment_reference_auto is not None:
        document.payment_reference_auto = payment_reference_auto
        if payment_reference_auto:
            document.payment_reference = None
    if note is not None:
        document.note = _normalize_note(note)
    if reverse_charge is not None:
        document.reverse_charge = reverse_charge
    if language is not None:
        document.language = validate_language(language)
    if pdf_style is not None:
        document.pdf_style = _validate_pdf_style(pdf_style)

    previous_currency = document.currency_code
    if currency_code is not None:
        document.currency_code = validate_currency(currency_code)
    if document.currency_code == "NOK":
        document.exchange_rate = Decimal("1")
        document.exchange_rate_date = None
    elif clear_exchange_rate:
        document.exchange_rate = None
        document.exchange_rate_date = None
    elif exchange_rate is not None:
        document.exchange_rate = _validate_exchange_rate(exchange_rate)
        document.exchange_rate_date = exchange_rate_date
    elif document.currency_code != previous_currency:
        # Drop the previous currency's rate so issue() fetches the new
        # currency's Norges Bank rate rather than silently reusing a stale one.
        document.exchange_rate = None
        document.exchange_rate_date = None
    elif clear_exchange_rate_date:
        document.exchange_rate_date = None
    elif exchange_rate_date is not None and document.exchange_rate is not None:
        document.exchange_rate_date = exchange_rate_date

    next_lines: list[SalesDocumentLine] = list(document.lines)
    if lines is not None:
        replacement = await _build_lines(
            db,
            company,
            lines,
            priced_on=effective_anchor,
        )
        next_lines = replacement

    next_rate = (
        document_discount_rate
        if document_discount_rate is not None
        else document.document_discount_rate
    )
    next_amount = (
        document_discount_amount
        if document_discount_amount is not None
        else document.document_discount_amount
    )
    checked_rate, checked_amount = _validate_document_discount(
        next_rate, next_amount, lines=next_lines
    )
    document.document_discount_rate = checked_rate
    document.document_discount_amount = checked_amount

    if lines is not None:
        document.lines.clear()
        await db.flush()
        document.lines = next_lines
    await db.flush()
    return document


async def delete_draft(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    storage: DocumentStorage | None = None,
) -> None:
    """Discard a draft.

    Legitimate precisely because a draft has no number: nothing was issued, so
    nothing is missing from the series afterwards. The same call on an issued
    document is refused; that one is corrected with a kreditnota.
    """
    # Lock the draft row before checking status or calling Norges Bank so two
    # concurrent issue() calls cannot both pass _assert_draft and allocate two
    # invoice numbers / duplicate SALG vouchers.
    _require_valid_document_pk(document_pk)
    locked = await db.scalar(
        select(SalesDocument)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")
    document = await get_document(
        db, company=company, document_pk=document_pk, populate_existing=True
    )
    _assert_draft(document)
    attachment_keys = list(
        await db.scalars(
            select(InvoiceExtraAttachment.storage_key).where(
                InvoiceExtraAttachment.company_id == company.id,
                InvoiceExtraAttachment.sales_document_id == document.id,
            )
        )
    )
    # Restore any quote that was converted into this draft so deleting an
    # unissued draft never leaves the source quote stuck in status 'fakturert'.
    from myntos.domain.identity import pitr_ledger
    from myntos.domain.tilbud.models import Quote, QuoteStatus

    linked_quotes = list(
        await db.scalars(
            select(Quote)
            .where(
                Quote.company_id == company.id,
                Quote.converted_invoice_id == document.id,
            )
            .order_by(Quote.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    for linked_quote in linked_quotes:
        linked_quote.converted_invoice_id = None
        if linked_quote.status is QuoteStatus.FAKTURERT:
            linked_quote.status = (
                QuoteStatus.AKSEPTERT if linked_quote.accepted_at is not None else QuoteStatus.SENDT
            )
            linked_quote.updated_at = utc_now()

    # Explicitly release any project time entries or rebill outlays linked to
    # this draft so both ``invoiced_document_id`` and ``invoiced_at`` are
    # cleared cleanly (DB ``ON DELETE SET NULL`` clears only the FK column and
    # leaves stale ``invoiced_at`` timestamps behind).
    from myntos.domain.timer.entries import release_entries_for_credited_invoice

    await release_entries_for_credited_invoice(db, company_id=company.id, document_id=document.id)

    await db.delete(document)
    await db.flush()
    if storage is not None and attachment_keys:
        bound_storage = storage
        keys_to_delete = tuple(attachment_keys)

        async def _delete_draft_blobs() -> None:
            for key in keys_to_delete:
                try:
                    await bound_storage.delete(key)
                except Exception:  # pragma: no cover - best-effort draft blob cleanup
                    logger.exception("Could not delete draft invoice attachment blob %s", key)

        pitr_ledger.schedule_post_commit(db, _delete_draft_blobs)


async def copy_as_draft(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    today: date | None = None,
) -> SalesDocument:
    """Create a fresh draft sales invoice copied from an existing document.

    Copies buyer details, line items, discounts, currency, language, references,
    delivery place, note (for invoices, not credit notes' reversal wording), and
    bank account choice (falling back to the current primary account if closed).

    Never copies fields that belong to a single issued document: document number,
    issue date, ledger voucher, frozen EHF XML, attachments, old KID (automatic
    KID is regenerated at issue; manual KID is cleared so two invoices never
    collide in OCR reconciliation), or stale foreign-currency exchange rates.
    """
    source = await get_document(db, company=company, document_pk=document_pk)
    now = today or oslo_today()

    # Preserve the original payment-term span (e.g. 30 days) when sensible,
    # anchored to today so a copied invoice never inherits a past due date.
    term_days = DEFAULT_PAYMENT_TERM_DAYS
    anchor = source.issue_date or source.delivery_date
    if source.due_date is not None and anchor is not None:
        delta = (source.due_date - anchor).days
        if 0 <= delta <= 365:
            term_days = delta

    active_bank_account_pk = (
        source.bank_account_id
        if source.bank_account_id is not None
        and any(
            acc.id == source.bank_account_id and getattr(acc, "is_invoice_eligible", True)
            for acc in company.bank_accounts
        )
        else None
    )

    copied_lines = [
        LineInput(
            description=line.description,
            quantity=line.quantity,
            unit_price=line.unit_price,
            tax_code=line.tax_code,
            unit_code=line.unit_code,
            discount_rate=line.discount_rate,
            income_account_number=line.income_account_number,
        )
        for line in source.lines
    ]

    source_project_active = source.project is not None and source.project.active
    raw_dim_ids = source.get_dimension_value_ids()
    if source.project is not None and not source_project_active:
        inactive_proj_dim = source.project.dimension_value_id
        if inactive_proj_dim is not None:
            raw_dim_ids = [dim_id for dim_id in raw_dim_ids if dim_id != inactive_proj_dim]
    active_dim_ids: list[int] = []
    if raw_dim_ids:
        active_set = set(
            await db.scalars(
                select(DimensionValue.id)
                .join(DimensionType, DimensionType.id == DimensionValue.dimension_type_id)
                .where(
                    DimensionType.company_id == company.id,
                    DimensionType.is_active.is_(True),
                    DimensionValue.is_active.is_(True),
                    DimensionValue.id.in_(raw_dim_ids),
                )
            )
        )
        active_dim_ids = [dim_id for dim_id in raw_dim_ids if dim_id in active_set]

    return await create_draft(
        db,
        company=company,
        party_pk=source.party_id,
        buyer_name=None if source.party_id is not None else source.buyer_name,
        buyer_orgnr=None if source.party_id is not None else source.buyer_orgnr,
        buyer_address_line=None if source.party_id is not None else source.buyer_address_line,
        buyer_postal_code=None if source.party_id is not None else source.buyer_postal_code,
        buyer_city=None if source.party_id is not None else source.buyer_city,
        buyer_country=None if source.party_id is not None else source.buyer_country,
        buyer_is_business=source.buyer_is_business,
        delivery_date=now,
        delivery_place=source.delivery_place,
        due_date=now + timedelta(days=term_days),
        buyer_reference=source.buyer_reference,
        order_reference=source.order_reference,
        sales_order_reference=source.sales_order_reference,
        project_reference=source.project_reference,
        project_id=source.project_id if source_project_active else None,
        dimension_value_ids=active_dim_ids,
        payment_reference=None,
        payment_reference_auto=False if not source.payment_reference_auto else None,
        bank_account_pk=active_bank_account_pk,
        note=None if source.is_credit_note else source.note,
        reverse_charge=source.reverse_charge,
        document_discount_rate=source.document_discount_rate,
        document_discount_amount=source.document_discount_amount,
        language=source.language,
        pdf_style=getattr(source, "pdf_style", DEFAULT_PDF_STYLE) or DEFAULT_PDF_STYLE,
        currency_code=source.currency_code,
        exchange_rate=None,
        exchange_rate_date=None,
        lines=copied_lines,
        today=now,
    )
