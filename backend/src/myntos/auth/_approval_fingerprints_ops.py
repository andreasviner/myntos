"""TOCTOU snapshotters for operational batch/body ``key_post`` routes & async validation jobs.

Split out of :mod:`myntos.auth._approval_fingerprints_body` so every auth module
stays concise and below the file-size cap. Dispatches operational bank, timer,
commerce, asset, inbox, autopost, OCR, cashflow import, supplier create, period
lock, MVA, and year-end routes through :func:`compute_ops_snapshots`.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, TypedDict
from urllib.parse import parse_qs

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth._approval_fingerprints_ops_booking import snap_booking_and_ledger_body
from myntos.auth._approval_fingerprints_ops_ledger import (
    snap_anlegg_avskrivning,
    snap_anlegg_avskrivning_reversering,
    snap_anlegg_monthly,
    snap_autopost_kjor,
    snap_bank_statement_import,
    snap_bankkobling_synkroniser_alle,
    snap_mottak_koble_bilag,
    snap_mva_elsewhere,
    snap_mva_etterfakturer,
    snap_splitt_bilag,
)
from myntos.auth._approval_fingerprints_ops_payroll import (
    opt_str as _str,
)
from myntos.auth._approval_fingerprints_ops_payroll import (
    snap_feriepenger_adjustment,
    snap_lager_varetelling,
    snap_timesheet_payroll_transfer,
)
from myntos.auth._approval_fingerprints_ops_settlement import (
    snap_bank_flere_fakturaer,
    snap_mottak_epost_extra_mails,
    snap_outbound_fetch_send,
    snap_supplier_avregn_body,
)
from myntos.auth._approval_fingerprints_ops_year import (
    _extract_uploaded_file_bytes,
    snap_arsavslutning_close,
    snap_arsavslutning_opplosning,
    snap_arsavslutning_reopen,
    snap_fx_revaluation,
    snap_inngaende_balanse_post,
    snap_inngaende_balanse_reversering,
    snap_landbruk_post,
    snap_landbruk_reversering,
    snap_lonn_nav_refusjon_create,
    snap_mva_altinn_sync,
    snap_mva_importer_xml,
    snap_mva_tilbakegaaende,
    snap_periodisering_create,
    snap_skatteoppgjor,
)
from myntos.domain.bank import rules as bank_rules
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.models import BankRule, BankStatementLine
from myntos.domain.bank.payment_models import OcrImportFile
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.ledger import landbruk
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    DimensionType,
    DimensionValue,
    FinancialYear,
    Party,
)
from myntos.domain.ledger.period_lock_models import PeriodLock
from myntos.domain.mottak.autopost_models import AutopostSettings
from myntos.domain.timer.models import TimeEntry, TimesheetPeriod
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingValidationJob

SnapshotFn = Callable[[AsyncSession, Company, str, int], Awaitable[dict[str, Any]]]
CoerceIntFn = Callable[[Any], int | None]
CoerceBoolFn = Callable[[Any], bool | None]
JsonSafeFn = Callable[[Any], Any]


class SnapshotTargetMissingError(LookupError):
    """Raised when a company-scoped target row does not exist during fingerprinting."""


_BOKFOR_REGEL_LINE_RE = re.compile(r"/bank/linjer/([^/]+)/bokfor-regel$")


def _pick(obj: Any, *fields: str) -> dict[str, Any]:
    return {field: getattr(obj, field) for field in fields}


class _KwCpiIh(TypedDict):
    coerce_positive_int: CoerceIntFn
    is_handled_error: Callable[[Exception], bool]


class _KwCiCbJsIh(TypedDict):
    coerce_int: CoerceIntFn
    coerce_bool: CoerceBoolFn
    json_safe: JsonSafeFn
    is_handled_error: Callable[[Exception], bool]


def _rule_dict(rule: BankRule) -> dict[str, Any]:
    return {
        "kind": "bank_rule",
        **_pick(
            rule,
            "id",
            "name",
            "priority",
            "direction",
            "match_text",
            "match_counterparty",
            "type_code",
            "tax_code",
            "party_id",
            "description_template",
        ),
        "min_amount": _str(rule.min_amount),
        "max_amount": _str(rule.max_amount),
        "dimension_value_ids": [int(v) for v in (rule.dimension_value_ids or ())],
        "active": bool(rule.active),
    }


async def _snap_bokfor_regel_rule(
    db: AsyncSession,
    company: Company,
    path: str,
    parsed: dict[str, Any],
    cpi: CoerceIntFn,
    ih: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    match = _BOKFOR_REGEL_LINE_RE.search(path.rstrip("/"))
    line_pk = cpi(match.group(1)) if match is not None else None
    if line_pk is None:
        return []
    explicit_rule_pk = cpi(parsed.get("rule_id"))
    if explicit_rule_pk is not None:
        try:
            rule = await bank_rules.get_rule(db, company=company, rule_pk=explicit_rule_pk)
        except Exception as exc:
            if not ih(exc):
                raise
            return [{"kind": "bank_rule", "id": explicit_rule_pk, "missing": True}]
        return [_rule_dict(rule)]
    try:
        line = await bank_service.get_line(db, company=company, line_pk=line_pk)
    except Exception as exc:
        if not ih(exc):
            raise
        return [{"kind": "bank_rule_for_line", "line_id": line_pk, "missing": True}]
    facts = bank_service.facts(line)
    segs = landbruk.segments_for(company)
    active_rules = await bank_rules.list_rules(db, company=company, active_only=True)
    chosen = next(
        (
            r
            for r in active_rules
            if bank_rules.rule_matches(
                r, facts, enabled_segments=segs, organisation_form=company.organisation_form
            )
        ),
        None,
    )
    if chosen is None:
        return [{"kind": "bank_rule_for_line", "line_id": line_pk, "matched_rule": None}]
    return [{"kind": "bank_rule_for_line", "line_id": line_pk, "rule": _rule_dict(chosen)}]


async def _snap_bokfor_forslag(
    db: AsyncSession,
    company: Company,
    path: str,
    parsed: dict[str, Any],
    snap_bank_line: SnapshotFn,
    cpi: CoerceIntFn,
    ih: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    raw_items = parsed.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        return []
    snapshots: list[dict[str, Any]] = []
    for raw_item in raw_items:
        if not isinstance(raw_item, dict):
            continue
        line_pk, rule_pk = cpi(raw_item.get("line_id")), cpi(raw_item.get("rule_id"))
        if line_pk is not None:
            try:
                line_snap: dict[str, Any] = await snap_bank_line(db, company, path, line_pk)
            except Exception as exc:
                if not ih(exc):
                    raise
                line_snap = {"kind": "bank_statement_line", "id": line_pk, "missing": True}
        else:
            line_snap = {"kind": "bank_statement_line", "id": None}
        if rule_pk is not None:
            try:
                rule_snap: dict[str, Any] = _rule_dict(
                    await bank_rules.get_rule(db, company=company, rule_pk=rule_pk)
                )
            except Exception as exc:
                if not ih(exc):
                    raise
                rule_snap = {"kind": "bank_rule", "id": rule_pk, "missing": True}
        else:
            rule_snap = {"kind": "bank_rule", "id": None}
        snapshots.append({"kind": "bank_rule_proposal_item", "line": line_snap, "rule": rule_snap})
    return snapshots


async def _snap_godkjenn_flere_timelister(
    db: AsyncSession,
    company: Company,
    path: str,
    parsed: dict[str, Any],
    snap_timesheet_period: SnapshotFn,
    cpi: CoerceIntFn,
    ih: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    raw_ids = parsed.get("period_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        return []
    snapshots: list[dict[str, Any]] = []
    for raw_id in raw_ids:
        pid = cpi(raw_id)
        if pid is None:
            continue
        try:
            snapshots.append(await snap_timesheet_period(db, company, path, pid))
        except Exception as exc:
            if not ih(exc) and not isinstance(exc, LookupError):
                raise
            snapshots.append({"kind": "timesheet_period", "id": pid, "missing": True})
    return snapshots


async def _snap_koblinger_bokfor_alle(
    db: AsyncSession, company: Company, parsed: dict[str, Any], cpi: CoerceIntFn, js: JsonSafeFn
) -> list[dict[str, Any]]:
    conn_id = cpi(parsed.get("connection_id"))
    stmt = (
        select(CommerceEvent)
        .where(
            CommerceEvent.company_id == company.id,
            CommerceEvent.status == "pending",
            CommerceEvent.needs_review.is_(False),
        )
        .order_by(CommerceEvent.event_date.asc(), CommerceEvent.id.asc())
        .limit(100)
    )
    if conn_id is not None:
        stmt = stmt.where(CommerceEvent.connection_id == conn_id)
    events = list(await db.scalars(stmt))
    conn_ids = sorted({ev.connection_id for ev in events})
    connections: list[CommerceConnection] = (
        list(
            await db.scalars(
                select(CommerceConnection)
                .where(
                    CommerceConnection.company_id == company.id,
                    CommerceConnection.id.in_(conn_ids),
                )
                .order_by(CommerceConnection.id.asc())
            )
        )
        if conn_ids
        else []
    )
    return [
        {
            "kind": "koblinger_book_all_ready",
            "connection_id": conn_id,
            "connections": [
                {**_pick(c, "id", "provider", "status"), "config_json": js(c.config_json)}
                for c in connections
            ],
            "events": [
                {
                    **_pick(
                        ev,
                        "id",
                        "connection_id",
                        "external_event_id",
                        "event_kind",
                        "currency",
                        "status",
                    ),
                    "event_date": _str(ev.event_date),
                    "gross_sales": _str(ev.gross_sales),
                    "refunds": _str(ev.refunds),
                    "fees": _str(ev.fees),
                    "net_amount": _str(ev.net_amount),
                    "needs_review": bool(ev.needs_review),
                    "canonical_payload": js(ev.canonical_payload),
                }
                for ev in events
            ],
        }
    ]


async def snap_skattemelding_validation_job(
    db: AsyncSession,
    company: Company,
    raw_job_id: str,
    *,
    year: int | None = None,
    json_safe: JsonSafeFn,
) -> dict[str, Any]:
    """Snapshot a company-scoped :class:`SkattemeldingValidationJob` by non-numeric ``job_id``."""
    cleaned = raw_job_id.strip()
    stmt = select(SkattemeldingValidationJob).where(
        SkattemeldingValidationJob.company_id == company.id,
        SkattemeldingValidationJob.job_id == cleaned,
    )
    if year is not None:
        stmt = stmt.where(SkattemeldingValidationJob.year == year)
    job = await db.scalar(stmt)
    if job is None:
        return {"kind": "skattemelding_validation_job", "job_id": cleaned, "missing": True}
    return {
        "kind": "skattemelding_validation_job",
        **_pick(
            job,
            "id",
            "year",
            "job_id",
            "status",
            "melding_id",
            "partsnummer",
            "content_hash",
            "filing_id",
        ),
        "answers": json_safe(job.answers),
        "has_auditor": bool(job.has_auditor),
        "forhaandsfastsetting": bool(job.forhaandsfastsetting),
        "aarsresultat": _str(job.aarsresultat),
        "skattemessig_resultat": _str(job.skattemessig_resultat),
    }


async def snap_skattemelding_year(
    db: AsyncSession, company: Company, path: str, year: int
) -> dict[str, Any]:
    """Snapshot a company's skattemelding filing state for a path-addressed ``{year}``."""
    if "/skattemelding/" not in path:
        return {"kind": "year", "year": year}
    filings = list(
        await db.scalars(
            select(SkattemeldingFiling)
            .where(SkattemeldingFiling.company_id == company.id, SkattemeldingFiling.year == year)
            .order_by(SkattemeldingFiling.id.asc())
        )
    )
    return {
        "kind": "skattemelding_year",
        "year": year,
        "filings": [
            _pick(
                f,
                "id",
                "status",
                "content_hash",
                "validation_status",
                "altinn_instance_id",
                "outcome",
            )
            for f in filings
        ],
    }


