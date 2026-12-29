"""Retention and audit-attribution predicates for GDPR account erasure and company closure.

Split out of :mod:`myntos.domain.identity.erasure` so the table-level checks
for statutory retention (:func:`has_books`) and audit-trail attribution
(:func:`is_named_by_records`) stay modular and easy to audit alongside
:mod:`myntos.domain.identity.closure`. Both functions are re-exported from
:mod:`myntos.domain.identity.erasure`.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap.models import AarsregnskapDraft, AarsregnskapFiling
from myntos.aksjonaer.models import AksjonaerFiling, ShareClass, ShareEvent, Shareholder
from myntos.amelding.models import AmeldingReconciliation, AmeldingSubmission
from myntos.domain.anlegg.models import (
    FixedAsset,
    FixedAssetAccountingEvent,
    FixedAssetOpening,
)
from myntos.domain.arsoppgjor.landbruk_models import FarmCount, FarmTaxCard, FarmWithdrawal
from myntos.domain.arsoppgjor.models import FinancialYearEvent
from myntos.domain.attestering.models import AttesteringRequest, AttesteringStep
from myntos.domain.avtaler.models import CompanyContract
from myntos.domain.bank.models import (
    BankLineTransferPair,
    BankLineVoucherMatch,
    BankStatementFile,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import (
    BankPaymentFeeEntry,
    BankPaymentInstruction,
    BankVoucherSplitLine,
    OcrImportFile,
    PaymentBatch,
)
from myntos.domain.bilag.models import Attachment
from myntos.domain.byraa.models import AmlKycCheck, EngagementLetter
from myntos.domain.data_sharing.models import DataSharingChoice, DataSharingLevel
from myntos.domain.faktura.models import InvoiceReminder, RecurringInvoice, SalesDocument
from myntos.domain.firmakort.models import CardTransaction
from myntos.domain.forening.models import DonorGift
from myntos.domain.fravaer.models import (
    InntektsmeldingDraft,
    NavForespoersel,
    NavSykmelding,
)
from myntos.domain.koblinger.models import CommerceEvent
from myntos.domain.konsern.models import AdvancedTaxSchedule, IntercompanyElimination
from myntos.domain.laan.models import (
    CompanyLoan,
    CompanyLoanEvent,
    DividendDecision,
    DividendPayout,
)
from myntos.domain.lager.models import StockCount, StockMovement
from myntos.domain.ledger.models import (
    Account,
    AccountGrouping,
    AccountOpeningBalance,
    Company,
    Journal,
    Party,
    PartyOpeningBalance,
    PeriodLock,
    PeriodLockEvent,
    Transaction,
)
from myntos.domain.leverandor.models import (
    SupplierCreditNoteApplication,
    SupplierInvoice,
    SupplierPrepayment,
    SupplierPrepaymentApplication,
)
from myntos.domain.lonn.models import (
    Employee,
    FeriepengerAdjustment,
    NavRefundClaim,
    PayrollRun,
)
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.mva.models import MvaFiling, MvaFilingElsewhere
from myntos.domain.peppol.models import PeppolIncomingDocument
from myntos.domain.periodisering.models import AccrualSchedule
from myntos.domain.reise.models import TravelClaim
from myntos.domain.skatt_ekstra.models import CustomsDeclaration, LiquidationCase
from myntos.domain.verdipapirer.models import (
    FormueValuation,
    OwnedSecurity,
    SecurityTransaction,
)
from myntos.saft.models import ImportedDocument, SaftImport
from myntos.skattemelding.models import (
    SkattemeldingAttachment,
    SkattemeldingFiling,
    SkattemeldingGrunnlag,
)


async def has_books(db: AsyncSession, company_id: int) -> bool:
    """Whether anything has been entered in these books that must be kept.

    Broad on purpose. A voucher and a bilag are the obvious ones; an issued or
    even a draft salgsdokument, an MVA or skattemelding filing, a party, an opening balance, an
    imported bank statement and a closed year are also somebody's bookkeeping,
    and deleting books that held any of them would need a judgement about which
    ones mattered. A company with none of
    them holds only what setup seeded (the chart, the VAT codes, the register
    snapshot, bank accounts), which nobody is obliged to keep.

    Deleting a company asks the same question (myntos.domain.identity.closure),
    because it is the same question: whether there is anything to keep.
    """
    checks = (
        exists().where(Journal.company_id == company_id, Transaction.journal_id == Journal.id),
        exists().where(Attachment.company_id == company_id),
        exists().where(SalesDocument.company_id == company_id),
        exists().where(SupplierInvoice.company_id == company_id),
        exists().where(SupplierPrepayment.company_id == company_id),
        exists().where(MvaFiling.company_id == company_id),
        exists().where(SkattemeldingFiling.company_id == company_id),
        exists().where(Party.company_id == company_id),
        exists().where(
            Account.company_id == company_id, AccountOpeningBalance.account_id == Account.id
        ),
        exists().where(Party.company_id == company_id, PartyOpeningBalance.party_id == Party.id),
        # An imported bank statement is archived primary documentation, and a
        # closed or reopened year or locked period is a record of what was done to the books.
        exists().where(BankStatementFile.company_id == company_id),
        exists().where(FinancialYearEvent.company_id == company_id),
        exists().where(PeriodLockEvent.company_id == company_id),
        exists().where(PeriodLock.company_id == company_id),
        # Received EHF invoices and emailed bilag are archived primary documentation (§ 13).
        # Unconfirmed HTML-only emails quarantined in Søppelpost (30-day auto-purge)
        # are not accounting records and must not lock an empty company into 5-year retention.
        exists().where(PeppolIncomingDocument.company_id == company_id),
        exists().where(
            IncomingMailDocument.company_id == company_id,
            IncomingMailDocument.status != MailDocumentStatus.SPAM,
        ),
        # Aksjeeierbok (aksjeloven § 4-5) and RF-1086 filings are statutory company records.
        exists().where(ShareClass.company_id == company_id),
        exists().where(Shareholder.company_id == company_id),
        exists().where(AksjonaerFiling.company_id == company_id),
        # Annual accounts (regnskapsloven § 3-1) and RR-0002 filings are statutory records.
        exists().where(AarsregnskapDraft.company_id == company_id),
        exists().where(AarsregnskapFiling.company_id == company_id),
        exists().where(SkattemeldingGrunnlag.company_id == company_id),
        # Accrual schedules document planned and posted periodisering allocations.
        exists().where(AccrualSchedule.company_id == company_id),
        # Recurring invoice templates reference a customer party and billing terms.
        exists().where(RecurringInvoice.company_id == company_id),
        # Travel claims, employee outlays and ENK kjørebok are primary expense documentation (§ 13).
        exists().where(TravelClaim.company_id == company_id),
        # Purchase and expense approval requests are part of internal financial control history.
        exists().where(AttesteringRequest.company_id == company_id),
        # Payroll employees, runs, and A-melding filings are statutory records (§ 13).
        exists().where(Employee.company_id == company_id),
        exists().where(PayrollRun.company_id == company_id),
        exists().where(NavRefundClaim.company_id == company_id),
        exists().where(FeriepengerAdjustment.company_id == company_id),
        exists().where(AmeldingSubmission.company_id == company_id),
        exists().where(AmeldingReconciliation.company_id == company_id),
        # Registered company loans, loan events, and AS dividend decisions/payouts.
        exists().where(CompanyLoan.company_id == company_id),
        exists().where(CompanyLoanEvent.company_id == company_id),
        exists().where(DividendDecision.company_id == company_id),
        exists().where(DividendPayout.company_id == company_id),
        # Securities transactions backed by VERD vouchers (§ 13).
        exists().where(SecurityTransaction.company_id == company_id),
        # Payment batches, OCR/camt.054 files, migrated documents, and tax attachments (§ 13).
        exists().where(PaymentBatch.company_id == company_id),
        exists().where(OcrImportFile.company_id == company_id),
        exists().where(ImportedDocument.company_id == company_id),
        exists().where(SkattemeldingAttachment.company_id == company_id),
        # Statutory stocktake count lists (bokføringsforskriften § 6-1, immutable even
        # when variance is zero), inventory movements, and imported customs declarations.
        exists().where(StockCount.company_id == company_id),
        exists().where(StockMovement.company_id == company_id),
        exists().where(CustomsDeclaration.company_id == company_id),
        # Bureau AML/KYC assessments (hvitvaskingsloven § 30, 5-year retention) and
        # engagement letters (regnskapsførerloven § 4-1).
        exists().where(AmlKycCheck.company_id == company_id),
        exists().where(EngagementLetter.company_id == company_id),
        # Fixed asset register, agricultural schedules, securities and wealth valuations.
        exists().where(FixedAsset.company_id == company_id),
        exists().where(FixedAssetOpening.company_id == company_id),
        exists().where(FixedAssetAccountingEvent.company_id == company_id),
        exists().where(FarmCount.company_id == company_id),
        exists().where(FarmWithdrawal.company_id == company_id),
        exists().where(FarmTaxCard.company_id == company_id),
        exists().where(OwnedSecurity.company_id == company_id),
        exists().where(FormueValuation.company_id == company_id),
        # Historical commerce events, imported card statements, outgoing bank payments,
        # statutory donor gift receipts, registered contracts, NAV notices, liquidation
        # cases, and group/deferred tax schedules.
        exists().where(CommerceEvent.company_id == company_id),
        exists().where(CardTransaction.company_id == company_id),
        exists().where(BankPaymentInstruction.company_id == company_id),
        exists().where(BankPaymentFeeEntry.company_id == company_id),
        exists().where(DonorGift.company_id == company_id),
        exists().where(CompanyContract.company_id == company_id),
        exists().where(NavSykmelding.company_id == company_id),
        exists().where(NavForespoersel.company_id == company_id),
        exists().where(LiquidationCase.company_id == company_id),
        exists().where(IntercompanyElimination.company_id == company_id),
        exists().where(AdvancedTaxSchedule.company_id == company_id),
    )
    for check in checks:
        if await db.scalar(select(check)):
            return True
    return False


async def is_named_by_records(
    db: AsyncSession,
    user_id: int,
    *,
    exclude_company_ids: frozenset[int] = frozenset(),
) -> bool:
    """Whether anything the books keep still points at this account.

    Across every company, not only the ones the person is on today: somebody
    removed from a client's books last year still entered the vouchers they
    entered, and those still need their name. Shared with
    :mod:`myntos.domain.identity.pruning` so tombstone expiry asks the exact
    same question erasure does.

    When planning account erasure, ``exclude_company_ids`` omits companies that
    will be deleted outright with the account (e.g. sole-owned test companies)
    so ``plan_erasure`` predicts the exact ``keeps_name`` outcome that
    ``erase_account`` will deliver.
    """

    def _for_company(model: Any, *conds: Any) -> Any:
        if not exclude_company_ids:
            return exists().where(*conds)
        return exists().where(*conds, model.company_id.not_in(exclude_company_ids))

    tx_check = (
        exists().where(
            Transaction.created_by_user_id == user_id,
            Journal.id == Transaction.journal_id,
            Journal.company_id.not_in(exclude_company_ids),
        )
        if exclude_company_ids
        else exists().where(Transaction.created_by_user_id == user_id)
    )
    mva_elsewhere_check = (
        exists().where(
            MvaFilingElsewhere.withdrawn_by_user_id == user_id,
            MvaFiling.id == MvaFilingElsewhere.filing_id,
            MvaFiling.company_id.not_in(exclude_company_ids),
        )
        if exclude_company_ids
        else exists().where(MvaFilingElsewhere.withdrawn_by_user_id == user_id)
    )
    company_check = (
        exists().where(
            Company.verified_by_user_id == user_id,
            Company.id.not_in(exclude_company_ids),
        )
        if exclude_company_ids
        else exists().where(Company.verified_by_user_id == user_id)
    )
    grouping_check = (
        exists().where(
            AccountGrouping.chosen_by_user_id == user_id,
            Account.id == AccountGrouping.account_id,
            Account.company_id.not_in(exclude_company_ids),
        )
        if exclude_company_ids
        else exists().where(AccountGrouping.chosen_by_user_id == user_id)
    )

    checks = (
        tx_check,
        _for_company(SupplierInvoice, SupplierInvoice.created_by_user_id == user_id),
        _for_company(SupplierPrepayment, SupplierPrepayment.created_by_user_id == user_id),
        _for_company(
            SupplierPrepaymentApplication,
            SupplierPrepaymentApplication.created_by_user_id == user_id,
        ),
        _for_company(
            SupplierCreditNoteApplication,
            SupplierCreditNoteApplication.created_by_user_id == user_id,
        ),
        _for_company(
            Attachment,
            or_(
                Attachment.uploaded_by_user_id == user_id,
                Attachment.removed_by_user_id == user_id,
            ),
        ),
        _for_company(
            MvaFiling,
            or_(MvaFiling.created_by_user_id == user_id, MvaFiling.submitted_by_user_id == user_id),
        ),
        _for_company(
            SkattemeldingFiling,
            or_(
                SkattemeldingFiling.created_by_user_id == user_id,
                SkattemeldingFiling.submitted_by_user_id == user_id,
            ),
        ),
        mva_elsewhere_check,
        company_check,
        _for_company(BankStatementFile, BankStatementFile.uploaded_by_user_id == user_id),
        _for_company(BankStatementLine, BankStatementLine.matched_by_user_id == user_id),
        _for_company(BankLineVoucherMatch, BankLineVoucherMatch.matched_by_user_id == user_id),
        _for_company(BankVoucherSplitLine, BankVoucherSplitLine.matched_by_user_id == user_id),
        _for_company(BankLineTransferPair, BankLineTransferPair.matched_by_user_id == user_id),
        _for_company(
            PaymentBatch,
            or_(
                PaymentBatch.created_by_user_id == user_id,
                PaymentBatch.approved_by_user_id == user_id,
                PaymentBatch.second_approved_by_user_id == user_id,
                PaymentBatch.exported_by_user_id == user_id,
            ),
        ),
        _for_company(
            BankPaymentInstruction,
            BankPaymentInstruction.created_by_user_id == user_id,
        ),
        _for_company(
            OcrImportFile,
            or_(
                OcrImportFile.uploaded_by_user_id == user_id,
                OcrImportFile.settled_by_user_id == user_id,
            ),
        ),
        _for_company(CustomsDeclaration, CustomsDeclaration.created_by_user_id == user_id),
        _for_company(AmlKycCheck, AmlKycCheck.reviewed_by_user_id == user_id),
        _for_company(InntektsmeldingDraft, InntektsmeldingDraft.submitted_by_user_id == user_id),
        _for_company(
            FixedAssetAccountingEvent, FixedAssetAccountingEvent.created_by_user_id == user_id
        ),
        _for_company(FinancialYearEvent, FinancialYearEvent.user_id == user_id),
        _for_company(PeriodLockEvent, PeriodLockEvent.user_id == user_id),
        _for_company(
            PeriodLock,
            or_(
                PeriodLock.locked_by_user_id == user_id,
                PeriodLock.unlocked_by_user_id == user_id,
            ),
        ),
        grouping_check,
        _for_company(
            DataSharingChoice,
            DataSharingChoice.chosen_by_user_id == user_id,
            DataSharingChoice.level != DataSharingLevel.NONE.value,
        ),
        _for_company(ShareEvent, ShareEvent.created_by_user_id == user_id),
        _for_company(AksjonaerFiling, AksjonaerFiling.submitted_by_user_id == user_id),
        _for_company(AarsregnskapDraft, AarsregnskapDraft.updated_by_user_id == user_id),
        _for_company(SkattemeldingGrunnlag, SkattemeldingGrunnlag.updated_by_user_id == user_id),
        _for_company(
            AarsregnskapFiling,
            or_(
                AarsregnskapFiling.created_by_user_id == user_id,
                AarsregnskapFiling.signed_by_user_id == user_id,
            ),
        ),
        _for_company(AccrualSchedule, AccrualSchedule.created_by_user_id == user_id),
        _for_company(InvoiceReminder, InvoiceReminder.created_by_user_id == user_id),
        _for_company(
            TravelClaim,
            or_(
                TravelClaim.created_by_user_id == user_id,
                TravelClaim.approved_by_user_id == user_id,
            ),
        ),
        _for_company(AttesteringRequest, AttesteringRequest.requested_by_user_id == user_id),
        _for_company(AttesteringStep, AttesteringStep.actor_user_id == user_id),
        _for_company(
            PayrollRun,
            or_(
                PayrollRun.created_by_user_id == user_id,
                PayrollRun.posted_by_user_id == user_id,
                PayrollRun.reversed_by_user_id == user_id,
            ),
        ),
        _for_company(NavRefundClaim, NavRefundClaim.created_by_user_id == user_id),
        _for_company(FeriepengerAdjustment, FeriepengerAdjustment.created_by_user_id == user_id),
        _for_company(
            AmeldingSubmission,
            or_(
                AmeldingSubmission.created_by_user_id == user_id,
                AmeldingSubmission.submitted_by_user_id == user_id,
                AmeldingSubmission.withdrawn_by_user_id == user_id,
            ),
        ),
        _for_company(CompanyLoan, CompanyLoan.created_by_user_id == user_id),
        _for_company(CompanyLoanEvent, CompanyLoanEvent.created_by_user_id == user_id),
        _for_company(DividendDecision, DividendDecision.created_by_user_id == user_id),
        _for_company(DividendPayout, DividendPayout.created_by_user_id == user_id),
        _for_company(FixedAsset, FixedAsset.created_by_user_id == user_id),
        _for_company(FixedAssetOpening, FixedAssetOpening.created_by_user_id == user_id),
        _for_company(FarmCount, FarmCount.created_by_user_id == user_id),
        _for_company(FarmWithdrawal, FarmWithdrawal.created_by_user_id == user_id),
        _for_company(FarmTaxCard, FarmTaxCard.updated_by_user_id == user_id),
        _for_company(OwnedSecurity, OwnedSecurity.created_by_user_id == user_id),
        _for_company(SecurityTransaction, SecurityTransaction.created_by_user_id == user_id),
        _for_company(FormueValuation, FormueValuation.created_by_user_id == user_id),
        _for_company(ImportedDocument, ImportedDocument.kept_by_user_id == user_id),
        _for_company(
            SaftImport,
            or_(
                SaftImport.created_by_user_id == user_id,
                SaftImport.posted_by_user_id == user_id,
            ),
        ),
        _for_company(
            SkattemeldingAttachment,
            SkattemeldingAttachment.created_by_user_id == user_id,
        ),
        # Immutable year-end stocktake count lists (§ 6-1) show who counted them.
        _for_company(StockCount, StockCount.created_by_user_id == user_id),
    )
    for check in checks:
        if await db.scalar(select(check)):
            return True
    return False
