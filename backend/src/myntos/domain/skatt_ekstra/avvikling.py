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

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap.pdf import _fmt_date
from myntos.aksjonaer.models import (
    AksjonaerFiling,
    AksjonaerFilingStatus,
    Shareholder,
)
from myntos.core.clock import oslo_today, utc_now
from myntos.core.formatting import filename_orgnr
from myntos.core.formatting import format_orgnr as _fmt_orgnr
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.faktura.pdf import MARGIN, PAGE_HEIGHT, PAGE_WIDTH, _build_pdf, _Page, wrap
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import (
    Company,
    FinancialYear,
)
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.skatt_ekstra._avvikling_yearend import (
    StandaloneStepStatus as StandaloneStepStatus,
)
from myntos.domain.skatt_ekstra._avvikling_yearend import (
    StandaloneYearEndStatus as StandaloneYearEndStatus,
)
from myntos.domain.skatt_ekstra._avvikling_yearend import (
    standalone_yearend_status as standalone_yearend_status,
)
from myntos.domain.skatt_ekstra._common import has_nul_byte
from myntos.domain.skatt_ekstra.errors import InvalidLiquidationDataError
from myntos.domain.skatt_ekstra.models import LiquidationCase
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

    end_day = (
        company.wound_up_on
        if company.wound_up_on is not None and company.wound_up_on.year == ref_year
        else date(ref_year, 12, 31)
    )
    setup = await naering_module.load(db, company)
    has_omvendt = any(
        chosen.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT for chosen in setup.all
    )
    if not has_omvendt and not vatstatus.was_registered_during(
        company, date(ref_year, 1, 1), end_day
    ):
        auto_mva = True
    else:
        all_required_closed = True
        for chosen in setup.all:
            eff = await mva_service.effective_naering_for_year(db, company, chosen, setup, ref_year)
            is_omvendt = eff.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
            if not is_omvendt and not vatstatus.was_registered_during(
                company, date(ref_year, 1, 1), end_day
            ):
                continue
            closing = await mva_service.closing_filings(db, company, eff, setup, [ref_year])
            for termin in eff.terminer(ref_year):
                if termin.start > end_day:
                    continue
                if not is_omvendt and not vatstatus.was_registered_during(
                    company, termin.start, min(termin.end, end_day)
                ):
                    continue
                if (ref_year, termin.index) not in closing:
                    all_required_closed = False
                    break
            if not all_required_closed:
                break
        auto_mva = all_required_closed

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
    # Aksjeloven § 16-4 gives creditors through the entire 6-week deadline day
    # (days_left == 0 is still within the window; expired only once today > deadline).
    notice_expired = days_left is not None and days_left < 0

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
                f"Kreditorfristen løper ut i dag ({creditor_deadline:%d.%m.%Y})."
                if days_left == 0 and creditor_deadline is not None
                else (
                    f"Kreditorvarsel løper til {creditor_deadline:%d.%m.%Y} "
                    f"({days_left} dager igjen)."
                    if creditor_deadline is not None
                    else ""
                )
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
    if has_nul_byte(notes):
        raise InvalidLiquidationDataError("feltet inneholder ugyldige tegn")
    for label, dt in (
        ("dato for oppløsningsvedtak", dissolution_decision_date),
        ("dato for oppløsningsmelding", brreg_notice_filed_date),
        ("dato for slettemelding", brreg_deletion_filed_date),
    ):
        if dt is not None and not 1900 <= dt.year <= 2100:
            raise InvalidLiquidationDataError(f"ugyldig {label}: {dt.isoformat()}")
    if brreg_notice_filed_date is not None and brreg_notice_filed_date < dissolution_decision_date:
        raise InvalidLiquidationDataError(
            "dato for oppløsningsmelding til Brønnøysund kan ikke være før oppløsningsvedtaket"
        )
    creditor_deadline = (
        brreg_notice_filed_date + timedelta(days=CREDITOR_NOTICE_DAYS)
        if brreg_notice_filed_date is not None
        else None
    )
    if brreg_deletion_filed_date is not None:
        if brreg_notice_filed_date is None or creditor_deadline is None:
            raise InvalidLiquidationDataError(
                "oppløsningsmelding til Brønnøysund (aksjeloven § 16-4) må registreres før "
                "slettemelding"
            )
        if brreg_deletion_filed_date <= creditor_deadline:
            raise InvalidLiquidationDataError(
                f"slettemelding til Brønnøysund kan ikke sendes før etter kreditorfristen "
                f"({creditor_deadline:%d.%m.%Y}, 6 uker etter kunngjort oppløsningsmelding)"
            )

    # Lock the open parent Company row FOR NO KEY UPDATE so concurrent initial
    # PUTs serialize cleanly without blocking FK checks, and wrap the insert in
    # a savepoint retry for any race.
    locked_company_id = await db.scalar(
        select(Company.id)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update(key_share=True)
    )
    if locked_company_id is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    case_stmt = (
        select(LiquidationCase)
        .where(LiquidationCase.company_id == company.id)
        .execution_options(populate_existing=True)
    )
    case = await db.scalar(case_stmt)
    now = utc_now()
    cleaned_notes = notes.strip()[:2000]

    def _apply_fields(target: LiquidationCase) -> None:
        target.dissolution_decision_date = dissolution_decision_date
        target.brreg_notice_filed_date = brreg_notice_filed_date
        target.creditor_deadline_date = creditor_deadline
        target.board_resolution_done = board_resolution_done
        target.gm_resolution_done = gm_resolution_done
        target.final_mva_done = final_mva_done
        target.closing_done = closing_done
        target.forhaandsfastsetting_done = forhaandsfastsetting_done
        target.rf1086_likvidasjon_done = rf1086_likvidasjon_done
        target.archive_exported_done = archive_exported_done
        target.brreg_deletion_filed_date = brreg_deletion_filed_date
        target.notes = cleaned_notes
        target.updated_by_user_id = updated_by_user_id
        target.updated_at = now

    if case is None:
        new_case = LiquidationCase(company_id=company.id)
        _apply_fields(new_case)
        try:
            async with db.begin_nested():
                db.add(new_case)
                await db.flush()
        except IntegrityError:
            case = await db.scalar(case_stmt)
            if case is None:
                raise
            _apply_fields(case)
            await db.flush()
    else:
        _apply_fields(case)
        await db.flush()
    return await get_liquidation_status(db, company=company, today=today)


# --- Pure-Python A4 Protocol PDF Generators -------------------------------------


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
    if any(has_nul_byte(v) for v in (meeting_place, chair_name, cosigner_name)):
        raise InvalidLiquidationDataError("feltet inneholder ugyldige tegn")
    safe_place = strip_illegal_xml_chars(meeting_place) if meeting_place else None
    safe_chair = strip_illegal_xml_chars(chair_name) if chair_name else None
    safe_cosigner = strip_illegal_xml_chars(cosigner_name) if cosigner_name else None
    case = await db.scalar(select(LiquidationCase).where(LiquidationCase.company_id == company.id))
    if cleaned == "styre":
        pdf_bytes = render_board_dissolution_pdf(
            company=company,
            case=case,
            meeting_place=safe_place,
            chair_name=safe_chair,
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
        meeting_place=safe_place,
        chair_name=safe_chair,
        cosigner_name=safe_cosigner,
    )
    slug = filename_orgnr(company.orgnr, company_id=company.id)
    return f"generalforsamlingsprotokoll-opplosning-{slug}.pdf", pdf_bytes
