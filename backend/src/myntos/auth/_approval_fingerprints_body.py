"""TOCTOU snapshotters for JSON-body-addressed outbound send & filing routes.

Split out of :mod:`myntos.auth._approval_fingerprints_extra` so both modules
stay concise and easy to audit. Covers ``/utsendelse/epost/send``,
``/utsendelse/delingslenker``, ``/utsendelse/purreplan/kjor``,
``/mva/termin/{send,kontroll}``, ``/amelding/send``,
``/aarsregnskap/{send,klargjor}``, ``/skattemelding/kontroll``, and
``/aksjonaer/send``.

Each statutory filing snapshots the **actual computed filing payload** for the
target period/year rather than hashing the entire company's raw ledger:
- Unrelated vouchers (another VAT term, non-VAT accounts, or a newer financial
  year) never falsely invalidate a waiting filing approval.
- Every field that reaches Skatteetaten or Brønnøysundregistrene (employment
  end dates/reasons/FTE %, shareholder opening holdings, annual account notes,
  account mappings, prior-year comparatives, and contact/representative details)
  is included so post-hold mutations always trigger ``approval_target_changed``.
"""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import json
from collections.abc import Awaitable, Callable, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aarsregnskap.models import AarsregnskapFiling
from myntos.aksjonaer import compute as aksjonaer_compute
from myntos.aksjonaer import service as aksjonaer_service
from myntos.aksjonaer.models import AksjonaerFiling
from myntos.amelding import builder as amelding_builder
from myntos.amelding.models import AmeldingSubmission
from myntos.auth._approval_fingerprints_ops import (
    SnapshotTargetMissingError as SnapshotTargetMissingError,
)
from myntos.auth._approval_fingerprints_ops import (
    company_document_branding_snap,
    compute_ops_snapshots,
)
from myntos.auth._approval_fingerprints_ops_payroll import opt_str as _str
from myntos.auth._approval_fingerprints_ops_settlement import (
    snap_fx_payment_validate,
    snap_open_banking_consent_init,
    snap_skattekort_fetch,
)
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import reminders as reminder_service
from myntos.domain.faktura.mass import auto_purring
from myntos.domain.faktura.models import InvoiceStatus, SalesDocument
from myntos.domain.faktura.portal_models import (
    AutoPurringPlan,
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
)
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company, Party
from myntos.domain.lonn.models import Employee, PayrollRunLine
from myntos.domain.mva import naering as mva_naering
from myntos.domain.mva import service as mva_service
from myntos.skattemelding import service as skattemelding_service
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingGrunnlag

SnapshotFn = Callable[[AsyncSession, Company, str, int], Awaitable[dict[str, Any]]]

# Read-only placeholder passed to ``skattemelding_service.prepare`` (which only
# puts ``user.id`` / ``user.full_name`` into the in-memory SAF-T header metadata
# and never persists or exposes it).
_FINGERPRINT_USER = User(id=0, email="", full_name="Myntos")


def _pii_digest(value: str | None) -> str | None:
    """Return a zero-PII SHA-256 digest of a sensitive identifier (e.g. fødselsnummer)."""
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


_INT_ADAPTER: TypeAdapter[int] = TypeAdapter(int)
_BOOL_ADAPTER: TypeAdapter[bool] = TypeAdapter(bool)


def coerce_body_int(raw: Any) -> int | None:
    """Coerce JSON body integers identically to Pydantic v2 lax ``int`` validation.

    Delegates directly to :class:`pydantic.TypeAdapter` so long zero-padded
    strings, integral decimals, booleans, and non-canonical forms accepted by
    FastAPI request schemas can never diverge from TOCTOU fingerprinting or
    «Gjelder» card target resolution.
    """
    if raw is None:
        return None
    try:
        return _INT_ADAPTER.validate_python(raw)
    except (ValidationError, ValueError, TypeError):
        return None


def coerce_body_positive_int(raw: Any) -> int | None:
    """Coerce a JSON body value to a strictly positive ``int`` (or ``None``)."""
    value = coerce_body_int(raw)
    return value if value is not None and value > 0 else None


