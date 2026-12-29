"""ENK farm tax cards: jordbrukskonto (§ 14-82), tømmerkonto (§ 14-81), jordbruksfradrag (§ 8-1).

These three statutory tax mechanisms apply to sole-proprietor farms (ENK) and
do not post accounting vouchers; instead they are tax-only balances and choices
carried into the ENK næringsspesifikasjon and personal skattemelding:

1. **Jordbrukskonto (skatteloven § 14-82, from income year 2025):**
   Allows smoothing farm operating profit and requires carrying farm operating
   deficits into the account once elected. In 2025 (transitional rule,
   LOV-2024-12-20-86) at least **85 %** of a positive basis must be taken to
   income (and at most **85 %** of a negative basis may be deducted). From 2026
   the permanent statutory rate is **80 %** (skatteloven § 14-82 (3)).

2. **Skog og tømmerkonto (skatteloven § 14-81):**
   Smooths forestry operating results. For a positive basis >= 30 000 kr, at
   least **20 %** must be taken to income (up to 100 %); a positive basis below
   30 000 kr must be taken to income in full (100 %). For a negative basis <=
   -30 000 kr, at most **20 %** may be deducted; a negative basis between
   -30 000 kr and 0 may be deducted in full (0-100 %). These bounds mirror
   Skatteetaten's ``anleggsmiddelOgToemmerkonto`` table in the vendored
   ``satserIFormuesOgInntektsskatt`` code list.

3. **Jordbruksfradrag (skatteloven § 8-1) and spouse split:**
   Computed from qualifying farm income:
   - 2025 (LOV-2024-12-20-86): 95 800 kr + 38 % of excess, cap 200 850 kr.
   - 2026 (LOV-2025-12-22-119): 99 600 kr + 38 % of excess, cap 208 900 kr.
   When spouses operate the farm jointly, the total deduction is capped once per
   driftsenhet and split by ``ektefelle_andel_prosent`` (0-100 %, default 0 %).

All monetary math uses :class:`~decimal.Decimal` rounded half-up to øre.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.arsoppgjor.errors import InvalidFarmTaxCardError
from myntos.domain.arsoppgjor.landbruk_models import FarmTaxCard
from myntos.domain.ledger import landbruk
from myntos.domain.ledger import report as ledger_report
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import CLOSING_JOURNAL_ID, OPENING_JOURNAL_ID
from myntos.domain.ledger.errors import SegmentNotEnabledError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)

ZERO = Decimal("0.00")
_ORE = Decimal("0.01")
_RATE_QUANT = Decimal("0.0001")
_SHARE_QUANT = Decimal("0.01")
_HUNDRED = Decimal("100")

_AFTER_THE_RESULT = frozenset({"skattekostnad", "disponering"})
_KOMMUNE_RE = re.compile(r"^\d{4}$", re.ASCII)

#: First income year jordbrukskonto (skatteloven § 14-82) took effect.
JORDBRUKSKONTO_FIRST_YEAR = 2025

#: Statutory minimum income recognition / maximum deduction rate (%) for
#: jordbrukskonto (skatteloven § 14-82). 85 % transitional rate in 2025,
#: 80 % permanent statutory rate from 2026 onwards.
JORDBRUKSKONTO_STATUTORY_RATE: dict[int, Decimal] = {
    2025: Decimal("85"),
    2026: Decimal("80"),
}
JORDBRUKSKONTO_DEFAULT_RATE = Decimal("80")

#: Statutory minimum income recognition / maximum deduction rate (%) and small-
#: balance threshold for tømmerkonto (skatteloven § 14-81).
TOEMMERKONTO_MIN_RATE = Decimal("20")
TOEMMERKONTO_THRESHOLD = Decimal("30000.00")


@dataclass(frozen=True)
class JordbruksfradragRates:
    """Published statutory parameters for jordbruksfradrag (skatteloven § 8-1)."""

    year: int
    bunnfradrag: Decimal
    tilleggssats_prosent: Decimal
    maksimalt_fradrag: Decimal
    kilde: str


#: Year-keyed statutory jordbruksfradrag rates verified against Lovdata and
#: Skatteetaten's vendored ``satserIFormuesOgInntektsskatt`` code lists.
JORDBRUKSFRADRAG_RATES: dict[int, JordbruksfradragRates] = {
    2025: JordbruksfradragRates(
        year=2025,
        bunnfradrag=Decimal("95800.00"),
        tilleggssats_prosent=Decimal("38"),
        maksimalt_fradrag=Decimal("200850.00"),
        kilde="Skatteloven § 8-1 (2025, LOV-2024-12-20-86)",
    ),
    2026: JordbruksfradragRates(
        year=2026,
        bunnfradrag=Decimal("99600.00"),
        tilleggssats_prosent=Decimal("38"),
        maksimalt_fradrag=Decimal("208900.00"),
        kilde="Skatteloven § 8-1 (2026, LOV-2025-12-22-119)",
    ),
}


_MAX_FARM_TAX_AMOUNT = Decimal("999999999999.99")


def _money(value: Decimal) -> Decimal:
    if not value.is_finite() or abs(value) > _MAX_FARM_TAX_AMOUNT:
        raise InvalidFarmTaxCardError("beløpet er ugyldig eller for stort")
    try:
        return value.quantize(_ORE, rounding=ROUND_HALF_UP)
    except InvalidOperation as error:
        raise InvalidFarmTaxCardError("beløpet er ugyldig eller for stort") from error


def _require_finite(value: Decimal, field_name: str) -> Decimal:
    if not value.is_finite():
        raise InvalidFarmTaxCardError(f"{field_name} må være et gyldig tall")
    if abs(value) > _MAX_FARM_TAX_AMOUNT:
        raise InvalidFarmTaxCardError(f"{field_name} er for stort")
    return value


def _normalize_rate(value: Decimal) -> Decimal:
    """Quantize a percentage rate to 4 decimals and strip trailing fractional zeros.

    Avoids ``Decimal.normalize()``'s scientific notation for multiples of 10
    (e.g. ``Decimal("100.0000").normalize() == Decimal("1E+2")``), which would
    serialize as ``"1E+2"`` in API JSON and fail XSD ``xs:decimal`` validation.
    """
    _require_finite(value, "sats")
    quantized = value.quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)
    if quantized == ZERO:
        return Decimal("0")
    normalized = quantized.normalize()
    sign, digits, exponent = normalized.as_tuple()
    if isinstance(exponent, int) and exponent > 0:
        return Decimal((sign, digits + (0,) * exponent, 0))
    return normalized


def _is_enk(company: Company) -> bool:
    return (company.organisation_form or "").strip().upper() == "ENK"


def jordbrukskonto_statutory_rate(year: int) -> Decimal:
    """Statutory rate (%) for jordbrukskonto in ``year`` (85 % in 2025, 80 % from 2026)."""
    return JORDBRUKSKONTO_STATUTORY_RATE.get(year, JORDBRUKSKONTO_DEFAULT_RATE)


def jordbruksfradrag_rates(year: int) -> tuple[JordbruksfradragRates, bool]:
    """Return ``(rates, published_for_year)`` for ``year``.

    If Stortinget has not yet enacted rates for a future year, falls back to
    the latest published year and marks ``published_for_year`` as False so the
    UI and API say clearly that the estimate uses the latest known rates.
    """
    if year in JORDBRUKSFRADRAG_RATES:
        return JORDBRUKSFRADRAG_RATES[year], True
    latest_year = max(JORDBRUKSFRADRAG_RATES)
    return JORDBRUKSFRADRAG_RATES[latest_year], False


# --- Computed account views ---------------------------------------------------------


@dataclass(frozen=True)
class JordbrukskontoSummary:
    """Computed jordbrukskonto state, bounds, and tax effect for one year."""

    aktiv: bool
    inngaaende_saldo: Decimal
    overfoert_fra_drift: Decimal
    grunnlag: Decimal
    lovfestet_sats: Decimal
    min_sats: Decimal
    max_sats: Decimal
    valgt_sats: Decimal
    inntektsfoering: Decimal
    fradragsfoering: Decimal
    utgaaende_saldo: Decimal
    #: Net tax-result adjustment: ``(inntektsfoering - fradragsfoering) - overfoert_fra_drift``.
    skattemessig_effekt: Decimal


@dataclass(frozen=True)
class ToemmerkontoSummary:
    """Computed skog og tømmerkonto state, bounds, and tax effect for one year."""

    aktiv: bool
    inngaaende_saldo: Decimal
    overfoert_fra_skogbruk: Decimal
    grunnlag: Decimal
    lovfestet_sats: Decimal
    min_sats: Decimal
    max_sats: Decimal
    valgt_sats: Decimal
    inntektsfoering: Decimal
    fradragsfoering: Decimal
    utgaaende_saldo: Decimal
    #: Net tax-result adjustment: ``(inntektsfoering - fradragsfoering) - overfoert_fra_skogbruk``.
    skattemessig_effekt: Decimal


@dataclass(frozen=True)
class JordbruksfradragSummary:
    """Computed jordbruksfradrag estimate and owner/spouse split."""

    vilkaar_oppfylt: bool
    grunnlag_fra_regnskap: Decimal
    grunnlag_overstyrt: Decimal | None
    grunnlag: Decimal
    grunnlag_kilde: str
    rates: JordbruksfradragRates
    satser_publisert: bool
    totalt_fradrag: Decimal
    ektefelle_andel_prosent: Decimal
    innehaver_andel_prosent: Decimal
    innehaver_fradrag: Decimal
    ektefelle_fradrag: Decimal


@dataclass(frozen=True)
class FarmTaxCardState:
    """Complete read model for ``GET .../landbruk/skattekort`` and skattemelding."""

    year: int
    allowed: bool
    refusal: str | None
    saved: bool
    driftsenhet: str
    kommunenummer: str | None
    regnskapsresultat: Decimal
    jordbrukskonto: JordbrukskontoSummary
    toemmerkonto: ToemmerkontoSummary
    jordbruksfradrag: JordbruksfradragSummary
    updated_at: datetime | None


@dataclass(frozen=True)
class FarmTaxCardInput:
    """Validated input for upserting one year's farm tax cards."""

    driftsenhet: str | None = None
    kommunenummer: str | None = None
    jordbrukskonto_aktiv: bool = False
    jordbruk_inngaaende_saldo: Decimal = ZERO
    jordbruk_overfoert_fra_drift: Decimal = ZERO
    jordbruk_sats: Decimal | None = None
    toemmerkonto_aktiv: bool = False
    toemmer_inngaaende_saldo: Decimal = ZERO
    toemmer_overfoert_fra_skogbruk: Decimal = ZERO
    toemmer_sats: Decimal | None = None
    jordbruksfradrag_vilkaar_oppfylt: bool = True
    jordbruksfradrag_grunnlag_overstyrt: Decimal | None = None
    ektefelle_andel_prosent: Decimal = ZERO


