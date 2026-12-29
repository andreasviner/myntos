"""Bokføringsforskriften § 7-5 EEA storage notification letter (plain text and PDF)."""

from __future__ import annotations

from myntos.core.formatting import format_orgnr as _fmt_orgnr
from myntos.domain.faktura.pdf import MARGIN, PAGE_HEIGHT, PAGE_WIDTH, _build_pdf, _Page, wrap
from myntos.domain.ledger.models import Company

CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
RIGHT_X = PAGE_WIDTH - MARGIN


def _address_lines(company: Company) -> str:
    parts: list[str] = []
    if company.address_line:
        parts.append(company.address_line.strip())
    post = " ".join(p for p in (company.postal_code, company.city) if p and p.strip())
    if post:
        parts.append(post)
    if not parts:
        return "[Selskapets forretningsadresse]"
    return ", ".join(parts)


def _section_7_5_blocks(company: Company) -> tuple[str, list[tuple[str | None, str]]]:
    """Structured bokmål content for the § 7-5 letter, shared by text and PDF."""
    from myntos.core import brand
    from myntos.core.config import get_settings

    settings = get_settings()
    self_hosted = brand.is_self_hosted_deployment(settings) or (
        settings.environment == "production" and settings.storage_backend == "local"
    )
    orgnr_fmt = _fmt_orgnr(company.orgnr)
    sender_label = f"{company.name} (org.nr. {orgnr_fmt})" if orgnr_fmt else company.name
    title = "Melding om oppbevaring av elektronisk regnskapsmateriale i utlandet"
    address = _address_lines(company)

    if self_hosted:
        host_label = brand.public_website_url(settings)
        system_intro = (
            "Meldingen omfatter elektronisk regnskapsmateriale etter bokføringsloven § 13 "
            f"som føres og arkiveres i selvhostet installasjon av regnskapsprogrammet Myntos "
            f"({host_label}), herunder:"
        )
        storage_line = (
            "- Dokument- og bilagsarkiv: Lokal filsystemlagring på egen server innenfor EØS "
            "([fyll inn leverandør og land i EØS])."
            if settings.storage_backend == "local"
            else "- Dokument- og bilagsarkiv: S3-/R2-kompatibel objektlagring i EU/EØS "
            "([fyll inn leverandør og land i EØS])."
        )
        storage_location = (
            "Alt elektronisk regnskapsmateriale lagres utelukkende innenfor EØS:\n"
            "- Database: PostgreSQL driftet på egen server eller database i EØS "
            "([fyll inn leverandør og land i EØS]).\n"
            f"{storage_line}\n"
            "- Applikasjon og API: Driftet på virksomhetens egen server i EØS "
            "([fyll inn leverandør og land i EØS]).\n"
            "Ingen regnskapsdata lagres utenfor EØS."
        )
    else:
        system_intro = (
            "Meldingen omfatter elektronisk regnskapsmateriale etter bokføringsloven § 13 "
            "som føres og arkiveres i regnskapsprogrammet Myntos (myntos.no, drevet av "
            "Lindeman Technologies), herunder:"
        )
        storage_location = (
            "Alt elektronisk regnskapsmateriale lagres utelukkende innenfor EØS:\n"
            "- Database: PostgreSQL driftet i EU/EØS-region.\n"
            "- Dokument- og bilagsarkiv: Cloudflare R2-lagring opprettet med jurisdiksjon "
            "«eu», som teknisk begrenser lagringen til EU/EØS.\n"
            "- Applikasjon og API: Driftet på server i Norge.\n"
            "Ingen regnskapsdata lagres utenfor EØS."
        )

    blocks: list[tuple[str | None, str]] = [
        (
            None,
            f"Til: Skatteetaten (Skattekontoret)\nFra: {sender_label}\nAdresse: {address}",
        ),
        (
            "1. Bakgrunn og hjemmel",
            f"{sender_label} melder med dette fra til skattekontoret "
            "i samsvar med bokføringsforskriften § 7-5 (endret ved forskrift 27. januar 2025 "
            "nr. 79) om at virksomhetens elektroniske regnskapsmateriale oppbevares i EØS.\n"
            "Etter bokføringsforskriften § 7-5 er oppbevaring av elektronisk "
            "regnskapsmateriale i et annet EØS-land tillatt uten søknad om dispensasjon, "
            "forutsatt skriftlig melding til skattekontoret og at materialet er tilgjengelig "
            "for kontrollmyndighetene i Norge i hele oppbevaringstiden.",
        ),
        (
            "2. Hvilket regnskapsmateriale som oppbevares i EØS",
            f"{system_intro}\n"
            "- Bokførte opplysninger, hovedbok, reskontro og lovpålagte spesifikasjoner\n"
            "- Elektronisk bilagsarkiv (kvitteringer, inngående og utgående fakturaer, "
            "EHF-filer og kontoutskrifter)\n"
            "- Arkiverte lovpålagte innleveringer og kvitteringer (mva-melding, "
            "skattemelding med næringsspesifikasjon, aksjonærregisteroppgave RF-1086 og "
            "årsregnskap)\n"
            "- Eventuelle importerte dokumenter fra tidligere regnskapsprogram",
        ),
        (
            "3. Oppbevaringssted innenfor EØS",
            storage_location,
        ),
        (
            "4. Tilgjengelighet, lesbarhet og kontroll fra Norge",
            "Regnskapsmaterialet er elektronisk tilgjengelig, lesbart og kan skrives ut på "
            "papir fra terminal i Norge i hele oppbevaringstiden (fem år etter regnskapsårets "
            "slutt for primærdokumentasjon og tre og et halvt år for sekundærdokumentasjon, "
            "jf. bokføringsloven § 13 og § 13b).\n"
            "Ved bokettersyn eller annen kontroll kan virksomheten når som helst:\n"
            "- Eksportere fullstendig hovedbok og reskontro i standardformatet SAF-T "
            "Financial (v1.30/v1.40) for opplasting via Altinn-skjema RF-1363.\n"
            "- Laste ned komplett eksport (ZIP-arkiv med alle SAF-T-filer, bilag, utstedte "
            "fakturaer i PDF og EHF, kontoutskrifter og arkiverte innleveringer, samt "
            "SHA-256-sjekksummer).\n"
            "- Gi kontrollmyndighet eller revisor egen lesetilgang i Myntos, eller utlevere "
            "filene direkte fra Norge.",
        ),
        (
            "5. Bekreftelse og signatur",
            "Virksomheten bekrefter at kravene i bokføringsloven § 13, § 13b og "
            "bokføringsforskriften § 7-5 er oppfylt, og vil varsle skattekontoret ved "
            "vesentlige endringer i oppbevaringssted.",
        ),
    ]
    return title, blocks


