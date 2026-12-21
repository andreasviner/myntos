"""Sales/supplier invoices, fixed assets, bank, incoming docs, and payroll dump sections."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, undefer

from myntos.domain.anlegg.models import FixedAsset
from myntos.domain.bank.models import BankRule, BankStatement, BankStatementFile
from myntos.domain.bank.payment_models import OcrImportFile
from myntos.domain.bilag.service import sanitise_filename
from myntos.domain.faktura import pdf as faktura_pdf
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceReminder,
    InvoiceStatus,
    SalesDocument,
)
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.ledger.models import Company
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.lonn.models import Employee, PayrollRun, PayrollRunStatus
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.peppol.models import PeppolIncomingDocument
from myntos.saft.dump_export.common import (
    ZERO,
    _build_csv,
    _dec_str,
    _DumpWriter,
    _fmt_date_no,
    _fmt_nok_csv,
    _load_or_missing,
    _rate_str,
)
from myntos.storage.base import DocumentStorage


async def _export_sales_invoices(
    db: AsyncSession,
    storage: DocumentStorage,
    writer: _DumpWriter,
    *,
    company: Company,
    year: int | None,
    moment: datetime,
    party_key_by_id: dict[int, str],
    tx_key_by_pk: dict[int, str],
) -> list[dict[str, Any]]:
    """Export issued sales invoices & credit notes (PDFs, EHF XML, attachments, reminders)."""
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
    if year is not None:
        invoices = [inv for inv in invoices if inv.issue_date and inv.issue_date.year == year]
    extra_atts = list(
        await db.scalars(
            select(InvoiceExtraAttachment)
            .where(InvoiceExtraAttachment.company_id == company.id)
            .order_by(InvoiceExtraAttachment.sales_document_id, InvoiceExtraAttachment.id)
        )
    )
    extra_by_doc: dict[int, list[InvoiceExtraAttachment]] = {}
    for ea in extra_atts:
        extra_by_doc.setdefault(ea.sales_document_id, []).append(ea)

    reminders = list(
        await db.scalars(
            select(InvoiceReminder)
            .where(InvoiceReminder.company_id == company.id)
            .order_by(InvoiceReminder.sales_document_id, InvoiceReminder.sequence_no)
        )
    )
    rem_by_doc: dict[int, list[InvoiceReminder]] = {}
    for rem in reminders:
        rem_by_doc.setdefault(rem.sales_document_id, []).append(rem)

    invoices_json: list[dict[str, Any]] = []
    invoice_csv_rows: list[list[Any]] = []
    for doc in invoices:
        kind = "kreditnota" if doc.document_type is DocumentType.KREDITNOTA else "faktura"
        doc_year = doc.issue_date.year if doc.issue_date else moment.year
        num = sanitise_filename(doc.document_number or str(doc.id))
        pdf_bytes = faktura_pdf.render(doc)
        pdf_arc = writer.add_bytes(f"fakturaer/{doc_year}/{kind}-{num}.pdf", pdf_bytes)
        ehf_arc: str | None = None
        if doc.ehf_xml:
            ehf_arc = writer.add_bytes(
                f"fakturaer/{doc_year}/{kind}-{num}.ehf.xml",
                doc.ehf_xml.encode("utf-8"),
            )

        extra_paths: list[str] = []
        for ea in extra_by_doc.get(doc.id, []):
            safe_ea = sanitise_filename(ea.filename, content_type=ea.content_type)
            ea_target = f"fakturaer/vedlegg/{kind}-{num}_id{ea.id}_{safe_ea}"
            ea_content, ea_missing = await _load_or_missing(
                storage, ea.storage_key, label=f"fakturavedlegg id {ea.id}"
            )
            if ea_content is not None:
                extra_paths.append(writer.add_bytes(ea_target, ea_content))
            elif ea_missing is not None:
                writer.add_bytes(f"{ea_target}.mangler.txt", ea_missing.encode("utf-8"))
                writer.warnings.append(f"Mangler fakturavedlegg id {ea.id}.")

        rem_paths: list[str] = []
        for rem in rem_by_doc.get(doc.id, []):
            r_target = f"fakturaer/purringer/faktura-{num}-{rem.kind.value}-{rem.sequence_no}.pdf"
            r_content, r_missing = await _load_or_missing(
                storage, rem.pdf_storage_key, label=f"purring id {rem.id}"
            )
            if r_content is not None:
                rem_paths.append(writer.add_bytes(r_target, r_content))
            elif r_missing is not None:
                writer.add_bytes(f"{r_target}.mangler.txt", r_missing.encode("utf-8"))
                writer.warnings.append(f"Mangler purrings-PDF id {rem.id}.")

        subtotal_net = sum((ln.net_amount for ln in doc.lines), ZERO)
        total_vat = sum((ln.vat_amount for ln in doc.lines), ZERO)
        total_gross = subtotal_net + total_vat
        invoices_json.append(
            {
                "document_type": kind,
                "invoice_number": doc.document_number,
                "status": doc.status.value,
                "issue_date": doc.issue_date.isoformat() if doc.issue_date else None,
                "due_date": doc.due_date.isoformat() if doc.due_date else None,
                "delivery_date": (doc.delivery_date.isoformat() if doc.delivery_date else None),
                "customer_key": (party_key_by_id.get(doc.party_id) if doc.party_id else None),
                "customer_name": doc.buyer_name,
                "customer_orgnr": doc.buyer_orgnr or "",
                "currency_code": doc.currency_code,
                "exchange_rate": _rate_str(doc.exchange_rate),
                "kid": doc.payment_reference or "",
                "your_ref": doc.buyer_reference or "",
                "order_ref": doc.order_reference or "",
                "subtotal_net": _dec_str(subtotal_net),
                "total_vat": _dec_str(total_vat),
                "total_gross": _dec_str(total_gross),
                "voucher_key": (
                    tx_key_by_pk.get(doc.transaction_pk) if doc.transaction_pk else None
                ),
                "pdf_path": pdf_arc,
                "ehf_xml_path": ehf_arc,
                "extra_attachments": extra_paths,
                "reminders": rem_paths,
                "lines": [
                    {
                        "line_number": ln.line_no,
                        "description": ln.description,
                        "quantity": _rate_str(ln.quantity),
                        "unit": ln.unit_code,
                        "unit_price": _dec_str(ln.unit_price),
                        "discount_pct": _rate_str(ln.discount_rate * Decimal("100")),
                        "account_number": ln.income_account_number,
                        "vat_code": ln.tax_code,
                        "vat_rate": _rate_str(ln.tax_rate * Decimal("100")),
                        "net_amount": _dec_str(ln.net_amount),
                        "vat_amount": _dec_str(ln.vat_amount),
                        "gross_amount": _dec_str(ln.gross_amount),
                    }
                    for ln in doc.lines
                ],
            }
        )
        invoice_csv_rows.append(
            [
                kind,
                doc.document_number or "",
                doc.status.value,
                _fmt_date_no(doc.issue_date),
                _fmt_date_no(doc.due_date),
                doc.buyer_name,
                doc.currency_code,
                _fmt_nok_csv(subtotal_net),
                _fmt_nok_csv(total_vat),
                _fmt_nok_csv(total_gross),
                doc.payment_reference or "",
            ]
        )
    writer.add_json("data/fakturaer.json", invoices_json)
    writer.add_bytes(
        "rapporter/fakturaer.csv",
        _build_csv(
            [
                "Type",
                "Fakturanummer",
                "Status",
                "Fakturadato",
                "Forfallsdato",
                "Kunde",
                "Valuta",
                "Netto",
                "MVA",
                "Brutto",
                "KID",
            ],
            invoice_csv_rows,
        ),
    )
    return invoices_json


async def _export_supplier_invoices(
    db: AsyncSession,
    writer: _DumpWriter,
    *,
    company: Company,
    year: int | None,
    party_key_by_id: dict[int, str],
    tx_key_by_pk: dict[int, str],
) -> list[dict[str, Any]]:
    """Export supplier invoices (``data/leverandorfakturaer.json`` + CSV)."""
    si_rows = list(
        await db.scalars(
            select(SupplierInvoice)
            .options(selectinload(SupplierInvoice.party))
            .where(SupplierInvoice.company_id == company.id)
            .order_by(SupplierInvoice.invoice_date, SupplierInvoice.id)
        )
    )
    if year is not None:
        si_rows = [si for si in si_rows if si.invoice_date.year == year]
    si_json = [
        {
            "supplier_key": party_key_by_id.get(si.party_id),
            "supplier_name": si.party.name if si.party else "",
            "supplier_orgnr": (si.party.orgnr or "") if si.party else "",
            "invoice_number": si.invoice_number,
            "invoice_date": si.invoice_date.isoformat(),
            "due_date": si.due_date.isoformat(),
            "description": si.description,
            "currency_code": si.currency,
            "exchange_rate": _rate_str(si.exchange_rate),
            "net_amount": _dec_str(si.nok_net_total),
            "vat_amount": _dec_str(si.nok_vat_total),
            "gross_amount": _dec_str(si.gross_amount),
            "nok_gross_amount": _dec_str(si.nok_gross_total),
            "is_credit_note": si.is_credit_note,
            "kid": si.payment_reference or "",
            "voucher_key": tx_key_by_pk.get(si.transaction_pk),
        }
        for si in si_rows
    ]
    writer.add_json("data/leverandorfakturaer.json", si_json)
    writer.add_bytes(
        "rapporter/leverandorfakturaer.csv",
        _build_csv(
            [
                "Leverandør",
                "Fakturanummer",
                "Dato",
                "Forfall",
                "Beskrivelse",
                "Valuta",
                "Netto NOK",
                "MVA NOK",
                "Brutto NOK",
            ],
            [
                [
                    si.party.name if si.party else "",
                    si.invoice_number,
                    _fmt_date_no(si.invoice_date),
                    _fmt_date_no(si.due_date),
                    si.description,
                    si.currency,
                    _fmt_nok_csv(si.nok_net_total),
                    _fmt_nok_csv(si.nok_vat_total),
                    _fmt_nok_csv(si.nok_gross_total),
                ]
                for si in si_rows
            ],
        ),
    )
    return si_json


async def _export_fixed_assets(
    db: AsyncSession,
    writer: _DumpWriter,
    *,
    company: Company,
) -> list[dict[str, Any]]:
    """Export fixed assets register (``data/anlegg.json``)."""
    assets = list(
        await db.scalars(
            select(FixedAsset)
            .where(FixedAsset.company_id == company.id)
            .order_by(FixedAsset.acquired_on, FixedAsset.id)
        )
    )
    assets_json = [
        {
            "name": fa.description,
            "asset_account": fa.account_number,
            "depreciation_account": "6010",
            "saldo_group": fa.saldogruppe,
            "acquisition_date": fa.acquired_on.isoformat(),
            "acquisition_cost": _dec_str(fa.cost),
            "investment_grant": _dec_str(fa.grant),
            "opening_year": fa.opening_year,
            "opening_value": _dec_str(fa.opening_value),
            "disposed_date": fa.disposed_on.isoformat() if fa.disposed_on else None,
            "disposal_proceeds": _dec_str(fa.disposal_proceeds),
            "notes": fa.note or "",
        }
        for fa in assets
    ]
    writer.add_json("data/anlegg.json", assets_json)
    return assets_json


async def _export_bank(
    db: AsyncSession,
    storage: DocumentStorage,
    writer: _DumpWriter,
    *,
    company: Company,
) -> list[dict[str, Any]]:
    """Export bank accounts, statements, camt.053 & OCR files, and rules."""
    bank_accounts_json = [
        {
            "label": ba.label or "Bankkonto",
            "account_number": ba.account,
            "iban": ba.iban or "",
            "bic": ba.bic or "",
            "gl_account_number": ba.effective_ledger_account,
            "currency_code": ba.currency,
            "is_primary": ba.is_primary,
            "is_credit_line": False,
        }
        for ba in company.bank_accounts
    ]
    bank_files = list(
        await db.scalars(
            select(BankStatementFile)
            .where(BankStatementFile.company_id == company.id)
            .order_by(BankStatementFile.id)
        )
    )
    bank_file_entries: list[dict[str, Any]] = []
    for bf in bank_files:
        safe_bf = sanitise_filename(bf.filename)
        target = f"bank/id{bf.id}_{safe_bf}"
        bf_bytes, bf_missing = await _load_or_missing(
            storage, bf.storage_key, label=f"kontoutskrift id {bf.id}"
        )
        arc_p: str | None = None
        if bf_bytes is not None:
            arc_p = writer.add_bytes(target, bf_bytes)
        elif bf_missing is not None:
            writer.add_bytes(f"{target}.mangler.txt", bf_missing.encode("utf-8"))
            writer.warnings.append(f"Mangler kontoutskrift id {bf.id}.")
        bank_file_entries.append({"filename": bf.filename, "archive_path": arc_p})

    ocr_files = list(
        await db.scalars(
            select(OcrImportFile)
            .where(OcrImportFile.company_id == company.id)
            .order_by(OcrImportFile.id)
        )
    )
    for ocr_f in ocr_files:
        safe_ocr = sanitise_filename(ocr_f.filename)
        target = f"bank/ocr_id{ocr_f.id}_{safe_ocr}"
        ocr_bytes, ocr_missing = await _load_or_missing(
            storage, ocr_f.storage_key, label=f"OCR-fil id {ocr_f.id}"
        )
        if ocr_bytes is not None:
            writer.add_bytes(target, ocr_bytes)
        elif ocr_missing is not None:
            writer.add_bytes(f"{target}.mangler.txt", ocr_missing.encode("utf-8"))
            writer.warnings.append(f"Mangler OCR-fil id {ocr_f.id}.")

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
    writer.add_json(
        "data/bank.json",
        {
            "bank_accounts": bank_accounts_json,
            "files": bank_file_entries,
            "bank_rules": [
                {
                    "name": r.name,
                    "direction": r.direction,
                    "match_text": r.match_text or r.match_counterparty or "",
                }
                for r in bank_rules
            ],
            "statements": [
                {
                    "statement_id": st.statement_ref,
                    "currency_code": (st.bank_account.currency if st.bank_account else "NOK"),
                    "from_date": st.from_date.isoformat() if st.from_date else None,
                    "to_date": st.to_date.isoformat() if st.to_date else None,
                    "opening_balance": _dec_str(st.opening_balance),
                    "closing_balance": _dec_str(st.closing_balance),
                }
                for st in bank_stmts
            ],
        },
    )
    return bank_accounts_json


async def _export_incoming(
    db: AsyncSession,
    storage: DocumentStorage,
    writer: _DumpWriter,
    *,
    company: Company,
    tx_key_by_pk: dict[int, str],
) -> list[dict[str, Any]]:
    """Export incoming Peppol EHF documents and emailed bilag attachments."""
    incoming_json: list[dict[str, Any]] = []
    incoming_ehf = list(
        await db.scalars(
            select(PeppolIncomingDocument)
            .where(PeppolIncomingDocument.company_id == company.id)
            .order_by(PeppolIncomingDocument.id)
        )
    )
    status_map = {"ny": "ubehandlet", "bokfort": "bokfort", "avvist": "avvist"}
    for ehf_doc in incoming_ehf:
        safe_inv = sanitise_filename(ehf_doc.invoice_number or str(ehf_doc.id))
        xml_arc = writer.add_bytes(
            f"mottatt/ehf/id{ehf_doc.id}_{safe_inv}.xml",
            ehf_doc.ehf_xml.encode("utf-8"),
        )
        incoming_json.append(
            {
                "source": "ehf",
                "sender_name": ehf_doc.seller_name or "",
                "sender_orgnr": ehf_doc.seller_orgnr or "",
                "invoice_number": ehf_doc.invoice_number or "",
                "invoice_date": (ehf_doc.issue_date.isoformat() if ehf_doc.issue_date else None),
                "due_date": ehf_doc.due_date.isoformat() if ehf_doc.due_date else None,
                "currency_code": ehf_doc.currency or "NOK",
                "net_amount": _dec_str(ehf_doc.net_amount),
                "vat_amount": _dec_str(ehf_doc.vat_amount),
                "gross_amount": _dec_str(ehf_doc.gross_amount),
                "kid": ehf_doc.payment_reference or "",
                "bank_account": ehf_doc.seller_bank_account or "",
                "status": status_map.get(ehf_doc.status.value, "ubehandlet"),
                "ehf_xml_path": xml_arc,
                "archive_path": None,
                "voucher_key": (
                    tx_key_by_pk.get(ehf_doc.voucher_id) if ehf_doc.voucher_id else None
                ),
            }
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
        m_target = f"mottatt/epost/id{mail_doc.id}_{safe_name}"
        m_bytes, m_missing = await _load_or_missing(
            storage, mail_doc.storage_key, label=f"mottatt e-postvedlegg id {mail_doc.id}"
        )
        m_arc: str | None = None
        if m_bytes is not None:
            m_arc = writer.add_bytes(m_target, m_bytes)
        elif m_missing is not None:
            writer.add_bytes(f"{m_target}.mangler.txt", m_missing.encode("utf-8"))
            writer.warnings.append(f"Mangler mottatt e-postvedlegg id {mail_doc.id}.")
        incoming_json.append(
            {
                "source": "epost",
                "sender_name": mail_doc.sender_name or mail_doc.sender_email,
                "sender_orgnr": "",
                "invoice_number": "",
                "description": mail_doc.subject,
                "status": status_map.get(mail_doc.status.value, "ubehandlet"),
                "original_filename": mail_doc.filename,
                "archive_path": m_arc,
                "ehf_xml_path": None,
                "voucher_key": (
                    tx_key_by_pk.get(mail_doc.voucher_id) if mail_doc.voucher_id else None
                ),
            }
        )
    writer.add_json("data/mottatt.json", incoming_json)
    return incoming_json


async def _export_payroll(
    db: AsyncSession,
    storage: DocumentStorage,
    writer: _DumpWriter,
    *,
    company: Company,
    year: int | None,
    tx_key_by_pk: dict[int, str],
) -> None:
    """Export payroll runs and payslip PDFs (GDPR: ``fnr_masked`` only, never encrypted fnr)."""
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
    runs_json: list[dict[str, Any]] = []
    for run in payroll_runs:
        run_lines_json: list[dict[str, Any]] = []
        for pl in run.lines:
            payslip_arc: str | None = None
            if pl.payslip_storage_key:
                safe_emp = sanitise_filename(pl.employee_name)
                p_target = (
                    f"lonn/{run.year}/{run.period}_kjoring{run.id}_"
                    f"ansatt{pl.employee_id}_{safe_emp}.pdf"
                )
                p_bytes, p_missing = await _load_or_missing(
                    storage,
                    pl.payslip_storage_key,
                    label=f"lønnsslipp {run.period} linje id {pl.id}",
                )
                if p_bytes is not None:
                    payslip_arc = writer.add_bytes(p_target, p_bytes)
                elif p_missing is not None:
                    writer.add_bytes(f"{p_target}.mangler.txt", p_missing.encode("utf-8"))
                    writer.warnings.append(f"Mangler lønnsslipp {run.period} linje id {pl.id}.")
            run_lines_json.append(
                {
                    "employee_name": pl.employee_name,
                    "gross_taxable": _dec_str(pl.gross_salary),
                    "tax_withheld": _dec_str(pl.forskuddstrekk),
                    "net_pay": _dec_str(pl.net_pay),
                    "aga_amount": _dec_str(pl.aga_amount),
                    "feriepenger_accrued": _dec_str(pl.feriepenger_accrued),
                    "otp_amount": _dec_str(pl.otp_amount),
                    "payslip_path": payslip_arc,
                }
            )
        runs_json.append(
            {
                "year": run.year,
                "month": run.month,
                "pay_date": run.payday.isoformat(),
                "status": run.status,
                "total_gross": _dec_str(run.total_gross),
                "total_tax_withheld": _dec_str(run.total_forskuddstrekk),
                "total_net_pay": _dec_str(run.total_net),
                "total_aga": _dec_str(run.total_aga),
                "voucher_key": (
                    tx_key_by_pk.get(run.transaction_pk) if run.transaction_pk else None
                ),
                "lines": run_lines_json,
            }
        )
    writer.add_json(
        "data/lonn.json",
        {
            "employees": [
                {
                    "employee_number": emp.employee_number or "",
                    "full_name": emp.full_name,
                    "email": emp.email or "",
                    "fnr_masked": emp.fnr_masked,
                    "is_active": emp.is_active,
                }
                for emp in employees
            ],
            "runs": runs_json,
        },
    )
