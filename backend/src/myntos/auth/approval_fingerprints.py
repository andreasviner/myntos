"""Deterministic SHA-256 target fingerprinting for held agent approvals.

Prevents TOCTOU mutation attacks where an agent holds an approval request for
an action referencing a mutable database record (for example ``POST
/faktura/{document_id}/utsted`` on a 18 750 kr draft invoice), then edits that
record to 1 875 000 kr via ``PATCH /faktura/{document_id}`` before the human
presses «Godkjenn».

At hold time (:func:`myntos.auth.approvals.hold`), this module computes a
canonical SHA-256 digest of every record referenced by the request path (and
document-email JSON payload) and stores the 64-character hex hash on
``AgentApproval.target_fingerprint`` (zero PII). Before replay in
``POST .../godkjenninger/{approval_id}/godkjenn``, the fingerprint is
recomputed against the live database; any mismatch refuses execution with HTTP
409 ``approval_target_changed``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Sequence
from typing import Any
from urllib.parse import parse_qs

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth import approval_targets
from myntos.auth._approval_fingerprints_body import _json_safe, coerce_body_int
from myntos.auth._approval_fingerprints_extra import (
    EXTRA_SNAPSHOTTERS,
    SnapshotTargetMissingError,
    compute_body_snapshots,
    snap_company_document,
    snap_mottak_and_series_body,
)
from myntos.auth._approval_fingerprints_ops import (
    company_document_branding_snap,
    company_vat_snap,
    resolved_bank_account_snap,
    snap_skattemelding_validation_job,
    snap_skattemelding_year,
)
from myntos.auth._approval_fingerprints_ops_ledger import (
    snap_bank_payment_instruction,
    snap_loan,
)
from myntos.auth._approval_fingerprints_ops_payroll import opt_str as _str
from myntos.auth._approval_fingerprints_ops_payroll import snap_payroll_run, snap_time_entry
from myntos.auth._approval_fingerprints_ops_settlement import (
    snap_claim_live,
    snap_dividend_live,
    snap_dividend_payout_live,
    snap_loan_event_live,
    snap_sales_document_settlement_state,
    snap_supplier_invoice_settlement_state,
)
from myntos.auth._approval_fingerprints_ops_year import (
    snap_commerce_connection,
    snap_rebill_expense,
)
from myntos.core.clock import oslo_today
from myntos.domain.anlegg.register import get_asset
from myntos.domain.attestering import service as attestering_service
from myntos.domain.bank.service import get_line
from myntos.domain.faktura import portal as faktura_portal
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import totals as faktura_totals
from myntos.domain.faktura.errors import ReminderNotFoundError
from myntos.domain.faktura.models import InvoiceReminder
from myntos.domain.faktura.service import get_document
from myntos.domain.fravaer.models import AbsenceRecord
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.errors import ApprovalChangedError, ApprovalTargetChangedError
from myntos.domain.identity.models import OrganizationRole
from myntos.domain.ledger.models import (
    Company,
    CompanyBankAccount,
    Journal,
    Party,
    PartyType,
    Transaction,
)
from myntos.domain.ledger.parties import get_party
from myntos.domain.ledger.service import get_voucher
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.lonn.models import Employee
from myntos.domain.mottak import service as mottak_service
from myntos.domain.peppol import service as peppol_service
from myntos.domain.periodisering import service as periodisering_service
from myntos.domain.reise import service as reise_service
from myntos.domain.tilbud import service as tilbud_service
from myntos.domain.timer import service as timer_service
from myntos.domain.vaktplan.models import WorkShift, WorkShiftStatus
from myntos.saft.models import ImportPurpose, SaftAccountMapping, SaftImport

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_SALES_DOC_BRANDING_SUFFIXES = (
    "/utsted",
    "/kreditnota",
    "/purringer",
    "/endre-dato",
    "/utsendelse/epost/send",
    "/utsendelse/delingslenker",
    "/utsendelse/purreplan/kjor",
)

SnapshotFn = Callable[[AsyncSession, Company, str, int], Awaitable[dict[str, Any]]]

__all__ = ["ApprovalChangedError", "ApprovalTargetChangedError", "compute_target_fingerprint"]


def _pick(obj: Any, fields: str) -> dict[str, Any]:
    return {field: getattr(obj, field) for field in fields.split()}


async def _snap_sales_document(
    db: AsyncSession, company: Company, path: str, pk: int
) -> dict[str, Any]:
    if "/dokumentarkiv/" in path:
        return await snap_company_document(db, company, path, pk)
    doc = await get_document(db, company=company, document_pk=pk)
    computed = faktura_totals.totals(doc)
    extras = await faktura_portal.list_extra_attachments(db, company=company, document_pk=doc.id)
    settlement_state = await snap_sales_document_settlement_state(db, company, doc)
    norm = path.rstrip("/")
    snap: dict[str, Any] = {
        "kind": "sales_document",
        "document_type": doc.document_type.value,
        "status": doc.status.value,
        **_pick(
            doc,
            "id document_number party_id buyer_name buyer_orgnr buyer_address_line "
            "buyer_postal_code buyer_city buyer_country seller_bank_account seller_iban "
            "seller_bic bank_account_id delivery_place currency_code payment_reference "
            "buyer_reference order_reference sales_order_reference project_reference "
            "project_id note language pdf_style",
        ),
        "buyer_is_business": bool(doc.buyer_is_business),
        "issue_date": _str(doc.issue_date),
        "delivery_date": _str(doc.delivery_date),
        "due_date": _str(doc.due_date),
        "exchange_rate": _str(doc.exchange_rate),
        "exchange_rate_date": _str(doc.exchange_rate_date),
        "payment_reference_auto": bool(doc.payment_reference_auto),
        "dimension_value_ids": sorted(doc.get_dimension_value_ids()),
        "reverse_charge": bool(doc.reverse_charge),
        "document_discount_rate": _str(doc.document_discount_rate),
        "document_discount_amount": _str(doc.document_discount_amount),
        "totals": {
            "tax_exclusive": _str(computed.tax_exclusive),
            "tax_total": _str(computed.tax_total),
            "tax_inclusive": _str(computed.tax_inclusive),
            "payable": _str(computed.payable),
        },
        "lines": [
            {
                **_pick(line, "line_no description unit_code tax_code income_account_number"),
                "quantity": _str(line.quantity),
                "unit_price": _str(line.unit_price),
                "discount_rate": _str(line.discount_rate),
                "tax_rate": _str(line.tax_rate),
                "net_amount": _str(line.net_amount),
                "vat_amount": _str(line.vat_amount),
            }
            for line in doc.lines
        ],
        "extra_attachments": [
            _pick(att, "id filename content_type size_bytes sha256 description") for att in extras
        ],
        **settlement_state,
    }
    if norm.endswith(_SALES_DOC_BRANDING_SUFFIXES):
        snap["company_branding"] = company_document_branding_snap(company)
    if norm.endswith(("/utsted", "/endre-dato")):
        snap["company_vat"] = company_vat_snap(company)
        snap["resolved_bank_account"] = await resolved_bank_account_snap(
            db, company, doc.bank_account_id
        )
        snap["seller_identity"] = (
            company.orgnr,
            company.address_line,
            company.postal_code,
            company.city,
            company.country,
            bool(company.in_foretaksregisteret),
            company.organisation_form,
            company.phone,
            company.website,
        )
    return snap


async def _snap_quote(db: AsyncSession, company: Company, path: str, pk: int) -> dict[str, Any]:
    quote = await tilbud_service.get_quote(db, company=company, quote_id=pk)
    computed = tilbud_service.quote_totals(quote)
    snap: dict[str, Any] = {
        "kind": "quote",
        "id": quote.id,
        "quote_number": quote.quote_number,
        "quote_kind": quote.kind.value,
        "status": quote.status.value,
        "party_id": quote.party_id,
        "buyer_name": quote.buyer_name,
        "buyer_orgnr": quote.buyer_orgnr,
        "buyer_address_line": quote.buyer_address_line,
        "buyer_postal_code": quote.buyer_postal_code,
        "buyer_city": quote.buyer_city,
        "buyer_country": quote.buyer_country,
        "buyer_is_business": bool(quote.buyer_is_business),
        "buyer_reference": quote.buyer_reference,
        "issue_date": _str(quote.issue_date),
        "valid_until": _str(quote.valid_until),
        "delivery_date": _str(quote.delivery_date),
        "language": quote.language,
        "document_discount_rate": _str(quote.document_discount_rate),
        "document_discount_amount": _str(quote.document_discount_amount),
        "intro_text": quote.intro_text,
        "terms_text": quote.terms_text,
        "totals": {
            "tax_exclusive": _str(computed.tax_exclusive),
            "tax_total": _str(computed.tax_total),
            "tax_inclusive": _str(computed.tax_inclusive),
            "payable": _str(computed.payable),
        },
        "lines": [
            {
                "line_no": line.line_no,
                "product_id": line.product_id,
                "description": line.description,
                "quantity": _str(line.quantity),
                "unit": line.unit,
                "unit_price": _str(line.unit_price),
                "discount_percent": _str(line.discount_percent),
                "tax_code": line.tax_code,
                "tax_rate": _str(line.tax_rate),
                "income_account_number": line.income_account_number,
                "net_amount": _str(line.net_amount),
                "vat_amount": _str(line.vat_amount),
            }
            for line in quote.lines
        ],
    }
    if path.rstrip("/").endswith(("/utsendelse/epost/send", "/utsendelse/delingslenker")):
        snap["company_branding"] = company_document_branding_snap(company)
    return snap


async def _snap_supplier_invoice(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    inv = await leverandor_service.get_supplier_invoice(db, company=company, supplier_invoice_id=pk)
    settlement_state = await snap_supplier_invoice_settlement_state(db, company, inv)
    return {
        "kind": "supplier_invoice",
        "id": inv.id,
        "party_id": inv.party_id,
        "party_name": inv.party.name if inv.party is not None else None,
        "invoice_number": inv.invoice_number,
        "invoice_date": _str(inv.invoice_date),
        "due_date": _str(inv.due_date),
        "payment_reference": inv.payment_reference,
        "supplier_bank_account": inv.supplier_bank_account,
        "currency": inv.currency,
        "gross_amount": _str(inv.gross_amount),
        "exchange_rate": _str(inv.exchange_rate),
        "nok_net_total": _str(inv.nok_net_total),
        "nok_vat_total": _str(inv.nok_vat_total),
        "nok_gross_total": _str(inv.nok_gross_total),
        "is_credit_note": bool(inv.is_credit_note),
        "description": inv.description,
        "transaction_pk": inv.transaction_pk,
        **settlement_state,
    }


async def _snap_voucher(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    voucher = await get_voucher(db, company=company, voucher_pk=pk)
    base_q = (
        select(Transaction.id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(Journal.company_id == company.id)
    )
    rev_q = base_q.where(Transaction.reverses_transaction_pk == voucher.id).order_by(Transaction.id)
    cor_q = base_q.where(Transaction.corrects_transaction_pk == voucher.id).order_by(Transaction.id)
    reversed_by_ids = list(await db.scalars(rev_q))
    corrected_by_ids = list(await db.scalars(cor_q))
    return {
        "kind": "voucher",
        "id": voucher.id,
        "transaction_id": voucher.transaction_id,
        "financial_year": voucher.financial_year,
        "period": voucher.period,
        "transaction_date": _str(voucher.transaction_date),
        "description": voucher.description,
        "voucher_type": voucher.voucher_type,
        "source_document_id": voucher.source_document_id,
        "reverses_transaction_pk": voucher.reverses_transaction_pk,
        "corrects_transaction_pk": voucher.corrects_transaction_pk,
        "reversed_by_ids": reversed_by_ids,
        "corrected_by_ids": corrected_by_ids,
        "lines": [
            {
                "account_id": line.account_id,
                "debit": _str(line.debit),
                "credit": _str(line.credit),
                "tax_code_id": line.tax_code_id,
                "tax_code": line.tax_code.code if line.tax_code is not None else None,
                "description": line.description,
            }
            for line in voucher.lines
        ],
    }


async def _snap_recurring_invoice(
    db: AsyncSession, company: Company, path: str, pk: int
) -> dict[str, Any]:
    tpl = await recurring_service.get_recurring(db, company=company, recurring_id=pk)
    resolved_bank = await resolved_bank_account_snap(db, company, tpl.bank_account_id)
    effective_bcc = (
        (tpl.bcc_email or "").strip() or (company.invoice_bcc_email or "").strip() or None
    )
    norm = path.rstrip("/")
    snap: dict[str, Any] = {
        "kind": "recurring_invoice",
        **_pick(
            tpl,
            "id title party_id anchor_day payment_terms_days language pdf_style "
            "currency_code bank_account_id payment_reference_auto delivery_place "
            "buyer_reference order_reference project_reference project_id note "
            "automation_mode delivery_channel recipient_email bcc_email "
            "email_subject email_message lines_json",
        ),
        "party_name": tpl.party.name if tpl.party is not None else None,
        "party_orgnr": tpl.party.orgnr if tpl.party is not None else None,
        "party_email": tpl.party.email if tpl.party is not None else None,
        "party_address_line": tpl.party.address_line if tpl.party is not None else None,
        "party_postal_code": tpl.party.postal_code if tpl.party is not None else None,
        "party_city": tpl.party.city if tpl.party is not None else None,
        "party_country": tpl.party.country if tpl.party is not None else None,
        "interval": str(tpl.interval),
        "next_issue_date": _str(tpl.next_issue_date),
        "end_date": _str(tpl.end_date),
        "resolved_bank_account": resolved_bank,
        "buyer_is_business": bool(tpl.buyer_is_business),
        "reverse_charge": bool(tpl.reverse_charge),
        "dimension_value_ids": sorted(tpl.get_dimension_value_ids()),
        "effective_bcc_email": effective_bcc,
        "include_share_link": bool(tpl.include_share_link),
        "document_discount_rate": _str(tpl.document_discount_rate),
        "document_discount_amount": _str(tpl.document_discount_amount),
        "active": bool(tpl.active),
    }
    if norm.endswith(("/kjor", "/automatisering")):
        snap["company_branding"] = company_document_branding_snap(company)
        snap["company_vat"] = company_vat_snap(company)
    if norm.endswith("/kjor"):
        # Crossing midnight past next_issue_date upgrades a manual /kjor on an
        # auto_send template from draft-only to live § 5-1 issuing & external dispatch.
        snap["will_issue_and_send"] = bool(
            tpl.automation_mode == "auto_send" and tpl.next_issue_date <= oslo_today()
        )
    return snap


async def _snap_reminder(db: AsyncSession, company: Company, path: str, pk: int) -> dict[str, Any]:
    reminder = await db.scalar(
        select(InvoiceReminder).where(
            InvoiceReminder.id == pk, InvoiceReminder.company_id == company.id
        )
    )
    if reminder is None:
        raise ReminderNotFoundError("finner ikke purringen")
    parent_doc = await get_document(db, company=company, document_pk=reminder.sales_document_id)
    settlement_state = await snap_sales_document_settlement_state(db, company, parent_doc)
    snap: dict[str, Any] = {
        "kind": "invoice_reminder",
        "id": reminder.id,
        "sales_document_id": reminder.sales_document_id,
        "reminder_kind": reminder.kind.value,
        "sequence_no": reminder.sequence_no,
        "sent_date": _str(reminder.sent_date),
        "new_due_date": _str(reminder.new_due_date),
        "principal_amount": _str(reminder.principal_amount),
        "fee_amount": _str(reminder.fee_amount),
        "interest_amount": _str(reminder.interest_amount),
        "total_amount": _str(reminder.total_amount),
        "transaction_pk": reminder.transaction_pk,
        "pdf_sha256": reminder.pdf_sha256,
        "invoice_status": parent_doc.status.value,
        "invoice_buyer_name": parent_doc.buyer_name,
        **settlement_state,
    }
    if path.rstrip("/").endswith("/utsendelse/epost/send"):
        snap["company_branding"] = company_document_branding_snap(company)
    return snap


async def _snap_bank_line(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    line = await get_line(db, company=company, line_pk=pk)
    bank_acct = await db.scalar(
        select(CompanyBankAccount).where(
            CompanyBankAccount.id == line.bank_account_id,
            CompanyBankAccount.company_id == company.id,
        )
    )
    return {
        "kind": "bank_statement_line",
        "id": line.id,
        "bank_account_id": line.bank_account_id,
        "bank_account_number": bank_acct.account if bank_acct is not None else None,
        "effective_ledger_account": (
            bank_acct.effective_ledger_account if bank_acct is not None else None
        ),
        "is_matched": bool(line.is_matched),
        "booking_date": _str(line.booking_date),
        "amount": _str(line.amount),
        "direction": str(line.direction),
        "counterparty_name": line.counterparty_name,
        "remittance": line.remittance,
    }


async def _snap_incoming_mail(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    doc = await mottak_service.get_mail_document(db, company=company, mail_id=pk)
    return {
        "kind": "incoming_mail",
        "id": doc.id,
        "status": doc.status.value,
        "filename": doc.filename,
        "sha256": doc.sha256,
        "sender_email": doc.sender_email,
        "subject": doc.subject,
    }


async def _snap_incoming_invoice(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    doc = await peppol_service.get_incoming(db, company=company, incoming_id=pk)
    return {
        "kind": "incoming_ehf",
        "id": doc.id,
        "status": str(doc.status),
        "invoice_number": doc.invoice_number,
        "seller_name": doc.seller_name,
        "gross_amount": _str(doc.gross_amount),
        "currency": doc.currency,
    }


async def _snap_party(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    party = await get_party(db, company=company, party_pk=pk)
    return {
        "kind": "party",
        "party_type": party.party_type.value,
        "reference_required": bool(party.reference_required),
        **_pick(
            party,
            "id party_id name orgnr address_line postal_code city country email "
            "invoice_language default_buyer_reference default_order_reference "
            "is_business balance_account_id",
        ),
    }


async def _snap_asset(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    asset = await get_asset(db, company=company, asset_id=pk)
    return {
        "kind": "fixed_asset",
        **_pick(
            asset,
            "id description saldogruppe rate_variant account_number opening_year "
            "useful_life_years accounting_depreciation_method useful_life_months note",
        ),
        "acquired_on": _str(asset.acquired_on),
        "cost": _str(asset.cost),
        "grant": _str(asset.grant),
        "grant_reduces_cost": bool(asset.grant_reduces_cost),
        "opening_value": _str(asset.opening_value),
        "residual_value": _str(asset.residual_value),
        "depreciation_start_date": _str(asset.depreciation_start_date),
        "disposed_on": _str(asset.disposed_on),
        "disposal_proceeds": _str(asset.disposal_proceeds),
    }


async def _snap_accrual_schedule(
    db: AsyncSession, company: Company, path: str, pk: int
) -> dict[str, Any]:
    schedule = await periodisering_service.get_schedule_row(db, company=company, schedule_id=pk)
    snap: dict[str, Any] = {
        "kind": "accrual_schedule",
        "id": schedule.id,
        "accrual_kind": schedule.kind,
        "description": schedule.description,
        "total_amount": _str(schedule.total_amount),
        "result_account_number": schedule.result_account_number,
        "balance_account_number": schedule.balance_account_number,
        "months": schedule.months,
        "start_year": schedule.start_year,
        "start_month": schedule.start_month,
        "for_omklassifisering": bool(schedule.for_omklassifisering),
        "reclassification_date": _str(schedule.reclassification_date),
        "reclassification_transaction_pk": schedule.reclassification_transaction_pk,
        "reclassification_reversal_transaction_pk": (
            schedule.reclassification_reversal_transaction_pk
        ),
        "source_transaction_pk": schedule.source_transaction_pk,
        "party_id": schedule.party_id,
        "dimension_value_ids": sorted(schedule.dimension_value_ids or []),
        "cancelled_at": _str(schedule.cancelled_at),
        "installments": [
            {
                "id": inst.id,
                "installment_no": inst.installment_no,
                "posting_date": _str(inst.posting_date),
                "amount": _str(inst.amount),
                "status": inst.status,
                "transaction_pk": inst.transaction_pk,
                "reversal_transaction_pk": inst.reversal_transaction_pk,
            }
            for inst in sorted(schedule.installments, key=lambda item: item.installment_no)
        ],
    }
    if path.rstrip("/").endswith("/bokfor"):
        snap["as_of_date"] = _str(oslo_today())
    return snap


async def _snap_attestering_request(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    req = await attestering_service.get_request_row(db, company=company, request_id=pk)
    return {
        "kind": "attestering_request",
        "id": req.id,
        "document_kind": req.document_kind,
        "document_id": req.document_id,
        "amount": _str(req.amount),
        "status": req.status,
    }


async def _saft_mappings(db: AsyncSession, company: Company) -> list[SaftAccountMapping]:
    return list(
        await db.scalars(
            select(SaftAccountMapping)
            .where(SaftAccountMapping.company_id == company.id)
            .order_by(SaftAccountMapping.source_account_id)
        )
    )


async def _snap_saft_import(
    db: AsyncSession, company: Company, path: str, pk: int
) -> dict[str, Any]:
    stmt = select(SaftImport).where(
        SaftImport.id == pk,
        SaftImport.company_id == company.id,
    )
    if "/saft/vedlegg/" in path:
        stmt = stmt.where(SaftImport.purpose == ImportPurpose.VEDLEGG.value)
    job = await db.scalar(stmt)
    if job is None:
        raise SnapshotTargetMissingError("finner ikke innlesingen")

    company_mappings: list[dict[str, Any]] | None = None
    if job.account_mappings is None and job.purpose != ImportPurpose.VEDLEGG.value:
        company_mappings = [
            {
                "source_account_id": row.source_account_id,
                "target_account_number": row.target_account_number,
                "description": row.description,
                "is_bank_account": bool(row.is_bank_account),
            }
            for row in await _saft_mappings(db, company)
        ]

    return {
        "kind": "saft_import",
        "id": job.id,
        "purpose": job.purpose,
        "status": job.status,
        "fra_aar": job.fra_aar,
        "til": _str(job.til),
        "account_mappings": _json_safe(job.account_mappings),
        "company_account_mappings": company_mappings,
        "review": _json_safe(job.review),
        "files": [
            {
                "id": f.id,
                "position": f.position,
                "filename": f.filename,
                "size": f.size,
                "year": f.year,
                "kind": f.kind,
                "storage_key": f.storage_key,
            }
            for f in sorted(job.files, key=lambda item: (item.position, item.id))
        ],
    }


async def _snap_job_id(db: AsyncSession, company: Company, path: str, pk: int) -> dict[str, Any]:
    if "/skattemelding/" in path:
        return await snap_skattemelding_validation_job(
            db, company, str(pk), year=None, json_safe=_json_safe
        )
    return {"kind": "job", "job_id": str(pk)}


_SNAPSHOTTERS: dict[str, SnapshotFn] = {
    "document_id": _snap_sales_document,
    "quote_id": _snap_quote,
    "supplier_invoice_id": _snap_supplier_invoice,
    "credit_note_id": _snap_supplier_invoice,
    "payroll_run_id": snap_payroll_run,
    "claim_id": snap_claim_live,
    "voucher_id": _snap_voucher,
    "recurring_id": _snap_recurring_invoice,
    "reminder_id": _snap_reminder,
    "instruction_id": snap_bank_payment_instruction,
    "line_id": _snap_bank_line,
    "mail_id": _snap_incoming_mail,
    "incoming_id": _snap_incoming_invoice,
    "party_pk": _snap_party,
    "asset_id": _snap_asset,
    "loan_id": snap_loan,
    "loan_event_id": snap_loan_event_live,
    "dividend_id": snap_dividend_live,
    "dividend_payout_id": snap_dividend_payout_live,
    "schedule_id": _snap_accrual_schedule,
    "attestering_request_id": _snap_attestering_request,
    "entry_id": snap_time_entry,
    "expense_id": snap_rebill_expense,
    "party_id": _snap_party,
    "transaction_pk": _snap_voucher,
    "adjustment_id": _snap_voucher,
    "reclassification_id": _snap_voucher,
    "retroactive_id": _snap_voucher,
    "transfer_id": _snap_voucher,
    "import_id": _snap_saft_import,
    "connection_id": snap_commerce_connection,
    "year": snap_skattemelding_year,
    "job_id": _snap_job_id,
    **EXTRA_SNAPSHOTTERS,
}


async def _is_owned_employee_target(
    db: AsyncSession,
    company: Company,
    name: str,
    path: str,
    pk: int,
    *,
    user_id: int | None,
) -> bool:
    """Verify employee self-service ownership before fingerprinting a non-bookkeeper target."""
    if user_id is None:
        return False
    if name == "entry_id":
        if "/timelister/meg/registreringer/" not in path:
            return False
        entry = await timer_service.get_time_entry(db, company=company, entry_id=pk)
        return entry.user_id == user_id
    if name not in {"claim_id", "absence_id", "shift_id"}:
        return False
    own_emp_id = await db.scalar(
        select(Employee.id).where(Employee.company_id == company.id, Employee.user_id == user_id)
    )
    if name == "claim_id":
        if "/ansatt/utlegg/" not in path:
            return False
        claim = await reise_service.get_claim_row(db, company=company, claim_id=pk)
        return (own_emp_id is not None and claim.employee_id == own_emp_id) or (
            claim.employee_id is None and claim.created_by_user_id == user_id
        )
    if name == "absence_id":
        if "/ansatt/fravaer/" not in path or own_emp_id is None:
            return False
        absence = await db.scalar(
            select(AbsenceRecord).where(
                AbsenceRecord.id == pk, AbsenceRecord.company_id == company.id
            )
        )
        return absence is not None and absence.employee_id == own_emp_id
    if "/ansatt/vakter/" not in path or own_emp_id is None:
        return False
    shift = await db.scalar(
        select(WorkShift).where(WorkShift.id == pk, WorkShift.company_id == company.id)
    )
    if shift is None:
        return False
    is_own_visible = (
        shift.employee_id == own_emp_id and shift.status != WorkShiftStatus.UTKAST.value
    )
    is_claiming_open = (
        path.rstrip("/").endswith("/ta")
        and shift.employee_id is None
        and shift.status == WorkShiftStatus.PUBLISERT.value
    )
    return is_own_visible or is_claiming_open


async def _snap_bulk_import_routes(
    db: AsyncSession,
    company: Company,
    path: str,
    *,
    body: bytes | None,
    query: str | None,
    form: str | None,
    files: Sequence[Any] | None,
) -> list[dict[str, Any]]:
    """Snapshot mutable DB targets for SAF-T bilag, migration ZIP/CSV, inbox, and series routes."""
    norm = path.rstrip("/")
    if extra := await snap_mottak_and_series_body(db, company, norm, body):
        return extra
    if not norm.endswith(
        (
            "/saft/bilag",
            "/utvidet/migrering/bilag-zip",
            "/utvidet/migrering/fakturaer-csv",
            "/utvidet/migrering/utgifter-csv",
        )
    ):
        return []
    from myntos.auth._approval_fingerprints_body import coerce_body_bool
    from myntos.auth._approval_fingerprints_ops_year import _extract_uploaded_file_bytes
    from myntos.domain.arsoppgjor import opening
    from myntos.domain.faktura import service as faktura_service
    from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID
    from myntos.saft.models import ImportedDocument

    raw_file = _extract_uploaded_file_bytes(files, field_name="file")
    file_sha256 = hashlib.sha256(raw_file).hexdigest() if raw_file is not None else None
    qs = parse_qs(query or "", keep_blank_values=True)
    if norm.endswith("/saft/bilag"):
        til_val: Any = None
        if form:
            try:
                rt = (pf if isinstance(pf := json.loads(form), dict) else {}).get("til")
                til_val = rt[-1] if isinstance(rt, list) and rt else rt
            except (ValueError, TypeError):
                til_val = None
        imp_q = (
            select(Transaction.id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Journal.company_id == company.id, Journal.journal_id == IMPORT_JOURNAL_ID)
            .order_by(Transaction.id.asc())
        )
        maps, imp_ids = await _saft_mappings(db, company), list(await db.scalars(imp_q))
        fy, ob = await opening.first_year(db, company), await opening.state(db, company=company)
        return [
            {
                "kind": "saft_bilag_import",
                "file_sha256": file_sha256,
                "til": _str(til_val),
                "first_year": fy.year if fy is not None else None,
                "opening_state": _json_safe(ob),
                "import_voucher_ids": imp_ids,
                "mappings": [
                    (m.source_account_id, m.target_account_number, bool(m.is_bank_account))
                    for m in maps
                ],
            }
        ]
    if coerce_body_bool(qs.get("dry_run", [None])[-1]):
        return []
    if norm.endswith("/utvidet/migrering/bilag-zip"):
        tx_q = (
            select(Transaction.id, Transaction.transaction_id, Transaction.transaction_date)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Journal.company_id == company.id, Transaction.posted_at.is_not(None))
            .order_by(Transaction.id.asc())
        )
        doc_q = (
            select(ImportedDocument.sha256)
            .where(ImportedDocument.company_id == company.id)
            .order_by(ImportedDocument.id.asc())
        )
        tx_rows = (await db.execute(tx_q)).all()
        return [
            {
                "kind": "migration_bilag_zip",
                "file_sha256": file_sha256,
                "software": qs.get("software", [None])[-1],
                "vouchers": [(int(r[0]), str(r[1]), _str(r[2])) for r in tx_rows],
                "imported_doc_sha256s": list(await db.scalars(doc_q)),
            }
        ]
    is_sales = norm.endswith("/utvidet/migrering/fakturaer-csv")
    ptype = PartyType.KUNDE if is_sales else PartyType.LEVERANDOR
    party_q = (
        select(Party)
        .where(Party.company_id == company.id, Party.party_type == ptype)
        .order_by(Party.id.asc())
    )
    snap: dict[str, Any] = {
        "kind": "migration_sales_csv" if is_sales else "migration_expenses_csv",
        "file_sha256": file_sha256,
        "vat_registered": bool(company.vat_registered),
        "vat_registered_from": _str(company.vat_registered_from),
        "parties": [
            (p.id, p.name, p.orgnr, p.email, p.is_business, p.balance_account_id)
            for p in await db.scalars(party_q)
        ],
    }
    if is_sales:
        mode = (qs.get("mode", ["utkast"])[-1] or "utkast").strip().lower()
        snap["mode"] = mode
        if mode == "utstedt":
            st = await faktura_service.get_number_series(db, company=company, today=oslo_today())
            pba = await db.scalar(
                select(CompanyBankAccount).where(
                    CompanyBankAccount.company_id == company.id,
                    CompanyBankAccount.is_primary.is_(True),
                )
            )
            snap["number_series"] = _json_safe(st)
            snap["primary_bank"] = (
                (pba.account, pba.iban, pba.bic, pba.ledger_account_number, bool(pba.ocr_enabled))
                if pba
                else None
            )
    return [snap]


async def compute_target_fingerprint(
    db: AsyncSession,
    app: Any,
    company: Company,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    query: str | None = None,
    form: str | None = None,
    files: Sequence[Any] | None = None,
    role: OrganizationRole | None = None,
    user_id: int | None = None,
) -> str | None:
    """Compute a deterministic SHA-256 fingerprint of the target record(s) for a mutating request.

    Returns ``None`` for read-only requests (``GET``) or requests that do not
    act on a pre-existing target record (for example creating a brand-new draft
    or cashflow voucher whose full payload is already frozen in ``body``).

    When ``role`` lacks ``ledger:read`` (for example ``ansatt``), only allowed
    employee self-service paths are fingerprinted and non-owned colleague targets
    are folded to ``{"param": name, "pk": pk, "missing": True}`` identically to
    non-existent rows so holding a request can never act as a mutation oracle.
    """
    if method.upper() not in _MUTATING_METHODS:
        return None

    can_read_books = role is None or has_permission(role, Permission.LEDGER_READ)
    if not can_read_books and not approval_targets._is_allowed_employee_target_path(company, path):
        return None

    # Local import breaks the myntos.auth.approvals <-> myntos.api.errors cycle.
    from myntos.api.errors import is_handled_error

    raw_params = approval_targets.path_parameters(app, method, path)
    targets: list[tuple[str, int]] = []
    job_ids: list[str] = []
    for name, raw in raw_params.items():
        if name == "company_id":
            continue
        if name == "job_id" and "/skattemelding/" in path:
            if raw.strip():
                job_ids.append(raw.strip())
            continue
        cleaned = raw.strip().removeprefix("+")
        if not (cleaned.isascii() and cleaned.isdigit()):
            continue
        targets.append((name, int(cleaned)))

    snapshots: list[dict[str, Any]] = []
    for name, pk in targets:
        if not can_read_books:
            try:
                owned = await _is_owned_employee_target(
                    db, company, name, path, pk, user_id=user_id
                )
            except Exception as exc:
                if not (isinstance(exc, SnapshotTargetMissingError) or is_handled_error(exc)):
                    raise
                owned = False
            if not owned:
                snapshots.append({"param": name, "pk": pk, "missing": True})
                continue
        snap_fn = _SNAPSHOTTERS.get(name)
        if snap_fn is not None:
            try:
                snapshots.append(await snap_fn(db, company, path, pk))
            except Exception as exc:
                if not (isinstance(exc, SnapshotTargetMissingError) or is_handled_error(exc)):
                    raise
                snapshots.append({"param": name, "pk": pk, "missing": True})
            continue
        # Fallback for any other path-addressed record: hash its canonical Myntos description.
        desc = await approval_targets.describe(
            db,
            app,
            company,
            method,
            path,
            role=role,
            user_id=user_id,
            body=body,
            query=query,
            form=form,
            files=files,
        )
        snapshots.append({"param": name, "pk": pk, "described": desc})

    if can_read_books:
        for raw_job_id in job_ids:
            year_val = coerce_body_int(raw_params.get("year") or raw_params.get("aar"))
            snapshots.append(
                await snap_skattemelding_validation_job(
                    db, company, raw_job_id, year=year_val, json_safe=_json_safe
                )
            )

        snapshots.extend(
            await compute_body_snapshots(
                db,
                company,
                path,
                body,
                query=query,
                form=form,
                files=files,
                snap_sales_document=_snap_sales_document,
                snap_supplier_invoice=_snap_supplier_invoice,
                snap_quote=_snap_quote,
                snap_reminder=_snap_reminder,
                snap_bank_line=_snap_bank_line,
                snap_timesheet_period=EXTRA_SNAPSHOTTERS["period_id"],
                snap_voucher=_snap_voucher,
                snap_incoming_mail=_snap_incoming_mail,
                is_handled_error=is_handled_error,
            )
        )
        if not snapshots:
            snapshots.extend(
                await _snap_bulk_import_routes(
                    db, company, path, body=body, query=query, form=form, files=files
                )
            )

    if not snapshots:
        return None

    canonical = json.dumps(
        _json_safe(snapshots), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
