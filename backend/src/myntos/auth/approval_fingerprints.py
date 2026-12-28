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
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth import approval_targets
from myntos.auth._approval_fingerprints_body import _json_safe, coerce_body_int
from myntos.auth._approval_fingerprints_extra import (
    EXTRA_SNAPSHOTTERS,
    SnapshotTargetMissingError,
    compute_body_snapshots,
    snap_company_document,
)
from myntos.auth._approval_fingerprints_ops import (
    snap_skattemelding_validation_job,
    snap_skattemelding_year,
)
from myntos.domain.anlegg.register import get_asset
from myntos.domain.attestering import service as attestering_service
from myntos.domain.bank.service import get_line
from myntos.domain.faktura import portal as faktura_portal
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import totals as faktura_totals
from myntos.domain.faktura.errors import ReminderNotFoundError
from myntos.domain.faktura.models import InvoiceReminder
from myntos.domain.faktura.service import get_document
from myntos.domain.identity.errors import ApprovalChangedError, ApprovalTargetChangedError
from myntos.domain.laan import service as laan_service
from myntos.domain.ledger.models import Company, CompanyBankAccount, Transaction
from myntos.domain.ledger.parties import get_party
from myntos.domain.ledger.service import get_voucher
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.lonn import nav_refund as nav_refund_service
from myntos.domain.lonn import service as lonn_service
from myntos.domain.mottak import service as mottak_service
from myntos.domain.peppol import service as peppol_service
from myntos.domain.periodisering import service as periodisering_service
from myntos.domain.reise import service as reise_service
from myntos.domain.tilbud import service as tilbud_service
from myntos.domain.timer import service as timer_service
from myntos.integrations import ztl_service
from myntos.saft.models import ImportPurpose, SaftAccountMapping, SaftImport

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

SnapshotFn = Callable[[AsyncSession, Company, str, int], Awaitable[dict[str, Any]]]

__all__ = ["ApprovalChangedError", "ApprovalTargetChangedError", "compute_target_fingerprint"]


def _str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


async def _snap_sales_document(
    db: AsyncSession, company: Company, path: str, pk: int
) -> dict[str, Any]:
    if "/dokumentarkiv/" in path:
        return await snap_company_document(db, company, path, pk)
    doc = await get_document(db, company=company, document_pk=pk)
    computed = faktura_totals.totals(doc)
    extras = await faktura_portal.list_extra_attachments(db, company=company, document_pk=doc.id)
    return {
        "kind": "sales_document",
        "id": doc.id,
        "document_type": doc.document_type.value,
        "status": doc.status.value,
        "document_number": doc.document_number,
        "party_id": doc.party_id,
        "buyer_name": doc.buyer_name,
        "buyer_orgnr": doc.buyer_orgnr,
        "buyer_address_line": doc.buyer_address_line,
        "buyer_postal_code": doc.buyer_postal_code,
        "buyer_city": doc.buyer_city,
        "buyer_country": doc.buyer_country,
        "buyer_is_business": bool(doc.buyer_is_business),
        "seller_bank_account": doc.seller_bank_account,
        "seller_iban": doc.seller_iban,
        "seller_bic": doc.seller_bic,
        "bank_account_id": doc.bank_account_id,
        "issue_date": _str(doc.issue_date),
        "delivery_date": _str(doc.delivery_date),
        "delivery_place": doc.delivery_place,
        "due_date": _str(doc.due_date),
        "currency_code": doc.currency_code,
        "exchange_rate": _str(doc.exchange_rate),
        "exchange_rate_date": _str(doc.exchange_rate_date),
        "payment_reference": doc.payment_reference,
        "payment_reference_auto": bool(doc.payment_reference_auto),
        "buyer_reference": doc.buyer_reference,
        "order_reference": doc.order_reference,
        "sales_order_reference": doc.sales_order_reference,
        "project_reference": doc.project_reference,
        "note": doc.note,
        "reverse_charge": bool(doc.reverse_charge),
        "document_discount_rate": _str(doc.document_discount_rate),
        "document_discount_amount": _str(doc.document_discount_amount),
        "language": doc.language,
        "pdf_style": doc.pdf_style,
        "totals": {
            "tax_exclusive": _str(computed.tax_exclusive),
            "tax_total": _str(computed.tax_total),
            "tax_inclusive": _str(computed.tax_inclusive),
            "payable": _str(computed.payable),
        },
        "lines": [
            {
                "line_no": line.line_no,
                "description": line.description,
                "quantity": _str(line.quantity),
                "unit_code": line.unit_code,
                "unit_price": _str(line.unit_price),
                "discount_rate": _str(line.discount_rate),
                "tax_code": line.tax_code,
                "tax_rate": _str(line.tax_rate),
                "income_account_number": line.income_account_number,
                "net_amount": _str(line.net_amount),
                "vat_amount": _str(line.vat_amount),
            }
            for line in doc.lines
        ],
        "extra_attachments": [
            {
                "id": att.id,
                "filename": att.filename,
                "content_type": att.content_type,
                "size_bytes": att.size_bytes,
            }
            for att in extras
        ],
    }


