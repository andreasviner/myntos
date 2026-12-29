"""TOCTOU snapshotters for ledger, asset, inbox, VAT, and open-banking batch ``key_post`` routes.

Companion module to :mod:`myntos.auth._approval_fingerprints_ops` keeping both
modules concise and well below the file-size cap. Covers:

- ``POST .../anlegg/avskrivning`` (tax depreciation plan + fixed assets)
- ``POST .../anlegg/avskrivning/reversering`` (standing tax depreciation voucher)
- ``POST .../anlegg/regnskapsmessig/for`` (monthly straight-line depreciation preview)
- ``POST .../mottak/koble-bilag`` (target voucher + incoming inbox attachments)
- ``POST .../autopost/kjor`` (autopost policy, active coding rules, and candidate EHF/mail docs)
- ``POST .../mva/registrering/etterfakturer`` (target invoice, company VAT state, and settlements)
- ``POST .../betalinger/bankkobling/synkroniser-alle`` (linked open-banking accounts & consents)
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.auth._approval_fingerprints_ops_payroll import opt_str as _str
from myntos.core.clock import oslo_today
from myntos.domain.anlegg import avskrivning as anlegg_avskrivning
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg import regnskapsmessig as anlegg_regnskapsmessig
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.models import BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankPaymentInstruction,
    PaymentBatchItem,
)
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.service import get_document as get_sales_document
from myntos.domain.laan import service as laan_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.mottak.autopost_models import AutopostSettings, SupplierCodingRule
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.mva import elsewhere as mva_elsewhere
from myntos.domain.mva import naering as mva_naering
from myntos.domain.mva import service as mva_service
from myntos.domain.peppol.models import IncomingStatus, PeppolIncomingDocument
from myntos.integrations import ztl_service
from myntos.integrations.ztl_service.booking import normalize_source_account_key

SnapshotFn = Callable[[AsyncSession, Company, str, int], Awaitable[dict[str, Any]]]
CoerceIntFn = Callable[[Any], int | None]
CoerceBoolFn = Callable[[Any], bool | None]
JsonSafeFn = Callable[[Any], Any]


async def snap_anlegg_avskrivning(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    coerce_int: CoerceIntFn,
    json_safe: JsonSafeFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    aar = coerce_int(parsed.get("aar"))
    if aar is None:
        return []
    raw_valg = parsed.get("valg")
    choices: dict[str, Decimal] = {}
    if isinstance(raw_valg, dict):
        for k, v in raw_valg.items():
            try:
                choices[str(k)] = Decimal(str(v))
            except (InvalidOperation, ValueError):
                continue

    assets = await anlegg_register.list_assets(db, company=company)
    assets_snap = [
        {
            "id": a.id,
            "saldogruppe": a.saldogruppe,
            "rate_variant": a.rate_variant,
            "account_number": a.account_number,
            "acquired_on": _str(a.acquired_on),
            "cost": _str(a.cost),
            "grant": _str(a.grant),
            "grant_reduces_cost": bool(a.grant_reduces_cost),
            "opening_year": a.opening_year,
            "opening_value": _str(a.opening_value),
            "useful_life_years": a.useful_life_years,
            "disposed_on": _str(a.disposed_on),
            "disposal_proceeds": _str(a.disposal_proceeds),
        }
        for a in sorted(assets, key=lambda item: item.id)
    ]
    try:
        plan = await anlegg_avskrivning.plan(
            db, company=company, year=aar, today=oslo_today(), choices=choices or None
        )
    except Exception as exc:
        if not is_handled_error(exc):
            raise
        return [
            {
                "kind": "anlegg_tax_depreciation",
                "year": aar,
                "assets": assets_snap,
                "error": type(exc).__name__,
            }
        ]
    return [
        {
            "kind": "anlegg_tax_depreciation",
            "year": aar,
            "posted": bool(plan.specification.posted),
            "lines": json_safe(plan.lines),
            "saldi": json_safe(plan.specification.saldi),
            "assets": assets_snap,
        }
    ]


async def snap_anlegg_avskrivning_reversering(
    db: AsyncSession,
    company: Company,
    path: str,
    parsed: dict[str, Any],
    *,
    snap_voucher: SnapshotFn,
    coerce_int: CoerceIntFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    year = coerce_int(parsed.get("aar"))
    if year is None:
        return []
    try:
        dep_plan = await anlegg_avskrivning.plan(db, company=company, year=year, today=oslo_today())
    except Exception as exc:
        if not is_handled_error(exc):
            raise
        return [{"kind": "anlegg_depreciation_reversal", "year": year, "error": type(exc).__name__}]
    standing_snap: dict[str, Any] | None = None
    if dep_plan.standing is not None:
        try:
            standing_snap = await snap_voucher(db, company, path, dep_plan.standing.id)
        except Exception as exc:
            if not is_handled_error(exc) and not isinstance(exc, LookupError):
                raise
            standing_snap = {"id": dep_plan.standing.id, "missing": True}
    return [
        {
            "kind": "anlegg_depreciation_reversal",
            "year": year,
            "standing": standing_snap,
        }
    ]


async def snap_anlegg_monthly(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    coerce_int: CoerceIntFn,
    coerce_positive_int: CoerceIntFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    year = coerce_int(parsed.get("year"))
    month = coerce_int(parsed.get("month"))
    if year is None or month is None:
        return []
    raw_asset_ids = parsed.get("asset_ids")
    selected_ids: set[int] | None = None
    if isinstance(raw_asset_ids, list):
        selected_ids = {
            cid for item in raw_asset_ids if (cid := coerce_positive_int(item)) is not None
        }
    try:
        preview = await anlegg_regnskapsmessig.preview_monthly(
            db, company=company, year=year, month=month
        )
    except Exception as exc:
        if not is_handled_error(exc):
            raise
        return [
            {
                "kind": "anlegg_monthly_depreciation",
                "year": year,
                "month": month,
                "asset_ids": sorted(selected_ids) if selected_ids is not None else None,
                "error": type(exc).__name__,
            }
        ]
    items = [
        {
            "asset_id": it.asset_id,
            "description": it.description,
            "expense_account_number": it.expense_account_number,
            "account_number": it.account_number,
            "amount": _str(it.amount),
            "carrying_value_before": _str(it.carrying_value_before),
            "carrying_value_after": _str(it.carrying_value_after),
            "already_posted": bool(it.already_posted),
        }
        for it in preview.items
        if selected_ids is None or it.asset_id in selected_ids
    ]
    return [
        {
            "kind": "anlegg_monthly_depreciation",
            "year": year,
            "month": month,
            "asset_ids": sorted(selected_ids) if selected_ids is not None else None,
            "total_to_post": _str(preview.total_to_post),
            "items": items,
        }
    ]


async def snap_mottak_koble_bilag(
    db: AsyncSession,
    company: Company,
    path: str,
    parsed: dict[str, Any],
    *,
    snap_voucher: SnapshotFn,
    snap_incoming_mail: SnapshotFn,
    coerce_positive_int: CoerceIntFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    voucher_pk = coerce_positive_int(parsed.get("voucher_id"))
    raw_mail_ids = parsed.get("mail_ids")
    snapshots: list[dict[str, Any]] = []
    if voucher_pk is not None:
        try:
            snapshots.append(await snap_voucher(db, company, path, voucher_pk))
        except Exception as exc:
            if not is_handled_error(exc) and not isinstance(exc, LookupError):
                raise
            snapshots.append({"kind": "voucher", "id": voucher_pk, "missing": True})
    if isinstance(raw_mail_ids, list):
        for raw_mid in raw_mail_ids:
            mail_pk = coerce_positive_int(raw_mid)
            if mail_pk is None:
                continue
            try:
                snapshots.append(await snap_incoming_mail(db, company, path, mail_pk))
            except Exception as exc:
                if not is_handled_error(exc) and not isinstance(exc, LookupError):
                    raise
                snapshots.append({"kind": "incoming_mail", "id": mail_pk, "missing": True})
    return snapshots


async def snap_autopost_kjor(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    coerce_positive_int: CoerceIntFn,
) -> list[dict[str, Any]]:
    settings_row = await db.scalar(
        select(AutopostSettings).where(AutopostSettings.company_id == company.id)
    )
    rules = list(
        await db.scalars(
            select(SupplierCodingRule)
            .where(
                SupplierCodingRule.company_id == company.id,
                SupplierCodingRule.active.is_(True),
            )
            .order_by(SupplierCodingRule.priority.asc(), SupplierCodingRule.id.asc())
        )
    )
    source_kind = str(parsed.get("source_kind") or "").strip().lower() or None

    ehf_docs: list[PeppolIncomingDocument] = []
    if source_kind in (None, "ehf"):
        raw_ehf_ids = parsed.get("ehf_ids")
        if isinstance(raw_ehf_ids, list):
            ids = [cid for r in raw_ehf_ids if (cid := coerce_positive_int(r)) is not None]
            if ids:
                ehf_docs = list(
                    await db.scalars(
                        select(PeppolIncomingDocument)
                        .where(
                            PeppolIncomingDocument.company_id == company.id,
                            PeppolIncomingDocument.id.in_(ids),
                        )
                        .order_by(PeppolIncomingDocument.id.asc())
                    )
                )
        else:
            ehf_docs = list(
                await db.scalars(
                    select(PeppolIncomingDocument)
                    .where(
                        PeppolIncomingDocument.company_id == company.id,
                        PeppolIncomingDocument.status == IncomingStatus.NY,
                    )
                    .order_by(
                        PeppolIncomingDocument.received_at.desc(),
                        PeppolIncomingDocument.id.desc(),
                    )
                    .limit(100)
                )
            )

    mail_docs: list[IncomingMailDocument] = []
    if source_kind in (None, "epost"):
        raw_mail_ids = parsed.get("mail_ids")
        if isinstance(raw_mail_ids, list):
            ids = [cid for r in raw_mail_ids if (cid := coerce_positive_int(r)) is not None]
            if ids:
                mail_docs = list(
                    await db.scalars(
                        select(IncomingMailDocument)
                        .where(
                            IncomingMailDocument.company_id == company.id,
                            IncomingMailDocument.id.in_(ids),
                        )
                        .order_by(IncomingMailDocument.id.asc())
                    )
                )
        else:
            mail_docs = list(
                await db.scalars(
                    select(IncomingMailDocument)
                    .where(
                        IncomingMailDocument.company_id == company.id,
                        IncomingMailDocument.status == MailDocumentStatus.NY,
                    )
                    .order_by(
                        IncomingMailDocument.received_at.desc(),
                        IncomingMailDocument.id.desc(),
                    )
                    .limit(100)
                )
            )

    return [
        {
            "kind": "autopost_run",
            "source_kind": source_kind,
            "settings": (
                {
                    "enabled": bool(settings_row.enabled),
                    "min_confidence": _str(settings_row.min_confidence),
                    "max_auto_amount_nok": _str(settings_row.max_auto_amount_nok),
                    "require_supplier_rule": bool(settings_row.require_supplier_rule),
                    "require_vat_registered_supplier": bool(
                        settings_row.require_vat_registered_supplier
                    ),
                    "book_as_supplier_invoice": bool(settings_row.book_as_supplier_invoice),
                }
                if settings_row is not None
                else None
            ),
            "rules": [
                {
                    "id": r.id,
                    "priority": r.priority,
                    "supplier_orgnr": r.supplier_orgnr,
                    "supplier_name_contains": r.supplier_name_contains,
                    "line_keyword": r.line_keyword,
                    "account_number": r.account_number,
                    "tax_code": r.tax_code,
                    "dimension_value_id": r.dimension_value_id,
                    "max_amount_nok": _str(r.max_amount_nok),
                }
                for r in rules
            ],
            "ehf_docs": [
                {
                    "id": d.id,
                    "status": d.status.value,
                    "invoice_number": d.invoice_number,
                    "gross_amount": _str(d.gross_amount),
                    "currency": d.currency,
                    "seller_orgnr": d.seller_orgnr,
                    "ehf_sha256": d.ehf_sha256,
                }
                for d in ehf_docs
            ],
            "mail_docs": [
                {
                    "id": m.id,
                    "status": m.status.value,
                    "filename": m.filename,
                    "sha256": m.sha256,
                    "hint_gross_amount": _str(m.hint_gross_amount),
                    "hint_vendor": m.hint_vendor,
                    "hint_invoice_number": m.hint_invoice_number,
                    "ai_suggestion_json": m.ai_suggestion_json,
                }
                for m in mail_docs
            ],
        }
    ]


async def snap_mva_etterfakturer(
    db: AsyncSession,
    company: Company,
    path: str,
    parsed: dict[str, Any],
    *,
    snap_sales_document: SnapshotFn,
    coerce_positive_int: CoerceIntFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    doc_pk = coerce_positive_int(parsed.get("document_id"))
    if doc_pk is None:
        return []
    try:
        doc_snap = await snap_sales_document(db, company, path, doc_pk)
        doc_row = await get_sales_document(db, company=company, document_pk=doc_pk)
        settlement = (
            await faktura_payments.settlements(db, company=company, documents=[doc_row])
        ).get(doc_row.id)
        settlement_snap = (
            {
                "paid": _str(settlement.paid),
                "outstanding": _str(settlement.outstanding),
                "state": settlement.state.value,
            }
            if settlement is not None
            else None
        )
    except Exception as exc:
        if not is_handled_error(exc) and not isinstance(exc, LookupError):
            raise
        doc_snap = {"kind": "sales_document", "id": doc_pk, "missing": True}
        settlement_snap = None
    return [
        {
            "kind": "mva_etterfakturering",
            "vat_registered": bool(company.vat_registered),
            "vat_registered_from": _str(company.vat_registered_from),
            "document": doc_snap,
            "settlement": settlement_snap,
        }
    ]


async def snap_bankkobling_synkroniser_alle(
    db: AsyncSession, company: Company
) -> list[dict[str, Any]]:
    accounts = list(
        await db.scalars(
            select(BankConnectedAccount)
            .where(BankConnectedAccount.company_id == company.id)
            .options(
                selectinload(BankConnectedAccount.consent),
                selectinload(BankConnectedAccount.company_bank_account),
            )
            .order_by(BankConnectedAccount.id.asc())
        )
    )
    return [
        {
            "kind": "open_banking_sync_all",
            "accounts": [
                {
                    "id": a.id,
                    "provider": a.provider,
                    "external_account_id": a.external_account_id,
                    "name": a.name,
                    "bban": a.bban,
                    "iban": a.iban,
                    "currency": a.currency,
                    "company_bank_account_id": a.company_bank_account_id,
                    "company_bank_account": (
                        {
                            "id": a.company_bank_account.id,
                            "account": a.company_bank_account.account,
                            "effective_ledger_account": (
                                a.company_bank_account.effective_ledger_account
                            ),
                        }
                        if a.company_bank_account is not None
                        else None
                    ),
                    "consent_id": a.consent_id,
                    "consent_status": a.consent.status if a.consent is not None else None,
                    "consent_external_id": (
                        a.consent.external_consent_id if a.consent is not None else None
                    ),
                }
                for a in accounts
            ],
        }
    ]


async def _resolve_instruction_bank_gl_account(
    db: AsyncSession,
    *,
    company: Company,
    instruction: BankPaymentInstruction,
) -> str:
    """Resolve the company GL account for a payment instruction (fallback ``1920``)."""
    if instruction.connected_account_id is not None:
        conn = await db.scalar(
            select(BankConnectedAccount)
            .where(
                BankConnectedAccount.id == instruction.connected_account_id,
                BankConnectedAccount.company_id == company.id,
            )
            .options(selectinload(BankConnectedAccount.company_bank_account))
        )
        if conn is not None and conn.company_bank_account is not None:
            return conn.company_bank_account.effective_ledger_account

    norm_source = normalize_source_account_key(instruction.source_account)
    if norm_source:
        company_accounts = list(
            await db.scalars(
                select(CompanyBankAccount)
                .where(CompanyBankAccount.company_id == company.id)
                .order_by(CompanyBankAccount.id.asc())
            )
        )
        for acct in company_accounts:
            if normalize_source_account_key(acct.account) == norm_source:
                return acct.effective_ledger_account
    return "1920"


async def snap_bank_payment_instruction(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    """Snapshot payment instruction links, GL resolution, and matching E2E bank lines."""
    instr = await ztl_service.get_payment_instruction(db, company=company, instruction_id=pk)
    effective_gl = await _resolve_instruction_bank_gl_account(
        db, company=company, instruction=instr
    )
    batch_item_snap: dict[str, Any] | None = None
    if instr.payment_batch_item_id is not None:
        item = await db.scalar(
            select(PaymentBatchItem).where(
                PaymentBatchItem.id == instr.payment_batch_item_id,
                PaymentBatchItem.company_id == company.id,
            )
        )
        if item is not None:
            batch_item_snap = {
                "id": item.id,
                "item_kind": item.item_kind,
                "supplier_invoice_id": item.supplier_invoice_id,
                "payroll_run_id": item.payroll_run_id,
            }

    norm_e2e = bank_service.normalize_end_to_end_id(instr.end_to_end_id)
    e2e_lines_snap: list[dict[str, Any]] = []
    if norm_e2e is not None:
        matching_lines = list(
            await db.scalars(
                select(BankStatementLine)
                .options(selectinload(BankStatementLine.voucher_matches))
                .where(
                    BankStatementLine.company_id == company.id,
                    func.upper(func.trim(BankStatementLine.end_to_end_id)) == norm_e2e,
                    BankStatementLine.direction == CashFlowDirection.UT,
                )
                .order_by(BankStatementLine.id.asc())
            )
        )
        e2e_lines_snap = [
            {
                "id": ln.id,
                "bank_account_id": ln.bank_account_id,
                "booking_date": _str(ln.booking_date),
                "amount": _str(ln.amount),
                "is_matched": bool(ln.is_matched),
            }
            for ln in matching_lines
        ]

    default_booked_on = min(instr.due_date, faktura_payments.today_in_norway())
    return {
        "kind": "bank_payment_instruction",
        "id": instr.id,
        "instruction_kind": instr.kind,
        "purpose_code": instr.purpose_code,
        "end_to_end_id": instr.end_to_end_id,
        "connected_account_id": instr.connected_account_id,
        "supplier_invoice_id": instr.supplier_invoice_id,
        "mva_filing_id": instr.mva_filing_id,
        "payroll_run_id": instr.payroll_run_id,
        "payment_batch_item_id": instr.payment_batch_item_id,
        "payment_batch_item": batch_item_snap,
        "source_account": instr.source_account,
        "source_currency": instr.source_currency,
        "effective_ledger_account": effective_gl,
        "settled_transaction_pk": instr.settled_transaction_pk,
        "creditor_name": instr.creditor_name,
        "creditor_account": instr.creditor_account,
        "creditor_bic": instr.creditor_bic,
        "amount": _str(instr.amount),
        "currency": instr.currency,
        "cost_amount": _str(instr.cost_amount),
        "cost_currency": instr.cost_currency,
        "exchange_rate": _str(instr.exchange_rate),
        "kid": instr.kid,
        "message": instr.message,
        "due_date": _str(instr.due_date),
        "default_booked_on": _str(default_booked_on),
        "status": instr.status,
        "e2e_bank_lines": e2e_lines_snap,
    }


async def snap_loan(db: AsyncSession, company: Company, _path: str, pk: int) -> dict[str, Any]:
    """Snapshot loan master fields together with all sorted loan events."""
    loan = await laan_service.get_loan_row(db, company=company, loan_id=pk)
    return {
        "kind": "company_loan",
        "id": loan.id,
        "name": loan.name,
        "lender_name": loan.lender_name,
        "party_id": loan.party_id,
        "loan_type": loan.loan_type,
        "liability_account_number": loan.liability_account_number,
        "interest_account_number": loan.interest_account_number,
        "principal_amount": _str(loan.principal_amount),
        "start_date": _str(loan.start_date),
        "status": loan.status,
        "drawdown_transaction_pk": loan.drawdown_transaction_pk,
        "events": [
            {
                "id": ev.id,
                "event_type": ev.event_type,
                "event_date": _str(ev.event_date),
                "principal_amount": _str(ev.principal_amount),
                "interest_amount": _str(ev.interest_amount),
                "fee_amount": _str(ev.fee_amount),
                "total_amount": _str(ev.total_amount),
                "settlement_mode": ev.settlement_mode,
                "interest_account_number": ev.interest_account_number,
                "transaction_pk": ev.transaction_pk,
                "reversal_transaction_pk": ev.reversal_transaction_pk,
            }
            for ev in sorted(loan.events, key=lambda item: (item.event_date, item.id))
        ],
    }


async def snap_mva_elsewhere(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    coerce_int: CoerceIntFn,
    coerce_bool: CoerceBoolFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot live VAT period/year balances when ``book_settlement`` is truthy."""
    if not coerce_bool(parsed.get("book_settlement")):
        return []

    aar = coerce_int(parsed.get("aar"))
    naering_code = parsed.get("naering")
    naering_arg = naering_code if isinstance(naering_code, str) else None
    is_year = normalized_path.endswith("/mva/aar/annet-program")

    if aar is None:
        return [
            {
                "kind": "mva_elsewhere_settlement",
                "scope": "year" if is_year else "termin",
                "invalid_payload": True,
                "raw_aar": _str(parsed.get("aar")),
            }
        ]

    if not is_year:
        termin_idx = coerce_int(parsed.get("termin"))
        if termin_idx is None:
            return [
                {
                    "kind": "mva_elsewhere_settlement",
                    "scope": "termin",
                    "invalid_payload": True,
                    "year": aar,
                    "raw_termin": _str(parsed.get("termin")),
                }
            ]
        try:
            setup = await mva_naering.load(db, company)
            chosen = await mva_service.effective_naering_for_year(
                db, company, setup.get(naering_arg), setup, aar
            )
            period_ = chosen.termin(aar, termin_idx)
            melding = await mva_service.build_melding(db, company, period_, chosen, setup)
            filings = await mva_service.filings_for(db, company, period_, chosen, setup)
            closed_at = await mva_service.financial_year_closed_at(db, company, aar)
        except Exception as exc:
            if not (isinstance(exc, LookupError) or is_handled_error(exc)):
                raise
            return [
                {
                    "kind": "mva_elsewhere_settlement",
                    "scope": "termin",
                    "year": aar,
                    "termin": termin_idx,
                    "naering": naering_arg,
                    "error": type(exc).__name__,
                }
            ]
        return [
            {
                "kind": "mva_elsewhere_settlement",
                "scope": "termin",
                "year": aar,
                "termin": termin_idx,
                "period_type": period_.period_type.value,
                "category": chosen.category.value,
                "closed_at": _str(closed_at),
                "content_hash": mva_service.content_hash(melding),
                "fastsatt_merverdiavgift": _str(melding.fastsatt_merverdiavgift),
                "booked_output_vat": _str(melding.booked_output_vat),
                "booked_input_vat": _str(melding.booked_input_vat),
                "rounding": _str(melding.rounding),
                "filings": [
                    {
                        "id": f.id,
                        "status": f.status,
                        "settlement_transaction_pk": f.settlement_transaction_pk,
                    }
                    for f in filings
                ],
            }
        ]

    today = oslo_today()
    try:
        setup = await mva_naering.load(db, company)
        chosen = setup.get(naering_arg)
        closed_at = await mva_service.financial_year_closed_at(db, company, aar)
        summaries = await mva_service.year_overview(db, company, aar, chosen, setup)
        proposals = await mva_elsewhere.proposals(db, company, summaries, setup)
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        return [
            {
                "kind": "mva_elsewhere_settlement",
                "scope": "year",
                "year": aar,
                "naering": naering_arg,
                "as_of_date": _str(today),
                "error": type(exc).__name__,
            }
        ]

    periods_snap: list[dict[str, Any]] = []
    for summary in summaries:
        if not mva_service.is_past(summary.termin, today):
            continue
        proposal = proposals.get(summary.termin.index)
        periods_snap.append(
            {
                "termin": summary.termin.index,
                "period_type": summary.termin.period_type.value,
                "content_hash": mva_service.content_hash(summary.melding),
                "fastsatt_merverdiavgift": _str(summary.melding.fastsatt_merverdiavgift),
                "booked_output_vat": _str(summary.melding.booked_output_vat),
                "booked_input_vat": _str(summary.melding.booked_input_vat),
                "rounding": _str(summary.melding.rounding),
                "latest_filing_id": summary.latest.id if summary.latest is not None else None,
                "latest_status": summary.latest.status if summary.latest is not None else None,
                "proposal_voucher_pk": proposal.voucher_pk if proposal is not None else None,
                "proposal_amount": _str(proposal.amount) if proposal is not None else None,
            }
        )
    return [
        {
            "kind": "mva_elsewhere_settlement",
            "scope": "year",
            "year": aar,
            "naering": naering_arg,
            "category": chosen.category.value,
            "as_of_date": _str(today),
            "closed_at": _str(closed_at),
            "periods": periods_snap,
        }
    ]


