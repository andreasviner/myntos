"""Guided AS liquidation wizard (aksjeloven kap. 16) and standalone SAF-T year-end readiness.

Covers two lifecycle workflows:

1. **AS liquidation (avvikling, #53)**:
   Tracks the mandatory Norwegian aksjeloven kapittel 16 sequence: board
   proposal, general meeting 2/3 dissolution resolution (§ 16-1), Foretaksregisteret
   notice and automatic 6-week (42-day) creditor deadline countdown (§ 16-4),
   final MVA return, year-end closing on last day, forhåndsfastsetting
   (skatteforvaltningsloven § 8-2), RF-1086 liquidation filing, 5-year archive
   export (bokføringsloven § 13), and Brreg deletion filing. Auto-detects live
   Myntos state and generates printable A4 PDFs for board and general meeting
   dissolution protocols.

2. **Standalone SAF-T year-end (#50)**:
   Computes end-to-end year-end readiness for companies importing a SAF-T file
   from another accounting program purely to run closing, skattemelding,
   årsregnskap (RR-0002), and RF-1086 in Myntos.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap.models import (
    AarsregnskapDraft,
    AarsregnskapFiling,
    AarsregnskapFilingStatus,
)
from myntos.aksjonaer.models import (
    AksjonaerFiling,
    AksjonaerFilingStatus,
    ShareClass,
    Shareholder,
)
from myntos.core.clock import oslo_today, utc_now
from myntos.core.formatting import filename_orgnr
from myntos.core.formatting import format_orgnr as _fmt_orgnr
from myntos.domain.faktura.pdf import MARGIN, PAGE_HEIGHT, PAGE_WIDTH, _build_pdf, _Page, wrap
from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID, OPENING_JOURNAL_ID
from myntos.domain.ledger.models import (
    Company,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.skatt_ekstra._common import ZERO
from myntos.domain.skatt_ekstra.errors import InvalidLiquidationDataError
from myntos.domain.skatt_ekstra.models import LiquidationCase
from myntos.saft.models import ImportPurpose, ImportStatus, SaftImport
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus

CREDITOR_NOTICE_DAYS = 42  # 6 weeks statutory creditor notice (aksjeloven § 16-4)
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
RIGHT_X = PAGE_WIDTH - MARGIN


@dataclass(frozen=True)
class LiquidationStepStatus:
    key: str
    order: int
    title: str
    legal_ref: str
    done: bool
    auto_detected: bool
    detail: str
    action_url: str | None = None


@dataclass(frozen=True)
class LiquidationStatusView:
    exists: bool
    dissolution_decision_date: date | None
    brreg_notice_filed_date: date | None
    creditor_deadline_date: date | None
    days_until_creditor_deadline: int | None
    creditor_notice_expired: bool
    board_resolution_done: bool
    gm_resolution_done: bool
    final_mva_done: bool
    closing_done: bool
    forhaandsfastsetting_done: bool
    rf1086_likvidasjon_done: bool
    archive_exported_done: bool
    brreg_deletion_filed_date: date | None
    notes: str
    updated_at: datetime | None
    books_wound_up_on: date | None
    auto_final_mva_done: bool
    auto_closing_done: bool
    auto_forhaandsfastsetting_done: bool
    auto_rf1086_likvidasjon_done: bool
    completed_steps: int
    total_steps: int
    ready_for_deletion: bool
    steps: tuple[LiquidationStepStatus, ...]


async def _detect_liquidation_facts(
    db: AsyncSession, company: Company, ref_year: int
) -> tuple[bool, bool, bool, bool]:
    """Read live Myntos state for MVA, year closing, forhåndsfastsetting, and RF-1086."""
    fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == ref_year,
        )
    )
    auto_closing = fy is not None and fy.closed_at is not None

    skatt_statuses = list(
        await db.scalars(
            select(SkattemeldingFiling.status).where(
                SkattemeldingFiling.company_id == company.id,
                SkattemeldingFiling.year == ref_year,
            )
        )
    )
    auto_forhaands = any(
        SkattemeldingStatus(s).is_filed
        for s in skatt_statuses
        if s in {m.value for m in SkattemeldingStatus}
    )

    rf_statuses = list(
        await db.scalars(
            select(AksjonaerFiling.status).where(
                AksjonaerFiling.company_id == company.id,
                AksjonaerFiling.year == ref_year,
            )
        )
    )
    auto_rf1086 = any(s == AksjonaerFilingStatus.BEKREFTET.value for s in rf_statuses)

    if not company.vat_registered:
        auto_mva = True
    else:
        mva_statuses = list(
            await db.scalars(
                select(MvaFiling.status).where(
                    MvaFiling.company_id == company.id,
                    MvaFiling.year == ref_year,
                )
            )
        )
        auto_mva = any(
            FilingStatus(s).closes_term
            for s in mva_statuses
            if s in {m.value for m in FilingStatus}
        )

    return auto_mva, auto_closing, auto_forhaands, auto_rf1086


def _build_liquidation_view(
    *,
    company: Company,
    case: LiquidationCase | None,
    today: date,
    auto_mva: bool,
    auto_closing: bool,
    auto_forhaands: bool,
    auto_rf1086: bool,
) -> LiquidationStatusView:
    brreg_notice = case.brreg_notice_filed_date if case is not None else None
    creditor_deadline = (
        brreg_notice + timedelta(days=CREDITOR_NOTICE_DAYS)
        if brreg_notice is not None
        else (case.creditor_deadline_date if case is not None else None)
    )
    days_left = (creditor_deadline - today).days if creditor_deadline is not None else None
    notice_expired = days_left is not None and days_left <= 0

    board_done = case.board_resolution_done if case is not None else False
    gm_done = case.gm_resolution_done if case is not None else False
    mva_done = (case.final_mva_done if case is not None else False) or auto_mva
    closing_done = (case.closing_done if case is not None else False) or auto_closing
    forhaands_done = (
        case.forhaandsfastsetting_done if case is not None else False
    ) or auto_forhaands
    rf1086_done = (case.rf1086_likvidasjon_done if case is not None else False) or auto_rf1086
    archive_done = case.archive_exported_done if case is not None else False
    deletion_date = case.brreg_deletion_filed_date if case is not None else None

    creditor_detail = (
        "Registrer dato for innsendt oppløsningsmelding til Foretaksregisteret for å starte "
        "nedtellingen på 6 uker (42 dager)."
        if brreg_notice is None
        else (
            f"Kreditorfristen ({creditor_deadline:%d.%m.%Y}) er utløpt. Utdeling og "
            "slettemelding kan sendes når skatt og gjeld er gjort opp."
            if notice_expired and creditor_deadline is not None
            else (
                f"Kreditorvarsel løper til {creditor_deadline:%d.%m.%Y} ({days_left} dager igjen)."
                if creditor_deadline is not None
                else ""
            )
        )
    )

    steps = (
        LiquidationStepStatus(
            key="board_resolution",
            order=1,
            title="Styrevedtak og innstilling om oppløsning",
            legal_ref="Aksjeloven § 6-29 / § 16-1",
            done=board_done,
            auto_detected=False,
            detail="Styret foreslår oppløsning og innkaller til generalforsamling.",
        ),
        LiquidationStepStatus(
            key="gm_resolution",
            order=2,
            title="Generalforsamlingsvedtak om oppløsning (2/3 flertall)",
            legal_ref="Aksjeloven § 16-1",
            done=gm_done,
            auto_detected=False,
            detail="Generalforsamlingen vedtar oppløsning og velger avviklingsstyre (§ 16-2).",
        ),
        LiquidationStepStatus(
            key="creditor_notice",
            order=3,
            title="Oppløsningsmelding til Brønnøysund og 6 ukers kreditorvarsel",
            legal_ref="Aksjeloven § 16-4",
            done=notice_expired,
            auto_detected=brreg_notice is not None,
            detail=creditor_detail,
        ),
        LiquidationStepStatus(
            key="final_mva",
            order=4,
            title="Siste mva-melding og sletting fra Merverdiavgiftsregisteret",
            legal_ref="Merverdiavgiftsloven § 14-3",
            done=mva_done,
            auto_detected=auto_mva,
            detail=(
                "Selskapet er ikke mva-registrert eller har levert mva-melding for året."
                if auto_mva
                else "Lever avsluttende mva-melding før sletting."
            ),
            action_url="/mva/",
        ),
        LiquidationStepStatus(
            key="closing",
            order=5,
            title="Avslutt regnskapet på siste dag og gjennomfør årsavslutning",
            legal_ref="Regnskapsloven / bokføringsloven",
            done=closing_done,
            auto_detected=auto_closing,
            detail=(
                "Siste regnskapsår er avsluttet i Myntos."
                if auto_closing
                else "Før utbetaling til aksjonærene, sett siste dag og avslutt året under "
                "Årsavslutning."
            ),
            action_url="/arsavslutning/",
        ),
        LiquidationStepStatus(
            key="forhaandsfastsetting",
            order=6,
            title="Forhåndsfastsetting av skattemelding",
            legal_ref="Skatteforvaltningsloven § 8-2",
            done=forhaands_done,
            auto_detected=auto_forhaands,
            detail=(
                "Skattemeldingen er registrert innsendt i Myntos."
                if auto_forhaands
                else "Send skattemeldingen som forhåndsfastsetting før endelig sletting."
            ),
            action_url="/skattemelding/",
        ),
        LiquidationStepStatus(
            key="rf1086",
            order=7,
            title="Aksjonærregisteroppgave (RF-1086) ved likvidasjon",
            legal_ref="Skatteforvaltningsloven § 7-7",
            done=rf1086_done,
            auto_detected=auto_rf1086,
            detail=(
                "RF-1086 er bekreftet innsendt for året."
                if auto_rf1086
                else "Rapporter likvidasjonsutdeling og oppløsning i Aksjonærregisteroppgaven."
            ),
            action_url="/aksjonaer/",
        ),
        LiquidationStepStatus(
            key="archive_and_deletion",
            order=8,
            title="Eksporter 5-års arkiv (SAF-T + bilag) og send slettemelding til Brønnøysund",
            legal_ref="Bokføringsloven § 13 / Aksjeloven § 16-10",
            done=archive_done and deletion_date is not None,
            auto_detected=False,
            detail=(
                f"Slettemelding registrert {deletion_date:%d.%m.%Y}."
                if deletion_date is not None
                else "Last ned SAF-T og dokumentasjonspakke, og send endelig slettemelding i "
                "Altinn/Brønnøysund."
            ),
            action_url="/saft/",
        ),
    )

    completed = sum(1 for step in steps if step.done)
    ready_for_deletion = (
        board_done
        and gm_done
        and notice_expired
        and mva_done
        and closing_done
        and forhaands_done
        and rf1086_done
        and archive_done
    )
    return LiquidationStatusView(
        exists=case is not None,
        dissolution_decision_date=case.dissolution_decision_date if case is not None else None,
        brreg_notice_filed_date=brreg_notice,
        creditor_deadline_date=creditor_deadline,
        days_until_creditor_deadline=days_left,
        creditor_notice_expired=notice_expired,
        board_resolution_done=board_done,
        gm_resolution_done=gm_done,
        final_mva_done=mva_done,
        closing_done=closing_done,
        forhaandsfastsetting_done=forhaands_done,
        rf1086_likvidasjon_done=rf1086_done,
        archive_exported_done=archive_done,
        brreg_deletion_filed_date=deletion_date,
        notes=case.notes if case is not None else "",
        updated_at=case.updated_at if case is not None else None,
        books_wound_up_on=company.wound_up_on,
        auto_final_mva_done=auto_mva,
        auto_closing_done=auto_closing,
        auto_forhaandsfastsetting_done=auto_forhaands,
        auto_rf1086_likvidasjon_done=auto_rf1086,
        completed_steps=completed,
        total_steps=len(steps),
        ready_for_deletion=ready_for_deletion,
        steps=steps,
    )


async def get_liquidation_status(
    db: AsyncSession, *, company: Company, today: date | None = None
) -> LiquidationStatusView:
    """Return the AS liquidation checklist enriched with live Myntos state."""
    ref_today = today or oslo_today()
    case = await db.scalar(select(LiquidationCase).where(LiquidationCase.company_id == company.id))
    if company.wound_up_on is not None:
        ref_year = company.wound_up_on.year
    elif case is not None:
        ref_year = case.dissolution_decision_date.year
    else:
        latest_year = await db.scalar(
            select(func.max(FinancialYear.year)).where(FinancialYear.company_id == company.id)
        )
        ref_year = int(latest_year) if latest_year is not None else ref_today.year

    auto_mva, auto_closing, auto_forhaands, auto_rf1086 = await _detect_liquidation_facts(
        db, company, ref_year
    )
    return _build_liquidation_view(
        company=company,
        case=case,
        today=ref_today,
        auto_mva=auto_mva,
        auto_closing=auto_closing,
        auto_forhaands=auto_forhaands,
        auto_rf1086=auto_rf1086,
    )


async def upsert_liquidation_case(
    db: AsyncSession,
    *,
    company: Company,
    dissolution_decision_date: date,
    brreg_notice_filed_date: date | None = None,
    board_resolution_done: bool = False,
    gm_resolution_done: bool = False,
    final_mva_done: bool = False,
    closing_done: bool = False,
    forhaandsfastsetting_done: bool = False,
    rf1086_likvidasjon_done: bool = False,
    archive_exported_done: bool = False,
    brreg_deletion_filed_date: date | None = None,
    notes: str = "",
    updated_by_user_id: int | None = None,
    today: date | None = None,
) -> LiquidationStatusView:
    """Create or update the company's guided AS liquidation checklist."""
    if brreg_notice_filed_date is not None and brreg_notice_filed_date < dissolution_decision_date:
        raise InvalidLiquidationDataError(
            "dato for oppløsningsmelding til Brønnøysund kan ikke være før oppløsningsvedtaket"
        )
    creditor_deadline = (
        brreg_notice_filed_date + timedelta(days=CREDITOR_NOTICE_DAYS)
        if brreg_notice_filed_date is not None
        else None
    )
    if (
        brreg_deletion_filed_date is not None
        and creditor_deadline is not None
        and brreg_deletion_filed_date < creditor_deadline
    ):
        raise InvalidLiquidationDataError(
            f"slettemelding til Brønnøysund kan ikke sendes før kreditorfristen "
            f"({creditor_deadline:%d.%m.%Y}, 6 uker etter kunngjort oppløsningsmelding)"
        )

    case = await db.scalar(select(LiquidationCase).where(LiquidationCase.company_id == company.id))
    now = utc_now()
    if case is None:
        case = LiquidationCase(
            company_id=company.id,
            dissolution_decision_date=dissolution_decision_date,
            brreg_notice_filed_date=brreg_notice_filed_date,
            creditor_deadline_date=creditor_deadline,
            board_resolution_done=board_resolution_done,
            gm_resolution_done=gm_resolution_done,
            final_mva_done=final_mva_done,
            closing_done=closing_done,
            forhaandsfastsetting_done=forhaandsfastsetting_done,
            rf1086_likvidasjon_done=rf1086_likvidasjon_done,
            archive_exported_done=archive_exported_done,
            brreg_deletion_filed_date=brreg_deletion_filed_date,
            notes=notes.strip()[:2000],
            updated_by_user_id=updated_by_user_id,
            updated_at=now,
        )
        db.add(case)
    else:
        case.dissolution_decision_date = dissolution_decision_date
        case.brreg_notice_filed_date = brreg_notice_filed_date
        case.creditor_deadline_date = creditor_deadline
        case.board_resolution_done = board_resolution_done
        case.gm_resolution_done = gm_resolution_done
        case.final_mva_done = final_mva_done
        case.closing_done = closing_done
        case.forhaandsfastsetting_done = forhaandsfastsetting_done
        case.rf1086_likvidasjon_done = rf1086_likvidasjon_done
        case.archive_exported_done = archive_exported_done
        case.brreg_deletion_filed_date = brreg_deletion_filed_date
        case.notes = notes.strip()[:2000]
        case.updated_by_user_id = updated_by_user_id
        case.updated_at = now
    await db.flush()
    return await get_liquidation_status(db, company=company, today=today)