# --- Pure statutory calculations ----------------------------------------------------


def jordbrukskonto_bounds(year: int, grunnlag: Decimal) -> tuple[Decimal, Decimal, Decimal]:
    """Return ``(min_sats, max_sats, default_sats)`` for jordbrukskonto (§ 14-82)."""
    rate = jordbrukskonto_statutory_rate(year)
    if grunnlag > ZERO:
        return rate, _HUNDRED, rate
    if grunnlag < ZERO:
        return Decimal("0"), rate, rate
    return Decimal("0"), _HUNDRED, rate


def compute_jordbrukskonto(
    *,
    year: int,
    aktiv: bool,
    inngaaende_saldo: Decimal,
    overfoert_fra_drift: Decimal,
    valgt_sats: Decimal | None,
) -> JordbrukskontoSummary:
    """Compute jordbrukskonto income/deduction, closing balance, and tax effect."""
    opening = _money(inngaaende_saldo)
    transferred = _money(overfoert_fra_drift)
    grunnlag = _money(opening + transferred)
    statutory = jordbrukskonto_statutory_rate(year)
    min_sats, max_sats, default_sats = jordbrukskonto_bounds(year, grunnlag)
    rate = _normalize_rate(valgt_sats) if valgt_sats is not None else default_sats

    if grunnlag > ZERO:
        inntekt = _money(grunnlag * rate / _HUNDRED)
        fradrag = ZERO
        closing = _money(grunnlag - inntekt)
    elif grunnlag < ZERO:
        inntekt = ZERO
        fradrag = _money(abs(grunnlag) * rate / _HUNDRED)
        closing = _money(grunnlag + fradrag)
    else:
        inntekt = ZERO
        fradrag = ZERO
        closing = ZERO

    effect = _money(inntekt - fradrag - transferred) if aktiv else ZERO
    return JordbrukskontoSummary(
        aktiv=aktiv,
        inngaaende_saldo=opening,
        overfoert_fra_drift=transferred,
        grunnlag=grunnlag,
        lovfestet_sats=statutory,
        min_sats=min_sats,
        max_sats=max_sats,
        valgt_sats=rate,
        inntektsfoering=inntekt,
        fradragsfoering=fradrag,
        utgaaende_saldo=closing,
        skattemessig_effekt=effect,
    )


