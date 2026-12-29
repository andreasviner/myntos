"""Review JSON serialization and error formatting for SAF-T import jobs."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from myntos.domain.arsoppgjor.findings import Finding
from myntos.saft import compare, documents, move
from myntos.saft.mapping import serialize_mappings
from myntos.saft.models import ImportPurpose


def _sentence(message: str) -> str:
    text = message.strip()
    if not text:
        return "Filene kunne ikke leses."
    text = text[0].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else text + "."


_CAMEL_BOUNDARY = re.compile(r"(?<!^)(?=[A-Z])")


def _code(error: Exception) -> str:
    """``SaftWrongYearError`` → ``saft_wrong_year``, the code the API gives the same refusal."""
    name = type(error).__name__.removesuffix("Error")
    return _CAMEL_BOUNDARY.sub("_", name).lower()


def _money(value: Decimal) -> str:
    return str(value)


def _finding(finding: Finding, year: int | None = None) -> dict[str, Any]:
    return {
        "year": year,
        "severity": finding.severity.value,
        "code": finding.code,
        "message": finding.message,
    }


def move_review(report: move.MoveReport) -> dict[str, Any]:
    """The move's report as the import stores it and the API answers it."""
    return {
        "kind": ImportPurpose.IMPORT.value,
        "postable": report.postable,
        "vouchers": report.vouchers,
        "first_year_before": report.first_year_before,
        "first_year_after": report.first_year_after,
        "years_opened": report.years_opened,
        "years": [
            {
                "year": year.year,
                "file_name": year.file_name,
                "software": year.software,
                "software_id": year.software_id,
                "start_date": year.start.isoformat(),
                "end_date": year.end.isoformat(),
                "complete": year.complete,
                "through": year.through.isoformat(),
                "opened": year.opened,
                "vouchers": year.vouchers,
                "lines": year.lines,
                "first_date": year.first_date.isoformat() if year.first_date else None,
                "last_date": year.last_date.isoformat() if year.last_date else None,
                "already_imported": year.already_imported,
                "later": year.later,
                "months": [
                    {"month": m.month, "vouchers": m.vouchers, "total": _money(m.total)}
                    for m in year.months
                ],
            }
            for year in report.years
        ],
        "opening": (
            None
            if report.opening is None
            else {
                "year": report.opening.year,
                "action": report.opening.action,
                "replaces": report.opening.replaces,
                "replaces_year": report.opening.replaces_year,
                "lines": report.opening.lines,
                "total": _money(report.opening.total),
            }
        ),
        "accounts_to_add": [
            {
                "number": add.number,
                "description": add.description,
                "account_type": add.account_type.value,
                "grouping_category": add.grouping_category,
                "grouping_code": add.grouping_code,
                "source_accounts": list(add.source_accounts),
                "is_bank_account": add.is_bank_account,
            }
            for add in report.accounts_to_add
        ],
        "source_accounts": [
            {
                "source_id": acct.source_id,
                "description": acct.description,
                "opening_balance": _money(acct.opening_balance),
                "closing_balance": _money(acct.closing_balance),
                "line_count": acct.line_count,
                "default_target": acct.default_target,
                "target_number": acct.target_number,
                "target_description": acct.target_description,
                "target_exists": acct.target_exists,
                "is_bank_account": acct.is_bank_account,
                "bank_account_number": acct.bank_account_number,
                "collision_group": acct.collision_group,
                "auto_split": acct.auto_split,
                "locked_reason": acct.locked_reason,
            }
            for acct in report.source_accounts
        ],
        "account_mappings": serialize_mappings(report.account_mappings),
        "unused_source_accounts": report.unused_source_accounts,
        "parties_to_add": [
            {
                "party_type": add.party_type.value,
                "name": add.name,
                "orgnr": add.orgnr,
                "party_id": add.party_id,
                "address_line": add.address_line,
                "postal_code": add.postal_code,
                "city": add.city,
                "source_id": add.source_id,
            }
            for add in report.parties_to_add
        ],
        "dimensions_to_add": [
            {
                "code": add.code,
                "dimension_description": add.dimension_description,
                "dimension_id": add.dimension_id,
                "value": add.value,
                "description": add.description,
            }
            for add in report.dimensions_to_add
        ],
        "findings": [_finding(item.finding, item.year) for item in report.findings],
    }