async def snap_timesheet_period(
    db: AsyncSession, company: Company, _path: str, pk: int
) -> dict[str, Any]:
    """Snapshot a timesheet period AND every entry ``approve_timesheet_period`` will approve."""
    row = await db.scalar(
        select(TimesheetPeriod).where(
            TimesheetPeriod.id == pk, TimesheetPeriod.company_id == company.id
        )
    )
    if row is None:
        raise SnapshotTargetMissingError("finner ikke timelisteperioden")
    if row.employee_id is not None:
        entry_filter = TimeEntry.employee_id == row.employee_id
    elif row.user_id is not None:
        entry_filter = (TimeEntry.employee_id.is_(None)) & (TimeEntry.user_id == row.user_id)
    else:
        entry_filter = TimeEntry.timesheet_period_id == row.id
    window_clause = (
        entry_filter
        & (TimeEntry.worked_on >= row.period_start)
        & (TimeEntry.worked_on <= row.period_end)
        & TimeEntry.payroll_run_id.is_(None)
    )
    entries = list(
        await db.scalars(
            select(TimeEntry)
            .where(
                TimeEntry.company_id == company.id,
                or_(TimeEntry.timesheet_period_id == row.id, window_clause),
            )
            .order_by(TimeEntry.id)
        )
    )
    return {
        "kind": "timesheet_period",
        **_pick(row, "id", "employee_id", "user_id", "status", "payroll_run_id"),
        "period_start": _str(row.period_start),
        "period_end": _str(row.period_end),
        "entries": [
            {
                **_pick(
                    e,
                    "id",
                    "timesheet_period_id",
                    "project_id",
                    "duration_seconds",
                    "entry_kind",
                    "activity",
                    "description",
                    "payroll_run_id",
                ),
                "worked_on": _str(e.worked_on),
                "hours": _str(e.hours),
                "hourly_rate": _str(e.hourly_rate),
                "billable": bool(e.billable),
            }
            for e in entries
        ],
    }