def toemmerkonto_bounds(grunnlag: Decimal) -> tuple[Decimal, Decimal, Decimal]:
    """Return ``(min_sats, max_sats, default_sats)`` for tømmerkonto (§ 14-81)."""
    if grunnlag >= TOEMMERKONTO_THRESHOLD:
        return TOEMMERKONTO_MIN_RATE, _HUNDRED, TOEMMERKONTO_MIN_RATE
    if ZERO < grunnlag < TOEMMERKONTO_THRESHOLD:
        return _HUNDRED, _HUNDRED, _HUNDRED
    if -TOEMMERKONTO_THRESHOLD < grunnlag < ZERO:
        return Decimal("0"), _HUNDRED, _HUNDRED
    if grunnlag <= -TOEMMERKONTO_THRESHOLD:
        return Decimal("0"), TOEMMERKONTO_MIN_RATE, TOEMMERKONTO_MIN_RATE
    return Decimal("0"), _HUNDRED, TOEMMERKONTO_MIN_RATE


def compute_toemmerkonto(
    *,
    aktiv: bool,
    inngaaende_saldo: Decimal,
    overfoert_fra_skogbruk: Decimal,
    valgt_sats: Decimal | None,
) -> ToemmerkontoSummary:
    """Compute skog og tømmerkonto income/deduction, closing balance, and tax effect."""
    opening = _money(inngaaende_saldo)
    transferred = _money(overfoert_fra_skogbruk)
    grunnlag = _money(opening + transferred)
    min_sats, max_sats, default_sats = toemmerkonto_bounds(grunnlag)
    rate = _normalize_rate(valgt_sats) if valgt_sats is not None else default_sats

    if grunnlag > ZERO:
        inntekt = _money(grunnlag * rate / _HUNDRED)
        fradrag = ZERO
        closing = _money(grunnlag - inntekt)
    elif grunnlag < ZERO:
        inntekt = ZERO
        fradrag = _money(abs(grunnlag) * rate / _HUNDRED)
        closing = _money(grunnlag + fradrag)
    else:
        inntekt = ZERO
        fradrag = ZERO
        closing = ZERO

    effect = _money(inntekt - fradrag - transferred) if aktiv else ZERO
    return ToemmerkontoSummary(
        aktiv=aktiv,
        inngaaende_saldo=opening,
        overfoert_fra_skogbruk=transferred,
        grunnlag=grunnlag,
        lovfestet_sats=TOEMMERKONTO_MIN_RATE,
        min_sats=min_sats,
        max_sats=max_sats,
        valgt_sats=rate,
        inntektsfoering=inntekt,
        fradragsfoering=fradrag,
        utgaaende_saldo=closing,
        skattemessig_effekt=effect,
    )


