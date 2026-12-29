"""Changing a company's first financial year and checking record blockers."""

from __future__ import annotations

from datetime import date

from sqlalchemy import ColumnElement, Select, and_, delete, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.chart import TAX_CODES_BY_CODE
from myntos.domain.ledger.errors import (
    CompanyNotFoundError,
    FirstFinancialYearChangeBlockedError,
    FirstFinancialYearClosedYearError,
    FirstFinancialYearEntriesExistError,
    FirstFinancialYearOpeningExistsError,
    InvalidFirstFinancialYearError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountGrouping,
    AccountOpeningBalance,
    Company,
    FinancialYear,
    Journal,
    Party,
    PartyOpeningBalance,
    PeriodLock,
    PeriodLockEvent,
    TaxCode,
    Transaction,
)
from myntos.saft import codes as saft_codes

from ._common import FIRST_FINANCIAL_YEAR_MAX, FIRST_FINANCIAL_YEAR_MIN, _seeded_tax_rate_valid_from
from .financial_years import _open_financial_year


async def _move_seeded_tax_rates(
    db: AsyncSession,
    company: Company,
    *,
    old_first_year: int,
    new_first_year: int,
    allow_narrow: bool,
) -> None:
    """Adjust seeded VAT rate ``valid_from`` dates when the start year moves.

    Only touches the open-ended seeded rate row for standard VAT codes whose
    rate still matches ``TAX_CODES_BY_CODE`` and whose ``valid_from`` matches
    the old start year (or the 2022 clamp for pre-2022 companies). User-added
    codes and custom historical rates are left untouched, and a row is skipped
    if moving it would overlap or collide with another ``TaxRate`` on the same
    ``TaxCode``.

    ``allow_narrow`` is False when moving earlier with existing entries so a
    legacy pre-2022 company whose seeded rate already started before 2022 never
    loses rate coverage on years it already booked.
    """
    old_start = date(old_first_year, 1, 1)
    tax_codes = list(
        await db.scalars(
            select(TaxCode)
            .where(TaxCode.company_id == company.id)
            .options(selectinload(TaxCode.rates))
        )
    )
    for tax_code in tax_codes:
        seed = TAX_CODES_BY_CODE.get(tax_code.code)
        if seed is None:
            continue
        old_rate_start = _seeded_tax_rate_valid_from(old_first_year, seed.rate)
        new_rate_start = _seeded_tax_rate_valid_from(new_first_year, seed.rate)
        candidates = [
            rate
            for rate in tax_code.rates
            if rate.valid_to is None
            and rate.rate == seed.rate
            and rate.valid_from in {old_start, old_rate_start}
        ]
        if len(candidates) != 1:
            continue
        candidate = candidates[0]
        if candidate.valid_from == new_rate_start:
            continue
        if not allow_narrow and new_rate_start > candidate.valid_from:
            continue
        # Leave custom intervals alone rather than overlapping or colliding with
        # the unique (tax_code_id, valid_from) constraint.
        conflicts = any(
            other.id != candidate.id
            and (other.valid_to is None or other.valid_to >= new_rate_start)
            for other in tax_code.rates
        )
        if conflicts:
            continue
        candidate.valid_from = new_rate_start