# --- Pure-Python A4 Protocol PDF Generators -------------------------------------


def _fmt_date(value: date | None) -> str:
    if value is None:
        return "___.___.______"
    return value.strftime("%d.%m.%Y")


class _ProtocolPdf:
    """Minimal multi-page A4 flow writer over :class:`myntos.domain.faktura.pdf._Page`."""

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
            p.text(MARGIN, top, self._title, size=14, bold=True)
            p.text(MARGIN, top - 18, self._subtitle, size=9.5)
            p.line(MARGIN, top - 28, RIGHT_X, width=0.8, grey=0.35)
            self.y = top - 46
        else:
            p.text(MARGIN, top, self._title, size=9, bold=True)
            p.right(RIGHT_X, top, self._subtitle, size=8.5)
            p.line(MARGIN, top - 8, RIGHT_X, width=0.5, grey=0.7)
            self.y = top - 26

    def ensure(self, height: float) -> None:
        if self.y - height < MARGIN + 24:
            self._new_page()

    def heading(self, text: str) -> None:
        self.y -= 8
        self.ensure(24)
        self.page.text(MARGIN, self.y, text, size=10.5, bold=True)
        self.page.line(MARGIN, self.y - 4, RIGHT_X, width=0.45, grey=0.65)
        self.y -= 16

    def paragraph(self, text: str, *, size: float = 9.5, leading: float = 13.5) -> None:
        for para in text.split("\n"):
            stripped = para.strip()
            if not stripped:
                self.y -= leading * 0.45
                continue
            for line in wrap(stripped, size, CONTENT_WIDTH):
                self.ensure(leading)
                self.page.text(MARGIN, self.y, line, size=size)
                self.y -= leading

    def signature_line(self, label: str) -> None:
        self.ensure(42)
        self.y -= 14
        self.page.line(MARGIN, self.y, MARGIN + 230, width=0.5, grey=0.35)
        self.y -= 12
        self.page.text(MARGIN, self.y, label, size=9)
        self.y -= 14

    def finalize(self) -> bytes:
        total = len(self.pages)
        for idx, p in enumerate(self.pages, start=1):
            p.line(MARGIN, MARGIN + 10, RIGHT_X, width=0.4, grey=0.8)
            p.text(MARGIN, MARGIN, "Utarbeidet i Myntos · Aksjeloven kapittel 16", size=7.5)
            p.right(RIGHT_X, MARGIN, f"Side {idx} av {total}", size=7.5)
        return _build_pdf(self.pages)