async def _bank_account_gl_map(
    db: AsyncSession, company: Company, line_ids: list[int]
) -> dict[int, dict[str, Any]]:
    if not line_ids:
        return {}
    rows = (
        await db.execute(
            select(
                BankStatementLine.id,
                CompanyBankAccount.id,
                CompanyBankAccount.account,
                CompanyBankAccount.ledger_account_number,
            )
            .join(CompanyBankAccount, CompanyBankAccount.id == BankStatementLine.bank_account_id)
            .where(
                BankStatementLine.company_id == company.id,
                BankStatementLine.id.in_(line_ids),
            )
        )
    ).all()
    return {
        int(lid): {
            "bank_account_id": int(ba_id),
            "account": str(acct_no),
            "effective_ledger_account": gl_no or "1920",
        }
        for lid, ba_id, acct_no, gl_no in rows
    }


async def _snap_bank_smartforslag(
    db: AsyncSession,
    company: Company,
    path: str,
    parsed: dict[str, Any],
    snap_bank_line: SnapshotFn,
    cpi: CoerceIntFn,
    cb: CoerceBoolFn,
    ih: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    raw_ids = parsed.get("line_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        return []
    group_same_day = cb(parsed.get("group_same_day"))
    line_snaps: list[dict[str, Any]] = []
    for raw_id in raw_ids:
        line_pk = cpi(raw_id)
        if line_pk is None:
            continue
        try:
            line_snaps.append(await snap_bank_line(db, company, path, line_pk))
        except Exception as exc:
            if not ih(exc) and not isinstance(exc, LookupError):
                raise
            line_snaps.append({"kind": "bank_statement_line", "id": line_pk, "missing": True})
    if not line_snaps:
        return []
    return [
        {
            "kind": "bank_smart_lines",
            "group_same_day": True if group_same_day is None else group_same_day,
            "lines": line_snaps,
        }
    ]


async def _snap_bank_overforing_pairs(
    db: AsyncSession,
    company: Company,
    path: str,
    pairs: list[tuple[int | None, int | None]],
    snap_bank_line: SnapshotFn,
    ih: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    valid_ids = [pk for pair in pairs for pk in pair if pk is not None]
    if not valid_ids:
        return []
    gl_by_line = await _bank_account_gl_map(db, company, valid_ids)
    snaps: list[dict[str, Any]] = []
    for from_pk, to_pk in pairs:
        if from_pk is None and to_pk is None:
            continue
        entry: dict[str, Any] = {"kind": "bank_internal_transfer"}
        for key, line_pk in (("from_line", from_pk), ("to_line", to_pk)):
            if line_pk is None:
                entry[key] = None
                continue
            try:
                snap = await snap_bank_line(db, company, path, line_pk)
            except Exception as exc:
                if not ih(exc) and not isinstance(exc, LookupError):
                    raise
                snap = {"kind": "bank_statement_line", "id": line_pk, "missing": True}
            snap["bank_account"] = gl_by_line.get(line_pk)
            entry[key] = snap
        snaps.append(entry)
    return snaps


def company_document_branding_snap(company: Company) -> dict[str, Any]:
    """Snapshot company logo, visual styles, and sender contact rendered on outgoing docs."""
    return {
        "name": company.name,
        "email": company.email,
        "logo_storage_key": company.logo_storage_key,
        "logo_layout": company.logo_layout,
        "email_logo_layout": company.email_logo_layout,
        "invoice_pdf_style": company.invoice_pdf_style,
        "invoice_email_style": company.invoice_email_style,
    }


def company_vat_snap(company: Company) -> dict[str, Any]:
    """Snapshot company MVA registration window evaluated at posting or issuing time."""
    return {
        "vat_registered": bool(company.vat_registered),
        "vat_registered_from": _str(company.vat_registered_from),
        "vat_registered_until": _str(company.vat_registered_until),
    }


async def resolved_bank_account_snap(
    db: AsyncSession, company: Company, bank_account_id: int | None
) -> dict[str, Any] | None:
    """Snapshot the live receiving bank account (and OCR/KID config) for invoice issuing."""
    row: CompanyBankAccount | None = None
    if bank_account_id is not None:
        row = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.company_id == company.id,
                CompanyBankAccount.id == bank_account_id,
            )
        )
    if row is None:
        row = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.company_id == company.id,
                CompanyBankAccount.is_primary.is_(True),
            )
        )
    if row is None:
        return None
    return {
        "id": row.id,
        "account": row.account,
        "iban": row.iban,
        "bic": row.bic,
        "ocr_enabled": bool(row.ocr_enabled),
        "ocr_kid_format": row.ocr_kid_format,
        "ocr_kid_length": row.ocr_kid_length,
        "ocr_kid_modulus": row.ocr_kid_modulus,
    }


