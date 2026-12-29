"""TOCTOU snapshotters for multi-target settlements, OCR KID matches, offsets & inbox merges.

Companion module to :mod:`myntos.auth._approval_fingerprints_ops` and
:mod:`myntos.auth.approval_fingerprints` covering:

- Live settlement & reminder state for customer ``SalesDocument`` rows
  (``POST .../faktura/{document_id}/{innbetalinger,refusjon,purringer,tapsfor}``)
- Live settlement & credit-note offset state for ``SupplierInvoice`` rows and
  ``SupplierPrepayment`` rows (``POST .../leverandorfakturaer/{credit_note_id}/avregn``
  and ``POST .../leverandorfaktura/forskudd/{prepayment_id}/avregn``)
- Live KID-evaluated invoice matches for ``POST .../betalinger/ocr/{ocr_file_id}/bokfor``
- Body-referenced allocations for ``POST .../bank/linjer/{line_id}/flere-fakturaer``
- Body-referenced ``extra_mail_ids`` for ``POST .../mottak/epost/{mail_id}/bokfor``
"""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.aksjonaer.models import ShareClass, Shareholder
from myntos.auth._approval_fingerprints_ops_payroll import (
    opt_str as _str,
)
from myntos.auth._approval_fingerprints_ops_payroll import (
    snap_amelding_a07_fetch,
    snap_nav_lps_sync,
)
from myntos.core.clock import oslo_today
from myntos.domain.bank import ocr as ocr_service
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    OcrImportFile,
)
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceReminder,
    InvoiceStatus,
    SalesDocument,
)
from myntos.domain.laan import service as laan_service
from myntos.domain.ledger.models import Account, Company, CompanyBankAccount
from myntos.domain.leverandor import prepayments as leverandor_prepayments
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import (
    SupplierCreditNoteApplication,
    SupplierInvoice,
)
from myntos.domain.lonn import nav_refund as nav_refund_service
from myntos.domain.lonn.models import Employee
from myntos.domain.reise import service as reise_service
from myntos.domain.skatt_ekstra.models import CustomsDeclaration
from myntos.domain.verdipapirer import csv_import as verdipapirer_csv_import
from myntos.domain.verdipapirer.models import OwnedSecurity
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingGrunnlag

SnapshotFn = Callable[[AsyncSession, Company, str, int], Awaitable[dict[str, Any]]]
CoerceIntFn = Callable[[Any], int | None]
CoerceBoolFn = Callable[[Any], bool | None]


def _pii_sha256(value: str | None) -> str | None:
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


async def snap_sales_document_settlement_state(
    db: AsyncSession, company: Company, doc: SalesDocument
) -> dict[str, Any]:
    """Snapshot live settlements/refunds and issued reminders for a ``SalesDocument``."""
    if doc.status is InvoiceStatus.UTKAST:
        return {"settlement": None, "refund_settlement": None, "reminders": []}

    settlement_snap: dict[str, Any] | None = None
    refund_snap: dict[str, Any] | None = None
    if doc.document_type is DocumentType.KREDITNOTA:
        ref = await faktura_payments.refund_settlement_of(db, company=company, document=doc)
        if ref is not None:
            refund_snap = {
                "refunded": _str(ref.refunded),
                "remaining_refundable": _str(ref.remaining_refundable),
                "refunded_nok": _str(ref.refunded_nok),
                "remaining_refundable_nok": _str(ref.remaining_refundable_nok),
                "refunds": [
                    {
                        "voucher_id": r.voucher_id,
                        "refunded_on": _str(r.refunded_on),
                        "amount": _str(r.amount),
                        "payment_account": r.payment_account,
                        "paid_nok": _str(r.paid_nok),
                    }
                    for r in ref.refunds
                ],
            }
    else:
        st = await faktura_payments.settlement_of(db, company=company, document=doc)
        if st is not None:
            settlement_snap = {
                "state": st.state.value,
                "paid": _str(st.paid),
                "outstanding": _str(st.outstanding),
                "reminder_charges": _str(st.reminder_charges),
                "written_off": _str(st.written_off),
                "credited": _str(st.credited),
                "overpayment_total": _str(st.overpayment_total),
                "write_off_voucher_id": st.write_off_voucher_id,
                "payments": [
                    {
                        "voucher_id": p.voucher_id,
                        "paid_on": _str(p.paid_on),
                        "amount": _str(p.amount),
                        "payment_account": p.payment_account,
                        "paid_nok": _str(p.paid_nok),
                    }
                    for p in st.payments
                ],
            }

    reminders = list(
        await db.scalars(
            select(InvoiceReminder)
            .where(
                InvoiceReminder.company_id == company.id,
                InvoiceReminder.sales_document_id == doc.id,
            )
            .order_by(InvoiceReminder.sequence_no.asc(), InvoiceReminder.id.asc())
        )
    )
    return {
        "settlement": settlement_snap,
        "refund_settlement": refund_snap,
        "reminders": [
            {
                "id": rem.id,
                "sequence_no": rem.sequence_no,
                "kind": rem.kind.value,
                "sent_date": _str(rem.sent_date),
                "new_due_date": _str(rem.new_due_date),
                "principal_amount": _str(rem.principal_amount),
                "fee_amount": _str(rem.fee_amount),
                "interest_amount": _str(rem.interest_amount),
                "total_amount": _str(rem.total_amount),
                "transaction_pk": rem.transaction_pk,
            }
            for rem in reminders
        ],
    }