def render_board_dissolution_pdf(
    *,
    company: Company,
    case: LiquidationCase | None,
    meeting_place: str | None = None,
    chair_name: str | None = None,
) -> bytes:
    """Render pure-Python A4 PDF for Styrevedtak om oppløsning (aksjeloven § 16-1 / § 6-29)."""
    decision_date = case.dissolution_decision_date if case is not None else None
    place = (meeting_place or company.city or "_______________").strip()
    orgnr_part = f"  |  Org.nr. {_fmt_orgnr(company.orgnr)}" if company.orgnr else ""
    subtitle = f"{company.name}{orgnr_part}"
    doc = _ProtocolPdf("Styreprotokoll: Forslag om oppløsning av selskapet", subtitle)

    orgnr_paren = f" (org.nr. {_fmt_orgnr(company.orgnr)})" if company.orgnr else ""
    doc.paragraph(
        f"Dato: {_fmt_date(decision_date)}\nSted: {place}\nSelskap: {company.name}{orgnr_paren}"
    )

    doc.heading("1. Konstituering og beslutningsdyktighet")
    doc.paragraph(
        "Styret bekreftet at innkalling og dagsorden var mottatt og godkjent, og at styret "
        "var beslutningsdyktig etter aksjeloven § 6-24."
    )

    doc.heading("2. Innstilling om oppløsning (aksjeloven § 16-1)")
    doc.paragraph(
        f"Styret vurderte selskapets virksomhet, økonomiske stilling og fremtidige drift. "
        f"Styret innstiller overfor ekstraordinær generalforsamling at {company.name} "
        "besluttes oppløst etter reglene i aksjeloven kapittel 16."
    )

    doc.heading("3. Forslag til avviklingsstyre og kreditorvarsel")
    doc.paragraph(
        "Styret foreslår at dagens styre trer inn som avviklingsstyre etter aksjeloven § 16-2, "
        "og får fullmakt til å:\n"
        "- Melde beslutningen om oppløsning til Foretaksregisteret (aksjeloven § 16-3), slik "
        "at lovpålagt kreditorvarsel med seks ukers frist kunngjøres (§ 16-4).\n"
        "- Utarbeide fortegnelse over eiendeler, rettigheter og forpliktelser samt "
        "avviklingsbalanse (§ 16-5).\n"
        "- Gjøre opp samtlige forpliktelser, levere forhåndsfastsetting av skattemelding "
        "(skatteforvaltningsloven § 8-2) og avslutte mva-registreringen.\n"
        "- Dele ut overskytende midler til aksjonærene etter utløpt kreditorfrist (§ 16-9) "
        "og melde endelig sletting til Foretaksregisteret (§ 16-10)."
    )

    doc.heading("4. Vedtak")
    doc.paragraph(
        "Enstemmig vedtak: Styret vedtar å innstille overfor generalforsamlingen at selskapet "
        "oppløses i samsvar med punkt 2 og 3 ovenfor, og innkaller til ekstraordinær "
        "generalforsamling."
    )

    if case is not None and case.notes:
        doc.heading("5. Merknader")
        doc.paragraph(case.notes)

    doc.signature_line(f"{chair_name} (styreleder)" if chair_name else "Styreleder")
    doc.signature_line("Styremedlem")
    return doc.finalize()