async def _snap_quote(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    quote = await tilbud_service.get_quote(db, company=company, quote_id=pk)
    computed = tilbud_service.quote_totals(quote)
    return {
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


async def _snap_supplier_invoice(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    inv = await leverandor_service.get_supplier_invoice(db, company=company, supplier_invoice_id=pk)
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
    }


async def _snap_payroll_run(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    run = await lonn_service.get_payroll_run(db, company, pk)
    return {
        "kind": "payroll_run",
        "id": run.id,
        "year": run.year,
        "month": run.month,
        "period": run.period,
        "payday": _str(run.payday),
        "status": run.status,
        "is_june_settlement": bool(run.is_june_settlement),
        "halv_skatt": bool(run.halv_skatt),
        "aga_zone": run.aga_zone,
        "aga_rate": _str(run.aga_rate),
        "otp_rate": _str(run.otp_rate),
        "total_gross": _str(run.total_gross),
        "total_holiday_pay_payout": _str(run.total_holiday_pay_payout),
        "total_vacation_deduction": _str(run.total_vacation_deduction),
        "total_forskuddstrekk": _str(run.total_forskuddstrekk),
        "total_net": _str(run.total_net),
        "total_aga": _str(run.total_aga),
        "total_otp": _str(run.total_otp),
        "lines": [
            {
                "employee_id": line.employee_id,
                "employee_name": line.employee_name,
                "base_salary": _str(line.base_salary),
                "bonus": _str(line.bonus),
                "other_taxable": _str(line.other_taxable),
                "vacation_deduction": _str(line.vacation_deduction),
                "holiday_pay_payout": _str(line.holiday_pay_payout),
                "gross_salary": _str(line.gross_salary),
                "forskuddstrekk": _str(line.forskuddstrekk),
                "net_pay": _str(line.net_pay),
            }
            for line in run.lines
        ],
    }


async def _snap_claim(db: AsyncSession, company: Company, path: str, pk: int) -> dict[str, Any]:
    if "/lonn/nav-refusjon/" in path:
        nav = await nav_refund_service.get_nav_refund(db, company, pk)
        return {
            "kind": "nav_refund_claim",
            "id": nav.id,
            "employee_id": nav.employee_id,
            "kind_code": nav.kind,
            "period_from": _str(nav.period_from),
            "period_to": _str(nav.period_to),
            "refund_amount": _str(nav.refund_amount),
            "feriepenger_refund_amount": _str(nav.feriepenger_refund_amount),
            "status": nav.status,
        }
    claim = await reise_service.get_claim_row(db, company=company, claim_id=pk)
    return {
        "kind": "travel_claim",
        "id": claim.id,
        "claim_number": claim.claim_number,
        "claim_type": claim.claim_type,
        "status": claim.status,
        "employee_id": claim.employee_id,
        "claimant_name": claim.claimant_name,
        "title": claim.title,
        "purpose": claim.purpose,
        "destination": claim.destination,
        "rate_scheme": claim.rate_scheme,
        "total_amount": _str(claim.total_amount),
        "tax_free_amount": _str(claim.tax_free_amount),
        "taxable_amount": _str(claim.taxable_amount),
        "items": [
            {
                "line_no": item.line_no,
                "item_kind": item.item_kind,
                "occurred_on": _str(item.occurred_on),
                "description": item.description,
                "km": _str(item.km),
                "quantity": _str(item.quantity),
                "gross_amount": _str(item.gross_amount),
                "tax_free_amount": _str(item.tax_free_amount),
                "taxable_amount": _str(item.taxable_amount),
            }
            for item in claim.items
        ],
    }


async def _snap_voucher(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    voucher = await get_voucher(db, company=company, voucher_pk=pk)
    reversed_by_ids = list(
        await db.scalars(
            select(Transaction.id)
            .where(Transaction.reverses_transaction_pk == voucher.id)
            .order_by(Transaction.id)
        )
    )
    corrected_by_ids = list(
        await db.scalars(
            select(Transaction.id)
            .where(Transaction.corrects_transaction_pk == voucher.id)
            .order_by(Transaction.id)
        )
    )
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
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    tpl = await recurring_service.get_recurring(db, company=company, recurring_id=pk)
    if tpl.bank_account_id is not None:
        bank_row = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.id == tpl.bank_account_id,
                CompanyBankAccount.company_id == company.id,
            )
        )
    else:
        bank_row = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.company_id == company.id,
                CompanyBankAccount.is_primary.is_(True),
            )
        )
    return {
        "kind": "recurring_invoice",
        "id": tpl.id,
        "title": tpl.title,
        "party_id": tpl.party_id,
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
        "payment_terms_days": tpl.payment_terms_days,
        "currency_code": tpl.currency_code,
        "bank_account_id": tpl.bank_account_id,
        "bank_account_number": bank_row.account if bank_row is not None else None,
        "bank_iban": bank_row.iban if bank_row is not None else None,
        "bank_bic": bank_row.bic if bank_row is not None else None,
        "payment_reference_auto": tpl.payment_reference_auto,
        "buyer_is_business": bool(tpl.buyer_is_business),
        "reverse_charge": bool(tpl.reverse_charge),
        "automation_mode": tpl.automation_mode,
        "delivery_channel": tpl.delivery_channel,
        "recipient_email": tpl.recipient_email,
        "bcc_email": tpl.bcc_email,
        "email_subject": tpl.email_subject,
        "email_message": tpl.email_message,
        "include_share_link": bool(tpl.include_share_link),
        "document_discount_rate": _str(tpl.document_discount_rate),
        "document_discount_amount": _str(tpl.document_discount_amount),
        "lines_json": tpl.lines_json,
        "active": bool(tpl.active),
    }


