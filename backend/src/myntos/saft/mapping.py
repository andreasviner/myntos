"""Source-to-target account mapping for SAF-T and multi-program ledger imports.

Norwegian accounting programs represent sub-accounts differently: Fiken uses
colon suffixes (``1920:01``, ``1920:02`` or ``1920:10001``, ``1920:10002``) for
separate bank accounts, loans and deposit accounts; Tripletex uses six- or
nine-digit codes for farm departments/products (``145120512``) or extra bank
accounts (``192010``). Myntos uses four-digit NS 4102 accounts.

This module is the single source of truth for:

1. **Default resolution** (:func:`target_account`, :func:`folds_into_vat_settlement`)
   and **guardrail locks** (:func:`locked_reason_for`): customer/supplier
   reskontro (``1500``/``2400``), VAT accounts (``270x``/``271x``/``2740``),
   and farm NIBIO dimension codes never lose their statutory structure.
2. **Smart bank sub-account proposals** (:func:`propose_bank_splits`): when an
   import has two or more active bank sub-accounts under ``1920``, ``1950`` or
   ``1960`` (such as Fiken's ``1920:01`` Nordea and ``1920:02`` DNB), Myntos
   automatically proposes distinct four-digit bank accounts (``1920``, ``1921``,
   ``1922``, …) marked ``is_bank_account=True`` so opening balances and all
   vouchers stay separated from day one without manual transfer vouchers.
3. **Validation** (:func:`validate_account_mappings`): enforces four-digit NS
   4102 numbers, balance-sheet vs. P&L class integrity, active targets, and
   bank-account eligibility before anything touches the ledger.
4. **Durable per-company memory** (:func:`load_company_mappings`,
   :func:`save_company_mappings`): persists confirmed mappings on posting so
   subsequent years' imports and parallel-run comparisons
   (:mod:`myntos.saft.compare`) stay consistent even when a company opened at
   zero or opened a second bank account mid-year.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.ledger import driftsgrener, kontoplan
from myntos.domain.ledger.chart import (
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
)
from myntos.domain.ledger.errors import AccountInUseError, InvalidAccountNumberError
from myntos.domain.ledger.models import Account, Company, CompanyBankAccount
from myntos.saft.errors import InvalidAccountMappingError
from myntos.saft.models import SaftAccountMapping
from myntos.saft.reader import SaftBalances, SourceAccount

ZERO = Decimal("0.00")
VAT_SETTLEMENT_ACCOUNT = "2740"
_VAT_GROUPING = ("kortsiktigGjeld", "2740")
_FOUR_DIGITS = re.compile(r"^([1-8]\d{3})", re.ASCII)
_FARM_ACCOUNT = re.compile(r"^\d{4}(\d{2})(\d{3})?$", re.ASCII)

#: Bank and deposit account bases that safely auto-split when multiple active
#: sub-accounts share the same four-digit prefix (e.g. Fiken 1920:01, 1920:02).
BANK_SPLIT_BASES: frozenset[str] = frozenset({"1920", "1950", "1960"})

#: Safe candidate pools per bank base so auto-allocation never spills into an
#: unrelated NS 4102 series (such as 1930/1940 or 2930 payroll).
_BANK_CANDIDATE_POOLS: dict[str, tuple[str, ...]] = {
    "1920": (*(str(n) for n in range(1921, 1930)), *(str(n) for n in range(1960, 1990))),
    "1950": tuple(str(n) for n in range(1951, 1960)),
    "1960": tuple(str(n) for n in range(1961, 1990)),
}

_PRIMARY_BANK_HINTS = ("driftskonto", "brukskonto", "hovedkonto", "bedriftskonto")
_SECONDARY_BANK_HINTS = (
    "sparekonto",
    "skattetrekk",
    "buffer",
    "depositum",
    "valuta",
    "høyrente",
    "hoyrente",
)


@dataclass(frozen=True)
class AccountMappingChoice:
    """How one source account id maps into Myntos's four-digit NS 4102 chart."""

    target_number: str
    description: str | None = None
    is_bank_account: bool | None = None
    #: True when proposed automatically for colliding bank sub-accounts.
    auto_split: bool = False