async def _snap_cashflow_import(
    db: AsyncSession,
    company: Company,
    path: str,
    parsed: dict[str, Any],
    query: str | None,
    files: Sequence[Any] | None,
    coerce_bool: CoerceBoolFn,
) -> list[dict[str, Any]]:
    is_rows = path.endswith("/cashflow/import/rader")
    if is_rows and not parsed:
        return []
    if is_rows:
        raw_cmp, file_sha = parsed.get("create_missing_parties"), None
    else:
        raw_cmp = parse_qs(query or "", keep_blank_values=True).get(
            "create_missing_parties", [None]
        )[-1]
        raw_file = _extract_uploaded_file_bytes(files, field_name="file")
        file_sha = hashlib.sha256(raw_file).hexdigest() if raw_file is not None else None
    parties = (
        await db.execute(
            select(Party.id, Party.party_type, Party.name, Party.orgnr)
            .where(Party.company_id == company.id)
            .order_by(Party.id.asc())
        )
    ).all()
    accounts = (
        await db.execute(
            select(
                Account.account_number,
                Account.account_type,
                Account.is_active,
                Account.is_bank_account,
            )
            .where(Account.company_id == company.id)
            .order_by(Account.account_number.asc())
        )
    ).all()
    return [
        {
            "kind": "cashflow_import_rows" if is_rows else "cashflow_import_file",
            "file_sha256": file_sha,
            "create_missing_parties": True if raw_cmp is None else bool(coerce_bool(raw_cmp)),
            "company_vat": company_vat_snap(company),
            "segments": sorted(landbruk.segments_for(company)),
            "parties": [(int(i), t.value, str(n), o) for i, t, n, o in parties],
            "accounts": [(str(n), t.value, bool(a), bool(b)) for n, t, a, b in accounts],
        }
    ]