def compute_jordbruksfradrag(
    *,
    year: int,
    vilkaar_oppfylt: bool,
    grunnlag_fra_regnskap: Decimal,
    grunnlag_overstyrt: Decimal | None,
    ektefelle_andel_prosent: Decimal,
) -> JordbruksfradragSummary:
    """Compute statutory jordbruksfradrag estimate and spouse split (§ 8-1)."""
    rates, published = jordbruksfradrag_rates(year)
    from_books = _money(grunnlag_fra_regnskap)
    override = _money(grunnlag_overstyrt) if grunnlag_overstyrt is not None else None
    grunnlag = override if override is not None else from_books
    source = "oppgitt" if override is not None else "regnskap"

    if not vilkaar_oppfylt or grunnlag <= ZERO:
        total = ZERO
    elif grunnlag <= rates.bunnfradrag:
        total = _money(grunnlag)
    else:
        excess = grunnlag - rates.bunnfradrag
        raw = rates.bunnfradrag + excess * rates.tilleggssats_prosent / _HUNDRED
        total = _money(min(rates.maksimalt_fradrag, raw))

    raw_spouse = _require_finite(ektefelle_andel_prosent, "ektefelle_andel_prosent")
    if raw_spouse < ZERO or raw_spouse > _HUNDRED:
        raise InvalidFarmTaxCardError("ektefellens andel må være mellom 0 og 100 prosent")
    spouse_share = raw_spouse.quantize(_SHARE_QUANT, rounding=ROUND_HALF_UP)
    owner_share = (_HUNDRED - spouse_share).quantize(_SHARE_QUANT, rounding=ROUND_HALF_UP)
    spouse_amount = _money(total * spouse_share / _HUNDRED)
    owner_amount = _money(total - spouse_amount)

    return JordbruksfradragSummary(
        vilkaar_oppfylt=vilkaar_oppfylt,
        grunnlag_fra_regnskap=from_books,
        grunnlag_overstyrt=override,
        grunnlag=grunnlag,
        grunnlag_kilde=source,
        rates=rates,
        satser_publisert=published,
        totalt_fradrag=total,
        ektefelle_andel_prosent=spouse_share,
        innehaver_andel_prosent=owner_share,
        innehaver_fradrag=owner_amount,
        ektefelle_fradrag=spouse_amount,
    )


