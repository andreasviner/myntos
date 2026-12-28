"""TOCTOU snapshotters for operational batch/body ``key_post`` routes & async validation jobs.

Split out of :mod:`myntos.auth._approval_fingerprints_body` so every auth module
stays concise and below the file-size cap. Covers:

- ``POST .../bank/linjer/{line_id}/bokfor-regel`` (snapshots the exact explicit
  or highest-priority matching :class:`BankRule` so rule mutations or higher-
  priority insertions between hold and approval trigger ``approval_target_changed``)
- ``POST .../bank/regler/bokfor-forslag`` (snapshots every ``(line_id, rule_id)``)
- ``POST .../timer/timelister/perioder/godkjenn-flere`` (snapshots every period
  and all of its ``TimeEntry`` rows)
- ``POST .../koblinger/hendelser/bokfor-alle`` (snapshots the exact batch of
  ready ``pending`` events + connector accounting configuration, even with an
  empty request body)
- ``POST .../anlegg/avskrivning`` (snapshots the computed tax depreciation plan
  and company fixed assets)
- ``POST .../anlegg/regnskapsmessig/for`` (snapshots the computed monthly
  straight-line depreciation preview for the target month / ``asset_ids``)
- ``POST .../mottak/koble-bilag`` (snapshots target voucher and inbox documents)
- ``POST .../skattemelding/{year}/validering-jobb/{job_id}/oppdater``
  (:func:`snap_skattemelding_validation_job` for non-numeric ``job_id``)
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today
from myntos.domain.anlegg import avskrivning as anlegg_avskrivning
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg import regnskapsmessig as anlegg_regnskapsmessig
from myntos.domain.bank import rules as bank_rules
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.models import BankRule
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.ledger import landbruk
from myntos.domain.ledger.models import Company
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingValidationJob

SnapshotFn = Callable[[AsyncSession, Company, str, int], Awaitable[dict[str, Any]]]
CoerceIntFn = Callable[[Any], int | None]
JsonSafeFn = Callable[[Any], Any]

_BOKFOR_REGEL_LINE_RE = re.compile(r"/bank/linjer/([^/]+)/bokfor-regel$")


def _str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


def _rule_dict(rule: BankRule) -> dict[str, Any]:
    return {
        "kind": "bank_rule",
        "id": rule.id,
        "name": rule.name,
        "priority": rule.priority,
        "direction": rule.direction,
        "match_text": rule.match_text,
        "match_counterparty": rule.match_counterparty,
        "min_amount": _str(rule.min_amount),
        "max_amount": _str(rule.max_amount),
        "type_code": rule.type_code,
        "tax_code": rule.tax_code,
        "party_id": rule.party_id,
        "dimension_value_ids": [int(v) for v in (rule.dimension_value_ids or ())],
        "description_template": rule.description_template,
        "active": bool(rule.active),
    }


async def _snap_bokfor_regel_rule(
    db: AsyncSession,
    company: Company,
    path: str,
    parsed: dict[str, Any],
    *,
    coerce_positive_int: CoerceIntFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    match = _BOKFOR_REGEL_LINE_RE.search(path.rstrip("/"))
    if match is None:
        return []
    line_pk = coerce_positive_int(match.group(1))
    if line_pk is None:
        return []

    explicit_rule_pk = coerce_positive_int(parsed.get("rule_id"))
    if explicit_rule_pk is not None:
        try:
            rule = await bank_rules.get_rule(db, company=company, rule_pk=explicit_rule_pk)
        except Exception as exc:
            if not is_handled_error(exc):
                raise
            return [{"kind": "bank_rule", "id": explicit_rule_pk, "missing": True}]
        return [_rule_dict(rule)]

    # Omitted rule_id -> select the exact highest-priority active matching rule.
    try:
        line = await bank_service.get_line(db, company=company, line_pk=line_pk)
    except Exception as exc:
        if not is_handled_error(exc):
            raise
        return [{"kind": "bank_rule_for_line", "line_id": line_pk, "missing": True}]

    facts = bank_service.facts(line)
    enabled_segments = landbruk.segments_for(company)
    active_rules = await bank_rules.list_rules(db, company=company, active_only=True)
    chosen = next(
        (
            candidate
            for candidate in active_rules
            if bank_rules.rule_matches(
                candidate,
                facts,
                enabled_segments=enabled_segments,
                organisation_form=company.organisation_form,
            )
        ),
        None,
    )
    if chosen is None:
        return [{"kind": "bank_rule_for_line", "line_id": line_pk, "matched_rule": None}]
    return [
        {
            "kind": "bank_rule_for_line",
            "line_id": line_pk,
            "rule": _rule_dict(chosen),
        }
    ]


async def _snap_bokfor_forslag(
    db: AsyncSession,
    company: Company,
    path: str,
    parsed: dict[str, Any],
    *,
    snap_bank_line: SnapshotFn,
    coerce_positive_int: CoerceIntFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    raw_items = parsed.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        return []
    snapshots: list[dict[str, Any]] = []
    for raw_item in raw_items:
        if not isinstance(raw_item, dict):
            continue
        line_pk = coerce_positive_int(raw_item.get("line_id"))
        rule_pk = coerce_positive_int(raw_item.get("rule_id"))
        if line_pk is not None:
            try:
                line_snap: dict[str, Any] = await snap_bank_line(db, company, path, line_pk)
            except Exception as exc:
                if not is_handled_error(exc):
                    raise
                line_snap = {"kind": "bank_statement_line", "id": line_pk, "missing": True}
        else:
            line_snap = {"kind": "bank_statement_line", "id": None}
        if rule_pk is not None:
            try:
                rule = await bank_rules.get_rule(db, company=company, rule_pk=rule_pk)
                rule_snap: dict[str, Any] = _rule_dict(rule)
            except Exception as exc:
                if not is_handled_error(exc):
                    raise
                rule_snap = {"kind": "bank_rule", "id": rule_pk, "missing": True}
        else:
            rule_snap = {"kind": "bank_rule", "id": None}
        snapshots.append(
            {
                "kind": "bank_rule_proposal_item",
                "line": line_snap,
                "rule": rule_snap,
            }
        )
    return snapshots


async def _snap_godkjenn_flere_timelister(
    db: AsyncSession,
    company: Company,
    path: str,
    parsed: dict[str, Any],
    *,
    snap_timesheet_period: SnapshotFn,
    coerce_positive_int: CoerceIntFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    raw_ids = parsed.get("period_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        return []
    snapshots: list[dict[str, Any]] = []
    for raw_id in raw_ids:
        pid = coerce_positive_int(raw_id)
        if pid is None:
            continue
        try:
            snapshots.append(await snap_timesheet_period(db, company, path, pid))
        except Exception as exc:
            if not is_handled_error(exc) and not isinstance(exc, LookupError):
                raise
            snapshots.append({"kind": "timesheet_period", "id": pid, "missing": True})
    return snapshots


async def _snap_koblinger_bokfor_alle(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    coerce_positive_int: CoerceIntFn,
    json_safe: JsonSafeFn,
) -> list[dict[str, Any]]:
    conn_id = coerce_positive_int(parsed.get("connection_id"))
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
    connections: list[CommerceConnection] = []
    if conn_ids:
        connections = list(
            await db.scalars(
                select(CommerceConnection)
                .where(
                    CommerceConnection.company_id == company.id,
                    CommerceConnection.id.in_(conn_ids),
                )
                .order_by(CommerceConnection.id.asc())
            )
        )
    return [
        {
            "kind": "koblinger_book_all_ready",
            "connection_id": conn_id,
            "connections": [
                {
                    "id": c.id,
                    "provider": c.provider,
                    "status": c.status,
                    "config_json": json_safe(c.config_json),
                }
                for c in connections
            ],
            "events": [
                {
                    "id": ev.id,
                    "connection_id": ev.connection_id,
                    "external_event_id": ev.external_event_id,
                    "event_kind": ev.event_kind,
                    "event_date": _str(ev.event_date),
                    "currency": ev.currency,
                    "gross_sales": _str(ev.gross_sales),
                    "refunds": _str(ev.refunds),
                    "fees": _str(ev.fees),
                    "net_amount": _str(ev.net_amount),
                    "status": ev.status,
                    "needs_review": bool(ev.needs_review),
                    "canonical_payload": json_safe(ev.canonical_payload),
                }
                for ev in events
            ],
        }
    ]


async def _snap_anlegg_avskrivning(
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


async def _snap_anlegg_monthly(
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


async def _snap_mottak_koble_bilag(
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
        "id": job.id,
        "year": job.year,
        "job_id": job.job_id,
        "status": job.status,
        "melding_id": job.melding_id,
        "partsnummer": job.partsnummer,
        "content_hash": job.content_hash,
        "answers": json_safe(job.answers),
        "has_auditor": bool(job.has_auditor),
        "forhaandsfastsetting": bool(job.forhaandsfastsetting),
        "aarsresultat": _str(job.aarsresultat),
        "skattemessig_resultat": _str(job.skattemessig_resultat),
        "filing_id": job.filing_id,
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
            .where(
                SkattemeldingFiling.company_id == company.id,
                SkattemeldingFiling.year == year,
            )
            .order_by(SkattemeldingFiling.id.asc())
        )
    )
    return {
        "kind": "skattemelding_year",
        "year": year,
        "filings": [
            {
                "id": f.id,
                "status": f.status,
                "content_hash": f.content_hash,
                "validation_status": f.validation_status,
                "altinn_instance_id": f.altinn_instance_id,
                "outcome": f.outcome,
            }
            for f in filings
        ],
    }


async def compute_ops_snapshots(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    snap_bank_line: SnapshotFn,
    snap_timesheet_period: SnapshotFn,
    snap_voucher: SnapshotFn,
    snap_incoming_mail: SnapshotFn,
    coerce_int: CoerceIntFn,
    coerce_positive_int: CoerceIntFn,
    json_safe: JsonSafeFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot mutable DB targets for operational batch/body ``key_post`` routes."""
    if _BOKFOR_REGEL_LINE_RE.search(normalized_path):
        return await _snap_bokfor_regel_rule(
            db,
            company,
            normalized_path,
            parsed,
            coerce_positive_int=coerce_positive_int,
            is_handled_error=is_handled_error,
        )

    if normalized_path.endswith("/bank/regler/bokfor-forslag"):
        return await _snap_bokfor_forslag(
            db,
            company,
            normalized_path,
            parsed,
            snap_bank_line=snap_bank_line,
            coerce_positive_int=coerce_positive_int,
            is_handled_error=is_handled_error,
        )

    if normalized_path.endswith("/timer/timelister/perioder/godkjenn-flere"):
        return await _snap_godkjenn_flere_timelister(
            db,
            company,
            normalized_path,
            parsed,
            snap_timesheet_period=snap_timesheet_period,
            coerce_positive_int=coerce_positive_int,
            is_handled_error=is_handled_error,
        )

    if normalized_path.endswith("/koblinger/hendelser/bokfor-alle"):
        return await _snap_koblinger_bokfor_alle(
            db,
            company,
            parsed,
            coerce_positive_int=coerce_positive_int,
            json_safe=json_safe,
        )

    if normalized_path.endswith("/anlegg/avskrivning"):
        return await _snap_anlegg_avskrivning(
            db,
            company,
            parsed,
            coerce_int=coerce_int,
            json_safe=json_safe,
            is_handled_error=is_handled_error,
        )

    if normalized_path.endswith("/anlegg/regnskapsmessig/for"):
        return await _snap_anlegg_monthly(
            db,
            company,
            parsed,
            coerce_int=coerce_int,
            coerce_positive_int=coerce_positive_int,
            is_handled_error=is_handled_error,
        )

    if normalized_path.endswith("/mottak/koble-bilag"):
        return await _snap_mottak_koble_bilag(
            db,
            company,
            normalized_path,
            parsed,
            snap_voucher=snap_voucher,
            snap_incoming_mail=snap_incoming_mail,
            coerce_positive_int=coerce_positive_int,
            is_handled_error=is_handled_error,
        )

    return []