def render_section_7_5_text(company: Company) -> str:
    """Render the ready-to-send bokmål § 7-5 notification letter as plain UTF-8 text."""
    title, blocks = _section_7_5_blocks(company)
    lines = [title.upper(), "=" * len(title), ""]
    for heading, body in blocks:
        if heading:
            lines.append(heading)
            lines.append("-" * len(heading))
        lines.append(body)
        lines.append("")
    lines.extend(
        [
            "Sted og dato: ____________________________________________",
            "",
            "Signatur:     ____________________________________________",
            "",
            f"Navn og rolle (for {company.name}):",
            "              ____________________________________________",
            "",
        ]
    )
    return "\n".join(lines)


def render_section_7_5_pdf(company: Company) -> bytes:
    """Render the ready-to-send bokmål § 7-5 notification letter as a printable PDF."""
    title, blocks = _section_7_5_blocks(company)
    orgnr_fmt = _fmt_orgnr(company.orgnr)
    orgnr_part = f"  |  Org.nr. {orgnr_fmt}" if orgnr_fmt else ""
    subtitle = f"{company.name}{orgnr_part}  |  Bokføringsforskriften § 7-5"
    pages: list[_Page] = []
    y = 0.0

    def new_page(*, first: bool = False) -> _Page:
        nonlocal y
        page = _Page()
        pages.append(page)
        top = PAGE_HEIGHT - MARGIN
        if first:
            page.text(MARGIN, top, title, size=13, bold=True)
            page.text(MARGIN, top - 17, subtitle, size=9)
            page.line(MARGIN, top - 26, RIGHT_X, width=0.8, grey=0.35)
            y = top - 44
        else:
            page.text(MARGIN, top, title, size=9, bold=True)
            if orgnr_fmt:
                page.right(RIGHT_X, top, f"Org.nr. {orgnr_fmt}", size=8.5)
            page.line(MARGIN, top - 8, RIGHT_X, width=0.5, grey=0.7)
            y = top - 26
        return page

    def ensure(height: float) -> _Page:
        if y - height < MARGIN + 24:
            return new_page()
        return pages[-1]

    new_page(first=True)

    for heading, body in blocks:
        if heading:
            y -= 8
            page = ensure(24)
            page.text(MARGIN, y, heading, size=10.5, bold=True)
            page.line(MARGIN, y - 4, RIGHT_X, width=0.4, grey=0.7)
            y -= 17
        for para in body.split("\n"):
            stripped = para.strip()
            if not stripped:
                y -= 6
                continue
            for line in wrap(stripped, 9.5, CONTENT_WIDTH):
                page = ensure(13.5)
                page.text(MARGIN, y, line, size=9.5)
                y -= 13.5
            y -= 2

    # Signature block with placeholders only for date and signature.
    y -= 14
    page = ensure(96)
    page.text(MARGIN, y, "Sted og dato:", size=9.5, bold=True)
    page.line(MARGIN + 95, y - 2, MARGIN + 330, width=0.5, grey=0.35)
    y -= 34
    page.text(MARGIN, y, "Signatur:", size=9.5, bold=True)
    page.line(MARGIN + 95, y - 2, MARGIN + 330, width=0.5, grey=0.35)
    y -= 28
    page.text(MARGIN, y, "Navn og rolle:", size=9.5, bold=True)
    page.line(MARGIN + 95, y - 2, MARGIN + 330, width=0.5, grey=0.35)
    y -= 14
    sig_entity = f"For {company.name} (org.nr. {orgnr_fmt})" if orgnr_fmt else f"For {company.name}"
    page.text(MARGIN + 95, y, sig_entity, size=8.5)

    total = len(pages)
    for idx, p in enumerate(pages, start=1):
        p.line(MARGIN, MARGIN + 10, RIGHT_X, width=0.4, grey=0.8)
        p.text(MARGIN, MARGIN, "Utarbeidet i Myntos (bokføringsforskriften § 7-5)", size=7.5)
        p.right(RIGHT_X, MARGIN, f"Side {idx} av {total}", size=7.5)
    return _build_pdf(pages)
