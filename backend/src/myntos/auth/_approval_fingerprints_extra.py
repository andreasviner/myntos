"""Extended TOCTOU snapshotters for path-addressed filings, NAV inntektsmelding, payroll & payments.

Split out of :mod:`myntos.auth.approval_fingerprints` so every module stays
concise while covering every outbound send, filing, payment, and mutable record.
Every attribute accessed here is a real column or relationship on its ORM model
(never silent ``getattr(..., None)`` fallbacks).
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aksjonaer import service as aksjonaer_service
from myntos.amelding import service as amelding_service
from myntos.auth._approval_fingerprints_body import (
    SnapshotTargetMissingError as SnapshotTargetMissingError,
)
from myntos.auth._approval_fingerprints_body import (
    _json_safe,
    coerce_body_bool,
)
from myntos.auth._approval_fingerprints_body import (
    compute_body_snapshots as compute_body_snapshots,
)
from myntos.auth._approval_fingerprints_ops import (
    snap_timesheet_period as _snap_timesheet_period,
)
from myntos.auth._approval_fingerprints_ops_ledger import (
    snap_commerce_event_live,
    snap_connected_account_live,
)
from myntos.auth._approval_fingerprints_ops_payroll import (
    opt_str as _str,
)
from myntos.auth._approval_fingerprints_ops_payroll import (
    snap_absence_live,
)
from myntos.auth._approval_fingerprints_ops_settlement import (
    snap_ocr_file_live,
    snap_supplier_prepayment_live,
)
from myntos.domain.anlegg import regnskapsmessig as anlegg_regnskapsmessig
from myntos.domain.avtaler.models import CompanyContract, PropertyLease
from myntos.domain.bank.payment_models import PaymentBatch, PaymentBatchItem
from myntos.domain.bank.rules import get_rule as get_bank_rule
from myntos.domain.bank.service import get_statement
from myntos.domain.bilag import service as bilag_service
from myntos.domain.dokumentarkiv import service as dokumentarkiv_service
from myntos.domain.faktura.portal_models import (
    CustomerGroup,
    CustomerGroupMember,
    InvoiceExtraAttachment,
)
from myntos.domain.firmakort.models import CardTransaction, CorporateCard
from myntos.domain.fravaer import nav_sync as fravaer_nav_sync
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.hr.models import HrContract
from myntos.domain.konsern.models import CompanyGroup
from myntos.domain.lager.models import PurchaseOrder, PurchaseOrderLine
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.leverandor import credit_note_offset as leverandor_credit_note_offset
from myntos.domain.leverandor import prepayments as leverandor_prepayments
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import (
    CustomPayCode,
    EmployeeBenefit,
    EmployeeDeduction,
    PayrollSettings,
)
from myntos.domain.mottak.autopost_models import SupplierCodingRule
from myntos.domain.mva import service as mva_service
from myntos.domain.peppol.models import PeppolTransmission
from myntos.domain.produkter import service as produkt_service
from myntos.domain.skatt_ekstra.models import CustomsDeclaration
from myntos.domain.verdipapirer import service as verdipapirer_service
from myntos.domain.verdipapirer.models import SecurityTransaction
from myntos.integrations import ztl_service
from myntos.skattemelding import service as skattemelding_service
from myntos.skattemelding.models import SkattemeldingAttachment

SnapshotFn = Callable[[AsyncSession, Company, str, int], Awaitable[dict[str, Any]]]


class _CompanyRow(Protocol):
    id: Any
    company_id: Any


async def _get_row[T: _CompanyRow](
    db: AsyncSession, model: type[T], company: Company, pk: int, msg: str
) -> T:
    """Load a single company-scoped ORM row or raise :class:`SnapshotTargetMissingError`."""
    row = await db.scalar(select(model).where(model.id == pk, model.company_id == company.id))
    if row is None:
        raise SnapshotTargetMissingError(msg)
    return row


async def snap_company_document(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    doc = await dokumentarkiv_service.get_document(db, company=company, document_id=pk)
    return {
        "kind": "company_document",
        "id": doc.id,
        "title": doc.title,
        "filename": doc.filename,
        "content_type": doc.content_type,
        "byte_size": doc.byte_size,
        "sha256": doc.sha256,
        "party_id": doc.party_id,
        "loan_id": doc.loan_id,
        "contract_id": doc.contract_id,
    }


async def snap_inntektsmelding_draft(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    draft = await fravaer_service.get_inntektsmelding_draft(db, company, pk)
    underenhet_orgnr = await db.scalar(
        select(PayrollSettings.underenhet_orgnr).where(PayrollSettings.company_id == company.id)
    )
    return {
        "kind": "inntektsmelding_draft",
        "id": draft.id,
        "company_orgnr": company.orgnr,
        "underenhet_orgnr": (underenhet_orgnr or "").strip() or None,
        "employee_id": draft.employee_id,
        "employee_fnr_hmac": draft.employee.fnr_hmac if draft.employee is not None else None,
        "absence_record_id": draft.absence_record_id,
        "ytelse": draft.ytelse,
        "first_absence_day": _str(draft.first_absence_day),
        "employer_period_start": _str(draft.employer_period_start),
        "employer_period_end": _str(draft.employer_period_end),
        "calculated_monthly_income": _str(draft.calculated_monthly_income),
        "overridden_monthly_income": _str(draft.overridden_monthly_income),
        "income_basis_note": draft.income_basis_note,
        "employer_requests_refund": bool(draft.employer_requests_refund),
        "refund_amount_monthly": _str(draft.refund_amount_monthly),
        "naturalytelser_dropped_monthly": _str(draft.naturalytelser_dropped_monthly),
        "status": draft.status,
        "nav_forespoersel_id": draft.nav_forespoersel_id,
        "nav_innsending_id": draft.nav_innsending_id,
        "nav_ytelse_api": draft.nav_ytelse_api,
        "nav_status": draft.nav_status,
        "contact_name": draft.contact_name,
        "contact_phone": draft.contact_phone,
        "aarsak_innsending": draft.aarsak_innsending,
        "endring_aarsaker_json": draft.endring_aarsaker_json,
        "naturalytelser_json": draft.naturalytelser_json,
        "refusjon_endringer_json": draft.refusjon_endringer_json,
        "nav_ainntekt_avg": _str(draft.nav_ainntekt_avg),
    }


async def _snap_filing(db: AsyncSession, company: Company, path: str, pk: int) -> dict[str, Any]:
    if "/skattemelding/" in path:
        melding = await skattemelding_service.get_filing(db, company, pk)
        attachments = list(
            await db.scalars(
                select(SkattemeldingAttachment)
                .where(
                    SkattemeldingAttachment.company_id == company.id,
                    SkattemeldingAttachment.year == melding.year,
                )
                .order_by(SkattemeldingAttachment.id.asc())
            )
        )
        return {
            "kind": "skattemelding_filing",
            "id": melding.id,
            "year": melding.year,
            "status": melding.status,
            "content_hash": melding.content_hash,
            "aarsresultat": _str(melding.aarsresultat),
            "skattemessig_resultat": _str(melding.skattemessig_resultat),
            "beregnet_skatt": _str(melding.beregnet_skatt),
            "has_auditor": bool(melding.has_auditor),
            "validation_status": melding.validation_status,
            "answers": melding.answers,
            "attachments": [
                {
                    "id": att.id,
                    "filename": att.filename,
                    "content_type": att.content_type,
                    "byte_size": att.byte_size,
                    "sha256": att.sha256,
                    "bilag_attachment_id": att.bilag_attachment_id,
                }
                for att in attachments
            ],
        }
    filing = await mva_service.get_filing(db, company, pk)
    return {
        "kind": "mva_filing",
        "id": filing.id,
        "year": filing.year,
        "period_type": filing.period_type,
        "period_index": filing.period_index,
        "category": filing.category,
        "status": filing.status,
        "content_hash": filing.content_hash,
        "fastsatt_merverdiavgift": _str(filing.fastsatt_merverdiavgift),
        "merknad": filing.merknad,
        "validation_status": filing.validation_status,
        "altinn_instance_id": filing.altinn_instance_id,
        "submitted_at": _str(filing.submitted_at),
        "settlement_transaction_pk": filing.settlement_transaction_pk,
        "lines": filing.lines,
    }


async def _snap_aarsregnskap_filing(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    filing = await aarsregnskap_service.get_filing(db, company, pk)
    return {
        "kind": "aarsregnskap_filing",
        "id": filing.id,
        "year": filing.year,
        "status": filing.status,
        "auth_method": filing.auth_method,
        "altinn_instance_id": filing.altinn_instance_id,
        "content_hash": filing.content_hash,
        "aarsresultat": _str(filing.aarsresultat),
        "sum_eiendeler": _str(filing.sum_eiendeler),
        "sum_egenkapital": _str(filing.sum_egenkapital),
        "fastsettelsedato": _str(filing.fastsettelsedato),
        "bekreftende_representant": filing.bekreftende_representant,
    }


async def _snap_amelding(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    sub = await amelding_service.get_submission(db, company, pk)
    return {
        "kind": "amelding_submission",
        "id": sub.id,
        "year": sub.year,
        "month": sub.month,
        "period": sub.period,
        "status": sub.status,
        "is_replacement": bool(sub.is_replacement),
        "forsendelses_id": sub.forsendelses_id,
        "total_gross": _str(sub.total_gross),
        "total_forskuddstrekk": _str(sub.total_forskuddstrekk),
        "total_aga": _str(sub.total_aga),
        "total_aga_basis": _str(sub.total_aga_basis),
        "employee_count": sub.employee_count,
    }


async def _snap_aksjonaer_filing(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    filing = await aksjonaer_service.get_filing(db, company, pk)
    return {
        "kind": "aksjonaer_filing",
        "id": filing.id,
        "share_class_id": filing.share_class_id,
        "share_class_code": filing.share_class_code,
        "year": filing.year,
        "status": filing.status,
        "content_hash": filing.content_hash,
        "underskjema_count": filing.underskjema_count,
        "contact_email": filing.contact_email,
        "contact_name": filing.contact_name,
    }


async def _snap_absence(db: AsyncSession, company: Company, path: str, pk: int) -> dict[str, Any]:
    return await snap_absence_live(
        db, company, path, pk, missing_error_cls=SnapshotTargetMissingError
    )


async def _snap_corporate_card(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    row = await _get_row(db, CorporateCard, company, pk, "finner ikke firmakortet")
    return {
        "kind": "corporate_card",
        "id": row.id,
        "card_name": row.card_name,
        "last_four": row.last_four,
        "holder_name": row.holder_name,
        "employee_id": row.employee_id,
        "liability_account": row.liability_account,
        "active": bool(row.active),
    }


async def _snap_card_transaction(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    row = await db.scalar(
        select(CardTransaction)
        .options(selectinload(CardTransaction.card))
        .where(CardTransaction.id == pk, CardTransaction.company_id == company.id)
    )
    if row is None:
        raise SnapshotTargetMissingError("finner ikke korttransaksjonen")
    card = row.card
    return {
        "kind": "card_transaction",
        "id": row.id,
        "card_id": row.card_id,
        "card_name": card.card_name if card is not None else None,
        "card_liability_account": card.liability_account if card is not None else None,
        "card_active": bool(card.active) if card is not None else None,
        "tx_date": _str(row.tx_date),
        "merchant": row.merchant,
        "description": row.description,
        "amount": _str(row.amount),
        "currency": row.currency,
        "foreign_amount": _str(row.foreign_amount),
        "status": row.status,
        "matched_transaction_pk": row.matched_transaction_pk,
    }


async def _snap_customs_declaration(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    row = await _get_row(db, CustomsDeclaration, company, pk, "finner ikke tolldeklarasjonen")
    return {
        "kind": "customs_declaration",
        "id": row.id,
        "declaration_number": row.declaration_number,
        "declaration_date": _str(row.declaration_date),
        "supplier_name": row.supplier_name,
        "currency": row.currency,
        "customs_value_nok": _str(row.customs_value_nok),
        "mva_code": row.mva_code,
        "vat_amount_nok": _str(row.vat_amount_nok),
        "freight_duty_nok": _str(row.freight_duty_nok),
        "import_charges_nok": _str(row.import_charges_nok),
        "vat_basis_nok": _str(row.vat_basis_nok),
        "vat_basis_given": row.vat_basis_given,
        "status": row.status,
        "transaction_pk": row.transaction_pk,
    }


async def _snap_ocr_file(db: AsyncSession, company: Company, path: str, pk: int) -> dict[str, Any]:
    return await snap_ocr_file_live(
        db, company, path, pk, missing_error_cls=SnapshotTargetMissingError
    )


async def _snap_payment_batch(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    row = await _get_row(db, PaymentBatch, company, pk, "finner ikke betalingsbunken")
    items = list(
        await db.scalars(
            select(PaymentBatchItem)
            .where(PaymentBatchItem.batch_id == row.id, PaymentBatchItem.company_id == company.id)
            .order_by(PaymentBatchItem.id)
        )
    )
    return {
        "kind": "payment_batch",
        "id": row.id,
        "batch_reference": row.batch_reference,
        "batch_kind": row.batch_kind,
        "execution_date": _str(row.execution_date),
        "currency": row.currency,
        "status": row.status,
        "total_amount": _str(row.total_amount),
        "item_count": row.item_count,
        "pain001_sha256": row.pain001_sha256,
        "items": [
            {
                "id": item.id,
                "creditor_name": item.creditor_name,
                "creditor_account": item.creditor_account,
                "amount": _str(item.amount),
                "currency": item.currency,
                "due_date": _str(item.due_date),
                "kid": item.kid,
                "status": item.status,
            }
            for item in items
        ],
    }


async def _snap_purchase_order(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    row = await _get_row(db, PurchaseOrder, company, pk, "finner ikke innkjøpsordren")
    lines = list(
        await db.scalars(
            select(PurchaseOrderLine)
            .where(
                PurchaseOrderLine.purchase_order_id == row.id,
                PurchaseOrderLine.company_id == company.id,
            )
            .order_by(PurchaseOrderLine.line_no)
        )
    )
    return {
        "kind": "purchase_order",
        "id": row.id,
        "po_number": row.po_number,
        "supplier_id": row.supplier_id,
        "warehouse_id": row.warehouse_id,
        "status": row.status,
        "order_date": _str(row.order_date),
        "currency": row.currency,
        "lines": [
            {
                "line_no": line.line_no,
                "product_id": line.product_id,
                "ordered_qty": _str(line.ordered_qty),
                "received_qty": _str(line.received_qty),
                "unit_price": _str(line.unit_price),
                "tax_code": line.tax_code,
            }
            for line in lines
        ],
    }


async def _snap_prepayment_application(
    db: AsyncSession, company: Company, path: str, pk: int
) -> dict[str, Any]:
    if "/leverandorfakturaer/avregninger/" in path:
        cn_app = await leverandor_credit_note_offset.get_application_row(
            db, company=company, application_id=pk
        )
        return {
            "kind": "credit_note_offset_application",
            "id": cn_app.id,
            "credit_note_id": cn_app.credit_note_id,
            "supplier_invoice_id": cn_app.supplier_invoice_id,
            "applied_amount": _str(cn_app.applied_amount),
            "applied_date": _str(cn_app.applied_date),
            "voucher_id": cn_app.voucher_id,
            "reversed_by_voucher_id": cn_app.reversed_by_voucher_id,
        }
    row = await leverandor_prepayments.get_application_row(db, company=company, application_id=pk)
    return {
        "kind": "prepayment_application",
        "id": row.id,
        "prepayment_id": row.prepayment_id,
        "supplier_invoice_id": row.supplier_invoice_id,
        "applied_amount": _str(row.applied_amount),
        "applied_date": _str(row.applied_date),
        "voucher_id": row.voucher_id,
        "reversed_by_voucher_id": row.reversed_by_voucher_id,
    }


async def _snap_security(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    sec = await verdipapirer_service.get_security(db, company=company, security_id=pk)
    return {
        "kind": "owned_security",
        "id": sec.id,
        "security_type": sec.security_type,
        "name": sec.name,
        "orgnr": sec.orgnr,
        "isin": sec.isin,
        "country_code": sec.country_code,
        "quantity": _str(sec.quantity),
        "acquisition_cost": _str(sec.acquisition_cost),
        "account_code": sec.account_code,
        "broker_account_number": sec.broker_account_number,
        "book_value_adjustment": _str(sec.book_value_adjustment),
        "fritaksmetoden_eligible": bool(sec.fritaksmetoden_eligible),
    }


async def _snap_event(db: AsyncSession, company: Company, path: str, pk: int) -> dict[str, Any]:
    if "/anlegg/" in path:
        ev = await anlegg_regnskapsmessig.get_event(db, company=company, event_id=pk)
        return {
            "kind": "fixed_asset_accounting_event",
            "id": ev.id,
            "asset_id": ev.asset_id,
            "event_type": ev.event_type,
            "event_date": _str(ev.event_date),
            "amount": _str(ev.amount),
            "transaction_pk": ev.transaction_pk,
            "reversal_transaction_pk": ev.reversal_transaction_pk,
        }
    if "/koblinger/" in path:
        return await snap_commerce_event_live(db, company, pk, json_safe=_json_safe)
    if "/verdipapirer/" in path:
        stx = await _get_row(
            db, SecurityTransaction, company, pk, "finner ikke verdipapirhendelsen"
        )
        return {
            "kind": "security_transaction",
            "id": stx.id,
            "security_id": stx.security_id,
            "event_type": stx.event_type,
            "event_date": _str(stx.event_date),
            "quantity": _str(stx.quantity),
            "gross_amount": _str(stx.gross_amount),
            "transaction_pk": stx.transaction_pk,
            "reversal_transaction_pk": stx.reversal_transaction_pk,
        }
    sev = await aksjonaer_service.get_event(db, company, pk)
    return {
        "kind": "share_event",
        "id": sev.id,
        "share_class_id": sev.share_class_id,
        "event_type": sev.event_type,
        "event_date": _str(sev.event_date),
        "total_shares": sev.total_shares,
        "total_amount": _str(sev.total_amount),
    }


async def _snap_rule(db: AsyncSession, company: Company, path: str, pk: int) -> dict[str, Any]:
    if "/autopost/" in path:
        row = await _get_row(db, SupplierCodingRule, company, pk, "finner ikke konteringsregelen")
        return {
            "kind": "supplier_coding_rule",
            "id": row.id,
            "priority": row.priority,
            "supplier_orgnr": row.supplier_orgnr,
            "supplier_name_contains": row.supplier_name_contains,
            "line_keyword": row.line_keyword,
            "account_number": row.account_number,
            "tax_code": row.tax_code,
            "dimension_value_id": row.dimension_value_id,
            "max_amount_nok": _str(row.max_amount_nok),
            "active": bool(row.active),
        }
    brule = await get_bank_rule(db, company=company, rule_pk=pk)
    return {
        "kind": "bank_rule",
        "id": brule.id,
        "name": brule.name,
        "priority": brule.priority,
        "direction": brule.direction,
        "type_code": brule.type_code,
        "tax_code": brule.tax_code,
        "active": bool(brule.active),
    }


async def _snap_group(db: AsyncSession, company: Company, path: str, pk: int) -> dict[str, Any]:
    if "/utsendelse/kundegrupper/" in path:
        cg = await _get_row(db, CustomerGroup, company, pk, "finner ikke kundegruppen")
        member_ids = list(
            await db.scalars(
                select(CustomerGroupMember.party_id)
                .where(
                    CustomerGroupMember.company_id == company.id,
                    CustomerGroupMember.group_id == cg.id,
                )
                .order_by(CustomerGroupMember.party_id)
            )
        )
        return {
            "kind": "customer_group",
            "id": cg.id,
            "name": cg.name,
            "default_payment_terms_days": cg.default_payment_terms_days,
            "member_party_ids": member_ids,
        }
    kg = await _get_row(db, CompanyGroup, company, pk, "finner ikke konserngruppen")
    return {"kind": "company_group", "id": kg.id, "name": kg.name}


async def _snap_attachment(
    db: AsyncSession, company: Company, path: str, pk: int
) -> dict[str, Any]:
    if "/dokument/" in path:
        att = await bilag_service.get_attachment(db, company=company, attachment_id=pk)
        return {
            "kind": "bilag_attachment",
            "id": att.id,
            "transaction_pk": att.transaction_pk,
            "filename": att.filename,
            "sha256": att.sha256,
        }
    if "/utsendelse/faktura/" in path:
        extra = await _get_row(
            db, InvoiceExtraAttachment, company, pk, "finner ikke fakturavedlegget"
        )
        return {
            "kind": "invoice_extra_attachment",
            "id": extra.id,
            "sales_document_id": extra.sales_document_id,
            "filename": extra.filename,
            "sha256": extra.sha256,
        }
    if "/skattemelding/" in path:
        skatt_att = await _get_row(
            db, SkattemeldingAttachment, company, pk, "finner ikke skattemeldingsvedlegget"
        )
        return {
            "kind": "skattemelding_attachment",
            "id": skatt_att.id,
            "year": skatt_att.year,
            "filename": skatt_att.filename,
            "sha256": skatt_att.sha256,
        }
    raise SnapshotTargetMissingError("finner ikke vedlegget")


async def _snap_employee(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    emp = await lonn_service.get_employee(db, company, pk)
    return {
        "kind": "employee",
        "id": emp.id,
        "full_name": emp.full_name,
        "email": emp.email,
        "fnr_hmac": emp.fnr_hmac,
        "skattekort_type": emp.skattekort_type,
        "skattekort_year": emp.skattekort_year,
        "skattekort_tabell": emp.skattekort_tabell,
        "skattekort_prosent": _str(emp.skattekort_prosent),
        "feriepenger_rate": _str(emp.feriepenger_rate),
        "is_active": bool(emp.is_active),
    }


async def _snap_employment(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    employment = await lonn_service.get_employment(db, company, pk)
    return {
        "kind": "employment",
        "id": employment.id,
        "employee_id": employment.employee_id,
        "arbeidsforhold_id": employment.arbeidsforhold_id,
        "start_date": _str(employment.start_date),
        "end_date": _str(employment.end_date),
        "fte_percent": _str(employment.fte_percent),
        "salary_type": employment.salary_type,
        "monthly_salary": _str(employment.monthly_salary),
        "remuneration_type": employment.remuneration_type,
    }


async def _snap_employee_benefit(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    row = await _get_row(db, EmployeeBenefit, company, pk, "finner ikke naturalytelsen")
    return {
        "kind": "employee_benefit",
        "id": row.id,
        "employee_id": row.employee_id,
        "benefit_kind": row.benefit_kind,
        "description": row.description,
        "monthly_taxable_value": _str(row.monthly_taxable_value),
        "active": bool(row.active),
    }


async def _snap_employee_deduction(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    row = await _get_row(db, EmployeeDeduction, company, pk, "finner ikke lønnstrekket")
    return {
        "kind": "employee_deduction",
        "id": row.id,
        "employee_id": row.employee_id,
        "deduction_kind": row.deduction_kind,
        "creditor_name": row.creditor_name,
        "creditor_account": row.creditor_account,
        "monthly_amount": _str(row.monthly_amount),
        "percent_of_gross": _str(row.percent_of_gross),
        "active": bool(row.active),
    }


async def _snap_pay_code(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    row = await _get_row(db, CustomPayCode, company, pk, "finner ikke lønnsarten")
    return {
        "kind": "custom_pay_code",
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "category": row.category,
        "gl_account": row.gl_account,
        "aga_liable": bool(row.aga_liable),
        "taxable": bool(row.taxable),
        "active": bool(row.active),
    }


async def _snap_property_lease(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    row = await _get_row(db, PropertyLease, company, pk, "finner ikke leieavtalen")
    return {
        "kind": "property_lease",
        "id": row.id,
        "property_name": row.property_name,
        "unit_label": row.unit_label,
        "tenant_party_id": row.tenant_party_id,
        "monthly_rent_nok": _str(row.monthly_rent_nok),
        "monthly_shared_cost_nok": _str(row.monthly_shared_cost_nok),
        "vat_applicable": bool(row.vat_applicable),
        "active": bool(row.active),
    }


async def _snap_contract(db: AsyncSession, company: Company, path: str, pk: int) -> dict[str, Any]:
    if "/hr/kontrakter/" in path:
        hr_row = await _get_row(db, HrContract, company, pk, "finner ikke arbeidsavtalen")
        return {
            "kind": "hr_contract",
            "id": hr_row.id,
            "employee_id": hr_row.employee_id,
            "title": hr_row.title,
            "monthly_salary": _str(hr_row.monthly_salary),
            "hourly_rate": _str(hr_row.hourly_rate),
            "status": hr_row.status,
        }
    row = await _get_row(db, CompanyContract, company, pk, "finner ikke avtalen")
    return {
        "kind": "company_contract",
        "id": row.id,
        "title": row.title,
        "counterparty_name": row.counterparty_name,
        "annual_value_nok": _str(row.annual_value_nok),
        "status": row.status,
    }


async def _snap_product(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    prod = await produkt_service.get_product(db, company=company, product_id=pk)
    return {
        "kind": "product",
        "id": prod.id,
        "product_number": prod.product_number,
        "name": prod.name,
        "unit": prod.unit,
        "unit_price": _str(prod.unit_price),
        "cost_price": _str(prod.cost_price),
        "tax_code": prod.tax_code,
        "sales_account_number": prod.sales_account_number,
        "active": bool(prod.active),
    }


async def _snap_connected_account(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    return await snap_connected_account_live(
        db, company, pk, missing_error_cls=SnapshotTargetMissingError
    )


async def _snap_bank_consent(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    consent = await ztl_service.get_company_consent(db, company=company, consent_id=pk)
    return {
        "kind": "bank_consent",
        "id": consent.id,
        "provider": consent.provider,
        "external_consent_id": consent.external_consent_id,
        "bic": consent.bic,
        "bank_name": consent.bank_name,
        "bank_account_id": consent.bank_account_id,
        "status": consent.status,
        "auto_sync_enabled": bool(consent.auto_sync_enabled),
        "expires_at": _str(consent.expires_at),
    }


async def _snap_peppol_transmission(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    row = await _get_row(db, PeppolTransmission, company, pk, "finner ikke EHF-sendingen")
    return {
        "kind": "peppol_transmission",
        "id": row.id,
        "document_pk": row.document_pk,
        "remote_document_id": row.remote_document_id,
        "recipient": row.recipient,
        "status": row.status.value,
        "failure_category": row.failure_category,
        "failure_message": row.failure_message,
        "sent_at": _str(row.sent_at),
    }


async def _snap_bank_statement(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    stmt = await get_statement(db, company=company, statement_pk=pk)
    return {
        "kind": "bank_statement",
        "id": stmt.id,
        "bank_account_id": stmt.bank_account_id,
        "from_date": _str(stmt.from_date),
        "to_date": _str(stmt.to_date),
        "opening_balance": _str(stmt.opening_balance),
        "closing_balance": _str(stmt.closing_balance),
    }


async def _snap_company_bank_account(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    row = await _get_row(db, CompanyBankAccount, company, pk, "finner ikke bankkontoen")
    return {
        "kind": "company_bank_account",
        "id": row.id,
        "account": row.account,
        "iban": row.iban,
        "ledger_account_number": row.ledger_account_number,
        "is_primary": bool(row.is_primary),
    }


async def _snap_nav_sykmelding(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    row = await fravaer_nav_sync.get_nav_sykmelding(db, company, pk)
    return {
        "kind": "nav_sykmelding",
        "id": row.id,
        "employee_id": row.employee_id,
        "start_date": _str(row.start_date),
        "end_date": _str(row.end_date),
        "degree_percent": _str(row.degree_percent),
        "status": row.status,
    }


async def _snap_nav_forespoersel(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    row = await fravaer_nav_sync.get_nav_forespoersel(db, company, pk)
    return {
        "kind": "nav_forespoersel",
        "id": row.id,
        "employee_id": row.employee_id,
        "ytelse": row.ytelse,
        "first_absence_day": _str(row.first_absence_day),
        "status": row.status,
    }


_MOTTAK_AND_SERIES_SUFFIXES = (
    "/mottak/godkjente-avsendere",
    "/mottak/masseimport",
    "/faste-fakturaer/oppsett",
    "/faktura/nummerserie",
    "/utvidet/migrering/faktura-startnummer",
)


async def snap_mottak_and_series_body(
    db: AsyncSession, company: Company, normalized_path: str, body: bytes | None
) -> list[dict[str, Any]]:
    """Snapshot inbox allowlist/bulk-import, recurring setup, and § 5-1-3 invoice series routes."""
    if not normalized_path.endswith(_MOTTAK_AND_SERIES_SUFFIXES):
        return []
    parsed: dict[str, Any] = {}
    if body:
        try:
            raw_obj = json.loads(body)
            if isinstance(raw_obj, dict):
                parsed = raw_obj
        except (ValueError, UnicodeDecodeError, RecursionError):
            parsed = {}
    if normalized_path.endswith("/mottak/godkjente-avsendere"):
        from myntos.domain.mottak import address as mottak_address
        from myntos.domain.mottak import spam as mottak_spam
        from myntos.domain.mottak.models import (
            CompanyInboxAddress,
            IncomingMailDocument,
            MailDocumentStatus,
        )

        raw_sender = str(parsed.get("sender") or "").strip()
        try:
            rule = mottak_address.normalise_allowed_sender(raw_sender) if raw_sender else ""
        except Exception:
            rule = raw_sender.lower()
        raw_move = parsed.get("move_spam_to_inbox")
        move_spam = True if raw_move is None else bool(coerce_body_bool(raw_move))
        inbox_json = await db.scalar(
            select(CompanyInboxAddress.allowed_senders_json).where(
                CompanyInboxAddress.company_id == company.id
            )
        )
        matching_spam: list[dict[str, Any]] = []
        if move_spam and rule:
            cands = await db.scalars(
                select(IncomingMailDocument)
                .where(
                    IncomingMailDocument.company_id == company.id,
                    IncomingMailDocument.status == MailDocumentStatus.SPAM,
                )
                .order_by(IncomingMailDocument.id.asc())
            )
            matching_spam = [
                {"id": d.id, "sha256": d.sha256, "sender": d.sender_email, "filename": d.filename}
                for d in cands
                if mottak_spam._has_verified_sender_auth(d)
                and mottak_address.sender_matches_allowlist(d.sender_email, [rule])
            ]
        return [
            {
                "kind": "mottak_allowed_sender",
                "rule": rule,
                "move_spam_to_inbox": move_spam,
                "allowed_senders_json": inbox_json,
                "matching_spam": matching_spam,
            }
        ]
    if normalized_path.endswith("/mottak/masseimport"):
        from myntos.domain.mottak.models import CompanyInboxAddress

        inbox = await db.scalar(
            select(CompanyInboxAddress).where(CompanyInboxAddress.company_id == company.id)
        )
        return [
            {
                "kind": "mottak_bulk_import",
                "enabled": bool(inbox.enabled) if inbox is not None else None,
                "sender_policy": inbox.sender_policy.value if inbox is not None else None,
                "bulk_import_until": _str(inbox.bulk_import_until) if inbox is not None else None,
                "allowed_senders_json": inbox.allowed_senders_json if inbox is not None else None,
            }
        ]
    if normalized_path.endswith("/faste-fakturaer/oppsett"):
        has_bank = (
            await db.scalar(
                select(CompanyBankAccount.id)
                .where(CompanyBankAccount.company_id == company.id)
                .limit(1)
            )
            is not None
        )
        return [
            {
                "kind": "recurring_setup",
                "email": company.email,
                "invoice_bcc_email": company.invoice_bcc_email,
                "recurring_default_channel": company.recurring_default_channel,
                "recurring_setup_completed_at": _str(company.recurring_setup_completed_at),
                "has_bank_account": has_bank,
            }
        ]
    from myntos.core.clock import oslo_today
    from myntos.domain.faktura import service as faktura_service

    st = await faktura_service.get_number_series(db, company=company, today=oslo_today())
    return [{"kind": "invoice_number_series", "status": _json_safe(st)}]


EXTRA_SNAPSHOTTERS: dict[str, SnapshotFn] = {
    "draft_id": snap_inntektsmelding_draft,
    "filing_id": _snap_filing,
    "aarsregnskap_filing_id": _snap_aarsregnskap_filing,
    "amelding_id": _snap_amelding,
    "aksjonaer_filing_id": _snap_aksjonaer_filing,
    "absence_id": _snap_absence,
    "card_id": _snap_corporate_card,
    "tx_id": _snap_card_transaction,
    "declaration_id": _snap_customs_declaration,
    "ocr_file_id": _snap_ocr_file,
    "batch_id": _snap_payment_batch,
    "period_id": _snap_timesheet_period,
    "po_id": _snap_purchase_order,
    "prepayment_id": snap_supplier_prepayment_live,
    "application_id": _snap_prepayment_application,
    "security_id": _snap_security,
    "event_id": _snap_event,
    "rule_id": _snap_rule,
    "group_id": _snap_group,
    "attachment_id": _snap_attachment,
    "employee_id": _snap_employee,
    "employment_id": _snap_employment,
    "benefit_id": _snap_employee_benefit,
    "deduction_id": _snap_employee_deduction,
    "pay_code_id": _snap_pay_code,
    "lease_id": _snap_property_lease,
    "contract_id": _snap_contract,
    "product_id": _snap_product,
    "connected_account_id": _snap_connected_account,
    "consent_id": _snap_bank_consent,
    "transmission_id": _snap_peppol_transmission,
    "statement_id": _snap_bank_statement,
    "bank_account_id": _snap_company_bank_account,
    "sykmelding_id": _snap_nav_sykmelding,
    "forespoersel_id": _snap_nav_forespoersel,
}
