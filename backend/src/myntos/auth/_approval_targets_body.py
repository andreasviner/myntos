"""JSON-body and non-numeric target descriptions for approval cards on ``/godkjenning/``.

Split out of :mod:`myntos.auth._approval_targets_extra` so both modules stay
concise and well under the file-size cap while covering every body-addressed
send, filing, and operational batch ``key_post`` route.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.auth._approval_fingerprints_body import (
    coerce_body_bool,
    coerce_body_int,
    coerce_body_positive_int,
)
from myntos.auth._approval_fingerprints_ops_payroll import parse_body_date, parse_body_decimal
from myntos.auth._approval_targets_ops import describe_year_and_ops_body_targets
from myntos.core.clock import oslo_today
from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.anlegg import avskrivning as anlegg_avskrivning
from myntos.domain.bank import rules as bank_rules
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.payment_models import BankConnectedAccount, BankConsentStatus
from myntos.domain.faktura.mass import auto_purring
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.lager.models import Warehouse
from myntos.domain.ledger import landbruk
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import PayrollRun, PayrollRunStatus
from myntos.domain.lonn.service import feriepenger as lonn_feriepenger
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.peppol.models import IncomingStatus, PeppolIncomingDocument
from myntos.domain.timer.models import TimeEntry
from myntos.domain.timer.timelister._common import _summarize_entries
from myntos.domain.timer.timelister.payroll_transfer import _build_payroll_variable_lines
from myntos.domain.timer.timelister.periods import get_timesheet_period
from myntos.domain.timer.timelister.settings import get_employee_time_settings
from myntos.skattemelding.models import SkattemeldingValidationJob

Describe = Callable[[AsyncSession, Company, str, int], Awaitable[str]]
DescribeSimple = Callable[[AsyncSession, Company, int], Awaitable[str]]

_BOKFOR_REGEL_LINE_RE = re.compile(r"/bank/linjer/([^/]+)/bokfor-regel$")
_OVERFOR_LONN_RE = re.compile(r"/timer/timelister/perioder/([^/]+)/overfor-lonn$")
_ACTIVE_CONSENT_STATUSES: frozenset[str] = frozenset(
    {BankConsentStatus.AKTIV.value, BankConsentStatus.UTLOP_SNART.value}
)

_SCHEDULE_KIND_LABELS: dict[str, str] = {
    "konsernbidrag": "konsernbidrag",
    "fritaksmetoden": "fritaksmetoden",
    "rentebegrensning": "rentebegrensning",
    "gevinst_tap": "gevinst- og tapskonto",
}

_VALIDATION_JOB_STATUS_LABELS: dict[str, str] = {
    "pending": "pågår",
    "running": "pågår",
    "completed": "ferdig",
    "failed": "feilet",
}


def describe_non_numeric_param(name: str, raw: str, path: str) -> str | None:
    """Human-readable Norwegian label for known non-numeric path parameters."""
    cleaned = raw.strip()
    if not cleaned:
        return None
    if name == "schedule_kind":
        label = _SCHEDULE_KIND_LABELS.get(cleaned.lower(), cleaned)
        return f"Skatteberegningen ({label})"
    if name == "job_id" and "/skattemelding/" in path:
        return f"Valideringsjobben for skattemeldingen ({cleaned})"
    if name == "transaction_id" and "/betalinger/bankkobling/" in path:
        return f"Banktransaksjonen ({cleaned})"
    return None


async def describe_skattemelding_validation_job(
    db: AsyncSession, company: Company, raw_job_id: str, *, year: int | None = None
) -> str:
    """Describe a company-scoped :class:`SkattemeldingValidationJob` for ``/godkjenning/``."""
    cleaned = raw_job_id.strip()
    stmt = select(SkattemeldingValidationJob).where(
        SkattemeldingValidationJob.company_id == company.id,
        SkattemeldingValidationJob.job_id == cleaned,
    )
    if year is not None:
        stmt = stmt.where(SkattemeldingValidationJob.year == year)
    job = await db.scalar(stmt)
    if job is None:
        return "Valideringsjobben for skattemeldingen finnes ikke i regnskapet"
    status_nb = _VALIDATION_JOB_STATUS_LABELS.get(job.status, job.status)
    return f"Valideringsjobben for skattemeldingen {job.year} ({cleaned}, {status_nb})"


async def _describe_bokfor_regel_rule(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    is_handled_error: Callable[[Exception], bool],
) -> list[str]:
    match = _BOKFOR_REGEL_LINE_RE.search(normalized_path)
    if match is None:
        return []
    line_pk = coerce_body_positive_int(match.group(1))
    if line_pk is None:
        return []
    rule_pk = coerce_body_positive_int(parsed.get("rule_id"))
    if rule_pk is not None:
        try:
            rule = await bank_rules.get_rule(db, company=company, rule_pk=rule_pk)
        except Exception as exc:
            if not is_handled_error(exc):
                raise
            return ["Bankregelen finnes ikke i regnskapet"]
        return [f"Bankregelen «{rule.name}» ({rule.direction}, kategori {rule.type_code})"]
    try:
        line = await bank_service.get_line(db, company=company, line_pk=line_pk)
    except Exception as exc:
        if not is_handled_error(exc):
            raise
        return []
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
        return []
    return [f"Bankregelen «{chosen.name}» ({chosen.direction}, kategori {chosen.type_code})"]


async def _describe_ops_body_targets(
    db: AsyncSession,
    company: Company,
    normalized: str,
    parsed: dict[str, Any],
    *,
    query: str | None = None,
    form: str | None = None,
    files: Sequence[Any] | None = None,
    describe_sales_document: Describe,
    describe_supplier_invoice: Describe,
    describe_bank_line: Describe,
    describe_timesheet_period: Describe,
    describe_voucher: Describe,
    describe_incoming_mail: Describe,
    missing_error_cls: type[Exception],
    is_handled_error: Callable[[Exception], bool],
) -> list[str]:
    if _BOKFOR_REGEL_LINE_RE.search(normalized):
        return await _describe_bokfor_regel_rule(
            db, company, normalized, parsed, is_handled_error=is_handled_error
        )

    if normalized.endswith("/bank/regler/bokfor-forslag"):
        raw_items = parsed.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            return []
        lines: list[str] = []
        for raw_item in raw_items[:10]:
            if not isinstance(raw_item, dict):
                continue
            line_pk = coerce_body_positive_int(raw_item.get("line_id"))
            rule_pk = coerce_body_positive_int(raw_item.get("rule_id"))
            if line_pk is None:
                continue
            try:
                line_desc = await describe_bank_line(db, company, "/bank/linjer/", line_pk)
            except Exception as exc:
                if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                    raise
                line_desc = "Banklinjen finnes ikke i regnskapet"
            rule_suffix = ""
            if rule_pk is not None:
                try:
                    rule = await bank_rules.get_rule(db, company=company, rule_pk=rule_pk)
                    rule_suffix = f" med bankregelen «{rule.name}»"
                except Exception as exc:
                    if not is_handled_error(exc):
                        raise
                    rule_suffix = " (bankregelen finnes ikke i regnskapet)"
            lines.append(f"{line_desc}{rule_suffix}")
        if len(raw_items) > 10:
            lines.append(f"og {len(raw_items) - 10} flere banklinjer")
        return lines

    if normalized.endswith("/timer/timelister/perioder/godkjenn-flere"):
        raw_ids = parsed.get("period_ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            return []
        lines = []
        for raw_id in raw_ids[:10]:
            pid = coerce_body_positive_int(raw_id)
            if pid is None:
                continue
            try:
                lines.append(
                    await describe_timesheet_period(db, company, "/timer/timelister/perioder/", pid)
                )
            except Exception as exc:
                if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                    raise
                lines.append("Timelisteperioden finnes ikke i regnskapet")
        if len(raw_ids) > 10:
            lines.append(f"og {len(raw_ids) - 10} flere timelisteperioder")
        return lines

    if normalized.endswith("/koblinger/hendelser/bokfor-alle"):
        conn_id = coerce_body_positive_int(parsed.get("connection_id"))
        count_stmt = select(func.count(CommerceEvent.id)).where(
            CommerceEvent.company_id == company.id,
            CommerceEvent.status == "pending",
            CommerceEvent.needs_review.is_(False),
        )
        conn_suffix = ""
        if conn_id is not None:
            count_stmt = count_stmt.where(CommerceEvent.connection_id == conn_id)
            conn = await db.scalar(
                select(CommerceConnection).where(
                    CommerceConnection.id == conn_id,
                    CommerceConnection.company_id == company.id,
                )
            )
            if conn is None:
                return ["Tilkoblingen finnes ikke i regnskapet"]
            conn_suffix = f" fra {conn.display_name}"
        ready_count = int((await db.scalar(count_stmt)) or 0)
        capped = min(ready_count, 100)
        noun = "synkronisert oppgjør" if capped == 1 else "synkroniserte oppgjør"
        return [f"{capped} {noun}{conn_suffix} klare for bokføring"]

    if normalized.endswith("/anlegg/avskrivning"):
        aar = coerce_body_int(parsed.get("aar"))
        if aar is None:
            return []
        korriger = coerce_body_bool(parsed.get("korriger")) is True
        suffix = " (korrigering)" if korriger else ""
        return [f"Skattemessige avskrivninger for {aar}{suffix}"]

    if normalized.endswith("/anlegg/regnskapsmessig/for"):
        year = coerce_body_int(parsed.get("year"))
        month = coerce_body_int(parsed.get("month"))
        if year is None or month is None:
            return []
        raw_asset_ids = parsed.get("asset_ids")
        if isinstance(raw_asset_ids, list) and raw_asset_ids:
            count = sum(1 for item in raw_asset_ids if coerce_body_positive_int(item) is not None)
            if count > 0:
                noun = "driftsmiddel" if count == 1 else "driftsmidler"
                return [
                    f"Månedlig regnskapsmessig avskrivning for {year}-{month:02d} ({count} {noun})"
                ]
        return [f"Månedlig regnskapsmessig avskrivning for {year}-{month:02d}"]

    if normalized.endswith("/mottak/koble-bilag"):
        voucher_pk = coerce_body_positive_int(parsed.get("voucher_id"))
        raw_mail_ids = parsed.get("mail_ids")
        lines = []
        if voucher_pk is not None:
            try:
                lines.append(await describe_voucher(db, company, "/vouchers/", voucher_pk))
            except Exception as exc:
                if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                    raise
                lines.append("Bilaget finnes ikke i regnskapet")
        if isinstance(raw_mail_ids, list):
            for raw_mid in raw_mail_ids[:10]:
                mail_pk = coerce_body_positive_int(raw_mid)
                if mail_pk is None:
                    continue
                try:
                    lines.append(
                        await describe_incoming_mail(db, company, "/mottak/epost/", mail_pk)
                    )
                except Exception as exc:
                    if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                        raise
                    lines.append("E-postfakturaen finnes ikke i regnskapet")
            if len(raw_mail_ids) > 10:
                lines.append(f"og {len(raw_mail_ids) - 10} flere innboksdokumenter")
        return lines

    if normalized.endswith("/autopost/kjor"):
        source_kind = str(parsed.get("source_kind") or "").strip().lower() or None
        raw_ehf_ids = parsed.get("ehf_ids")
        raw_mail_ids = parsed.get("mail_ids")
        if isinstance(raw_ehf_ids, list) or isinstance(raw_mail_ids, list):
            parts: list[str] = []
            if isinstance(raw_ehf_ids, list):
                ehf_cnt = sum(1 for r in raw_ehf_ids if coerce_body_positive_int(r) is not None)
                if ehf_cnt > 0:
                    parts.append(f"{ehf_cnt} {'EHF-faktura' if ehf_cnt == 1 else 'EHF-fakturaer'}")
            if isinstance(raw_mail_ids, list):
                mail_cnt = sum(1 for r in raw_mail_ids if coerce_body_positive_int(r) is not None)
                if mail_cnt > 0:
                    parts.append(f"{mail_cnt} e-postbilag")
            if parts:
                return [f"Automatisk bokføring av {' og '.join(parts)}"]
            return ["Automatisk bokføring av mottatte fakturaer"]
        ehf_pending = (
            int(
                (
                    await db.scalar(
                        select(func.count(PeppolIncomingDocument.id)).where(
                            PeppolIncomingDocument.company_id == company.id,
                            PeppolIncomingDocument.status == IncomingStatus.NY,
                        )
                    )
                )
                or 0
            )
            if source_kind in (None, "ehf")
            else 0
        )
        mail_pending = (
            int(
                (
                    await db.scalar(
                        select(func.count(IncomingMailDocument.id)).where(
                            IncomingMailDocument.company_id == company.id,
                            IncomingMailDocument.status == MailDocumentStatus.NY,
                        )
                    )
                )
                or 0
            )
            if source_kind in (None, "epost")
            else 0
        )
        total = min(ehf_pending, 100) + min(mail_pending, 100)
        if total == 0:
            return ["Automatisk bokføring (ingen ubehandlede mottatte fakturaer)"]
        noun = "ubehandlet mottatt faktura" if total == 1 else "ubehandlede mottatte fakturaer"
        return [
            f"Automatisk bokføring av {total} {noun} ({min(ehf_pending, 100)} EHF, "
            f"{min(mail_pending, 100)} e-post)"
        ]

    if normalized.endswith("/bank/smartforslag/bokfor"):
        raw_ids = parsed.get("line_ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            return []
        lines = []
        for raw_id in raw_ids[:10]:
            line_pk = coerce_body_positive_int(raw_id)
            if line_pk is None:
                continue
            try:
                lines.append(await describe_bank_line(db, company, "/bank/linjer/", line_pk))
            except Exception as exc:
                if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                    raise
                lines.append("Banklinjen finnes ikke i regnskapet")
        if len(raw_ids) > 10:
            lines.append(f"og {len(raw_ids) - 10} flere banklinjer")
        return lines

    if normalized.endswith("/bank/overforinger"):
        from_pk = coerce_body_positive_int(parsed.get("from_line_id"))
        to_pk = coerce_body_positive_int(parsed.get("to_line_id"))
        lines = []
        for prefix, line_pk in (("Fra", from_pk), ("Til", to_pk)):
            if line_pk is None:
                continue
            try:
                desc = await describe_bank_line(db, company, "/bank/linjer/", line_pk)
            except Exception as exc:
                if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                    raise
                desc = "Banklinjen finnes ikke i regnskapet"
            lines.append(f"{prefix}: {desc}")
        return lines

    if normalized.endswith("/bank/overforinger/masse"):
        raw_pairs = parsed.get("pairs")
        if not isinstance(raw_pairs, list) or not raw_pairs:
            return []
        lines = []
        for raw_pair in raw_pairs[:5]:
            if not isinstance(raw_pair, dict):
                continue
            from_pk = coerce_body_positive_int(raw_pair.get("from_line_id"))
            to_pk = coerce_body_positive_int(raw_pair.get("to_line_id"))
            pair_parts: list[str] = []
            for prefix, line_pk in (("Fra", from_pk), ("Til", to_pk)):
                if line_pk is None:
                    continue
                try:
                    desc = await describe_bank_line(db, company, "/bank/linjer/", line_pk)
                except Exception as exc:
                    if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                        raise
                    desc = "Banklinjen finnes ikke i regnskapet"
                pair_parts.append(f"{prefix}: {desc}")
            if pair_parts:
                lines.append(" / ".join(pair_parts))
        if len(raw_pairs) > 5:
            lines.append(f"og {len(raw_pairs) - 5} flere interne overføringer")
        return lines

    if normalized.endswith("/mva/registrering/etterfakturer"):
        doc_pk = coerce_body_positive_int(parsed.get("document_id"))
        if doc_pk is None:
            return []
        try:
            doc_desc = await describe_sales_document(db, company, "/faktura/", doc_pk)
        except Exception as exc:
            if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                raise
            return ["Fakturaen finnes ikke i regnskapet"]
        return [f"Etterfakturering av mva for {doc_desc}"]

    if normalized.endswith("/anlegg/avskrivning/reversering"):
        aar = coerce_body_int(parsed.get("aar"))
        if aar is None:
            return []
        try:
            dep_plan = await anlegg_avskrivning.plan(
                db, company=company, year=aar, today=oslo_today()
            )
            if dep_plan.standing is not None:
                return [
                    f"Reversering av skattemessige avskrivninger for {aar} "
                    f"(bilag {dep_plan.standing.voucher_no})"
                ]
        except Exception as exc:
            if not is_handled_error(exc):
                raise
        return [f"Reversering av skattemessige avskrivninger for {aar}"]

    if normalized.endswith("/betalinger/splitt-bilag"):
        voucher_pk = coerce_body_positive_int(parsed.get("voucher_id"))
        raw_ids = parsed.get("line_ids")
        lines = []
        if voucher_pk is not None:
            try:
                lines.append(await describe_voucher(db, company, "/vouchers/", voucher_pk))
            except Exception as exc:
                if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                    raise
                lines.append("Bilaget finnes ikke i regnskapet")
        if isinstance(raw_ids, list):
            for raw_id in raw_ids[:10]:
                line_pk = coerce_body_positive_int(raw_id)
                if line_pk is None:
                    continue
                try:
                    lines.append(await describe_bank_line(db, company, "/bank/linjer/", line_pk))
                except Exception as exc:
                    if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                        raise
                    lines.append("Banklinjen finnes ikke i regnskapet")
            if len(raw_ids) > 10:
                lines.append(f"og {len(raw_ids) - 10} flere banklinjer")
        return lines

    if normalized.endswith("/betalinger/bankkobling/synkroniser-alle"):
        accounts = list(
            await db.scalars(
                select(BankConnectedAccount)
                .where(BankConnectedAccount.company_id == company.id)
                .options(selectinload(BankConnectedAccount.consent))
                .order_by(BankConnectedAccount.id.asc())
            )
        )
        active = [
            a
            for a in accounts
            if a.consent is not None
            and bool(a.consent.external_consent_id)
            and a.consent.status in _ACTIVE_CONSENT_STATUSES
        ]
        if not active:
            return [
                "Synkronisering av alle tilkoblede bankkontoer (ingen aktive tilkoblede kontoer)"
            ]
        noun = "tilkoblet bankkonto" if len(active) == 1 else "tilkoblede bankkontoer"
        lines = [f"Synkronisering av {len(active)} {noun}"]
        for acct in active[:5]:
            label = acct.name or acct.bban or acct.iban or f"konto #{acct.id}"
            lines.append(f"Bankkonto: {label} ({acct.currency})")
        if len(active) > 5:
            lines.append(f"og {len(active) - 5} flere bankkontoer")
        return lines

    overfor_match = _OVERFOR_LONN_RE.search(normalized)
    if overfor_match is not None:
        return await _describe_timesheet_payroll_transfer(
            db, company, overfor_match.group(1), parsed, is_handled_error=is_handled_error
        )

    if normalized.endswith("/lager/varetelling"):
        return await _describe_lager_varetelling(db, company, parsed)

    if normalized.endswith("/lonn/feriepenger-justering"):
        return await _describe_feriepenger_adjustment(
            db, company, parsed, is_handled_error=is_handled_error
        )

    return await describe_year_and_ops_body_targets(
        db,
        company,
        normalized,
        parsed,
        query=query,
        form=form,
        files=files,
        describe_sales_document=describe_sales_document,
        describe_supplier_invoice=describe_supplier_invoice,
        describe_incoming_mail=describe_incoming_mail,
        missing_error_cls=missing_error_cls,
        is_handled_error=is_handled_error,
    )


async def _describe_timesheet_payroll_transfer(
    db: AsyncSession,
    company: Company,
    raw_period_id: str,
    parsed: dict[str, Any],
    *,
    is_handled_error: Callable[[Exception], bool],
) -> list[str]:
    period_id = coerce_body_positive_int(raw_period_id)
    if period_id is None:
        return []
    try:
        period = await get_timesheet_period(db, company=company, period_id=period_id)
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        return []

    payroll_run_id = coerce_body_positive_int(parsed.get("payroll_run_id"))
    req_year = coerce_body_int(parsed.get("year"))
    req_month = coerce_body_int(parsed.get("month"))
    include_normal_hours = coerce_body_bool(parsed.get("include_normal_hours"))

    target_desc: str
    if payroll_run_id is not None:
        run = await db.scalar(
            select(PayrollRun).where(
                PayrollRun.id == payroll_run_id, PayrollRun.company_id == company.id
            )
        )
        target_desc = (
            f"lønnskjøring {run.period}" if run is not None else f"lønnskjøring #{payroll_run_id}"
        )
    else:
        target_year = req_year if req_year is not None else period.period_end.year
        target_month = req_month if req_month is not None else period.period_end.month
        existing = await db.scalar(
            select(PayrollRun.id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == target_year,
                PayrollRun.month == target_month,
                PayrollRun.status == PayrollRunStatus.UTKAST.value,
            )
            .limit(1)
        )
        kind_note = "eksisterende utkast" if existing is not None else "nytt utkast"
        target_desc = f"lønnskjøring {target_year}-{target_month:02d}, {kind_note}"

    if period.employee_id is None or period.employee is None:
        return [f"Overføring til lønn ({target_desc})"]

    try:
        settings_view = await get_employee_time_settings(
            db, company=company, employee_id=period.employee.id
        )
        entries = list(
            await db.scalars(
                select(TimeEntry).where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.employee_id == period.employee.id,
                    TimeEntry.worked_on >= period.period_start,
                    TimeEntry.worked_on <= period.period_end,
                )
            )
        )
        var_lines = _build_payroll_variable_lines(
            period=period,
            employee=period.employee,
            settings=settings_view,
            breakdown=_summarize_entries(entries),
            include_normal_hours=include_normal_hours,
        )
    except Exception as exc:
        if not is_handled_error(exc):
            raise
        return [f"Overføring til lønn ({target_desc})"]

    if not var_lines:
        return [f"Overføring til lønn ({target_desc}): 0,00 kr"]

    total_nok = sum((ln.amount or Decimal("0.00") for ln in var_lines), Decimal("0.00"))
    line_word = "lønnslinje" if len(var_lines) == 1 else "lønnslinjer"
    return [
        f"Overføring til lønn ({target_desc}): "
        f"{_kroner(total_nok)} kr ({len(var_lines)} {line_word})"
    ]


async def _describe_lager_varetelling(
    db: AsyncSession, company: Company, parsed: dict[str, Any]
) -> list[str]:
    warehouse_id = coerce_body_positive_int(parsed.get("warehouse_id"))
    counted_on = parse_body_date(parsed.get("counted_on"))
    if warehouse_id is None:
        return []
    wh = await db.scalar(
        select(Warehouse).where(Warehouse.id == warehouse_id, Warehouse.company_id == company.id)
    )
    wh_label = f"lager «{wh.name}»" if wh is not None else "ukjent lager"
    date_part = f" per {counted_on:%d.%m.%Y}" if counted_on is not None else ""
    raw_items = parsed.get("items")
    item_count = len(raw_items) if isinstance(raw_items, list) else 0
    prod_word = "produkt" if item_count == 1 else "produkter"
    post_to_ledger = bool(coerce_body_bool(parsed.get("post_to_ledger")))
    ledger_note = ", bokføres på 1460/4300" if post_to_ledger else ""
    return [f"Varetelling for {wh_label}{date_part} ({item_count} {prod_word}{ledger_note})"]


async def _describe_feriepenger_adjustment(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    is_handled_error: Callable[[Exception], bool],
) -> list[str]:
    year = coerce_body_int(parsed.get("year"))
    if year is None:
        return []
    raw_entry_date = parsed.get("entry_date")
    entry_date: date | None = None
    if raw_entry_date is not None and not (
        isinstance(raw_entry_date, str) and not raw_entry_date.strip()
    ):
        entry_date = parse_body_date(raw_entry_date)
        if entry_date is None:
            return [f"Feriepengejustering for {year}"]
    raw_target_rate = parsed.get("target_rate")
    target_rate: Decimal | None = None
    if raw_target_rate is not None and not (
        isinstance(raw_target_rate, str) and not raw_target_rate.strip()
    ):
        target_rate = parse_body_decimal(raw_target_rate)
        if target_rate is None:
            return [f"Feriepengejustering for {year}"]
    raw_emp_ids = parsed.get("employee_ids")
    employee_ids: list[int] | None = (
        [cid for raw in raw_emp_ids if (cid := coerce_body_positive_int(raw)) is not None]
        if isinstance(raw_emp_ids, list)
        else None
    )
    try:
        prev = await lonn_feriepenger.preview_feriepenger_adjustment(
            db,
            company=company,
            year=year,
            entry_date=entry_date,
            target_rate=target_rate,
            employee_ids=employee_ids,
        )
    except Exception as exc:
        if not (isinstance(exc, LookupError) or is_handled_error(exc)):
            raise
        return [f"Feriepengejustering for {year}"]
    total_delta = prev.total_feriepenger_delta + prev.total_aga_feriepenger_delta
    return [
        f"Feriepengejustering for {year}: {_kroner(total_delta)} kr "
        f"(feriepenger {_kroner(prev.total_feriepenger_delta)} kr, "
        f"AGA {_kroner(prev.total_aga_feriepenger_delta)} kr)"
    ]


async def _describe_auto_purring_targets(
    db: AsyncSession,
    company: Company,
    parsed: dict[str, Any],
    *,
    describe_sales_document: Describe,
    is_handled_error: Callable[[Exception], bool],
) -> list[str]:
    doc_ids = parsed.get("document_ids")
    if isinstance(doc_ids, list) and doc_ids:
        lines: list[str] = []
        for raw_id in doc_ids[:10]:
            coerced_id = coerce_body_positive_int(raw_id)
            if coerced_id is not None:
                try:
                    lines.append(
                        await describe_sales_document(db, company, "/faktura/", coerced_id)
                    )
                except Exception as exc:
                    if not is_handled_error(exc):
                        raise
                    lines.append("Fakturaen finnes ikke i regnskapet")
        if len(doc_ids) > 10:
            lines.append(f"og {len(doc_ids) - 10} flere fakturaer")
        return lines

    try:
        preview = await auto_purring.preview_due_auto_purring(db, company=company)
    except Exception as exc:
        if not is_handled_error(exc):
            raise
        return ["Automatisk purreplan"]
    eligible = [item for item in preview.items if item.allowed]
    if not eligible:
        return ["Automatisk purreplan (ingen forfalte fakturaer klare til purring)"]
    noun = "forfalt faktura" if len(eligible) == 1 else "forfalte fakturaer"
    lines = [f"Automatisk purring for {len(eligible)} {noun}"]
    for item in eligible[:5]:
        lines.append(
            f"Faktura {item.document_number} ({item.buyer_name}, {item.recommended_kind.value})"
        )
    if len(eligible) > 5:
        lines.append(f"og {len(eligible) - 5} flere fakturaer")
    return lines


async def describe_body_targets(
    db: AsyncSession,
    company: Company,
    path: str,
    body: bytes | None,
    *,
    query: str | None = None,
    form: str | None = None,
    files: Sequence[Any] | None = None,
    describe_sales_document: Describe,
    describe_supplier_invoice: Describe,
    describe_quote: Describe,
    describe_reminder_with_invoice: DescribeSimple,
    describe_payslip_line: DescribeSimple,
    describe_bank_line: Describe,
    describe_timesheet_period: Describe,
    describe_voucher: Describe,
    describe_incoming_mail: Describe,
    missing_error_cls: type[Exception],
    is_handled_error: Callable[[Exception], bool],
) -> list[str]:
    """Describe target record(s) named in a JSON request body (or implicit batch route)."""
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
    ops = await _describe_ops_body_targets(
        db,
        company,
        normalized,
        parsed,
        query=query,
        form=form,
        files=files,
        describe_sales_document=describe_sales_document,
        describe_supplier_invoice=describe_supplier_invoice,
        describe_bank_line=describe_bank_line,
        describe_timesheet_period=describe_timesheet_period,
        describe_voucher=describe_voucher,
        describe_incoming_mail=describe_incoming_mail,
        missing_error_cls=missing_error_cls,
        is_handled_error=is_handled_error,
    )
    if ops:
        return ops

    if normalized.endswith("/utsendelse/purreplan/kjor"):
        return await _describe_auto_purring_targets(
            db,
            company,
            parsed,
            describe_sales_document=describe_sales_document,
            is_handled_error=is_handled_error,
        )

    if not body:
        return []

    if normalized.endswith("/utsendelse/epost/send"):
        kind = str(parsed.get("document_kind") or "").strip().lower()
        ref_id = coerce_body_positive_int(parsed.get("document_ref_id"))
        recipient = str(parsed.get("recipient_email") or "").strip()
        if ref_id is None:
            return []
        gone_names = {
            "faktura": "Fakturaen",
            "tilbud": "Tilbudet",
            "purring": "Purringen",
            "lonnsslipp": "Lønnsslippen",
        }
        try:
            if kind == "faktura":
                desc = await describe_sales_document(db, company, "/faktura/", ref_id)
            elif kind == "tilbud":
                desc = await describe_quote(db, company, "/tilbud/", ref_id)
            elif kind == "purring":
                desc = await describe_reminder_with_invoice(db, company, ref_id)
            elif kind == "lonnsslipp":
                desc = await describe_payslip_line(db, company, ref_id)
            else:
                return []
        except Exception as exc:
            if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                raise
            gone = gone_names.get(kind, "Dokumentet")
            return [f"{gone} finnes ikke i regnskapet"]
        if recipient:
            return [f"{desc} (sendes til {recipient})"]
        return [desc]

    if normalized.endswith("/utsendelse/delingslenker"):
        kind = str(parsed.get("document_kind") or "").strip().lower()
        if kind == "faktura":
            doc_id = coerce_body_positive_int(parsed.get("sales_document_id"))
            gone = "Fakturaen"
        elif kind == "tilbud":
            doc_id = coerce_body_positive_int(parsed.get("quote_id"))
            gone = "Tilbudet"
        else:
            return []
        if doc_id is None:
            return []
        try:
            if kind == "faktura":
                return [await describe_sales_document(db, company, "/faktura/", doc_id)]
            return [await describe_quote(db, company, "/tilbud/", doc_id)]
        except Exception as exc:
            if not (isinstance(exc, missing_error_cls) or is_handled_error(exc)):
                raise
            return [f"{gone} finnes ikke i regnskapet"]

    if normalized.endswith(("/mva/termin/send", "/mva/termin/kontroll")):
        aar = coerce_body_int(parsed.get("aar"))
        termin = coerce_body_int(parsed.get("termin"))
        naering = parsed.get("naering")
        if aar is not None:
            cat = " (primærnæring)" if naering == "primaernaering" else ""
            if termin is not None:
                return [f"MVA-meldingen for termin {termin} i {aar}{cat}"]
            return [f"MVA-meldingen for {aar}{cat}"]
        return []

    if normalized.endswith(("/mva/termin/annet-program", "/mva/aar/annet-program")):
        aar = coerce_body_int(parsed.get("aar"))
        termin = coerce_body_int(parsed.get("termin"))
        naering = parsed.get("naering")
        book = bool(coerce_body_bool(parsed.get("book_settlement")))
        if aar is not None:
            cat = " (primærnæring)" if naering == "primaernaering" else ""
            settle = ", bokfører mva-oppgjør" if book else ""
            if normalized.endswith("/mva/termin/annet-program") and termin is not None:
                return [f"MVA-termin {termin} i {aar}{cat} (sendt fra annet program{settle})"]
            return [f"Alle avsluttede MVA-terminer i {aar}{cat} (sendt fra annet program{settle})"]
        return []

    if normalized.endswith("/amelding/send"):
        year = coerce_body_int(parsed.get("year"))
        month = coerce_body_int(parsed.get("month"))
        if year is not None and month is not None:
            return [f"A-meldingen for {year}-{month:02d}"]
        return []

    if normalized.endswith(("/aarsregnskap/send", "/aarsregnskap/klargjor")):
        aar = coerce_body_int(parsed.get("aar"))
        if aar is not None:
            return [f"Årsregnskapet for {aar}"]
        return []

    if normalized.endswith("/skattemelding/kontroll"):
        aar = coerce_body_int(parsed.get("aar"))
        if aar is not None:
            return [f"Skattemeldingen for {aar}"]
        return []

    if normalized.endswith("/aksjonaer/send"):
        aar = coerce_body_int(parsed.get("aar"))
        if aar is not None:
            return [f"Aksjonærregisteroppgaven for {aar}"]
        return []

    return []
