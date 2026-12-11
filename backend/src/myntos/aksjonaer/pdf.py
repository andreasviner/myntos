"""Printable A4 Aksjeeierbok PDF (aksjeloven § 4-5).

Built directly on :mod:`myntos.domain.faktura.pdf`'s zero-dependency PDF 1.4
assembler (WinAnsi encoding for Norwegian letters, exact xref offsets).

Privacy rule: 11-digit fødselsnummer is always masked as ``DDMMYY *****`` so
the printed shareholder book satisfies aksjeloven § 4-5 / § 4-6 without
exposing personal suffixes.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from myntos.aksjonaer.codes import mask_national_id
from myntos.aksjonaer.compute import ComputedYear
from myntos.domain.faktura.pdf import (
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    _build_pdf,
    _Page,
    truncate,
    wrap,
)
from myntos.domain.ledger.models import Company

CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
RIGHT_X = PAGE_WIDTH - MARGIN

_EVENT_LABELS: dict[str, str] = {
    "stiftelse": "Stiftelse",
    "nyemisjon": "Nyemisjon",
    "overdragelse": "Overdragelse",
    "utbytte": "Utbytte",
    "splitt": "Aksjesplitt",
    "spleis": "Aksjespleis",
    "fondsemisjon": "Fondsemisjon",
    "kapitalforhoyelse_palydende": "Kapitalforhøyelse (økt pålydende)",
    "kapitalnedsettelse": "Kapitalnedsettelse",
    "likvidasjon": "Likvidasjon / sletting",
    "fusjon_tilgang": "Skattefri fusjon (tilgang)",
    "fisjon_tilgang": "Skattefri fisjon (tilgang)",
    "fusjon_avgang": "Skattefri fusjon (avgang)",
    "fisjon_avgang": "Skattefri fisjon (avgang)",
    "utfisjonering_palydende": "Utfisjonering (redusert pålydende)",
    "klasseendring": "Aksjeklasseendring",
    "tilbakebetaling_kapital": "Tilbakebetaling av innbetalt kapital",
}


def _fmt_orgnr(orgnr: str) -> str:
    digits = "".join(ch for ch in orgnr if ch.isdigit())
    if len(digits) == 9:
        return f"{digits[:3]} {digits[3:6]} {digits[6:]}"
    return orgnr


def _fmt_nok(amount: Decimal) -> str:
    q = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign = "-" if q < 0 else ""
    whole, frac = f"{abs(q):.2f}".split(".")
    grouped = f"{int(whole):,}".replace(",", " ")
    return f"{sign}{grouped},{frac}"


def _fmt_int(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def _fmt_par(value: Decimal) -> str:
    q = value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    text = format(q, "f").rstrip("0").rstrip(".")
    if "." not in text:
        return f"{text},00"
    whole, frac = text.split(".")
    if len(frac) == 1:
        frac += "0"
    return f"{whole},{frac}"


def _holder_id_display(holder: object) -> str:
    kind = getattr(holder, "kind", "")
    fnr = getattr(holder, "national_id", None)
    orgnr = getattr(holder, "orgnr", None)
    fid = getattr(holder, "foreign_id", None)
    country = getattr(holder, "country_code", "NO") or "NO"
    if kind == "person":
        return mask_national_id(fnr) or "-"
    if kind == "selskap":
        return _fmt_orgnr(orgnr) if orgnr else "-"
    return fid or f"Utland ({country})"


class _PdfBuilder:
    def __init__(self, title: str, subtitle: str) -> None:
        self._title = title
        self._subtitle = subtitle
        self.pages: list[_Page] = []
        self.y = 0.0
        self._new_page(first=True)

    @property
    def page(self) -> _Page:
        return self.pages[-1]

    def _new_page(self, *, first: bool = False) -> None:
        p = _Page()
        self.pages.append(p)
        top = PAGE_HEIGHT - MARGIN
        if first:
            p.text(MARGIN, top, self._title, size=15, bold=True)
            p.text(MARGIN, top - 18, self._subtitle, size=9.5)
            p.line(MARGIN, top - 28, RIGHT_X, width=0.8, grey=0.35)
            self.y = top - 46
        else:
            p.text(MARGIN, top, self._title, size=9, bold=True)
            p.right(RIGHT_X, top, self._subtitle, size=8.5)
            p.line(MARGIN, top - 8, RIGHT_X, width=0.5, grey=0.7)
            self.y = top - 26

    def ensure(self, height: float) -> None:
        if self.y - height < MARGIN + 26:
            self._new_page()

    def heading(self, text: str, *, space_before: float = 10) -> None:
        self.y -= space_before
        self.ensure(24)
        self.page.text(MARGIN, self.y, text, size=11, bold=True)
        self.page.line(MARGIN, self.y - 4, RIGHT_X, width=0.5, grey=0.65)
        self.y -= 18

    def paragraph(self, text: str, *, size: float = 8.5, leading: float = 12) -> None:
        for line in wrap(text, size, CONTENT_WIDTH):
            self.ensure(leading)
            self.page.text(MARGIN, self.y, line, size=size)
            self.y -= leading


def render_aksjeeierbok_pdf(
    company: Company,
    computed: ComputedYear,
    *,
    generated_on: date | None = None,
) -> bytes:
    """Render a statutory A4 Aksjeeierbok PDF for ``computed.year`` (zero raw FNR)."""
    today = generated_on or date.today()
    subtitle = (
        f"{company.name}  |  Org.nr. {_fmt_orgnr(company.orgnr)}  |  Inntektsår {computed.year}"
    )
    doc = _PdfBuilder("AKSJEEIERBOK (aksjeloven § 4-5)", subtitle)

    # Company summary block
    doc.heading("Selskapsopplysninger og aksjekapital", space_before=0)
    summary_rows = [
        ("Selskap", f"{company.name} ({company.organisation_form or 'AS'})"),
        ("Organisasjonsnummer", _fmt_orgnr(company.orgnr)),
        (
            "Aksjekapital 01.01." + str(computed.year),
            f"kr {_fmt_nok(computed.company_opening_capital)}",
        ),
        (
            "Aksjekapital 31.12." + str(computed.year),
            f"kr {_fmt_nok(computed.company_closing_capital)}",
        ),
        (
            "Konto 2000 i hovedbok (31.12)",
            f"kr {_fmt_nok(computed.ledger_share_capital)}"
            if computed.ledger_share_capital is not None
            else "Ingen føringer på konto 2000 ennå",
        ),
    ]
    for label, value in summary_rows:
        doc.ensure(14)
        doc.page.text(MARGIN, doc.y, label, size=9, bold=True)
        doc.page.text(MARGIN + 185, doc.y, truncate(value, 9, CONTENT_WIDTH - 185), size=9)
        doc.y -= 13.5

    # Per share class table
    for csc in computed.classes:
        sc = csc.share_class
        doc.heading(f"Aksjeklasse {sc.code}: {sc.name}")
        meta = (
            f"Aksjer 01.01 -> 31.12: {_fmt_int(csc.opening.shares)} -> "
            f"{_fmt_int(csc.closing.shares)}"
            f"  |  Pålydende 31.12: kr {_fmt_par(csc.closing.par_value)}"
            f"  |  Aksjekapital: kr {_fmt_nok(csc.closing.share_capital)}"
        )
        doc.paragraph(meta, size=8.5, leading=12)
        meta2 = (
            f"Skattemessig innbetalt aksjekapital: kr {_fmt_nok(csc.closing.paid_in_capital)}"
            f"  |  Innbetalt overkurs: kr {_fmt_nok(csc.closing.paid_in_premium)}"
        )
        if sc.isin:
            meta2 += f"  |  ISIN: {sc.isin}"
        doc.paragraph(meta2, size=8.5, leading=13)
        doc.y -= 4

        # Table headers
        doc.ensure(22)
        col_name = MARGIN
        col_id = MARGIN + 175
        col_open = RIGHT_X - 180
        col_close = RIGHT_X - 125
        col_pct = RIGHT_X - 70
        col_div = RIGHT_X
        doc.page.text(col_name, doc.y, "Aksjonær", size=8.5, bold=True)
        doc.page.text(col_id, doc.y, "ID (maskert)", size=8.5, bold=True)
        doc.page.right(col_open, doc.y, "01.01", size=8.5, bold=True)
        doc.page.right(col_close, doc.y, "31.12", size=8.5, bold=True)
        doc.page.right(col_pct, doc.y, "Andel", size=8.5, bold=True)
        doc.page.right(col_div, doc.y, "Utbytte (kr)", size=8.5, bold=True)
        doc.page.line(MARGIN, doc.y - 3, RIGHT_X, width=0.5, grey=0.5)
        doc.y -= 14

        for hs in csc.shareholders:
            doc.ensure(15)
            h = hs.shareholder
            display_name = f"{h.name} (egne)" if h.is_own_shares else h.name
            doc.page.text(col_name, doc.y, truncate(display_name, 8.5, 170), size=8.5)
            doc.page.text(col_id, doc.y, truncate(_holder_id_display(h), 8.5, 95), size=8.5)
            doc.page.right(col_open, doc.y, _fmt_int(hs.opening_shares), size=8.5)
            doc.page.right(col_close, doc.y, _fmt_int(hs.closing_shares), size=8.5)
            doc.page.right(col_pct, doc.y, f"{_fmt_nok(hs.ownership_percent)} %", size=8.5)
            doc.page.right(col_div, doc.y, _fmt_nok(hs.dividends_total), size=8.5)
            doc.y -= 13

        doc.ensure(18)
        doc.page.line(MARGIN, doc.y + 4, RIGHT_X, width=0.6, grey=0.35)
        doc.y -= 8
        total_div = sum((hs.dividends_total for hs in csc.shareholders), Decimal("0.00"))
        doc.page.text(col_name, doc.y, f"Sum aksjeklasse {sc.code}", size=8.5, bold=True)
        doc.page.right(col_open, doc.y, _fmt_int(csc.opening.shares), size=8.5, bold=True)
        doc.page.right(col_close, doc.y, _fmt_int(csc.closing.shares), size=8.5, bold=True)
        doc.page.right(
            col_pct, doc.y, "100,00 %" if csc.closing.shares > 0 else "0,00 %", size=8.5, bold=True
        )
        doc.page.right(col_div, doc.y, _fmt_nok(total_div), size=8.5, bold=True)
        doc.y -= 14

        if csc.year_events:
            doc.ensure(24)
            doc.page.text(
                MARGIN, doc.y, f"Registrerte hendelser i {computed.year}", size=9, bold=True
            )
            doc.y -= 13
            for ev, _, _ in csc.year_events:
                label = _EVENT_LABELS.get(ev.event_type, ev.event_type)
                sub_txt = f" ({ev.subtype})" if ev.subtype else ""
                parts = [f"{ev.event_date.strftime('%d.%m.%Y')}  {label}{sub_txt}"]
                if ev.total_shares is not None:
                    parts.append(f"{_fmt_int(ev.total_shares)} aksjer")
                if ev.total_amount is not None:
                    parts.append(f"kr {_fmt_nok(ev.total_amount)}")
                if ev.description:
                    parts.append(ev.description)
                doc.paragraph("  |  ".join(parts), size=8, leading=11)

    # Footer with page numbers and statutory note
    total_pages = len(doc.pages)
    footer_note = (
        f"Utskrift {today.strftime('%d.%m.%Y')} etter aksjeloven § 4-5. "
        "Fødselsnummer er maskert av personvernhensyn."
    )
    for idx, p in enumerate(doc.pages, start=1):
        p.line(MARGIN, MARGIN + 12, RIGHT_X, width=0.4, grey=0.7)
        p.text(MARGIN, MARGIN, footer_note, size=7.5)
        p.right(RIGHT_X, MARGIN, f"Side {idx} av {total_pages}", size=7.5)

    return _build_pdf(doc.pages)
