"""Pagination, continuation note pages, full PDF rendering, and sample invoice construction."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from myntos.core.brand import brand_name
from myntos.core.formatting import format_orgnr
from myntos.domain.faktura import kid as faktura_kid
from myntos.domain.faktura.catalogue import unit_label
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    DEFAULT_PDF_STYLE,
    DocumentType,
    InvoiceStatus,
    PdfStyle,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.totals import DocumentTotals, line_net, totals
from myntos.domain.faktura.vat import percent
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.test_company import is_test_document_number

from .canvas import _build_pdf, _Page
from .footer import _foot, _foot_height, _note_lines, _row_height
from .header import (
    COLUMNS,
    _display_title,
    _draw_rule,
    _header,
    _kroner,
    _quantity,
    _table_head,
)
from .metrics import MARGIN, PAGE_HEIGHT, PAGE_WIDTH, truncate
from .styles import _labels, _lang, _style_of, _StyleSpec

if TYPE_CHECKING:
    from myntos.domain.faktura.logo import LogoImage
    from myntos.domain.ledger.models import Company

_NOTE_PAGE_LINE_STEP = 11.5
_NOTE_PAGE_BLANK_STEP = 7.0
_NOTE_PAGE_TOP_OFFSET = 84.0
_NOTE_PAGE_FLOOR = MARGIN + 6.0


def _continuation_header(
    page: _Page,
    document: SalesDocument,
    *,
    page_no: int,
    page_count: int,
    is_first_notes_page: bool,
    spec: _StyleSpec | None = None,
    is_test: bool = False,
) -> float:
    """Compact header for overflow note pages so maximum vertical space stays available."""
    active = spec or _style_of(document)
    serif = active.serif
    labels = _labels(document)
    is_test_doc = is_test or is_test_document_number(document.document_number)
    top = PAGE_HEIGHT - MARGIN - (10.0 if is_test_doc else 0.0)
    right = PAGE_WIDTH - MARGIN

    if not is_test_doc and active.top_bar_height > 0 and active.top_bar_rgb is not None:
        page.rect(
            0,
            PAGE_HEIGHT - active.top_bar_height,
            PAGE_WIDTH,
            active.top_bar_height,
            fill_rgb=active.top_bar_rgb,
        )

    if is_test_doc:
        en = _lang(document) == "en"
        raw_title = (
            ("TEST CREDIT NOTE" if en else "TESTKREDITNOTA")
            if document.is_credit_note
            else ("TEST INVOICE" if en else "TESTFAKTURA")
        )
    else:
        raw_title = labels["credit_note"] if document.is_credit_note else labels["invoice"]
    title = _display_title(raw_title, active)
    page.text(MARGIN, top - 4, document.seller_name, size=12, bold=True, rgb=active.ink_rgb)
    if document.seller_orgnr:
        suffix = " MVA" if document.seller_vat_registered else ""
        page.text(
            MARGIN,
            top - 18,
            f"Org.nr. {format_orgnr(document.seller_orgnr)}{suffix}",
            size=8,
            rgb=active.muted_rgb,
        )

    page.right(right, top - 4, title, size=13, bold=True, rgb=active.title_rgb, serif=serif)
    if is_test_doc:
        en = _lang(document) == "en"
        number_label = "Status"
        number_value = "Test (no invoice no.)" if en else "Test (ikke fakturanr.)"
    else:
        number_label = labels["credit_number"] if document.is_credit_note else labels["number"]
        number_value = document.document_number or labels["draft"]
    page.right(right - 90, top - 19, number_label, size=8.5, rgb=active.muted_rgb, serif=serif)
    page.right(right, top - 19, number_value, size=8.5, bold=True, rgb=active.ink_rgb, serif=serif)
    page.right(right - 90, top - 30, labels["page"], size=8.5, rgb=active.muted_rgb, serif=serif)
    page.right(
        right,
        top - 30,
        f"{page_no} {labels['page_sep']} {page_count}",
        size=8.5,
        rgb=active.ink_rgb,
        serif=serif,
    )

    _draw_rule(page, MARGIN, top - 42, right, active)
    heading = labels["notes_heading"] if is_first_notes_page else labels["notes_continued_heading"]
    page.text(
        MARGIN, top - 62, heading, size=10.5, bold=True, rgb=active.accent_rgb or active.ink_rgb
    )
    page.line(MARGIN, top - 68, right, width=0.4, grey=0.82, rgb=active.rule_rgb)
    return top - _NOTE_PAGE_TOP_OFFSET


def _paginate_notes(note_lines: Sequence[str], *, is_test: bool = False) -> list[list[str]]:
    """Split overflow note lines across continuation pages cleanly."""
    start_y = PAGE_HEIGHT - MARGIN - (10.0 if is_test else 0.0) - _NOTE_PAGE_TOP_OFFSET
    pages: list[list[str]] = []
    current: list[str] = []
    y = start_y

    for line in note_lines:
        if not current and not line:
            # Never start a continuation page with a leading blank line.
            continue
        step = _NOTE_PAGE_LINE_STEP if line else _NOTE_PAGE_BLANK_STEP
        if current and y - step < _NOTE_PAGE_FLOOR:
            while current and not current[-1]:
                current.pop()
            if current:
                pages.append(current)
            current = []
            y = start_y
            if not line:
                continue
        current.append(line)
        y -= step

    while current and not current[-1]:
        current.pop()
    if current:
        pages.append(current)
    return pages


@dataclass(frozen=True)
class _LayoutPlan:
    line_chunks: list[list[SalesDocumentLine]]
    note_pages: list[list[str]]
    foot_height: float
    overflow_notes: bool


def _plan_layout(
    document: SalesDocument,
    computed: DocumentTotals,
    *,
    logo: LogoImage | None = None,
    attachment_names: Sequence[str] = (),
    spec: _StyleSpec | None = None,
    is_test: bool = False,
) -> _LayoutPlan:
    """Paginate line items and decide whether notes stay inline or flow onto page 2+.

    Totals and payment details stay anchored on the final line-item page. If the
    wrapped note fits in the remaining vertical space above the bottom margin,
    it renders inline above the payment line; otherwise the final line-item page
    carries a short 'see page N' pointer and the full notes flow across dedicated
    continuation pages without ever pushing payment info off page 1 or clipping.
    """
    active = spec or _style_of(document)
    probe = _Page()
    start = _table_head(
        probe,
        document,
        _header(probe, document, page_no=1, page_count=2, logo=logo, spec=active, is_test=is_test),
        spec=active,
    )
    all_note_lines = _note_lines(document, serif=active.serif)
    base_foot_height = _foot_height(
        document,
        computed,
        attachment_names=attachment_names,
        inline_note_line_count=1 if all_note_lines else 0,
        spec=active,
    )
    full_foot_height = _foot_height(
        document,
        computed,
        attachment_names=attachment_names,
        inline_note_line_count=len(all_note_lines),
        spec=active,
    )
    line_floor = MARGIN + 24
    foot_floor = MARGIN + base_foot_height

    line_chunks: list[list[SalesDocumentLine]] = [[]]
    y = start
    remaining = list(document.lines)
    while remaining:
        line = remaining[0]
        height = _row_height(line, spec=active)
        floor = foot_floor if len(remaining) == 1 else line_floor
        if y - height < floor and line_chunks[-1]:
            line_chunks.append([])
            y = start
            continue
        line_chunks[-1].append(line)
        remaining.pop(0)
        y -= height

    if y - base_foot_height < MARGIN and line_chunks[-1]:
        line_chunks.append([])
        y = start

    # Keep short notes inline on the invoice page; move long notes to page 2+
    # whenever they would not fit cleanly alongside totals and payment details.
    if all_note_lines and y - full_foot_height < MARGIN:
        return _LayoutPlan(
            line_chunks=line_chunks,
            note_pages=_paginate_notes(all_note_lines, is_test=is_test),
            foot_height=base_foot_height,
            overflow_notes=True,
        )

    return _LayoutPlan(
        line_chunks=line_chunks,
        note_pages=[],
        foot_height=full_foot_height,
        overflow_notes=False,
    )


def render(
    document: SalesDocument,
    *,
    logo: LogoImage | None = None,
    attachment_names: Sequence[str] = (),
    style: PdfStyle | str | None = None,
    is_test: bool = False,
) -> bytes:
    """``document`` as PDF bytes, optionally with an embedded company logo.

    Works on a draft as well as an issued document: a draft prints ``utkast``
    (or ``draft`` in English) wherever issue-time fields (number, auto-KID,
    or unset issue date / foreign exchange rate) will be assigned, plus a
    large diagonal ``UTKAST``/``DRAFT`` watermark behind every page. Test
    companies render without a statutory invoice number and with a visible
    top warning banner and ``TESTFAKTURA``/``TEST INVOICE`` watermark on
    every page instead.
    """
    active = _style_of(document, style=style)
    serif = active.serif
    computed = totals(document)
    lang = _lang(document)
    labels = _labels(document)
    is_test_doc = is_test or is_test_document_number(document.document_number)
    plan = _plan_layout(
        document,
        computed,
        logo=logo,
        attachment_names=attachment_names,
        spec=active,
        is_test=is_test_doc,
    )
    total_pages = len(plan.line_chunks) + len(plan.note_pages)
    pages: list[_Page] = []
    right = PAGE_WIDTH - MARGIN

    for index, chunk in enumerate(plan.line_chunks):
        page = _Page()
        pages.append(page)
        y = _table_head(
            page,
            document,
            _header(
                page,
                document,
                page_no=index + 1,
                page_count=total_pages,
                logo=logo,
                spec=active,
                is_test=is_test_doc,
            ),
            spec=active,
        )
        for row_idx, line in enumerate(chunk):
            row_h = _row_height(line, spec=active)
            if active.row_zebra_fill is not None and row_idx % 2 == 1:
                page.rect(
                    MARGIN - 4.0,
                    y - (row_h - 11.5),
                    (right + 4.0) - (MARGIN - 4.0),
                    row_h,
                    fill_rgb=active.row_zebra_fill,
                )
            description = truncate(
                line.description, 9, COLUMNS["quantity"] - MARGIN - 34, serif=serif
            )
            unit_text = truncate(
                unit_label(line.unit_code, lang=lang, compact=True), 9, 48, serif=serif
            )
            page.text(COLUMNS["description"], y, description, size=9, rgb=active.ink_rgb)
            page.right(
                COLUMNS["quantity"],
                y,
                _quantity(line.quantity),
                size=9,
                rgb=active.ink_rgb,
                serif=serif,
            )
            page.text(COLUMNS["unit"], y, unit_text, size=9, rgb=active.ink_rgb)
            page.right(
                COLUMNS["price"],
                y,
                _kroner(line.unit_price),
                size=9,
                rgb=active.ink_rgb,
                serif=serif,
            )
            if not document.seller_is_private:
                page.right(
                    COLUMNS["vat"],
                    y,
                    _vat_label(document, line.tax_rate),
                    size=9,
                    rgb=active.ink_rgb,
                    serif=serif,
                )
            page.right(
                COLUMNS["amount"],
                y,
                _kroner(line.net_amount),
                size=9,
                rgb=active.ink_rgb,
                serif=serif,
            )
            y -= active.row_step
            if line.discount_rate > ZERO:
                page.text(
                    COLUMNS["description"] + 8,
                    y + (active.row_step - 11.0),
                    f"{labels['line_discount']} {percent(line.discount_rate)} %",
                    size=7.5,
                    rgb=active.muted_rgb,
                )
                y -= 10
            if active.row_hairline_rgb is not None and row_idx < len(chunk) - 1:
                page.line(
                    MARGIN - 4.0,
                    y + (active.row_step - 4.5),
                    right + 4.0,
                    width=0.35,
                    rgb=active.row_hairline_rgb,
                )
        if index == len(plan.line_chunks) - 1:
            foot_note_lines = (
                [labels["notes_see_page"].format(page=len(plan.line_chunks) + 1)]
                if plan.overflow_notes
                else _note_lines(document, serif=serif)
            )
            _foot(
                page,
                document,
                computed,
                min(y, MARGIN + plan.foot_height),
                attachment_names=attachment_names,
                note_lines=foot_note_lines,
                spec=active,
                is_test=is_test_doc,
            )

    for note_index, note_chunk in enumerate(plan.note_pages):
        page = _Page()
        pages.append(page)
        page_no = len(plan.line_chunks) + note_index + 1
        y = _continuation_header(
            page,
            document,
            page_no=page_no,
            page_count=total_pages,
            is_first_notes_page=note_index == 0,
            spec=active,
            is_test=is_test_doc,
        )
        for note_line in note_chunk:
            if note_line:
                page.text(MARGIN, y, note_line, size=8.5, rgb=active.ink_rgb)
                y -= _NOTE_PAGE_LINE_STEP
            else:
                y -= _NOTE_PAGE_BLANK_STEP

    if is_test_doc:
        banner_text = (
            "TEST COMPANY - NOT A VALID INVOICE (NO INVOICE NUMBER)"
            if lang == "en"
            else "TESTFORETAK - IKKE ET GYLDIG SALGSDOKUMENT (UTEN FAKTURANUMMER)"
        )
        watermark_text = "TEST INVOICE" if lang == "en" else "TESTFAKTURA"
        for page in pages:
            page.diagonal_watermark(watermark_text)
            page.test_banner(banner_text)
    elif not document.is_issued:
        watermark_text = "DRAFT" if lang == "en" else "UTKAST"
        for page in pages:
            page.diagonal_watermark(
                watermark_text,
                size=112.0,
                rgb=(0.86, 0.87, 0.88),
            )

    return _build_pdf(pages, logo=logo, serif=serif)


def _vat_label(document: SalesDocument, rate: Decimal) -> str:
    """The rate as it appears in the line's VAT column."""
    if document.reverse_charge:
        return _labels(document)["reverse_charge_short"]
    return f"{percent(rate)} %"