# --- Ledger helper and persistence --------------------------------------------------


async def _ledger_result_before_tax(db: AsyncSession, *, company: Company, year: int) -> Decimal:
    """Year's operating result before tax from posted income/cost accounts (no IB/AVS/83-89)."""
    rows = await db.execute(
        select(
            Account.account_number,
            Account.account_type,
            func.coalesce(func.sum(TransactionLine.debit), 0),
            func.coalesce(func.sum(TransactionLine.credit), 0),
        )
        .join(TransactionLine, TransactionLine.account_id == Account.id)
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Account.company_id == company.id,
            Account.account_type.in_((AccountType.INNTEKT, AccountType.KOSTNAD)),
            Transaction.financial_year == year,
            Transaction.posted_at.is_not(None),
            Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
        )
        .group_by(Account.account_number, Account.account_type)
    )
    total = ZERO
    for acc_no, acc_type, debit, credit in rows:
        group = ledger_report.group_of(acc_no, acc_type)
        if group.key in _AFTER_THE_RESULT:
            continue
        # Credit minus debit adds income and subtracts cost directly.
        total += Decimal(str(credit)) - Decimal(str(debit))
    return _money(total)


async def _default_municipality(db: AsyncSession, company: Company) -> str | None:
    snapshot = await ledger_service.get_register_snapshot(db, company=company)
    if snapshot is None or not isinstance(snapshot.unit, dict):
        return None
    raw = snapshot.unit.get("municipality_number")
    if isinstance(raw, str) and _KOMMUNE_RE.match(raw.strip()):
        return raw.strip()
    return None