@dataclass(frozen=True)
class SourceAccountSummary:
    """One active source account across an import's files, with balances and mapping."""

    source_id: str
    description: str
    opening_balance: Decimal
    closing_balance: Decimal
    line_count: int
    default_target: str | None
    target_number: str
    target_description: str
    target_exists: bool
    is_bank_account: bool
    bank_account_number: str | None
    #: Shared four-digit default when 2+ active non-locked non-farm accounts collide.
    collision_group: str | None
    auto_split: bool
    #: ``"reskontro"``, ``"mva"``, ``"landbruk_dimensjon"``, or ``None``.
    locked_reason: str | None


def target_account(account_id: str) -> str | None:
    """The Myntos account a file's account id lands on by default: its first four digits."""
    cleaned = account_id.strip()
    if len(cleaned) >= 5 and cleaned.startswith("0") and cleaned[1:2] in "12345678":
        cleaned = cleaned[1:]
    found = _FOUR_DIGITS.match(cleaned)
    return found.group(1) if found is not None else None


def folds_into_vat_settlement(number: str | None, source: SourceAccount) -> bool:
    """Whether the opening balance puts this account's balance on 2740."""
    return number is not None and (
        number in {OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT}
        or (
            number != VAT_SETTLEMENT_ACCOUNT
            and (source.grouping_category, source.grouping_code) == _VAT_GROUPING
        )
    )


def vat_control_target(number: str | None, source: SourceAccount | None = None) -> str | None:
    """Control VAT account a VAT source account is locked to, or None if not a VAT account."""
    if number is None:
        return None
    if number.startswith("270"):
        return OUTPUT_VAT_ACCOUNT
    if number.startswith("271"):
        return INPUT_VAT_ACCOUNT
    if number == VAT_SETTLEMENT_ACCOUNT:
        return VAT_SETTLEMENT_ACCOUNT
    if source is not None and folds_into_vat_settlement(number, source):
        return VAT_SETTLEMENT_ACCOUNT
    return None


def locked_reason_for(
    source_id: str,
    source: SourceAccount | None = None,
    *,
    is_farm: bool = False,
) -> str | None:
    """Why a source account may not be remapped off its statutory target, or None if free."""
    default = target_account(source_id)
    if default is None:
        return None
    if default in {RECEIVABLES_ACCOUNT, PAYABLES_ACCOUNT}:
        return "reskontro"
    if vat_control_target(default, source) is not None:
        return "mva"
    if is_farm:
        matched = _FARM_ACCOUNT.match(source_id.strip())
        if matched is not None and matched.group(1) in driftsgrener.DEPARTMENT_NAMES:
            return "landbruk_dimensjon"
    return None


def clean_source_description(
    source_id: str, raw_description: str, *, fallback_prefix: str = "Konto"
) -> str:
    """Strip redundant leading source-account codes from a file's AccountDescription."""
    text = raw_description.strip()
    if text:
        prefix_re = re.compile(rf"^{re.escape(source_id.strip())}[\s:\-\u2013]+", re.IGNORECASE)
        stripped = prefix_re.sub("", text).strip()
        if stripped:
            text = stripped
    return (text or f"{fallback_prefix} {source_id}")[:255]


def bank_account_digits_for_source(
    source: SourceAccount, balances_list: Sequence[SaftBalances]
) -> str | None:
    """11-digit Norwegian bank account number tied to ``source`` via header or description."""
    for balances in balances_list:
        for detail in balances.bank_account_details:
            if (
                detail.gl_account_id
                and detail.gl_account_id.strip() == source.account_id
                and len(detail.account_number) == 11
            ):
                return detail.account_number
    desc_digits = re.sub(r"\D", "", source.description)
    if desc_digits:
        for balances in balances_list:
            for bank in balances.bank_accounts:
                if len(bank) == 11 and bank in desc_digits:
                    return bank
    return None


def header_bank_gl_ids(balances_list: Sequence[SaftBalances]) -> set[str]:
    """Every ``GeneralLedgerAccountID`` declared under ``Header/Company/BankAccount``."""
    return {
        detail.gl_account_id.strip()
        for balances in balances_list
        for detail in balances.bank_account_details
        if detail.gl_account_id and detail.gl_account_id.strip()
    }