def filename_for(document: SalesDocument) -> str:
    """What the archived and downloaded file is called."""
    if _lang(document) == "en":
        kind = "credit-note" if document.document_type is DocumentType.KREDITNOTA else "invoice"
        return f"{kind}-{document.document_number or 'draft'}.pdf"
    kind = "kreditnota" if document.document_type is DocumentType.KREDITNOTA else "faktura"
    return f"{kind}-{document.document_number or 'utkast'}.pdf"


def build_sample_document(
    company: Company,
    *,
    style: PdfStyle | str = DEFAULT_PDF_STYLE,
    language: str = DEFAULT_LANGUAGE,
    issue_date: date,
    document_number: str | None = None,
    prefix: str = "",
) -> SalesDocument:
    """Construct an unsaved sample invoice for previewing a PDF visual style.

    Uses the company's real seller identity, VAT registration, primary bank
    account, and OCR/KID rule (when enabled) paired with realistic sample lines
    (including a line discount) so the preview shows header layout, table
    styling, VAT breakdown, totals, and payment details exactly as real
    invoices render. Never persisted to the database.
    """
    lang = "en" if str(language).strip().lower() == "en" else "nb"
    en = lang == "en"
    primary_account = company.primary_bank_account
    if primary_account is not None and not getattr(primary_account, "is_invoice_eligible", True):
        primary_account = None
    if primary_account is None:
        seller_account = "12345678903"
        seller_iban = None
        seller_bic = None
    else:
        if getattr(primary_account, "account_kind", "norsk_bank") == "utenlandsk_bank" and (
            primary_account.iban
        ):
            seller_account = primary_account.iban
        else:
            seller_account = primary_account.account[:34]
        seller_iban = primary_account.iban
        seller_bic = primary_account.bic

    doc_no = (document_number or "").strip() or f"{issue_date.year}-0042"
    payment_ref: str | None = None
    if primary_account is not None and bool(getattr(primary_account, "ocr_enabled", False)):
        payment_ref = faktura_kid.preview_for_next(
            doc_no,
            issue_date=issue_date,
            config=faktura_kid.config_from_bank_account(primary_account),
            prefix=prefix,
        )

    vat_registered = bool(company.vat_registered) and not company.is_private
    tax_code = "3" if vat_registered else "0"
    tax_rate = Decimal("0.250000") if vat_registered else Decimal("0.000000")

    raw_lines = (
        (
            "Advisory and project follow-up" if en else "Rådgivning og prosjektoppfølging",
            Decimal("8"),
            "HUR",
            Decimal("1250.00"),
            Decimal("0.000000"),
        ),
        (
            "Setup and configuration" if en else "Oppsett og konfigurasjon",
            Decimal("1"),
            "EA",
            Decimal("4500.00"),
            Decimal("0.100000"),
        ),
        (
            "Monthly operations and maintenance" if en else "Månedlig drift og vedlikehold",
            Decimal("1"),
            "EA",
            Decimal("1950.00"),
            Decimal("0.000000"),
        ),
    )

    lines: list[SalesDocumentLine] = []
    for idx, (desc, qty, unit_code, unit_price, discount_rate) in enumerate(raw_lines, start=1):
        net = line_net(quantity=qty, unit_price=unit_price, discount_rate=discount_rate)
        vat = quantize_money(net * tax_rate)
        lines.append(
            SalesDocumentLine(
                line_no=idx,
                description=desc,
                quantity=qty,
                unit_code=unit_code,
                unit_price=unit_price,
                discount_rate=discount_rate,
                tax_code=tax_code,
                tax_rate=tax_rate,
                income_account_number="3000",
                net_amount=net,
                vat_amount=vat,
            )
        )

    style_value = style.value if isinstance(style, PdfStyle) else str(style)
    return SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTSTEDT,
        document_number=doc_no,
        buyer_name="Sample Customer AS" if en else "Eksempelkunde AS",
        buyer_orgnr="987654321",
        buyer_address_line="Storgata 12",
        buyer_postal_code="0155",
        buyer_city="Oslo",
        buyer_country="NO",
        buyer_is_business=True,
        seller_name=company.name,
        seller_orgnr=company.orgnr,
        seller_address_line=company.address_line,
        seller_postal_code=company.postal_code,
        seller_city=company.city,
        seller_country=company.country or "NO",
        seller_vat_registered=vat_registered,
        seller_in_foretaksregisteret=bool(company.in_foretaksregisteret),
        seller_organisation_form=company.organisation_form,
        seller_bank_account=seller_account,
        seller_iban=seller_iban,
        seller_bic=seller_bic,
        issue_date=issue_date,
        delivery_date=issue_date,
        due_date=issue_date + timedelta(days=14),
        currency_code="NOK",
        payment_reference=payment_ref,
        payment_reference_auto=False,
        buyer_reference="Ola Nordmann",
        note=(
            f"Sample invoice for previewing invoice PDF styles in {brand_name()}."
            if en
            else f"Eksempelfaktura for forhåndsvisning av fakturautseende i {brand_name()}."
        ),
        reverse_charge=False,
        document_discount_rate=Decimal("0.000000"),
        document_discount_amount=Decimal("0.00"),
        language=lang,
        pdf_style=style_value,
        lines=lines,
    )
