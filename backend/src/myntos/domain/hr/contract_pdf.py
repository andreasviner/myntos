"""Pure-Python Norwegian employment contract (arbeidsavtale) A4 PDF generator.

Complies with **arbeidsmiljøloven § 14-6** as amended effective **1 July 2024**
(utvidede krav til skriftlig arbeidsavtale), covering every statutory clause:

1. Parties' identity (employer org.nr. and address, employee name and address)
2. Workplace (arbeidsplassen)
3. Job title, contract type, and description of duties
4. Commencement date and expected duration (when fixed-term)
5. Probationary period (prøvetid, § 15-6, max 6 months / half duration on short fixed-term)
6. Holiday and holiday pay (ferieloven, feriepengesats)
7. Notice periods and termination procedure (aml. kap. 15)
8. Salary, hourly rate, allowances, and payday/payment method
9. Working hours, daily/weekly hours, rest breaks, and overtime rules (aml. §§ 10-6, 10-9)
10. Right to training and competence development (aml. § 14-6 (1) l, new July 2024)
11. Pension (OTP), insurance, and social security benefits paid by employer (§ 14-6 (1) n)
12. Collective bargaining agreements (tariffavtale, § 14-6 (1) m)
13. Signature block for employer and employee

**GDPR hard rule:** NEVER prints employee fødselsnummer (or D-nummer).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from myntos.core.formatting import format_decimal as _fmt_dec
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
BOTTOM_LIMIT = MARGIN + 40

_CONTRACT_TYPE_LABELS: dict[str, str] = {
    "fast": "Fast ansettelse",
    "midlertidig": "Midlertidig ansettelse",
    "ekstrahjelp": "Ekstrahjelp / deltidsstilling",
    "tilkalling": "Tilkallingsavtale (ved behov)",
    "styreverv": "Avtale om styreverv",
}

_STATUS_LABELS: dict[str, str] = {
    "utkast": "Utkast",
    "sendt": "Sendt til signering",
    "signert": "Signert",
    "avsluttet": "Avsluttet",
}


@dataclass(frozen=True)
class ContractPdfData:
    """All fields rendered on an aml. § 14-6 employment contract PDF. Holds no fnr."""

    contract_id: int
    company_name: str
    company_orgnr: str | None
    company_address: str | None
    employee_name: str
    employee_address: str | None
    employee_email: str | None
    contract_type: str
    title: str
    department_name: str | None
    manager_name: str | None
    workplace: str
    start_date: date
    end_date: date | None
    weekly_hours: Decimal
    monthly_salary: Decimal | None
    hourly_rate: Decimal | None
    probation_months: int
    notice_months: int
    tariff_agreement: str | None
    feriepenger_rate: Decimal
    otp_rate: Decimal
    otp_provider_name: str | None
    otp_provider_orgnr: str | None
    default_payday_day: int
    status: str
    signed_at: datetime | None
    generated_on: date


def _fmt_date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def _fmt_pct(rate: Decimal) -> str:
    pct = (rate * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{pct}".replace(".", ",") + " %"


class _ContractWriter:
    """Simple multi-page A4 flow writer built on Myntos's pure-Python PDF engine."""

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
        p = _Page()
        self.pages.append(p)
        self.y = PAGE_HEIGHT - MARGIN
        if not first:
            p.text(MARGIN, self.y, self.header_title, size=9, bold=True)
            p.right(RIGHT_X, self.y, self.header_sub, size=8.5)
            self.y -= 8
            p.line(MARGIN, self.y, RIGHT_X, width=0.5, grey=0.75)
            self.y -= 18

    def ensure_space(self, needed: float) -> None:
        if self.y - needed < BOTTOM_LIMIT:
            self._new_page(first=False)

    def clause(self, heading: str, paragraphs: list[str]) -> None:
        wrapped_blocks = [wrap(par, 9.2, CONTENT_WIDTH) for par in paragraphs if par.strip()]
        # Keep heading together with at least the first 3 lines of body text.
        first_block_lines = len(wrapped_blocks[0]) if wrapped_blocks else 0
        min_needed = 16 + min(first_block_lines, 3) * 12.5
        self.ensure_space(min_needed)

        self.page.text(MARGIN, self.y, truncate(heading, 10, CONTENT_WIDTH), size=10, bold=True)
        self.y -= 14

        for lines in wrapped_blocks:
            for line in lines:
                self.ensure_space(13)
                self.page.text(MARGIN, self.y, line, size=9.2)
                self.y -= 12.5
            self.y -= 4
        self.y -= 5

    def finish(self, footer_left: str) -> bytes:
        total = len(self.pages)
        footer_y = MARGIN + 16
        for idx, p in enumerate(self.pages, start=1):
            p.line(MARGIN, footer_y + 11, RIGHT_X, width=0.4, grey=0.8)
            p.text(MARGIN, footer_y, footer_left, size=7.5)
            p.right(RIGHT_X, footer_y, f"Side {idx} av {total}", size=7.5)
        return _build_pdf(self.pages)


