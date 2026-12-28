"""JSON-body and non-numeric target descriptions for approval cards on ``/godkjenning/``.

Split out of :mod:`myntos.auth._approval_targets_extra` so both modules stay
concise and well under the file-size cap while covering every body-addressed
send, filing, and operational batch ``key_post`` route.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth._approval_fingerprints_body import (
    coerce_body_bool,
    coerce_body_int,
    coerce_body_positive_int,
)
from myntos.domain.bank import rules as bank_rules
from myntos.domain.bank import service as bank_service
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.ledger import landbruk
from myntos.domain.ledger.models import Company
from myntos.skattemelding.models import SkattemeldingValidationJob

Describe = Callable[[AsyncSession, Company, str, int], Awaitable[str]]
DescribeSimple = Callable[[AsyncSession, Company, int], Awaitable[str]]

_BOKFOR_REGEL_LINE_RE = re.compile(r"/bank/linjer/([^/]+)/bokfor-regel$")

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
    db: AsyncSession, company: Company, raw_job_id: str
) -> str:
    """Describe a company-scoped :class:`SkattemeldingValidationJob` for ``/godkjenning/``."""
    cleaned = raw_job_id.strip()
    job = await db.scalar(
        select(SkattemeldingValidationJob).where(
            SkattemeldingValidationJob.company_id == company.id,
            SkattemeldingValidationJob.job_id == cleaned,
        )
    )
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

    return []


async def describe_body_targets(
    db: AsyncSession,
    company: Company,
    path: str,
    body: bytes | None,
    *,
    describe_sales_document: Describe,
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
        if not isinstance(raw_parsed, dict):
            return []
        parsed = raw_parsed

    normalized = path.rstrip("/")
    ops = await _describe_ops_body_targets(
        db,
        company,
        normalized,
        parsed,
        describe_bank_line=describe_bank_line,
        describe_timesheet_period=describe_timesheet_period,
        describe_voucher=describe_voucher,
        describe_incoming_mail=describe_incoming_mail,
        missing_error_cls=missing_error_cls,
        is_handled_error=is_handled_error,
    )
    if ops:
        return ops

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

    if normalized.endswith("/utsendelse/purreplan/kjor"):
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
        return []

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
