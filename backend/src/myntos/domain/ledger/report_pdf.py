"""Pure-Python PDF generators for statutory accounting reports (bokføringsloven § 5).

Zero external PDF dependencies: reuses :mod:`myntos.domain.faktura.pdf`'s
WinAnsi (cp1252) Helvetica primitives and exact-offset PDF 1.4 assembly, adding
A4 landscape geometry so wide multi-column tables (Saldobalanse, Hovedbok,
Kunde- og leverandørspesifikasjon with aging buckets, MVA-spesifikasjon) print
cleanly without crowding numbers or truncating amounts.

Every page carries:
- Report title, company name, orgnr (with MVA suffix when registered), period
  or cutoff date, and generation date in the header.
- Repeating table column headers automatically on page breaks.
- Footer with company identity and ``Side X av Y`` page numbers.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from datetime import date
from decimal import Decimal

from myntos.core.brand import brand_name
from myntos.core.formatting import format_orgnr as _fmt_orgnr
from myntos.domain.faktura.pdf import (
    BOLD,
    REGULAR,
    _kroner,
    _Page,
    text_width,
    wrap,
)
from myntos.domain.ledger.models import AccountType, Company, PartyType
from myntos.domain.ledger.report import Line, LineKind, PeriodFigures, YearFigures
from myntos.domain.ledger.report_csv import format_vat_rate as _fmt_rate
from myntos.domain.ledger.statutory import (
    GeneralLedger,
    SubledgerReport,
    TrialBalance,
    VatReport,
    today_in_norway,
)

# A4 dimensions in PostScript points.
PORTRAIT_WIDTH = 595
PORTRAIT_HEIGHT = 842
LANDSCAPE_WIDTH = 842
LANDSCAPE_HEIGHT = 595

MARGIN_PORTRAIT = 44
MARGIN_LANDSCAPE = 36

_ACCOUNT_TYPE_SHORT: dict[AccountType, str] = {
    AccountType.EIENDEL: "Eiendel",
    AccountType.GJELD: "Gjeld",
    AccountType.EGENKAPITAL: "Egenkap.",
    AccountType.INNTEKT: "Inntekt",
    AccountType.KOSTNAD: "Kostnad",
}

_VAT_SIDE_SHORT: dict[str, str] = {
    "utgaaende": "Utgående",
    "inngaaende": "Inngående",
    "ikke_rapporterbar": "Ikke rapp.",
}


_PDF_LINE_WS_RE = re.compile(r"[\r\n\t\x0b\x0c\u0085\u2028\u2029]+")
_PDF_LINE_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_PDF_NOTE_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def _clean_line(text: str) -> str:
    """Normalize NFC and whitespace/control bytes to match ``_pdf_string`` before measuring."""
    normalized = unicodedata.normalize("NFC", text)
    return _PDF_LINE_CTRL_RE.sub("", _PDF_LINE_WS_RE.sub(" ", normalized))


def _fit(text: str, size: float, limit: float, *, bold: bool = False) -> str:
    """Shorten ``text`` with an ellipsis in O(min(len(text), limit)) time."""
    cleaned = _clean_line(text)
    if not cleaned or limit <= 0:
        return ""
    ellipsis = "…"
    ellipsis_w = text_width(ellipsis, size, bold=bold)
    budget = limit - ellipsis_w
    acc = 0.0
    cut = 0
    for idx, ch in enumerate(cleaned):
        ch_w = text_width(ch, size, bold=bold)
        if acc + ch_w <= budget:
            cut = idx + 1
        acc += ch_w
        if acc > limit:
            return cleaned[:cut].rstrip() + ellipsis if budget > 0 else ellipsis
    return cleaned


def _fmt_date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def _build_pdf_sized(pages: list[_Page], *, width: int, height: int) -> bytes:
    """Assemble ``pages`` into a PDF 1.4 byte stream with exact xref offsets."""
    if not pages:
        pages = [_Page()]
    objects: dict[int, bytes] = {}
    page_ids = [5 + index * 2 for index in range(len(pages))]

    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = b" ".join(b"%d 0 R" % page_id for page_id in page_ids)
    objects[2] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(pages))
    objects[3] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    objects[4] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"
    )

    for index, page in enumerate(pages):
        page_id = page_ids[index]
        contents_id = page_id + 1
        objects[page_id] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
            b"/Resources << /Font << /%s 3 0 R /%s 4 0 R >> >> /Contents %d 0 R >>"
            % (
                width,
                height,
                REGULAR.encode("ascii"),
                BOLD.encode("ascii"),
                contents_id,
            )
        )
        stream = page.render()
        objects[contents_id] = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream)

    out = bytearray(b"%PDF-1.4\n")
    out += b"%\xe2\xe3\xcf\xd3\n"
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, objects[number])

    xref_offset = len(out)
    count = len(objects) + 1
    out += b"xref\n0 %d\n" % count
    out += b"0000000000 65535 f \n"
    for number in sorted(objects):
        out += b"%010d 00000 n \n" % offsets[number]
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (count, xref_offset)
    return bytes(out)


class _ReportWriter:
    """Multi-page paginated table writer with repeating column headers."""

    def __init__(
        self,
        *,
        company: Company,
        title: str,
        period_label: str,
        landscape: bool = False,
        generated_on: date | None = None,
    ) -> None:
        self._company = company
        self._title = title
        self._period_label = period_label
        self._generated_on = generated_on or today_in_norway()
        self.width = LANDSCAPE_WIDTH if landscape else PORTRAIT_WIDTH
        self.height = LANDSCAPE_HEIGHT if landscape else PORTRAIT_HEIGHT
        self.margin = MARGIN_LANDSCAPE if landscape else MARGIN_PORTRAIT
        self.right_x = float(self.width - self.margin)
        self.left_x = float(self.margin)
        self.pages: list[_Page] = []
        self.y = 0.0
        self._table_header: Callable[[_ReportWriter], None] | None = None
        self._new_page(first=True)

    @property
    def page(self) -> _Page:
        return self.pages[-1]

    def _company_meta(self, max_width: float, *, size: float) -> str:
        if not self._company.orgnr:
            return _fit(self._company.name, size, max_width)
        suffix = " MVA" if self._company.vat_registered else ""
        tail = f"  |  Org.nr. {_fmt_orgnr(self._company.orgnr)}{suffix}"
        tail_w = text_width(tail, size)
        if max_width <= tail_w + 24:
            return _fit(f"{self._company.name}{tail}", size, max_width)
        return _fit(self._company.name, size, max_width - tail_w) + tail

    def _new_page(self, *, first: bool = False) -> None:
        p = _Page()
        self.pages.append(p)
        top = float(self.height - self.margin)
        usable_w = self.right_x - self.left_x
        if first:
            date_label = f"Utarbeidet {_fmt_date(self._generated_on)}"
            title_limit = max(80.0, usable_w - text_width(date_label, 8) - 12.0)
            p.text(
                self.left_x, top, _fit(self._title, 14, title_limit, bold=True), size=14, bold=True
            )
            p.right(self.right_x, top + 1, date_label, size=8)
            period_fit = _fit(self._period_label, 9, usable_w * 0.45, bold=True)
            meta_limit = max(80.0, usable_w - text_width(period_fit, 9, bold=True) - 12.0)
            p.text(self.left_x, top - 16, self._company_meta(meta_limit, size=9), size=9)
            p.right(self.right_x, top - 16, period_fit, size=9, bold=True)
            p.line(self.left_x, top - 24, self.right_x, width=0.8, grey=0.35)
            self.y = top - 38
        else:
            title_fit = _fit(self._title, 9, usable_w * 0.45, bold=True)
            right_limit = max(80.0, usable_w - text_width(title_fit, 9, bold=True) - 12.0)
            period_clean = _clean_line(self._period_label)
            sep_period = f"  |  {period_clean}" if period_clean else ""
            sep_w = text_width(sep_period, 8)
            if sep_period and right_limit > sep_w + 40.0:
                right_header = _fit(self._company.name, 8, right_limit - sep_w) + sep_period
            else:
                right_header = _fit(f"{self._company.name}{sep_period}", 8, right_limit)
            p.text(self.left_x, top, title_fit, size=9, bold=True)
            p.right(self.right_x, top, right_header, size=8)
            p.line(self.left_x, top - 7, self.right_x, width=0.5, grey=0.65)
            self.y = top - 22
            if self._table_header is not None:
                self._table_header(self)

    def ensure(self, height: float) -> None:
        if self.y - height < self.margin + 22:
            self._new_page()

    def set_table_header(self, callback: Callable[[_ReportWriter], None] | None) -> None:
        self._table_header = callback

    def section(self, text: str, *, space_before: float = 10) -> None:
        self.set_table_header(None)
        self.y -= space_before
        self.ensure(28)
        self.page.text(
            self.left_x,
            self.y,
            _fit(text, 10.5, self.right_x - self.left_x, bold=True),
            size=10.5,
            bold=True,
        )
        self.page.line(self.left_x, self.y - 4, self.right_x, width=0.5, grey=0.6)
        self.y -= 16

    def note(self, text: str, *, size: float = 8) -> None:
        cleaned = _PDF_NOTE_CTRL_RE.sub("", unicodedata.normalize("NFC", text)).replace("\t", " ")
        lines = wrap(cleaned, size, self.right_x - self.left_x)
        if not lines:
            return
        line_step = max(11.0, size + 4.0)
        for line in lines:
            self.ensure(line_step + 2.0)
            self.page.text(self.left_x, self.y, line, size=size)
            self.y -= line_step

    def finalize(self) -> bytes:
        total = len(self.pages)
        usable_w = self.right_x - self.left_x
        brand_prefix = f"{brand_name()}  |  "
        orgnr_part = f" (org.nr. {_fmt_orgnr(self._company.orgnr)})" if self._company.orgnr else ""
        fixed_w = text_width(brand_prefix + orgnr_part, 7.5)
        for index, p in enumerate(self.pages, start=1):
            page_label = f"Side {index} av {total}"
            left_limit = max(80.0, usable_w - text_width(page_label, 7.5) - 12.0)
            if left_limit > fixed_w + 30.0:
                footer_left = (
                    brand_prefix + _fit(self._company.name, 7.5, left_limit - fixed_w) + orgnr_part
                )
            else:
                footer_left = _fit(
                    f"{brand_prefix}{self._company.name}{orgnr_part}", 7.5, left_limit
                )
            p.line(self.left_x, self.margin + 10, self.right_x, width=0.4, grey=0.75)
            p.text(self.left_x, self.margin, footer_left, size=7.5)
            p.right(self.right_x, self.margin, page_label, size=7.5)
        return _build_pdf_sized(self.pages, width=self.width, height=self.height)


# --- 1. Resultatregnskap og balanse -----------------------------------------------


def render_accounts_pdf(
    company: Company,
    *,
    years: Sequence[YearFigures] | None = None,
    period: PeriodFigures | None = None,
    generated_on: date | None = None,
) -> bytes:
    """Render Resultatregnskap og balanse as A4 PDF (custom period or multi-year side by side)."""
    if period is not None:
        period_label = f"Periode {_fmt_date(period.start_date)} - {_fmt_date(period.end_date)}"
        doc = _ReportWriter(
            company=company,
            title="Resultatregnskap og balanse",
            period_label=period_label,
            landscape=False,
            generated_on=generated_on,
        )

        def _draw_statement(heading: str, lines: Sequence[Line]) -> None:
            doc.section(heading, space_before=6)

            def _head(w: _ReportWriter) -> None:
                w.page.text(w.left_x, w.y, "Post / konto", size=8, bold=True)
                w.page.right(w.right_x, w.y, "Beløp NOK", size=8, bold=True)
                w.page.line(w.left_x, w.y - 4, w.right_x, width=0.5, grey=0.55)
                w.y -= 14

            _head(doc)
            doc.set_table_header(_head)
            label_limit = doc.right_x - doc.left_x - 100
            for line in lines:
                is_sum = line.kind is LineKind.SUM
                doc.ensure(16)
                if is_sum:
                    doc.page.line(doc.left_x, doc.y + 9, doc.right_x, width=0.35, grey=0.78)
                doc.page.text(
                    doc.left_x,
                    doc.y,
                    _fit(line.label, 9, label_limit, bold=is_sum),
                    size=9,
                    bold=is_sum,
                )
                doc.page.right(doc.right_x, doc.y, _kroner(line.amount), size=9, bold=is_sum)
                doc.y -= 14 if is_sum else 12.5
                for acc in line.accounts:
                    doc.ensure(12)
                    acc_label = _fit(f"{acc.account_number} {acc.description}", 8, label_limit - 12)
                    doc.page.text(doc.left_x + 12, doc.y, acc_label, size=8)
                    doc.page.right(doc.right_x, doc.y, _kroner(acc.amount), size=8)
                    doc.y -= 11
            doc.set_table_header(None)

        _draw_statement(
            f"Resultatregnskap ({_fmt_date(period.start_date)} - {_fmt_date(period.end_date)})",
            period.result_lines,
        )
        _draw_statement(f"Balanse per {_fmt_date(period.end_date)}", period.balance_lines)
        doc.y -= 6
        doc.note("Tallene er hentet direkte fra bokførte bilag (ekskl. mva).")
        return doc.finalize()

    # Yearly side-by-side view (up to 6 newest years so numeric columns never overlap).
    year_list = list(years or ())
    shown_years = year_list[:6]
    landscape = len(shown_years) > 3
    period_label = (
        f"Regnskapsår {shown_years[-1].year} - {shown_years[0].year}"
        if shown_years
        else "Ingen regnskapsår"
    )
    doc = _ReportWriter(
        company=company,
        title="Resultatregnskap og balanse",
        period_label=period_label,
        landscape=landscape,
        generated_on=generated_on,
    )
    col_step = 82.0
    col_xs = [
        doc.right_x - col_step * (len(shown_years) - 1 - idx) for idx in range(len(shown_years))
    ]
    label_limit = (col_xs[0] - doc.left_x - 65) if col_xs else (doc.right_x - doc.left_x - 20)

    def _draw_yearly(heading: str, attr: str) -> None:
        doc.section(heading, space_before=6)
        if not shown_years:
            doc.note("Ingen regnskapsår registrert.")
            return

        def _head(w: _ReportWriter) -> None:
            w.page.text(w.left_x, w.y, "Post / konto (NOK)", size=8, bold=True)
            for idx, fy in enumerate(shown_years):
                w.page.right(col_xs[idx], w.y, str(fy.year), size=8, bold=True)
            w.page.line(w.left_x, w.y - 4, w.right_x, width=0.5, grey=0.55)
            w.y -= 14

        _head(doc)
        doc.set_table_header(_head)
        first_lines: list[Line] = getattr(shown_years[0], attr)
        by_year = [{ln.key: ln for ln in getattr(fy, attr)} for fy in shown_years]
        for base_line in first_lines:
            is_sum = base_line.kind is LineKind.SUM
            doc.ensure(15)
            if is_sum:
                doc.page.line(doc.left_x, doc.y + 9, doc.right_x, width=0.35, grey=0.78)
            doc.page.text(
                doc.left_x,
                doc.y,
                _fit(base_line.label, 8.5, max(80.0, label_limit), bold=is_sum),
                size=8.5,
                bold=is_sum,
            )
            for idx, line_map in enumerate(by_year):
                ln = line_map.get(base_line.key)
                if ln is not None:
                    doc.page.right(col_xs[idx], doc.y, _kroner(ln.amount), size=8.5, bold=is_sum)
            doc.y -= 13.5 if is_sum else 12

            account_names: dict[str, str] = {}
            account_amounts: dict[str, dict[int, Decimal]] = {}
            for idx, line_map in enumerate(by_year):
                ln = line_map.get(base_line.key)
                if ln is None:
                    continue
                for acc in ln.accounts:
                    account_names.setdefault(acc.account_number, acc.description)
                    account_amounts.setdefault(acc.account_number, {})[idx] = acc.amount
            for acc_no in sorted(account_names):
                doc.ensure(11.5)
                acc_label = _fit(
                    f"{acc_no} {account_names[acc_no]}", 7.5, max(70.0, label_limit - 10)
                )
                doc.page.text(doc.left_x + 10, doc.y, acc_label, size=7.5)
                per_year = account_amounts[acc_no]
                for idx in range(len(shown_years)):
                    amt = per_year.get(idx)
                    if amt is not None and amt != Decimal("0.00"):
                        doc.page.right(col_xs[idx], doc.y, _kroner(amt), size=7.5)
                doc.y -= 10.5
        doc.set_table_header(None)

    _draw_yearly("Resultatregnskap", "result_lines")
    _draw_yearly("Balanse", "balance_lines")
    if len(year_list) > len(shown_years):
        doc.y -= 4
        doc.note(f"Viser de {len(shown_years)} nyeste av {len(year_list)} regnskapsår.")
    return doc.finalize()


# --- 2. Saldobalanse (Trial Balance) ----------------------------------------------


def render_trial_balance_pdf(
    company: Company,
    tb: TrialBalance,
    *,
    generated_on: date | None = None,
) -> bytes:
    """Render Saldobalanse as A4 landscape PDF."""
    period_label = f"Periode {_fmt_date(tb.start_date)} - {_fmt_date(tb.end_date)}"
    doc = _ReportWriter(
        company=company,
        title="Saldobalanse",
        period_label=period_label,
        landscape=True,
        generated_on=generated_on,
    )

    x_no = doc.left_x
    x_name = doc.left_x + 48
    x_type = doc.left_x + 258
    x_ib = doc.left_x + 392
    x_deb = doc.left_x + 486
    x_cred = doc.left_x + 580
    x_net = doc.left_x + 674
    x_ub = doc.right_x

    def _head(w: _ReportWriter) -> None:
        w.page.text(x_no, w.y, "Konto", size=8, bold=True)
        w.page.text(x_name, w.y, "Kontonavn", size=8, bold=True)
        w.page.text(x_type, w.y, "Type", size=8, bold=True)
        w.page.right(x_ib, w.y, "IB saldo", size=8, bold=True)
        w.page.right(x_deb, w.y, "Debet", size=8, bold=True)
        w.page.right(x_cred, w.y, "Kredit", size=8, bold=True)
        w.page.right(x_net, w.y, "Endring", size=8, bold=True)
        w.page.right(x_ub, w.y, "UB saldo", size=8, bold=True)
        w.page.line(w.left_x, w.y - 4, w.right_x, width=0.6, grey=0.45)
        w.y -= 14

    _head(doc)
    doc.set_table_header(_head)

    if not tb.rows:
        doc.note("Ingen posteringer eller saldoer i valgt periode.")
    else:
        for row in tb.rows:
            doc.ensure(13)
            doc.page.text(
                x_no,
                doc.y,
                _fit(row.account_number or "-", 8, x_name - x_no - 4, bold=row.is_derived),
                size=8,
                bold=row.is_derived,
            )
            doc.page.text(
                x_name,
                doc.y,
                _fit(row.description, 8, x_type - x_name - 8, bold=row.is_derived),
                size=8,
                bold=row.is_derived,
            )
            doc.page.text(
                x_type,
                doc.y,
                _ACCOUNT_TYPE_SHORT.get(row.account_type, row.account_type.value),
                size=7.5,
            )
            doc.page.right(x_ib, doc.y, _kroner(row.opening_balance), size=8)
            doc.page.right(x_deb, doc.y, _kroner(row.period_debit), size=8)
            doc.page.right(x_cred, doc.y, _kroner(row.period_credit), size=8)
            doc.page.right(x_net, doc.y, _kroner(row.period_net), size=8)
            doc.page.right(x_ub, doc.y, _kroner(row.closing_balance), size=8, bold=row.is_derived)
            doc.y -= 12

        doc.set_table_header(None)
        doc.ensure(42)
        doc.page.line(doc.left_x, doc.y + 4, doc.right_x, width=0.7, grey=0.35)
        doc.y -= 8
        doc.page.text(x_name, doc.y, "Sum periode debet / kredit", size=8.5, bold=True)
        doc.page.right(
            x_ib,
            doc.y,
            _kroner(tb.totals.opening_debit - tb.totals.opening_credit),
            size=8.5,
            bold=True,
        )
        doc.page.right(x_deb, doc.y, _kroner(tb.totals.period_debit), size=8.5, bold=True)
        doc.page.right(x_cred, doc.y, _kroner(tb.totals.period_credit), size=8.5, bold=True)
        doc.page.right(x_net, doc.y, _kroner(tb.totals.period_net), size=8.5, bold=True)
        doc.page.right(
            x_ub,
            doc.y,
            _kroner(tb.totals.closing_debit - tb.totals.closing_credit),
            size=8.5,
            bold=True,
        )
        doc.y -= 14
        doc.note(
            f"Kontroll IB: Debet {_kroner(tb.totals.opening_debit)} = "
            f"Kredit {_kroner(tb.totals.opening_credit)}   |   "
            f"Kontroll UB: Debet {_kroner(tb.totals.closing_debit)} = "
            f"Kredit {_kroner(tb.totals.closing_credit)}",
            size=7.5,
        )
        if tb.undisposed_prior_result != Decimal("0.00"):
            doc.note(
                "Merk: Tidligere regnskapsår er ikke avsluttet under Årsavslutning; "
                "udisponert resultat fra tidligere år er ført på egen linje for balansekontroll.",
                size=7.5,
            )

    return doc.finalize()


# --- 3. Hovedbok (General Ledger) -------------------------------------------------


def render_general_ledger_pdf(
    company: Company,
    gl: GeneralLedger,
    *,
    generated_on: date | None = None,
) -> bytes:
    """Render Hovedbok (kontospesifikasjon) as A4 landscape PDF."""
    title = (
        f"Hovedbok - konto {gl.account_filter}"
        if gl.account_filter
        else "Hovedbok (kontospesifikasjon)"
    )
    period_label = f"Periode {_fmt_date(gl.start_date)} - {_fmt_date(gl.end_date)}"
    doc = _ReportWriter(
        company=company,
        title=title,
        period_label=period_label,
        landscape=True,
        generated_on=generated_on,
    )

    x_date = doc.left_x
    x_vno = doc.left_x + 58
    x_jnl = doc.left_x + 124
    x_desc = doc.left_x + 178
    x_party = doc.left_x + 408
    x_vat = doc.left_x + 518
    x_deb = doc.left_x + 610
    x_cred = doc.left_x + 690
    x_bal = doc.right_x

    def _head(w: _ReportWriter) -> None:
        w.page.text(x_date, w.y, "Dato", size=7.5, bold=True)
        w.page.text(x_vno, w.y, "Bilag", size=7.5, bold=True)
        w.page.text(x_jnl, w.y, "Journal", size=7.5, bold=True)
        w.page.text(x_desc, w.y, "Beskrivelse", size=7.5, bold=True)
        w.page.text(x_party, w.y, "Motpart", size=7.5, bold=True)
        w.page.text(x_vat, w.y, "Mva", size=7.5, bold=True)
        w.page.right(x_deb, w.y, "Debet", size=7.5, bold=True)
        w.page.right(x_cred, w.y, "Kredit", size=7.5, bold=True)
        w.page.right(x_bal, w.y, "Saldo", size=7.5, bold=True)
        w.page.line(w.left_x, w.y - 4, w.right_x, width=0.5, grey=0.5)
        w.y -= 13

    if not gl.accounts:
        doc.note("Ingen kontobevegelser i valgt periode.")
        return doc.finalize()

    for account in gl.accounts:
        doc.set_table_header(None)
        doc.ensure(46)
        ib_ub_label = (
            f"IB: {_kroner(account.opening_balance)}   |   UB: {_kroner(account.closing_balance)}"
        )
        acc_title_limit = max(
            80.0, doc.right_x - doc.left_x - text_width(ib_ub_label, 8.5, bold=True) - 10.0
        )
        doc.page.text(
            doc.left_x,
            doc.y,
            _fit(
                f"{account.account_number} {account.description}",
                9.5,
                acc_title_limit,
                bold=True,
            ),
            size=9.5,
            bold=True,
        )
        doc.page.right(doc.right_x, doc.y, ib_ub_label, size=8.5, bold=True)
        doc.y -= 13
        _head(doc)
        doc.set_table_header(_head)

        # IB line
        doc.ensure(12)
        doc.page.text(x_date, doc.y, _fmt_date(gl.start_date), size=7.5)
        doc.page.text(x_jnl, doc.y, "IB", size=7.5)
        doc.page.text(x_desc, doc.y, "Inngående saldo", size=7.5)
        doc.page.right(x_bal, doc.y, _kroner(account.opening_balance), size=7.5)
        doc.y -= 11

        for ln in account.lines:
            doc.ensure(12)
            doc.page.text(x_date, doc.y, _fmt_date(ln.transaction_date), size=7.5)
            doc.page.text(x_vno, doc.y, _fit(ln.voucher_no, 7.5, x_jnl - x_vno - 6), size=7.5)
            doc.page.text(x_jnl, doc.y, _fit(ln.journal, 7.5, x_desc - x_jnl - 6), size=7.5)
            doc.page.text(x_desc, doc.y, _fit(ln.description, 7.5, x_party - x_desc - 8), size=7.5)
            if ln.party_name:
                doc.page.text(
                    x_party,
                    doc.y,
                    _fit(ln.party_name, 7.5, x_vat - x_party - 6),
                    size=7.5,
                )
            if ln.tax_code:
                doc.page.text(x_vat, doc.y, _fit(ln.tax_code, 7.5, 34.0), size=7.5)
            if ln.debit != Decimal("0.00"):
                doc.page.right(x_deb, doc.y, _kroner(ln.debit), size=7.5)
            if ln.credit != Decimal("0.00"):
                doc.page.right(x_cred, doc.y, _kroner(ln.credit), size=7.5)
            doc.page.right(x_bal, doc.y, _kroner(ln.running_balance), size=7.5)
            doc.y -= 11

        # UB line
        doc.ensure(16)
        doc.page.line(doc.left_x, doc.y + 8, doc.right_x, width=0.35, grey=0.75)
        doc.page.text(
            x_desc,
            doc.y,
            _fit(
                f"Sum og utgående saldo konto {account.account_number}",
                8,
                x_deb - x_desc - 64.0,
                bold=True,
            ),
            size=8,
            bold=True,
        )
        doc.page.right(x_deb, doc.y, _kroner(account.period_debit), size=8, bold=True)
        doc.page.right(x_cred, doc.y, _kroner(account.period_credit), size=8, bold=True)
        doc.page.right(x_bal, doc.y, _kroner(account.closing_balance), size=8, bold=True)
        doc.y -= 18

    doc.set_table_header(None)
    doc.ensure(22)
    doc.page.line(doc.left_x, doc.y + 8, doc.right_x, width=0.7, grey=0.35)
    doc.page.text(
        doc.left_x,
        doc.y - 2,
        f"Totalt ({len(gl.accounts)} kontoer, {gl.line_count} posteringer)",
        size=8.5,
        bold=True,
    )
    doc.page.right(x_deb, doc.y - 2, _kroner(gl.total_debit), size=8.5, bold=True)
    doc.page.right(x_cred, doc.y - 2, _kroner(gl.total_credit), size=8.5, bold=True)
    return doc.finalize()


# --- 4. Kunde- og leverandørspesifikasjon (Reskontro) -----------------------------


def render_subledger_pdf(
    company: Company,
    report: SubledgerReport,
    *,
    generated_on: date | None = None,
) -> bytes:
    """Render Kunde- eller leverandørspesifikasjon with aging buckets as A4 landscape PDF."""
    is_customer = report.party_type is PartyType.KUNDE
    title = (
        "Kundespesifikasjon (kundereskontro)"
        if is_customer
        else "Leverandørspesifikasjon (leverandørreskontro)"
    )
    period_label = (
        f"Per {_fmt_date(report.as_of)} (bevegelser fra {_fmt_date(report.period_start)})"
    )
    doc = _ReportWriter(
        company=company,
        title=title,
        period_label=period_label,
        landscape=True,
        generated_on=generated_on,
    )

    x_nr = doc.left_x
    x_name = doc.left_x + 42
    x_ib = doc.left_x + 252
    x_deb = doc.left_x + 318
    x_cred = doc.left_x + 384
    x_ub = doc.left_x + 452
    x_nf = doc.left_x + 518
    x_30 = doc.left_x + 580
    x_60 = doc.left_x + 642
    x_90 = doc.left_x + 704
    x_ov = doc.right_x

    def _head(w: _ReportWriter) -> None:
        w.page.text(x_nr, w.y, "Nr.", size=7.5, bold=True)
        w.page.text(x_name, w.y, "Navn", size=7.5, bold=True)
        w.page.right(x_ib, w.y, "IB", size=7.5, bold=True)
        w.page.right(x_deb, w.y, "Debet", size=7.5, bold=True)
        w.page.right(x_cred, w.y, "Kredit", size=7.5, bold=True)
        w.page.right(x_ub, w.y, "Saldo", size=7.5, bold=True)
        w.page.right(x_nf, w.y, "Ikke forf.", size=7.5, bold=True)
        w.page.right(x_30, w.y, "1-30 d", size=7.5, bold=True)
        w.page.right(x_60, w.y, "31-60 d", size=7.5, bold=True)
        w.page.right(x_90, w.y, "61-90 d", size=7.5, bold=True)
        w.page.right(x_ov, w.y, "Over 90 d", size=7.5, bold=True)
        w.page.line(w.left_x, w.y - 4, w.right_x, width=0.6, grey=0.45)
        w.y -= 13

    _head(doc)
    doc.set_table_header(_head)

    if not report.parties:
        doc.note("Ingen åpne poster eller bevegelser for parter i valgt periode.")
    else:
        for party in report.parties:
            doc.ensure(13)
            doc.page.text(x_nr, doc.y, _fit(party.party_number, 7.5, 38), size=7.5)
            doc.page.text(x_name, doc.y, _fit(party.name, 7.5, x_ib - x_name - 60), size=7.5)
            doc.page.right(x_ib, doc.y, _kroner(party.opening_balance), size=7.5)
            doc.page.right(x_deb, doc.y, _kroner(party.period_debit), size=7.5)
            doc.page.right(x_cred, doc.y, _kroner(party.period_credit), size=7.5)
            doc.page.right(x_ub, doc.y, _kroner(party.closing_balance), size=7.5, bold=True)
            doc.page.right(x_nf, doc.y, _kroner(party.aging.ikke_forfalt), size=7.5)
            doc.page.right(x_30, doc.y, _kroner(party.aging.dager_1_30), size=7.5)
            doc.page.right(x_60, doc.y, _kroner(party.aging.dager_31_60), size=7.5)
            doc.page.right(x_90, doc.y, _kroner(party.aging.dager_61_90), size=7.5)
            doc.page.right(x_ov, doc.y, _kroner(party.aging.over_90), size=7.5)
            doc.y -= 11.5

        doc.set_table_header(None)
        doc.ensure(46)
        doc.page.line(doc.left_x, doc.y + 4, doc.right_x, width=0.7, grey=0.35)
        doc.y -= 8
        doc.page.text(x_name, doc.y, "Sum reskontro", size=8, bold=True)
        doc.page.right(x_ib, doc.y, _kroner(report.totals.opening_balance), size=8, bold=True)
        doc.page.right(x_deb, doc.y, _kroner(report.totals.period_debit), size=8, bold=True)
        doc.page.right(x_cred, doc.y, _kroner(report.totals.period_credit), size=8, bold=True)
        doc.page.right(x_ub, doc.y, _kroner(report.totals.closing_balance), size=8, bold=True)
        doc.page.right(x_nf, doc.y, _kroner(report.totals.aging.ikke_forfalt), size=8, bold=True)
        doc.page.right(x_30, doc.y, _kroner(report.totals.aging.dager_1_30), size=8, bold=True)
        doc.page.right(x_60, doc.y, _kroner(report.totals.aging.dager_31_60), size=8, bold=True)
        doc.page.right(x_90, doc.y, _kroner(report.totals.aging.dager_61_90), size=8, bold=True)
        doc.page.right(x_ov, doc.y, _kroner(report.totals.aging.over_90), size=8, bold=True)
        doc.y -= 15

    doc.set_table_header(None)
    accounts_str = ", ".join(report.control_accounts) or "-"
    status_str = (
        "Avstemt (differanse 0,00)"
        if report.reconciles
        else f"Ufordelt på samlekonto: {_kroner(report.unallocated_balance)} kr"
    )
    doc.note(
        f"Avstemming mot hovedbok ({accounts_str}): "
        f"Saldo hovedbok {_kroner(report.control_account_balance)} kr   |   "
        f"Sum parter {_kroner(report.totals.closing_balance)} kr   |   {status_str}",
        size=8,
    )

    # Open items detail section
    if any(p.open_items for p in report.parties):
        doc.section("Åpne poster per part", space_before=10)
        ox_party = doc.left_x
        ox_ref = doc.left_x + 190
        ox_date = doc.left_x + 295
        ox_due = doc.left_x + 365
        ox_days = doc.left_x + 435
        ox_desc = doc.left_x + 460
        ox_amt = doc.right_x

        def _open_head(w: _ReportWriter) -> None:
            w.page.text(ox_party, w.y, "Part", size=7.5, bold=True)
            w.page.text(ox_ref, w.y, "Referanse", size=7.5, bold=True)
            w.page.text(ox_date, w.y, "Dato", size=7.5, bold=True)
            w.page.text(ox_due, w.y, "Forfall", size=7.5, bold=True)
            w.page.right(ox_days, w.y, "Dager", size=7.5, bold=True)
            w.page.text(ox_desc, w.y, "Beskrivelse", size=7.5, bold=True)
            w.page.right(ox_amt, w.y, "Åpent beløp", size=7.5, bold=True)
            w.page.line(w.left_x, w.y - 4, w.right_x, width=0.5, grey=0.55)
            w.y -= 13

        _open_head(doc)
        doc.set_table_header(_open_head)
        for party in report.parties:
            for item in party.open_items:
                doc.ensure(12)
                doc.page.text(
                    ox_party,
                    doc.y,
                    _fit(f"{party.party_number} {party.name}", 7.5, 182),
                    size=7.5,
                )
                doc.page.text(ox_ref, doc.y, _fit(item.reference, 7.5, 98), size=7.5)
                doc.page.text(ox_date, doc.y, _fmt_date(item.document_date), size=7.5)
                doc.page.text(ox_due, doc.y, _fmt_date(item.due_date), size=7.5)
                doc.page.right(ox_days, doc.y, str(item.days_overdue), size=7.5)
                doc.page.text(
                    ox_desc, doc.y, _fit(item.description, 7.5, ox_amt - ox_desc - 72), size=7.5
                )
                doc.page.right(ox_amt, doc.y, _kroner(item.amount), size=7.5)
                doc.y -= 11

    return doc.finalize()


# --- 5. MVA-spesifikasjon (VAT Report) --------------------------------------------


def render_vat_report_pdf(
    company: Company,
    report: VatReport,
    *,
    generated_on: date | None = None,
) -> bytes:
    """Render MVA-spesifikasjon (summary by SAF-T VAT code + voucher lines) as A4 landscape PDF."""
    period_label = f"Periode {_fmt_date(report.start_date)} - {_fmt_date(report.end_date)}"
    doc = _ReportWriter(
        company=company,
        title="MVA-spesifikasjon",
        period_label=period_label,
        landscape=True,
        generated_on=generated_on,
    )

    doc.section("Sammendrag per SAF-T mva-kode", space_before=4)
    sx_code = doc.left_x
    sx_desc = doc.left_x + 58
    sx_side = doc.left_x + 340
    sx_rate = doc.left_x + 475
    sx_base = doc.left_x + 590
    sx_vat = doc.left_x + 700
    sx_cnt = doc.right_x

    def _sum_head(w: _ReportWriter) -> None:
        w.page.text(sx_code, w.y, "Kode", size=8, bold=True)
        w.page.text(sx_desc, w.y, "Beskrivelse", size=8, bold=True)
        w.page.text(sx_side, w.y, "Retning", size=8, bold=True)
        w.page.right(sx_rate, w.y, "Sats", size=8, bold=True)
        w.page.right(sx_base, w.y, "Grunnlag", size=8, bold=True)
        w.page.right(sx_vat, w.y, "Mva-beløp", size=8, bold=True)
        w.page.right(sx_cnt, w.y, "Linjer", size=8, bold=True)
        w.page.line(w.left_x, w.y - 4, w.right_x, width=0.55, grey=0.45)
        w.y -= 13

    _sum_head(doc)
    doc.set_table_header(_sum_head)

    if not report.summary:
        doc.note("Ingen mva-kodede posteringer i valgt periode.")
    else:
        for item in report.summary:
            doc.ensure(13)
            label = item.description
            if item.vat_specification:
                label = f"{label} ({item.vat_specification})"
            doc.page.text(
                sx_code,
                doc.y,
                _fit(item.standard_tax_code, 8, sx_desc - sx_code - 4, bold=True),
                size=8,
                bold=True,
            )
            doc.page.text(sx_desc, doc.y, _fit(label, 8, sx_side - sx_desc - 8), size=8)
            doc.page.text(
                sx_side,
                doc.y,
                _fit(_VAT_SIDE_SHORT.get(item.side, item.side), 8, sx_rate - sx_side - 36),
                size=8,
            )
            doc.page.right(sx_rate, doc.y, _fmt_rate(item.rate), size=8)
            doc.page.right(
                sx_base, doc.y, _kroner(item.basis) if item.basis is not None else "-", size=8
            )
            doc.page.right(sx_vat, doc.y, _kroner(item.vat_amount), size=8)
            doc.page.right(sx_cnt, doc.y, str(item.line_count), size=8)
            doc.y -= 12

        doc.set_table_header(None)
        doc.ensure(46)
        doc.page.line(doc.left_x, doc.y + 4, doc.right_x, width=0.7, grey=0.35)
        doc.y -= 8
        doc.page.text(sx_desc, doc.y, "Sum utgående mva", size=8.5, bold=True)
        doc.page.right(sx_vat, doc.y, _kroner(report.total_output_vat), size=8.5, bold=True)
        doc.y -= 12
        doc.page.text(sx_desc, doc.y, "Sum inngående mva (fradrag)", size=8.5, bold=True)
        doc.page.right(sx_vat, doc.y, _kroner(-report.total_input_vat), size=8.5, bold=True)
        doc.y -= 12
        net_label = (
            "Netto mva å betale" if report.net_vat >= Decimal("0.00") else "Netto mva til gode"
        )
        doc.page.text(sx_desc, doc.y, net_label, size=9, bold=True)
        doc.page.right(sx_vat, doc.y, _kroner(report.net_vat), size=9, bold=True)
        doc.y -= 14

    if report.lines:
        doc.section("Underliggende bilagslinjer", space_before=8)
        lx_date = doc.left_x
        lx_vno = doc.left_x + 56
        lx_acc = doc.left_x + 122
        lx_desc = doc.left_x + 166
        lx_party = doc.left_x + 362
        lx_code = doc.left_x + 474
        lx_rate = doc.left_x + 530
        lx_base = doc.left_x + 615
        lx_out = doc.left_x + 694
        lx_in = doc.right_x

        def _det_head(w: _ReportWriter) -> None:
            w.page.text(lx_date, w.y, "Postert", size=7.5, bold=True)
            w.page.text(lx_vno, w.y, "Bilag", size=7.5, bold=True)
            w.page.text(lx_acc, w.y, "Konto", size=7.5, bold=True)
            w.page.text(lx_desc, w.y, "Beskrivelse", size=7.5, bold=True)
            w.page.text(lx_party, w.y, "Motpart", size=7.5, bold=True)
            w.page.text(lx_code, w.y, "Kode", size=7.5, bold=True)
            w.page.right(lx_rate, w.y, "Sats", size=7.5, bold=True)
            w.page.right(lx_base, w.y, "Grunnlag", size=7.5, bold=True)
            w.page.right(lx_out, w.y, "Utg. mva", size=7.5, bold=True)
            w.page.right(lx_in, w.y, "Inng. mva", size=7.5, bold=True)
            w.page.line(w.left_x, w.y - 4, w.right_x, width=0.5, grey=0.5)
            w.y -= 13

        _det_head(doc)
        doc.set_table_header(_det_head)
        for ln in report.lines:
            doc.ensure(12)
            doc.page.text(lx_date, doc.y, _fmt_date(ln.gl_posting_date), size=7.5)
            doc.page.text(lx_vno, doc.y, _fit(ln.voucher_no, 7.5, lx_acc - lx_vno - 6), size=7.5)
            doc.page.text(
                lx_acc, doc.y, _fit(ln.account_number, 7.5, lx_desc - lx_acc - 4), size=7.5
            )
            doc.page.text(
                lx_desc, doc.y, _fit(ln.description, 7.5, lx_party - lx_desc - 6), size=7.5
            )
            if ln.party_name:
                doc.page.text(
                    lx_party, doc.y, _fit(ln.party_name, 7.5, lx_code - lx_party - 6), size=7.5
                )
            doc.page.text(
                lx_code, doc.y, _fit(ln.standard_tax_code, 7.5, lx_rate - lx_code - 30), size=7.5
            )
            doc.page.right(lx_rate, doc.y, _fmt_rate(ln.rate), size=7.5)
            doc.page.right(lx_base, doc.y, _kroner(ln.basis), size=7.5)
            if ln.output_vat != Decimal("0.00"):
                doc.page.right(lx_out, doc.y, _kroner(ln.output_vat), size=7.5)
            if ln.input_vat != Decimal("0.00"):
                doc.page.right(lx_in, doc.y, _kroner(ln.input_vat), size=7.5)
            doc.y -= 11

    return doc.finalize()
