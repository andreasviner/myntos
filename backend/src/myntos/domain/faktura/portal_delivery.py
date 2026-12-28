"""Outbound EEA document email composition and delivery for invoices, quotes, and reminders.

Split out of :mod:`myntos.domain.faktura.portal` to keep share-link, attachment,
and outbound email delivery cleanly separated while re-exporting public entry
points from :mod:`myntos.domain.faktura.portal`.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.core.doc_mail import (
    DocumentAttachment,
    DocumentMailNotConfiguredError,
    InlineImage,
    is_eea_doc_mail_configured,
)
from myntos.core.formatting import format_document_date
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import pdf as faktura_pdf
from myntos.domain.faktura import reminders_pdf
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import ReminderNotFoundError
from myntos.domain.faktura.models import DEFAULT_LANGUAGE, InvoiceReminder
from myntos.domain.faktura.portal_email import (
    compose_email_bodies as _compose_email_bodies,
)
from myntos.domain.faktura.portal_email import (
    email_logo_content_id,
    format_email_date,
    format_norwegian_account,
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
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.ledger.bankkonto import format_iban
from myntos.domain.ledger.models import Company, Party
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.tilbud import pdf as tilbud_pdf
from myntos.domain.tilbud import service as tilbud_service
from myntos.domain.tilbud.models import Quote, QuoteKind, QuoteStatus
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

CreateShareLinkFn = Callable[..., Awaitable[tuple[DocumentShareLink, str, str]]]
ListExtraAttachmentsFn = Callable[..., Awaitable[list[InvoiceExtraAttachment]]]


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
    create_share_link: CreateShareLinkFn,
    list_extra_attachments: ListExtraAttachmentsFn,
) -> tuple[DocumentEmailLog, str | None]:
    """Send an invoice, quote, or reminder via the EEA document email transport.

    Fails closed with :class:`DocumentMailNotConfiguredError` (HTTP 503) before
    creating any share link when no EEA provider is configured.
    """
    require_non_test_company(company, feature="Utsending av dokument på e-post")
    if not is_eea_doc_mail_configured():
        raise DocumentMailNotConfiguredError

    attachments: list[DocumentAttachment] = []
    portal_url: str | None = None
    summary_lines: list[str] = []
    default_subject = ""
    heading = ""
    email_language = "nb"
    document_style: str | None = None
    pending_quote_send: Quote | None = None
    target_party_id: int | None = None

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
            if document.seller_bank_account and not document.is_credit_note:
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
            if document.seller_bank_account and not document.is_credit_note:
                summary_lines.append(
                    f"Kontonummer: {format_norwegian_account(document.seller_bank_account)}"
                )
            if currency_code != "NOK" and not document.is_credit_note:
                if document.seller_iban:
                    summary_lines.append(f"IBAN: {format_iban(document.seller_iban)}")
                if document.seller_bic:
                    summary_lines.append(f"BIC/SWIFT: {document.seller_bic}")
            if document.payment_reference and not document.is_credit_note:
                summary_lines.append(f"KID: {document.payment_reference}")

        extras = await list_extra_attachments(db, company=company, document_pk=document.id)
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
            for item in extras:
                try:
                    raw = await storage.load(item.storage_key)
                except ObjectNotFoundError:
                    logger.exception(
                        "Missing invoice attachment blob %s during email send", item.id
                    )
                    continue
                attachments.append(
                    DocumentAttachment(
                        filename=item.filename,
                        data=raw,
                        content_type=item.content_type,
                    )
                )
        if include_share_link:
            _, _, portal_url = await create_share_link(
                db,
                company=company,
                document_kind=ShareDocumentKind.FAKTURA,
                sales_document_id=document.id,
                created_by_user_id=sent_by_user_id,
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
            _, _, portal_url = await create_share_link(
                db,
                company=company,
                document_kind=ShareDocumentKind.TILBUD,
                quote_id=quote.id,
                created_by_user_id=sent_by_user_id,
            )
        # Defer QuoteStatus.UTKAST -> SENDT until doc_mail confirms delivery below.
        if quote.status is QuoteStatus.UTKAST:
            pending_quote_send = quote

    elif document_kind is DocumentEmailKind.PURRING:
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
        email_language = "en" if (document.language or DEFAULT_LANGUAGE) == "en" else "nb"
        doc_no = document.document_number or str(document.id)
        if email_language == "en":
            kind_titles_en = {
                "betalingspaminnelse": "Payment reminder",
                "purring": "Overdue notice",
                "inkassovarsel": "Debt collection notice",
            }
            kind_title = kind_titles_en.get(reminder.kind.value, "Payment reminder")
            default_subject = f"{kind_title} for invoice {doc_no} from {company.name}"
            heading = f"{kind_title} #{reminder.sequence_no} for invoice {doc_no}"
            summary_lines.append(f"Total due: {_format_nok(reminder.total_amount, language='en')}")
            summary_lines.append(
                f"New due date: {format_document_date(reminder.new_due_date, 'en')}"
            )
            if document.seller_bank_account:
                summary_lines.append(
                    f"Account number: {format_norwegian_account(document.seller_bank_account)}"
                )
            if document.payment_reference:
                summary_lines.append(f"KID: {document.payment_reference}")
        else:
            kind_titles = {
                "betalingspaminnelse": "Betalingspåminnelse",
                "purring": "Purring",
                "inkassovarsel": "Inkassovarsel",
            }
            kind_title = kind_titles.get(reminder.kind.value, "Purring")
            default_subject = f"{kind_title} på faktura {doc_no} fra {company.name}"
            heading = f"{kind_title} nr. {reminder.sequence_no} for faktura {doc_no}"
            summary_lines.append(f"Totalt å betale: {_format_nok(reminder.total_amount)}")
            summary_lines.append(
                f"Ny forfallsdato: {format_document_date(reminder.new_due_date, 'nb')}"
            )
            if document.seller_bank_account:
                summary_lines.append(
                    f"Kontonummer: {format_norwegian_account(document.seller_bank_account)}"
                )
            if document.payment_reference:
                summary_lines.append(f"KID: {document.payment_reference}")
        if include_pdf:
            pdf_bytes = await storage.load(reminder.pdf_storage_key)
            attachments.append(
                DocumentAttachment(
                    filename=reminders_pdf.filename_for_reminder(
                        document, reminder.kind, reminder.sequence_no
                    ),
                    data=pdf_bytes,
                    content_type=PDF_CONTENT_TYPE,
                )
            )
        if include_share_link:
            _, _, portal_url = await create_share_link(
                db,
                company=company,
                document_kind=ShareDocumentKind.FAKTURA,
                sales_document_id=document.id,
                created_by_user_id=sent_by_user_id,
            )

    else:
        raise InvalidPortalRequestError(
            "e-postutsendelse fra utsendelsesportalen støtter faktura, tilbud og purring"
        )

    final_subject = (subject or "").strip() or default_subject
    email_style = faktura_service.effective_email_style_of(company, document_style=document_style)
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
        subject=final_subject,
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
    if pending_quote_send is not None and result.sent:
        now = utc_now()
        pending_quote_send.status = QuoteStatus.SENDT
        pending_quote_send.sent_at = now
        pending_quote_send.updated_at = now
        needs_flush = True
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
