"""Zero-side-effect live preview for recurring invoice templates.

Builds an unsaved :class:`SalesDocument` using the company's real seller
details, chosen bank account, logo, visual PDF style, customer snapshot,
KID preview, and expanded period placeholders. Evaluates § 5-1 compliance,
Peppol SMP recipient eligibility, EEA outbound email readiness, exact email
subject/body preview, upcoming schedule dates, and real A4 PDF bytes without
saving a draft or consuming a number from the invoice series.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core import doc_mail
from myntos.core.brand import brand_name
from myntos.core.config import get_settings
from myntos.core.i18n import is_english
from myntos.db.session import release_db_before_io
from myntos.domain.faktura import compliance, kid
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import pdf as faktura_pdf
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import NotACustomerError
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    DEFAULT_PAYMENT_TERM_DAYS,
    MAX_INVOICE_NOTE_LENGTH,
    DocumentSeries,
    DocumentType,
    InvoiceStatus,
    PdfStyle,
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    RecurringInvoice,
    SalesDocument,
)
from myntos.domain.faktura.portal_email import (
    compose_email_bodies as _compose_email_bodies,
)
from myntos.domain.faktura.portal_email import (
    email_logo_data_url,
    format_email_date,
    format_norwegian_account,
    is_norwegian_bban,
)
from myntos.domain.faktura.portal_email import (
    format_email_amount as _format_nok,
)
from myntos.domain.faktura.service.validation import (
    _build_lines,
    _snapshot_buyer,
    _snapshot_seller,
    company_pdf_style_of,
    effective_email_style_of,
    validate_language,
)
from myntos.domain.faktura.totals import DocumentTotals, totals
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.bankkonto import format_iban
from myntos.domain.ledger.company_submodels import BankAccountKind
from myntos.domain.ledger.models import Company, CompanyBankAccount, Party, PartyType
from myntos.domain.ledger.posting import ZERO
from myntos.domain.peppol import service as peppol_service
from myntos.integrations import ademico, peppol_smp
from myntos.storage.base import DocumentStorage

from .placeholders import UpcomingRun, render_placeholders, upcoming_schedule
from .templates import (
    _check_automation_mode,
    _check_bcc_email,
    _check_currency,
    _check_delivery_channel,
    _check_discount,
    _check_payment_terms,
    _check_pdf_style,
    _check_recipient_email,
    _check_recurring_date,
    _resolve_recurring_buyer_is_business,
    parse_lines,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RecurringPreviewSpec:
    """Normalized template inputs for live preview (either saved or unsaved)."""

    party_id: int
    title: str
    interval: RecurringInterval
    next_issue_date: date
    lines: tuple[faktura_service.LineInput, ...]
    end_date: date | None = None
    payment_terms_days: int = DEFAULT_PAYMENT_TERM_DAYS
    language: str | None = None
    pdf_style: str | PdfStyle | None = None
    currency_code: str = "NOK"
    bank_account_id: int | None = None
    payment_reference_auto: bool | None = None
    buyer_is_business: bool | None = None
    reverse_charge: bool = False
    delivery_place: str | None = None
    buyer_reference: str | None = None
    order_reference: str | None = None
    project_reference: str | None = None
    note: str | None = None
    document_discount_rate: Decimal = ZERO
    document_discount_amount: Decimal = ZERO
    automation_mode: str = RecurringAutomationMode.MANUELL.value
    delivery_channel: str = RecurringDeliveryChannel.AUTO.value
    recipient_email: str | None = None
    bcc_email: str | None = None
    email_subject: str | None = None
    email_message: str | None = None
    include_share_link: bool = True
    anchor_day: int | None = None

    @classmethod
    def from_template(cls, template: RecurringInvoice) -> RecurringPreviewSpec:
        return cls(
            party_id=template.party_id,
            title=template.title,
            interval=template.interval,
            next_issue_date=template.next_issue_date,
            lines=tuple(parse_lines(template.lines_json)),
            end_date=template.end_date,
            payment_terms_days=template.payment_terms_days,
            language=template.language,
            pdf_style=template.pdf_style,
            currency_code=template.currency_code or "NOK",
            bank_account_id=template.bank_account_id,
            payment_reference_auto=template.payment_reference_auto,
            buyer_is_business=template.buyer_is_business,
            reverse_charge=template.reverse_charge,
            delivery_place=template.delivery_place,
            buyer_reference=template.buyer_reference,
            order_reference=template.order_reference,
            project_reference=template.project_reference,
            note=template.note,
            document_discount_rate=template.document_discount_rate,
            document_discount_amount=template.document_discount_amount,
            automation_mode=template.automation_mode,
            delivery_channel=template.delivery_channel,
            recipient_email=template.recipient_email,
            bcc_email=template.bcc_email,
            email_subject=template.email_subject,
            email_message=template.email_message,
            include_share_link=template.include_share_link,
            anchor_day=template.anchor_day,
        )


@dataclass(frozen=True)
class DeliveryPreview:
    """Concrete prediction of how an automated invoice will be delivered."""

    automation_mode: str
    delivery_channel: str
    peppol_configured: bool
    company_peppol_verified: bool
    buyer_can_receive_ehf: bool | None
    eea_email_configured: bool
    will_send_ehf: bool
    will_send_email: bool
    from_email: str | None
    reply_to: str | None
    recipient_email: str | None
    bcc_email: str | None
    email_subject: str | None
    email_text_body: str | None
    email_html_body: str | None
    pdf_filename: str
    include_share_link: bool
    summary: str
    blockers: tuple[str, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class RecurringPreviewResult:
    """Complete read-only preview of a recurring invoice template."""

    document: SalesDocument
    party: Party
    computed: DocumentTotals
    preview_document_number: str
    preview_payment_reference: str | None
    violations: tuple[compliance.Violation, ...]
    delivery: DeliveryPreview
    upcoming: tuple[UpcomingRun, ...]
    can_auto_send: bool


def expand_template_lines(
    lines: Sequence[faktura_service.LineInput],
    *,
    issue_date: date,
    due_date: date,
    interval: RecurringInterval,
    language: str,
) -> list[faktura_service.LineInput]:
    """Return a copy of ``lines`` with period placeholders expanded in descriptions."""
    expanded: list[faktura_service.LineInput] = []
    for item in lines:
        rendered_desc = (
            render_placeholders(
                item.description,
                issue_date=issue_date,
                due_date=due_date,
                interval=interval,
                language=language,
            )
            or item.description
        )
        expanded.append(
            faktura_service.LineInput(
                description=rendered_desc[:500],
                quantity=item.quantity,
                unit_price=item.unit_price,
                tax_code=item.tax_code,
                unit_code=item.unit_code,
                discount_rate=item.discount_rate,
                income_account_number=item.income_account_number,
            )
        )
    return expanded


async def _resolve_bank_account(
    db: AsyncSession, company: Company, bank_account_id: int | None
) -> CompanyBankAccount | None:
    if bank_account_id is not None:
        chosen_bank = await ledger_service.get_bank_account(
            db, company=company, bank_account_pk=bank_account_id
        )
        if not chosen_bank.is_invoice_eligible:
            from myntos.domain.ledger.errors import InvalidBankAccountError

            raise InvalidBankAccountError(
                "en aksjemegler- eller annen innskuddskonto kan ikke brukes som "
                "mottakerkonto på faktura"
            )
        return chosen_bank
    primary_bank = company.primary_bank_account
    if primary_bank is not None and getattr(primary_bank, "is_invoice_eligible", True):
        return primary_bank
    return None


async def build_preview_document(
    db: AsyncSession,
    *,
    company: Company,
    spec: RecurringPreviewSpec,
) -> tuple[SalesDocument, Party, CompanyBankAccount | None, str, str | None]:
    """Construct an unsaved :class:`SalesDocument` showing the exact next invoice."""
    party = await party_service.get_party(db, company=company, party_pk=spec.party_id)
    if party.party_type is not PartyType.KUNDE:
        raise NotACustomerError("en fast faktura kan bare knyttes til en kunde")

    terms = _check_payment_terms(spec.payment_terms_days)
    _check_recurring_date(spec.next_issue_date, field_label="neste fakturadato")
    if spec.end_date is not None:
        _check_recurring_date(spec.end_date, field_label="sluttdato")
    resolved_lang = validate_language(
        spec.language if spec.language is not None else (party.invoice_language or DEFAULT_LANGUAGE)
    )
    resolved_style = _check_pdf_style(spec.pdf_style) or company_pdf_style_of(company).value
    resolved_currency = _check_currency(spec.currency_code)
    effective_bank = await _resolve_bank_account(db, company, spec.bank_account_id)

    issue_for = spec.next_issue_date
    due_for = issue_for + timedelta(days=terms)

    expanded_lines = expand_template_lines(
        spec.lines,
        issue_date=issue_for,
        due_date=due_for,
        interval=spec.interval,
        language=resolved_lang,
    )
    built_lines = await _build_lines(db, company, expanded_lines, priced_on=issue_for)
    checked_rate, checked_amount = _check_discount(
        spec.document_discount_rate, spec.document_discount_amount, lines=expanded_lines
    )

    buyer_ref_raw = spec.buyer_reference
    order_ref_raw = spec.order_reference
    if not (buyer_ref_raw or "").strip() and not (order_ref_raw or "").strip():
        buyer_ref_raw = party.default_buyer_reference
        order_ref_raw = party.default_order_reference
    buyer_ref = render_placeholders(
        buyer_ref_raw,
        issue_date=issue_for,
        due_date=due_for,
        interval=spec.interval,
        language=resolved_lang,
    )
    order_ref = render_placeholders(
        order_ref_raw,
        issue_date=issue_for,
        due_date=due_for,
        interval=spec.interval,
        language=resolved_lang,
    )
    rendered_note = render_placeholders(
        spec.note,
        issue_date=issue_for,
        due_date=due_for,
        interval=spec.interval,
        language=resolved_lang,
    )

    upcoming_number = await faktura_service.peek_next_document_number(
        db, company=company, on=issue_for
    )
    is_domestic_nok = (
        (company.country or "NO").strip().upper() == "NO"
        and (getattr(party, "country", None) or "NO").strip().upper() == "NO"
        and resolved_currency == "NOK"
    )
    if spec.payment_reference_auto is None:
        auto_kid = bool(
            is_domestic_nok
            and effective_bank is not None
            and getattr(effective_bank, "ocr_enabled", False)
        )
    else:
        auto_kid = bool(spec.payment_reference_auto)

    preview_kid: str | None = None
    if auto_kid:
        kid_cfg = (
            kid.config_from_bank_account(effective_bank) if effective_bank is not None else None
        )
        series_prefix = (
            await db.scalar(
                select(DocumentSeries.prefix).where(DocumentSeries.company_id == company.id)
            )
            or ""
        )
        preview_kid = kid.preview_for_next(
            upcoming_number,
            issue_date=issue_for,
            config=kid_cfg,
            prefix=series_prefix,
        )

    resolved_buyer_is_business = _resolve_recurring_buyer_is_business(party, spec.buyer_is_business)

    document = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTKAST,
        document_number=upcoming_number,
        buyer_name=party.name,
        buyer_is_business=resolved_buyer_is_business,
        issue_date=issue_for,
        delivery_date=issue_for,
        delivery_place=(spec.delivery_place or company.city or None),
        due_date=due_for,
        currency_code=resolved_currency,
        exchange_rate=Decimal("1") if resolved_currency == "NOK" else None,
        buyer_reference=buyer_ref[:128] if buyer_ref else None,
        order_reference=order_ref[:128] if order_ref else None,
        project_reference=spec.project_reference[:128] if spec.project_reference else None,
        payment_reference=preview_kid,
        payment_reference_auto=auto_kid,
        bank_account_id=effective_bank.id if effective_bank is not None else None,
        note=rendered_note[:MAX_INVOICE_NOTE_LENGTH] if rendered_note else None,
        reverse_charge=spec.reverse_charge,
        document_discount_rate=checked_rate,
        document_discount_amount=checked_amount,
        language=resolved_lang,
        pdf_style=resolved_style,
        seller_name=company.name,
        seller_orgnr=company.orgnr,
        lines=built_lines,
    )
    _snapshot_seller(document, company, on=issue_for)
    if effective_bank is not None:
        if (
            getattr(effective_bank, "account_kind", BankAccountKind.NORSK_BANK.value)
            == BankAccountKind.UTENLANDSK_BANK.value
            and effective_bank.iban
        ):
            document.seller_bank_account = effective_bank.iban
        else:
            document.seller_bank_account = effective_bank.account[:34]
        document.seller_iban = effective_bank.iban
        document.seller_bic = effective_bank.bic
    _snapshot_buyer(document, party)
    document.party = party
    document.party_id = party.id
    return document, party, effective_bank, upcoming_number, preview_kid


def _compose_invoice_email_preview(
    company: Company,
    document: SalesDocument,
    computed: DocumentTotals,
    *,
    custom_subject: str | None,
    custom_message: str | None,
    include_share_link: bool,
    email_logo: logo_service.EmailLogoImage | None = None,
) -> tuple[str, str, str]:
    """Build the exact subject, plain-text, and styled HTML body the customer will receive."""
    email_language = "en" if (document.language or DEFAULT_LANGUAGE) == "en" else "nb"
    currency_code = (document.currency_code or "NOK").upper()
    doc_no = document.document_number or "2026-0001"
    has_norwegian_account = is_norwegian_bban(document.seller_bank_account)
    summary_lines: list[str] = []
    if email_language == "en":
        default_subject = f"Invoice {doc_no} from {company.name}"
        heading = f"Invoice {doc_no}"
        summary_lines.append(
            f"Amount: {_format_nok(computed.payable, currency_code, language='en')}"
        )
        if document.due_date is not None:
            summary_lines.append(f"Due date: {format_email_date(document.due_date, language='en')}")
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
        default_subject = f"Faktura {doc_no} fra {company.name}"
        heading = f"Faktura {doc_no}"
        summary_lines.append(f"Beløp: {_format_nok(computed.payable, currency_code)}")
        if document.due_date is not None:
            summary_lines.append(
                f"Forfallsdato: {format_email_date(document.due_date, language='nb')}"
            )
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

    portal_preview = (
        f"{get_settings().frontend_base_url.rstrip('/')}/vis-dokument/#token=eksempel"
        if include_share_link
        else None
    )
    final_subject = (custom_subject or "").strip() or default_subject
    text_body, html_body = _compose_email_bodies(
        heading=heading,
        seller_name=company.name,
        summary_lines=summary_lines,
        custom_message=custom_message,
        portal_url=portal_preview,
        language=email_language,
        reply_to=company.email,
        style=effective_email_style_of(company, document_style=document.pdf_style),
        logo_src=email_logo_data_url(email_logo) if email_logo is not None else None,
        logo_layout=email_logo.layout
        if email_logo is not None
        else logo_service.EmailLogoLayout.NONE,
        logo_width_px=email_logo.width_px if email_logo is not None else None,
        logo_height_px=email_logo.height_px if email_logo is not None else None,
    )
    return final_subject, text_body, html_body


async def preview_recurring(
    db: AsyncSession,
    *,
    company: Company,
    spec: RecurringPreviewSpec,
    storage: DocumentStorage | None = None,
    check_peppol_smp: bool = True,
) -> RecurringPreviewResult:
    """Evaluate compliance, totals, delivery channels, email text, and upcoming dates."""
    mode = _check_automation_mode(spec.automation_mode)
    channel = _check_delivery_channel(spec.delivery_channel)
    recipient_email = _check_recipient_email(spec.recipient_email)
    bcc_email = _check_bcc_email(spec.bcc_email) or _check_bcc_email(
        getattr(company, "invoice_bcc_email", None)
    )

    document, party, effective_bank, preview_no, preview_kid = await build_preview_document(
        db, company=company, spec=spec
    )
    if recipient_email is None and (party.email or "").strip():
        recipient_email = _check_recipient_email(party.email)
    computed = totals(document)

    is_test = bool(getattr(company, "is_test", False))
    peppol_configured = ademico.is_configured() and not is_test
    registration = (
        await peppol_service.get_registration(db, company=company)
        if company.has_orgnr and not is_test
        else None
    )
    company_peppol_verified = bool(registration is not None and registration.is_verified)
    peppol_setup_required = bool(
        not is_test and company.has_orgnr and peppol_configured and not company_peppol_verified
    )

    ocr_enabled = (
        bool(getattr(effective_bank, "ocr_enabled", False)) if effective_bank is not None else None
    )
    kid_cfg = kid.config_from_bank_account(effective_bank) if effective_bank is not None else None

    # Compliance runs with document.document_number temporarily cleared because
    # compliance.check inspects draft fields; payment_reference_auto mirrors the
    # draft state while document_number stays populated on the preview model.
    violations = tuple(
        compliance.check(
            document,
            today=spec.next_issue_date,
            peppol_setup_required=peppol_setup_required,
            seller_bank_account_ocr_enabled=ocr_enabled,
            seller_bank_account_kid_config=kid_cfg,
        )
    )

    buyer_can_receive_ehf: bool | None = None
    smp_lookup_failed = False
    await release_db_before_io(db)
    if check_peppol_smp and peppol_configured and party.orgnr:
        try:
            buyer_can_receive_ehf = await peppol_smp.can_receive(party.orgnr, credit_note=False)
        except peppol_smp.SmpLookupError:
            buyer_can_receive_ehf = None
            smp_lookup_failed = True

    mail_settings = doc_mail.get_eea_doc_mail_settings()
    mail_provider = doc_mail.eea_doc_mail_provider(mail_settings)
    eea_email_configured = mail_provider != "none" and not is_test
    from_email = (
        mail_settings.effective_smtp_from
        if mail_provider == "smtp"
        else mail_settings.effective_http_from
    )

    issue_for = spec.next_issue_date
    due_for = issue_for + timedelta(days=spec.payment_terms_days)
    resolved_lang = document.language or DEFAULT_LANGUAGE
    resolved_subject_custom = render_placeholders(
        spec.email_subject,
        issue_date=issue_for,
        due_date=due_for,
        interval=spec.interval,
        language=resolved_lang,
    )
    resolved_message_custom = render_placeholders(
        spec.email_message,
        issue_date=issue_for,
        due_date=due_for,
        interval=spec.interval,
        language=resolved_lang,
    )
    email_logo = (
        await logo_service.load_email_logo(storage, company=company)
        if storage is not None
        else None
    )
    email_subject, email_text, email_html = _compose_invoice_email_preview(
        company,
        document,
        computed,
        custom_subject=resolved_subject_custom,
        custom_message=resolved_message_custom,
        include_share_link=spec.include_share_link,
        email_logo=email_logo,
    )

    ehf_ready = bool(
        peppol_configured
        and company_peppol_verified
        and party.orgnr
        and buyer_can_receive_ehf is True
    )
    email_ready = bool(eea_email_configured and recipient_email)

    en = is_english()
    brand = brand_name()
    will_send_ehf = False
    will_send_email = False
    blockers: list[str] = []
    warnings: list[str] = []

    if mode == RecurringAutomationMode.AUTO_SEND.value:
        if is_test:
            blockers.append(
                (
                    "Test companies cannot automatically issue and send recurring invoices. "
                    "Choose manual or automatic draft instead."
                )
                if en
                else (
                    "Testforetak kan ikke utstede og sende faste fakturaer automatisk. "
                    "Velg manuelt eller automatisk utkast i stedet."
                )
            )
        elif channel == RecurringDeliveryChannel.AUTO.value:
            if ehf_ready:
                will_send_ehf = True
            elif (
                smp_lookup_failed
                and peppol_configured
                and company_peppol_verified
                and party.orgnr
                and document.buyer_is_business
            ):
                warnings.append(
                    (
                        f"Could not confirm Peppol reception right now; {brand} will check again "
                        "at dispatch time instead of falling back to email."
                    )
                    if en
                    else (
                        f"Kunne ikke bekrefte Peppol-mottak akkurat nå; {brand} sjekker på nytt "
                        "ved utsending i stedet for å falle tilbake til e-post."
                    )
                )
                will_send_ehf = True
            elif email_ready:
                will_send_email = True
                if party.orgnr and document.buyer_is_business and buyer_can_receive_ehf is False:
                    warnings.append(
                        (
                            f"{party.name} is not registered for EHF on Peppol, so the invoice "
                            "will be sent as a PDF by email."
                        )
                        if en
                        else (
                            f"{party.name} er ikke registrert for EHF i Peppol, så fakturaen "
                            "sendes som PDF på e-post."
                        )
                    )
            elif party.orgnr and peppol_configured and not company_peppol_verified:
                blockers.append(
                    (
                        "The company must activate e-invoicing (EHF) before invoices can be "
                        "sent to business customers."
                    )
                    if en
                    else (
                        "Selskapet må aktivere e-faktura (EHF) før faktura kan sendes til "
                        "bedriftskunder."
                    )
                )
            elif not recipient_email:
                blockers.append(
                    (
                        "The customer cannot receive EHF over Peppol. Enter a recipient email "
                        "address for automatic email delivery, or choose 'Issue only'."
                    )
                    if en
                    else (
                        "Kunden kan ikke motta EHF over Peppol. Oppgi mottakerens e-postadresse "
                        "for automatisk e-postutsending, eller velg «Kun utsted»."
                    )
                )
            elif not eea_email_configured:
                blockers.append(
                    (
                        "Email delivery of documents is temporarily unavailable, and the "
                        "customer cannot receive EHF."
                    )
                    if en
                    else (
                        "E-postutsending av dokumenter er midlertidig utilgjengelig, og "
                        "kunden kan ikke motta EHF."
                    )
                )
        elif channel == RecurringDeliveryChannel.EHF.value:
            if ehf_ready:
                will_send_ehf = True
            elif not peppol_configured:
                blockers.append(
                    "EHF delivery is temporarily unavailable."
                    if en
                    else "EHF-sending er midlertidig utilgjengelig."
                )
            elif not company_peppol_verified:
                blockers.append(
                    "The company must activate e-invoicing (EHF) before automatic EHF delivery."
                    if en
                    else "Selskapet må aktivere e-faktura (EHF) før automatisk EHF-sending."
                )
            elif not party.orgnr:
                blockers.append(
                    "The customer has no organisation number and cannot receive EHF."
                    if en
                    else "Kunden mangler organisasjonsnummer og kan ikke motta EHF."
                )
            elif buyer_can_receive_ehf is False:
                blockers.append(
                    (
                        f"{party.name} ({party.orgnr}) is not registered as an EHF recipient "
                        "on Peppol."
                    )
                    if en
                    else (
                        f"{party.name} ({party.orgnr}) er ikke registrert som EHF-mottaker "
                        "i Peppol."
                    )
                )
            else:
                warnings.append(
                    (
                        f"Could not confirm Peppol reception right now; {brand} will check again "
                        "at dispatch time."
                    )
                    if en
                    else (
                        f"Kunne ikke bekrefte Peppol-mottak akkurat nå; {brand} sjekker på nytt "
                        "ved utsending."
                    )
                )
                will_send_ehf = True
        elif channel == RecurringDeliveryChannel.EPOST.value:
            if not recipient_email:
                blockers.append(
                    "Enter a recipient email address for automatic email delivery."
                    if en
                    else "Oppgi mottakerens e-postadresse for automatisk e-postutsending."
                )
            elif not eea_email_configured:
                blockers.append(
                    "Email delivery of documents is temporarily unavailable."
                    if en
                    else "E-postutsending av dokumenter er midlertidig utilgjengelig."
                )
            else:
                will_send_email = True
                if party.orgnr and document.buyer_is_business and buyer_can_receive_ehf is True:
                    warnings.append(
                        (
                            f"{party.name} can receive EHF over Peppol. EHF (or 'Automatic') "
                            "is recommended for business customers."
                        )
                        if en
                        else (
                            f"{party.name} kan motta EHF over Peppol. For bedriftskunder "
                            "anbefales EHF (eller «Automatisk»)."
                        )
                    )
        elif channel == RecurringDeliveryChannel.EHF_OG_EPOST.value:
            if not peppol_configured:
                blockers.append(
                    "EHF delivery is temporarily unavailable."
                    if en
                    else "EHF-sending er midlertidig utilgjengelig."
                )
            elif not company_peppol_verified:
                blockers.append(
                    "The company must activate e-invoicing (EHF) before automatic EHF delivery."
                    if en
                    else "Selskapet må aktivere e-faktura (EHF) før automatisk EHF-sending."
                )
            elif not party.orgnr:
                blockers.append(
                    "The customer has no organisation number and cannot receive EHF."
                    if en
                    else "Kunden mangler organisasjonsnummer og kan ikke motta EHF."
                )
            elif buyer_can_receive_ehf is False:
                blockers.append(
                    (
                        f"{party.name} ({party.orgnr}) cannot receive EHF on Peppol. Choose "
                        "'Email only' or 'Automatic'."
                    )
                    if en
                    else (
                        f"{party.name} ({party.orgnr}) kan ikke motta EHF i Peppol. Velg "
                        "«Kun e-post» eller «Automatisk»."
                    )
                )
            else:
                will_send_ehf = True
            if not recipient_email:
                blockers.append(
                    "Enter a recipient email address for the email copy."
                    if en
                    else "Oppgi mottakerens e-postadresse for e-postkopien."
                )
            elif not eea_email_configured:
                blockers.append(
                    "Email delivery of documents is temporarily unavailable."
                    if en
                    else "E-postutsending av dokumenter er midlertidig utilgjengelig."
                )
            else:
                will_send_email = True
        elif channel == RecurringDeliveryChannel.INGEN.value:
            warnings.append(
                (
                    "The invoice will be issued and posted automatically without external "
                    "delivery. Download the PDF yourself."
                )
                if en
                else (
                    "Fakturaen utstedes og bokføres automatisk, men sendes ikke ut fra "
                    f"{brand}. Du laster ned PDF selv."
                )
            )

    if will_send_email and not (company.email or "").strip():
        warnings.append(
            (
                "The company has no email address ('Reply-To'). If the customer replies to "
                "the invoice email, their reply will not be delivered. Add a reply-to email "
                "for the company so customer replies reach you."
            )
            if en
            else (
                "Selskapet mangler e-postadresse («Svar til»). Hvis kunden svarer på "
                "faktura-eposten, vil svaret ikke komme frem. Legg inn svaradresse for "
                "selskapet slik at kundesvar når deg."
            )
        )

    if mode == RecurringAutomationMode.MANUELL.value:
        summary = (
            "Manual draft: nothing runs automatically. Click to generate a draft whenever "
            "you are ready."
            if en
            else "Manuelt utkast: ingenting sendes automatisk. Du trykker selv for å opprette "
            "utkast."
        )
    elif mode == RecurringAutomationMode.AUTO_UTKAST.value:
        summary = (
            f"Automatic draft: {brand} creates an editable draft invoice on the scheduled date."
            if en
            else f"Automatisk utkast: {brand} oppretter et redigerbart fakturautkast på "
            "fakturadatoen."
        )
    elif will_send_ehf and will_send_email:
        bcc_note = (
            f" (blind copy to {bcc_email})"
            if en and bcc_email
            else f" (blindkopi til {bcc_email})"
            if bcc_email
            else ""
        )
        summary = (
            (
                f"Automatically issued and sent as EHF to {party.name} ({party.orgnr}) and "
                f"as a PDF email to {recipient_email}{bcc_note}."
            )
            if en
            else (
                f"Utstedes og sendes automatisk som EHF til {party.name} ({party.orgnr}) og "
                f"som PDF på e-post til {recipient_email}{bcc_note}."
            )
        )
    elif will_send_ehf:
        summary = (
            f"Automatically issued and sent as EHF over Peppol to {party.name} ({party.orgnr})."
            if en
            else (
                f"Utstedes og sendes automatisk som EHF over Peppol til {party.name} "
                f"({party.orgnr})."
            )
        )
    elif will_send_email:
        bcc_note = (
            f" (blind copy to {bcc_email})"
            if en and bcc_email
            else f" (blindkopi til {bcc_email})"
            if bcc_email
            else ""
        )
        summary = (
            f"Automatically issued and sent as a PDF email to {recipient_email}{bcc_note}."
            if en
            else f"Utstedes og sendes automatisk som PDF på e-post til {recipient_email}{bcc_note}."
        )
    elif channel == RecurringDeliveryChannel.INGEN.value:
        summary = (
            "Automatically issued and posted to the books without external delivery."
            if en
            else "Utstedes og bokføres automatisk uten ekstern utsending."
        )
    else:
        summary = (
            "Cannot send automatically until the items below are resolved."
            if en
            else "Kan ikke sendes automatisk før manglene nedenfor er rettet."
        )

    blocking_violations = [v for v in violations if v.severity == "blokkerende"]
    can_auto_send = not blocking_violations and not blockers

    delivery = DeliveryPreview(
        automation_mode=mode,
        delivery_channel=channel,
        peppol_configured=peppol_configured,
        company_peppol_verified=company_peppol_verified,
        buyer_can_receive_ehf=buyer_can_receive_ehf,
        eea_email_configured=eea_email_configured,
        will_send_ehf=will_send_ehf,
        will_send_email=will_send_email,
        from_email=from_email,
        reply_to=company.email,
        recipient_email=recipient_email,
        bcc_email=bcc_email,
        email_subject=email_subject,
        email_text_body=email_text,
        email_html_body=email_html,
        pdf_filename=faktura_pdf.filename_for(document),
        include_share_link=spec.include_share_link,
        summary=summary,
        blockers=tuple(blockers),
        warnings=tuple(warnings),
    )

    schedule = tuple(
        upcoming_schedule(
            start_date=spec.next_issue_date,
            interval=spec.interval,
            payment_terms_days=spec.payment_terms_days,
            end_date=spec.end_date,
            language=resolved_lang,
            count=4,
            anchor_day=spec.anchor_day,
        )
    )

    return RecurringPreviewResult(
        document=document,
        party=party,
        computed=computed,
        preview_document_number=preview_no,
        preview_payment_reference=preview_kid,
        violations=violations,
        delivery=delivery,
        upcoming=schedule,
        can_auto_send=can_auto_send,
    )


async def render_preview_pdf(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    spec: RecurringPreviewSpec,
) -> tuple[bytes, str]:
    """Render real A4 preview PDF bytes for ``spec`` without persisting anything."""
    document, _, _, _, _ = await build_preview_document(db, company=company, spec=spec)
    # Mark status UTSTEDT purely in memory so the preview PDF renders the
    # upcoming invoice number and KID rather than the literal word "utkast".
    document.status = InvoiceStatus.UTSTEDT
    await release_db_before_io(db)
    logo = await logo_service.load_logo(storage, company=company)
    pdf_bytes = faktura_pdf.render(
        document,
        logo=logo,
        is_test=bool(getattr(company, "is_test", False)),
    )
    return pdf_bytes, faktura_pdf.filename_for(document)