async def _find_year_record_blocker(
    db: AsyncSession,
    company_id: int,
    *,
    before_year: int | None,
    old_first_year: int | None = None,
) -> str | None:
    """Return a Norwegian label if any accounting or year-bound record exists.

    When ``before_year`` is ``None``, checks across *all* years to determine
    whether the company's books are completely empty (Case A). When
    ``before_year`` is set, checks whether any record falls in a year strictly
    before ``before_year`` (Case C), so moving ``first_financial_year`` forward
    can never hide or orphan historical records under bokføringsloven.

    Local imports keep the ledger service free of circular imports with
    domain modules that import from :mod:`myntos.domain.ledger.service`.
    """
    from myntos.aarsregnskap.models import AarsregnskapDraft, AarsregnskapFiling
    from myntos.aksjonaer.models import AksjonaerFiling, ShareEvent
    from myntos.amelding.models import AmeldingReconciliation, AmeldingSubmission
    from myntos.domain.anlegg.models import (
        FixedAsset,
        FixedAssetAccountingEvent,
        FixedAssetDepreciation,
        FixedAssetOpening,
    )
    from myntos.domain.arsoppgjor.landbruk_models import (
        FarmCount,
        FarmTaxCard,
        FarmWithdrawal,
    )
    from myntos.domain.arsoppgjor.models import FinancialYearEvent
    from myntos.domain.bank.models import BankStatement
    from myntos.domain.budsjett.models import Budget
    from myntos.domain.faktura.models import DocumentYearSeries, SalesDocument
    from myntos.domain.firmakort.models import CardTransaction
    from myntos.domain.forening.models import DonorGift
    from myntos.domain.fravaer.models import VacationEntitlement
    from myntos.domain.klima.models import ClimateActivityOverride
    from myntos.domain.koblinger.models import CommerceEvent
    from myntos.domain.konsern.models import AdvancedTaxSchedule, IntercompanyElimination
    from myntos.domain.laan.models import CompanyLoanEvent, DividendDecision, DividendPayout
    from myntos.domain.lager.models import StockCount, StockMovement
    from myntos.domain.leverandor.models import (
        SupplierCreditNoteApplication,
        SupplierInvoice,
        SupplierPrepayment,
        SupplierPrepaymentApplication,
    )
    from myntos.domain.lonn.models import FeriepengerAdjustment, NavRefundClaim, PayrollRun
    from myntos.domain.lonn.tax_card_models import EmployeeTaxCard
    from myntos.domain.mva.models import MvaFiling, MvaRetroactiveClaim
    from myntos.domain.periodisering.models import AccrualInstallment, AccrualSchedule
    from myntos.domain.reise.models import TravelClaimItem
    from myntos.domain.skatt_ekstra.models import CustomsDeclaration
    from myntos.domain.verdipapirer.models import (
        FormueValuation,
        OwnedSecurity,
        SecurityTransaction,
    )
    from myntos.saft.models import ImportStatus, SaftImport, SaftImportFile
    from myntos.skattemelding.models import (
        SkattemeldingAttachment,
        SkattemeldingFiling,
        SkattemeldingGrunnlag,
        SkattemeldingValidationJob,
    )

    cutoff = None if before_year is None else date(before_year, 1, 1)

    async def _any(stmt: Select[tuple[int]]) -> bool:
        return bool(await db.scalar(select(exists(stmt))))

    # Vouchers (posted or draft, original or reversal).
    tx_stmt = (
        select(Transaction.id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(Journal.company_id == company_id)
    )
    if before_year is not None and cutoff is not None:
        tx_stmt = tx_stmt.where(
            or_(
                Transaction.financial_year < before_year,
                Transaction.transaction_date < cutoff,
                Transaction.gl_posting_date < cutoff,
            )
        )
    if await _any(tx_stmt):
        return "bilag"

    # Stored opening balances (account and party sub-ledger).
    acc_ib_stmt = (
        select(AccountOpeningBalance.id)
        .join(Account, Account.id == AccountOpeningBalance.account_id)
        .where(Account.company_id == company_id)
    )
    party_ib_stmt = (
        select(PartyOpeningBalance.id)
        .join(Party, Party.id == PartyOpeningBalance.party_id)
        .where(Party.company_id == company_id)
    )
    if before_year is not None:
        acc_ib_stmt = acc_ib_stmt.where(AccountOpeningBalance.financial_year < before_year)
        party_ib_stmt = party_ib_stmt.where(PartyOpeningBalance.financial_year < before_year)
    if await _any(acc_ib_stmt) or await _any(party_ib_stmt):
        return "inngående balanse"

    # Year-keyed tables checked uniformly against company_id (and < before_year).
    year_checks: list[tuple[str, ColumnElement[bool], ColumnElement[bool] | None]] = [
        (
            "årsavslutningshendelser",
            FinancialYearEvent.company_id == company_id,
            None if before_year is None else FinancialYearEvent.financial_year < before_year,
        ),
        (
            "periodelåser",
            PeriodLock.company_id == company_id,
            None if before_year is None else PeriodLock.year < before_year,
        ),
        (
            "periodelåser",
            PeriodLockEvent.company_id == company_id,
            None if before_year is None else PeriodLockEvent.year < before_year,
        ),
        (
            "anleggsmidler",
            FixedAssetOpening.company_id == company_id,
            None if before_year is None else FixedAssetOpening.year < before_year,
        ),
        (
            "anleggsmidler",
            FixedAssetDepreciation.company_id == company_id,
            None if before_year is None else FixedAssetDepreciation.year < before_year,
        ),
        (
            "anleggsmidler",
            FixedAssetAccountingEvent.company_id == company_id,
            None if before_year is None else FixedAssetAccountingEvent.period_year < before_year,
        ),
        (
            "MVA-meldinger",
            MvaFiling.company_id == company_id,
            None if before_year is None else MvaFiling.year < before_year,
        ),
        (
            "skattemeldinger",
            SkattemeldingFiling.company_id == company_id,
            None if before_year is None else SkattemeldingFiling.year < before_year,
        ),
        (
            "skattemeldinger",
            SkattemeldingAttachment.company_id == company_id,
            None if before_year is None else SkattemeldingAttachment.year < before_year,
        ),
        (
            "skattemeldinger",
            SkattemeldingValidationJob.company_id == company_id,
            None if before_year is None else SkattemeldingValidationJob.year < before_year,
        ),
        (
            "skattemeldinger",
            SkattemeldingGrunnlag.company_id == company_id,
            None if before_year is None else SkattemeldingGrunnlag.year < before_year,
        ),
        (
            "årsregnskap",
            AarsregnskapDraft.company_id == company_id,
            None if before_year is None else AarsregnskapDraft.year < before_year,
        ),
        (
            "årsregnskap",
            AarsregnskapFiling.company_id == company_id,
            None if before_year is None else AarsregnskapFiling.year < before_year,
        ),
        (
            "aksjonærregisteroppgaver",
            AksjonaerFiling.company_id == company_id,
            None if before_year is None else AksjonaerFiling.year < before_year,
        ),
        (
            "a-meldinger eller lønnskjøringer",
            AmeldingSubmission.company_id == company_id,
            None if before_year is None else AmeldingSubmission.year < before_year,
        ),
        (
            "a-meldinger eller lønnskjøringer",
            AmeldingReconciliation.company_id == company_id,
            None if before_year is None else AmeldingReconciliation.year < before_year,
        ),
        (
            "a-meldinger eller lønnskjøringer",
            PayrollRun.company_id == company_id,
            None if before_year is None else PayrollRun.year < before_year,
        ),
        (
            "a-meldinger eller lønnskjøringer",
            FeriepengerAdjustment.company_id == company_id,
            None if before_year is None else FeriepengerAdjustment.year < before_year,
        ),
        (
            "feriedager",
            VacationEntitlement.company_id == company_id,
            None if before_year is None else VacationEntitlement.year < before_year,
        ),
        (
            "budsjett",
            Budget.company_id == company_id,
            None if before_year is None else Budget.financial_year < before_year,
        ),
        (
            "periodiseringer",
            AccrualSchedule.company_id == company_id,
            None if before_year is None else AccrualSchedule.start_year < before_year,
        ),
        (
            "periodiseringer",
            AccrualInstallment.company_id == company_id,
            None if before_year is None else AccrualInstallment.period_year < before_year,
        ),
        (
            "utbyttevedtak",
            DividendDecision.company_id == company_id,
            None if before_year is None else DividendDecision.fiscal_year < before_year,
        ),
        (
            "landbruksoppgaver",
            FarmCount.company_id == company_id,
            None if before_year is None else FarmCount.financial_year < before_year,
        ),
        (
            "landbruksoppgaver",
            FarmWithdrawal.company_id == company_id,
            None if before_year is None else FarmWithdrawal.financial_year < before_year,
        ),
        (
            "landbruksoppgaver",
            FarmTaxCard.company_id == company_id,
            None if before_year is None else FarmTaxCard.financial_year < before_year,
        ),
        (
            "klimaregnskap",
            ClimateActivityOverride.company_id == company_id,
            None if before_year is None else ClimateActivityOverride.financial_year < before_year,
        ),
        (
            "konsern- eller skatteberegninger",
            IntercompanyElimination.company_id == company_id,
            None if before_year is None else IntercompanyElimination.financial_year < before_year,
        ),
        (
            "konsern- eller skatteberegninger",
            AdvancedTaxSchedule.company_id == company_id,
            None if before_year is None else AdvancedTaxSchedule.financial_year < before_year,
        ),
        (
            "formuesverdier",
            FormueValuation.company_id == company_id,
            None if before_year is None else FormueValuation.tax_year < before_year,
        ),
        (
            "fakturanummerserier",
            DocumentYearSeries.company_id == company_id,
            None if before_year is None else DocumentYearSeries.year < before_year,
        ),
        (
            "skattekort",
            EmployeeTaxCard.company_id == company_id,
            None if before_year is None else EmployeeTaxCard.year < before_year,
        ),
    ]
    for label, company_cond, year_cond in year_checks:
        cond = company_cond if year_cond is None else and_(company_cond, year_cond)
        if await db.scalar(select(exists().where(cond))):
            return label

    # Fixed assets: assets bought in the trimmed years, disposed before cutoff,
    # or carrying an opening_year before cutoff block trimming those years.
    if before_year is None:
        if await db.scalar(select(exists().where(FixedAsset.company_id == company_id))):
            return "anleggsmidler"
    elif cutoff is not None:
        asset_conds: list[ColumnElement[bool]] = [
            and_(FixedAsset.opening_year.is_not(None), FixedAsset.opening_year < before_year),
            and_(FixedAsset.disposed_on.is_not(None), FixedAsset.disposed_on < cutoff),
        ]
        if old_first_year is not None:
            asset_conds.append(
                and_(
                    FixedAsset.opening_year.is_(None),
                    FixedAsset.acquired_on >= date(old_first_year, 1, 1),
                    FixedAsset.acquired_on < cutoff,
                )
            )
        else:
            asset_conds.append(
                and_(FixedAsset.opening_year.is_(None), FixedAsset.acquired_on < cutoff)
            )
        if await db.scalar(
            select(exists().where(FixedAsset.company_id == company_id, or_(*asset_conds)))
        ):
            return "anleggsmidler"

    # Owned securities: mirror FixedAsset rules so holdings acquired in the
    # trimmed years or disposed before cutoff are never orphaned.
    if before_year is None:
        if await db.scalar(select(exists().where(OwnedSecurity.company_id == company_id))):
            return "verdipapirer"
    elif cutoff is not None:
        sec_conds: list[ColumnElement[bool]] = [
            and_(OwnedSecurity.disposed_on.is_not(None), OwnedSecurity.disposed_on < cutoff),
        ]
        if old_first_year is not None:
            sec_conds.append(
                and_(
                    OwnedSecurity.acquired_on.is_not(None),
                    OwnedSecurity.acquired_on >= date(old_first_year, 1, 1),
                    OwnedSecurity.acquired_on < cutoff,
                )
            )
        else:
            sec_conds.append(
                and_(OwnedSecurity.acquired_on.is_not(None), OwnedSecurity.acquired_on < cutoff)
            )
        if await db.scalar(
            select(exists().where(OwnedSecurity.company_id == company_id, or_(*sec_conds)))
        ):
            return "verdipapirer"

    # Date-keyed operational documents that belong to a financial year.
    if cutoff is None:
        date_checks: list[tuple[str, ColumnElement[bool]]] = [
            (
                "salgsdokumenter",
                and_(SalesDocument.company_id == company_id, SalesDocument.issue_date.is_not(None)),
            ),
            ("leverandørfakturaer", SupplierInvoice.company_id == company_id),
            ("leverandørforskudd", SupplierPrepayment.company_id == company_id),
            ("leverandørforskudd", SupplierPrepaymentApplication.company_id == company_id),
            ("leverandørfakturaer", SupplierCreditNoteApplication.company_id == company_id),
            ("bankutskrifter", BankStatement.company_id == company_id),
            ("firmakorttransaksjoner", CardTransaction.company_id == company_id),
            ("reiseregninger", TravelClaimItem.company_id == company_id),
            ("NAV-refusjoner", NavRefundClaim.company_id == company_id),
            ("varetellinger", StockCount.company_id == company_id),
            ("lagerbevegelser", StockMovement.company_id == company_id),
            ("tolldeklarasjoner", CustomsDeclaration.company_id == company_id),
            ("MVA-meldinger", MvaRetroactiveClaim.company_id == company_id),
            ("gaver (gaveinnberetning)", DonorGift.company_id == company_id),
            ("aksjonærhendelser", ShareEvent.company_id == company_id),
            ("lånehendelser", CompanyLoanEvent.company_id == company_id),
            ("utbytteutbetalinger", DividendPayout.company_id == company_id),
            ("verdipapirtransaksjoner", SecurityTransaction.company_id == company_id),
            ("handelshendelser", CommerceEvent.company_id == company_id),
        ]
    else:
        date_checks = [
            (
                "salgsdokumenter",
                and_(SalesDocument.company_id == company_id, SalesDocument.issue_date < cutoff),
            ),
            (
                "leverandørfakturaer",
                and_(
                    SupplierInvoice.company_id == company_id,
                    SupplierInvoice.invoice_date < cutoff,
                ),
            ),
            (
                "leverandørforskudd",
                and_(
                    SupplierPrepayment.company_id == company_id,
                    SupplierPrepayment.payment_date < cutoff,
                ),
            ),
            (
                "leverandørforskudd",
                and_(
                    SupplierPrepaymentApplication.company_id == company_id,
                    SupplierPrepaymentApplication.applied_date < cutoff,
                ),
            ),
            (
                "leverandørfakturaer",
                and_(
                    SupplierCreditNoteApplication.company_id == company_id,
                    SupplierCreditNoteApplication.applied_date < cutoff,
                ),
            ),
            (
                "bankutskrifter",
                and_(BankStatement.company_id == company_id, BankStatement.from_date < cutoff),
            ),
            (
                "firmakorttransaksjoner",
                and_(CardTransaction.company_id == company_id, CardTransaction.tx_date < cutoff),
            ),
            (
                "reiseregninger",
                and_(
                    TravelClaimItem.company_id == company_id,
                    TravelClaimItem.occurred_on < cutoff,
                ),
            ),
            (
                "NAV-refusjoner",
                and_(
                    NavRefundClaim.company_id == company_id,
                    or_(
                        NavRefundClaim.booked_date < cutoff,
                        NavRefundClaim.period_from < cutoff,
                    ),
                ),
            ),
            (
                "varetellinger",
                and_(StockCount.company_id == company_id, StockCount.counted_on < cutoff),
            ),
            (
                "lagerbevegelser",
                and_(StockMovement.company_id == company_id, StockMovement.moved_on < cutoff),
            ),
            (
                "tolldeklarasjoner",
                and_(
                    CustomsDeclaration.company_id == company_id,
                    CustomsDeclaration.declaration_date < cutoff,
                ),
            ),
            (
                "MVA-meldinger",
                and_(
                    MvaRetroactiveClaim.company_id == company_id,
                    MvaRetroactiveClaim.occurred_on < cutoff,
                ),
            ),
            (
                "gaver (gaveinnberetning)",
                and_(DonorGift.company_id == company_id, DonorGift.gift_date < cutoff),
            ),
            (
                "aksjonærhendelser",
                and_(ShareEvent.company_id == company_id, ShareEvent.event_date < cutoff),
            ),
            (
                "lånehendelser",
                and_(
                    CompanyLoanEvent.company_id == company_id, CompanyLoanEvent.event_date < cutoff
                ),
            ),
            (
                "utbytteutbetalinger",
                and_(DividendPayout.company_id == company_id, DividendPayout.paid_on < cutoff),
            ),
            (
                "verdipapirtransaksjoner",
                and_(
                    SecurityTransaction.company_id == company_id,
                    SecurityTransaction.event_date < cutoff,
                ),
            ),
            (
                "handelshendelser",
                and_(CommerceEvent.company_id == company_id, CommerceEvent.event_date < cutoff),
            ),
        ]
    for label, cond in date_checks:
        if await db.scalar(select(exists().where(cond))):
            return label

    # Completed SAF-T imports that brought in historical years.
    saft_stmt = (
        select(SaftImportFile.id)
        .join(SaftImport, SaftImport.id == SaftImportFile.import_id)
        .where(
            SaftImport.company_id == company_id,
            SaftImport.status == ImportStatus.POSTED.value,
        )
    )
    if before_year is not None:
        saft_stmt = saft_stmt.where(SaftImportFile.year < before_year)
    if await _any(saft_stmt):
        return "SAF-T-innlesing"

    return None


async def change_first_financial_year(
    db: AsyncSession,
    *,
    company: Company,
    new_year: int,
) -> int:
    """Safely move a company's first financial year in Myntos.

    Enforces Norwegian bookkeeping integrity (bokføringsloven):

    - **Bounds & no-op:** ``2000 <= new_year <= 2100``; returning cleanly when
      ``new_year`` already equals the current first year. Refuses moving past
      ``company.wound_up_on.year`` or while a SAF-T import is running.
    - **Case A, completely empty books** (moving earlier or later): replaces
      the empty year set cleanly with ``new_year``, rebuilds ``AccountGrouping``
      rows for ``new_year`` (preserving user choices when valid), and moves
      seeded ``Account.created_date`` and seeded ``TaxRate.valid_from`` (clamping
      positive seeded VAT rates to 2022-01-01).
    - **Case B, moving earlier when books have entries:** allowed only when no
      financial year is closed, no standing opening balance exists (the user
      must withdraw it explicitly first), and no fixed asset opening values sit
      on the old start year. Opens missing years ``new_year .. old_first - 1``
      with groupings, and moves seeded accounts and rates backwards (with
      positive seeded VAT rates clamped to 2022-01-01).
    - **Case C, moving later when books have entries:** refused if any year
      ``< new_year`` is closed or holds any accounting or year-bound record.
      Allowed when trimming leading completely empty open years ``< new_year``,
      ensuring ``new_year`` exists and advancing seeded accounts and rates.
    """
    if new_year < FIRST_FINANCIAL_YEAR_MIN or new_year > FIRST_FINANCIAL_YEAR_MAX:
        raise InvalidFirstFinancialYearError(
            f"første regnskapsår må være mellom {FIRST_FINANCIAL_YEAR_MIN} og "
            f"{FIRST_FINANCIAL_YEAR_MAX}"
        )

    # Canonical lock order: Company -> FinancialYear (ASC) so concurrent
    # post_opening or voucher postings (FinancialYear FOR SHARE) cannot land
    # in a financial year being deleted or shifted. Also guard against mutating
    # a closed company and reload wound_up_on under the lock.
    locked_company_id = await db.scalar(
        select(Company.id)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
    )
    if locked_company_id is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    await db.refresh(company, attribute_names=["wound_up_on"])

    years = list(
        await db.scalars(
            select(FinancialYear)
            .where(FinancialYear.company_id == company.id)
            .order_by(FinancialYear.year.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if not years:
        if company.wound_up_on is not None and new_year > company.wound_up_on.year:
            raise FirstFinancialYearChangeBlockedError(
                f"selskapet er oppløst {company.wound_up_on:%d.%m.%Y}, så første regnskapsår "
                f"kan ikke settes etter {company.wound_up_on.year}"
            )
        await _open_financial_year(db, company, new_year)
        return new_year

    old_first_year = years[0].year
    if new_year == old_first_year:
        return old_first_year

    if company.wound_up_on is not None and new_year > company.wound_up_on.year:
        raise FirstFinancialYearChangeBlockedError(
            f"selskapet er oppløst {company.wound_up_on:%d.%m.%Y}, så første regnskapsår "
            f"kan ikke settes etter {company.wound_up_on.year}"
        )

    from myntos.saft.models import ImportStatus, SaftImport

    if await db.scalar(
        select(
            exists().where(
                SaftImport.company_id == company.id,
                SaftImport.status.in_((ImportStatus.READING.value, ImportStatus.POSTING.value)),
            )
        )
    ):
        raise FirstFinancialYearChangeBlockedError(
            "det pågår en SAF-T-innlesing for selskapet; vent til den er ferdig før du endrer "
            "første regnskapsår"
        )

    old_start = date(old_first_year, 1, 1)
    new_start = date(new_year, 1, 1)
    closed_years = [fy.year for fy in years if fy.closed_at is not None]

    # Case A: completely empty books (no closed years, no year-bound records anywhere).
    if (
        not closed_years
        and await _find_year_record_blocker(db, company.id, before_year=None) is None
    ):
        accounts = list(await db.scalars(select(Account).where(Account.company_id == company.id)))
        account_ids = [account.id for account in accounts]
        # Snapshot latest grouping per account (preferring user-chosen rows)
        # into detached instances before bulk-deleting the empty years' rows.
        saved_groupings: dict[int, AccountGrouping] = {}
        if account_ids:
            for grouping in await db.scalars(
                select(AccountGrouping)
                .where(AccountGrouping.account_id.in_(account_ids))
                .order_by(AccountGrouping.financial_year)
            ):
                prior = saved_groupings.get(grouping.account_id)
                if prior is None or grouping.chosen_at is not None or prior.chosen_at is None:
                    saved_groupings[grouping.account_id] = AccountGrouping(
                        account_id=grouping.account_id,
                        financial_year=grouping.financial_year,
                        grouping_category=grouping.grouping_category,
                        grouping_code=grouping.grouping_code,
                        chosen_at=grouping.chosen_at,
                        chosen_by_user_id=grouping.chosen_by_user_id,
                    )
            await db.execute(
                delete(AccountGrouping).where(AccountGrouping.account_id.in_(account_ids))
            )

        target_fy = next((fy for fy in years if fy.year == new_year), None)
        if target_fy is not None:
            for fy in years:
                if fy.id != target_fy.id:
                    await db.delete(fy)
            target_fy.start_date = new_start
            target_fy.end_date = date(new_year, 12, 31)
        else:
            keeper = years[0]
            for fy in years[1:]:
                await db.delete(fy)
            await db.flush()
            keeper.year = new_year
            keeper.start_date = new_start
            keeper.end_date = date(new_year, 12, 31)
        await db.flush()

        for account in accounts:
            prev = saved_groupings.get(account.id)
            if prev is not None and not saft_codes.is_choosable_grouping(
                new_year, prev.grouping_category, prev.grouping_code
            ):
                prev = None
            db.add(kontoplan.grouping_for_new_year(account, prev, new_year))
            if account.created_date == old_start:
                account.created_date = new_start

        await _move_seeded_tax_rates(
            db,
            company,
            old_first_year=old_first_year,
            new_first_year=new_year,
            allow_narrow=True,
        )
        await db.flush()
        return new_year

    # Case B: moving earlier when books already have entries.
    if new_year < old_first_year:
        if closed_years:
            years_text = ", ".join(str(year) for year in closed_years)
            raise FirstFinancialYearClosedYearError(
                f"kan ikke flytte første regnskapsår til {new_year} mens regnskapsår er avsluttet "
                f"({years_text}). Gjenåpne avsluttede år under Årsavslutning først."
            )

        from myntos.domain.arsoppgjor import opening as opening_service

        has_stored_ib = await db.scalar(
            select(
                exists(
                    select(AccountOpeningBalance.id)
                    .join(Account, Account.id == AccountOpeningBalance.account_id)
                    .where(Account.company_id == company.id)
                )
            )
        ) or await db.scalar(
            select(
                exists(
                    select(PartyOpeningBalance.id)
                    .join(Party, Party.id == PartyOpeningBalance.party_id)
                    .where(Party.company_id == company.id)
                )
            )
        )
        if await opening_service.has_opening(db, company) or has_stored_ib:
            raise FirstFinancialYearOpeningExistsError(
                f"kan ikke flytte første regnskapsår til {new_year} så lenge det finnes en "
                f"inngående balanse i {old_first_year}. Trekk den tilbake på Inngående balanse "
                "først, og endre deretter oppstartsåret."
            )

        from myntos.domain.anlegg.models import FixedAsset, FixedAssetOpening

        has_asset_opening = await db.scalar(
            select(
                exists().where(
                    FixedAssetOpening.company_id == company.id,
                    FixedAssetOpening.year > new_year,
                )
            )
        ) or await db.scalar(
            select(
                exists().where(
                    FixedAsset.company_id == company.id,
                    or_(
                        and_(
                            FixedAsset.opening_year.is_not(None),
                            FixedAsset.opening_year > new_year,
                        ),
                        and_(
                            FixedAsset.opening_year.is_(None),
                            FixedAsset.acquired_on >= new_start,
                            FixedAsset.acquired_on < old_start,
                        ),
                    ),
                )
            )
        )
        if has_asset_opening:
            raise FirstFinancialYearOpeningExistsError(
                f"kan ikke flytte første regnskapsår til {new_year} fordi anleggsregisteret har "
                f"inngående saldoverdier eller eiendeler knyttet til {old_first_year} eller "
                "mellomliggende år. Rydd opp i anleggsregisteret på Anlegg først."
            )

        for account in await db.scalars(
            select(Account).where(
                Account.company_id == company.id, Account.created_date == old_start
            )
        ):
            account.created_date = new_start
        await _move_seeded_tax_rates(
            db,
            company,
            old_first_year=old_first_year,
            new_first_year=new_year,
            allow_narrow=False,
        )
        for year in range(new_year, old_first_year):
            await _open_financial_year(db, company, year)
        await db.flush()
        return new_year

    # Case C: moving later when books already have entries.
    closed_before = [fy.year for fy in years if fy.year < new_year and fy.closed_at is not None]
    if closed_before:
        years_text = ", ".join(str(year) for year in closed_before)
        raise FirstFinancialYearClosedYearError(
            f"kan ikke flytte første regnskapsår til {new_year} fordi tidligere regnskapsår er "
            f"avsluttet ({years_text})"
        )

    blocker = await _find_year_record_blocker(
        db, company.id, before_year=new_year, old_first_year=old_first_year
    )
    if blocker is not None:
        raise FirstFinancialYearEntriesExistError(
            f"kan ikke flytte første regnskapsår til {new_year} fordi det allerede finnes "
            f"{blocker} før {new_year}"
        )

    # Open ``new_year`` BEFORE deleting trimmed ``< new_year`` rows so
    # user-chosen and custom-account SAF-T groupings inherit cleanly.
    if not any(fy.year == new_year for fy in years):
        await _open_financial_year(db, company, new_year)

    account_ids = list(await db.scalars(select(Account.id).where(Account.company_id == company.id)))
    if account_ids:
        await db.execute(
            delete(AccountGrouping).where(
                AccountGrouping.account_id.in_(account_ids),
                AccountGrouping.financial_year < new_year,
            )
        )
    for fy in years:
        if fy.year < new_year:
            await db.delete(fy)
    await db.flush()

    for account in await db.scalars(
        select(Account).where(Account.company_id == company.id, Account.created_date == old_start)
    ):
        account.created_date = new_start
    await _move_seeded_tax_rates(
        db,
        company,
        old_first_year=old_first_year,
        new_first_year=new_year,
        allow_narrow=True,
    )
    await db.flush()
    return new_year