def coerce_body_bool(raw: Any) -> bool | None:
    """Coerce JSON body booleans identically to Pydantic v2 lax ``bool`` validation."""
    if raw is None:
        return None
    try:
        return _BOOL_ADAPTER.validate_python(raw)
    except (ValidationError, ValueError, TypeError):
        return None


def _json_safe(value: Any) -> Any:
    """Convert nested dataclasses, Decimals, dates, and enums into canonical JSON primitives."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, enum.Enum):
        return value.value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: _json_safe(value.__dict__[field.name])
            for field in dataclasses.fields(value)
        }
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_json_safe(item) for item in value)
    return str(value)


async def _snap_payslip_line(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    row = await db.scalar(
        select(PayrollRunLine).where(
            PayrollRunLine.id == pk, PayrollRunLine.company_id == company.id
        )
    )
    if row is None:
        raise SnapshotTargetMissingError("finner ikke lønnsslippen")
    return {
        "kind": "payroll_run_line",
        "id": row.id,
        "payroll_run_id": row.payroll_run_id,
        "employee_id": row.employee_id,
        "employee_name": row.employee_name,
        "gross_salary": _str(row.gross_salary),
        "forskuddstrekk": _str(row.forskuddstrekk),
        "net_pay": _str(row.net_pay),
        "company_branding": company_document_branding_snap(company),
    }


async def _mva_body_snapshot(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot the computed MVA melding for the target ``(aar, termin, naering)`` only."""
    aar = coerce_body_int(parsed.get("aar"))
    termin_idx = coerce_body_int(parsed.get("termin"))
    naering_code = parsed.get("naering")
    if aar is None or termin_idx is None:
        return []
    naering_arg = naering_code if isinstance(naering_code, str) else None
    try:
        setup = await mva_naering.load(db, company)
        chosen = await mva_service.effective_naering_for_year(
            db, company, setup.get(naering_arg), setup, aar
        )
        period_ = chosen.termin(aar, termin_idx)
        melding = await mva_service.build_melding(db, company, period_, chosen, setup)
        filings = await mva_service.filings_for(db, company, period_, chosen, setup)
    except Exception as exc:
        if not is_handled_error(exc):
            raise
        return [
            {
                "kind": "mva_period_melding",
                "year": aar,
                "termin": termin_idx,
                "naering": naering_arg,
                "error": type(exc).__name__,
            }
        ]
    return [
        {
            "kind": "mva_period_melding",
            "year": aar,
            "termin": termin_idx,
            "period_type": period_.period_type.value,
            "category": chosen.category.value,
            "content_hash": mva_service.content_hash(melding),
            "fastsatt_merverdiavgift": _str(melding.fastsatt_merverdiavgift),
            "booked_output_vat": _str(melding.booked_output_vat),
            "booked_input_vat": _str(melding.booked_input_vat),
            "rounding": _str(melding.rounding),
            "lines": [
                {
                    "mva_kode": ln.mva_kode,
                    "grunnlag": _str(ln.grunnlag),
                    "sats": _str(ln.sats),
                    "merverdiavgift": _str(ln.merverdiavgift),
                    "spesifikasjon": ln.spesifikasjon,
                }
                for ln in melding.lines
            ],
            "filings": [
                {
                    "id": f.id,
                    "status": f.status,
                    "content_hash": f.content_hash,
                    "fastsatt_merverdiavgift": _str(f.fastsatt_merverdiavgift),
                }
                for f in filings
            ],
        }
    ]