def render_gm_dissolution_pdf(
    *,
    company: Company,
    case: LiquidationCase | None,
    shareholders: list[Shareholder],
    meeting_place: str | None = None,
    chair_name: str | None = None,
    cosigner_name: str | None = None,
) -> bytes:
    """Render pure-Python A4 PDF for Generalforsamlingsprotokoll om oppløsning (§ 16-1)."""
    decision_date = case.dissolution_decision_date if case is not None else None
    place = (meeting_place or company.city or "_______________").strip()
    chair = (chair_name or "_______________").strip()
    cosigner = (cosigner_name or "_______________").strip()
    orgnr_part = f"  |  Org.nr. {_fmt_orgnr(company.orgnr)}" if company.orgnr else ""
    subtitle = f"{company.name}{orgnr_part}"
    doc = _ProtocolPdf("Protokoll fra ekstraordinær generalforsamling: Oppløsning", subtitle)

    orgnr_paren = f" (org.nr. {_fmt_orgnr(company.orgnr)})" if company.orgnr else ""
    doc.paragraph(
        f"Dato: {_fmt_date(decision_date)}\nSted: {place}\nSelskap: {company.name}{orgnr_paren}"
    )

    doc.heading("1. Åpning og fortegnelse over møtende aksjonærer (§ 5-13)")
    if shareholders:
        lines = [f"- {sh.name}" for sh in shareholders]
        doc.paragraph(
            "Generalforsamlingen ble åpnet. Følgende aksjonærer var registrert i "
            "aksjeeierboken og møtte:\n" + "\n".join(lines)
        )
    else:
        doc.paragraph(
            "Generalforsamlingen ble åpnet. Samtlige aksjer i selskapet var representert, og "
            "generalforsamlingen ble holdt i samsvar med aksjeloven § 5-7 / § 5-13."
        )

    doc.heading("2. Valg av møteleder og medundertegner (§ 5-16)")
    doc.paragraph(
        f"Til møteleder ble valgt {chair}. Til å medundertegne protokollen ble valgt {cosigner}. "
        "Innkalling og dagsorden ble godkjent."
    )

    doc.heading("3. Beslutning om oppløsning (aksjeloven § 16-1)")
    doc.paragraph(
        f"I samsvar med styrets innstilling vedtok generalforsamlingen med minst to tredjedels "
        f"flertall av både de avgitte stemmer og den aksjekapital som er representert på "
        f"generalforsamlingen (aksjeloven § 16-1, jf. § 5-18):\n\n"
        f"«{company.name}{orgnr_paren} besluttes oppløst.»"
    )

    doc.heading("4. Valg av avviklingsstyre og videre saksgang (§§ 16-2 til 16-10)")
    creditor_text = (
        f" (planlagt kreditorfrist {_fmt_date(case.creditor_deadline_date)})"
        if case is not None and case.creditor_deadline_date is not None
        else ""
    )
    doc.paragraph(
        "Selskapets sittende styre ble valgt som avviklingsstyre etter aksjeloven § 16-2. "
        f"Avviklingsstyret skal umiddelbart melde oppløsningsbeslutningen til "
        f"Foretaksregisteret slik at seks ukers kreditorvarsel kunngjøres{creditor_text}. "
        "Etter utløpt kreditorfrist, fullt oppgjør av forpliktelser, forhåndsfastsetting av "
        "skattemelding og utdeling til aksjonærene, fremlegges avsluttende avviklingsoppgjør "
        "for generalforsamlingen før endelig slettemelding sendes."
    )

    if case is not None and case.notes:
        doc.heading("5. Merknader")
        doc.paragraph(case.notes)

    doc.signature_line(f"{chair} (møteleder)")
    doc.signature_line(f"{cosigner} (medundertegner)")
    return doc.finalize()


