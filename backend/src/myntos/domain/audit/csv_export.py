"""Norwegian Excel-compatible CSV export for the company audit/event log.

Matches :mod:`myntos.domain.ledger.report_csv` conventions:

- UTF-8 with BOM (``utf-8-sig``) so Norwegian Excel opens æ, ø and å cleanly.
- Semicolon (``;``) delimiter and RFC 4180 CRLF line endings.
- Spreadsheet formula-injection defence on every free-text cell: values starting
  with ``=``, ``+``, ``-``, ``@``, tab or carriage return are prefixed with
  ``'``. Because the event log carries no raw numeric columns, ``-`` is guarded
  too.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from datetime import date, datetime
from zoneinfo import ZoneInfo

from myntos.domain.audit.service import AuditCategory, AuditEntry
from myntos.domain.ledger.models import Company

_OSLO = ZoneInfo("Europe/Oslo")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

_CATEGORY_LABELS: dict[AuditCategory, str] = {
    AuditCategory.BILAG: "Bilag",
    AuditCategory.PERIODELAS: "Periodelås",
    AuditCategory.ARSAVSLUTNING: "Årsavslutning",
    AuditCategory.INNSENDING: "Innsending",
    AuditCategory.TILGANG: "Tilgang",
}


def _safe_text(value: str | None) -> str:
    if not value:
        return ""
    cleaned = value.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    stripped = cleaned.lstrip(" \t\r\n")
    if stripped and stripped[0] in _FORMULA_PREFIXES:
        return "'" + cleaned
    return cleaned


def _fmt_timestamp(value: datetime) -> str:
    return value.astimezone(_OSLO).strftime("%d.%m.%Y %H:%M:%S")


def _fmt_date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def _period_label(fra: date | None, til: date | None) -> str:
    if fra is not None and til is not None:
        return f"{_fmt_date(fra)} - {_fmt_date(til)}"
    if fra is not None:
        return f"Fra {_fmt_date(fra)}"
    if til is not None:
        return f"Til og med {_fmt_date(til)}"
    return "Alle datoer"


def render_audit_csv(
    company: Company,
    entries: Sequence[AuditEntry],
    *,
    fra: date | None = None,
    til: date | None = None,
    category: AuditCategory | None = None,
) -> bytes:
    """Render the filtered audit log as Norwegian Excel-compatible CSV bytes."""
    company_row = (
        ["Selskap", _safe_text(company.name), "Org.nr.", company.orgnr]
        if company.orgnr
        else ["Navn", _safe_text(company.name)]
    )
    rows: list[list[str]] = [
        ["Hendelseslogg"],
        company_row,
        ["Periode", _period_label(fra, til)],
        [
            "Kategori",
            _CATEGORY_LABELS[category] if category is not None else "Alle kategorier",
        ],
        [],
        [
            "Tidspunkt (Oslo)",
            "Kategori",
            "Handling",
            "Referanse",
            "Beskrivelse",
            "Begrunnelse",
            "Utført av",
            "Via nøkkel",
        ],
    ]
    for entry in entries:
        rows.append(
            [
                _fmt_timestamp(entry.occurred_at),
                _CATEGORY_LABELS.get(entry.category, entry.category.value),
                _safe_text(entry.action),
                _safe_text(entry.reference),
                _safe_text(entry.summary),
                _safe_text(entry.reason),
                _safe_text(entry.actor_name or "Ukjent"),
                _safe_text(entry.via_agent_key),
            ]
        )

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    for row in rows:
        writer.writerow(row)
    return buf.getvalue().encode("utf-8-sig")