async def _amelding_body_snapshot(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot the complete computed A-melding payload (employments, incomes, tax, AGA)."""
    year = coerce_body_int(parsed.get("year"))
    month = coerce_body_int(parsed.get("month"))
    if year is None or month is None:
        return []
    try:
        payload = await amelding_builder.build_amelding(
            db, company=company, year=year, month=month, include_fnr=False
        )
    except Exception as exc:
        if not is_handled_error(exc):
            raise
        return [
            {
                "kind": "amelding_month_payload",
                "year": year,
                "month": month,
                "error": type(exc).__name__,
            }
        ]
    recipient_ids = sorted({r.employee_id for r in payload.inntektsmottakere})
    fnr_hmacs: dict[str, str] = {}
    if recipient_ids:
        hmac_rows = (
            await db.execute(
                select(Employee.id, Employee.fnr_hmac).where(
                    Employee.company_id == company.id,
                    Employee.id.in_(recipient_ids),
                )
            )
        ).all()
        fnr_hmacs = {str(eid): str(hmac) for eid, hmac in hmac_rows}
    submissions = list(
        await db.scalars(
            select(AmeldingSubmission)
            .where(
                AmeldingSubmission.company_id == company.id,
                AmeldingSubmission.year == year,
                AmeldingSubmission.month == month,
            )
            .order_by(AmeldingSubmission.id)
        )
    )
    return [
        {
            "kind": "amelding_month_payload",
            "year": year,
            "month": month,
            "company_orgnr": company.orgnr,
            "employee_fnr_hmacs": fnr_hmacs,
            "payload": _json_safe(payload),
            "submissions": [
                {
                    "id": s.id,
                    "status": s.status,
                    "is_replacement": bool(s.is_replacement),
                    "forsendelses_id": s.forsendelses_id,
                }
                for s in submissions
            ],
        }
    ]


async def _aarsregnskap_body_snapshot(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot the full computed annual accounts (statements, notes, mappings, comparatives)."""
    aar = coerce_body_int(parsed.get("aar"))
    if aar is None:
        return []
    try:
        computed = await aarsregnskap_service.build_computed(db, company, aar)
    except Exception as exc:
        if not is_handled_error(exc):
            raise
        return [
            {
                "kind": "aarsregnskap_computed",
                "year": aar,
                "error": type(exc).__name__,
            }
        ]
    aars_filings = list(
        await db.scalars(
            select(AarsregnskapFiling)
            .where(AarsregnskapFiling.company_id == company.id, AarsregnskapFiling.year == aar)
            .order_by(AarsregnskapFiling.id)
        )
    )
    return [
        {
            "kind": "aarsregnskap_computed",
            "year": aar,
            "content_hash": computed.content_hash,
            "company": {
                "name": company.name,
                "orgnr": company.orgnr,
                "email": company.email,
                "phone": company.phone,
                "address_line": company.address_line,
                "postal_code": company.postal_code,
                "city": company.city,
            },
            "computed": _json_safe(computed),
            "filings": [
                {
                    "id": f.id,
                    "status": f.status,
                    "content_hash": f.content_hash,
                    "aarsresultat": _str(f.aarsresultat),
                    "sum_eiendeler": _str(f.sum_eiendeler),
                }
                for f in aars_filings
            ],
        }
    ]


async def _skattemelding_body_snapshot(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot the computed tax return (næringsspesifikasjon, formue, grunnlag) for ``aar``."""
    aar = coerce_body_int(parsed.get("aar"))
    if aar is None:
        return []
    auditor_answer = coerce_body_bool(parsed.get("revisor"))
    grunnlag = await db.scalar(
        select(SkattemeldingGrunnlag).where(
            SkattemeldingGrunnlag.company_id == company.id,
            SkattemeldingGrunnlag.year == aar,
        )
    )
    skatt_filings = list(
        await db.scalars(
            select(SkattemeldingFiling)
            .where(
                SkattemeldingFiling.company_id == company.id,
                SkattemeldingFiling.year == aar,
            )
            .order_by(SkattemeldingFiling.id)
        )
    )
    grunnlag_snap = (
        {
            "fremfoert_underskudd": _str(grunnlag.fremfoert_underskudd),
            "midlertidige_forskjeller": grunnlag.midlertidige_forskjeller,
            "inngaaende_egenkapital_overstyring": _str(grunnlag.inngaaende_egenkapital_overstyring),
        }
        if grunnlag is not None
        else None
    )
    filings_snap = [
        {"id": f.id, "status": f.status, "content_hash": f.content_hash} for f in skatt_filings
    ]
    try:
        prepared = await skattemelding_service.prepare(
            db,
            company=company,
            year=aar,
            user=_FINGERPRINT_USER,
            auditor_answer=auditor_answer,
        )
    except Exception as exc:
        if not is_handled_error(exc):
            raise
        return [
            {
                "kind": "skattemelding_computed",
                "year": aar,
                "error": type(exc).__name__,
                "grunnlag": grunnlag_snap,
                "filings": filings_snap,
            }
        ]
    return [
        {
            "kind": "skattemelding_computed",
            "year": aar,
            "nsp": _json_safe(prepared.nsp),
            "formue": _json_safe(prepared.formue),
            "personinntekt": _json_safe(prepared.personinntekt),
            "accounts": _json_safe(prepared.accounts),
            "auditor": _json_safe(prepared.auditor),
            "fremfoert_underskudd": _str(prepared.fremfoert_underskudd),
            "opening_equity_override": _str(prepared.opening_equity_override),
            "temporary_differences": (
                _json_safe(prepared.raw.temporary_differences) if prepared.raw is not None else []
            ),
            "formue_valuations": [
                {
                    "id": v.id,
                    "tax_year": v.tax_year,
                    "asset_kind": v.asset_kind,
                    "security_id": v.security_id,
                    "fixed_asset_id": v.fixed_asset_id,
                    "label": v.label,
                    "kommune_nr": v.kommune_nr,
                    "gnr_bnr": v.gnr_bnr,
                    "book_value": _str(v.book_value),
                    "formue_value": _str(v.formue_value),
                }
                for v in prepared.formue_valuations
            ],
            "farm_tax_card": _json_safe(prepared.farm_tax_card),
            "fritaksmetoden": _json_safe(prepared.fritaksmetoden),
            "grunnlag": grunnlag_snap,
            "filings": filings_snap,
        }
    ]


async def _aksjonaer_body_snapshot(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot the full computed RF-1086 register (opening holdings, events, capital, contacts)."""
    aar = coerce_body_int(parsed.get("aar"))
    if aar is None:
        return []
    share_class_id = coerce_body_int(parsed.get("share_class_id"))
    contact_email = (
        (parsed.get("contact_email") if isinstance(parsed.get("contact_email"), str) else None)
        or company.email
        or ""
    ).strip() or None
    try:
        classes = await aksjonaer_service.list_share_classes(db, company)
        shareholders = await aksjonaer_service.list_shareholders(db, company)
        ledger_cap = await aksjonaer_service.ledger_share_capital_for_year(db, company, aar)
        computed = aksjonaer_compute.compute_year(
            company=company,
            year=aar,
            share_classes=classes,
            shareholders=shareholders,
            contact_email=contact_email,
            ledger_share_capital=ledger_cap,
        )
    except Exception as exc:
        if not is_handled_error(exc):
            raise
        return [
            {
                "kind": "aksjonaer_computed",
                "year": aar,
                "share_class_id": share_class_id,
                "error": type(exc).__name__,
            }
        ]

    target_classes = (
        [c for c in computed.classes if c.share_class.id == share_class_id]
        if share_class_id is not None
        else list(computed.classes)
    )
    ak_filings = list(
        await db.scalars(
            select(AksjonaerFiling)
            .where(AksjonaerFiling.company_id == company.id, AksjonaerFiling.year == aar)
            .order_by(AksjonaerFiling.id)
        )
    )
    return [
        {
            "kind": "aksjonaer_computed",
            "year": aar,
            "share_class_id": share_class_id,
            "company": {
                "name": company.name,
                "orgnr": company.orgnr,
                "email": company.email,
                "phone": company.phone,
            },
            "company_opening_capital": _str(computed.company_opening_capital),
            "company_closing_capital": _str(computed.company_closing_capital),
            "ledger_share_capital": _str(computed.ledger_share_capital),
            "findings": _json_safe(computed.findings),
            "classes": [
                {
                    "id": c.share_class.id,
                    "code": c.share_class.code,
                    "name": c.share_class.name,
                    "isin": c.share_class.isin,
                    "opening_year": c.share_class.opening_year,
                    "opening_shares": c.share_class.opening_shares,
                    "opening_par_value": _str(c.share_class.opening_par_value),
                    "opening_share_capital": _str(c.share_class.opening_share_capital),
                    "opening_paid_in_capital": _str(c.share_class.opening_paid_in_capital),
                    "opening_paid_in_premium": _str(c.share_class.opening_paid_in_premium),
                    "opening_holdings": [
                        {
                            "shareholder_id": oh.shareholder_id,
                            "shares": oh.shares,
                        }
                        for oh in c.share_class.opening_holdings
                    ],
                    "opening": _json_safe(c.opening),
                    "closing": _json_safe(c.closing),
                    "liquidated": bool(c.liquidated),
                    "event_timestamps": _json_safe(c.event_timestamps),
                    "findings": _json_safe(c.findings),
                    "year_events": [
                        {
                            "id": ev.id,
                            "event_type": ev.event_type,
                            "subtype": ev.subtype,
                            "event_date": _str(ev.event_date),
                            "description": ev.description,
                            "total_shares": ev.total_shares,
                            "par_value_after": _str(ev.par_value_after),
                            "total_amount": _str(ev.total_amount),
                            "premium_amount": _str(ev.premium_amount),
                            "amount_per_share": _str(ev.amount_per_share),
                            "details": _json_safe(ev.details),
                            "shares_after": shares_after,
                            "capital_after": _str(cap_after),
                        }
                        for ev, shares_after, cap_after in c.year_events
                    ],
                    "shareholders": [
                        {
                            "id": sh.shareholder.id,
                            "kind": sh.shareholder.kind,
                            "name": sh.shareholder.name,
                            "orgnr": sh.shareholder.orgnr,
                            "national_id_sha256": _pii_digest(sh.shareholder.national_id),
                            "foreign_id": sh.shareholder.foreign_id,
                            "address": sh.shareholder.address,
                            "postal_code": sh.shareholder.postal_code,
                            "city": sh.shareholder.city,
                            "country_code": sh.shareholder.country_code,
                            "email": sh.shareholder.email,
                            "is_own_shares": bool(sh.shareholder.is_own_shares),
                            "opening_shares": sh.opening_shares,
                            "closing_shares": sh.closing_shares,
                            "ownership_percent": _str(sh.ownership_percent),
                            "dividends_total": _str(sh.dividends_total),
                            "events": [
                                {
                                    "event_id": se.event.id,
                                    "event_type": se.event.event_type,
                                    "event_date": _str(se.event.event_date),
                                    "role": se.line.role,
                                    "shares": se.line.shares,
                                    "amount": _str(se.line.amount),
                                    "paid_in_premium": _str(se.line.paid_in_premium),
                                    "withholding_tax": _str(se.line.withholding_tax),
                                    "withholding_tax_rate": se.line.withholding_tax_rate,
                                    "withholding_tax_country": se.line.withholding_tax_country,
                                    "counterparty_orgnr": se.line.counterparty_orgnr,
                                    "counterparty_national_id_sha256": _pii_digest(
                                        se.line.counterparty_national_id
                                    ),
                                }
                                for se in sh.events
                            ],
                        }
                        for sh in c.shareholders
                    ],
                }
                for c in target_classes
            ],
            "filings": [
                {"id": f.id, "status": f.status, "content_hash": f.content_hash} for f in ak_filings
            ],
        }
    ]


async def _resolve_auto_purring_recipient_emails(
    db: AsyncSession, company_id: int, doc_ids: list[int]
) -> tuple[dict[int, str], dict[int, str]]:
    """Return ``(resolved_recipient_email, party_email)`` maps for candidate auto-purring docs."""
    ids = list(dict.fromkeys(doc_ids))
    if not ids:
        return {}, {}
    email_rows = (
        await db.execute(
            select(DocumentEmailLog.document_ref_id, DocumentEmailLog.recipient_email)
            .where(
                DocumentEmailLog.company_id == company_id,
                DocumentEmailLog.document_kind == DocumentEmailKind.FAKTURA,
                DocumentEmailLog.document_ref_id.in_(ids),
                DocumentEmailLog.status == DocumentEmailStatus.SENDT,
            )
            .order_by(DocumentEmailLog.sent_at.desc(), DocumentEmailLog.id.desc())
        )
    ).all()
    resolved: dict[int, str] = {}
    for doc_id, email in email_rows:
        if doc_id not in resolved and email and email.strip():
            resolved[int(doc_id)] = email.strip()

    party_rows = (
        await db.execute(
            select(SalesDocument.id, Party.email)
            .join(
                Party,
                (Party.id == SalesDocument.party_id) & (Party.company_id == company_id),
            )
            .where(SalesDocument.company_id == company_id, SalesDocument.id.in_(ids))
        )
    ).all()
    party_emails: dict[int, str] = {}
    for doc_id, party_email in party_rows:
        cleaned = (party_email or "").strip()
        if cleaned:
            party_emails[int(doc_id)] = cleaned
            if int(doc_id) not in resolved:
                resolved[int(doc_id)] = cleaned
    return resolved, party_emails


def _reminder_history_snap(records: list[Any]) -> list[dict[str, Any]]:
    return [
        {
            "id": rec.reminder.id,
            "kind": rec.reminder.kind.value,
            "sequence_no": rec.reminder.sequence_no,
            "sent_date": _str(rec.reminder.sent_date),
            "new_due_date": _str(rec.reminder.new_due_date),
            "voucher_reversed": bool(rec.voucher_reversed),
        }
        for rec in records
    ]


def _settlement_snap(settlement: Any) -> dict[str, Any] | None:
    if settlement is None:
        return None
    return {
        "paid": _str(settlement.paid),
        "outstanding": _str(settlement.outstanding),
        "state": settlement.state.value,
    }


async def _snap_auto_purring_run(
    db: AsyncSession,
    company: Company,
    path: str,
    parsed: dict[str, Any],
    *,
    snap_sales_document: SnapshotFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    plan = await db.scalar(select(AutoPurringPlan).where(AutoPurringPlan.company_id == company.id))
    doc_ids = parsed.get("document_ids")
    selected_ids: set[int] | None = None
    target_docs: list[dict[str, Any]] = []
    if isinstance(doc_ids, list) and doc_ids:
        coerced_ids = [cid for r in doc_ids if (cid := coerce_body_positive_int(r)) is not None]
        selected_ids = set(coerced_ids)
        resolved_emails, party_emails = await _resolve_auto_purring_recipient_emails(
            db, company.id, coerced_ids
        )
        loaded_docs = (
            list(
                await db.scalars(
                    select(SalesDocument)
                    .options(selectinload(SalesDocument.lines))
                    .where(
                        SalesDocument.company_id == company.id,
                        SalesDocument.id.in_(coerced_ids),
                    )
                )
            )
            if coerced_ids
            else []
        )
        settlement_map = (
            await faktura_payments.settlements(db, company=company, documents=loaded_docs)
            if loaded_docs
            else {}
        )
        reminders_map = (
            await reminder_service._load_reminders_batch(
                db, company=company, document_pks=[d.id for d in loaded_docs]
            )
            if loaded_docs
            else {}
        )
        for coerced_id in coerced_ids:
            try:
                doc_snap = await snap_sales_document(db, company, path, coerced_id)
                doc_snap["party_email"] = party_emails.get(coerced_id)
                doc_snap["resolved_recipient_email"] = resolved_emails.get(coerced_id)
                doc_snap["settlement"] = _settlement_snap(settlement_map.get(coerced_id))
                doc_snap["reminders"] = _reminder_history_snap(reminders_map.get(coerced_id, []))
                target_docs.append(doc_snap)
            except Exception as exc:
                if not is_handled_error(exc):
                    raise
                target_docs.append({"document_id": coerced_id, "missing": True})
    else:
        issued_docs = list(
            await db.scalars(
                select(SalesDocument)
                .options(selectinload(SalesDocument.lines))
                .where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.status == InvoiceStatus.UTSTEDT,
                )
                .order_by(SalesDocument.id)
            )
        )
        all_ids = [d.id for d in issued_docs]
        resolved_emails, party_emails = await _resolve_auto_purring_recipient_emails(
            db, company.id, all_ids
        )
        settlement_map = (
            await faktura_payments.settlements(db, company=company, documents=issued_docs)
            if issued_docs
            else {}
        )
        reminders_map = (
            await reminder_service._load_reminders_batch(db, company=company, document_pks=all_ids)
            if all_ids
            else {}
        )
        target_docs = [
            {
                "id": d.id,
                "document_number": d.document_number,
                "due_date": _str(d.due_date),
                "party_id": d.party_id,
                "buyer_name": d.buyer_name,
                "party_email": party_emails.get(d.id),
                "resolved_recipient_email": resolved_emails.get(d.id),
                "settlement": _settlement_snap(settlement_map.get(d.id)),
                "reminders": _reminder_history_snap(reminders_map.get(d.id, [])),
            }
            for d in issued_docs
        ]
    preview_snap: dict[str, Any]
    try:
        preview = await auto_purring.preview_due_auto_purring(db, company=company)
        preview_snap = {
            "as_of_date": _str(preview.as_of_date),
            "items": [
                {
                    "document_id": item.document_id,
                    "document_number": item.document_number,
                    "due_date": _str(item.due_date),
                    "days_overdue": item.days_overdue,
                    "recommended_kind": item.recommended_kind.value,
                    "sequence_no": item.sequence_no,
                    "new_due_date": _str(item.new_due_date),
                    "principal_amount": _str(item.principal_amount),
                    "fee_amount": _str(item.fee_amount),
                    "interest_amount": _str(item.interest_amount),
                    "total_amount": _str(item.total_amount),
                    "allowed": bool(item.allowed),
                    "blocking_reason": item.blocking_reason,
                    "recipient_email": item.recipient_email,
                }
                for item in preview.items
                if selected_ids is None or item.document_id in selected_ids
            ],
        }
    except Exception as exc:
        if not is_handled_error(exc):
            raise
        preview_snap = {"error": True}

    return [
        {
            "kind": "auto_purring_run",
            "as_of_date": preview_snap.get("as_of_date"),
            "company_branding": company_document_branding_snap(company),
            "plan": (
                {
                    "enabled": bool(plan.enabled),
                    "reminder_days_after_due": plan.reminder_days_after_due,
                    "purring_days_after_due": plan.purring_days_after_due,
                    "inkassovarsel_days_after_due": plan.inkassovarsel_days_after_due,
                    "include_default_interest": bool(plan.include_default_interest),
                    "auto_email_via_eea": bool(plan.auto_email_via_eea),
                }
                if plan is not None
                else None
            ),
            "documents": target_docs,
            "preview": preview_snap,
        }
    ]


async def compute_body_snapshots(
    db: AsyncSession,
    company: Company,
    path: str,
    body: bytes | None,
    *,
    query: str | None = None,
    form: str | None = None,
    files: Sequence[Any] | None = None,
    snap_sales_document: SnapshotFn,
    snap_supplier_invoice: SnapshotFn,
    snap_quote: SnapshotFn,
    snap_reminder: SnapshotFn,
    snap_bank_line: SnapshotFn,
    snap_timesheet_period: SnapshotFn,
    snap_voucher: SnapshotFn,
    snap_incoming_mail: SnapshotFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot mutable DB state referenced via JSON body (or implicit batch) on mutating routes."""
    parsed: dict[str, Any]
    if not body:
        parsed = {}
    else:
        try:
            raw_parsed: Any = json.loads(body)
        except (ValueError, UnicodeDecodeError, RecursionError):
            return []
        if raw_parsed is None:
            parsed = {}
        elif not isinstance(raw_parsed, dict):
            return []
        else:
            parsed = raw_parsed

    normalized = path.rstrip("/")
    ops = await compute_ops_snapshots(
        db,
        company,
        normalized,
        parsed,
        query=query,
        form=form,
        files=files,
        snap_sales_document=snap_sales_document,
        snap_supplier_invoice=snap_supplier_invoice,
        snap_bank_line=snap_bank_line,
        snap_timesheet_period=snap_timesheet_period,
        snap_voucher=snap_voucher,
        snap_incoming_mail=snap_incoming_mail,
        coerce_int=coerce_body_int,
        coerce_positive_int=coerce_body_positive_int,
        coerce_bool=coerce_body_bool,
        json_safe=_json_safe,
        is_handled_error=is_handled_error,
    )
    if ops:
        return ops

    if normalized.endswith("/utsendelse/purreplan/kjor"):
        return await _snap_auto_purring_run(
            db,
            company,
            path,
            parsed,
            snap_sales_document=snap_sales_document,
            is_handled_error=is_handled_error,
        )

    if not body:
        return []
    if normalized.endswith("/utsendelse/epost/send"):
        kind = str(parsed.get("document_kind") or "").strip().lower()
        ref_id = coerce_body_positive_int(parsed.get("document_ref_id"))
        if ref_id is None:
            return []
        snappers: dict[str, SnapshotFn] = {
            "faktura": snap_sales_document,
            "tilbud": snap_quote,
            "purring": snap_reminder,
            "lonnsslipp": _snap_payslip_line,
        }
        fn = snappers.get(kind)
        if fn is None:
            return []
        try:
            return [await fn(db, company, path, ref_id)]
        except Exception as exc:
            if not (isinstance(exc, SnapshotTargetMissingError) or is_handled_error(exc)):
                raise
            return [{"body_kind": kind, "pk": ref_id, "missing": True}]

    if normalized.endswith("/utsendelse/delingslenker"):
        kind = str(parsed.get("document_kind") or "").strip().lower()
        if kind == "faktura":
            doc_id = coerce_body_positive_int(parsed.get("sales_document_id"))
            target_fn = snap_sales_document
        elif kind == "tilbud":
            doc_id = coerce_body_positive_int(parsed.get("quote_id"))
            target_fn = snap_quote
        else:
            return []
        if doc_id is None:
            return []
        try:
            return [await target_fn(db, company, path, doc_id)]
        except Exception as exc:
            if not (isinstance(exc, SnapshotTargetMissingError) or is_handled_error(exc)):
                raise
            return [{"body_kind": kind, "pk": doc_id, "missing": True}]

    if normalized.endswith(("/mva/termin/send", "/mva/termin/kontroll")):
        return await _mva_body_snapshot(db, company, parsed, is_handled_error=is_handled_error)
    if normalized.endswith("/amelding/send"):
        return await _amelding_body_snapshot(db, company, parsed, is_handled_error=is_handled_error)
    if normalized.endswith(("/aarsregnskap/send", "/aarsregnskap/klargjor")):
        return await _aarsregnskap_body_snapshot(
            db, company, parsed, is_handled_error=is_handled_error
        )
    if normalized.endswith("/skattemelding/kontroll"):
        return await _skattemelding_body_snapshot(
            db, company, parsed, is_handled_error=is_handled_error
        )
    if normalized.endswith("/aksjonaer/send"):
        return await _aksjonaer_body_snapshot(
            db, company, parsed, is_handled_error=is_handled_error
        )
    if normalized.endswith("/lonn/skattekort/hent"):
        return await snap_skattekort_fetch(
            db,
            company,
            parsed,
            coerce_int=coerce_body_int,
            coerce_positive_int=coerce_body_positive_int,
        )
    if normalized.endswith("/bankkobling/valuta/valider"):
        return await snap_fx_payment_validate(
            db, company, parsed, coerce_positive_int=coerce_body_positive_int
        )
    if normalized.endswith("/bankkobling/samtykke"):
        return await snap_open_banking_consent_init(
            db,
            company,
            parsed,
            coerce_int=coerce_body_int,
            coerce_positive_int=coerce_body_positive_int,
        )
    return []