def is_bank_series_target(number: str | None) -> bool:
    """Whether ``number`` sits in NS 4102 bank/deposit series (192x, 195x, 196x-198x)."""
    if number is None or len(number) != 4 or not (number.isascii() and number.isdigit()):
        return False
    return number.startswith(("192", "195")) or "1960" <= number <= "1989"


def _primary_sort_key(
    source: SourceAccount,
    base: str,
    bban: str | None,
    primary_bbans: set[str],
) -> tuple[int, int, int, str]:
    is_primary_bank = 0 if (bban is not None and bban in primary_bbans) else 1
    is_exact = 0 if source.account_id == base else 1
    lowered = source.description.lower()
    if any(hint in lowered for hint in _PRIMARY_BANK_HINTS):
        name_rank = 0
    elif any(hint in lowered for hint in _SECONDARY_BANK_HINTS):
        name_rank = 2
    else:
        name_rank = 1
    return (is_primary_bank, is_exact, name_rank, source.account_id)


def _candidate_pool(base: str) -> tuple[str, ...]:
    if base in _BANK_CANDIDATE_POOLS:
        return _BANK_CANDIDATE_POOLS[base]
    return tuple(f"{base[:3]}{digit}" for digit in range(1, 10) if f"{base[:3]}{digit}" != base)


def propose_bank_splits(
    all_balances: Sequence[SaftBalances],
    *,
    existing_accounts: Mapping[str, Account],
    company_bank_accounts: Sequence[CompanyBankAccount],
    saved_mappings: Mapping[str, AccountMappingChoice],
    is_farm: bool,
) -> dict[str, AccountMappingChoice]:
    """Propose separate four-digit bank accounts when 2+ active bank sub-accounts collide.

    Starts from the company's persisted ``saved_mappings`` and only fills in
    unmapped colliding bank sub-accounts (``1920:*``, ``1950:*``, ``1960:*``,
    or accounts linked by ``Header/Company/BankAccount/GeneralLedgerAccountID``).
    Single bank sub-accounts (e.g. a lone ``1920:10001``) stay on ``1920`` with
    no unnecessary extra account created.
    """
    proposed: dict[str, AccountMappingChoice] = dict(saved_mappings)
    by_id: dict[str, SourceAccount] = {}
    active_ids: set[str] = set()
    header_gl_ids = header_bank_gl_ids(all_balances)

    for balances in all_balances:
        for account in balances.accounts:
            by_id[account.account_id] = account
            # Fiken only exports colon-suffixed bank sub-accounts the company
            # actually holds, whereas Tripletex dumps ~2,400 unused template
            # accounts. Requiring non-zero balance, a colon suffix on a bank
            # series, or an explicit header link skips unused templates cleanly.
            default = target_account(account.account_id)
            if (
                account.opening != ZERO
                or account.closing != ZERO
                or account.account_id in header_gl_ids
                or (":" in account.account_id and default in BANK_SPLIT_BASES)
            ):
                active_ids.add(account.account_id)

    bank_groups: dict[str, list[SourceAccount]] = defaultdict(list)
    for source_id in sorted(active_ids):
        source = by_id[source_id]
        default = target_account(source_id)
        if default is None:
            continue
        if locked_reason_for(source_id, source, is_farm=is_farm) is not None:
            continue
        if default in BANK_SPLIT_BASES or (source_id in header_gl_ids and default[0] in ("1", "2")):
            bank_groups[default].append(source)

    primary_bbans = {b.account for b in company_bank_accounts if b.is_primary}
    bban_to_gl = {
        b.account: b.ledger_account_number for b in company_bank_accounts if b.ledger_account_number
    }

    taken_globally: set[str] = set(existing_accounts.keys()) | {
        choice.target_number for choice in proposed.values()
    }

    for base, sources in sorted(bank_groups.items()):
        if len(sources) < 2:
            continue

        group_used_targets: set[str] = set()
        remaining: list[tuple[SourceAccount, str | None]] = []
        for source in sources:
            if source.account_id in proposed:
                group_used_targets.add(proposed[source.account_id].target_number)
                continue
            bban = bank_account_digits_for_source(source, all_balances)
            # If the user already mapped this exact physical BBAN to a dedicated
            # GL account under Innstillinger for selskapet, honor that mapping.
            existing_gl = bban_to_gl.get(bban) if bban is not None else None
            if (
                existing_gl is not None
                and existing_gl not in group_used_targets
                and (
                    existing_gl not in existing_accounts or existing_accounts[existing_gl].is_active
                )
            ):
                proposed[source.account_id] = AccountMappingChoice(
                    target_number=existing_gl,
                    description=clean_source_description(
                        source.account_id, source.description, fallback_prefix="Bankkonto"
                    ),
                    is_bank_account=True,
                    auto_split=existing_gl != base,
                )
                group_used_targets.add(existing_gl)
                taken_globally.add(existing_gl)
                continue
            remaining.append((source, bban))

        if not remaining:
            continue

        remaining.sort(key=lambda pair: _primary_sort_key(pair[0], base, pair[1], primary_bbans))

        # Assign the primary sub-account to ``base`` if nothing in the group
        # already holds ``base``.
        if base not in group_used_targets:
            primary_source, _ = remaining.pop(0)
            group_used_targets.add(base)
            # No explicit override needed when landing on default ``base`` unless
            # it is outside 1920/1900 and needs bank marking; keeping it clean
            # leaves 1920's existing description untouched.
            if base not in kontoplan.PAYMENT_ACCOUNTS:
                proposed[primary_source.account_id] = AccountMappingChoice(
                    target_number=base,
                    description=clean_source_description(
                        primary_source.account_id,
                        primary_source.description,
                        fallback_prefix="Bankkonto",
                    ),
                    is_bank_account=True,
                    auto_split=False,
                )

        pool = _candidate_pool(base)
        for source, _ in remaining:
            slot = next(
                (
                    candidate
                    for candidate in pool
                    if candidate not in taken_globally and candidate not in group_used_targets
                ),
                None,
            )
            if slot is None:
                continue
            proposed[source.account_id] = AccountMappingChoice(
                target_number=slot,
                description=clean_source_description(
                    source.account_id, source.description, fallback_prefix="Bankkonto"
                ),
                is_bank_account=True,
                auto_split=True,
            )
            taken_globally.add(slot)
            group_used_targets.add(slot)

    return proposed


