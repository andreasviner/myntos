"""Outbound EEA document email composition and delivery for invoices, quotes, and reminders.

Split out of :mod:`myntos.domain.faktura.portal` to keep share-link, attachment,
and outbound email delivery cleanly separated while re-exporting public entry
points from :mod:`myntos.domain.faktura.portal`.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.auth.tokens import generate_token, hash_token
from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.core.doc_mail import (
    DocumentAttachment,
    DocumentMailNotConfiguredError,
    InlineImage,
    is_eea_doc_mail_configured,
)
from myntos.core.formatting import format_document_date
from myntos.db.session import release_db_before_io
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import pdf as faktura_pdf
from myntos.domain.faktura import reminders_pdf
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import ReminderNotFoundError
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    InvoiceReminder,
    ReminderKind,
    SalesDocument,
)
from myntos.domain.faktura.portal_email import (
    compose_email_bodies as _compose_email_bodies,
)
from myntos.domain.faktura.portal_email import (
    email_logo_content_id,
    format_email_date,
    format_norwegian_account,
    is_norwegian_bban,
)
from myntos.domain.faktura.portal_email import (
    format_email_amount as _format_nok,
)
from myntos.domain.faktura.portal_errors import InvalidPortalRequestError
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentShareLink,
    InvoiceExtraAttachment,
    ShareDocumentKind,
)
from myntos.domain.faktura.reminders.rates import ReminderPreview
from myntos.domain.faktura.service._common import _MAX_PG_INT32
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.ledger.bankkonto import format_iban
from myntos.domain.ledger.models import Company, Party
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.tilbud import pdf as tilbud_pdf
from myntos.domain.tilbud import service as tilbud_service
from myntos.domain.tilbud.models import Quote, QuoteKind, QuoteStatus
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

# Stage-scoped negative sentinel encoding for unlinked staged auto-purring logs:
# - Legacy unsequenced sentinels:      [-9_999_999, -1]              -> (doc_id, None)
# - Stage-scoped sentinels (seq 1..99): [-999_999_999, -10_000_001]  -> (doc_id, seq)
# - Large-ID / seq>99 fallback:        [-2_147_483_647, -1_000_000_001] -> (doc_id, None)
# All three negative ranges are strictly disjoint within signed 32-bit PostgreSQL INTEGER.
_STAGED_PURRING_SEQ_MULTIPLIER = 10_000_000
_STAGED_PURRING_MAX_SEQ = 99
_STAGED_PURRING_OVERFLOW_OFFSET = 1_000_000_000
_STAGED_PURRING_MAX_DOC_ID = 2_147_483_647 - _STAGED_PURRING_OVERFLOW_OFFSET


def staged_purring_ref_id(document_id: int, sequence_no: int) -> int:
    """Return a stage-scoped negative ``DocumentEmailLog.document_ref_id`` sentinel."""
    if document_id <= 0 or document_id > _STAGED_PURRING_MAX_DOC_ID:
        raise ValueError(f"document_id out of staged purring sentinel range: {document_id}")
    if sequence_no < 1:
        raise ValueError(f"sequence_no must be >= 1, got {sequence_no}")
    if document_id < _STAGED_PURRING_SEQ_MULTIPLIER and sequence_no <= _STAGED_PURRING_MAX_SEQ:
        return -(sequence_no * _STAGED_PURRING_SEQ_MULTIPLIER + document_id)
    return -(_STAGED_PURRING_OVERFLOW_OFFSET + document_id)


def staged_purring_lookup_ref_ids(document_id: int, sequence_no: int) -> tuple[int, ...]:
    """Return the negative sentinel IDs that can match ``(document_id, sequence_no)``.

    Only includes the legacy unsequenced ``-document_id`` sentinel when
    ``document_id < _STAGED_PURRING_SEQ_MULTIPLIER``, because for larger IDs
    ``-document_id`` falls inside the stage-scoped range of another invoice.
    """
    stage_ref = staged_purring_ref_id(document_id, sequence_no)
    if document_id < _STAGED_PURRING_SEQ_MULTIPLIER:
        return (stage_ref, -document_id)
    return (stage_ref,)


def decode_staged_purring_ref_id(ref_id: int) -> tuple[int | None, int | None]:
    """Decode a negative staged purring sentinel into ``(sales_document_id, sequence_no)``.

    Returns ``(None, None)`` for non-negative (linked ``InvoiceReminder.id``) values,
    ``(document_id, sequence_no)`` for stage-scoped sentinels, and ``(document_id, None)``
    for legacy or overflow-disjoint unsequenced sentinels.
    """
    if ref_id >= 0:
        return None, None
    abs_val = -ref_id
    if abs_val >= _STAGED_PURRING_OVERFLOW_OFFSET:
        doc_id = abs_val - _STAGED_PURRING_OVERFLOW_OFFSET
        return (doc_id, None) if doc_id > 0 else (None, None)
    if abs_val >= _STAGED_PURRING_SEQ_MULTIPLIER:
        seq, doc_id = divmod(abs_val, _STAGED_PURRING_SEQ_MULTIPLIER)
        return (doc_id, seq) if doc_id > 0 else (None, None)
    return abs_val, None


ListExtraAttachmentsFn = Callable[..., Awaitable[list[InvoiceExtraAttachment]]]


def _purring_email_metadata(
    company: Company,
    document: SalesDocument,
    *,
    kind: ReminderKind,
    sequence_no: int,
    total_amount: object,
    new_due_date: object,
) -> tuple[str, str, str, list[str]]:
    """Build ``(email_language, default_subject, heading, summary_lines)`` for a reminder email."""
    from datetime import date as date_type
    from decimal import Decimal

    assert isinstance(total_amount, Decimal)  # noqa: S101
    assert isinstance(new_due_date, date_type)  # noqa: S101
    email_language = "en" if (document.language or DEFAULT_LANGUAGE) == "en" else "nb"
    currency_code = (document.currency_code or "NOK").upper()
    doc_no = document.document_number or str(document.id)
    has_norwegian_account = is_norwegian_bban(document.seller_bank_account)
    summary_lines: list[str] = []
    if email_language == "en":
        kind_titles_en = {
            "betalingspaminnelse": "Payment reminder",
            "purring": "Overdue notice",
            "inkassovarsel": "Debt collection notice",
        }
        kind_title = kind_titles_en.get(kind.value, "Payment reminder")
        default_subject = f"{kind_title} for invoice {doc_no} from {company.name}"
        heading = f"{kind_title} #{sequence_no} for invoice {doc_no}"
        summary_lines.append(
            f"Total due: {_format_nok(total_amount, currency_code, language='en')}"
        )
        summary_lines.append(f"New due date: {format_document_date(new_due_date, 'en')}")
        if document.seller_bank_account and (has_norwegian_account or not document.seller_iban):
            summary_lines.append(
                f"Account number: {format_norwegian_account(document.seller_bank_account)}"
            )
        if document.seller_iban:
            summary_lines.append(f"IBAN: {format_iban(document.seller_iban)}")
        if document.seller_bic:
            summary_lines.append(f"BIC/SWIFT: {document.seller_bic}")
        if document.payment_reference:
            summary_lines.append(f"KID: {document.payment_reference}")
    else:
        kind_titles = {
            "betalingspaminnelse": "Betalingspåminnelse",
            "purring": "Purring",
            "inkassovarsel": "Inkassovarsel",
        }
        kind_title = kind_titles.get(kind.value, "Purring")
        default_subject = f"{kind_title} på faktura {doc_no} fra {company.name}"
        heading = f"{kind_title} nr. {sequence_no} for faktura {doc_no}"
        summary_lines.append(f"Totalt å betale: {_format_nok(total_amount, currency_code)}")
        summary_lines.append(f"Ny forfallsdato: {format_document_date(new_due_date, 'nb')}")
        if document.seller_bank_account and (has_norwegian_account or not document.seller_iban):
            summary_lines.append(
                f"Kontonummer: {format_norwegian_account(document.seller_bank_account)}"
            )
        if currency_code != "NOK" or not has_norwegian_account:
            if document.seller_iban:
                summary_lines.append(f"IBAN: {format_iban(document.seller_iban)}")
            if document.seller_bic:
                summary_lines.append(f"BIC/SWIFT: {document.seller_bic}")
        if document.payment_reference:
            summary_lines.append(f"KID: {document.payment_reference}")
    return email_language, default_subject, heading, summary_lines


async def _dispatch_portal_email(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_kind: DocumentEmailKind,
    document_ref_id: int,
    recipient_email: str,
    subject: str,
    heading: str,
    summary_lines: list[str],
    email_language: str,
    document_style: str | None,
    attachments: list[DocumentAttachment],
    portal_url: str | None,
    pending_share_link: DocumentShareLink | None = None,
    bcc_email: str | None = None,
    message: str | None = None,
    sent_by_user_id: int | None = None,
    pending_quote_send_id: int | None = None,
    target_party_id: int | None = None,
) -> tuple[DocumentEmailLog, str | None]:
    """Compose HTML/text bodies, release idle DB tx before R2/mail I/O, and persist results."""
    email_style = faktura_service.effective_email_style_of(company, document_style=document_style)
    # Release any read-only DB connection before R2 logo load and SMTP/HTTP mail I/O.
    await release_db_before_io(db)
    email_logo = await logo_service.load_email_logo(storage, company=company)
    inline_images: list[InlineImage] = []
    logo_src: str | None = None
    if email_logo is not None:
        logo_cid = email_logo_content_id()
        logo_src = f"cid:{logo_cid}"
        inline_images.append(
            InlineImage(
                content_id=logo_cid,
                filename="firmalogo.jpg",
                data=email_logo.jpeg_bytes,
                content_type=logo_service.LOGO_CONTENT_TYPE,
            )
        )
    text_body, html_body = _compose_email_bodies(
        heading=heading,
        seller_name=company.name,
        summary_lines=summary_lines,
        custom_message=message,
        portal_url=portal_url,
        language=email_language,
        reply_to=company.email,
        style=email_style,
        logo_src=logo_src,
        logo_layout=email_logo.layout
        if email_logo is not None
        else logo_service.EmailLogoLayout.NONE,
        logo_width_px=email_logo.width_px if email_logo is not None else None,
        logo_height_px=email_logo.height_px if email_logo is not None else None,
    )
    result = await doc_mail.send_document_email(
        db,
        company_id=company.id,
        document_kind=document_kind,
        document_ref_id=document_ref_id,
        recipient_email=recipient_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        attachments=attachments,
        inline_images=inline_images,
        reply_to=company.email,
        bcc_email=bcc_email,
        sender_name=company.name,
        sent_by_user_id=sent_by_user_id,
    )
    needs_flush = False
    locked_quote: Quote | None = None
    if pending_quote_send_id is not None and result.sent:
        # Re-lock Quote FOR UPDATE and transition UTKAST -> SENDT only if still UTKAST
        # so concurrent AKSEPTERT/AVSLATT/FAKTURERT transitions are never reverted.
        locked_quote = await db.scalar(
            select(Quote)
            .options(selectinload(Quote.lines), selectinload(Quote.party))
            .where(Quote.id == pending_quote_send_id, Quote.company_id == company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked_quote is not None and locked_quote.status is QuoteStatus.UTKAST:
            now = utc_now()
            locked_quote.status = QuoteStatus.SENDT
            locked_quote.sent_at = now
            locked_quote.updated_at = now
            needs_flush = True
    if result.sent and pending_share_link is not None:
        # Persist the staged share link only after provider accepted delivery.
        # For quote share links, verify the parent quote still exists under lock
        # so a concurrent draft-quote deletion during SMTP/HTTP I/O cannot raise
        # an FK IntegrityError and roll back the DocumentEmailLog(SENDT) audit row.
        quote_target_exists = True
        if pending_share_link.quote_id is not None:
            if pending_quote_send_id == pending_share_link.quote_id:
                quote_target_exists = locked_quote is not None
            else:
                quote_target_exists = (
                    await db.scalar(
                        select(Quote.id)
                        .where(
                            Quote.id == pending_share_link.quote_id,
                            Quote.company_id == company.id,
                        )
                        .with_for_update(key_share=True)
                    )
                    is not None
                )
        if quote_target_exists:
            db.add(pending_share_link)
            needs_flush = True
        else:
            portal_url = None
    elif not result.sent and pending_share_link is not None:
        portal_url = None
    if result.sent and target_party_id is not None:
        # Remember the first successful recipient email on the customer when none is saved yet.
        party = await db.scalar(
            select(Party).where(Party.id == target_party_id, Party.company_id == company.id)
        )
        if party is not None and not (party.email or "").strip():
            party.email = result.log.recipient_email.strip().lower()
            needs_flush = True
    if needs_flush:
        await db.flush()
    return result.log, portal_url


async def send_staged_purring_email(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document: SalesDocument,
    preview: ReminderPreview,
    recipient_email: str,
    include_share_link: bool = True,
    include_pdf: bool = True,
    sent_by_user_id: int | None = None,
    portal_url_for_token: Callable[[str], str],
) -> tuple[DocumentEmailLog, str | None]:
    """Render and send a staged purring email *before* posting any reminder or GL fee voucher.

    Holds zero DB transactions/locks across network I/O (including staging any
    :class:`DocumentShareLink` in memory and inserting it only if delivery
    succeeds) and leaves zero GL vouchers, zero R2 PDFs, and zero leaked share
    links if delivery fails or the recipient is suppressed.
    """
    require_non_test_company(company, feature="Utsending av dokument på e-post")
    if not is_eea_doc_mail_configured():
        raise DocumentMailNotConfiguredError

    email_language, default_subject, heading, summary_lines = _purring_email_metadata(
        company,
        document,
        kind=preview.kind,
        sequence_no=preview.sequence_no,
        total_amount=preview.total_amount,
        new_due_date=preview.new_due_date,
    )
    attachments: list[DocumentAttachment] = []
    await release_db_before_io(db)
    if include_pdf:
        logo = await logo_service.load_logo(storage, company=company)
        pdf_bytes = reminders_pdf.render_reminder(
            document=document,
            kind=preview.kind,
            sequence_no=preview.sequence_no,
            sent_date=preview.sent_date,
            new_due_date=preview.new_due_date,
            invoice_total=preview.invoice_total,
            previously_paid=preview.previously_paid,
            previously_credited=preview.previously_credited,
            prior_charges=preview.prior_charges,
            principal_amount=preview.principal_amount,
            fee_amount=preview.fee_amount,
            interest_amount=preview.interest_amount,
            interest_rate=preview.interest_rate,
            interest_days=preview.interest_days,
            total_amount=preview.total_amount,
            logo=logo,
            is_test=bool(getattr(company, "is_test", False)),
        )
        attachments.append(
            DocumentAttachment(
                filename=reminders_pdf.filename_for_reminder(
                    document, preview.kind, preview.sequence_no
                ),
                data=pdf_bytes,
                content_type=PDF_CONTENT_TYPE,
            )
        )
    pending_share_link: DocumentShareLink | None = None
    portal_url: str | None = None
    if include_share_link:
        now = utc_now()
        raw_token = generate_token()
        pending_share_link = DocumentShareLink(
            company_id=company.id,
            document_kind=ShareDocumentKind.FAKTURA,
            sales_document_id=document.id,
            quote_id=None,
            token_hash=hash_token(raw_token),
            expires_at=now + timedelta(days=30),
            created_by_user_id=sent_by_user_id,
            created_at=now,
        )
        portal_url = portal_url_for_token(raw_token)
    # Use a stage-scoped negative sentinel while staged so failed or post-send-errored
    # logs never collide with positive InvoiceReminder.id rows or block later stages.
    return await _dispatch_portal_email(
        db,
        storage,
        company=company,
        document_kind=DocumentEmailKind.PURRING,
        document_ref_id=staged_purring_ref_id(document.id, preview.sequence_no),
        recipient_email=recipient_email,
        subject=default_subject,
        heading=heading,
        summary_lines=summary_lines,
        email_language=email_language,
        document_style=document.pdf_style,
        attachments=attachments,
        pending_share_link=pending_share_link,
        portal_url=portal_url,
        sent_by_user_id=sent_by_user_id,
        target_party_id=document.party_id,
    )


async def send_company_document_email(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_kind: DocumentEmailKind,
    document_ref_id: int,
    recipient_email: str,
    bcc_email: str | None = None,
    subject: str | None = None,
    message: str | None = None,
    include_share_link: bool = True,
    include_pdf: bool = True,
    include_extra_attachments: bool = True,
    sent_by_user_id: int | None = None,
    list_extra_attachments: ListExtraAttachmentsFn,
    portal_url_for_token: Callable[[str], str] | None = None,
) -> tuple[DocumentEmailLog, str | None]:
    """Send an invoice, quote, or reminder via the EEA document email transport.

    Fails closed with :class:`DocumentMailNotConfiguredError` (HTTP 503) before
    creating any share link when no EEA provider is configured. Stages share
    links in memory so zero DB write locks/transactions are held across mail I/O.
    """
    require_non_test_company(company, feature="Utsending av dokument på e-post")
    if not is_eea_doc_mail_configured():
        raise DocumentMailNotConfiguredError

    attachments: list[DocumentAttachment] = []
    pending_share_link: DocumentShareLink | None = None
    portal_url: str | None = None
    summary_lines: list[str] = []
    default_subject = ""
    heading = ""
    email_language = "nb"
    document_style: str | None = None
    pending_quote_send_id: int | None = None
    target_party_id: int | None = None

    def _stage_share_link(
        *,
        kind: ShareDocumentKind,
        sales_document_id: int | None = None,
        quote_id: int | None = None,
    ) -> tuple[DocumentShareLink, str]:
        now = utc_now()
        raw_token = generate_token()
        url_builder = portal_url_for_token
        if url_builder is None:
            from myntos.domain.faktura.portal import portal_url_for_token as default_url_builder

            url_builder = default_url_builder
        link = DocumentShareLink(
            company_id=company.id,
            document_kind=kind,
            sales_document_id=sales_document_id,
            quote_id=quote_id,
            token_hash=hash_token(raw_token),
            expires_at=now + timedelta(days=30),
            created_by_user_id=sent_by_user_id,
            created_at=now,
        )
        return link, url_builder(raw_token)

    if document_kind is DocumentEmailKind.FAKTURA:
        document = await faktura_service.get_document(
            db, company=company, document_pk=document_ref_id
        )
        if not document.is_issued:
            raise InvalidPortalRequestError(
                "fakturaen er et utkast og må utstedes før den kan sendes på e-post"
            )
        target_party_id = document.party_id
        computed = invoice_totals(document)
        email_language = "en" if (document.language or DEFAULT_LANGUAGE) == "en" else "nb"
        document_style = document.pdf_style
        currency_code = (document.currency_code or "NOK").upper()
        doc_no = document.document_number or str(document.id)
        has_norwegian_account = is_norwegian_bban(document.seller_bank_account)
        if email_language == "en":
            doc_label = "Credit note" if document.is_credit_note else "Invoice"
            default_subject = f"{doc_label} {doc_no} from {company.name}"
            heading = f"{doc_label} {doc_no}"
            summary_lines.append(
                f"Amount: {_format_nok(computed.payable, currency_code, language='en')}"
            )
            if document.due_date is not None and not document.is_credit_note:
                summary_lines.append(
                    f"Due date: {format_email_date(document.due_date, language='en')}"
                )
            if (
                document.seller_bank_account
                and not document.is_credit_note
                and (has_norwegian_account or not document.seller_iban)
            ):
                summary_lines.append(
                    f"Account number: {format_norwegian_account(document.seller_bank_account)}"
                )
            if document.seller_iban and not document.is_credit_note:
                summary_lines.append(f"IBAN: {format_iban(document.seller_iban)}")
            if document.seller_bic and not document.is_credit_note:
                summary_lines.append(f"BIC/SWIFT: {document.seller_bic}")
            if document.payment_reference and not document.is_credit_note:
                summary_lines.append(f"KID: {document.payment_reference}")
        else:
            doc_label = "Kreditnota" if document.is_credit_note else "Faktura"
            default_subject = f"{doc_label} {doc_no} fra {company.name}"
            heading = f"{doc_label} {doc_no}"
            summary_lines.append(f"Beløp: {_format_nok(computed.payable, currency_code)}")
            if document.due_date is not None and not document.is_credit_note:
                summary_lines.append(
                    f"Forfallsdato: {format_email_date(document.due_date, language='nb')}"
                )
            if (
                document.seller_bank_account
                and not document.is_credit_note
                and (has_norwegian_account or not document.seller_iban)
            ):
                summary_lines.append(
                    f"Kontonummer: {format_norwegian_account(document.seller_bank_account)}"
                )
            if (
                currency_code != "NOK" or not has_norwegian_account
            ) and not document.is_credit_note:
                if document.seller_iban:
                    summary_lines.append(f"IBAN: {format_iban(document.seller_iban)}")
                if document.seller_bic:
                    summary_lines.append(f"BIC/SWIFT: {document.seller_bic}")
            if document.payment_reference and not document.is_credit_note:
                summary_lines.append(f"KID: {document.payment_reference}")

        extras = await list_extra_attachments(db, company=company, document_pk=document.id)
        await release_db_before_io(db)
        if include_pdf:
            logo = await logo_service.load_logo(storage, company=company)
            pdf_bytes = faktura_pdf.render(
                document,
                logo=logo,
                attachment_names=[item.filename for item in extras],
            )
            attachments.append(
                DocumentAttachment(
                    filename=faktura_pdf.filename_for(document),
                    data=pdf_bytes,
                    content_type=PDF_CONTENT_TYPE,
                )
            )
        if include_extra_attachments:
            planned_bytes = sum(len(att.data) for att in attachments)
            max_bytes = doc_mail.MAX_DOCUMENT_EMAIL_ATTACHMENTS_BYTES
            max_mb = max_bytes // (1024 * 1024)
            # Enforce the MIME attachment ceiling BEFORE pulling blobs from R2 so
            # invoices with up to 10 x 10 MB extra files cannot spike RAM/bandwidth.
            if planned_bytes + sum(item.size_bytes for item in extras) > max_bytes:
                raise InvalidPortalRequestError(
                    f"samlet størrelse på e-postvedlegg kan ikke overstige {max_mb} MB"
                )
            for item in extras:
                if planned_bytes + item.size_bytes > max_bytes:
                    raise InvalidPortalRequestError(
                        f"samlet størrelse på e-postvedlegg kan ikke overstige {max_mb} MB"
                    )
                try:
                    raw = await storage.load(item.storage_key)
                except ObjectNotFoundError:
                    logger.exception(
                        "Missing invoice attachment blob %s during email send", item.id
                    )
                    continue
                planned_bytes += len(raw)
                if planned_bytes > max_bytes:
                    raise InvalidPortalRequestError(
                        f"samlet størrelse på e-postvedlegg kan ikke overstige {max_mb} MB"
                    )
                attachments.append(
                    DocumentAttachment(
                        filename=item.filename,
                        data=raw,
                        content_type=item.content_type,
                    )
                )
        if include_share_link:
            pending_share_link, portal_url = _stage_share_link(
                kind=ShareDocumentKind.FAKTURA,
                sales_document_id=document.id,
            )

    elif document_kind is DocumentEmailKind.TILBUD:
        quote = await tilbud_service.get_quote(db, company=company, quote_id=document_ref_id)
        target_party_id = quote.party_id
        computed = tilbud_service.quote_totals(quote)
        email_language = "en" if (quote.language or DEFAULT_LANGUAGE) == "en" else "nb"
        if email_language == "en":
            kind_label = (
                "Order confirmation" if quote.kind is QuoteKind.ORDREBEKREFTELSE else "Quote"
            )
            default_subject = f"{kind_label} {quote.quote_number} from {company.name}"
            heading = f"{kind_label} {quote.quote_number} from {company.name}"
            summary_lines.append(f"Total incl. VAT: {_format_nok(computed.payable, language='en')}")
            if quote.valid_until is not None and quote.kind is QuoteKind.TILBUD:
                summary_lines.append(
                    f"Valid until: {format_document_date(quote.valid_until, 'en')}"
                )
            if quote.delivery_date is not None:
                summary_lines.append(
                    f"Delivery date: {format_document_date(quote.delivery_date, 'en')}"
                )
        else:
            kind_label = (
                "Ordrebekreftelse" if quote.kind is QuoteKind.ORDREBEKREFTELSE else "Tilbud"
            )
            default_subject = f"{kind_label} {quote.quote_number} fra {company.name}"
            heading = f"{kind_label} {quote.quote_number} fra {company.name}"
            summary_lines.append(f"Totalt inkl. mva: {_format_nok(computed.payable)}")
            if quote.valid_until is not None and quote.kind is QuoteKind.TILBUD:
                summary_lines.append(f"Svarfrist: {format_document_date(quote.valid_until, 'nb')}")
            if quote.delivery_date is not None:
                summary_lines.append(
                    f"Leveringsdato: {format_document_date(quote.delivery_date, 'nb')}"
                )

        if include_pdf:
            await release_db_before_io(db)
            logo = await logo_service.load_logo(storage, company=company)
            # Render draft quotes with SENDT status for the outgoing email attachment
            # so the customer does not see «Status: Utkast», while deferring the DB
            # status update until transport delivery actually succeeds below.
            pdf_bytes = tilbud_pdf.render(
                quote,
                company,
                logo=logo,
                status_override=(QuoteStatus.SENDT if quote.status is QuoteStatus.UTKAST else None),
            )
            attachments.append(
                DocumentAttachment(
                    filename=tilbud_pdf.filename_for(quote),
                    data=pdf_bytes,
                    content_type=PDF_CONTENT_TYPE,
                )
            )
        if include_share_link:
            pending_share_link, portal_url = _stage_share_link(
                kind=ShareDocumentKind.TILBUD,
                quote_id=quote.id,
            )
        # Defer QuoteStatus.UTKAST -> SENDT until doc_mail confirms delivery below.
        if quote.status is QuoteStatus.UTKAST:
            pending_quote_send_id = quote.id

    elif document_kind is DocumentEmailKind.PURRING:
        if document_ref_id < 1 or document_ref_id > _MAX_PG_INT32:
            raise ReminderNotFoundError("finner ikke purringen")
        reminder = await db.scalar(
            select(InvoiceReminder).where(
                InvoiceReminder.id == document_ref_id,
                InvoiceReminder.company_id == company.id,
            )
        )
        if reminder is None:
            raise ReminderNotFoundError("finner ikke purringen")
        document = await faktura_service.get_document(
            db, company=company, document_pk=reminder.sales_document_id
        )
        target_party_id = document.party_id
        document_style = document.pdf_style
        email_language, default_subject, heading, summary_lines = _purring_email_metadata(
            company,
            document,
            kind=reminder.kind,
            sequence_no=reminder.sequence_no,
            total_amount=reminder.total_amount,
            new_due_date=reminder.new_due_date,
        )
        if include_pdf:
            rem_id = reminder.id
            rem_storage_key = reminder.pdf_storage_key
            rem_filename = reminders_pdf.filename_for_reminder(
                document, reminder.kind, reminder.sequence_no
            )
            await release_db_before_io(db)
            try:
                pdf_bytes = await storage.load(rem_storage_key)
            except ObjectNotFoundError as exc:
                logger.exception(
                    "Missing archived reminder PDF blob for reminder_id=%s during email send",
                    rem_id,
                )
                raise ReminderNotFoundError("purrings-PDF ble ikke funnet i lagringen") from exc
            attachments.append(
                DocumentAttachment(
                    filename=rem_filename,
                    data=pdf_bytes,
                    content_type=PDF_CONTENT_TYPE,
                )
            )
        if include_share_link:
            pending_share_link, portal_url = _stage_share_link(
                kind=ShareDocumentKind.FAKTURA,
                sales_document_id=document.id,
            )

    else:
        raise InvalidPortalRequestError(
            "e-postutsendelse fra utsendelsesportalen støtter faktura, tilbud og purring"
        )

    final_subject = (subject or "").strip() or default_subject
    return await _dispatch_portal_email(
        db,
        storage,
        company=company,
        document_kind=document_kind,
        document_ref_id=document_ref_id,
        recipient_email=recipient_email,
        subject=final_subject,
        heading=heading,
        summary_lines=summary_lines,
        email_language=email_language,
        document_style=document_style,
        attachments=attachments,
        pending_share_link=pending_share_link,
        portal_url=portal_url,
        bcc_email=bcc_email,
        message=message,
        sent_by_user_id=sent_by_user_id,
        pending_quote_send_id=pending_quote_send_id,
        target_party_id=target_party_id,
    )


async def list_document_email_logs(
    db: AsyncSession,
    *,
    company: Company,
    document_kind: DocumentEmailKind | None = None,
    allowed_kinds: tuple[DocumentEmailKind, ...] | None = None,
    limit: int = 100,
) -> list[DocumentEmailLog]:
    """List outbound document email logs strictly scoped to ``company``."""
    query = select(DocumentEmailLog).where(DocumentEmailLog.company_id == company.id)
    if document_kind is not None:
        query = query.where(DocumentEmailLog.document_kind == document_kind)
    elif allowed_kinds is not None:
        query = query.where(DocumentEmailLog.document_kind.in_(allowed_kinds))
    rows = await db.scalars(
        query.order_by(DocumentEmailLog.sent_at.desc(), DocumentEmailLog.id.desc()).limit(limit)
    )
    return list(rows)