async def _snap_supplier_create_party(
    db: AsyncSession, company: Company, path: str, parsed: dict[str, Any], cpi: CoerceIntFn
) -> list[dict[str, Any]]:
    party_pk = cpi(parsed.get("party_id"))
    if party_pk is None:
        return []
    party = await db.scalar(
        select(Party).where(Party.id == party_pk, Party.company_id == company.id)
    )
    party_snap: dict[str, Any] = (
        {
            "kind": "party",
            "id": party.id,
            "party_type": party.party_type.value,
            "party_id": party.party_id,
            "name": party.name,
            "orgnr": party.orgnr,
            "balance_account_id": party.balance_account_id,
        }
        if party is not None
        else {"kind": "party", "id": party_pk, "missing": True}
    )
    if path.endswith("/leverandorfaktura/forskudd"):
        code = str(parsed.get("payment_account_code") or "1920").strip() or "1920"
        acct = await db.scalar(
            select(Account).where(Account.company_id == company.id, Account.account_number == code)
        )
        acct_snap = (
            (
                acct.account_number,
                acct.description,
                bool(acct.is_active),
                bool(acct.is_bank_account),
            )
            if acct is not None
            else {"account_number": code, "missing": True}
        )
        return [
            {
                "kind": "supplier_prepayment_create",
                "party": party_snap,
                "payment_account": acct_snap,
            }
        ]
    return [
        {
            "kind": "supplier_invoice_create",
            "party": party_snap,
            "company_vat": company_vat_snap(company),
        }
    ]