def _same_statement_side(source_default: str, target_number: str) -> bool:
    """Balance sheet (classes 1-2) and P&L (classes 3-8) may never cross-map."""
    return (source_default[0] in ("1", "2")) == (target_number[0] in ("1", "2"))


def _statutory_control_kind(target_number: str) -> str | None:
    """Return ``'reskontro'`` or ``'mva'`` if ``target_number`` is a statutory control account."""
    if target_number in {RECEIVABLES_ACCOUNT, PAYABLES_ACCOUNT}:
        return "reskontro"
    if target_number.startswith(("270", "271")) or target_number == VAT_SETTLEMENT_ACCOUNT:
        return "mva"
    return None


def validate_account_mappings(
    raw_entries: Sequence[tuple[str, str, str | None, bool | None]],
    *,
    existing_accounts: Mapping[str, Account],
    known_sources: Mapping[str, tuple[str | None, str | None]] | None = None,
    is_farm: bool = False,
) -> dict[str, AccountMappingChoice]:
    """Validate user-chosen account mappings and return a normalized dict.

    ``known_sources`` optionally maps ``source_id -> (default_target, locked_reason)``
    from the import's reviewed ``source_accounts``.
    """
    validated: dict[str, AccountMappingChoice] = {}
    new_target_descriptions: dict[str, str] = {}
    seen_sources: set[str] = set()

    for raw_source, raw_target, raw_desc, raw_is_bank in raw_entries:
        if "\x00" in raw_source or (raw_desc is not None and "\x00" in raw_desc):
            raise InvalidAccountMappingError("ugyldig kildekonto i kontokoblingen")
        source_id = raw_source.strip()
        if not source_id or len(source_id) > 64:
            raise InvalidAccountMappingError("ugyldig kildekonto i kontokoblingen")
        if source_id in seen_sources:
            raise InvalidAccountMappingError(
                f"kildekonto {source_id} er oppgitt flere ganger i kontokoblingen"
            )
        seen_sources.add(source_id)
        try:
            target = kontoplan.validate_number(raw_target)
        except InvalidAccountNumberError as error:
            raise InvalidAccountMappingError(f"konto {source_id}: {error}") from error

        default = target_account(source_id)
        locked = locked_reason_for(source_id, is_farm=is_farm)
        if known_sources is not None:
            if source_id not in known_sources:
                raise InvalidAccountMappingError(
                    f"kildekonto {source_id} finnes ikke i denne innlesingen"
                )
            known_default, known_locked = known_sources[source_id]
            default = known_default if known_default is not None else default
            locked = known_locked or locked

        if locked == "reskontro" and default is not None and target != default:
            raise InvalidAccountMappingError(
                f"konto {source_id} er reskontro og må føres på {default}"
            )
        if locked == "mva":
            required_vat = vat_control_target(default) or VAT_SETTLEMENT_ACCOUNT
            if target != required_vat:
                raise InvalidAccountMappingError(
                    f"konto {source_id} er en mva-konto og må føres på {required_vat}"
                )
        if locked == "landbruk_dimensjon" and default is not None and target != default:
            raise InvalidAccountMappingError(
                f"konto {source_id} har avdeling eller produkt i kontonummeret og må føres på "
                f"{default}"
            )
        if default is not None and not _same_statement_side(default, target):
            raise InvalidAccountMappingError(
                f"konto {source_id} kan ikke kobles til {target}: balansekontoer (klasse 1-2) "
                "og resultatkontoer (klasse 3-8) kan ikke blandes"
            )
        # Never allow ordinary source accounts to be mapped ONTO statutory control
        # accounts (1500/2400 reskontro, 270x/271x/2740 VAT) unless source_id itself
        # defaults to that control account.
        target_control = _statutory_control_kind(target)
        if target_control == "reskontro" and default != target:
            raise InvalidAccountMappingError(
                f"konto {source_id} kan ikke kobles til reskontrokonto {target}"
            )
        if target_control == "mva":
            allowed_vat = vat_control_target(default)
            if locked != "mva" and default != target and allowed_vat != target:
                raise InvalidAccountMappingError(
                    f"konto {source_id} kan ikke kobles til mva-konto {target}"
                )

        existing = existing_accounts.get(target)
        is_bank = raw_is_bank
        if existing is not None:
            if not existing.is_active:
                raise InvalidAccountMappingError(
                    f"konto {target} ({existing.description}) er deaktivert i kontoplanen. "
                    "Aktiver den under Kontoplan, eller velg et annet kontonummer"
                )
            if is_bank is True:
                try:
                    kontoplan.check_may_be_bank(existing)
                except (AccountInUseError, InvalidAccountNumberError) as error:
                    raise InvalidAccountMappingError(f"konto {target}: {error}") from error
        else:
            if is_bank is None and (
                is_bank_series_target(target)
                or (default in BANK_SPLIT_BASES and target[0] in ("1", "2"))
            ):
                is_bank = True
            if is_bank is True:
                if target in kontoplan.LOCKED_ACCOUNTS and target not in kontoplan.PAYMENT_ACCOUNTS:
                    raise InvalidAccountMappingError(
                        f"konto {target} brukes av Myntos til noe annet og kan ikke være "
                        "en bankkonto"
                    )
                if target[0] not in ("1", "2"):
                    raise InvalidAccountMappingError(
                        "bare en konto i klasse 1 (eiendeler) eller 2 (gjeld, som en "
                        "driftskreditt) kan være en bankkonto"
                    )

        cleaned_desc = (raw_desc or "").strip()[:255] or None
        if existing is None and cleaned_desc is not None:
            new_target_descriptions.setdefault(target, cleaned_desc)
            cleaned_desc = new_target_descriptions[target]

        # Omit pure no-op rows (target equals default, target exists, no bank flag override)
        # while still returning a dict (possibly {}) so explicit empty dicts override auto-split.
        is_noop = (
            default is not None
            and target == default
            and existing is not None
            and is_bank is not True
            and cleaned_desc is None
        )
        if is_noop:
            continue

        validated[source_id] = AccountMappingChoice(
            target_number=target,
            description=cleaned_desc if existing is None else None,
            is_bank_account=is_bank,
            auto_split=False,
        )

    return validated