async def snap_commerce_event_live(
    db: AsyncSession,
    company: Company,
    pk: int,
    *,
    json_safe: JsonSafeFn,
) -> dict[str, Any]:
    """Snapshot a synced commerce event together with its parent connection accounting config."""
    from myntos.domain.koblinger import service as koblinger_service

    cev, conn = await koblinger_service.get_event(db, company=company, event_id=pk)
    return {
        "kind": "commerce_event",
        "id": cev.id,
        "connection_id": cev.connection_id,
        "connection_status": conn.status,
        "connection_config_json": json_safe(conn.config_json),
        "provider": cev.provider,
        "external_event_id": cev.external_event_id,
        "event_kind": cev.event_kind,
        "event_date": _str(cev.event_date),
        "reference": cev.reference,
        "currency": cev.currency,
        "gross_sales": _str(cev.gross_sales),
        "refunds": _str(cev.refunds),
        "fees": _str(cev.fees),
        "net_amount": _str(cev.net_amount),
        "status": cev.status,
        "needs_review": bool(cev.needs_review),
        "booked_voucher_id": cev.booked_voucher_id,
        "canonical_payload": json_safe(cev.canonical_payload),
    }


async def snap_connected_account_live(
    db: AsyncSession,
    company: Company,
    pk: int,
    *,
    missing_error_cls: type[Exception],
) -> dict[str, Any]:
    """Snapshot a PSD2 connected account with its linked GL bank account and consent state."""
    acct = await db.scalar(
        select(BankConnectedAccount)
        .where(
            BankConnectedAccount.id == pk,
            BankConnectedAccount.company_id == company.id,
        )
        .options(
            selectinload(BankConnectedAccount.consent),
            selectinload(BankConnectedAccount.company_bank_account),
        )
    )
    if acct is None:
        raise missing_error_cls("finner ikke tilkoblet bankkonto")
    return {
        "kind": "bank_connected_account",
        "id": acct.id,
        "provider": acct.provider,
        "external_account_id": acct.external_account_id,
        "name": acct.name,
        "bban": acct.bban,
        "iban": acct.iban,
        "currency": acct.currency,
        "company_bank_account_id": acct.company_bank_account_id,
        "company_bank_account": (
            {
                "id": acct.company_bank_account.id,
                "account": acct.company_bank_account.account,
                "effective_ledger_account": acct.company_bank_account.effective_ledger_account,
            }
            if acct.company_bank_account is not None
            else None
        ),
        "consent_id": acct.consent_id,
        "consent_status": acct.consent.status if acct.consent is not None else None,
        "consent_external_id": (
            acct.consent.external_consent_id if acct.consent is not None else None
        ),
    }