def render_contract_pdf(data: ContractPdfData) -> bytes:
    """Render a multi-page A4 Norwegian employment contract PDF (aml. § 14-6)."""
    type_label = _CONTRACT_TYPE_LABELS.get(data.contract_type, data.contract_type)
    status_label = _STATUS_LABELS.get(data.status, data.status)
    writer = _ContractWriter(
        header_title=f"ARBEIDSAVTALE - {truncate(data.employee_name, 9, 260)}",
        header_sub=f"Avtalenr. {data.contract_id} | {status_label}",
    )

    p = writer.page
    p.text(MARGIN, writer.y, "ARBEIDSAVTALE", size=17, bold=True)
    p.right(RIGHT_X, writer.y + 2, f"Avtalenr. {data.contract_id}", size=10, bold=True)
    writer.y -= 16
    p.text(
        MARGIN,
        writer.y,
        "Skriftlig arbeidsavtale iht. arbeidsmiljøloven § 14-6 (gjeldende fra 1. juli 2024)",
        size=8.5,
    )
    p.right(RIGHT_X, writer.y, f"Status: {status_label}", size=8.5)
    writer.y -= 10
    p.line(MARGIN, writer.y, RIGHT_X, width=0.8, grey=0.5)
    writer.y -= 16

    # 1. Partene (two-column block, strictly without fnr)
    p.text(MARGIN, writer.y, "1. PARTENE", size=10, bold=True)
    writer.y -= 14
    col_right = MARGIN + 260
    p.text(MARGIN, writer.y, "ARBEIDSGIVER", size=8, bold=True)
    p.text(col_right, writer.y, "ARBEIDSTAKER", size=8, bold=True)
    writer.y -= 12.5
    p.text(MARGIN, writer.y, truncate(data.company_name, 9.5, 240), size=9.5, bold=True)
    p.text(col_right, writer.y, truncate(data.employee_name, 9.5, 240), size=9.5, bold=True)
    writer.y -= 12.5
    if data.company_orgnr:
        p.text(MARGIN, writer.y, f"Org.nr. {_fmt_orgnr(data.company_orgnr)}", size=8.8)
    if data.employee_email:
        p.text(col_right, writer.y, truncate(f"E-post: {data.employee_email}", 8.8, 240), size=8.8)
    if data.company_orgnr or data.employee_email:
        writer.y -= 12.5
    if data.company_address or data.employee_address:
        if data.company_address:
            p.text(MARGIN, writer.y, truncate(data.company_address, 8.8, 240), size=8.8)
        if data.employee_address:
            p.text(col_right, writer.y, truncate(data.employee_address, 8.8, 240), size=8.8)
        writer.y -= 12.5
    writer.y -= 6
    p.line(MARGIN, writer.y, RIGHT_X, width=0.5, grey=0.75)
    writer.y -= 16

    # 2. Arbeidssted og stilling
    dept_part = f" Avdeling: {data.department_name}." if data.department_name else ""
    mgr_part = f" Nærmeste leder: {data.manager_name}." if data.manager_name else ""
    writer.clause(
        "2. ARBEIDSPLASS, STILLING OG ARBEIDSOPPGAVER (aml. § 14-6 første ledd b og c)",
        [
            f"Arbeidstaker ansettes i stillingen som {data.title} ({type_label})."
            f"{dept_part}{mgr_part}",
            f"Arbeidssted er {data.workplace}. Eventuell avtale om hjemmekontor eller varierende "
            "arbeidssted fastsettes særskilt i henhold til gjeldende forskrift og virksomhetens "
            "retningslinjer. Arbeidsgiver kan foreta rimelige endringer i arbeidsoppgaver innenfor "
            "rammen av arbeidsforholdet.",
        ],
    )

    # 3. Tiltredelse og varighet
    duration_lines = [
        f"Arbeidsforholdet starter {_fmt_date(data.start_date)} ({type_label}).",
    ]
    if data.end_date is not None:
        duration_lines.append(
            f"Forventet varighet: arbeidsforholdet opphører uten forutgående oppsigelse den "
            f"{_fmt_date(data.end_date)} (jf. arbeidsmiljøloven § 14-9). Dersom grunnlaget for "
            "midlertidig ansettelse krever nærmere presisering, dokumenteres dette skriftlig "
            "som vedlegg til denne avtalen."
        )
    else:
        duration_lines.append("Arbeidsforholdet er løpende uten fastsatt sluttdato.")
    writer.clause(
        "3. TILTREDELSESTIDSPUNKT OG VARIGHET (aml. § 14-6 første ledd d og e)",
        duration_lines,
    )

    # 4. Prøvetid
    if data.probation_months > 0:
        prob_text = (
            f"Det gjelder en prøvetid på {data.probation_months} måneder fra tiltredelse "
            "(arbeidsmiljøloven § 15-6). Ved midlertidig ansettelse kan prøvetiden ikke overstige "
            "halvparten av ansettelsesforholdets varighet og uansett ikke mer enn 6 måneder. "
            "I prøvetiden gjelder en gjensidig oppsigelsesfrist på 14 dager regnet fra dato til "
            "dato. Dersom arbeidstaker har vært fraværende fra arbeidet i prøvetiden, kan "
            "arbeidsgiver forlenge prøvetiden tilsvarende fraværets lengde (aml. § 15-6)."
        )
    else:
        prob_text = "Det er ikke avtalt prøvetid for dette arbeidsforholdet."
    writer.clause("4. PRØVETID (aml. § 14-6 første ledd f og § 15-6)", [prob_text])

    # 5. Lønn og utbetaling
    salary_parts: list[str] = []
    if data.monthly_salary is not None:
        salary_parts.append(
            f"Avtalt fast månedslønn ved tiltredelse er kr {_fmt_kr(data.monthly_salary)} brutto."
        )
    if data.hourly_rate is not None:
        salary_parts.append(f"Avtalt timelønn er kr {_fmt_kr(data.hourly_rate)} brutto per time.")
    if not salary_parts:
        salary_parts.append(
            "Lønn og eventuell godtgjørelse fastsettes særskilt etter skriftlig avtale."
        )
    salary_parts.append(
        f"Lønn utbetales månedlig den {data.default_payday_day}. i hver måned til arbeidstakers "
        "oppgitte bankkonto. Eventuelle tillegg, bonuser, provisjon og naturalytelser fremgår "
        "særskilt av lønnsslippen. Feilutbetalt lønn kan etter skriftlig varsel korrigeres ved "
        "trekk i senere lønnsutbetalinger innenfor grensene i arbeidsmiljøloven § 14-15."
    )
    writer.clause("5. LØNN, TILLEGG OG UTBETALINGSMÅTE (aml. § 14-6 første ledd i)", salary_parts)

    # 6. Arbeidstid, pauser og overtid
    daily_hours = (data.weekly_hours / Decimal("5")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    writer.clause(
        "6. ARBEIDSTID, PAUSER OG OVERTID (aml. § 14-6 første ledd j og k)",
        [
            f"Alminnelig ukentlig arbeidstid er {_fmt_dec(data.weekly_hours)} timer per uke "
            f"(tilsvarende {_fmt_dec(daily_hours)} timer per dag ved 5 dagers arbeidsuke), "
            "eksklusiv ulønnet spisepause "
            "på minimum 30 minutter når den daglige arbeidstiden overstiger 5 timer og 30 minutter "
            "(arbeidsmiljøloven § 10-9).",
            "Merarbeid og overtid kan kun pålegges når det foreligger et særlig og tidsavgrenset "
            "behov (aml. § 10-6). Overtidsarbeid godtgjøres med lovbestemt tillegg på minst 40 % "
            "av avtalt timelønn, med mindre stillingen omfattes av unntakene i aml. § 10-12. "
            "Avspasering av overtidstime mot time kan avtales skriftlig i hvert enkelt tilfelle.",
        ],
    )

    # 7. Ferie og feriepenger
    if data.feriepenger_rate == Decimal("0"):
        # 0 % is chosen for someone the company considers outside ferieloven (an
        # owner who is the only employee, typically). Printing "rett til ferie og
        # feriepenger i henhold til ferieloven ... feriepengesats 0,0 %" would
        # contradict itself. The clause says what was chosen and on what premise,
        # and does not waive anything: ferieloven § 3 voids such a waiver anyway.
        holiday_txt = (
            "Det beregnes ikke feriepenger etter denne avtalen (feriepengesats 0 %). "
            "Dette forutsetter at arbeidstaker ikke er omfattet av ferieloven, jf. "
            "ferieloven § 2 første ledd. Er arbeidstaker likevel omfattet, gjelder "
            "lovens regler om ferie og feriepenger."
        )
    else:
        fp_pct = _fmt_pct(data.feriepenger_rate)
        weeks_txt = (
            "5 uker (30 virkedager)"
            if data.feriepenger_rate >= Decimal("0.1200")
            else "4 uker og 1 dag (25 virkedager)"
        )
        holiday_txt = (
            f"Arbeidstaker har rett til ferie og feriepenger i henhold til ferieloven og "
            f"selskapets gjeldende ferieordning ({weeks_txt}, feriepengesats {fp_pct} av "
            "feriepengegrunnlaget; arbeidstakere over 60 år har rett til ekstra ferieuke og "
            "forhøyet sats opp til 6G)."
        )
    writer.clause(
        "7. FERIE, FERIEPENGER OG BETALT FRAVÆR (aml. § 14-6 første ledd g)",
        [
            holiday_txt,
            "Fastsatt ferietidspunkt drøftes med arbeidstaker i god tid før ferien avvikles "
            "(ferieloven § 6). Rett til annet betalt fravær (sykepenger, foreldrepenger, "
            "omsorgsdager) følger folketrygdloven, arbeidsmiljøloven og personalreglementet.",
        ],
    )

    # 8. Oppsigelsesfrister og fremgangsmåte ved opphør
    writer.clause(
        "8. OPPSIGELSESFRIST OG FREMGANGSMÅTE VED OPPHØR (aml. § 14-6 første ledd h)",
        [
            f"Etter utløpet av eventuell prøvetid gjelder en gjensidig oppsigelsesfrist på "
            f"{data.notice_months} måneder, regnet fra den 1. i måneden etter at oppsigelsen "
            "fant sted (arbeidsmiljøloven § 15-3). Lengre lovfestede frister ved høy alder og "
            "ansiennitet går foran avtalt frist.",
            "Oppsigelse skal skje skriftlig. Ved oppsigelse fra arbeidsgivers side gjelder "
            "arbeidsmiljøloven kapittel 15 om drøftingsmøte (§ 15-1), saklig grunn (§ 15-7), "
            "formkrav (§ 15-4), rett til forhandlinger og søksmålsfrister (§§ 17-3 og 17-4).",
        ],
    )

    # 9. Kompetanseutvikling (ny 1. juli 2024)
    writer.clause(
        "9. KOMPETANSEUTVIKLING OG OPPLÆRING (aml. § 14-6 første ledd l)",
        [
            "Arbeidsgiver gir nødvendig opplæring ved oppstart samt lovpålagt HMS-opplæring. "
            "Ytterligere kurs, sertifiseringer og kompetanseutvikling avtales fortløpende mellom "
            "arbeidstaker og nærmeste leder i tråd med virksomhetens behov og budsjett.",
        ],
    )

    # 10. Pensjon (OTP) og sosiale ytelser (ny 1. juli 2024)
    if data.otp_rate <= Decimal("0"):
        otp_clause = (
            "Virksomheten er ikke omfattet av lov om obligatorisk tjenestepensjon (OTP) "
            "på avtaletidspunktet (0,0 % sparesats)."
        )
    else:
        otp_pct = _fmt_pct(data.otp_rate)
        if data.otp_provider_name:
            org_part = (
                f" (org.nr. {_fmt_orgnr(data.otp_provider_orgnr)})"
                if data.otp_provider_orgnr
                else ""
            )
            otp_provider_txt = f"Ordningen forvaltes av {data.otp_provider_name}{org_part}."
        else:
            otp_provider_txt = (
                "Navn på virksomhetens pensjonsleverandør opplyses ved innmelding og i portalen."
            )
        otp_clause = (
            f"Arbeidstaker meldes inn i virksomhetens obligatoriske tjenestepensjonsordning (OTP) "
            f"med arbeidsgivers sparesats {otp_pct} av pensjonsgivende inntekt i tråd med "
            f"lov om obligatorisk tjenestepensjon. {otp_provider_txt}"
        )
    writer.clause(
        "10. PENSJON (OTP) OG SOSIALE YTELSER (aml. § 14-6 første ledd n)",
        [
            otp_clause,
            "Arbeidsgiver dekker lovpålagt yrkesskadeforsikring samt arbeidsgiveravgift og "
            "folketrygdytelser etter gjeldende norsk lovgivning.",
        ],
    )

    # 11. Tariffavtale og taushetsplikt
    tariff_txt = (
        f"Arbeidsforholdet reguleres av følgende tariffavtale: {data.tariff_agreement}."
        if data.tariff_agreement
        else "Virksomheten er ikke bundet av tariffavtale på avtaletidspunktet."
    )
    writer.clause(
        "11. TARIFFAVTALE OG TAUSHETSPLIKT (aml. § 14-6 første ledd m)",
        [
            tariff_txt,
            "Arbeidstaker har taushetsplikt om forretningshemmeligheter, kundeopplysninger og "
            "personopplysninger som vedkommende får kjennskap til gjennom arbeidet, både under "
            "arbeidsforholdet og etter dets opphør.",
        ],
    )

    # 12. Signaturer
    writer.ensure_space(105)
    writer.y -= 6
    writer.page.line(MARGIN, writer.y, RIGHT_X, width=0.6, grey=0.65)
    writer.y -= 18
    writer.page.text(MARGIN, writer.y, "12. UNDERSKRIFTER", size=10, bold=True)
    writer.y -= 14
    signed_note = (
        f"Signert {_fmt_date(data.signed_at.date())}."
        if data.signed_at is not None
        else (
            f"Utstedt {_fmt_date(data.generated_on)}. "
            "Avtalen utstedes i to eksemplarer, et til hver av partene."
        )
    )
    writer.page.text(MARGIN, writer.y, signed_note, size=9)
    writer.y -= 36

    col_emp = MARGIN + 260
    writer.page.line(MARGIN, writer.y, MARGIN + 210, width=0.6, grey=0.45)
    writer.page.line(col_emp, writer.y, RIGHT_X, width=0.6, grey=0.45)
    writer.y -= 13
    writer.page.text(
        MARGIN, writer.y, f"For {truncate(data.company_name, 8.8, 210)}", size=8.8, bold=True
    )
    writer.page.text(col_emp, writer.y, truncate(data.employee_name, 8.8, 230), size=8.8, bold=True)
    writer.y -= 12
    writer.page.text(MARGIN, writer.y, "Sted / dato og arbeidsgivers underskrift", size=8)
    writer.page.text(col_emp, writer.y, "Sted / dato og arbeidstakers underskrift", size=8)

    return writer.finish(
        "Arbeidsavtale iht. arbeidsmiljøloven § 14-6 (fra 1. juli 2024). Produsert av Myntos."
    )