def serialize_mappings(mappings: Mapping[str, AccountMappingChoice]) -> dict[str, dict[str, Any]]:
    """Serialize ``AccountMappingChoice`` entries for JSON/JSONB storage and API responses."""
    return {
        source_id: {
            "target_number": choice.target_number,
            "description": choice.description,
            "is_bank_account": choice.is_bank_account,
            "auto_split": choice.auto_split,
        }
        for source_id, choice in sorted(mappings.items())
    }


def parse_stored_mappings(
    raw: Mapping[str, Any] | None,
) -> dict[str, AccountMappingChoice] | None:
    """Deserialize ``SaftImport.account_mappings`` JSON back into typed choices."""
    if raw is None:
        return None
    parsed: dict[str, AccountMappingChoice] = {}
    for source_id, item in raw.items():
        if not isinstance(source_id, str) or "\x00" in source_id or not isinstance(item, Mapping):
            continue
        target = item.get("target_number")
        if not isinstance(target, str) or "\x00" in target or not target.strip():
            continue
        desc = item.get("description")
        clean_desc = (
            desc.replace("\x00", "").strip()[:255]
            if isinstance(desc, str) and desc.strip()
            else None
        )
        is_bank = item.get("is_bank_account")
        auto_split = bool(item.get("auto_split", False))
        parsed[source_id] = AccountMappingChoice(
            target_number=target.strip(),
            description=clean_desc or None,
            is_bank_account=bool(is_bank) if isinstance(is_bank, bool) else None,
            auto_split=auto_split,
        )
    return parsed


