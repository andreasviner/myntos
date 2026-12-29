"""Deterministic, non-blocking Enhetsregisteret & MVA register warnings (Tier 3 #39).

Checks any Norwegian customer or supplier organisasjonsnummer against
Brønnøysundregistrene (Enhetsregisteret) via :mod:`myntos.integrations.brreg`
and flags statutory bookkeeping and credit risks:

- ``konkurs`` (kritisk): entity is under bankruptcy proceedings
- ``slettet`` (kritisk): entity is deleted in Enhetsregisteret (HTTP 410 or
  ``slettedato`` on HTTP 200)
- ``under_tvangsavvikling`` (hoy): entity is under forced liquidation or dissolution
- ``under_avvikling`` (hoy): entity is under voluntary liquidation
- ``ikke_mva_registrert`` (hoy): supplier charging VAT is not registered in
  Merverdiavgiftsregisteret, which strips the buyer of input VAT deduction
  under merverdiavgiftsloven § 8-1
- ``ikke_funnet`` (hoy): no unit registered with that organisasjonsnummer

Every check is strictly non-blocking: if Enhetsregisteret is unreachable or
times out (:class:`~myntos.integrations.brreg.RegisterUnavailableError`), the
result degrades gracefully with ``checked=False`` and
``register_status="utilgjengelig"`` instead of raising an error.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.core.i18n import is_english
from myntos.db.session import release_db_before_io
from myntos.domain.ledger.errors import InvalidOrgnrError, PartyNotFoundError
from myntos.domain.ledger.models import (
    Company,
    Journal,
    Party,
    PartyType,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.mva.codes import CodeKind, kind_of
from myntos.integrations import brreg
from myntos.integrations.brreg import (
    RegisteredUnit,
    RegisterUnavailableError,
    UnitDeletedError,
    UnitNotFoundError,
)

WarningSeverity = Literal["kritisk", "hoy", "info"]
RegisterStatus = Literal[
    "ok",
    "advarsel",
    "slettet",
    "ikke_funnet",
    "mangler_orgnr",
    "utilgjengelig",
]

LookupFn = Callable[[str], Awaitable[RegisteredUnit]]

MAX_BATCH_PARTIES = 50
_CACHE_TTL_SECONDS = 600.0
_BATCH_CONCURRENCY = 5
_MAX_PG_INT32 = 2_147_483_647


@dataclass(frozen=True)
class RegisterWarning:
    """One deterministic compliance or credit warning from Enhetsregisteret."""

    code: str
    severity: WarningSeverity
    title: str
    message: str


@dataclass(frozen=True)
class CounterpartyCheckResult:
    """Outcome of checking one counterparty or organisasjonsnummer against Brreg."""

    party_pk: int | None
    party_name: str | None
    party_type: PartyType | None
    orgnr: str | None
    checked: bool
    register_status: RegisterStatus
    registered_name: str | None = None
    organisation_form: str | None = None
    registered_in_vat_register: bool | None = None
    bankrupt: bool | None = None
    under_liquidation: bool | None = None
    under_forced_liquidation: bool | None = None
    deleted_on: str | None = None
    unavailable_message: str | None = None
    warnings: tuple[RegisterWarning, ...] = ()


@dataclass(frozen=True)
class BatchCheckSummary:
    """Batch Enhetsregisteret compliance check result for up to 50 parties."""

    checked_count: int
    warning_count: int
    unavailable_count: int
    results: tuple[CounterpartyCheckResult, ...]


@dataclass(frozen=True)
class _CacheEntry:
    expires_at: float
    outcome: Literal["unit", "deleted", "not_found"]
    unit: RegisteredUnit | None = None


# Keyed by (normalised_orgnr, id(lookup_fn)) so replacing brreg.lookup_unit in
# tests never reads stale entries from an earlier stub, while production calls
# reuse answers across repeated clicks and duplicate orgnrs within a batch.
_CACHE: dict[tuple[str, int], _CacheEntry] = {}


def clear_cache() -> None:
    """Clear the in-process Enhetsregisteret warning cache."""
    _CACHE.clear()


def _cached_get(orgnr: str, lookup_id: int) -> _CacheEntry | None:
    entry = _CACHE.get((orgnr, lookup_id))
    if entry is None:
        return None
    if time.monotonic() >= entry.expires_at:
        _CACHE.pop((orgnr, lookup_id), None)
        return None
    return entry


def _cached_put(orgnr: str, lookup_id: int, entry: _CacheEntry) -> None:
    # Keep memory bounded even on long-running processes.
    if len(_CACHE) >= 2000:
        now = time.monotonic()
        expired = [key for key, item in _CACHE.items() if now >= item.expires_at]
        for key in expired:
            _CACHE.pop(key, None)
        if len(_CACHE) >= 2000:
            _CACHE.clear()
    _CACHE[(orgnr, lookup_id)] = entry


def evaluate_unit(
    unit: RegisteredUnit,
    *,
    party_pk: int | None = None,
    party_name: str | None = None,
    party_type: PartyType | None = None,
    charges_vat: bool = False,
) -> CounterpartyCheckResult:
    """Evaluate a fetched :class:`RegisteredUnit` into deterministic warnings."""
    en = is_english()
    found: list[RegisterWarning] = []

    if unit.deleted_on is not None:
        found.append(
            RegisterWarning(
                code="slettet",
                severity="kritisk",
                title=(
                    "Entity is deleted in the Central Coordinating Register (Enhetsregisteret)"
                    if en
                    else "Enheten er slettet i Enhetsregisteret"
                ),
                message=(
                    (
                        f"This entity was deleted in Enhetsregisteret on {unit.deleted_on}. "
                        "Verify whether the invoice or payment relates to an active business."
                    )
                    if en
                    else (
                        f"Enheten ble slettet i Enhetsregisteret {unit.deleted_on}. "
                        "Kontroller om faktura eller betaling gjelder et aktivt foretak."
                    )
                ),
            )
        )

    if unit.bankrupt:
        found.append(
            RegisterWarning(
                code="konkurs",
                severity="kritisk",
                title="Under bankruptcy proceedings" if en else "Under konkursbehandling",
                message=(
                    "This company is under bankruptcy proceedings in Brønnøysundregistrene."
                    if en
                    else "Selskapet er under konkursbehandling i Brønnøysundregistrene."
                ),
            )
        )

    if unit.under_forced_liquidation:
        found.append(
            RegisterWarning(
                code="under_tvangsavvikling",
                severity="hoy",
                title=(
                    "Under forced liquidation or dissolution"
                    if en
                    else "Under tvangsavvikling eller tvangsoppløsning"
                ),
                message=(
                    (
                        "This company is under forced liquidation or dissolution in "
                        "Brønnøysundregistrene. Exercise caution with prepayments and credit."
                    )
                    if en
                    else (
                        "Selskapet er under tvangsavvikling eller tvangsoppløsning i "
                        "Brønnøysundregistrene. Vær varsom med forskuddsbetaling og kreditt."
                    )
                ),
            )
        )

    if unit.under_liquidation:
        found.append(
            RegisterWarning(
                code="under_avvikling",
                severity="hoy",
                title="Under liquidation" if en else "Under avvikling",
                message=(
                    (
                        "This company is under voluntary liquidation in Brønnøysundregistrene. "
                        "Review claims and deliveries carefully."
                    )
                    if en
                    else (
                        "Selskapet er under frivillig avvikling i Brønnøysundregistrene. "
                        "Kontroller krav og leveranser nøye."
                    )
                ),
            )
        )

    # Classic Norwegian VAT deduction trap (merverdiavgiftsloven § 8-1): a buyer
    # loses input VAT deduction if a supplier charges VAT without being
    # registered in Merverdiavgiftsregisteret.
    if charges_vat and not unit.registered_in_vat_register and unit.deleted_on is None:
        found.append(
            RegisterWarning(
                code="ikke_mva_registrert",
                severity="hoy",
                title=(
                    "Not registered in the Norwegian VAT Register"
                    if en
                    else "Ikke registrert i Merverdiavgiftsregisteret"
                ),
                message=(
                    (
                        "This business is not registered in the VAT Register in "
                        "Brønnøysundregistrene. If a supplier charges VAT without being "
                        "VAT-registered, the buyer loses the right to deduct input VAT "
                        "(Norwegian VAT Act § 8-1)."
                    )
                    if en
                    else (
                        "Foretaket er ikke registrert i Merverdiavgiftsregisteret i "
                        "Brønnøysundregistrene. Hvis en leverandør krever inn mva uten å være "
                        "mva-registrert, mister kjøper retten til fradrag for inngående mva "
                        "(merverdiavgiftsloven § 8-1)."
                    )
                ),
            )
        )

    status: RegisterStatus
    if unit.deleted_on is not None:
        status = "slettet"
    elif found:
        status = "advarsel"
    else:
        status = "ok"

    return CounterpartyCheckResult(
        party_pk=party_pk,
        party_name=party_name,
        party_type=party_type,
        orgnr=unit.orgnr,
        checked=True,
        register_status=status,
        registered_name=unit.name,
        organisation_form=unit.organisation_form,
        registered_in_vat_register=unit.registered_in_vat_register,
        bankrupt=unit.bankrupt,
        under_liquidation=unit.under_liquidation,
        under_forced_liquidation=unit.under_forced_liquidation,
        deleted_on=unit.deleted_on,
        warnings=tuple(found),
    )


async def _resolve_orgnr(
    normalised: str,
    lookup: LookupFn,
    *,
    use_cache: bool,
) -> tuple[Literal["unit", "deleted", "not_found", "unavailable"], RegisteredUnit | None]:
    lookup_id = id(lookup)
    if use_cache:
        cached = _cached_get(normalised, lookup_id)
        if cached is not None:
            return cached.outcome, cached.unit

    try:
        unit = await lookup(normalised)
    except UnitDeletedError:
        if use_cache:
            _cached_put(
                normalised,
                lookup_id,
                _CacheEntry(
                    expires_at=time.monotonic() + _CACHE_TTL_SECONDS,
                    outcome="deleted",
                ),
            )
        return "deleted", None
    except UnitNotFoundError:
        if use_cache:
            _cached_put(
                normalised,
                lookup_id,
                _CacheEntry(
                    expires_at=time.monotonic() + _CACHE_TTL_SECONDS,
                    outcome="not_found",
                ),
            )
        return "not_found", None
    except RegisterUnavailableError:
        # Never cache transient outages so a retry can succeed right away.
        return "unavailable", None

    if use_cache:
        _cached_put(
            normalised,
            lookup_id,
            _CacheEntry(
                expires_at=time.monotonic() + _CACHE_TTL_SECONDS,
                outcome="unit",
                unit=unit,
            ),
        )
    return "unit", unit


def _result_from_outcome(
    outcome: Literal["unit", "deleted", "not_found", "unavailable"],
    unit: RegisteredUnit | None,
    *,
    orgnr: str,
    party_pk: int | None = None,
    party_name: str | None = None,
    party_type: PartyType | None = None,
    charges_vat: bool = False,
) -> CounterpartyCheckResult:
    if outcome == "unit" and unit is not None:
        return evaluate_unit(
            unit,
            party_pk=party_pk,
            party_name=party_name,
            party_type=party_type,
            charges_vat=charges_vat,
        )
    en = is_english()
    if outcome == "deleted":
        return CounterpartyCheckResult(
            party_pk=party_pk,
            party_name=party_name,
            party_type=party_type,
            orgnr=orgnr,
            checked=True,
            register_status="slettet",
            warnings=(
                RegisterWarning(
                    code="slettet",
                    severity="kritisk",
                    title=(
                        "Entity is deleted in the Central Coordinating Register (Enhetsregisteret)"
                        if en
                        else "Enheten er slettet i Enhetsregisteret"
                    ),
                    message=(
                        (
                            "This entity has been deleted from Enhetsregisteret in "
                            "Brønnøysundregistrene and is no longer an active business."
                        )
                        if en
                        else (
                            "Enheten er slettet fra Enhetsregisteret i Brønnøysundregistrene "
                            "og er ikke lenger et aktivt foretak."
                        )
                    ),
                ),
            ),
        )
    if outcome == "not_found":
        return CounterpartyCheckResult(
            party_pk=party_pk,
            party_name=party_name,
            party_type=party_type,
            orgnr=orgnr,
            checked=True,
            register_status="ikke_funnet",
            warnings=(
                RegisterWarning(
                    code="ikke_funnet",
                    severity="hoy",
                    title=(
                        "Not found in Enhetsregisteret" if en else "Ikke funnet i Enhetsregisteret"
                    ),
                    message=(
                        (
                            "No entity was found with this organisation number in "
                            "Brønnøysundregistrene. Verify that the number is correct."
                        )
                        if en
                        else (
                            "Fant ingen enhet med dette organisasjonsnummeret i "
                            "Brønnøysundregistrene. Kontroller at nummeret er riktig."
                        )
                    ),
                ),
            ),
        )
    return CounterpartyCheckResult(
        party_pk=party_pk,
        party_name=party_name,
        party_type=party_type,
        orgnr=orgnr,
        checked=False,
        register_status="utilgjengelig",
        unavailable_message=(
            (
                "Could not reach Enhetsregisteret right now. Try again later; "
                "this check does not block bookkeeping."
            )
            if en
            else (
                "Fikk ikke kontakt med Enhetsregisteret akkurat nå. Prøv igjen senere; "
                "kontrollen stopper ikke videre bokføring."
            )
        ),
    )


async def check_orgnr(
    orgnr: str,
    *,
    party_pk: int | None = None,
    party_name: str | None = None,
    party_type: PartyType | None = None,
    charges_vat: bool = False,
    lookup_fn: LookupFn | None = None,
    use_cache: bool = True,
) -> CounterpartyCheckResult:
    """Run an Enhetsregisteret register and VAT warning check on one ``orgnr``."""
    normalised = validate_orgnr(orgnr)
    lookup = lookup_fn or brreg.lookup_unit
    outcome, unit = await _resolve_orgnr(
        normalised, lookup, use_cache=use_cache and lookup_fn is None
    )
    return _result_from_outcome(
        outcome,
        unit,
        orgnr=normalised,
        party_pk=party_pk,
        party_name=party_name,
        party_type=party_type,
        charges_vat=charges_vat,
    )


# Border import VAT paid to Tolletaten / freight forwarder (mval. § 11-1) does
# not indicate that the counterparty charged domestic Norwegian VAT.
_IMPORT_BORDER_VAT_CODES: frozenset[str] = frozenset({"14", "15"})


@dataclass(frozen=True)
class _PartySnapshot:
    id: int
    name: str
    party_type: PartyType
    orgnr: str | None


def _invalid_stored_orgnr_result(
    party: Party | _PartySnapshot, *, en: bool
) -> CounterpartyCheckResult:
    """Non-blocking warning result when a stored party carries an invalid orgnr."""
    return CounterpartyCheckResult(
        party_pk=party.id,
        party_name=party.name,
        party_type=party.party_type,
        orgnr=party.orgnr,
        checked=False,
        register_status="ikke_funnet",
        warnings=(
            RegisterWarning(
                code="ikke_funnet",
                severity="hoy",
                title="Invalid organisation number" if en else "Ugyldig organisasjonsnummer",
                message=(
                    (
                        "This organisation number has an invalid check digit and "
                        "cannot be looked up in Brønnøysundregistrene."
                    )
                    if en
                    else (
                        "Organisasjonsnummeret har ugyldig kontrollsiffer og kan ikke "
                        "slås opp i Brønnøysundregistrene."
                    )
                ),
            ),
        ),
    )


async def _suppliers_with_input_vat(
    db: AsyncSession, company: Company, supplier_pks: Sequence[int]
) -> set[int]:
    """Return supplier party ids with active (unreversed) domestic input VAT lines."""
    if not supplier_pks:
        return set()
    reversal_tx = aliased(Transaction)
    has_posted_reversal = exists(
        select(1).where(
            reversal_tx.reverses_transaction_pk == Transaction.id,
            reversal_tx.posted_at.is_not(None),
        )
    )
    rows = (
        await db.execute(
            select(TransactionLine.party_id, TaxCode.standard_tax_code)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(TaxCode, TaxCode.id == TransactionLine.tax_code_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk.is_(None),
                ~has_posted_reversal,
                TransactionLine.party_id.in_(list(supplier_pks)),
                TaxCode.company_id == company.id,
                TaxCode.is_reportable.is_(True),
            )
            .distinct()
        )
    ).all()
    found: set[int] = set()
    for party_id, std_code in rows:
        if party_id is None:
            continue
        code_str = str(std_code)
        if code_str in _IMPORT_BORDER_VAT_CODES:
            continue
        if kind_of(code_str) is CodeKind.INNGAAENDE:
            found.add(int(party_id))

    # Also detect posted supplier invoices (such as manual vouchers and SAF-T
    # imports) where ``party_id`` sits on the 2400 payables line while the
    # domestic input VAT code sits on an unattributed (``party_id IS NULL``)
    # expense line in the same voucher. Requiring no other ``party_id`` on the
    # transaction prevents misattributing VAT on multi-party vouchers.
    remaining_suppliers = [pk for pk in supplier_pks if pk not in found]
    if remaining_suppliers:
        party_line = aliased(TransactionLine)
        tax_line = aliased(TransactionLine)
        other_party_line = aliased(TransactionLine)
        has_other_party = exists(
            select(1).where(
                other_party_line.transaction_pk == Transaction.id,
                other_party_line.party_id.is_not(None),
                other_party_line.party_id != party_line.party_id,
            )
        )
        voucher_rows = (
            await db.execute(
                select(party_line.party_id, TaxCode.standard_tax_code)
                .select_from(party_line)
                .join(Transaction, Transaction.id == party_line.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .join(tax_line, tax_line.transaction_pk == Transaction.id)
                .join(TaxCode, TaxCode.id == tax_line.tax_code_id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                    Transaction.reverses_transaction_pk.is_(None),
                    ~has_posted_reversal,
                    party_line.party_id.in_(remaining_suppliers),
                    tax_line.party_id.is_(None),
                    ~has_other_party,
                    TaxCode.company_id == company.id,
                    TaxCode.is_reportable.is_(True),
                )
                .distinct()
            )
        ).all()
        for party_id, std_code in voucher_rows:
            if party_id is None:
                continue
            code_str = str(std_code)
            if code_str in _IMPORT_BORDER_VAT_CODES:
                continue
            if kind_of(code_str) is CodeKind.INNGAAENDE:
                found.add(int(party_id))
    return found


async def check_party(
    db: AsyncSession,
    *,
    company: Company,
    party_pk: int,
    charges_vat: bool = False,
    lookup_fn: LookupFn | None = None,
) -> CounterpartyCheckResult:
    """Check one company-scoped customer or supplier party against Enhetsregisteret."""
    if party_pk < 1 or party_pk > _MAX_PG_INT32:
        raise PartyNotFoundError("finner ikke kunden eller leverandøren")
    party = await db.scalar(
        select(Party).where(Party.id == party_pk, Party.company_id == company.id)
    )
    if party is None:
        raise PartyNotFoundError("finner ikke kunden eller leverandøren")

    if not party.orgnr:
        return CounterpartyCheckResult(
            party_pk=party.id,
            party_name=party.name,
            party_type=party.party_type,
            orgnr=None,
            checked=False,
            register_status="mangler_orgnr",
            unavailable_message=(
                (
                    "This party has no registered organisation number "
                    "(private individual or foreign business)."
                )
                if is_english()
                else (
                    "Parten har ikke registrert organisasjonsnummer (privatperson eller "
                    "utenlandsk foretak)."
                )
            ),
        )

    try:
        normalised_orgnr = validate_orgnr(party.orgnr)
    except InvalidOrgnrError:
        return _invalid_stored_orgnr_result(party, en=is_english())

    # mval. § 8-1 loss of input VAT deduction applies only to suppliers charging
    # VAT, never to customers (matches ``check_parties_batch``).
    effective_charges_vat = charges_vat and party.party_type is PartyType.LEVERANDOR
    if not effective_charges_vat and party.party_type is PartyType.LEVERANDOR:
        vat_suppliers = await _suppliers_with_input_vat(db, company, [party.id])
        effective_charges_vat = party.id in vat_suppliers

    party_id = party.id
    party_name = party.name
    party_type = party.party_type
    await release_db_before_io(db)

    return await check_orgnr(
        normalised_orgnr,
        party_pk=party_id,
        party_name=party_name,
        party_type=party_type,
        charges_vat=effective_charges_vat,
        lookup_fn=lookup_fn,
    )


async def check_parties_batch(
    db: AsyncSession,
    *,
    company: Company,
    party_ids: Sequence[int],
    charges_vat: bool = False,
    lookup_fn: LookupFn | None = None,
) -> BatchCheckSummary:
    """Check up to 50 company-scoped parties against Enhetsregisteret."""
    unique_ids = list(dict.fromkeys(party_ids))[:MAX_BATCH_PARTIES]
    query_ids = [pid for pid in unique_ids if 1 <= pid <= _MAX_PG_INT32]
    if not query_ids:
        return BatchCheckSummary(checked_count=0, warning_count=0, unavailable_count=0, results=())

    parties = list(
        await db.scalars(
            select(Party).where(Party.company_id == company.id, Party.id.in_(query_ids))
        )
    )
    by_id = {party.id: party for party in parties}
    ordered_snapshots = [
        _PartySnapshot(
            id=party.id,
            name=party.name,
            party_type=party.party_type,
            orgnr=party.orgnr,
        )
        for pid in unique_ids
        if (party := by_id.get(pid)) is not None
    ]

    supplier_pks = [p.id for p in ordered_snapshots if p.party_type is PartyType.LEVERANDOR]
    vat_suppliers = (
        set(supplier_pks)
        if charges_vat
        else await _suppliers_with_input_vat(db, company, supplier_pks)
    )

    # Deduplicate valid orgnrs so shared orgnrs are looked up only once.
    valid_orgnrs: dict[int, str] = {}
    invalid_parties: set[int] = set()
    for snap in ordered_snapshots:
        if not snap.orgnr:
            continue
        try:
            valid_orgnrs[snap.id] = validate_orgnr(snap.orgnr)
        except InvalidOrgnrError:
            invalid_parties.add(snap.id)

    lookup = lookup_fn or brreg.lookup_unit
    use_cache = lookup_fn is None
    sem = asyncio.Semaphore(_BATCH_CONCURRENCY)
    distinct_orgnrs = sorted(set(valid_orgnrs.values()))
    if distinct_orgnrs:
        await release_db_before_io(db)

    async def _fetch_one(
        number: str,
    ) -> tuple[
        str,
        Literal["unit", "deleted", "not_found", "unavailable"],
        RegisteredUnit | None,
    ]:
        async with sem:
            outcome, unit = await _resolve_orgnr(number, lookup, use_cache=use_cache)
            return number, outcome, unit

    fetched_list = await asyncio.gather(*(_fetch_one(number) for number in distinct_orgnrs))
    fetched = {number: (outcome, unit) for number, outcome, unit in fetched_list}

    en = is_english()
    results: list[CounterpartyCheckResult] = []
    for snap in ordered_snapshots:
        if not snap.orgnr:
            results.append(
                CounterpartyCheckResult(
                    party_pk=snap.id,
                    party_name=snap.name,
                    party_type=snap.party_type,
                    orgnr=None,
                    checked=False,
                    register_status="mangler_orgnr",
                    unavailable_message=(
                        (
                            "This party has no registered organisation number "
                            "(private individual or foreign business)."
                        )
                        if en
                        else (
                            "Parten har ikke registrert organisasjonsnummer (privatperson eller "
                            "utenlandsk foretak)."
                        )
                    ),
                )
            )
            continue
        if snap.id in invalid_parties:
            results.append(_invalid_stored_orgnr_result(snap, en=en))
            continue

        number = valid_orgnrs[snap.id]
        outcome, unit = fetched[number]
        party_charges_vat = (
            charges_vat and snap.party_type is PartyType.LEVERANDOR
        ) or snap.id in vat_suppliers
        results.append(
            _result_from_outcome(
                outcome,
                unit,
                orgnr=number,
                party_pk=snap.id,
                party_name=snap.name,
                party_type=snap.party_type,
                charges_vat=party_charges_vat,
            )
        )

    checked_count = sum(1 for r in results if r.checked)
    warning_count = sum(1 for r in results if r.warnings)
    unavailable_count = sum(1 for r in results if r.register_status == "utilgjengelig")
    return BatchCheckSummary(
        checked_count=checked_count,
        warning_count=warning_count,
        unavailable_count=unavailable_count,
        results=tuple(results),
    )
