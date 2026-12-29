"""Read-only database snapshot for complete repatriation ZIP exports.

Loads every company-scoped row and SAF-T year snapshot up front so
:func:`myntos.saft.repatriation.build_complete_export` can call
:func:`~myntos.db.session.release_db_before_io` before any XML/XLSX/PDF
generation or multi-file object storage downloads.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, undefer

from myntos import __version__
from myntos.aarsregnskap.models import AarsregnskapFiling
from myntos.aksjonaer.models import AksjonaerFiling
from myntos.amelding.models import AmeldingSubmission
from myntos.domain.bank.models import BankStatementFile
from myntos.domain.bank.payment_models import OcrImportFile
from myntos.domain.bilag.models import Attachment, VoucherExplanation
from myntos.domain.dokumentarkiv.models import CompanyDocument
from myntos.domain.faktura.models import InvoiceReminder, InvoiceStatus, SalesDocument
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.lonn.models import PayrollRun, PayrollRunStatus
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.mva.models import MvaFiling
from myntos.domain.peppol.models import PeppolIncomingDocument
from myntos.saft import service as saft_service
from myntos.saft.models import ImportedDocument
from myntos.skattemelding.models import SkattemeldingAttachment, SkattemeldingFiling


@dataclass(frozen=True)
class RepatriationSnapshot:
    """Company-scoped DB snapshot detached from any active DB transaction."""

    year_snapshots: list[tuple[int, saft_service.Snapshot]]
    attachments: list[tuple[Attachment, int, str]]
    explanations: list[tuple[int, str, str]]
    invoices: list[SalesDocument]
    extra_atts: list[InvoiceExtraAttachment]
    reminders: list[tuple[InvoiceReminder, str | None]]
    bank_files: list[BankStatementFile]
    ocr_files: list[OcrImportFile]
    mva_filings: list[MvaFiling]
    skatt_filings: list[SkattemeldingFiling]
    skatt_atts: list[SkattemeldingAttachment]
    rf1086_filings: list[AksjonaerFiling]
    aars_filings: list[AarsregnskapFiling]
    payroll_runs: list[PayrollRun]
    amelding_subs: list[AmeldingSubmission]
    imported_docs: list[ImportedDocument]
    incoming_ehf: list[PeppolIncomingDocument]
    incoming_mail: list[IncomingMailDocument]
    archive_docs: list[CompanyDocument]


async def load_repatriation_snapshot(
    db: AsyncSession,
    *,
    company: Company,
    exported_by: User,
    moment: datetime,
) -> RepatriationSnapshot:
    """Execute all company-scoped DB reads for repatriation before releasing DB."""
    years = list(
        await db.scalars(
            select(Transaction.financial_year)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
            )
            .distinct()
            .order_by(Transaction.financial_year)
        )
    )
    year_snapshots: list[tuple[int, saft_service.Snapshot]] = []
    for year in years:
        snapshot = await saft_service.load(
            db,
            company=company,
            year=year,
            exported_by=exported_by,
            software_version=__version__,
            created_at=moment,
        )
        year_snapshots.append((year, snapshot))

    attachments = list(
        (
            await db.execute(
                select(Attachment, Transaction.financial_year, Transaction.transaction_id)
                .join(Transaction, Transaction.id == Attachment.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Attachment.company_id == company.id,
                    Journal.company_id == company.id,
                )
                .order_by(
                    Transaction.financial_year,
                    Transaction.transaction_id,
                    Attachment.id,
                )
            )
        ).tuples()
    )
    explanations = list(
        (
            await db.execute(
                select(
                    Transaction.financial_year,
                    Transaction.transaction_id,
                    VoucherExplanation.text,
                )
                .join(Transaction, Transaction.id == VoucherExplanation.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    VoucherExplanation.company_id == company.id,
                    Journal.company_id == company.id,
                )
                .order_by(
                    Transaction.financial_year,
                    Transaction.transaction_id,
                    VoucherExplanation.id,
                )
            )
        ).tuples()
    )
    invoices = list(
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
    extra_atts = list(
        await db.scalars(
            select(InvoiceExtraAttachment)
            .where(InvoiceExtraAttachment.company_id == company.id)
            .order_by(InvoiceExtraAttachment.sales_document_id, InvoiceExtraAttachment.id)
        )
    )
    reminders = list(
        (
            await db.execute(
                select(InvoiceReminder, SalesDocument.document_number)
                .join(SalesDocument, SalesDocument.id == InvoiceReminder.sales_document_id)
                .where(
                    InvoiceReminder.company_id == company.id,
                    SalesDocument.company_id == company.id,
                )
                .order_by(
                    InvoiceReminder.sent_date,
                    InvoiceReminder.sales_document_id,
                    InvoiceReminder.sequence_no,
                )
            )
        ).tuples()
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
    mva_filings = list(
        await db.scalars(
            select(MvaFiling)
            .options(selectinload(MvaFiling.documents))
            .where(MvaFiling.company_id == company.id)
            .order_by(MvaFiling.year, MvaFiling.period_index, MvaFiling.id)
        )
    )
    skatt_filings = list(
        await db.scalars(
            select(SkattemeldingFiling)
            .options(selectinload(SkattemeldingFiling.documents))
            .where(SkattemeldingFiling.company_id == company.id)
            .order_by(SkattemeldingFiling.year, SkattemeldingFiling.id)
        )
    )
    skatt_atts = list(
        await db.scalars(
            select(SkattemeldingAttachment)
            .where(SkattemeldingAttachment.company_id == company.id)
            .order_by(SkattemeldingAttachment.year, SkattemeldingAttachment.id)
        )
    )
    rf1086_filings = list(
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
    archive_docs = list(
        await db.scalars(
            select(CompanyDocument)
            .where(CompanyDocument.company_id == company.id)
            .order_by(CompanyDocument.uploaded_at, CompanyDocument.id)
        )
    )

    return RepatriationSnapshot(
        year_snapshots=year_snapshots,
        attachments=attachments,
        explanations=explanations,
        invoices=invoices,
        extra_atts=extra_atts,
        reminders=reminders,
        bank_files=bank_files,
        ocr_files=ocr_files,
        mva_filings=mva_filings,
        skatt_filings=skatt_filings,
        skatt_atts=skatt_atts,
        rf1086_filings=rf1086_filings,
        aars_filings=aars_filings,
        payroll_runs=payroll_runs,
        amelding_subs=amelding_subs,
        imported_docs=imported_docs,
        incoming_ehf=incoming_ehf,
        incoming_mail=incoming_mail,
        archive_docs=archive_docs,
    )