async def load_company_mappings(
    db: AsyncSession, company: Company
) -> dict[str, AccountMappingChoice]:
    """Load persisted source-to-target mappings for ``company``."""
    rows = await db.scalars(
        select(SaftAccountMapping).where(SaftAccountMapping.company_id == company.id)
    )
    return {
        row.source_account_id: AccountMappingChoice(
            target_number=row.target_account_number,
            description=row.description,
            is_bank_account=True if row.is_bank_account else None,
            auto_split=False,
        )
        for row in rows
    }


async def save_company_mappings(
    db: AsyncSession,
    company: Company,
    mappings: Mapping[str, AccountMappingChoice],
    *,
    source_ids_in_import: set[str],
    software: str | None = None,
) -> None:
    """Persist confirmed mappings for ``company`` inside the posting transaction.

    Stores every non-default target mapping (or explicit bank-marked mapping)
    so later years' imports and parallel-run comparisons apply the same routing.
    If the user remapped a previously saved source account back to its default,
    its stale row is removed.
    """
    existing = {
        row.source_account_id: row
        for row in await db.scalars(
            select(SaftAccountMapping).where(SaftAccountMapping.company_id == company.id)
        )
    }
    now = utc_now()
    safe_software = software.replace("\x00", "")[:255] if software else None
    keep_sources: set[str] = set()
    for source_id, choice in mappings.items():
        clean_source = source_id.replace("\x00", "").strip()[:64]
        if not clean_source:
            continue
        default = target_account(clean_source)
        if default == choice.target_number and not choice.is_bank_account:
            continue
        clean_desc = (
            choice.description.replace("\x00", "").strip()[:255] or None
            if choice.description is not None
            else None
        )
        keep_sources.add(clean_source)
        row = existing.get(clean_source)
        if row is None:
            db.add(
                SaftAccountMapping(
                    company_id=company.id,
                    source_account_id=clean_source,
                    target_account_number=choice.target_number,
                    description=clean_desc,
                    is_bank_account=bool(choice.is_bank_account),
                    source_software=safe_software,
                    updated_at=now,
                )
            )
        else:
            row.target_account_number = choice.target_number
            row.description = clean_desc
            row.is_bank_account = bool(choice.is_bank_account)
            if safe_software:
                row.source_software = safe_software
            row.updated_at = now

    for source_id, row in existing.items():
        if source_id in source_ids_in_import and source_id not in keep_sources:
            await db.delete(row)

    await db.flush()


