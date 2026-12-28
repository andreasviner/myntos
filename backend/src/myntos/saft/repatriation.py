"""Full-data repatriation export (ZIP) and bokføringsforskriften § 7-5 notification letter.

Two legal obligations sit side by side here (docs/ARCHITECTURE.md,
docs/integrations/saf-t.md):

1. **Full repatriation export (bokføringsloven § 13, bokføringsforskriften § 7-5).**
   SAF-T Financial carries the ledger and balances, never the receipts and
   invoices behind them. A company leaving Myntos, archiving its own five-year
   copy, or ordered to bring its records back to Norway needs everything in one
   self-contained archive: every SAF-T XML, every archived bilag, issued
   invoices (PDF + frozen EHF XML), bank statements, statutory filings and
   receipts, incoming EHF/emailed bilag, documents kept from a previous
   program's export, the papers in the document archive (loan agreements,
   contracts), and a ``README.txt`` manifest with SHA-256 checksums.
   Every query is strictly scoped to ``company.id``.

2. **§ 7-5 EEA storage notification letter.** Since 2025-01-27 (forskrift
   27. januar 2025 nr. 79), electronic accounting material may be stored in any
   EEA state without dispensation as long as the bookkeeping-obligated entity
   notifies skattekontoret in writing and keeps the records readable and
   printable from a terminal in Norway. Because that duty belongs to each
   company rather than to Myntos, this module generates a ready-to-send bokmål
   letter (plain text and printable PDF) with placeholders only for date and
   signature.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, undefer

from myntos import __version__
from myntos.aarsregnskap.models import AarsregnskapFiling
from myntos.aksjonaer.models import AksjonaerFiling
from myntos.amelding.models import AmeldingSubmission
from myntos.core.clock import OSLO as _OSLO
from myntos.core.clock import utc_now
from myntos.core.clock import zip_datetime as _zip_datetime
from myntos.core.formatting import filename_orgnr
from myntos.core.formatting import format_orgnr as _fmt_orgnr
from myntos.domain.bank.models import BankStatementFile
from myntos.domain.bilag.models import Attachment, VoucherExplanation
from myntos.domain.bilag.service import sanitise_filename
from myntos.domain.dokumentarkiv.models import CompanyDocument
from myntos.domain.faktura import pdf as faktura_pdf
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceReminder,
    InvoiceStatus,
    SalesDocument,
)
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.lonn.models import PayrollRun, PayrollRunStatus
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.mva.models import MvaFiling
from myntos.domain.peppol.models import PeppolIncomingDocument
from myntos.saft import export as saft_export
from myntos.saft import service as saft_service
from myntos.saft import xlsx_export
from myntos.saft.archive import safe_relative_path as _safe_relative_path
from myntos.saft.archive import unique_arcname as _unique_arcname
from myntos.saft.check import Severity
from myntos.saft.models import ImportedDocument
from myntos.saft.section_7_5 import (
    render_section_7_5_pdf as render_section_7_5_pdf,
)
from myntos.saft.section_7_5 import (
    render_section_7_5_text as render_section_7_5_text,
)
from myntos.skattemelding.models import SkattemeldingFiling
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

# Keep smaller archives in memory and spill larger ones to a temporary file so
# a company with gigabytes of bilag never exhausts worker memory.
_SPOOL_MAX_MEMORY = 16 * 1024 * 1024


@dataclass(frozen=True)
class _ArchivedEntry:
    path: str
    byte_size: int
    sha256: str


@dataclass
class CompleteExport:
    """A built ZIP repatriation archive ready to stream to the caller."""

    filename: str
    spool: tempfile.SpooledTemporaryFile[bytes]
    file_count: int


def export_filename(
    orgnr: str | None, exported_at: datetime, *, company_id: int | None = None
) -> str:
    """``myntos-eksport-<orgnr>-<yyyymmdd>.zip`` in Norwegian time."""
    stamp = exported_at.astimezone(_OSLO).strftime("%Y%m%d")
    slug = filename_orgnr(orgnr, company_id=company_id)
    return f"myntos-eksport-{slug}-{stamp}.zip"


def section_7_5_filename(orgnr: str | None, fmt: str, *, company_id: int | None = None) -> str:
    """Download filename for the bokføringsforskriften § 7-5 letter."""
    ext = "txt" if fmt == "txt" else "pdf"
    slug = filename_orgnr(orgnr, company_id=company_id)
    return f"melding-paragraf-7-5-{slug}.{ext}"


async def _load_or_missing(
    storage: DocumentStorage, storage_key: str, *, label: str
) -> tuple[bytes | None, str | None]:
    """Fetch bytes from storage, returning a Norwegian notice if the object is absent.

    A single missing object in storage must never prevent a company from
    repatriating the rest of its five-year archive: we log the inconsistency
    and record a clear text note inside the ZIP and manifest instead.
    """
    try:
        return await storage.load(storage_key), None
    except ObjectNotFoundError:
        logger.exception("Missing document storage object during complete export: %s", label)
        note = (
            f"Kunne ikke hente filen fra dokumentlageret ({label}).\n"
            "Ta kontakt med kontakt@myntos.no dersom du trenger bistand.\n"
        )
        return None, note


async def build_complete_export(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    exported_by: User,
    exported_at: datetime | None = None,
    include_unmasked_fnr_filings: bool = True,
) -> CompleteExport:
    """Assemble the complete repatriation ZIP for ``company``.

    Every database query filters explicitly on ``company.id`` so another
    company's vouchers, attachments, invoices, bank statements, filings, or
    imported documents can never enter the archive. When
    ``include_unmasked_fnr_filings`` is ``False``, raw-fødselsnummer filing XMLs
    (``a02.xml``, RF-1086 ``underskjema_*``, and ENK ``skattemelding`` files)
    are omitted so read-only callers lacking ``LEDGER_WRITE`` never receive
    unmasked national IDs.
    """
    moment = exported_at or utc_now()
    zip_time = _zip_datetime(moment)
    # Returned open inside CompleteExport so the HTTP StreamingResponse can
    # stream chunks and close the spool in its finally block.
    spool: tempfile.SpooledTemporaryFile[bytes] = tempfile.SpooledTemporaryFile(  # noqa: SIM115
        max_size=_SPOOL_MAX_MEMORY
    )
    entries: list[_ArchivedEntry] = []
    used_names: set[str] = set()
    warnings: list[str] = []
    section_counts: dict[str, int] = {
        "saft": 0,
        "excel": 0,
        "bilag": 0,
        "fakturaer": 0,
        "bank": 0,
        "lonn": 0,
        "innleveringer": 0,
        "importerte-dokumenter": 0,
        "mottatt": 0,
        "dokumentarkiv": 0,
    }

    try:
        with zipfile.ZipFile(spool, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:

            def add_bytes(arcname: str, data: bytes, *, section: str | None = None) -> str:
                unique = _unique_arcname(used_names, arcname)
                info = zipfile.ZipInfo(filename=unique, date_time=zip_time)
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, data)
                digest = hashlib.sha256(data).hexdigest()
                entries.append(_ArchivedEntry(path=unique, byte_size=len(data), sha256=digest))
                if section is not None:
                    section_counts[section] += 1
                return unique

            # 1. SAF-T Financial XML for every financial year with posted entries.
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
            for year in years:
                snapshot = await saft_service.load(
                    db,
                    company=company,
                    year=year,
                    exported_by=exported_by,
                    software_version=__version__,
                    created_at=moment,
                )
                # Always include a human-readable Excel workbook for every financial year.
                # snapshot.audit is a pure frozen dataclass tree (zero ORM objects).
                xlsx_bytes = await asyncio.to_thread(xlsx_export.build_workbook, snapshot.audit)
                await asyncio.to_thread(
                    add_bytes, f"regnskap_{year}.xlsx", xlsx_bytes, section="excel"
                )

                if year < saft_export.FIRST_EXPORTABLE_YEAR:
                    note = (
                        f"SAF-T Financial for {year} er ikke eksportert som XML.\n\n"
                        f"Myntos produserer SAF-T Financial v1.30/v1.40 fra og med "
                        f"{saft_export.FIRST_EXPORTABLE_YEAR}. Regnskapsår før "
                        f"{saft_export.FIRST_EXPORTABLE_YEAR} følger det eldre formatet "
                        "og må eventuelt hentes fra programmet regnskapet ble ført i "
                        "(se også mappen importerte-dokumenter/ dersom en tidligere "
                        "eksport er arkivert i Myntos).\n"
                    )
                    add_bytes(f"saft/{year}/merknad.txt", note.encode("utf-8"), section="saft")
                    warnings.append(
                        f"SAF-T {year}: eldre enn {saft_export.FIRST_EXPORTABLE_YEAR}, "
                        "lagt ved som merknad.txt."
                    )
                    continue

                version = saft_export.version_for_year(year)
                findings = saft_service.findings(snapshot)
                blocking = [f for f in findings if f.severity is Severity.FEIL]
                if blocking:
                    lines = [
                        f"SAF-T Financial for {year} (versjon {version.value}) kunne ikke "
                        "eksporteres som XML på grunn av feil i kontrollen.",
                        "",
                        "Rett feilene under i Myntos og ta ut en ny eksport:",
                        "",
                    ]
                    lines.extend(f"- [{finding.code}] {finding.message}" for finding in blocking)
                    lines.append("")
                    add_bytes(
                        f"saft/{year}/feil.txt",
                        "\n".join(lines).encode("utf-8"),
                        section="saft",
                    )
                    warnings.append(
                        f"SAF-T {year}: {len(blocking)} blokkerende feil, "
                        f"forklart i saft/{year}/feil.txt."
                    )
                elif company.orgnr is not None:
                    xml_bytes = await asyncio.to_thread(
                        saft_export.build_xml, snapshot.audit, version
                    )
                    xml_name = saft_export.filename(company.orgnr, moment)
                    await asyncio.to_thread(
                        add_bytes, f"saft/{year}/{xml_name}", xml_bytes, section="saft"
                    )

            # 2. Archived bilag attachments (bilag_attachment) + manual voucher explanations.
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
            for attachment, voucher_year, voucher_no in attachments:
                safe_voucher = sanitise_filename(voucher_no)
                safe_name = sanitise_filename(
                    attachment.filename, content_type=attachment.content_type
                )
                folder = (
                    f"bilag/fjernet/{voucher_year}"
                    if attachment.removed_at is not None
                    else f"bilag/{voucher_year}"
                )
                target = f"{folder}/{safe_voucher}_id{attachment.id}_{safe_name}"
                content, missing_note = await _load_or_missing(
                    storage,
                    attachment.storage_key,
                    label=f"bilag {voucher_no} (id {attachment.id})",
                )
                if content is not None:
                    await asyncio.to_thread(add_bytes, target, content, section="bilag")
                elif missing_note is not None:
                    add_bytes(
                        f"{target}.mangler.txt",
                        missing_note.encode("utf-8"),
                        section="bilag",
                    )
                    warnings.append(f"Mangler bilagsfil for {voucher_no} (id {attachment.id}).")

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
            if explanations:
                heading = (
                    "Begrunnelser for manuelle bilag og korrigeringer "
                    "(bokføringsforskriften § 5-12)"
                )
                text_lines = [heading, "=" * len(heading), ""]
                for voucher_year, voucher_no, body in explanations:
                    text_lines.append(f"[{voucher_year}] Bilag {voucher_no}:")
                    text_lines.append(body.strip())
                    text_lines.append("")
                add_bytes(
                    "bilag/begrunnelser.txt",
                    "\n".join(text_lines).encode("utf-8"),
                    section="bilag",
                )

            # 3. Issued SalesDocuments: frozen EHF XML + rendered PDF.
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
            for doc in invoices:
                kind = "kreditnota" if doc.document_type is DocumentType.KREDITNOTA else "faktura"
                number = sanitise_filename(doc.document_number or str(doc.id))
                pdf_bytes = faktura_pdf.render(doc)
                add_bytes(f"fakturaer/{kind}-{number}.pdf", pdf_bytes, section="fakturaer")
                if doc.ehf_xml:
                    add_bytes(
                        f"fakturaer/{kind}-{number}.xml",
                        doc.ehf_xml.encode("utf-8"),
                        section="fakturaer",
                    )

            # 3b. Archived payment reminders, purringer, and inkassovarsel PDFs.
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
            for reminder, doc_number in reminders:
                number = sanitise_filename(doc_number or str(reminder.sales_document_id))
                target = (
                    f"fakturaer/purringer/faktura-{number}-"
                    f"{reminder.kind.value}-{reminder.sequence_no}.pdf"
                )
                content, missing_note = await _load_or_missing(
                    storage,
                    reminder.pdf_storage_key,
                    label=f"purring id {reminder.id} på faktura {number}",
                )
                if content is not None:
                    add_bytes(target, content, section="fakturaer")
                elif missing_note is not None:
                    add_bytes(
                        f"{target}.mangler.txt",
                        missing_note.encode("utf-8"),
                        section="fakturaer",
                    )
                    warnings.append(
                        f"Mangler purrings-PDF for faktura {number} (id {reminder.id})."
                    )

            # 4. Archived bank statement files (camt.053).
            bank_files = list(
                await db.scalars(
                    select(BankStatementFile)
                    .where(BankStatementFile.company_id == company.id)
                    .order_by(BankStatementFile.id)
                )
            )
            for statement_file in bank_files:
                safe_name = sanitise_filename(statement_file.filename)
                target = f"bank/id{statement_file.id}_{safe_name}"
                content, missing_note = await _load_or_missing(
                    storage,
                    statement_file.storage_key,
                    label=f"kontoutskrift id {statement_file.id}",
                )
                if content is not None:
                    add_bytes(target, content, section="bank")
                elif missing_note is not None:
                    add_bytes(f"{target}.mangler.txt", missing_note.encode("utf-8"), section="bank")
                    warnings.append(f"Mangler kontoutskrift id {statement_file.id}.")

            # 5. Statutory filings and archived receipts (MVA, skattemelding, RF-1086, årsregnskap).
            mva_filings = list(
                await db.scalars(
                    select(MvaFiling)
                    .options(selectinload(MvaFiling.documents))
                    .where(MvaFiling.company_id == company.id)
                    .order_by(MvaFiling.year, MvaFiling.period_index, MvaFiling.id)
                )
            )
            for mva_filing in mva_filings:
                prefix = (
                    f"innleveringer/mva/{mva_filing.year}-"
                    f"termin{mva_filing.period_index}-id{mva_filing.id}"
                )
                if mva_filing.melding_xml:
                    add_bytes(
                        f"{prefix}/melding.xml",
                        mva_filing.melding_xml.encode("utf-8"),
                        section="innleveringer",
                    )
                if mva_filing.validation_xml:
                    add_bytes(
                        f"{prefix}/validering.xml",
                        mva_filing.validation_xml.encode("utf-8"),
                        section="innleveringer",
                    )
                for mva_doc in mva_filing.documents:
                    safe_type = sanitise_filename(mva_doc.data_type)
                    safe_name = sanitise_filename(mva_doc.filename)
                    target = f"{prefix}/{safe_type}_{safe_name}"
                    content, missing_note = await _load_or_missing(
                        storage,
                        mva_doc.storage_key,
                        label=f"MVA-dokument id {mva_doc.id}",
                    )
                    if content is not None:
                        add_bytes(target, content, section="innleveringer")
                    elif missing_note is not None:
                        add_bytes(
                            f"{target}.mangler.txt",
                            missing_note.encode("utf-8"),
                            section="innleveringer",
                        )
                        warnings.append(f"Mangler MVA-dokument id {mva_doc.id}.")

            is_enk_company = (company.organisation_form or "").strip().upper() == "ENK"
            skatt_filings = list(
                await db.scalars(
                    select(SkattemeldingFiling)
                    .options(selectinload(SkattemeldingFiling.documents))
                    .where(SkattemeldingFiling.company_id == company.id)
                    .order_by(SkattemeldingFiling.year, SkattemeldingFiling.id)
                )
            )
            for skatt_filing in skatt_filings:
                is_enk_filing = is_enk_company or (
                    isinstance(skatt_filing.answers, dict)
                    and "naeringstype" in skatt_filing.answers
                )
                if is_enk_filing and not include_unmasked_fnr_filings:
                    # ENK skattemelding XML/validation/receipts carry the owner's
                    # unmasked 11-digit fødselsnummer and personal tax prefill.
                    continue
                prefix = f"innleveringer/skattemelding/{skatt_filing.year}-id{skatt_filing.id}"
                if skatt_filing.request_xml:
                    add_bytes(
                        f"{prefix}/skattemelding.xml",
                        skatt_filing.request_xml.encode("utf-8"),
                        section="innleveringer",
                    )
                if skatt_filing.validation_xml:
                    add_bytes(
                        f"{prefix}/validering.xml",
                        skatt_filing.validation_xml.encode("utf-8"),
                        section="innleveringer",
                    )
                for skatt_doc in skatt_filing.documents:
                    safe_type = sanitise_filename(skatt_doc.data_type)
                    safe_name = sanitise_filename(skatt_doc.filename)
                    target = f"{prefix}/{safe_type}_{safe_name}"
                    content, missing_note = await _load_or_missing(
                        storage,
                        skatt_doc.storage_key,
                        label=f"skattemelding-dokument id {skatt_doc.id}",
                    )
                    if content is not None:
                        add_bytes(target, content, section="innleveringer")
                    elif missing_note is not None:
                        add_bytes(
                            f"{target}.mangler.txt",
                            missing_note.encode("utf-8"),
                            section="innleveringer",
                        )
                        warnings.append(f"Mangler skattemelding-dokument id {skatt_doc.id}.")

            rf1086_filings = list(
                await db.scalars(
                    select(AksjonaerFiling)
                    .options(selectinload(AksjonaerFiling.documents))
                    .where(AksjonaerFiling.company_id == company.id)
                    .order_by(AksjonaerFiling.year, AksjonaerFiling.id)
                )
            )
            for rf1086_filing in rf1086_filings:
                safe_code = sanitise_filename(rf1086_filing.share_class_code)
                prefix = (
                    f"innleveringer/rf-1086/{rf1086_filing.year}-"
                    f"klasse{safe_code}-id{rf1086_filing.id}"
                )
                if rf1086_filing.hovedskjema_xml:
                    add_bytes(
                        f"{prefix}/hovedskjema.xml",
                        rf1086_filing.hovedskjema_xml.encode("utf-8"),
                        section="innleveringer",
                    )
                for rf_doc in rf1086_filing.documents:
                    if not include_unmasked_fnr_filings and (
                        rf_doc.document_type.lower().startswith("underskjema")
                        or rf_doc.filename.lower().startswith("underskjema")
                    ):
                        # RF-1086-U underskjema XMLs contain unmasked shareholder fnr.
                        continue
                    safe_type = sanitise_filename(rf_doc.document_type)
                    safe_name = sanitise_filename(rf_doc.filename)
                    target = f"{prefix}/{safe_type}_{safe_name}"
                    content, missing_note = await _load_or_missing(
                        storage,
                        rf_doc.storage_key,
                        label=f"RF-1086-dokument id {rf_doc.id}",
                    )
                    if content is not None:
                        add_bytes(target, content, section="innleveringer")
                    elif missing_note is not None:
                        add_bytes(
                            f"{target}.mangler.txt",
                            missing_note.encode("utf-8"),
                            section="innleveringer",
                        )
                        warnings.append(f"Mangler RF-1086-dokument id {rf_doc.id}.")

            aars_filings = list(
                await db.scalars(
                    select(AarsregnskapFiling)
                    .options(selectinload(AarsregnskapFiling.documents))
                    .where(AarsregnskapFiling.company_id == company.id)
                    .order_by(AarsregnskapFiling.year, AarsregnskapFiling.id)
                )
            )
            for aars_filing in aars_filings:
                prefix = f"innleveringer/aarsregnskap/{aars_filing.year}-id{aars_filing.id}"
                if aars_filing.hovedskjema_xml:
                    add_bytes(
                        f"{prefix}/hovedskjema.xml",
                        aars_filing.hovedskjema_xml.encode("utf-8"),
                        section="innleveringer",
                    )
                if aars_filing.underskjema_xml:
                    add_bytes(
                        f"{prefix}/underskjema.xml",
                        aars_filing.underskjema_xml.encode("utf-8"),
                        section="innleveringer",
                    )
                for aars_doc in aars_filing.documents:
                    if not include_unmasked_fnr_filings and (
                        aars_doc.document_type.lower() == "signatur_json"
                        or "signatur" in aars_doc.filename.lower()
                    ):
                        # Signature JSON holds unmasked 11-digit board personNumber.
                        continue
                    safe_type = sanitise_filename(aars_doc.document_type)
                    safe_name = sanitise_filename(aars_doc.filename)
                    target = f"{prefix}/{safe_type}_{safe_name}"
                    content, missing_note = await _load_or_missing(
                        storage,
                        aars_doc.storage_key,
                        label=f"årsregnskap-dokument id {aars_doc.id}",
                    )
                    if content is not None:
                        add_bytes(target, content, section="innleveringer")
                    elif missing_note is not None:
                        add_bytes(
                            f"{target}.mangler.txt",
                            missing_note.encode("utf-8"),
                            section="innleveringer",
                        )
                        warnings.append(f"Mangler årsregnskap-dokument id {aars_doc.id}.")

            # 5b. Archived payslip PDFs (lonn/) and A-melding A02/A03 (innleveringer/amelding/).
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
            for run in payroll_runs:
                for line in run.lines:
                    if not line.payslip_storage_key:
                        continue
                    safe_emp = sanitise_filename(line.employee_name)
                    target = (
                        f"lonn/{run.year}/{run.period}_kjoring{run.id}_"
                        f"ansatt{line.employee_id}_{safe_emp}.pdf"
                    )
                    content, missing_note = await _load_or_missing(
                        storage,
                        line.payslip_storage_key,
                        label=f"lønnsslipp {run.period} linje id {line.id}",
                    )
                    if content is not None:
                        add_bytes(target, content, section="lonn")
                    elif missing_note is not None:
                        add_bytes(
                            f"{target}.mangler.txt", missing_note.encode("utf-8"), section="lonn"
                        )
                        warnings.append(f"Mangler lønnsslipp {run.period} linje id {line.id}.")

            amelding_subs = list(
                await db.scalars(
                    select(AmeldingSubmission)
                    .where(AmeldingSubmission.company_id == company.id)
                    .order_by(
                        AmeldingSubmission.year, AmeldingSubmission.month, AmeldingSubmission.id
                    )
                )
            )
            for am_sub in amelding_subs:
                prefix = f"innleveringer/amelding/{am_sub.period}-id{am_sub.id}"
                if include_unmasked_fnr_filings and am_sub.a02_xml_storage_key:
                    content, missing_note = await _load_or_missing(
                        storage,
                        am_sub.a02_xml_storage_key,
                        label=f"a-melding A02 XML id {am_sub.id}",
                    )
                    if content is not None:
                        add_bytes(f"{prefix}/a02.xml", content, section="innleveringer")
                    elif missing_note is not None:
                        add_bytes(
                            f"{prefix}/a02.xml.mangler.txt",
                            missing_note.encode("utf-8"),
                            section="innleveringer",
                        )
                        warnings.append(f"Mangler A02 XML for a-melding id {am_sub.id}.")
                if include_unmasked_fnr_filings and am_sub.a03_storage_key:
                    content, missing_note = await _load_or_missing(
                        storage,
                        am_sub.a03_storage_key,
                        label=f"a-melding A03 kvittering id {am_sub.id}",
                    )
                    if content is not None:
                        add_bytes(f"{prefix}/a03.json", content, section="innleveringer")
                    elif missing_note is not None:
                        add_bytes(
                            f"{prefix}/a03.json.mangler.txt",
                            missing_note.encode("utf-8"),
                            section="innleveringer",
                        )
                        warnings.append(f"Mangler A03 kvittering for a-melding id {am_sub.id}.")

            # 6. Documents kept from a previous accounting program's export (e.g. Fiken).
            imported_docs = list(
                await db.scalars(
                    select(ImportedDocument)
                    .where(ImportedDocument.company_id == company.id)
                    .order_by(ImportedDocument.path, ImportedDocument.id)
                )
            )
            for imp_doc in imported_docs:
                rel = _safe_relative_path(imp_doc.path, fallback=imp_doc.filename)
                target = f"importerte-dokumenter/{rel}"
                content, missing_note = await _load_or_missing(
                    storage,
                    imp_doc.storage_key,
                    label=f"importert dokument id {imp_doc.id}",
                )
                if content is not None:
                    add_bytes(target, content, section="importerte-dokumenter")
                elif missing_note is not None:
                    add_bytes(
                        f"{target}.mangler.txt",
                        missing_note.encode("utf-8"),
                        section="importerte-dokumenter",
                    )
                    warnings.append(f"Mangler importert dokument id {imp_doc.id}.")

            # 7. Incoming EHF invoices (Peppol) and emailed bilag attachments (Mottatt).
            incoming_ehf = list(
                await db.scalars(
                    select(PeppolIncomingDocument)
                    .where(PeppolIncomingDocument.company_id == company.id)
                    .order_by(PeppolIncomingDocument.id)
                )
            )
            for ehf_doc in incoming_ehf:
                safe_inv = sanitise_filename(ehf_doc.invoice_number or str(ehf_doc.id))
                add_bytes(
                    f"mottatt/ehf/id{ehf_doc.id}_{safe_inv}.xml",
                    ehf_doc.ehf_xml.encode("utf-8"),
                    section="mottatt",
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
            for mail_doc in incoming_mail:
                safe_name = sanitise_filename(mail_doc.filename, content_type=mail_doc.content_type)
                target = f"mottatt/epost/id{mail_doc.id}_{safe_name}"
                content, missing_note = await _load_or_missing(
                    storage,
                    mail_doc.storage_key,
                    label=f"mottatt e-postvedlegg id {mail_doc.id}",
                )
                if content is not None:
                    add_bytes(target, content, section="mottatt")
                elif missing_note is not None:
                    add_bytes(
                        f"{target}.mangler.txt",
                        missing_note.encode("utf-8"),
                        section="mottatt",
                    )
                    warnings.append(f"Mangler mottatt e-postvedlegg id {mail_doc.id}.")

            # 8. The document archive: loan agreements, contracts and other papers.
            archive_docs = list(
                await db.scalars(
                    select(CompanyDocument)
                    .where(CompanyDocument.company_id == company.id)
                    .order_by(CompanyDocument.uploaded_at, CompanyDocument.id)
                )
            )
            for archive_doc in archive_docs:
                safe_name = sanitise_filename(
                    archive_doc.filename, content_type=archive_doc.content_type
                )
                target = f"dokumentarkiv/id{archive_doc.id}_{safe_name}"
                content, missing_note = await _load_or_missing(
                    storage,
                    archive_doc.storage_key,
                    label=f"dokumentarkiv id {archive_doc.id}",
                )
                if content is not None:
                    add_bytes(target, content, section="dokumentarkiv")
                elif missing_note is not None:
                    add_bytes(
                        f"{target}.mangler.txt",
                        missing_note.encode("utf-8"),
                        section="dokumentarkiv",
                    )
                    warnings.append(f"Mangler dokument i dokumentarkivet id {archive_doc.id}.")

            # 9. Manifest README.txt with exact file inventory and SHA-256 checksums.
            manifest = _build_manifest(
                company=company,
                exported_by=exported_by,
                exported_at=moment,
                section_counts=section_counts,
                entries=entries,
                warnings=warnings,
            )
            info = zipfile.ZipInfo(filename="README.txt", date_time=zip_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, manifest.encode("utf-8"))

        spool.seek(0)
        return CompleteExport(
            filename=export_filename(company.orgnr, moment, company_id=company.id),
            spool=spool,
            file_count=len(entries) + 1,
        )
    except BaseException:
        spool.close()
        raise


def _build_manifest(
    *,
    company: Company,
    exported_by: User,
    exported_at: datetime,
    section_counts: dict[str, int],
    entries: list[_ArchivedEntry],
    warnings: list[str],
) -> str:
    local_time = exported_at.astimezone(_OSLO).strftime("%d.%m.%Y kl. %H:%M:%S %Z")
    lines = [
        "KOMPLETT EKSPORT FRA MYNTOS",
        "===========================",
        "",
        f"Selskap:      {company.name}" if company.orgnr else f"Navn:         {company.name}",
        (
            f"Org.nr.:      {_fmt_orgnr(company.orgnr)}"
            if company.orgnr
            else "Type:         Privatperson uten organisasjonsnummer"
        ),
        f"Eksportert:   {local_time} ({exported_at.isoformat()})",
        f"Eksportert av:{' '}{exported_by.full_name}",
        f"Programvare:  Myntos {__version__}",
        *(
            ["MERKNAD:      TESTFORETAK - kun for testing, ikke gyldig regnskapsmateriale."]
            if getattr(company, "is_test", False)
            else []
        ),
        "",
        "Om dette arkivet",
        "----------------",
        "Dette ZIP-arkivet inneholder selskapets elektroniske regnskapsmateriale",
        "eksportert fra Myntos i henhold til bokføringsloven § 13 og",
        "bokføringsforskriften § 7-5. Primærdokumentasjon skal oppbevares i minst",
        "fem år etter regnskapsårets slutt, lesbart og tilgjengelig for utskrift.",
        "",
        "Innhold per mappe",
        "-----------------",
    ]
    section_labels = (
        ("saft/", "saft", "SAF-T Financial XML / merknader"),
        ("regnskap_<år>.xlsx", "excel", "samlet Excel-arbeidsbok per regnskapsår"),
        ("bilag/", "bilag", "arkiverte bilag og begrunnelser"),
        ("fakturaer/", "fakturaer", "utstedte fakturaer (PDF og EHF XML) og purringer"),
        ("bank/", "bank", "importerte kontoutskrifter"),
        ("lonn/", "lonn", "arkiverte lønnsslipper (PDF)"),
        ("innleveringer/", "innleveringer", "MVA, skattemelding, RF-1086, årsregnskap, a-melding"),
        (
            "importerte-dokumenter/",
            "importerte-dokumenter",
            "dokumenter fra tidligere program",
        ),
        ("mottatt/", "mottatt", "mottatte EHF- og e-postbilag"),
        ("dokumentarkiv/", "dokumentarkiv", "avtaler og andre dokumenter i dokumentarkivet"),
    )
    for folder, key, description in section_labels:
        lines.append(f"- {folder:<24}{section_counts[key]} fil(er) ({description})")
    lines.append("")
    if warnings:
        lines.append("Merknader under eksport")
        lines.append("-----------------------")
        lines.extend(f"- {item}" for item in warnings)
        lines.append("")
    lines.append("Filoversikt og SHA-256-sjekksummer")
    lines.append("----------------------------------")
    if not entries:
        lines.append("(Ingen arkiverte filer i regnskapet på eksporttidspunktet.)")
    else:
        lines.extend(f"{entry.sha256}  {entry.byte_size:>12}  {entry.path}" for entry in entries)
    lines.append("")
    return "\n".join(lines)