def material_review_fingerprint(review: dict[str, Any]) -> dict[str, Any]:
    """Canonical material fingerprint of what a reviewed SAF-T import will write.

    Compared between ``read()`` and ``_post_books()`` so any change to opening
    action/totals, voucher/month totals, opened years, new accounts/parties/
    dimensions, or effective account mappings stops posting with
    ``review_changed`` even when boolean ``postable`` stays True.
    """
    opening_raw = review.get("opening")
    opening_fp: dict[str, Any] | None = None
    if isinstance(opening_raw, dict):
        opening_fp = {
            "year": opening_raw.get("year"),
            "action": opening_raw.get("action"),
            "replaces": opening_raw.get("replaces"),
            "replaces_year": opening_raw.get("replaces_year"),
            "lines": opening_raw.get("lines"),
            "total": str(opening_raw.get("total"))
            if opening_raw.get("total") is not None
            else None,
        }

    years_fp = [
        {
            "year": y.get("year"),
            "through": y.get("through"),
            "opened": bool(y.get("opened")),
            "vouchers": y.get("vouchers"),
            "lines": y.get("lines"),
            "first_date": y.get("first_date"),
            "last_date": y.get("last_date"),
            "already_imported": y.get("already_imported"),
            "later": y.get("later"),
            "months": [
                {
                    "month": m.get("month"),
                    "vouchers": m.get("vouchers"),
                    "total": str(m.get("total")),
                }
                for m in (y.get("months") or [])
                if isinstance(m, dict)
            ],
        }
        for y in (review.get("years") or [])
        if isinstance(y, dict)
    ]

    accounts_fp = [
        {
            "number": a.get("number"),
            "description": a.get("description"),
            "account_type": a.get("account_type"),
            "grouping_category": a.get("grouping_category"),
            "grouping_code": a.get("grouping_code"),
            "source_accounts": list(a.get("source_accounts") or []),
            "is_bank_account": bool(a.get("is_bank_account")),
        }
        for a in (review.get("accounts_to_add") or [])
        if isinstance(a, dict)
    ]

    parties_fp = [
        {
            "party_type": p.get("party_type"),
            "name": p.get("name"),
            "orgnr": p.get("orgnr"),
            "party_id": p.get("party_id"),
            "source_id": p.get("source_id"),
        }
        for p in (review.get("parties_to_add") or [])
        if isinstance(p, dict)
    ]

    dimensions_fp = [
        {
            "code": d.get("code"),
            "value": d.get("value"),
            "description": d.get("description"),
        }
        for d in (review.get("dimensions_to_add") or [])
        if isinstance(d, dict)
    ]

    return {
        "postable": bool(review.get("postable")),
        "vouchers": int(review.get("vouchers") or 0),
        "first_year_before": review.get("first_year_before"),
        "first_year_after": review.get("first_year_after"),
        "years_opened": list(review.get("years_opened") or []),
        "opening": opening_fp,
        "years": years_fp,
        "accounts_to_add": accounts_fp,
        "parties_to_add": parties_fp,
        "dimensions_to_add": dimensions_fp,
        "account_mappings": review.get("account_mappings") or {},
    }


def documents_review(plan: documents.DocumentPlan) -> dict[str, Any]:
    """The documents' plan as the upload stores it and the API answers it."""
    action = documents.Action
    return {
        "kind": ImportPurpose.VEDLEGG.value,
        "postable": plan.postable,
        "software": documents.SOFTWARE,
        "files": [
            {
                "file_name": file.name,
                "pages": file.pages,
                "vouchers": file.vouchers,
                "loose_pages": file.loose_pages,
            }
            for file in plan.files
        ],
        "vouchers_in_files": len(plan.vouchers),
        "to_attach": plan.count(action.ATTACH),
        "documents": plan.documents,
        "already_attached": plan.count(action.ALREADY_ATTACHED),
        "no_attachments": plan.count(action.NO_ATTACHMENTS),
        "not_in_books": plan.count(action.NOT_IN_BOOKS),
        "too_large": plan.count(action.TOO_LARGE),
        "repeated": plan.count(action.REPEATED),
        "vouchers": [
            {
                "number": voucher.printed.label,
                "file_name": voucher.file_name,
                "first_page": voucher.printed.first_page + 1,
                "pages": voucher.printed.pages,
                "attachment_pages": voucher.printed.attachment_pages,
                "printed_on": voucher.printed.on.isoformat() if voucher.printed.on else None,
                "action": voucher.action.value,
                "sha256": voucher.printed.sha256,
                "byte_size": voucher.printed.size,
                "printed_debit": (
                    _money(voucher.printed.debit) if voucher.printed.debit is not None else None
                ),
                "booked_debit": (
                    _money(voucher.booked_debit) if voucher.booked_debit is not None else None
                ),
                "targets": [
                    {
                        "voucher_id": target.voucher_pk,
                        "voucher_no": target.voucher_no,
                        "already": target.already,
                    }
                    for target in voucher.targets
                ],
            }
            for voucher in plan.vouchers
        ],
        "findings": [_finding(finding) for finding in plan.findings],
    }


def comparison_review(result: compare.Comparison) -> dict[str, Any]:
    """The comparison as the import stores it and the API answers it."""
    source = result.source
    return {
        "kind": ImportPurpose.SAMMENLIGNING.value,
        "source": {
            "software": source.software,
            "audit_file_version": source.audit_file_version,
            "orgnr": source.orgnr,
            "company_name": source.company_name,
            "start_date": source.start.isoformat(),
            "end_date": source.end.isoformat(),
        },
        "start_date": result.start.isoformat(),
        "through": result.through.isoformat(),
        "matches": result.matches,
        "accounts_compared": result.accounts_compared,
        "parties_compared": result.parties_compared,
        "terms_compared": result.terms_compared,
        "accounts": [
            {
                "account_number": a.account_number,
                "description": a.description,
                "in_file": _money(a.in_file),
                "in_myntos": _money(a.in_myntos),
                "difference": _money(a.difference),
                "months": list(a.months),
            }
            for a in result.accounts
        ],
        "parties": [
            {
                "party_type": p.party_type.value,
                "name": p.name,
                "source_id": p.source_id,
                "party_id": p.party_pk,
                "in_file": _money(p.in_file),
                "in_myntos": _money(p.in_myntos),
                "difference": _money(p.difference),
            }
            for p in result.parties
        ],
        "vat": [
            {
                "termin": v.termin,
                "code": v.code,
                "spesifikasjon": v.spesifikasjon,
                "base_in_file": _money(v.base_in_file),
                "base_in_myntos": _money(v.base_in_myntos),
                "vat_in_file": _money(v.vat_in_file),
                "vat_in_myntos": _money(v.vat_in_myntos),
            }
            for v in result.vat
        ],
        "findings": [_finding(f) for f in result.findings],
    }