async def snap_supplier_invoice_settlement_state(
    db: AsyncSession, company: Company, inv: SupplierInvoice
) -> dict[str, Any]:
    """Snapshot live 2400 settlement state and credit-note offset applications."""
    st = await leverandor_service.settlement_of(db, company=company, invoice=inv)
    apps = list(
        await db.scalars(
            select(SupplierCreditNoteApplication)
            .where(
                SupplierCreditNoteApplication.company_id == company.id,
                or_(
                    SupplierCreditNoteApplication.credit_note_id == inv.id,
                    SupplierCreditNoteApplication.supplier_invoice_id == inv.id,
                ),
            )
            .order_by(SupplierCreditNoteApplication.id.asc())
        )
    )
    return {
        "settlement": {
            "payment_state": st.payment_state.value,
            "paid_amount": _str(st.paid_amount),
            "outstanding": _str(st.outstanding),
            "paid_nok": _str(st.paid_nok),
            "outstanding_nok": _str(st.outstanding_nok),
            "reversed_by_voucher_id": st.reversed_by_voucher_id,
            "payments": [
                {
                    "voucher_id": p.voucher_id,
                    "paid_on": _str(p.paid_on),
                    "amount": _str(p.amount),
                    "payment_account": p.payment_account,
                    "paid_nok": _str(p.paid_nok),
                }
                for p in st.payments
            ],
        },
        "credit_note_applications": [
            {
                "id": app.id,
                "credit_note_id": app.credit_note_id,
                "supplier_invoice_id": app.supplier_invoice_id,
                "applied_amount": _str(app.applied_amount),
                "applied_date": _str(app.applied_date),
                "voucher_id": app.voucher_id,
                "reversed_by_voucher_id": app.reversed_by_voucher_id,
            }
            for app in apps
        ],
    }


async def snap_ocr_file_live(
    db: AsyncSession,
    company: Company,
    _path: str,
    pk: int,
    *,
    missing_error_cls: type[Exception],
) -> dict[str, Any]:
    """Snapshot ``OcrImportFile`` metadata plus live evaluated KID invoice matches/balances."""
    row = await db.scalar(
        select(OcrImportFile).where(OcrImportFile.id == pk, OcrImportFile.company_id == company.id)
    )
    if row is None:
        raise missing_error_cls("finner ikke OCR-filen")
    items, matched_count, settled_count = await ocr_service._evaluate_items(
        db, company=company, raw_items=row.items_json
    )
    return {
        "kind": "ocr_import_file",
        "id": row.id,
        "filename": row.filename,
        "sha256": row.sha256,
        "status": row.status,
        "total_count": row.total_count,
        "matched_count": matched_count,
        "settled_count": settled_count,
        "total_amount": _str(row.total_amount),
        "evaluated_items": [
            {
                "index": item.index,
                "payment_date": _str(item.payment_date),
                "amount": _str(item.amount),
                "currency": item.currency,
                "kid": item.kid,
                "match_status": item.match_status,
                "document_id": item.document_id,
                "document_number": item.document_number,
                "invoice_outstanding": _str(item.invoice_outstanding),
                "settled_voucher_id": item.settled_voucher_id,
            }
            for item in sorted(items, key=lambda entry: entry.index)
        ],
    }