async def _load_card(
    db: AsyncSession, *, company: Company, year: int, for_update: bool = False
) -> FarmTaxCard | None:
    stmt = select(FarmTaxCard).where(
        FarmTaxCard.company_id == company.id,
        FarmTaxCard.financial_year == year,
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


def _require_farm(company: Company) -> None:
    if not landbruk.is_enabled(company):
        raise SegmentNotEnabledError(
            "landbrukstillegget er ikke slått på for dette selskapet; slå det på under Kontoplan"
        )


def _non_enk_message(company: Company) -> str:
    form = (company.organisation_form or "ukjent organisasjonsform").strip()
    return (
        "Jordbrukskonto, tømmerkonto og jordbruksfradrag gjelder bare for "
        f"enkeltpersonforetak (ENK), ikke for {form}."
    )


def _build_state(
    *,
    company: Company,
    year: int,
    card: FarmTaxCard | None,
    prior: FarmTaxCard | None,
    default_kommune: str | None,
    ledger_result: Decimal,
) -> FarmTaxCardState:
    allowed = _is_enk(company)
    refusal = None if allowed else _non_enk_message(company)

    if card is not None:
        driftsenhet = (card.driftsenhet or "").strip() or company.name
        kommunenummer = card.kommunenummer
        jk_aktiv = card.jordbrukskonto_aktiv
        jk_in = card.jordbruk_inngaaende_saldo
        jk_over = card.jordbruk_overfoert_fra_drift
        jk_sats = card.jordbruk_sats
        tk_aktiv = card.toemmerkonto_aktiv
        tk_in = card.toemmer_inngaaende_saldo
        tk_over = card.toemmer_overfoert_fra_skogbruk
        tk_sats = card.toemmer_sats
        jf_vilkaar = card.jordbruksfradrag_vilkaar_oppfylt
        jf_over = card.jordbruksfradrag_grunnlag_overstyrt
        spouse = card.ektefelle_andel_prosent
        updated_at = card.updated_at
    else:
        # Suggest carry-forward opening balances from last year's closing balances
        # when the previous year had active accounts.
        prior_jk = (
            compute_jordbrukskonto(
                year=year - 1,
                aktiv=prior.jordbrukskonto_aktiv,
                inngaaende_saldo=prior.jordbruk_inngaaende_saldo,
                overfoert_fra_drift=prior.jordbruk_overfoert_fra_drift,
                valgt_sats=prior.jordbruk_sats,
            )
            if prior is not None and prior.jordbrukskonto_aktiv
            else None
        )
        prior_tk = (
            compute_toemmerkonto(
                aktiv=prior.toemmerkonto_aktiv,
                inngaaende_saldo=prior.toemmer_inngaaende_saldo,
                overfoert_fra_skogbruk=prior.toemmer_overfoert_fra_skogbruk,
                valgt_sats=prior.toemmer_sats,
            )
            if prior is not None and prior.toemmerkonto_aktiv
            else None
        )
        driftsenhet = (
            (prior.driftsenhet or "").strip() if prior is not None else ""
        ) or company.name
        kommunenummer = (prior.kommunenummer if prior is not None else None) or default_kommune
        jk_aktiv = False
        jk_in = prior_jk.utgaaende_saldo if prior_jk is not None else ZERO
        jk_over = ZERO
        jk_sats = None
        tk_aktiv = False
        tk_in = prior_tk.utgaaende_saldo if prior_tk is not None else ZERO
        tk_over = ZERO
        tk_sats = None
        jf_vilkaar = True
        jf_over = None
        spouse = prior.ektefelle_andel_prosent if prior is not None else ZERO
        updated_at = None

    jk = compute_jordbrukskonto(
        year=year,
        aktiv=jk_aktiv,
        inngaaende_saldo=jk_in,
        overfoert_fra_drift=jk_over,
        valgt_sats=jk_sats,
    )
    tk = compute_toemmerkonto(
        aktiv=tk_aktiv,
        inngaaende_saldo=tk_in,
        overfoert_fra_skogbruk=tk_over,
        valgt_sats=tk_sats,
    )

    # Qualifying basis estimate for jordbruksfradrag (§ 8-1): ledger result
    # adjusted for jordbrukskonto deferral, excluding forestry income moved to
    # tømmerkonto (forestry is not eligible for jordbruksfradrag).
    basis_from_books = _money(
        ledger_result + jk.skattemessig_effekt - (tk.overfoert_fra_skogbruk if tk.aktiv else ZERO)
    )
    jf = compute_jordbruksfradrag(
        year=year,
        vilkaar_oppfylt=jf_vilkaar,
        grunnlag_fra_regnskap=basis_from_books,
        grunnlag_overstyrt=jf_over,
        ektefelle_andel_prosent=spouse,
    )

    return FarmTaxCardState(
        year=year,
        allowed=allowed,
        refusal=refusal,
        saved=card is not None,
        driftsenhet=driftsenhet,
        kommunenummer=kommunenummer,
        regnskapsresultat=ledger_result,
        jordbrukskonto=jk,
        toemmerkonto=tk,
        jordbruksfradrag=jf,
        updated_at=updated_at,
    )


async def get_state(db: AsyncSession, *, company: Company, year: int) -> FarmTaxCardState:
    """Return current or suggested farm tax cards, statutory limits, and estimates."""
    _require_farm(company)
    card = await _load_card(db, company=company, year=year)
    prior = await _load_card(db, company=company, year=year - 1) if card is None else None
    default_kommune = await _default_municipality(db, company) if card is None else None
    ledger_result = await _ledger_result_before_tax(db, company=company, year=year)
    return _build_state(
        company=company,
        year=year,
        card=card,
        prior=prior,
        default_kommune=default_kommune,
        ledger_result=ledger_result,
    )


def _validate_input(company: Company, year: int, data: FarmTaxCardInput) -> None:
    if not _is_enk(company):
        raise InvalidFarmTaxCardError(_non_enk_message(company))
    if not (2000 <= year <= 2100):
        raise InvalidFarmTaxCardError(f"ugyldig regnskapsår: {year}")

    if data.kommunenummer is not None and not _KOMMUNE_RE.match(data.kommunenummer.strip()):
        raise InvalidFarmTaxCardError("kommunenummer må bestå av 4 sifre (for eksempel 1120)")

    spouse = _require_finite(data.ektefelle_andel_prosent, "ektefelle_andel_prosent")
    if spouse < ZERO or spouse > _HUNDRED:
        raise InvalidFarmTaxCardError("ektefellens andel må være mellom 0 og 100 prosent")

    jk_in = _money(_require_finite(data.jordbruk_inngaaende_saldo, "jordbruk_inngaaende_saldo"))
    jk_over = _money(
        _require_finite(data.jordbruk_overfoert_fra_drift, "jordbruk_overfoert_fra_drift")
    )
    jk_basis = _money(jk_in + jk_over)
    tk_in = _money(_require_finite(data.toemmer_inngaaende_saldo, "toemmer_inngaaende_saldo"))
    tk_over = _money(
        _require_finite(data.toemmer_overfoert_fra_skogbruk, "toemmer_overfoert_fra_skogbruk")
    )
    tk_basis = _money(tk_in + tk_over)
    if data.jordbruksfradrag_grunnlag_overstyrt is not None:
        _money(
            _require_finite(
                data.jordbruksfradrag_grunnlag_overstyrt, "jordbruksfradrag_grunnlag_overstyrt"
            )
        )
    if data.jordbruk_sats is not None:
        jk_sats = _require_finite(data.jordbruk_sats, "jordbruk_sats")
        if jk_sats < ZERO or jk_sats > _HUNDRED:
            raise InvalidFarmTaxCardError("Sats for jordbrukskonto må være mellom 0 % og 100 %.")
    if data.toemmer_sats is not None:
        tk_sats = _require_finite(data.toemmer_sats, "toemmer_sats")
        if tk_sats < ZERO or tk_sats > _HUNDRED:
            raise InvalidFarmTaxCardError("Sats for tømmerkonto må være mellom 0 % og 100 %.")

    if data.jordbrukskonto_aktiv:
        if year < JORDBRUKSKONTO_FIRST_YEAR:
            raise InvalidFarmTaxCardError(
                f"Jordbrukskonto gjelder først fra og med inntektsåret "
                f"{JORDBRUKSKONTO_FIRST_YEAR} (skatteloven § 14-82)."
            )
        min_sats, max_sats, _ = jordbrukskonto_bounds(year, jk_basis)
        if data.jordbruk_sats is not None:
            sats = _require_finite(data.jordbruk_sats, "jordbruk_sats")
            if sats < min_sats or sats > max_sats:
                if jk_basis > ZERO:
                    raise InvalidFarmTaxCardError(
                        f"For positiv saldo på jordbrukskonto i {year} må inntektsføringssatsen "
                        f"være minst {min_sats} % og høyst {max_sats} % (skatteloven § 14-82)."
                    )
                if jk_basis < ZERO:
                    raise InvalidFarmTaxCardError(
                        f"For negativ saldo på jordbrukskonto i {year} kan fradragsføringssatsen "
                        f"være mellom {min_sats} % og {max_sats} % (skatteloven § 14-82)."
                    )
                raise InvalidFarmTaxCardError(
                    "Sats for jordbrukskonto må være mellom 0 % og 100 %."
                )

    if data.toemmerkonto_aktiv:
        min_sats, max_sats, _ = toemmerkonto_bounds(tk_basis)
        if data.toemmer_sats is not None:
            sats = _require_finite(data.toemmer_sats, "toemmer_sats")
            if sats < min_sats or sats > max_sats:
                if ZERO < tk_basis < TOEMMERKONTO_THRESHOLD:
                    raise InvalidFarmTaxCardError(
                        "Positiv saldo under 30 000 kr på tømmerkonto må inntektsføres i sin "
                        "helhet med 100 % (skatteloven § 14-81)."
                    )
                if tk_basis >= TOEMMERKONTO_THRESHOLD:
                    raise InvalidFarmTaxCardError(
                        "For positiv saldo på tømmerkonto (30 000 kr eller mer) må "
                        "inntektsføringssatsen være minst 20 % og høyst 100 % "
                        "(skatteloven § 14-81)."
                    )
                if tk_basis <= -TOEMMERKONTO_THRESHOLD:
                    raise InvalidFarmTaxCardError(
                        "For negativ saldo på tømmerkonto (-30 000 kr eller lavere) kan "
                        "fradragsføringssatsen være mellom 0 % og 20 % (skatteloven § 14-81)."
                    )
                raise InvalidFarmTaxCardError("Sats for tømmerkonto må være mellom 0 % og 100 %.")


async def upsert(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    data: FarmTaxCardInput,
    updated_by_user_id: int | None,
) -> FarmTaxCardState:
    """Validate statutory bounds and persist the farm's tax cards for ``year``."""
    _require_farm(company)
    _validate_input(company, year, data)

    driftsenhet = (data.driftsenhet or "").strip()[:120] or company.name[:120]
    kommune = data.kommunenummer.strip() if data.kommunenummer else None
    jk_sats = (
        data.jordbruk_sats.quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)
        if data.jordbruk_sats is not None
        else None
    )
    tk_sats = (
        data.toemmer_sats.quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)
        if data.toemmer_sats is not None
        else None
    )
    jf_over = (
        _money(data.jordbruksfradrag_grunnlag_overstyrt)
        if data.jordbruksfradrag_grunnlag_overstyrt is not None
        else None
    )
    spouse = data.ektefelle_andel_prosent.quantize(_SHARE_QUANT, rounding=ROUND_HALF_UP)

    # Serialize concurrent tax-card saves per company and guard the first-insert
    # path with a savepoint so uq_farm_tax_card_company_year never yields a 500.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())

    def _apply_fields(target: FarmTaxCard) -> None:
        target.driftsenhet = driftsenhet
        target.kommunenummer = kommune
        target.jordbrukskonto_aktiv = data.jordbrukskonto_aktiv
        target.jordbruk_inngaaende_saldo = _money(data.jordbruk_inngaaende_saldo)
        target.jordbruk_overfoert_fra_drift = _money(data.jordbruk_overfoert_fra_drift)
        target.jordbruk_sats = jk_sats
        target.toemmerkonto_aktiv = data.toemmerkonto_aktiv
        target.toemmer_inngaaende_saldo = _money(data.toemmer_inngaaende_saldo)
        target.toemmer_overfoert_fra_skogbruk = _money(data.toemmer_overfoert_fra_skogbruk)
        target.toemmer_sats = tk_sats
        target.jordbruksfradrag_vilkaar_oppfylt = data.jordbruksfradrag_vilkaar_oppfylt
        target.jordbruksfradrag_grunnlag_overstyrt = jf_over
        target.ektefelle_andel_prosent = spouse
        target.updated_by_user_id = updated_by_user_id
        target.updated_at = utc_now()

    card = await _load_card(db, company=company, year=year, for_update=True)
    if card is None:
        candidate = FarmTaxCard(
            company_id=company.id,
            financial_year=year,
            driftsenhet=driftsenhet,
            kommunenummer=kommune,
            jordbrukskonto_aktiv=data.jordbrukskonto_aktiv,
            jordbruk_inngaaende_saldo=_money(data.jordbruk_inngaaende_saldo),
            jordbruk_overfoert_fra_drift=_money(data.jordbruk_overfoert_fra_drift),
            jordbruk_sats=jk_sats,
            toemmerkonto_aktiv=data.toemmerkonto_aktiv,
            toemmer_inngaaende_saldo=_money(data.toemmer_inngaaende_saldo),
            toemmer_overfoert_fra_skogbruk=_money(data.toemmer_overfoert_fra_skogbruk),
            toemmer_sats=tk_sats,
            jordbruksfradrag_vilkaar_oppfylt=data.jordbruksfradrag_vilkaar_oppfylt,
            jordbruksfradrag_grunnlag_overstyrt=jf_over,
            ektefelle_andel_prosent=spouse,
            updated_by_user_id=updated_by_user_id,
        )
        try:
            async with db.begin_nested():
                db.add(candidate)
                await db.flush()
            card = candidate
        except IntegrityError:
            card = await _load_card(db, company=company, year=year, for_update=True)
            if card is None:
                raise
            _apply_fields(card)
            await db.flush()
    else:
        _apply_fields(card)
        await db.flush()
    ledger_result = await _ledger_result_before_tax(db, company=company, year=year)
    return _build_state(
        company=company,
        year=year,
        card=card,
        prior=None,
        default_kommune=None,
        ledger_result=ledger_result,
    )