async def snap_splitt_bilag(
    db: AsyncSession,
    company: Company,
    path: str,
    parsed: dict[str, Any],
    *,
    snap_voucher: SnapshotFn,
    snap_bank_line: SnapshotFn,
    coerce_positive_int: CoerceIntFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot target voucher and bank lines for ``POST .../betalinger/splitt-bilag``."""
    snapshots: list[dict[str, Any]] = []
    voucher_pk = coerce_positive_int(parsed.get("voucher_id"))
    if voucher_pk is not None:
        try:
            snapshots.append(await snap_voucher(db, company, path, voucher_pk))
        except Exception as exc:
            if not (isinstance(exc, LookupError) or is_handled_error(exc)):
                raise
            snapshots.append({"kind": "voucher", "id": voucher_pk, "missing": True})
    raw_ids = parsed.get("line_ids")
    if isinstance(raw_ids, list):
        seen: set[int] = set()
        for raw_id in raw_ids:
            line_pk = coerce_positive_int(raw_id)
            if line_pk is None or line_pk in seen:
                continue
            seen.add(line_pk)
            try:
                snapshots.append(await snap_bank_line(db, company, path, line_pk))
            except Exception as exc:
                if not (isinstance(exc, LookupError) or is_handled_error(exc)):
                    raise
                snapshots.append({"kind": "bank_statement_line", "id": line_pk, "missing": True})
    return snapshots


def _bank_account_row_snap(ba: CompanyBankAccount) -> dict[str, Any]:
    return {
        "id": ba.id,
        "account": ba.account,
        "iban": ba.iban,
        "ledger_account_number": ba.ledger_account_number,
        "effective_ledger_account": ba.effective_ledger_account,
        "currency": ba.currency,
        "is_primary": bool(ba.is_primary),
    }


async def snap_bank_statement_import(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    form: str | None,
    *,
    file_sha256: str | None,
    coerce_positive_int: CoerceIntFn,
) -> list[dict[str, Any]]:
    """Snapshot target ``CompanyBankAccount`` GL/currency mapping & file hash for bank imports."""
    bank_account_id: int | None = None
    if form:
        try:
            parsed_form = json.loads(form)
        except (ValueError, TypeError):
            parsed_form = None
        if isinstance(parsed_form, dict):
            raw_ba = parsed_form.get("bank_account_id")
            bank_account_id = coerce_positive_int(
                raw_ba[-1] if isinstance(raw_ba, list) and raw_ba else raw_ba
            )

    kind = (
        "bank_csv_statement_import"
        if normalized_path.endswith("/bank/kontoutskrifter/csv")
        else (
            "bank_pdf_statement_import"
            if normalized_path.endswith("/bank/pdf")
            else "bank_camt_statement_import"
        )
    )
    existing_id = (
        await db.scalar(
            select(BankStatementFile.id).where(
                BankStatementFile.company_id == company.id, BankStatementFile.sha256 == file_sha256
            )
        )
        if file_sha256
        else None
    )
    base: dict[str, Any] = {
        "kind": kind,
        "file_sha256": file_sha256,
        "already_imported_file_id": existing_id,
        "bank_account_id": bank_account_id,
    }
    if bank_account_id is not None:
        ba = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.id == bank_account_id,
                CompanyBankAccount.company_id == company.id,
            )
        )
        base["bank_account"] = (
            _bank_account_row_snap(ba)
            if ba is not None
            else {"id": bank_account_id, "missing": True}
        )
        return [base]
    accounts = list(
        await db.scalars(
            select(CompanyBankAccount)
            .where(CompanyBankAccount.company_id == company.id)
            .order_by(CompanyBankAccount.id.asc())
        )
    )
    base["company_bank_accounts"] = [_bank_account_row_snap(ba) for ba in accounts]
    return [base]