async def snap_supplier_prepayment_live(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    """Snapshot ``SupplierPrepayment`` plus all existing offset applications & remaining balance."""
    row = await leverandor_prepayments.get_prepayment_row(db, company=company, prepayment_id=pk)
    return {
        "kind": "supplier_prepayment",
        "id": row.id,
        "party_id": row.party_id,
        "prepayment_account_code": row.prepayment_account_code,
        "payment_account_code": row.payment_account_code,
        "payment_date": _str(row.payment_date),
        "amount": _str(row.amount),
        "voucher_id": row.voucher_id,
        "reversed_by_voucher_id": row.reversed_by_voucher_id,
        "applications": [
            {
                "id": app.id,
                "supplier_invoice_id": app.supplier_invoice_id,
                "applied_amount": _str(app.applied_amount),
                "applied_date": _str(app.applied_date),
                "voucher_id": app.voucher_id,
                "reversed_by_voucher_id": app.reversed_by_voucher_id,
            }
            for app in sorted(row.applications, key=lambda item: item.id)
        ],
    }


async def snap_bank_flere_fakturaer(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    snap_sales_document: SnapshotFn,
    snap_supplier_invoice: SnapshotFn,
    coerce_positive_int: CoerceIntFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot body customer & supplier allocations for ``/bank/linjer/{id}/flere-fakturaer``."""
    snapshots: list[dict[str, Any]] = []
    raw_cust = parsed.get("allocations")
    if isinstance(raw_cust, list):
        seen_docs: set[int] = set()
        for entry in raw_cust:
            if not isinstance(entry, dict):
                continue
            doc_pk = coerce_positive_int(entry.get("document_id"))
            if doc_pk is None:
                snapshots.append(
                    {
                        "kind": "multi_match_customer_allocation",
                        "invalid_document_id": _str(entry.get("document_id")),
                    }
                )
                continue
            if doc_pk in seen_docs:
                continue
            seen_docs.add(doc_pk)
            try:
                snapshots.append(await snap_sales_document(db, company, normalized_path, doc_pk))
            except Exception as exc:
                if not (isinstance(exc, LookupError) or is_handled_error(exc)):
                    raise
                snapshots.append({"kind": "sales_document", "pk": doc_pk, "missing": True})

    raw_supp = parsed.get("supplier_allocations")
    if isinstance(raw_supp, list):
        seen_invs: set[int] = set()
        for entry in raw_supp:
            if not isinstance(entry, dict):
                continue
            inv_pk = coerce_positive_int(entry.get("supplier_invoice_id"))
            if inv_pk is None:
                snapshots.append(
                    {
                        "kind": "multi_match_supplier_allocation",
                        "invalid_supplier_invoice_id": _str(entry.get("supplier_invoice_id")),
                    }
                )
                continue
            if inv_pk in seen_invs:
                continue
            seen_invs.add(inv_pk)
            try:
                snapshots.append(await snap_supplier_invoice(db, company, normalized_path, inv_pk))
            except Exception as exc:
                if not (isinstance(exc, LookupError) or is_handled_error(exc)):
                    raise
                snapshots.append({"kind": "supplier_invoice", "pk": inv_pk, "missing": True})
    return snapshots


async def snap_supplier_avregn_body(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    snap_supplier_invoice: SnapshotFn,
    coerce_positive_int: CoerceIntFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot target ``supplier_invoice_id`` & implicit date for credit-note/prepayment offset."""
    raw_inv = parsed.get("supplier_invoice_id")
    inv_pk = coerce_positive_int(raw_inv)
    raw_amt = parsed.get("applied_amount") if "applied_amount" in parsed else parsed.get("amount")
    raw_date = parsed.get("applied_date")
    auto_amount = raw_amt is None or (isinstance(raw_amt, str) and not raw_amt.strip())
    auto_date = raw_date is None or (isinstance(raw_date, str) and not raw_date.strip())

    meta: dict[str, Any] = {
        "kind": "supplier_offset_target",
        "auto_amount": auto_amount,
        "auto_date": auto_date,
    }
    if auto_date:
        meta["as_of_date"] = _str(oslo_today())
    if inv_pk is None:
        meta["invalid_supplier_invoice_id"] = _str(raw_inv)
        return [meta]
    try:
        meta["target_invoice"] = await snap_supplier_invoice(db, company, normalized_path, inv_pk)
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        meta["target_invoice"] = {"pk": inv_pk, "missing": True}
    return [meta]


async def snap_mottak_epost_extra_mails(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    snap_incoming_mail: SnapshotFn,
    coerce_positive_int: CoerceIntFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot body ``extra_mail_ids`` archived by ``/mottak/epost/{id}/bokfor``."""
    raw_ids = parsed.get("extra_mail_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        return []
    snapshots: list[dict[str, Any]] = []
    seen: set[int] = set()
    for raw_id in raw_ids:
        pk = coerce_positive_int(raw_id)
        if pk is None:
            snapshots.append({"kind": "extra_mail_id", "invalid_id": _str(raw_id)})
            continue
        if pk in seen:
            continue
        seen.add(pk)
        try:
            snapshots.append(await snap_incoming_mail(db, company, normalized_path, pk))
        except Exception as exc:
            if not (isinstance(exc, LookupError) or is_handled_error(exc)):
                raise
            snapshots.append({"kind": "incoming_mail", "pk": pk, "missing": True})
    return snapshots


async def snap_skattekort_fetch(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    coerce_int: CoerceIntFn,
    coerce_positive_int: CoerceIntFn,
) -> list[dict[str, Any]]:
    """Snapshot employees and company identity targeted by ``POST .../lonn/skattekort/hent``."""
    year = coerce_int(parsed.get("year"))
    raw_emp_ids = parsed.get("employee_ids")
    requested_ids: list[int] | None = None
    if isinstance(raw_emp_ids, list) and raw_emp_ids:
        requested_ids = []
        seen: set[int] = set()
        for raw_id in raw_emp_ids:
            pk = coerce_positive_int(raw_id)
            if pk is not None and pk not in seen:
                seen.add(pk)
                requested_ids.append(pk)

    stmt = select(Employee).where(Employee.company_id == company.id)
    if requested_ids is not None:
        stmt = stmt.where(Employee.id.in_(requested_ids))
    else:
        stmt = stmt.where(Employee.is_active.is_(True))
    employees = list(await db.scalars(stmt.order_by(Employee.id.asc())))
    return [
        {
            "kind": "skattekort_fetch",
            "year": year,
            "company_orgnr": company.orgnr,
            "requested_employee_ids": requested_ids,
            "employees": [
                {
                    "id": emp.id,
                    "is_active": bool(emp.is_active),
                    "fnr_hmac": emp.fnr_hmac,
                }
                for emp in employees
            ],
        }
    ]


async def snap_fx_payment_validate(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    coerce_positive_int: CoerceIntFn,
) -> list[dict[str, Any]]:
    """Snapshot address, account/consent & item for ``POST .../bankkobling/valuta/valider``."""
    conn_id = coerce_positive_int(parsed.get("connected_account_id"))
    conn_snap: dict[str, Any] | None = None
    if conn_id is not None:
        acct = await db.scalar(
            select(BankConnectedAccount).where(
                BankConnectedAccount.id == conn_id,
                BankConnectedAccount.company_id == company.id,
            )
        )
        if acct is None:
            conn_snap = {"pk": conn_id, "missing": True}
        else:
            conn_snap = {
                "id": acct.id,
                "consent_id": acct.consent_id,
                "provider": acct.provider,
                "external_account_id": acct.external_account_id,
                "bic": acct.bic,
                "bban": acct.bban,
                "iban": acct.iban,
                "country": acct.country,
            }

    consent_id = coerce_positive_int(parsed.get("consent_id"))
    consent_snap: dict[str, Any] | None = None
    if consent_id is not None:
        consent = await db.scalar(
            select(BankConsent).where(
                BankConsent.id == consent_id,
                BankConsent.company_id == company.id,
            )
        )
        if consent is None:
            consent_snap = {"pk": consent_id, "missing": True}
        else:
            consent_snap = {
                "id": consent.id,
                "provider": consent.provider,
                "status": consent.status,
                "bic": consent.bic,
                "expires_at": _str(consent.expires_at),
                "revoked_at": _str(consent.revoked_at),
            }

    raw_item = parsed.get("item")
    item_snap = (
        {
            "creditor_name": _str(raw_item.get("creditor_name")),
            "creditor_account": _str(raw_item.get("creditor_account")),
            "amount": _str(raw_item.get("amount")),
            "currency": _str(raw_item.get("currency")),
            "due_date": _str(raw_item.get("due_date")),
            "creditor_country": _str(raw_item.get("creditor_country")),
            "creditor_bic": _str(raw_item.get("creditor_bic")),
        }
        if isinstance(raw_item, dict)
        else None
    )
    return [
        {
            "kind": "fx_payment_validate",
            "company_orgnr": company.orgnr,
            "address_line": company.address_line,
            "postal_code": company.postal_code,
            "city": company.city,
            "connected_account": conn_snap,
            "consent": consent_snap,
            "item": item_snap,
        }
    ]


async def snap_open_banking_consent_init(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    coerce_int: CoerceIntFn,
    coerce_positive_int: CoerceIntFn,
) -> list[dict[str, Any]]:
    """Snapshot company account & consents targeted by ``POST .../bankkobling/samtykke``."""
    bank_account_id = coerce_positive_int(parsed.get("bank_account_id"))
    bank_acct_snap: dict[str, Any] | None = None
    if bank_account_id is not None:
        ba = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.id == bank_account_id,
                CompanyBankAccount.company_id == company.id,
            )
        )
        if ba is None:
            bank_acct_snap = {"pk": bank_account_id, "missing": True}
        else:
            bank_acct_snap = {
                "id": ba.id,
                "account": ba.account,
                "is_primary": bool(ba.is_primary),
            }

    existing_consents = list(
        await db.scalars(
            select(BankConsent)
            .where(BankConsent.company_id == company.id)
            .order_by(BankConsent.id.asc())
        )
    )
    return [
        {
            "kind": "open_banking_consent_init",
            "company_orgnr": company.orgnr,
            "provider": _str(parsed.get("provider")),
            "bic": _str(parsed.get("bic")),
            "country_code": _str(parsed.get("country_code")),
            "usage": _str(parsed.get("usage")),
            "valid_days": coerce_int(parsed.get("valid_days")),
            "redirect_uri": _str(parsed.get("redirect_uri")),
            "organization_number_override": _str(parsed.get("organization_number_override")),
            "bank_account": bank_acct_snap,
            "existing_consents": [
                {
                    "id": c.id,
                    "provider": c.provider,
                    "status": c.status,
                    "bic": c.bic,
                    "expires_at": _str(c.expires_at),
                    "revoked_at": _str(c.revoked_at),
                }
                for c in existing_consents
            ],
        }
    ]


async def snap_claim_live(db: AsyncSession, company: Company, path: str, pk: int) -> dict[str, Any]:
    """Snapshot ``NavRefundClaim`` or ``TravelClaim`` including GL accounts, VAT codes & links."""
    if "/lonn/nav-refusjon/" in path:
        nav = await nav_refund_service.get_nav_refund(db, company, pk)
        return {
            "kind": "nav_refund_claim",
            "id": nav.id,
            "employee_id": nav.employee_id,
            "kind_code": nav.kind,
            "period_from": _str(nav.period_from),
            "period_to": _str(nav.period_to),
            "booked_date": _str(nav.booked_date),
            "paid_date": _str(nav.paid_date),
            "refund_amount": _str(nav.refund_amount),
            "feriepenger_refund_amount": _str(nav.feriepenger_refund_amount),
            "aga_rate": _str(nav.aga_rate),
            "aga_refund_amount": _str(nav.aga_refund_amount),
            "status": nav.status,
            "accrual_voucher_id": nav.accrual_voucher_id,
            "payout_voucher_id": nav.payout_voucher_id,
        }
    claim = await reise_service.get_claim_row(db, company=company, claim_id=pk)
    return {
        "kind": "travel_claim",
        "id": claim.id,
        "claim_number": claim.claim_number,
        "claim_type": claim.claim_type,
        "status": claim.status,
        "employee_id": claim.employee_id,
        "payroll_run_id": claim.payroll_run_id,
        "claimant_name": claim.claimant_name,
        "title": claim.title,
        "purpose": claim.purpose,
        "departure_at": _str(claim.departure_at),
        "return_at": _str(claim.return_at),
        "destination": claim.destination,
        "rate_scheme": claim.rate_scheme,
        "total_amount": _str(claim.total_amount),
        "tax_free_amount": _str(claim.tax_free_amount),
        "taxable_amount": _str(claim.taxable_amount),
        "transaction_pk": claim.transaction_pk,
        "payout_transaction_pk": claim.payout_transaction_pk,
        "reversal_transaction_pk": claim.reversal_transaction_pk,
        "payout_reversal_transaction_pk": claim.payout_reversal_transaction_pk,
        "items": [
            {
                "line_no": item.line_no,
                "item_kind": item.item_kind,
                "occurred_on": _str(item.occurred_on),
                "description": item.description,
                "from_place": item.from_place,
                "to_place": item.to_place,
                "vehicle_reg": item.vehicle_reg,
                "km": _str(item.km),
                "project_id": item.project_id,
                "passengers": item.passengers,
                "trailer": bool(item.trailer),
                "off_road": bool(item.off_road),
                "diett_type": item.diett_type,
                "country_code": item.country_code,
                "quantity": _str(item.quantity),
                "breakfast_covered": bool(item.breakfast_covered),
                "lunch_covered": bool(item.lunch_covered),
                "dinner_covered": bool(item.dinner_covered),
                "gross_amount": _str(item.gross_amount),
                "currency": item.currency,
                "foreign_amount": _str(item.foreign_amount),
                "exchange_rate": _str(item.exchange_rate),
                "tax_code": item.tax_code,
                "account_number": item.account_number,
                "tax_free_amount": _str(item.tax_free_amount),
                "taxable_amount": _str(item.taxable_amount),
            }
            for item in claim.items
        ],
    }


async def snap_loan_event_live(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    """Snapshot a ``CompanyLoanEvent`` including split amounts, accounts, and voucher links."""
    event = await laan_service.get_loan_event_row(db, company=company, loan_event_id=pk)
    return {
        "kind": "company_loan_event",
        "id": event.id,
        "loan_id": event.loan_id,
        "event_type": event.event_type,
        "event_date": _str(event.event_date),
        "principal_amount": _str(event.principal_amount),
        "interest_amount": _str(event.interest_amount),
        "fee_amount": _str(event.fee_amount),
        "total_amount": _str(event.total_amount),
        "settlement_mode": event.settlement_mode,
        "interest_account_number": event.interest_account_number,
        "transaction_pk": event.transaction_pk,
        "reversal_transaction_pk": event.reversal_transaction_pk,
    }


async def snap_dividend_live(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    """Snapshot a ``DividendDecision`` including date, status, provision links, and payouts."""
    dec = await laan_service.get_dividend_row(db, company=company, dividend_id=pk)
    return {
        "kind": "dividend_decision",
        "id": dec.id,
        "fiscal_year": dec.fiscal_year,
        "decision_date": _str(dec.decision_date),
        "dividend_kind": dec.kind,
        "total_amount": _str(dec.total_amount),
        "status": dec.status,
        "provision_transaction_pk": dec.provision_transaction_pk,
        "provision_reversal_pk": dec.provision_reversal_pk,
        "notes": dec.notes,
        "payouts": [
            {
                "id": p.id,
                "paid_on": _str(p.paid_on),
                "amount": _str(p.amount),
                "payment_account": p.payment_account,
                "transaction_pk": p.transaction_pk,
                "reversal_transaction_pk": p.reversal_transaction_pk,
            }
            for p in sorted(dec.payouts, key=lambda item: (item.paid_on, item.id))
        ],
    }


async def snap_dividend_payout_live(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    """Snapshot a ``DividendPayout`` including decision link, account, and voucher links."""
    payout = await laan_service.get_dividend_payout_row(db, company=company, dividend_payout_id=pk)
    return {
        "kind": "dividend_payout",
        "id": payout.id,
        "decision_id": payout.decision_id,
        "paid_on": _str(payout.paid_on),
        "amount": _str(payout.amount),
        "payment_account": payout.payment_account,
        "transaction_pk": payout.transaction_pk,
        "reversal_transaction_pk": payout.reversal_transaction_pk,
    }


async def snap_verdipapirer_csv_import(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
) -> list[dict[str, Any]]:
    """Snapshot brokerage cash account & company securities for ``/verdipapirer/csv/importer``."""
    raw_cash = parsed.get("cash_account_code")
    requested_cash = raw_cash.strip() if isinstance(raw_cash, str) and raw_cash.strip() else None
    effective_cash = requested_cash or await verdipapirer_csv_import._default_cash_account(
        db, company
    )
    cash_acct = await db.scalar(
        select(Account).where(
            Account.company_id == company.id,
            Account.account_number == effective_cash,
        )
    )
    securities = list(
        await db.scalars(
            select(OwnedSecurity)
            .where(OwnedSecurity.company_id == company.id)
            .options(selectinload(OwnedSecurity.transactions))
            .order_by(OwnedSecurity.id.asc())
        )
    )
    return [
        {
            "kind": "verdipapirer_csv_import",
            "effective_cash_account": effective_cash,
            "cash_account_active": bool(cash_acct.is_active) if cash_acct is not None else None,
            "cash_account_is_bank": (
                bool(cash_acct.is_bank_account) if cash_acct is not None else None
            ),
            "securities": [
                {
                    "id": sec.id,
                    "security_type": sec.security_type,
                    "name": sec.name,
                    "isin": sec.isin,
                    "country_code": sec.country_code,
                    "account_code": sec.account_code,
                    "broker_account_number": sec.broker_account_number,
                    "quantity": _str(sec.quantity),
                    "acquisition_cost": _str(sec.acquisition_cost),
                    "book_value_adjustment": _str(sec.book_value_adjustment),
                    "fritaksmetoden_eligible": bool(sec.fritaksmetoden_eligible),
                    "transactions": [
                        {
                            "id": tx.id,
                            "event_type": tx.event_type,
                            "event_date": _str(tx.event_date),
                            "quantity": _str(tx.quantity),
                            "gross_amount": _str(tx.gross_amount),
                            "fee_amount": _str(tx.fee_amount),
                            "withholding_tax": _str(tx.withholding_tax),
                            "reversal_transaction_pk": tx.reversal_transaction_pk,
                            "note": tx.note,
                        }
                        for tx in sorted(sec.transactions, key=lambda item: item.id)
                        if tx.reversal_transaction_pk is None
                    ],
                }
                for sec in securities
            ],
        }
    ]


async def snap_outbound_fetch_send(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    query: str | None = None,
    file_sha256: str | None = None,
    coerce_int: CoerceIntFn,
    coerce_bool: CoerceBoolFn,
) -> list[dict[str, Any]]:
    """Snapshot mutable DB targets for outbound ``key_send`` pull/prefill & CSV/A07 imports."""
    if normalized_path.endswith(
        ("/fravaer/nav/forespoersler/hent", "/fravaer/nav/sykmeldinger/hent")
    ):
        return await snap_nav_lps_sync(db, company, normalized_path, parsed)

    if normalized_path.endswith(
        ("/amelding/avstemming/hent", "/amelding/import-a07/hent", "/amelding/import-a07/fil")
    ):
        return await snap_amelding_a07_fetch(
            db,
            company,
            normalized_path,
            parsed,
            query=query,
            file_sha256=file_sha256,
            coerce_int=coerce_int,
            coerce_bool=coerce_bool,
        )

    if normalized_path.endswith("/verdipapirer/csv/importer"):
        return await snap_verdipapirer_csv_import(db, company, parsed)

    if normalized_path.endswith("/skattemelding/hent-fjoraret"):
        aar = coerce_int(parsed.get("aar"))
        grunnlag = (
            await db.scalar(
                select(SkattemeldingGrunnlag).where(
                    SkattemeldingGrunnlag.company_id == company.id,
                    SkattemeldingGrunnlag.year == aar,
                )
            )
            if aar is not None
            else None
        )
        prior_filings = (
            list(
                await db.scalars(
                    select(SkattemeldingFiling)
                    .where(
                        SkattemeldingFiling.company_id == company.id,
                        SkattemeldingFiling.year == aar - 1,
                    )
                    .order_by(SkattemeldingFiling.id.asc())
                )
            )
            if aar is not None
            else []
        )
        return [
            {
                "kind": "skattemelding_hent_fjoraret",
                "year": aar,
                "company_orgnr": company.orgnr,
                "grunnlag": (
                    {
                        "fremfoert_underskudd": _str(grunnlag.fremfoert_underskudd),
                        "midlertidige_forskjeller": grunnlag.midlertidige_forskjeller,
                        "inngaaende_egenkapital_overstyring": _str(
                            grunnlag.inngaaende_egenkapital_overstyring
                        ),
                    }
                    if grunnlag is not None
                    else None
                ),
                "prior_filings": [
                    {"id": f.id, "status": f.status, "content_hash": f.content_hash}
                    for f in prior_filings
                ],
            }
        ]

    if normalized_path.endswith("/aksjonaer/prefill"):
        aar = coerce_int(parsed.get("aar"))
        classes = list(
            await db.scalars(
                select(ShareClass)
                .where(ShareClass.company_id == company.id)
                .options(selectinload(ShareClass.opening_holdings))
                .order_by(ShareClass.id.asc())
            )
        )
        holders = list(
            await db.scalars(
                select(Shareholder)
                .where(Shareholder.company_id == company.id)
                .order_by(Shareholder.id.asc())
            )
        )
        return [
            {
                "kind": "aksjonaer_prefill",
                "year": aar,
                "company_orgnr": company.orgnr,
                "share_classes": [
                    {
                        "id": sc.id,
                        "code": sc.code,
                        "name": sc.name,
                        "opening_year": sc.opening_year,
                        "opening_shares": sc.opening_shares,
                        "opening_par_value": _str(sc.opening_par_value),
                        "opening_share_capital": _str(sc.opening_share_capital),
                        "opening_paid_in_capital": _str(sc.opening_paid_in_capital),
                        "opening_paid_in_premium": _str(sc.opening_paid_in_premium),
                        "opening_holdings": [
                            {"shareholder_id": oh.shareholder_id, "shares": oh.shares}
                            for oh in sorted(
                                sc.opening_holdings, key=lambda h: (h.shareholder_id, h.id)
                            )
                        ],
                    }
                    for sc in classes
                ],
                "shareholders": [
                    {
                        "id": sh.id,
                        "kind": sh.kind,
                        "name": sh.name,
                        "orgnr": sh.orgnr,
                        "national_id_sha256": _pii_sha256(sh.national_id),
                        "foreign_id": sh.foreign_id,
                        "is_own_shares": bool(sh.is_own_shares),
                    }
                    for sh in holders
                ],
            }
        ]

    if normalized_path.endswith("/utvidet/toll/hent-fra-altinn"):
        year = coerce_int(parsed.get("year"))
        raw_dry = parsed.get("dry_run")
        is_dry = True if raw_dry is None else bool(coerce_bool(raw_dry))
        decls = list(
            await db.scalars(
                select(CustomsDeclaration)
                .where(CustomsDeclaration.company_id == company.id)
                .order_by(CustomsDeclaration.id.asc())
            )
        )
        return [
            {
                "kind": "toll_altinn_pull",
                "company_orgnr": company.orgnr,
                "year": year,
                "from_date": _str(parsed.get("from_date")),
                "to_date": _str(parsed.get("to_date")),
                "default_mva_code": _str(parsed.get("default_mva_code")) or "81",
                "dry_run": is_dry,
                "declarations": [
                    {
                        "id": d.id,
                        "declaration_number": d.declaration_number,
                        "status": d.status,
                        "mva_code": d.mva_code,
                        "vat_basis_nok": _str(d.vat_basis_nok),
                    }
                    for d in decls
                ],
            }
        ]

    return []
