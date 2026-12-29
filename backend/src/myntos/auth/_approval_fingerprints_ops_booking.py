"""TOCTOU snapshotters for autopost-rule patches and core voucher-booking ``key_post`` routes.

Companion module to :mod:`myntos.auth._approval_fingerprints_ops` keeping every
auth module well below the file-size cap while closing remaining TOCTOU gaps on:

- ``PATCH .../autopost/regler/{rule_id}`` (``always_approve=True``): snapshots
  the rule's effective target ``Account``, ``DimensionValue``, and
  ``AutopostSettings`` matching ``POST .../autopost/regler``.
- Core immutable voucher posting and correction routes (``POST/PUT /cashflow``,
  ``POST/PUT /cashflow/sammensatt``, ``POST/PUT /manuelt-bilag``,
  ``POST /manuelt-bilag/batch``, ``POST /bank/linjer/{id}/{bilag,bilag-med-vedlegg,
  ehf/{id},mottak/{id},sammensatt}``, ``POST /mottak/epost/{id}/bokfor``,
  ``POST /peppol/innkommende/{id}/bokfor``): snapshots only the exact
  body/form-referenced ``Party``, ``Project``, ``DimensionValue``, and
  ``Account`` rows plus ``company_vat`` (zero false positives on unrelated
  company master data).
- Remaining standalone ``key_post`` routes: ``/mva/spesifikasjoner``,
  ``/mva/terminflytting``, ``/mva/omsetning-kode6``,
  ``/utvidet/mva/forholdsmessig/bokfor``, ``/utvidet/fiskeri/oppgjor/bokfor``,
  ``/verdipapirer/overforing``, ``/oppgjor/betaling/bokfor``,
  ``/oppgjor/dagsoppgjor``, and ``/avstemming/forskuddsskatt``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth._approval_fingerprints_ops_payroll import (
    opt_str as _str,
)
from myntos.auth._approval_fingerprints_ops_payroll import (
    parse_body_date,
    parse_body_decimal,
)
from myntos.domain.avstemming import skatt_booking
from myntos.domain.ledger.models import (
    Account,
    Company,
    DimensionType,
    DimensionValue,
    Party,
)
from myntos.domain.ledger.posting import ZERO
from myntos.domain.mottak.autopost_models import AutopostSettings, SupplierCodingRule
from myntos.domain.mva import adjustments as mva_adjustments
from myntos.domain.mva import naering as mva_naering
from myntos.domain.mva.codes import Spesifikasjon
from myntos.domain.oppgjor import settlement as oppgjor_settlement
from myntos.domain.oppgjor import zreport as oppgjor_zreport
from myntos.domain.oppgjor.parsers import PaymentProvider
from myntos.domain.timer.models import Project

CoerceIntFn = Callable[[Any], int | None]
CoerceBoolFn = Callable[[Any], bool | None]
JsonSafeFn = Callable[[Any], Any]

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

_SINGLE_ACCOUNT_FIELDS: tuple[str, ...] = (
    "account_number",
    "payment_account_number",
    "cost_account_number",
    "contra_account_number",
    "income_account_number",
    "bank_account_number",
    "from_account",
    "to_account",
    "income_account",
    "payout_account",
    "fee_account",
)


@dataclass(frozen=True)
class BookingRefs:
    """Distinct entity IDs and account numbers referenced by a booking payload."""

    party_ids: tuple[int, ...]
    project_ids: tuple[int, ...]
    dimension_value_ids: tuple[int, ...]
    account_numbers: tuple[str, ...]

    @property
    def is_empty(self) -> bool:
        return not (
            self.party_ids or self.project_ids or self.dimension_value_ids or self.account_numbers
        )


def _company_vat_state(company: Company) -> dict[str, Any]:
    return {
        "vat_registered": bool(company.vat_registered),
        "vat_registered_from": _str(company.vat_registered_from),
        "vat_registered_until": _str(company.vat_registered_until),
    }


def _parse_form_dim_ids(raw: Any, coerce_positive_int: CoerceIntFn) -> list[int]:
    """Parse ``dimension_value_ids`` from multipart form JSON array or comma-separated text."""
    values: list[Any] = raw if isinstance(raw, list) else [raw]
    out: list[int] = []
    for item in values:
        if isinstance(item, int):
            cid = coerce_positive_int(item)
            if cid is not None:
                out.append(cid)
            continue
        if not isinstance(item, str):
            continue
        stripped = item.strip()
        if not stripped:
            continue
        if stripped.startswith("["):
            try:
                loaded = json.loads(stripped)
            except (ValueError, TypeError):
                loaded = None
            if isinstance(loaded, list):
                for elem in loaded:
                    cid = coerce_positive_int(elem)
                    if cid is not None:
                        out.append(cid)
                continue
        for part in stripped.split(","):
            cid = coerce_positive_int(part.strip())
            if cid is not None:
                out.append(cid)
    return out


def extract_booking_refs(
    parsed: dict[str, Any],
    *,
    form: str | None = None,
    coerce_positive_int: CoerceIntFn,
) -> BookingRefs:
    """Extract deduplicated party, project, dimension, and account references from body/form."""
    party_ids: list[int] = []
    project_ids: list[int] = []
    dim_ids: list[int] = []
    accounts: list[str] = []

    def _add_unique_int(target: list[int], raw: Any) -> None:
        cid = coerce_positive_int(raw)
        if cid is not None and cid not in target:
            target.append(cid)

    def _add_unique_acct(raw: Any) -> None:
        if isinstance(raw, str):
            cleaned = raw.strip()
            if cleaned and cleaned not in accounts:
                accounts.append(cleaned)

    def _scan_dict(obj: dict[str, Any]) -> None:
        _add_unique_int(party_ids, obj.get("party_id"))
        _add_unique_int(project_ids, obj.get("project_id"))
        _add_unique_int(dim_ids, obj.get("dimension_value_id"))
        raw_dims = obj.get("dimension_value_ids")
        if isinstance(raw_dims, list):
            for raw_d in raw_dims:
                _add_unique_int(dim_ids, raw_d)
        elif isinstance(raw_dims, str):
            for parsed_d in _parse_form_dim_ids(raw_dims, coerce_positive_int):
                if parsed_d not in dim_ids:
                    dim_ids.append(parsed_d)
        for field_name in _SINGLE_ACCOUNT_FIELDS:
            _add_unique_acct(obj.get(field_name))

    _scan_dict(parsed)
    for list_key in ("lines", "sales_lines", "payment_lines", "deductions"):
        raw_items = parsed.get(list_key)
        if isinstance(raw_items, list):
            for entry in raw_items:
                if isinstance(entry, dict):
                    _scan_dict(entry)
    raw_vouchers = parsed.get("vouchers")
    if isinstance(raw_vouchers, list):
        for voucher in raw_vouchers:
            if not isinstance(voucher, dict):
                continue
            _scan_dict(voucher)
            v_lines = voucher.get("lines")
            if isinstance(v_lines, list):
                for line in v_lines:
                    if isinstance(line, dict):
                        _scan_dict(line)

    if form:
        try:
            parsed_form = json.loads(form)
        except (ValueError, TypeError):
            parsed_form = None
        if isinstance(parsed_form, dict):
            for key_name, bucket in (("party_id", party_ids), ("project_id", project_ids)):
                raw_val = parsed_form.get(key_name)
                last_val = raw_val[-1] if isinstance(raw_val, list) and raw_val else raw_val
                _add_unique_int(bucket, last_val)
            raw_acct = parsed_form.get("account_number")
            last_acct = raw_acct[-1] if isinstance(raw_acct, list) and raw_acct else raw_acct
            _add_unique_acct(last_acct)
            if "dimension_value_ids" in parsed_form:
                for parsed_d in _parse_form_dim_ids(
                    parsed_form["dimension_value_ids"], coerce_positive_int
                ):
                    if parsed_d not in dim_ids:
                        dim_ids.append(parsed_d)

    return BookingRefs(
        party_ids=tuple(sorted(party_ids)),
        project_ids=tuple(sorted(project_ids)),
        dimension_value_ids=tuple(sorted(dim_ids)),
        account_numbers=tuple(sorted(accounts)),
    )


async def _snap_parties(
    db: AsyncSession, company: Company, party_ids: tuple[int, ...]
) -> list[dict[str, Any]]:
    if not party_ids:
        return []
    rows = {
        p.id: p
        for p in await db.scalars(
            select(Party).where(Party.company_id == company.id, Party.id.in_(party_ids))
        )
    }
    return [
        (
            {
                "id": p.id,
                "party_type": p.party_type.value,
                "party_id": p.party_id,
                "name": p.name,
                "orgnr": p.orgnr,
                "balance_account_id": p.balance_account_id,
            }
            if (p := rows.get(pid)) is not None
            else {"id": pid, "missing": True}
        )
        for pid in party_ids
    ]


async def _snap_projects(
    db: AsyncSession, company: Company, project_ids: tuple[int, ...]
) -> list[dict[str, Any]]:
    if not project_ids:
        return []
    rows = {
        pr.id: pr
        for pr in await db.scalars(
            select(Project).where(Project.company_id == company.id, Project.id.in_(project_ids))
        )
    }
    return [
        (
            {
                "id": pr.id,
                "code": pr.code,
                "name": pr.name,
                "party_id": pr.party_id,
                "dimension_value_id": pr.dimension_value_id,
                "active": bool(pr.active),
            }
            if (pr := rows.get(pid)) is not None
            else {"id": pid, "missing": True}
        )
        for pid in project_ids
    ]


async def _snap_dimensions(
    db: AsyncSession, company: Company, dim_ids: tuple[int, ...]
) -> list[dict[str, Any]]:
    if not dim_ids:
        return []
    rows = {
        dv.id: dv
        for dv in await db.scalars(
            select(DimensionValue)
            .join(DimensionType, DimensionType.id == DimensionValue.dimension_type_id)
            .where(DimensionType.company_id == company.id, DimensionValue.id.in_(dim_ids))
        )
    }
    return [
        (
            {
                "id": dv.id,
                "dimension_type_id": dv.dimension_type_id,
                "value": dv.value,
                "description": dv.description,
                "is_active": bool(dv.is_active),
            }
            if (dv := rows.get(did)) is not None
            else {"id": did, "missing": True}
        )
        for did in dim_ids
    ]


async def _snap_accounts(
    db: AsyncSession, company: Company, account_numbers: tuple[str, ...]
) -> list[dict[str, Any]]:
    if not account_numbers:
        return []
    rows = {
        a.account_number: a
        for a in await db.scalars(
            select(Account).where(
                Account.company_id == company.id, Account.account_number.in_(account_numbers)
            )
        )
    }
    return [
        (
            {
                "id": a.id,
                "account_number": a.account_number,
                "description": a.description,
                "account_type": a.account_type.value,
                "is_active": bool(a.is_active),
                "is_bank_account": bool(a.is_bank_account),
            }
            if (a := rows.get(num)) is not None
            else {"account_number": num, "missing": True}
        )
        for num in account_numbers
    ]


async def _snap_refs_payload(
    db: AsyncSession, company: Company, refs: BookingRefs
) -> dict[str, Any]:
    return {
        "parties": await _snap_parties(db, company, refs.party_ids),
        "projects": await _snap_projects(db, company, refs.project_ids),
        "dimensions": await _snap_dimensions(db, company, refs.dimension_value_ids),
        "accounts": await _snap_accounts(db, company, refs.account_numbers),
    }


async def snap_autopost_rule_patch(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    coerce_positive_int: CoerceIntFn,
) -> list[dict[str, Any]]:
    """Snapshot effective target Account, DimensionValue, and AutopostSettings on rule PATCH."""
    match = _AUTOPOST_RULE_ITEM_RE.search(normalized_path)
    if match is None or not parsed:
        return []
    rule_pk = coerce_positive_int(match.group(1))
    if rule_pk is None:
        return []
    rule = await db.scalar(
        select(SupplierCodingRule).where(
            SupplierCodingRule.id == rule_pk, SupplierCodingRule.company_id == company.id
        )
    )
    raw_acct = parsed.get("account_number")
    acct_no = (
        raw_acct.strip()
        if isinstance(raw_acct, str) and raw_acct.strip()
        else (rule.account_number if rule is not None else "")
    )
    if "dimension_value_id" in parsed:
        dim_id = coerce_positive_int(parsed.get("dimension_value_id"))
    else:
        dim_id = rule.dimension_value_id if rule is not None else None
    acct_snaps = await _snap_accounts(db, company, (acct_no,) if acct_no else ())
    dim_snaps = await _snap_dimensions(db, company, (dim_id,) if dim_id is not None else ())
    cfg = await db.scalar(select(AutopostSettings).where(AutopostSettings.company_id == company.id))
    cfg_snap = (
        (bool(cfg.enabled), _str(cfg.max_auto_amount_nok), bool(cfg.require_supplier_rule))
        if cfg is not None
        else None
    )
    return [
        {
            "kind": "autopost_rule_patch_refs",
            "rule_id": rule_pk,
            "account": acct_snaps[0] if acct_snaps else None,
            "dimension_value": dim_snaps[0] if dim_snaps else None,
            "settings": cfg_snap,
        }
    ]


def _is_path_booking_route(normalized_path: str) -> bool:
    return any(pat.search(normalized_path) is not None for pat in _PATH_BOOKING_RES)


async def snap_booking_and_ledger_body(
    db: AsyncSession,
    company: Company,
    normalized_path: str,
    parsed: dict[str, Any],
    *,
    form: str | None = None,
    coerce_int: CoerceIntFn,
    coerce_positive_int: CoerceIntFn,
    coerce_bool: CoerceBoolFn,
    json_safe: JsonSafeFn,
    is_handled_error: Callable[[Exception], bool],
) -> list[dict[str, Any]]:
    """Snapshot referenced entities and statutory settings for voucher-booking routes."""
    p = normalized_path
    if _AUTOPOST_RULE_ITEM_RE.search(p):
        return await snap_autopost_rule_patch(
            db, company, p, parsed, coerce_positive_int=coerce_positive_int
        )

    if p.endswith(("/cashflow", "/cashflow/sammensatt", "/manuelt-bilag", "/manuelt-bilag/batch")):
        if not parsed:
            return []
        refs = extract_booking_refs(parsed, coerce_positive_int=coerce_positive_int)
        return [
            {
                "kind": "ledger_voucher_booking",
                "route": p.rsplit("/", 1)[-1],
                "company_vat": _company_vat_state(company),
                **(await _snap_refs_payload(db, company, refs)),
            }
        ]

    if _is_path_booking_route(p):
        if not parsed and not form:
            return []
        refs = extract_booking_refs(parsed, form=form, coerce_positive_int=coerce_positive_int)
        return [
            {
                "kind": "path_booking_body_refs",
                "company_vat": _company_vat_state(company),
                **(await _snap_refs_payload(db, company, refs)),
            }
        ]

    if p.endswith("/mva/spesifikasjoner"):
        if not parsed:
            return []
        raw_spec = str(parsed.get("spesifikasjon") or "").strip()
        default_acct: str | None = None
        try:
            default_acct = mva_adjustments.DEFAULT_ACCOUNTS.get(Spesifikasjon(raw_spec))
        except ValueError:
            default_acct = None
        refs = extract_booking_refs(parsed, coerce_positive_int=coerce_positive_int)
        acct_list = list(refs.account_numbers)
        if not acct_list and default_acct is not None:
            acct_list.append(default_acct)
        effective_refs = BookingRefs(
            party_ids=refs.party_ids,
            project_ids=refs.project_ids,
            dimension_value_ids=refs.dimension_value_ids,
            account_numbers=tuple(sorted(acct_list)),
        )
        return [
            {
                "kind": "mva_spesifikasjon_post",
                "company_vat": _company_vat_state(company),
                **(await _snap_refs_payload(db, company, effective_refs)),
            }
        ]

    if p.endswith(("/mva/terminflytting", "/mva/omsetning-kode6")):
        if not parsed:
            return []
        refs = extract_booking_refs(parsed, coerce_positive_int=coerce_positive_int)
        setup_snap: dict[str, Any] | None = None
        if p.endswith("/mva/terminflytting"):
            try:
                setup = await mva_naering.load(db, company)
                setup_snap = {
                    "is_split": bool(setup.is_split),
                    "main_category": setup.main.category.value,
                    "main_period_type": setup.main.period_type.value,
                    "second_category": setup.second.category.value if setup.second else None,
                    "second_period_type": setup.second.period_type.value if setup.second else None,
                }
            except Exception as exc:
                if not is_handled_error(exc):
                    raise
                setup_snap = {"error": type(exc).__name__}
        return [
            {
                "kind": "mva_terminflytting"
                if p.endswith("/mva/terminflytting")
                else "mva_omsetning_kode6",
                "company_vat": _company_vat_state(company),
                "mva_setup": setup_snap,
                **(await _snap_refs_payload(db, company, refs)),
            }
        ]

    if p.endswith(("/utvidet/mva/forholdsmessig/bokfor", "/utvidet/fiskeri/oppgjor/bokfor")):
        if not parsed:
            return []
        refs = extract_booking_refs(parsed, coerce_positive_int=coerce_positive_int)
        return [
            {
                "kind": "proportional_vat_book"
                if p.endswith("/forholdsmessig/bokfor")
                else "fishing_settlement_book",
                "company_vat": _company_vat_state(company),
                **(await _snap_refs_payload(db, company, refs)),
            }
        ]

    if p.endswith("/verdipapirer/overforing"):
        if not parsed:
            return []
        refs = extract_booking_refs(parsed, coerce_positive_int=coerce_positive_int)
        accts = list(refs.account_numbers)
        fee = parse_body_decimal(parsed.get("fee_amount"))
        if fee is not None and fee > ZERO and "7770" not in accts:
            accts.append("7770")
        return [
            {
                "kind": "verdipapir_account_transfer",
                "accounts": await _snap_accounts(db, company, tuple(sorted(accts))),
            }
        ]

    if p.endswith("/oppgjor/betaling/bokfor"):
        if not parsed:
            return []
        refs = extract_booking_refs(parsed, coerce_positive_int=coerce_positive_int)
        dup_id: int | None = None
        raw_prov = str(parsed.get("provider") or "").strip().lower()
        raw_ref = str(parsed.get("settlement_reference") or "").strip()
        s_date = parse_body_date(parsed.get("settlement_date"))
        if raw_prov and raw_ref and s_date is not None:
            try:
                existing = await oppgjor_settlement._find_standing_duplicate_settlement(
                    db,
                    company=company,
                    provider=PaymentProvider(raw_prov),
                    reference=raw_ref,
                    settlement_date=s_date,
                    lock_journal=False,
                )
                dup_id = existing.id if existing is not None else None
            except ValueError:
                dup_id = None
        return [
            {
                "kind": "oppgjor_payment_settlement",
                "company_vat": _company_vat_state(company),
                "existing_duplicate_voucher_id": dup_id,
                "accounts": await _snap_accounts(db, company, refs.account_numbers),
            }
        ]

    if p.endswith("/oppgjor/dagsoppgjor"):
        if not parsed:
            return []
        refs = extract_booking_refs(parsed, coerce_positive_int=coerce_positive_int)
        dup_id = None
        s_date = parse_body_date(parsed.get("settlement_date"))
        raw_z = parsed.get("z_number")
        z_num = raw_z.strip() if isinstance(raw_z, str) and raw_z.strip() else None
        if s_date is not None:
            est_total = ZERO
            raw_pay = parsed.get("payment_lines")
            if isinstance(raw_pay, list):
                for item in raw_pay:
                    if isinstance(item, dict):
                        val = parse_body_decimal(item.get("amount"))
                        if val is not None and val > ZERO:
                            est_total += val
            existing = await oppgjor_zreport._find_standing_duplicate_z_report(
                db,
                company=company,
                settlement_date=s_date,
                z_number=z_num,
                total_debit=est_total,
                lock_journal=False,
            )
            dup_id = existing.id if existing is not None else None
        return [
            {
                "kind": "oppgjor_zreport",
                "company_vat": _company_vat_state(company),
                "existing_duplicate_voucher_id": dup_id,
                "accounts": await _snap_accounts(db, company, refs.account_numbers),
            }
        ]

    if p.endswith("/avstemming/forskuddsskatt"):
        if not parsed or coerce_bool(parsed.get("preview_only")):
            return []
        income_year = coerce_int(parsed.get("income_year"))
        pay_date = parse_body_date(parsed.get("payment_date"))
        amount = parse_body_decimal(parsed.get("amount"))
        term = coerce_int(parsed.get("term"))
        desc = parsed.get("description") if isinstance(parsed.get("description"), str) else None
        if income_year is None or pay_date is None or amount is None:
            return [
                {
                    "kind": "forskuddsskatt",
                    "invalid_payload": True,
                    "raw_income_year": _str(parsed.get("income_year")),
                }
            ]
        try:
            plan = await skatt_booking.preview_forskuddsskatt(
                db,
                company=company,
                income_year=income_year,
                payment_date=pay_date,
                amount=amount,
                term=term,
                description=desc,
            )
            plan_accts = tuple(sorted({ln.account_number for ln in plan.lines}))
            return [
                {
                    "kind": "forskuddsskatt",
                    "plan": json_safe(plan),
                    "accounts": await _snap_accounts(db, company, plan_accts),
                }
            ]
        except Exception as exc:
            if not (isinstance(exc, LookupError) or is_handled_error(exc)):
                raise
            return [
                {
                    "kind": "forskuddsskatt",
                    "income_year": income_year,
                    "payment_date": _str(pay_date),
                    "error": type(exc).__name__,
                }
            ]

    return []