async def _snap_autopost_rule_create(
    db: AsyncSession, company: Company, parsed: dict[str, Any], cpi: CoerceIntFn
) -> list[dict[str, Any]]:
    if not parsed:
        return []
    acct_no = str(parsed.get("account_number") or "").strip()
    acct_snap: Any = None
    if acct_no:
        acct = await db.scalar(
            select(Account).where(
                Account.company_id == company.id, Account.account_number == acct_no
            )
        )
        acct_snap = (
            (
                acct.id,
                acct.account_number,
                acct.description,
                acct.account_type.value,
                bool(acct.is_active),
            )
            if acct is not None
            else {"account_number": acct_no, "missing": True}
        )
    dim_id, dim_snap = cpi(parsed.get("dimension_value_id")), None
    if dim_id is not None:
        dim = await db.scalar(
            select(DimensionValue)
            .join(DimensionType, DimensionType.id == DimensionValue.dimension_type_id)
            .where(DimensionValue.id == dim_id, DimensionType.company_id == company.id)
        )
        dim_snap = (
            (dim.id, dim.dimension_type_id, dim.value, dim.description, bool(dim.is_active))
            if dim is not None
            else {"id": dim_id, "missing": True}
        )
    cfg = await db.scalar(select(AutopostSettings).where(AutopostSettings.company_id == company.id))
    cfg_snap = (
        (bool(cfg.enabled), _str(cfg.max_auto_amount_nok), bool(cfg.require_supplier_rule))
        if cfg is not None
        else None
    )
    return [
        {
            "kind": "autopost_rule_create",
            "account": acct_snap,
            "dimension_value": dim_snap,
            "settings": cfg_snap,
        }
    ]


async def _snap_ocr_import(
    db: AsyncSession, company: Company, files: Sequence[Any] | None
) -> list[dict[str, Any]]:
    raw = _extract_uploaded_file_bytes(files, field_name="file")
    sha = hashlib.sha256(raw).hexdigest() if raw is not None else None
    existing_snap: Any = None
    if sha is not None:
        row = await db.scalar(
            select(OcrImportFile).where(
                OcrImportFile.company_id == company.id, OcrImportFile.sha256 == sha
            )
        )
        if row is not None:
            existing_snap = (row.id, row.status, row.settled_count)
    return [{"kind": "ocr_import", "file_sha256": sha, "existing": existing_snap}]


async def _snap_periodelas_action(
    db: AsyncSession, company: Company, path: str, parsed: dict[str, Any], ci: CoerceIntFn
) -> list[dict[str, Any]]:
    year = ci(parsed.get("aar"))
    is_up_to = path.endswith("/periodelas/laas-til")
    month = ci(parsed.get("til_og_med_maaned" if is_up_to else "maaned"))
    if year is None or month is None:
        return []
    fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id, FinancialYear.year == year
        )
    )
    stmt = (
        select(PeriodLock)
        .where(PeriodLock.company_id == company.id, PeriodLock.year == year)
        .order_by(PeriodLock.month.asc(), PeriodLock.id.asc())
    )
    stmt = (
        stmt.where(PeriodLock.month <= month) if is_up_to else stmt.where(PeriodLock.month == month)
    )
    locks = [(r.month, _str(r.locked_at), _str(r.unlocked_at)) for r in await db.scalars(stmt)]
    return [
        {
            "kind": "periodelas_action",
            "action": path.rsplit("/", 1)[-1],
            "year": year,
            "month": month,
            "financial_year_closed_at": _str(fy.closed_at) if fy is not None else None,
            "locks": locks,
        }
    ]


