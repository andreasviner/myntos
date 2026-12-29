"""Read-only database snapshot for portable ``regnskap-dump`` v1.0 exports.

Loads every company-scoped row and derives per-year carried-forward GL and
party opening balances in one phase so :func:`build_regnskap_dump` can call
:func:`~myntos.db.session.release_db_before_io` strictly before downloading any
blobs from object storage, rendering PDFs, or compressing the ZIP archive.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, undefer

from myntos.aarsregnskap.models import AarsregnskapFiling
from myntos.aksjonaer.models import AksjonaerFiling
from myntos.amelding.models import AmeldingSubmission
from myntos.domain.anlegg.models import FixedAsset
from myntos.domain.bank.models import BankRule, BankStatement, BankStatementFile
from myntos.domain.bank.payment_models import OcrImportFile
from myntos.domain.bilag.models import Attachment, VoucherExplanation
from myntos.domain.faktura.models import (
    DocumentSeries,
    DocumentYearSeries,
    InvoiceReminder,
    InvoiceStatus,
    SalesDocument,
)
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    DimensionType,
    FinancialYear,
    Journal,
    Party,
    Transaction,
    TransactionLine,
    TransactionLineAnalysis,
)
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.lonn.models import Employee, PayrollRun, PayrollRunStatus
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.mva.models import MvaFiling
from myntos.domain.peppol.models import PeppolIncomingDocument
from myntos.domain.produkter.models import Product
from myntos.saft.dump_export.common import is_enk_skattemelding_filing
from myntos.saft.dump_export.opening import DerivedDumpOpenings, derive_dump_openings
from myntos.saft.models import ImportedDocument
from myntos.skattemelding.models import SkattemeldingAttachment, SkattemeldingFiling


@dataclass(frozen=True)
class DumpSnapshot:
    """In-memory snapshot of all company-scoped DB rows needed to assemble a dump ZIP."""

    accounts: list[Account]
    dim_types: list[DimensionType]
    parties: list[Party]
    products: list[Product]
    transactions: list[Transaction]
    att_rows: list[Attachment]
    expl_rows: list[VoucherExplanation]
    fy_rows: list[FinancialYear]
    fiscal_years: list[int]
    fy_by_year: dict[int, FinancialYear]
    openings: DerivedDumpOpenings
    sales_invoices: list[SalesDocument]
    extra_atts: list[InvoiceExtraAttachment]
    reminders: list[InvoiceReminder]
    supplier_invoices: list[SupplierInvoice]
    fixed_assets: list[FixedAsset]
    bank_accounts: list[CompanyBankAccount]
    bank_files: list[BankStatementFile]
    ocr_files: list[OcrImportFile]
    bank_rules: list[BankRule]
    bank_stmts: list[BankStatement]
    incoming_ehf: list[PeppolIncomingDocument]
    incoming_mail: list[IncomingMailDocument]
    employees: list[Employee]
    payroll_runs: list[PayrollRun]
    mva_filings: list[MvaFiling]
    skatt_filings: list[SkattemeldingFiling]
    skatt_atts: list[SkattemeldingAttachment]
    rf_filings: list[AksjonaerFiling]
    aars_filings: list[AarsregnskapFiling]
    amelding_subs: list[AmeldingSubmission]
    imported_docs: list[ImportedDocument]
    document_series: DocumentSeries | None
    document_year_series: list[DocumentYearSeries]


async def load_dump_snapshot(
    db: AsyncSession,
    *,
    company: Company,
    year: int | None,
    include_unmasked_fnr_filings: bool,
) -> DumpSnapshot:
    """Execute all company-scoped DB queries for a dump before any external I/O."""
    accounts = list(
        await db.scalars(
            select(Account)
            .options(
                selectinload(Account.groupings),
                selectinload(Account.opening_balances),
            )
            .where(Account.company_id == company.id)
            .order_by(Account.account_number)
        )
    )
    dim_types = list(
        await db.scalars(
            select(DimensionType)
            .options(selectinload(DimensionType.values))
            .where(DimensionType.company_id == company.id)
            .order_by(DimensionType.code)
        )
    )
    parties = list(
        await db.scalars(
            select(Party)
            .options(
                selectinload(Party.balance_account),
                selectinload(Party.opening_balances),
            )
            .where(Party.company_id == company.id)
            .order_by(Party.party_type, Party.party_id, Party.id)
        )
    )
    products = list(
        await db.scalars(
            select(Product)
            .where(Product.company_id == company.id)
            .order_by(Product.product_number, Product.id)
        )
    )

    tx_query = (
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .options(
            selectinload(Transaction.journal),
            selectinload(Transaction.lines).selectinload(TransactionLine.account),
            selectinload(Transaction.lines).selectinload(TransactionLine.party),
            selectinload(Transaction.lines).selectinload(TransactionLine.tax_code),
            selectinload(Transaction.lines)
            .selectinload(TransactionLine.analysis)
            .selectinload(TransactionLineAnalysis.dimension_value),
        )
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
        )
    )
    if year is not None:
        tx_query = tx_query.where(Transaction.financial_year == year)
    transactions = list(
        await db.scalars(
            tx_query.order_by(
                Transaction.financial_year,
                Transaction.gl_posting_date,
                Transaction.id,
            )
        )
    )

    att_rows = list(
        await db.scalars(
            select(Attachment)
            .where(Attachment.company_id == company.id, Attachment.removed_at.is_(None))
            .order_by(Attachment.transaction_pk, Attachment.id)
        )
    )
    expl_rows = list(
        await db.scalars(
            select(VoucherExplanation)
            .where(VoucherExplanation.company_id == company.id)
            .order_by(VoucherExplanation.transaction_pk, VoucherExplanation.id)
        )
    )

    fy_rows = list(
        await db.scalars(
            select(FinancialYear)
            .where(FinancialYear.company_id == company.id)
            .order_by(FinancialYear.year)
        )
    )
    fy_by_year = {fy.year: fy for fy in fy_rows}
    years_set = {tx.financial_year for tx in transactions}
    if year is not None:
        years_set.add(year)
    elif not years_set and fy_rows:
        years_set.update(fy.year for fy in fy_rows)
    fiscal_years = sorted(years_set)

    openings = await derive_dump_openings(
        db,
        company=company,
        fiscal_years=fiscal_years,
        accounts=accounts,
        parties=parties,
    )

    sales_invoices = list(
        await db.scalars(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines), undefer(SalesDocument.ehf_xml))
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
            )
            .order_by(SalesDocument.issue_date, SalesDocument.id)
        )
    )
    if year is not None:
        sales_invoices = [
            inv for inv in sales_invoices if inv.issue_date and inv.issue_date.year == year
        ]
    extra_atts = list(
        await db.scalars(
            select(InvoiceExtraAttachment)
            .where(InvoiceExtraAttachment.company_id == company.id)
            .order_by(InvoiceExtraAttachment.sales_document_id, InvoiceExtraAttachment.id)
        )
    )
    reminders = list(
        await db.scalars(
            select(InvoiceReminder)
            .where(InvoiceReminder.company_id == company.id)
            .order_by(InvoiceReminder.sales_document_id, InvoiceReminder.sequence_no)
        )
    )
    supplier_invoices = list(
        await db.scalars(
            select(SupplierInvoice)
            .options(selectinload(SupplierInvoice.party))
            .where(SupplierInvoice.company_id == company.id)
            .order_by(SupplierInvoice.invoice_date, SupplierInvoice.id)
        )
    )
    if year is not None:
        supplier_invoices = [si for si in supplier_invoices if si.invoice_date.year == year]
    fixed_assets = list(
        await db.scalars(
            select(FixedAsset)
            .where(FixedAsset.company_id == company.id)
            .order_by(FixedAsset.acquired_on, FixedAsset.id)
        )
    )
    bank_accounts = list(
        await db.scalars(
            select(CompanyBankAccount)
            .where(CompanyBankAccount.company_id == company.id)
            .order_by(CompanyBankAccount.id)
        )
    )
    bank_files = list(
        await db.scalars(
            select(BankStatementFile)
            .where(BankStatementFile.company_id == company.id)
            .order_by(BankStatementFile.id)
        )
    )
    ocr_files = list(
        await db.scalars(
            select(OcrImportFile)
            .where(OcrImportFile.company_id == company.id)
            .order_by(OcrImportFile.id)
        )
    )
    bank_rules = list(
        await db.scalars(
            select(BankRule)
            .where(BankRule.company_id == company.id)
            .order_by(BankRule.priority, BankRule.id)
        )
    )
    bank_stmts = list(
        await db.scalars(
            select(BankStatement)
            .options(selectinload(BankStatement.bank_account))
            .where(BankStatement.company_id == company.id)
            .order_by(BankStatement.id)
        )
    )
    incoming_ehf = list(
        await db.scalars(
            select(PeppolIncomingDocument)
            .where(PeppolIncomingDocument.company_id == company.id)
            .order_by(PeppolIncomingDocument.id)
        )
    )
    incoming_mail = list(
        await db.scalars(
            select(IncomingMailDocument)
            .where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.status != MailDocumentStatus.SPAM,
            )
            .order_by(IncomingMailDocument.id)
        )
    )
    employees = list(
        await db.scalars(
            select(Employee).where(Employee.company_id == company.id).order_by(Employee.id)
        )
    )
    payroll_runs = list(
        await db.scalars(
            select(PayrollRun)
            .options(selectinload(PayrollRun.lines))
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.status != PayrollRunStatus.UTKAST.value,
            )
            .order_by(PayrollRun.year, PayrollRun.month, PayrollRun.id)
        )
    )
    if year is not None:
        payroll_runs = [r for r in payroll_runs if r.year == year]
    mva_filings = list(
        await db.scalars(
            select(MvaFiling)
            .options(selectinload(MvaFiling.documents))
            .where(MvaFiling.company_id == company.id)
            .order_by(MvaFiling.year, MvaFiling.period_index, MvaFiling.id)
        )
    )
    is_enk_company = (
        company.organisation_form or ""
    ).strip().upper() == "ENK" or company.is_private
    skatt_filings = list(
        await db.scalars(
            select(SkattemeldingFiling)
            .options(selectinload(SkattemeldingFiling.documents))
            .where(SkattemeldingFiling.company_id == company.id)
            .order_by(SkattemeldingFiling.year, SkattemeldingFiling.id)
        )
    )
    has_enk_skatt = is_enk_company or any(
        is_enk_skattemelding_filing(company, sf) for sf in skatt_filings
    )
    skatt_atts = (
        []
        if (has_enk_skatt and not include_unmasked_fnr_filings)
        else list(
            await db.scalars(
                select(SkattemeldingAttachment)
                .where(SkattemeldingAttachment.company_id == company.id)
                .order_by(SkattemeldingAttachment.year, SkattemeldingAttachment.id)
            )
        )
    )
    rf_filings = list(
        await db.scalars(
            select(AksjonaerFiling)
            .options(selectinload(AksjonaerFiling.documents))
            .where(AksjonaerFiling.company_id == company.id)
            .order_by(AksjonaerFiling.year, AksjonaerFiling.id)
        )
    )
    aars_filings = list(
        await db.scalars(
            select(AarsregnskapFiling)
            .options(selectinload(AarsregnskapFiling.documents))
            .where(AarsregnskapFiling.company_id == company.id)
            .order_by(AarsregnskapFiling.year, AarsregnskapFiling.id)
        )
    )
    amelding_subs = list(
        await db.scalars(
            select(AmeldingSubmission)
            .where(AmeldingSubmission.company_id == company.id)
            .order_by(AmeldingSubmission.year, AmeldingSubmission.month, AmeldingSubmission.id)
        )
    )
    imported_docs = list(
        await db.scalars(
            select(ImportedDocument)
            .where(ImportedDocument.company_id == company.id)
            .order_by(ImportedDocument.path, ImportedDocument.id)
        )
    )
    document_series = await db.scalar(
        select(DocumentSeries).where(DocumentSeries.company_id == company.id)
    )
    document_year_series = list(
        await db.scalars(
            select(DocumentYearSeries)
            .where(DocumentYearSeries.company_id == company.id)
            .order_by(DocumentYearSeries.year)
        )
    )

    return DumpSnapshot(
        accounts=accounts,
        dim_types=dim_types,
        parties=parties,
        products=products,
        transactions=transactions,
        att_rows=att_rows,
        expl_rows=expl_rows,
        fy_rows=fy_rows,
        fiscal_years=fiscal_years,
        fy_by_year=fy_by_year,
        openings=openings,
        sales_invoices=sales_invoices,
        extra_atts=extra_atts,
        reminders=reminders,
        supplier_invoices=supplier_invoices,
        fixed_assets=fixed_assets,
        bank_accounts=bank_accounts,
        bank_files=bank_files,
        ocr_files=ocr_files,
        bank_rules=bank_rules,
        bank_stmts=bank_stmts,
        incoming_ehf=incoming_ehf,
        incoming_mail=incoming_mail,
        employees=employees,
        payroll_runs=payroll_runs,
        mva_filings=mva_filings,
        skatt_filings=skatt_filings,
        skatt_atts=skatt_atts,
        rf_filings=rf_filings,
        aars_filings=aars_filings,
        amelding_subs=amelding_subs,
        imported_docs=imported_docs,
        document_series=document_series,
        document_year_series=document_year_series,
    )
