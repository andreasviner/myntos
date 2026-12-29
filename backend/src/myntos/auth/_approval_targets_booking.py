"""Approval-card Norwegian Bokmål target descriptions for booking & autopost-patch routes.

Companion module to :mod:`myntos.auth._approval_targets_ops` keeping every auth
module well below the file-size cap while resolving opaque party, project,
dimension, and account references into clear Norwegian Bokmål summaries on
``/godkjenning/`` (without em dashes).
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth._approval_fingerprints_body import (
    coerce_body_bool,
    coerce_body_int,
    coerce_body_positive_int,
)
from myntos.auth._approval_fingerprints_ops_booking import (
    BookingRefs,
    extract_booking_refs,
)
from myntos.auth._approval_fingerprints_ops_payroll import parse_body_date, parse_body_decimal
from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.ledger.models import (
    Account,
    Company,
    DimensionType,
    DimensionValue,
    Party,
)
from myntos.domain.timer.models import Project

_AUTOPOST_RULE_ITEM_RE = re.compile(r"/autopost/regler/([^/]+)$")
_PATH_BOOKING_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"/cashflow/\d+$"),
    re.compile(r"/cashflow/sammensatt/\d+$"),
    re.compile(r"/manuelt-bilag/\d+$"),
    re.compile(r"/bank/linjer/\d+/bilag$"),
    re.compile(r"/bank/linjer/\d+/bilag-med-vedlegg$"),
    re.compile(r"/bank/linjer/\d+/sammensatt$"),
    re.compile(r"/bank/linjer/\d+/ehf/\d+$"),
    re.compile(r"/bank/linjer/\d+/mottak/\d+$"),
    re.compile(r"/mottak/epost/\d+/bokfor$"),
    re.compile(r"/peppol/innkommende/\d+/bokfor$"),
)

_SPESIFIKASJON_LABELS: dict[str, str] = {
    "uttak": "uttak",
    "tapPåKrav": "tap på krav",
    "justering": "justering",
    "tilbakeføringAvInngåendeMerverdiavgift": "tilbakeføring av inngående mva",
}


async def _describe_referenced_entities(
    db: AsyncSession,
    company: Company,
    refs: BookingRefs,
    *,
    include_accounts: bool = False,
) -> list[str]:
    """Render concise Norwegian target lines for referenced parties, projects, dims, accounts."""
    lines: list[str] = []
    if refs.party_ids:
        party_map = {
            p.id: p.name
            for p in await db.scalars(
                select(Party).where(Party.company_id == company.id, Party.id.in_(refs.party_ids))
            )
        }
        names: list[str] = []
        missing = 0
        for pid in refs.party_ids:
            if (name := party_map.get(pid)) is not None:
                names.append(name)
            else:
                missing += 1
        if names:
            shown = ", ".join(names[:5])
            more = f" og {len(names) - 5} flere" if len(names) > 5 else ""
            miss_part = f" ({missing} ikke funnet)" if missing else ""
            lines.append(f"Motpart: {shown}{more}{miss_part}")
        elif missing:
            lines.append("Motparten finnes ikke i regnskapet")

    if refs.project_ids:
        proj_map = {
            pr.id: f"{pr.code} «{pr.name}»"
            for pr in await db.scalars(
                select(Project).where(
                    Project.company_id == company.id, Project.id.in_(refs.project_ids)
                )
            )
        }
        proj_names = [proj_map[pid] for pid in refs.project_ids if pid in proj_map]
        missing_p = len(refs.project_ids) - len(proj_names)
        if proj_names:
            shown = ", ".join(proj_names[:5])
            more = f" og {len(proj_names) - 5} flere" if len(proj_names) > 5 else ""
            lines.append(f"Prosjekt: {shown}{more}")
        elif missing_p:
            lines.append("Prosjektet finnes ikke i regnskapet")

    if refs.dimension_value_ids:
        dim_map = {
            dv.id: f"«{dv.description}»"
            for dv in await db.scalars(
                select(DimensionValue)
                .join(DimensionType, DimensionType.id == DimensionValue.dimension_type_id)
                .where(
                    DimensionType.company_id == company.id,
                    DimensionValue.id.in_(refs.dimension_value_ids),
                )
            )
        }
        dim_names = [dim_map[did] for did in refs.dimension_value_ids if did in dim_map]
        missing_d = len(refs.dimension_value_ids) - len(dim_names)
        if dim_names:
            shown = ", ".join(dim_names[:5])
            more = f" og {len(dim_names) - 5} flere" if len(dim_names) > 5 else ""
            lines.append(f"Dimensjon: {shown}{more}")
        elif missing_d:
            lines.append("Dimensjonsverdien finnes ikke i regnskapet")

    if include_accounts and refs.account_numbers:
        acct_map = {
            a.account_number: a.description
            for a in await db.scalars(
                select(Account).where(
                    Account.company_id == company.id,
                    Account.account_number.in_(refs.account_numbers),
                )
            )
        }
        acct_labels = [
            f"{num} ({acct_map[num]})" if num in acct_map else num
            for num in refs.account_numbers[:5]
        ]
        more_a = (
            f" og {len(refs.account_numbers) - 5} flere" if len(refs.account_numbers) > 5 else ""
        )
        lines.append(f"Konto: {', '.join(acct_labels)}{more_a}")
    return lines


async def describe_autopost_rule_patch(
    db: AsyncSession, company: Company, normalized_path: str, parsed: dict[str, Any]
) -> list[str]:
    """Describe newly patched account or dimension target on ``PATCH .../autopost/regler/{id}``."""
    if _AUTOPOST_RULE_ITEM_RE.search(normalized_path) is None or not parsed:
        return []
    parts: list[str] = []
    raw_acct = parsed.get("account_number")
    if isinstance(raw_acct, str) and raw_acct.strip():
        acct_no = raw_acct.strip()
        desc = await db.scalar(
            select(Account.description).where(
                Account.company_id == company.id, Account.account_number == acct_no
            )
        )
        parts.append(f"konto {acct_no} ({desc})" if desc else f"konto {acct_no}")
    dim_id = coerce_body_positive_int(parsed.get("dimension_value_id"))
    if dim_id is not None:
        dim_desc = await db.scalar(
            select(DimensionValue.description)
            .join(DimensionType, DimensionType.id == DimensionValue.dimension_type_id)
            .where(DimensionType.company_id == company.id, DimensionValue.id == dim_id)
        )
        parts.append(f"dimensjon «{dim_desc}»" if dim_desc else "ukjent dimensjon")
    if not parts:
        return []
    return [f"Oppdatert kontering: {', '.join(parts)}"]


def _manual_voucher_debit_total(voucher: dict[str, Any]) -> Decimal:
    total = Decimal("0.00")
    raw_lines = voucher.get("lines")
    if isinstance(raw_lines, list):
        for ln in raw_lines:
            if isinstance(ln, dict):
                dr = parse_body_decimal(ln.get("debit"))
                if dr is not None and dr > Decimal("0.00"):
                    total += dr
    return total


async def describe_booking_and_ledger_targets(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    form: str | None = None,
) -> list[str]:
    """Describe voucher-booking bodies and referenced master data in Norwegian Bokmål."""
    p = normalized_path
    if _AUTOPOST_RULE_ITEM_RE.search(p):
        return await describe_autopost_rule_patch(db, company, p, parsed)

    if p.endswith("/cashflow"):
        if not parsed:
            return []
        refs = extract_booking_refs(parsed, coerce_positive_int=coerce_body_positive_int)
        on = parse_body_date(parsed.get("occurred_on"))
        amt = parse_body_decimal(parsed.get("gross_amount"))
        desc = str(parsed.get("description") or "").strip()
        parts: list[str] = []
        if on is not None:
            parts.append(f"per {on:%d.%m.%Y}")
        head = f"Betaling {' '.join(parts)}".strip()
        if desc:
            head += f": {desc}"
        if amt is not None:
            head += f", {_kroner(amt)} kr"
        return [head] + await _describe_referenced_entities(
            db, company, refs, include_accounts=bool(refs.account_numbers)
        )

    if p.endswith("/cashflow/sammensatt"):
        if not parsed:
            return []
        refs = extract_booking_refs(parsed, coerce_positive_int=coerce_body_positive_int)
        on = parse_body_date(parsed.get("occurred_on"))
        desc = str(parsed.get("description") or "").strip()
        raw_lines = parsed.get("lines")
        cnt = len(raw_lines) if isinstance(raw_lines, list) else 0
        line_word = "linje" if cnt == 1 else "linjer"
        date_part = f" per {on:%d.%m.%Y}" if on is not None else ""
        desc_part = f": {desc}" if desc else ""
        head = f"Sammensatt bilag{date_part}{desc_part} ({cnt} {line_word})"
        return [head] + await _describe_referenced_entities(
            db, company, refs, include_accounts=bool(refs.account_numbers)
        )

    if p.endswith("/manuelt-bilag"):
        if not parsed:
            return []
        refs = extract_booking_refs(parsed, coerce_positive_int=coerce_body_positive_int)
        on = parse_body_date(parsed.get("occurred_on"))
        desc = str(parsed.get("description") or "").strip()
        raw_lines = parsed.get("lines")
        cnt = len(raw_lines) if isinstance(raw_lines, list) else 0
        total_dr = _manual_voucher_debit_total(parsed)
        date_part = f" per {on:%d.%m.%Y}" if on is not None else ""
        desc_part = f": {desc}" if desc else ""
        line_word = "linje" if cnt == 1 else "linjer"
        head = f"Manuelt bilag{date_part}{desc_part} ({cnt} {line_word}, {_kroner(total_dr)} kr)"
        return [head] + await _describe_referenced_entities(
            db, company, refs, include_accounts=True
        )

    if p.endswith("/manuelt-bilag/batch"):
        raw_vouchers = parsed.get("vouchers")
        if not isinstance(raw_vouchers, list) or not raw_vouchers:
            return []
        refs = extract_booking_refs(parsed, coerce_positive_int=coerce_body_positive_int)
        total_dr = sum(
            (_manual_voucher_debit_total(v) for v in raw_vouchers if isinstance(v, dict)),
            Decimal("0.00"),
        )
        cnt = len(raw_vouchers)
        head = f"Masseføring av {cnt} manuelle bilag (totalt {_kroner(total_dr)} kr)"
        return [head] + await _describe_referenced_entities(
            db, company, refs, include_accounts=True
        )

    if any(pat.search(p) is not None for pat in _PATH_BOOKING_RES):
        if not parsed and not form:
            return []
        refs = extract_booking_refs(parsed, form=form, coerce_positive_int=coerce_body_positive_int)
        return await _describe_referenced_entities(db, company, refs, include_accounts=False)

    if p.endswith("/mva/spesifikasjoner"):
        if not parsed:
            return []
        refs = extract_booking_refs(parsed, coerce_positive_int=coerce_body_positive_int)
        raw_spec = str(parsed.get("spesifikasjon") or "").strip()
        spec_label = _SPESIFIKASJON_LABELS.get(raw_spec, raw_spec or "justering")
        on = parse_body_date(parsed.get("occurred_on"))
        amt = parse_body_decimal(parsed.get("amount"))
        date_part = f" per {on:%d.%m.%Y}" if on is not None else ""
        amt_part = f", {_kroner(amt)} kr" if amt is not None else ""
        head = f"MVA-justering ({spec_label}){date_part}{amt_part}"
        return [head] + await _describe_referenced_entities(
            db, company, refs, include_accounts=bool(refs.account_numbers)
        )

    if p.endswith("/mva/terminflytting"):
        if not parsed:
            return []
        f_date = parse_body_date(parsed.get("from_date"))
        t_date = parse_body_date(parsed.get("to_date"))
        basis = parse_body_decimal(parsed.get("basis"))
        code = str(parsed.get("tax_code") or "").strip()
        dates = (
            f" fra {f_date:%d.%m.%Y} til {t_date:%d.%m.%Y}"
            if f_date is not None and t_date is not None
            else ""
        )
        details: list[str] = []
        if code:
            details.append(f"mva-kode {code}")
        if basis is not None:
            details.append(f"grunnlag {_kroner(basis)} kr")
        suffix = f" ({', '.join(details)})" if details else ""
        return [f"Terminflytting av mva{dates}{suffix}"]

    if p.endswith("/mva/omsetning-kode6"):
        if not parsed:
            return []
        on = parse_body_date(parsed.get("occurred_on"))
        amt = parse_body_decimal(parsed.get("amount"))
        date_part = f" per {on:%d.%m.%Y}" if on is not None else ""
        amt_part = f" ({_kroner(amt)} kr)" if amt is not None else ""
        return [f"Omklassifisering av omsetning til mva-kode 6{date_part}{amt_part}"]

    if p.endswith("/utvidet/mva/forholdsmessig/bokfor"):
        if not parsed:
            return []
        refs = extract_booking_refs(parsed, coerce_positive_int=coerce_body_positive_int)
        on = parse_body_date(parsed.get("occurred_on"))
        gross = parse_body_decimal(parsed.get("gross_amount"))
        pct = parse_body_decimal(parsed.get("deductible_percent"))
        date_part = f" per {on:%d.%m.%Y}" if on is not None else ""
        details = []
        if gross is not None:
            details.append(f"{_kroner(gross)} kr")
        if pct is not None:
            details.append(f"{pct} % fradrag")
        suffix = f" ({', '.join(details)})" if details else ""
        head = f"Forholdsmessig mva-fradrag{date_part}{suffix}"
        return [head] + await _describe_referenced_entities(
            db, company, refs, include_accounts=False
        )

    if p.endswith("/utvidet/fiskeri/oppgjor/bokfor"):
        if not parsed:
            return []
        refs = extract_booking_refs(parsed, coerce_positive_int=coerce_body_positive_int)
        on = parse_body_date(parsed.get("settlement_date"))
        org = str(parsed.get("sales_org_name") or "").strip()
        gross = parse_body_decimal(parsed.get("gross_catch_ex_vat"))
        org_part = f" fra {org}" if org else ""
        date_part = f" per {on:%d.%m.%Y}" if on is not None else ""
        amt_part = f" ({_kroner(gross)} kr eks. mva)" if gross is not None else ""
        head = f"Fiskerioppgjør{org_part}{date_part}{amt_part}"
        return [head] + await _describe_referenced_entities(
            db, company, refs, include_accounts=False
        )

    if p.endswith("/verdipapirer/overforing"):
        if not parsed:
            return []
        on = parse_body_date(parsed.get("occurred_on"))
        amt = parse_body_decimal(parsed.get("amount"))
        from_a = str(parsed.get("from_account") or "").strip()
        to_a = str(parsed.get("to_account") or "").strip()
        acct_nums = tuple(sorted({a for a in (from_a, to_a) if a}))
        acct_map = (
            {
                a.account_number: a.description
                for a in await db.scalars(
                    select(Account).where(
                        Account.company_id == company.id, Account.account_number.in_(acct_nums)
                    )
                )
            }
            if acct_nums
            else {}
        )
        from_lbl = f"{from_a} ({acct_map[from_a]})" if from_a in acct_map else from_a
        to_lbl = f"{to_a} ({acct_map[to_a]})" if to_a in acct_map else to_a
        date_part = f" per {on:%d.%m.%Y}" if on is not None else ""
        amt_part = f", {_kroner(amt)} kr" if amt is not None else ""
        return [f"Kontooverføring{date_part} fra konto {from_lbl} til konto {to_lbl}{amt_part}"]

    if p.endswith("/oppgjor/betaling/bokfor"):
        if not parsed:
            return []
        prov = str(parsed.get("provider") or "").strip().capitalize() or "betalingstjeneste"
        ref = str(parsed.get("settlement_reference") or "").strip()
        on = parse_body_date(parsed.get("settlement_date"))
        gross = parse_body_decimal(parsed.get("gross_sales"))
        ref_part = f", ref. {ref}" if ref else ""
        date_part = f" per {on:%d.%m.%Y}" if on is not None else ""
        amt_part = f" ({_kroner(gross)} kr)" if gross is not None else ""
        return [f"Betalingsoppgjør ({prov}{ref_part}){date_part}{amt_part}"]

    if p.endswith("/oppgjor/dagsoppgjor"):
        if not parsed:
            return []
        on = parse_body_date(parsed.get("settlement_date"))
        z_num = str(parsed.get("z_number") or "").strip()
        raw_sales = parsed.get("sales_lines")
        sales_total = Decimal("0.00")
        has_sales = False
        if isinstance(raw_sales, list):
            for ln in raw_sales:
                if isinstance(ln, dict):
                    ga = parse_body_decimal(ln.get("gross_amount"))
                    if ga is not None:
                        sales_total += ga
                        has_sales = True
        z_part = f" (Z-rapport {z_num})" if z_num else " (Z-rapport)"
        date_part = f" per {on:%d.%m.%Y}" if on is not None else ""
        amt_part = f" ({_kroner(sales_total)} kr)" if has_sales else ""
        return [f"Dagsoppgjør{z_part}{date_part}{amt_part}"]

    if p.endswith("/avstemming/forskuddsskatt"):
        if not parsed:
            return []
        year = coerce_body_int(parsed.get("income_year"))
        on = parse_body_date(parsed.get("payment_date"))
        amt = parse_body_decimal(parsed.get("amount"))
        is_preview = bool(coerce_body_bool(parsed.get("preview_only")))
        year_part = f" for inntektsåret {year}" if year is not None else ""
        date_part = f" per {on:%d.%m.%Y}" if on is not None else ""
        details = []
        if amt is not None:
            details.append(f"{_kroner(amt)} kr")
        if is_preview:
            details.append("forhåndsvisning")
        suffix = f" ({', '.join(details)})" if details else ""
        return [f"Forskuddsskatt{year_part}{date_part}{suffix}"]

    return []
