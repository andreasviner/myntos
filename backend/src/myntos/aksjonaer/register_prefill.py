"""Derive RF-1086 prefill suggestions from Brønnøysundregistrene (Enhetsregisteret).

Skatteetaten's RF-1086 prefill API (``GET /prefill/{year}/{orgnr}``) only returns
data for companies that filed RF-1086 in a prior year; newly founded companies
receive HTTP 404. Brønnøysundregistrene's open Enhetsregisteret API, however,
already holds three verified facts for every registered AS/ASA:

- ``kapital.belop`` and ``kapital.antallAksjer`` (registered total share capital
  and total share count, from which par value ``pålydende`` is derived with
  exact :class:`decimal.Decimal` arithmetic).
- ``stiftelsesdato`` (founding date, which determines whether the company starts
  the chosen income year with zero opening balances and a ``stiftelse`` event,
  or with opening balances carried from ``year - 1``).
- Active board and management roles (``STYR`` and ``DAGL``, names only without
  birth dates, per :mod:`myntos.integrations.brreg`).

Neither Enhetsregisteret nor Foretaksregisteret stores shareholders, per-class
splits, paid-in share premium (``overkurs``), or 11-digit national IDs. Register
over reelle rettighetshavere (RRH) only reports >25 % ownership intervals and is
restricted by hvitvaskingsloven to AML-obligated entities and public agencies.
Therefore this module produces transparent suggestions (and optionally creates
the default ``01 Ordinære aksjer`` share class) without ever guessing who owns
shares or what share split applies.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

from myntos.aksjonaer._bounds import MAX_DB_BIGINT, MAX_DB_PER_SHARE

TWO_DEC = Decimal("0.01")
SIX_DEC = Decimal("0.000001")
ZERO = Decimal("0.00")

# Leadership role priority: board chair and daglig leder first, excluding
# external roles (revisor, regnskapsfører, observatør, signatur/prokura).
_ROLE_PRIORITY: dict[tuple[str, str], int] = {
    ("STYR", "LEDE"): 0,
    ("DAGL", "DAGL"): 1,
    ("STYR", "NEST"): 2,
    ("STYR", "MEDL"): 3,
    ("STYR", "VARA"): 4,
}


@dataclass(frozen=True)
class RegisterRoleCandidate:
    """One active board member or daglig leder from Enhetsregisteret."""

    name: str
    role_code: str
    role_description: str
    group: str
    orgnr: str | None
    kind: Literal["person", "selskap"]


@dataclass(frozen=True)
class RegisterPrefill:
    """Structured RF-1086 prefill facts derived from Enhetsregisteret."""

    fetched_at: datetime
    established_on: date | None
    registered_in_foretaksregisteret_on: date | None
    share_capital: Decimal | None
    currency: str | None
    shares: int | None
    par_value: Decimal | None
    par_value_exact: bool
    newly_founded_in_year: bool
    role_candidates: tuple[RegisterRoleCandidate, ...]


def _parse_iso_date(raw: Any) -> date | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return date.fromisoformat(cleaned[:10])
    except ValueError:
        return None


def _parse_money(raw: Any) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, Decimal):
        val = raw
    elif isinstance(raw, int | float | str):
        text = str(raw).strip().replace(",", ".")
        if not text:
            return None
        try:
            val = Decimal(text)
        except InvalidOperation:
            return None
    else:
        return None
    if not val.is_finite() or val <= ZERO or val.adjusted() >= 18:
        return None
    try:
        return val.quantize(TWO_DEC, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None


def _clean_par_value(value: Decimal) -> Decimal:
    """Trim trailing fractional zeros beyond 2 decimal places."""
    text = format(value, "f")
    if "." not in text:
        return value.quantize(TWO_DEC)
    whole, frac = text.split(".", 1)
    trimmed = frac.rstrip("0")
    if len(trimmed) < 2:
        trimmed = frac[:2].ljust(2, "0")
    return Decimal(f"{whole}.{trimmed}")


def _extract_role_candidates(
    roles: Sequence[Mapping[str, Any]],
) -> tuple[RegisterRoleCandidate, ...]:
    """Extract deduplicated STYR/DAGL candidates in deterministic leadership order."""
    grouped: dict[tuple[str, str | None], tuple[int, str, str, str, list[str], str | None]] = {}
    for entry in roles:
        if not isinstance(entry, Mapping):
            continue
        group = str(entry.get("group") or "").strip().upper()
        code = str(entry.get("code") or "").strip().upper()
        priority = _ROLE_PRIORITY.get((group, code))
        if priority is None:
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        raw_orgnr = entry.get("orgnr")
        orgnr: str | None = None
        if isinstance(raw_orgnr, str):
            digits = "".join(ch for ch in raw_orgnr if ch.isdigit())
            if len(digits) == 9:
                orgnr = digits
        desc = str(entry.get("description") or code).strip()
        dedup_key = (name.casefold(), orgnr)
        existing = grouped.get(dedup_key)
        if existing is None:
            grouped[dedup_key] = (priority, name, code, group, [desc], orgnr)
        else:
            prev_prio, _prev_name, _prev_code, _prev_group, descs, prev_orgnr = existing
            if desc and desc not in descs:
                descs.append(desc)
            if priority < prev_prio:
                grouped[dedup_key] = (priority, name, code, group, descs, prev_orgnr)

    ordered = sorted(grouped.values(), key=lambda item: (item[0], item[1].casefold()))
    return tuple(
        RegisterRoleCandidate(
            name=name,
            role_code=code,
            role_description=", ".join(descs),
            group=group,
            orgnr=orgnr,
            kind="selskap" if orgnr is not None else "person",
        )
        for _, name, code, group, descs, orgnr in ordered
    )


def build_register_prefill(
    *,
    unit: Mapping[str, Any],
    roles: Sequence[Mapping[str, Any]],
    fetched_at: datetime,
    year: int,
) -> RegisterPrefill:
    """Compute structured RF-1086 prefill suggestions from a register snapshot."""
    ts = fetched_at if fetched_at.tzinfo is not None else fetched_at.replace(tzinfo=UTC)
    established_on = _parse_iso_date(unit.get("established_on"))
    foretaks_on = _parse_iso_date(unit.get("registered_in_foretaksregisteret_on"))

    share_capital: Decimal | None = None
    currency: str | None = None
    shares: int | None = None
    par_value: Decimal | None = None
    par_value_exact = False

    capital = unit.get("capital")
    if isinstance(capital, Mapping):
        share_capital = _parse_money(capital.get("amount"))
        raw_currency = capital.get("currency")
        if isinstance(raw_currency, str) and raw_currency.strip():
            currency = raw_currency.strip().upper()
        elif share_capital is not None:
            currency = "NOK"
        raw_shares = capital.get("shares")
        if (
            isinstance(raw_shares, int)
            and not isinstance(raw_shares, bool)
            and 0 < raw_shares <= MAX_DB_BIGINT
        ):
            shares = raw_shares

    if share_capital is not None and shares is not None and shares > 0:
        try:
            par_q6 = (share_capital / Decimal(shares)).quantize(SIX_DEC, rounding=ROUND_HALF_UP)
            reconstructed = (par_q6 * Decimal(shares)).quantize(TWO_DEC, rounding=ROUND_HALF_UP)
        except InvalidOperation:
            par_value = None
            par_value_exact = False
        else:
            if par_q6 <= MAX_DB_PER_SHARE:
                par_value_exact = reconstructed == share_capital
                par_value = _clean_par_value(par_q6)

    newly_founded = established_on is not None and established_on.year == year
    candidates = _extract_role_candidates(roles)

    return RegisterPrefill(
        fetched_at=ts,
        established_on=established_on,
        registered_in_foretaksregisteret_on=foretaks_on,
        share_capital=share_capital,
        currency=currency,
        shares=shares,
        par_value=par_value,
        par_value_exact=par_value_exact,
        newly_founded_in_year=newly_founded,
        role_candidates=candidates,
    )
