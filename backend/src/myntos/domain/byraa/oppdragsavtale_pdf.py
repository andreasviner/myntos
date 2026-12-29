"""Pure-Python A4 Norwegian Oppdragsavtale (GRFS-kompatibel) PDF generator.

Produces a clean, print-ready engagement letter compliant with Norwegian
**God regnskapsføringsskikk (GRFS)**, **regnskapsførerloven**, and
**hvitvaskingsloven**, using Myntos's built-in pure-Python PDF engine
(:mod:`myntos.domain.faktura.pdf`) with zero third-party PDF dependencies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from myntos.core.formatting import format_kroner as _fmt_kr
from myntos.core.formatting import format_orgnr as _fmt_orgnr
from myntos.domain.faktura.pdf import (
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    _build_pdf,
    _Page,
    truncate,
    wrap,
)

RIGHT_X = PAGE_WIDTH - MARGIN
CONTENT_WIDTH = RIGHT_X - MARGIN
BOTTOM_LIMIT = MARGIN + 44

_STATUS_LABELS: dict[str, str] = {
    "utkast": "Utkast",
    "sendt": "Sendt til signering",
    "signert": "Signert",
    "avsluttet": "Avsluttet",
}


@dataclass(frozen=True)
class EngagementLetterPdfData:
    """All fields rendered on a GRFS-compliant Norwegian Oppdragsavtale PDF."""

    letter_id: int
    firm_name: str
    firm_orgnr: str
    accountant_name: str
    client_name: str
    client_orgnr: str | None
    client_address: str | None
    client_signer_name: str
    scope_bookkeeping: bool
    scope_vat: bool
    scope_payroll: bool
    scope_year_end: bool
    scope_advisory: bool
    monthly_fee_nok: Decimal | None
    hourly_rate_nok: Decimal | None
    effective_from: date
    status: str
    signed_at: datetime | None
    notes: str
    generated_on: date


_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")


def _clean_line(value: str) -> str:
    return " ".join(_CONTROL_CHARS_RE.sub(" ", value).split())


def _fmt_date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


class _AgreementWriter:
    """Multi-page A4 flow writer for Norwegian GRFS engagement letters."""

    def __init__(self, header_title: str, header_sub: str) -> None:
        self.header_title = header_title
        self.header_sub = header_sub
        self.pages: list[_Page] = []
        self.y: float = PAGE_HEIGHT - MARGIN
        self._new_page(first=True)

    @property
    def page(self) -> _Page:
        return self.pages[-1]

    def _new_page(self, *, first: bool = False) -> None:
        page = _Page()
        self.pages.append(page)
        self.y = PAGE_HEIGHT - MARGIN
        if not first:
            page.text(MARGIN, self.y, self.header_title, size=9, bold=True)
            page.right(RIGHT_X, self.y, self.header_sub, size=8.5)
            self.y -= 8
            page.line(MARGIN, self.y, RIGHT_X, width=0.5, grey=0.75)
            self.y -= 18

    def ensure_space(self, needed: float) -> None:
        if self.y - needed < BOTTOM_LIMIT:
            self._new_page(first=False)

    def clause(self, heading: str, paragraphs: list[str]) -> None:
        wrapped_blocks = [wrap(par, 9.2, CONTENT_WIDTH) for par in paragraphs if par.strip()]
        first_lines = len(wrapped_blocks[0]) if wrapped_blocks else 0
        self.ensure_space(18 + min(first_lines, 3) * 12.5)

        self.page.text(MARGIN, self.y, truncate(heading, 10, CONTENT_WIDTH), size=10, bold=True)
        self.y -= 14

        for lines in wrapped_blocks:
            for line in lines:
                self.ensure_space(14)
                self.page.text(MARGIN, self.y, line, size=9.2)
                self.y -= 12.5
            self.y -= 4
        self.y -= 4


def render_oppdragsavtale_pdf(data: EngagementLetterPdfData) -> bytes:
    """Render an A4 Norwegian GRFS-compliant Oppdragsavtale as PDF bytes."""
    status_label = _STATUS_LABELS.get(data.status, _clean_line(data.status))
    firm_name = _clean_line(data.firm_name)
    client_name = _clean_line(data.client_name)
    accountant_name = _clean_line(data.accountant_name)
    client_signer_name = _clean_line(data.client_signer_name)
    client_address = _clean_line(data.client_address) if data.client_address else None

    writer = _AgreementWriter(
        header_title="OPPDRAGSAVTALE (GRFS)",
        header_sub=truncate(f"{firm_name} / {client_name}", 8.5, CONTENT_WIDTH - 140),
    )

    # Top title banner
    p = writer.page
    p.text(MARGIN, writer.y, "OPPDRAGSAVTALE", size=18, bold=True)
    p.right(RIGHT_X, writer.y + 3, f"Status: {status_label}", size=9.5, bold=True)
    writer.y -= 16
    p.text(
        MARGIN,
        writer.y,
        "Regnskapsoppdrag etter regnskapsførerloven og God regnskapsføringsskikk (GRFS)",
        size=9.2,
    )
    p.right(RIGHT_X, writer.y, f"Avtale nr. {data.letter_id}", size=8.5)
    writer.y -= 10
    p.line(MARGIN, writer.y, RIGHT_X, width=1.0, grey=0.25)
    writer.y -= 18

    # Parties two-column summary box
    col_mid = MARGIN + CONTENT_WIDTH / 2 + 6
    p.text(MARGIN, writer.y, "OPPDRAGSTAKER (REGNSKAPSFORETAK)", size=8.2, bold=True)
    p.text(col_mid, writer.y, "OPPDRAGSGIVER (KLIENT)", size=8.2, bold=True)
    writer.y -= 13
    p.text(MARGIN, writer.y, truncate(firm_name, 10, CONTENT_WIDTH / 2 - 12), size=10, bold=True)
    p.text(
        col_mid,
        writer.y,
        truncate(client_name, 10, CONTENT_WIDTH / 2 - 12),
        size=10,
        bold=True,
    )
    writer.y -= 13
    p.text(MARGIN, writer.y, f"Org.nr.: {_fmt_orgnr(data.firm_orgnr)}", size=9)
    client_id_line = (
        f"Org.nr.: {_fmt_orgnr(data.client_orgnr)}"
        if data.client_orgnr
        else "Privatperson (uten org.nr.)"
    )
    p.text(col_mid, writer.y, client_id_line, size=9)
    writer.y -= 12.5
    p.text(
        MARGIN,
        writer.y,
        truncate(f"Oppdragsansvarlig: {accountant_name}", 9, CONTENT_WIDTH / 2 - 12),
        size=9,
    )
    client_line = (
        f"Signatar: {client_signer_name}"
        if client_signer_name
        else (client_address or "Adresse registrert i Enhetsregisteret")
    )
    p.text(col_mid, writer.y, truncate(client_line, 9, CONTENT_WIDTH / 2 - 12), size=9)
    if client_address and client_signer_name:
        writer.y -= 12.5
        p.text(col_mid, writer.y, truncate(client_address, 8.8, CONTENT_WIDTH / 2 - 12), size=8.8)
    writer.y -= 10
    p.line(MARGIN, writer.y, RIGHT_X, width=0.5, grey=0.75)
    writer.y -= 16

    # Clause 1: Purpose & legal framework
    client_clause_id = (
        f"(org.nr. {_fmt_orgnr(data.client_orgnr)}, heretter kalt oppdragsgiver)"
        if data.client_orgnr
        else "(privatperson uten org.nr., heretter kalt oppdragsgiver)"
    )
    writer.clause(
        "1. Formål og rettslig grunnlag",
        [
            (
                f"Denne oppdragsavtalen regulerer regnskapsoppdraget mellom {firm_name} "
                f"(org.nr. {_fmt_orgnr(data.firm_orgnr)}, heretter kalt oppdragstaker) og "
                f"{client_name} {client_clause_id}. Oppdraget utføres i samsvar med "
                "regnskapsførerloven, bokføringsloven, regnskapsloven og God "
                "regnskapsføringsskikk (GRFS)."
            ),
            (
                f"Utpekt oppdragsansvarlig statsautorisert regnskapsfører hos oppdragstaker er "
                f"{accountant_name}. Oppdragsansvarlig har ansvaret for kvalitetskontroll "
                "og faglig oppfølging av oppdraget."
            ),
        ],
    )

    # Clause 2: Scope of services
    scope_items = [
        ("Løpende bokføring, bilagsbehandling og bankavstemming", data.scope_bookkeeping),
        ("Merverdiavgiftsoppgjør og innsending av mva-melding", data.scope_vat),
        ("Lønnskjøring, skattekort, feriepenger og a-melding (A02/A03/A07)", data.scope_payroll),
        (
            "Årsoppgjør (skattemelding, næringsspesifikasjon, RF-1086 og årsregnskap)",
            data.scope_year_end,
        ),
        ("Økonomisk rådgivning og løpende oppfølging", data.scope_advisory),
    ]
    scope_lines = [f"[{'X' if enabled else ' '}] {label}" for label, enabled in scope_items]
    writer.clause(
        "2. Oppdragets omfang og arbeidsfordeling",
        [
            "Oppdraget omfatter oppgavene som er avkrysset nedenfor:",
            *scope_lines,
            (
                "Oppdragsgiver har fortsatt det overordnede ansvaret for at virksomhetens "
                "regnskap og lovpålagte rapportering er fullstendig og riktig, herunder å "
                "levere komplette bilag, kontoutskrifter og nødvendige opplysninger innen "
                "avtalte frister. Regnskapet føres elektronisk i Myntos."
            ),
        ],
    )

    # Clause 3: Fees & billing
    fee_paragraphs: list[str] = []
    if data.monthly_fee_nok is not None:
        fee_paragraphs.append(
            f"Fast honorar: kr {_fmt_kr(data.monthly_fee_nok)} eks. mva. per måned for "
            "avtalt løpende oppdragsomfang."
        )
    if data.hourly_rate_nok is not None:
        fee_paragraphs.append(
            f"Timepris for tilleggsarbeid, rådgivning og ekstraordinære oppgaver: "
            f"kr {_fmt_kr(data.hourly_rate_nok)} eks. mva. per time."
        )
    if not fee_paragraphs:
        fee_paragraphs.append(
            "Honorar faktureres etter medgått tid og gjeldende prisliste hos oppdragstaker, "
            "med mindre særskilt fastpris avtales skriftlig."
        )
    fee_paragraphs.append(
        "Fakturering skjer etterskuddsvis med 14 dagers betalingsfrist. Ved vesentlige "
        "endringer i bilagsmengde eller oppdragsomfang kan begge parter kreve reforhandling."
    )
    writer.clause("3. Honorar og fakturering", fee_paragraphs)

    # Clause 4: AML / KYC, Altinn powers of attorney, confidentiality
    writer.clause(
        "4. Kundetiltak (hvitvaskingsloven), fullmakter og taushetsplikt",
        [
            (
                "Oppdragstaker er rapporteringspliktig etter hvitvaskingsloven og plikter å "
                "gjennomføre kundetiltak (identitetskontroll, kartlegging av reelle "
                "rettighetshavere, PEP- og sanksjonskontroll samt løpende risikovurdering). "
                "Oppdragsgiver forplikter seg til å gi nødvendig dokumentasjon uten "
                "ugrunnet opphold."
            ),
            (
                "Oppdragsgiver gir oppdragstaker nødvendige roller og delegasjoner i Altinn "
                "for å kunne hente skattekort, sende mva-melding, a-melding, "
                "aksjonærregisteroppgave, skattemelding og årsregnskap på vegne av selskapet."
            ),
            (
                "Oppdragstaker og alle medarbeidere har lovbestemt taushetsplikt etter "
                "regnskapsførerloven § 10-1 om alt de får kjennskap til under utførelsen "
                "av oppdraget."
            ),
        ],
    )

    # Clause 5: Duration and termination
    writer.clause(
        "5. Ikrafttredelse, varighet og oppsigelse",
        [
            (
                f"Oppdragsavtalen gjelder fra {_fmt_date(data.effective_from)} og løper til den "
                "sies opp skriftlig av en av partene. Gjensidig oppsigelsestid er tre (3) måneder "
                "regnet fra utløpet av den måneden oppsigelsen blir mottatt."
            ),
            (
                "Ved opphør av oppdraget skal oppdragstaker utlevere oppdragsgivers "
                "regnskapsmateriale og SAF-T-eksport uten ugrunnet opphold i samsvar med "
                "GRFS og bokføringsloven."
            ),
        ],
    )

    # Optional Clause 6: Notes
    note_paragraphs = [_clean_line(par) for par in re.split(r"\r\n|\r|\n", data.notes)]
    note_paragraphs = [par for par in note_paragraphs if par]
    if note_paragraphs:
        writer.clause("6. Særlige vilkår og merknader", note_paragraphs)

    # Signature block
    writer.ensure_space(105)
    writer.y -= 6
    p = writer.page
    p.text(MARGIN, writer.y, "Signering", size=10, bold=True)
    writer.y -= 14
    if data.signed_at is not None:
        signed_str = data.signed_at.strftime("%d.%m.%Y kl. %H:%M UTC")
        p.text(MARGIN, writer.y, f"Registrert som signert: {signed_str}", size=9.2, bold=True)
        writer.y -= 16

    left_end = MARGIN + CONTENT_WIDTH / 2 - 18
    right_start = col_mid
    p.line(MARGIN, writer.y - 24, left_end, width=0.6, grey=0.35)
    p.line(right_start, writer.y - 24, RIGHT_X, width=0.6, grey=0.35)
    p.text(
        MARGIN,
        writer.y - 36,
        f"For {truncate(firm_name, 8.8, CONTENT_WIDTH / 2 - 20)}",
        size=8.8,
        bold=True,
    )
    p.text(
        right_start,
        writer.y - 36,
        f"For {truncate(client_name, 8.8, CONTENT_WIDTH / 2 - 20)}",
        size=8.8,
        bold=True,
    )
    p.text(MARGIN, writer.y - 48, truncate(accountant_name, 8.5, CONTENT_WIDTH / 2 - 20), size=8.5)
    signer_caption = client_signer_name or "Daglig leder / styreleder"
    p.text(
        right_start, writer.y - 48, truncate(signer_caption, 8.5, CONTENT_WIDTH / 2 - 20), size=8.5
    )
    p.text(MARGIN, writer.y - 60, "Sted / dato", size=8)
    p.text(right_start, writer.y - 60, "Sted / dato", size=8)

    # Footers on every page
    total_pages = len(writer.pages)
    gen_label = f"Generert i Myntos {_fmt_date(data.generated_on)}"
    for idx, page in enumerate(writer.pages, start=1):
        footer_y = MARGIN - 16
        page.line(MARGIN, footer_y + 11, RIGHT_X, width=0.4, grey=0.8)
        page.text(MARGIN, footer_y, gen_label, size=7.8)
        page.right(RIGHT_X, footer_y, f"Side {idx} av {total_pages}", size=7.8)

    return _build_pdf(writer.pages)