def build_source_account_summaries(
    all_balances: Sequence[SaftBalances],
    *,
    line_counts: Mapping[str, int],
    effective_mappings: Mapping[str, AccountMappingChoice],
    existing_accounts: Mapping[str, Account],
    added_accounts: Mapping[str, tuple[str, bool]],
    bank_marked_targets: set[str],
    is_farm: bool,
) -> tuple[list[SourceAccountSummary], int]:
    """Summarize active source accounts across uploaded years and count unused ones.

    ``added_accounts`` maps ``number -> (description, is_bank_account)`` for
    accounts proposed/created by this move.
    """
    first_opening: dict[str, Decimal] = {}
    last_closing: dict[str, Decimal] = {}
    latest_source: dict[str, SourceAccount] = {}
    nonzero_any_year: set[str] = set()
    header_gl_ids = header_bank_gl_ids(all_balances)

    for year_index, balances in enumerate(all_balances):
        for account in balances.accounts:
            if year_index == 0:
                first_opening[account.account_id] = account.opening
            last_closing[account.account_id] = account.closing
            if account.description or account.account_id not in latest_source:
                latest_source[account.account_id] = account
            if account.opening != ZERO or account.closing != ZERO:
                nonzero_any_year.add(account.account_id)

    for source_id in line_counts:
        if source_id not in latest_source:
            latest_source[source_id] = SourceAccount(
                account_id=source_id,
                description="",
                grouping_category=None,
                grouping_code=None,
                opening=ZERO,
                closing=ZERO,
            )

    active_ids: list[str] = []
    unused_count = 0
    for source_id in sorted(latest_source):
        source = latest_source[source_id]
        default = target_account(source_id)
        is_active = (
            source_id in nonzero_any_year
            or line_counts.get(source_id, 0) > 0
            or source_id in effective_mappings
            or source_id in header_gl_ids
            or (":" in source_id and default in BANK_SPLIT_BASES)
        )
        if is_active:
            active_ids.append(source_id)
        else:
            unused_count += 1

    # Detect colliding groups among active non-locked, non-farm accounts sharing a 4-digit default.
    by_default: dict[str, list[str]] = defaultdict(list)
    locks: dict[str, str | None] = {}
    for source_id in active_ids:
        source = latest_source[source_id]
        locked = locked_reason_for(source_id, source, is_farm=is_farm)
        locks[source_id] = locked
        default = target_account(source_id)
        if locked is None and default is not None:
            by_default[default].append(source_id)

    summaries: list[SourceAccountSummary] = []
    for source_id in active_ids:
        source = latest_source[source_id]
        default = target_account(source_id)
        locked = locks[source_id]
        choice = effective_mappings.get(source_id) if locked is None else None
        if locked == "mva":
            target = vat_control_target(default, source) or default or source_id[:32]
        elif choice is not None:
            target = choice.target_number
        else:
            target = default or source_id[:32]

        existing = existing_accounts.get(target)
        added = added_accounts.get(target)
        target_exists = existing is not None
        if existing is not None:
            target_desc = existing.description
        elif added is not None:
            target_desc = added[0]
        elif choice is not None and choice.description:
            target_desc = choice.description
        else:
            target_desc = clean_source_description(source_id, source.description)

        is_bank = (
            target in kontoplan.PAYMENT_ACCOUNTS
            or (existing is not None and existing.is_bank_account)
            or (added is not None and added[1])
            or (choice is not None and choice.is_bank_account is True)
            or target in bank_marked_targets
        )
        collision = (
            default
            if locked is None and default is not None and len(by_default[default]) >= 2
            else None
        )
        summaries.append(
            SourceAccountSummary(
                source_id=source_id,
                description=source.description or f"Konto {source_id}",
                opening_balance=first_opening.get(source_id, ZERO),
                closing_balance=last_closing.get(source_id, ZERO),
                line_count=line_counts.get(source_id, 0),
                default_target=default,
                target_number=target,
                target_description=target_desc,
                target_exists=target_exists,
                is_bank_account=is_bank,
                bank_account_number=bank_account_digits_for_source(source, all_balances),
                collision_group=collision,
                auto_split=bool(choice.auto_split) if choice is not None else False,
                locked_reason=locked,
            )
        )
    return summaries, unused_count


__all__ = [
    "BANK_SPLIT_BASES",
    "VAT_SETTLEMENT_ACCOUNT",
    "AccountMappingChoice",
    "SourceAccountSummary",
    "bank_account_digits_for_source",
    "build_source_account_summaries",
    "clean_source_description",
    "folds_into_vat_settlement",
    "header_bank_gl_ids",
    "is_bank_series_target",
    "load_company_mappings",
    "locked_reason_for",
    "parse_stored_mappings",
    "propose_bank_splits",
    "save_company_mappings",
    "serialize_mappings",
    "target_account",
    "validate_account_mappings",
    "vat_control_target",
]
