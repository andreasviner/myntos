"""Standalone SAF-T year-end readiness assessment (#50)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import and_, func, or_, select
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
)
from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID, OPENING_JOURNAL_ID
from myntos.domain.ledger.models import (
    Company,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.skatt_ekstra._common import ZERO
from myntos.domain.skatt_ekstra.errors import InvalidLiquidationDataError
from myntos.saft.models import FileKind, ImportPurpose, ImportStatus, SaftImport, SaftImportFile
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus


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
    # RF-1086 applies strictly to AS / ASA (aksjonaer/compute.py SUPPORTED_FORMS);
    # non-AS forms (ENK, ANS, DA, FLI, STI, SA, NUF, etc.) cannot file RF-1086.
    rf1086_not_applicable = org_form is not None and org_form not in {"AS", "ASA"}

    # 1. SAF-T import / posted vouchers strictly scoped to ``year``.
    # Restrict the outerjoin to ``FileKind.READ`` rows so ``EXPORT`` archive rows
    # (which store ``year=None``) never satisfy the fallback clause for future years.
    saft_posted_count = int(
        await db.scalar(
            select(func.count(SaftImport.id.distinct()))
            .outerjoin(
                SaftImportFile,
                and_(
                    SaftImportFile.import_id == SaftImport.id,
                    SaftImportFile.kind == FileKind.READ.value,
                ),
            )
            .where(
                SaftImport.company_id == company.id,
                SaftImport.purpose == ImportPurpose.IMPORT.value,
                SaftImport.status == ImportStatus.POSTED.value,
                or_(
                    SaftImportFile.year == year,
                    and_(
                        SaftImportFile.year.is_(None),
                        or_(
                            SaftImport.fra_aar == year,
                            and_(
                                SaftImport.fra_aar.is_not(None),
                                SaftImport.fra_aar <= year,
                                SaftImport.til.is_not(None),
                                SaftImport.til >= date(year, 1, 1),
                            ),
                        ),
                    ),
                ),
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

    # 6. RF-1086 (AS/ASA only)
    rf_filed = False
    rf_has_classes = False
    if not rf1086_not_applicable:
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
            status="not_applicable"
            if rf1086_not_applicable
            else ("done" if rf_filed else "pending"),
            detail=(
                "Gjelder ikke enkeltpersonforetak (ENK)."
                if is_enk
                else (
                    f"Gjelder kun aksjeselskap (AS/ASA), ikke {org_form}."
                    if rf1086_not_applicable
                    else (
                        f"RF-1086 for {year} er bekreftet levert til Skatteetaten."
                        if rf_filed
                        else (
                            "Aksjeklasser er registrert. Send RF-1086 innen 31. januar."
                            if rf_has_classes
                            else f"Registrer aksjeeierbok og lever RF-1086 for {year}."
                        )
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