async def generate_liquidation_protocol_pdf(
    db: AsyncSession,
    *,
    company: Company,
    kind: str,
    meeting_place: str | None = None,
    chair_name: str | None = None,
    cosigner_name: str | None = None,
) -> tuple[str, bytes]:
    """Generate board or general meeting dissolution protocol PDF bytes and filename."""
    cleaned = kind.strip().lower()
    if cleaned not in {"styre", "generalforsamling"}:
        raise InvalidLiquidationDataError(
            "ugyldig protokolltype: bruk 'styre' eller 'generalforsamling'"
        )
    case = await db.scalar(select(LiquidationCase).where(LiquidationCase.company_id == company.id))
    if cleaned == "styre":
        pdf_bytes = render_board_dissolution_pdf(
            company=company,
            case=case,
            meeting_place=meeting_place,
            chair_name=chair_name,
        )
        return (
            f"styrevedtak-opplosning-{filename_orgnr(company.orgnr, company_id=company.id)}.pdf",
            pdf_bytes,
        )

    shareholders = list(
        await db.scalars(
            select(Shareholder)
            .where(Shareholder.company_id == company.id)
            .order_by(Shareholder.name, Shareholder.id)
        )
    )
    pdf_bytes = render_gm_dissolution_pdf(
        company=company,
        case=case,
        shareholders=shareholders,
        meeting_place=meeting_place,
        chair_name=chair_name,
        cosigner_name=cosigner_name,
    )
    slug = filename_orgnr(company.orgnr, company_id=company.id)
    return f"generalforsamlingsprotokoll-opplosning-{slug}.pdf", pdf_bytes