async def _snap_reminder(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    reminder = await db.scalar(
        select(InvoiceReminder).where(
            InvoiceReminder.id == pk, InvoiceReminder.company_id == company.id
        )
    )
    if reminder is None:
        raise ReminderNotFoundError("finner ikke purringen")
    return {
        "kind": "invoice_reminder",
        "id": reminder.id,
        "sales_document_id": reminder.sales_document_id,
        "reminder_kind": reminder.kind.value,
        "sequence_no": reminder.sequence_no,
        "sent_date": _str(reminder.sent_date),
        "new_due_date": _str(reminder.new_due_date),
        "total_amount": _str(reminder.total_amount),
    }


async def _snap_bank_payment_instruction(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    instr = await ztl_service.get_payment_instruction(db, company=company, instruction_id=pk)
    return {
        "kind": "bank_payment_instruction",
        "id": instr.id,
        "source_account": instr.source_account,
        "creditor_name": instr.creditor_name,
        "creditor_account": instr.creditor_account,
        "creditor_bic": instr.creditor_bic,
        "amount": _str(instr.amount),
        "currency": instr.currency,
        "cost_amount": _str(instr.cost_amount),
        "exchange_rate": _str(instr.exchange_rate),
        "kid": instr.kid,
        "message": instr.message,
        "due_date": _str(instr.due_date),
        "status": instr.status,
    }


async def _snap_bank_line(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    line = await get_line(db, company=company, line_pk=pk)
    return {
        "kind": "bank_statement_line",
        "id": line.id,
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
        "id": party.id,
        "party_type": party.party_type.value,
        "party_id": party.party_id,
        "name": party.name,
        "orgnr": party.orgnr,
        "address_line": party.address_line,
        "postal_code": party.postal_code,
        "city": party.city,
        "country": party.country,
        "email": party.email,
        "invoice_language": party.invoice_language,
        "default_buyer_reference": party.default_buyer_reference,
        "default_order_reference": party.default_order_reference,
        "reference_required": bool(party.reference_required),
        "is_business": party.is_business,
        "balance_account_id": party.balance_account_id,
    }


async def _snap_asset(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    asset = await get_asset(db, company=company, asset_id=pk)
    return {
        "kind": "fixed_asset",
        "id": asset.id,
        "description": asset.description,
        "saldogruppe": asset.saldogruppe,
        "rate_variant": asset.rate_variant,
        "account_number": asset.account_number,
        "acquired_on": _str(asset.acquired_on),
        "cost": _str(asset.cost),
        "grant": _str(asset.grant),
        "grant_reduces_cost": bool(asset.grant_reduces_cost),
        "opening_year": asset.opening_year,
        "opening_value": _str(asset.opening_value),
        "useful_life_years": asset.useful_life_years,
        "accounting_depreciation_method": asset.accounting_depreciation_method,
        "useful_life_months": asset.useful_life_months,
        "residual_value": _str(asset.residual_value),
        "depreciation_start_date": _str(asset.depreciation_start_date),
        "disposed_on": _str(asset.disposed_on),
        "disposal_proceeds": _str(asset.disposal_proceeds),
        "note": asset.note,
    }


async def _snap_loan(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    loan = await laan_service.get_loan_row(db, company=company, loan_id=pk)
    return {
        "kind": "company_loan",
        "id": loan.id,
        "name": loan.name,
        "lender_name": loan.lender_name,
        "liability_account_number": loan.liability_account_number,
        "principal_amount": _str(loan.principal_amount),
    }


async def _snap_loan_event(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    event = await laan_service.get_loan_event_row(db, company=company, loan_event_id=pk)
    return {
        "kind": "company_loan_event",
        "id": event.id,
        "event_type": event.event_type,
        "event_date": _str(event.event_date),
        "total_amount": _str(event.total_amount),
    }


async def _snap_dividend(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    dec = await laan_service.get_dividend_row(db, company=company, dividend_id=pk)
    return {
        "kind": "dividend_decision",
        "id": dec.id,
        "fiscal_year": dec.fiscal_year,
        "dividend_kind": dec.kind,
        "total_amount": _str(dec.total_amount),
    }


async def _snap_dividend_payout(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    payout = await laan_service.get_dividend_payout_row(db, company=company, dividend_payout_id=pk)
    return {
        "kind": "dividend_payout",
        "id": payout.id,
        "paid_on": _str(payout.paid_on),
        "amount": _str(payout.amount),
    }


async def _snap_accrual_schedule(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    schedule = await periodisering_service.get_schedule_row(db, company=company, schedule_id=pk)
    return {
        "kind": "accrual_schedule",
        "id": schedule.id,
        "description": schedule.description,
        "total_amount": _str(schedule.total_amount),
        "months": schedule.months,
        "start_year": schedule.start_year,
        "start_month": schedule.start_month,
    }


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


async def _snap_time_entry(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    entry = await timer_service.get_time_entry(db, company=company, entry_id=pk)
    return {
        "kind": "time_entry",
        "id": entry.id,
        "project_id": entry.project_id,
        "worked_on": _str(entry.worked_on),
        "hours": _str(entry.hours),
        "activity": entry.activity,
    }


async def _snap_rebill_expense(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    expense = await timer_service.get_rebill_expense(db, company=company, expense_id=pk)
    return {
        "kind": "project_rebill_expense",
        "id": expense.id,
        "project_id": expense.project_id,
        "description": expense.description,
        "cost_amount": _str(expense.cost_amount),
    }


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
        saved = list(
            await db.scalars(
                select(SaftAccountMapping)
                .where(SaftAccountMapping.company_id == company.id)
                .order_by(SaftAccountMapping.source_account_id)
            )
        )
        company_mappings = [
            {
                "source_account_id": row.source_account_id,
                "target_account_number": row.target_account_number,
                "description": row.description,
                "is_bank_account": bool(row.is_bank_account),
            }
            for row in saved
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
    "payroll_run_id": _snap_payroll_run,
    "claim_id": _snap_claim,
    "voucher_id": _snap_voucher,
    "recurring_id": _snap_recurring_invoice,
    "reminder_id": _snap_reminder,
    "instruction_id": _snap_bank_payment_instruction,
    "line_id": _snap_bank_line,
    "mail_id": _snap_incoming_mail,
    "incoming_id": _snap_incoming_invoice,
    "party_pk": _snap_party,
    "asset_id": _snap_asset,
    "loan_id": _snap_loan,
    "loan_event_id": _snap_loan_event,
    "dividend_id": _snap_dividend,
    "dividend_payout_id": _snap_dividend_payout,
    "schedule_id": _snap_accrual_schedule,
    "attestering_request_id": _snap_attestering_request,
    "entry_id": _snap_time_entry,
    "expense_id": _snap_rebill_expense,
    "party_id": _snap_party,
    "transaction_pk": _snap_voucher,
    "adjustment_id": _snap_voucher,
    "reclassification_id": _snap_voucher,
    "retroactive_id": _snap_voucher,
    "transfer_id": _snap_voucher,
    "import_id": _snap_saft_import,
    "year": snap_skattemelding_year,
    "job_id": _snap_job_id,
    **EXTRA_SNAPSHOTTERS,
}


async def compute_target_fingerprint(
    db: AsyncSession,
    app: Any,
    company: Company,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
) -> str | None:
    """Compute a deterministic SHA-256 fingerprint of the target record(s) for a mutating request.

    Returns ``None`` for read-only requests (``GET``) or requests that do not
    act on a pre-existing target record (for example creating a brand-new draft
    or cashflow voucher whose full payload is already frozen in ``body``).
    """
    if method.upper() not in _MUTATING_METHODS:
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
        desc = await approval_targets.describe(db, app, company, method, path, body=body)
        snapshots.append({"param": name, "pk": pk, "described": desc})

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
            snap_sales_document=_snap_sales_document,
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
        return None

    canonical = json.dumps(snapshots, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