async def compute_ops_snapshots(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    query: str | None = None,
    form: str | None = None,
    files: Sequence[Any] | None = None,
    snap_sales_document: SnapshotFn,
    snap_supplier_invoice: SnapshotFn,
    snap_bank_line: SnapshotFn,
    snap_timesheet_period: SnapshotFn,
    snap_voucher: SnapshotFn,
    snap_incoming_mail: SnapshotFn,
    coerce_int: CoerceIntFn,
    coerce_positive_int: CoerceIntFn,
    coerce_bool: CoerceBoolFn,
    json_safe: JsonSafeFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot mutable DB targets for operational batch/body ``key_post`` routes."""
    p, ci, cpi, cb, js, ih = (
        normalized_path,
        coerce_int,
        coerce_positive_int,
        coerce_bool,
        json_safe,
        is_handled_error,
    )
    s_doc, s_sup, s_line = snap_sales_document, snap_supplier_invoice, snap_bank_line
    s_ts, s_v, s_mail = snap_timesheet_period, snap_voucher, snap_incoming_mail
    k_pi: _KwCpiIh = {"coerce_positive_int": cpi, "is_handled_error": ih}
    k_all: _KwCiCbJsIh = {
        "coerce_int": ci,
        "coerce_bool": cb,
        "json_safe": js,
        "is_handled_error": ih,
    }
    if p.endswith("/flere-fakturaer") and "/bank/linjer/" in p:
        return await snap_bank_flere_fakturaer(
            db, company, p, parsed, snap_sales_document=s_doc, snap_supplier_invoice=s_sup, **k_pi
        )
    if p.endswith("/avregn") and (
        "/leverandorfakturaer/" in p or "/leverandorfaktura/forskudd/" in p
    ):
        return await snap_supplier_avregn_body(
            db, company, p, parsed, snap_supplier_invoice=s_sup, **k_pi
        )
    if p.endswith("/bokfor") and ("/mottak/epost/" in p or "/peppol/innkommende/" in p):
        extra = await snap_mottak_epost_extra_mails(
            db, company, p, parsed, snap_incoming_mail=s_mail, **k_pi
        )
        return extra + await snap_booking_and_ledger_body(
            db, company, p, parsed, form=form, coerce_positive_int=cpi, **k_all
        )
    if _BOKFOR_REGEL_LINE_RE.search(p):
        return await _snap_bokfor_regel_rule(db, company, p, parsed, cpi, ih)
    if p.endswith("/bank/regler/bokfor-forslag"):
        return await _snap_bokfor_forslag(db, company, p, parsed, s_line, cpi, ih)
    if p.endswith("/timer/timelister/perioder/godkjenn-flere"):
        return await _snap_godkjenn_flere_timelister(db, company, p, parsed, s_ts, cpi, ih)
    if p.endswith("/koblinger/hendelser/bokfor-alle"):
        return await _snap_koblinger_bokfor_alle(db, company, parsed, cpi, js)
    if p.endswith("/anlegg/avskrivning"):
        return await snap_anlegg_avskrivning(
            db, company, parsed, coerce_int=ci, json_safe=js, is_handled_error=ih
        )
    if p.endswith("/anlegg/avskrivning/reversering"):
        return await snap_anlegg_avskrivning_reversering(
            db, company, p, parsed, snap_voucher=s_v, coerce_int=ci, is_handled_error=ih
        )
    if p.endswith("/anlegg/regnskapsmessig/for"):
        return await snap_anlegg_monthly(db, company, parsed, coerce_int=ci, **k_pi)
    if p.endswith("/mottak/koble-bilag"):
        return await snap_mottak_koble_bilag(
            db, company, p, parsed, snap_voucher=s_v, snap_incoming_mail=s_mail, **k_pi
        )
    if p.endswith("/autopost/kjor"):
        return await snap_autopost_kjor(db, company, parsed, coerce_positive_int=cpi)
    if p.endswith("/autopost/regler"):
        return await _snap_autopost_rule_create(db, company, parsed, cpi)
    if p.endswith("/bank/smartforslag/bokfor"):
        return await _snap_bank_smartforslag(db, company, p, parsed, s_line, cpi, cb, ih)
    if p.endswith("/bank/overforinger"):
        pairs = [(cpi(parsed.get("from_line_id")), cpi(parsed.get("to_line_id")))]
        return await _snap_bank_overforing_pairs(db, company, p, pairs, s_line, ih)
    if p.endswith("/bank/overforinger/masse"):
        raw_pairs = parsed.get("pairs")
        if not isinstance(raw_pairs, list) or not raw_pairs:
            return []
        pair_ids = [
            (cpi(i.get("from_line_id")), cpi(i.get("to_line_id")))
            for i in raw_pairs
            if isinstance(i, dict)
        ]
        return await _snap_bank_overforing_pairs(db, company, p, pair_ids, s_line, ih)
    if p.endswith("/mva/registrering/etterfakturer"):
        return await snap_mva_etterfakturer(
            db, company, p, parsed, snap_sales_document=s_doc, **k_pi
        )
    if p.endswith("/betalinger/splitt-bilag"):
        return await snap_splitt_bilag(
            db, company, p, parsed, snap_voucher=s_v, snap_bank_line=s_line, **k_pi
        )
    if p.endswith("/betalinger/ocr/importer"):
        return await _snap_ocr_import(db, company, files)
    if p.endswith(("/cashflow/import", "/cashflow/import/rader")):
        return await _snap_cashflow_import(db, company, p, parsed, query, files, cb)
    if p.endswith(("/leverandorfakturaer", "/leverandorfaktura/forskudd")):
        return await _snap_supplier_create_party(db, company, p, parsed, cpi)
    if p.endswith(("/periodelas/laas", "/periodelas/laas-til", "/periodelas/laas-opp")):
        return await _snap_periodelas_action(db, company, p, parsed, ci)
    if p.endswith(("/bank/kontoutskrifter", "/bank/kontoutskrifter/csv", "/bank/pdf")):
        raw_bank = _extract_uploaded_file_bytes(files, field_name="file")
        bank_sha = hashlib.sha256(raw_bank).hexdigest() if raw_bank else None
        return await snap_bank_statement_import(
            db, company, p, form, file_sha256=bank_sha, coerce_positive_int=cpi
        )
    if p.endswith("/betalinger/bankkobling/synkroniser-alle"):
        return await snap_bankkobling_synkroniser_alle(db, company)
    if p.endswith("/overfor-lonn") and "/timer/timelister/perioder/" in p:
        return await snap_timesheet_payroll_transfer(
            db, company, p, parsed, coerce_positive_int=cpi, **k_all
        )
    if p.endswith(("/mva/termin/annet-program", "/mva/aar/annet-program")):
        return await snap_mva_elsewhere(
            db, company, p, parsed, coerce_int=ci, coerce_bool=cb, is_handled_error=ih
        )
    if p.endswith("/lager/varetelling"):
        return await snap_lager_varetelling(db, company, parsed, coerce_positive_int=cpi)
    if p.endswith("/lonn/feriepenger-justering"):
        return await snap_feriepenger_adjustment(db, company, parsed, coerce_int=ci, **k_pi)
    if p.endswith("/mva/hent-fra-altinn"):
        return await snap_mva_altinn_sync(
            db, company, parsed, coerce_int=ci, coerce_bool=cb, is_handled_error=ih
        )
    if p.endswith("/mva/importer-xml"):
        return await snap_mva_importer_xml(
            db, company, query, files, coerce_bool=cb, is_handled_error=ih
        )
    if p.endswith("/arsavslutning"):
        return await snap_arsavslutning_close(db, company, parsed, **k_all)
    if p.endswith("/arsavslutning/gjenapning"):
        return await snap_arsavslutning_reopen(db, company, parsed, coerce_int=ci)
    if p.endswith("/leverandorfaktura/valutavurdering"):
        return await snap_fx_revaluation(db, company, parsed, json_safe=js, is_handled_error=ih)
    if p.endswith("/avstemming/skatteoppgjor"):
        return await snap_skatteoppgjor(db, company, parsed, **k_all)
    if p.endswith("/inngaende-balanse/reversering"):
        return await snap_inngaende_balanse_reversering(
            db, company, json_safe=js, is_handled_error=ih
        )
    if p.endswith(("/landbruk/telling/reversering", "/landbruk/uttak/reversering")):
        return await snap_landbruk_reversering(
            db, company, p, parsed, coerce_int=ci, json_safe=js, is_handled_error=ih
        )
    if p.endswith(("/landbruk/telling", "/landbruk/uttak")):
        return await snap_landbruk_post(db, company, p, parsed, **k_all)
    if p.endswith(("/inngaende-balanse", "/inngaende-balanse/csv")):
        return await snap_inngaende_balanse_post(
            db, company, p, parsed, files, coerce_bool=cb, json_safe=js, is_handled_error=ih
        )
    if p.endswith(("/arsavslutning/opplosning", "/arsavslutning/opplosning/angre")):
        return await snap_arsavslutning_opplosning(db, company, p)
    if p.endswith("/periodisering"):
        return await snap_periodisering_create(
            db, company, p, parsed, snap_voucher=s_v, coerce_bool=cb, **k_pi
        )
    if p.endswith("/lonn/nav-refusjon"):
        return await snap_lonn_nav_refusjon_create(db, company, parsed, coerce_positive_int=cpi)
    if p.endswith("/mva/registrering/tilbakegaaende"):
        return await snap_mva_tilbakegaaende(db, company, p, parsed, snap_voucher=s_v, **k_pi)
    raw_up = (
        _extract_uploaded_file_bytes(files, field_name="file")
        if p.endswith("/amelding/import-a07/fil")
        else None
    )
    up_sha = hashlib.sha256(raw_up).hexdigest() if raw_up is not None else None
    outbound = await snap_outbound_fetch_send(
        db, company, p, parsed, query=query, file_sha256=up_sha, coerce_int=ci, coerce_bool=cb
    )
    if outbound:
        return outbound
    return await snap_booking_and_ledger_body(
        db, company, p, parsed, form=form, coerce_positive_int=cpi, **k_all
    )