# --- Standalone SAF-T Year-End Readiness (#50) -----------------------------------


@dataclass(frozen=True)
class StandaloneStepStatus:
    key: str
    order: int
    title: str
    status: str  # "done" | "pending" | "not_applicable"
    detail: str
    action_url: str


@dataclass(frozen=True)
class StandaloneYearEndStatus:
    year: int
    organisation_form: str | None
    voucher_count: int
    imported_voucher_count: int
    total_debit: Decimal
    total_credit: Decimal
    trial_balance_balanced: bool
    completed_steps: int
    applicable_steps: int
    completion_percent: int
    all_done: bool
    next_recommended_action: str | None
    next_recommended_url: str | None
    steps: tuple[StandaloneStepStatus, ...]


async def standalone_yearend_status(
    db: AsyncSession, *, company: Company, year: int
) -> StandaloneYearEndStatus:
    """Assess SAF-T import -> opening balance -> closing -> skattemelding -> RR-0002 -> RF-1086."""
    if not 2000 <= year <= 2100:
        raise InvalidLiquidationDataError(f"ugyldig regnskapsår: {year}")

    org_form = (company.organisation_form or "").strip().upper() or None
    is_enk = org_form == "ENK"

    # 1. SAF-T import / posted vouchers
    saft_posted_count = int(
        await db.scalar(
            select(func.count(SaftImport.id)).where(
                SaftImport.company_id == company.id,
                SaftImport.purpose == ImportPurpose.IMPORT.value,
                SaftImport.status == ImportStatus.POSTED.value,
            )
        )
        or 0
    )
    imported_vouchers = int(
        await db.scalar(
            select(func.count(Transaction.id))
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == IMPORT_JOURNAL_ID,
                Transaction.financial_year == year,
                Transaction.posted_at.is_not(None),
            )
        )
        or 0
    )
    total_vouchers = int(
        await db.scalar(
            select(func.count(Transaction.id))
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.financial_year == year,
                Transaction.posted_at.is_not(None),
            )
        )
        or 0
    )
    saft_done = saft_posted_count > 0 or imported_vouchers > 0 or total_vouchers > 0

    # 2. Opening balance / prior year rollover
    ib_count = int(
        await db.scalar(
            select(func.count(Transaction.id))
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == OPENING_JOURNAL_ID,
                Transaction.financial_year == year,
                Transaction.posted_at.is_not(None),
            )
        )
        or 0
    )
    prior_fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == year - 1,
        )
    )
    opening_done = ib_count > 0 or (prior_fy is not None and prior_fy.closed_at is not None)

    # Trial balance sum check
    tb_row = (
        await db.execute(
            select(
                func.coalesce(func.sum(TransactionLine.debit), ZERO),
                func.coalesce(func.sum(TransactionLine.credit), ZERO),
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.financial_year == year,
                Transaction.posted_at.is_not(None),
            )
        )
    ).one()
    total_debit = Decimal(tb_row[0]).quantize(Decimal("0.01"))
    total_credit = Decimal(tb_row[1]).quantize(Decimal("0.01"))
    balanced = total_vouchers > 0 and total_debit == total_credit

    # 3. Year-end closing
    fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == year,
        )
    )
    closing_done = fy is not None and fy.closed_at is not None

    # 4. Skattemelding
    skatt_rows = list(
        await db.scalars(
            select(SkattemeldingFiling.status).where(
                SkattemeldingFiling.company_id == company.id,
                SkattemeldingFiling.year == year,
            )
        )
    )
    skatt_filed = any(
        SkattemeldingStatus(s).is_filed
        for s in skatt_rows
        if s in {m.value for m in SkattemeldingStatus}
    )

    # 5. Årsregnskap (RR-0002, AS only)
    rr_filed = False
    rr_has_draft = False
    if not is_enk:
        rr_statuses = list(
            await db.scalars(
                select(AarsregnskapFiling.status).where(
                    AarsregnskapFiling.company_id == company.id,
                    AarsregnskapFiling.year == year,
                )
            )
        )
        rr_filed = any(
            AarsregnskapFilingStatus(s).is_filed
            for s in rr_statuses
            if s in {m.value for m in AarsregnskapFilingStatus}
        )
        rr_draft = await db.scalar(
            select(AarsregnskapDraft.id).where(
                AarsregnskapDraft.company_id == company.id,
                AarsregnskapDraft.year == year,
            )
        )
        rr_has_draft = rr_draft is not None

    # 6. RF-1086 (AS only)
    rf_filed = False
    rf_has_classes = False
    if not is_enk:
        rf_statuses = list(
            await db.scalars(
                select(AksjonaerFiling.status).where(
                    AksjonaerFiling.company_id == company.id,
                    AksjonaerFiling.year == year,
                )
            )
        )
        rf_filed = any(s == AksjonaerFilingStatus.BEKREFTET.value for s in rf_statuses)
        rf_has_classes = (
            await db.scalar(
                select(func.count(ShareClass.id)).where(ShareClass.company_id == company.id)
            )
            or 0
        ) > 0

    steps = (
        StandaloneStepStatus(
            key="saft_import",
            order=1,
            title="Importer SAF-T eller bokførte bilag for året",
            status="done" if saft_done else "pending",
            detail=(
                f"{total_vouchers} bokførte bilag for {year} ({imported_vouchers} importert via "
                "SAF-T)."
                if saft_done
                else f"Last opp SAF-T-filen fra det gamle regnskapsprogrammet for {year}."
            ),
            action_url="/tidligere-program/",
        ),
        StandaloneStepStatus(
            key="opening_balance",
            order=2,
            title="Inngående balanse og balansert saldobalanse",
            status="done" if (opening_done and balanced) else "pending",
            detail=(
                f"Inngående balanse er på plass og hovedboken balanserer ({total_debit} kr)."
                if opening_done and balanced
                else "Kontroller inngående balanse (IB) eller avslutt fjoråret før årsavslutning."
            ),
            action_url="/inngaende-balanse/",
        ),
        StandaloneStepStatus(
            key="year_end_closing",
            order=3,
            title="Årsavslutning og disponering",
            status="done" if closing_done else "pending",
            detail=(
                f"Regnskapsåret {year} er avsluttet og låst."
                if closing_done
                else f"Beregn skattekostnad, disponer årsresultatet og avslutt {year}."
            ),
            action_url="/arsavslutning/",
        ),
        StandaloneStepStatus(
            key="skattemelding",
            order=4,
            title="Skattemelding og næringsspesifikasjon",
            status="done" if skatt_filed else "pending",
            detail=(
                f"Skattemeldingen for {year} er levert til Skatteetaten."
                if skatt_filed
                else f"Kontroller og send skattemeldingen for {year} via Altinn."
            ),
            action_url="/skattemelding/",
        ),
        StandaloneStepStatus(
            key="aarsregnskap",
            order=5,
            title="Årsregnskap (RR-0002) til Regnskapsregisteret",
            status="not_applicable" if is_enk else ("done" if rr_filed else "pending"),
            detail=(
                "Gjelder ikke enkeltpersonforetak (ENK)."
                if is_enk
                else (
                    f"Årsregnskapet for {year} er signert/mottatt hos Brønnøysundregistrene."
                    if rr_filed
                    else (
                        "Utkast er opprettet. Ferdigstill noter, protokoll og innsending."
                        if rr_has_draft
                        else f"Opprett og send årsregnskap (RR-0002) for {year}."
                    )
                )
            ),
            action_url="/aarsregnskap/",
        ),
        StandaloneStepStatus(
            key="rf1086",
            order=6,
            title="Aksjonærregisteroppgaven (RF-1086)",
            status="not_applicable" if is_enk else ("done" if rf_filed else "pending"),
            detail=(
                "Gjelder ikke enkeltpersonforetak (ENK)."
                if is_enk
                else (
                    f"RF-1086 for {year} er bekreftet levert til Skatteetaten."
                    if rf_filed
                    else (
                        "Aksjeklasser er registrert. Send RF-1086 innen 31. januar."
                        if rf_has_classes
                        else f"Registrer aksjeeierbok og lever RF-1086 for {year}."
                    )
                )
            ),
            action_url="/aksjonaer/",
        ),
    )

    applicable = [s for s in steps if s.status != "not_applicable"]
    completed = sum(1 for s in applicable if s.status == "done")
    pct = round((completed / len(applicable)) * 100) if applicable else 100
    next_pending = next((s for s in applicable if s.status == "pending"), None)

    return StandaloneYearEndStatus(
        year=year,
        organisation_form=org_form,
        voucher_count=total_vouchers,
        imported_voucher_count=imported_vouchers,
        total_debit=total_debit,
        total_credit=total_credit,
        trial_balance_balanced=balanced,
        completed_steps=completed,
        applicable_steps=len(applicable),
        completion_percent=pct,
        all_done=next_pending is None,
        next_recommended_action=next_pending.title if next_pending is not None else None,
        next_recommended_url=next_pending.action_url if next_pending is not None else None,
        steps=steps,
    )
