"""Travel claim line item validation, FX conversion, and Decimal totals."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from myntos.core.clock import as_utc
from myntos.domain.ledger import posting, vatstatus
from myntos.domain.ledger.chart import (
    CAR_ALLOWANCE_ACCOUNT,
    DIETT_REPORTABLE_ACCOUNT,
    ENK_PRIVATE_CAR_ACCOUNT,
    NO_VAT_CODE,
    REISE_ACCOUNTS_BY_NUMBER,
    TRAVEL_NON_REPORTABLE_ACCOUNT,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    InactiveAccountError,
    InvalidAmountError,
    TaxCodeNotAllowedError,
)
from myntos.domain.ledger.models import Account, AccountType, Company
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ORE, ZERO
from myntos.domain.reise import rates as rate_rules
from myntos.domain.reise.errors import EnkDiettNotAllowedError, InvalidTravelClaimError
from myntos.domain.reise.models import (
    ClaimType,
    ItemKind,
    TrackingSource,
    TravelClaim,
    TravelClaimItem,
)
from myntos.domain.reise.rates import RateScheme
from myntos.integrations import norgesbank

from ._common import (
    _FORBIDDEN_OUTLAY_ACCOUNTS,
    _RATE_QUANT,
    ALLOWED_OUTLAY_TAX_CODES,
    MAX_CLAIM_TOTAL_AMOUNT,
    MAX_DESCRIPTION,
    MAX_EXCHANGE_RATE,
    MAX_ODOMETER,
    MAX_PLACE,
    MAX_TRAVEL_AMOUNT,
    ClaimItemInput,
    _check_positive_money,
    _clean_text,
    _normalize_utc,
    is_enk,
    normalise_vehicle_reg,
)


def _resolve_outlay_account(chosen: str | None, *, accounts: dict[str, Account]) -> str:
    number = (chosen or "").strip() or TRAVEL_NON_REPORTABLE_ACCOUNT
    if number in _FORBIDDEN_OUTLAY_ACCOUNTS:
        raise InvalidTravelClaimError(
            f"konto {number} kan ikke brukes som kostnadskonto for utlegg"
        )
    existing = accounts.get(number)
    if existing is not None:
        if not existing.is_active:
            raise InactiveAccountError(
                f"konto {number} er deaktivert. Aktiver den i kontoplanen, eller velg en annen"
            )
        if existing.account_type is not AccountType.KOSTNAD:
            raise InvalidTravelClaimError(f"konto {number} er ikke en kostnadskonto")
        return number
    seeded = REISE_ACCOUNTS_BY_NUMBER.get(number)
    if seeded is not None and seeded.account_type is AccountType.KOSTNAD:
        return number
    raise AccountNotFoundError(
        f"kontoplanen har ingen konto {number}. Bruk for eksempel 7140 eller 7160, "
        "eller legg til kontoen under Kontoplan"
    )


def _check_positive_rate(value: Decimal, *, field: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidAmountError(f"{field} må være et gyldig desimaltall")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -6:
        raise InvalidAmountError(f"{field} kan ha høyst seks desimaler")
    if value <= ZERO:
        raise InvalidAmountError(f"{field} må være større enn null")
    if abs(value.adjusted()) > MAX_DECIMAL_EXPONENT or value > MAX_EXCHANGE_RATE:
        raise InvalidAmountError(f"{field} er for stort")
    return value.quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)


def _fx_lookup_pairs(items: Sequence[ClaimItemInput]) -> list[tuple[str, date]]:
    """Validate FX preconditions and return deduplicated ``(currency, date)`` pairs needing HTTP."""
    pairs: list[tuple[str, date]] = []
    seen: set[tuple[str, date]] = set()
    for item in items:
        currency = (item.currency or "NOK").strip().upper()
        if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
            raise InvalidTravelClaimError(
                f"ugyldig valutakode «{item.currency}». "
                "Bruk tresifret ISO 4217-kode som NOK, EUR, USD"
            )
        if item.item_kind is not ItemKind.UTLEGG:
            if (
                currency != "NOK"
                or item.foreign_amount is not None
                or item.exchange_rate is not None
            ):
                raise InvalidTravelClaimError(
                    "valutaomregning (currency, foreign_amount, exchange_rate) gjelder bare "
                    "utleggslinjer"
                )
            continue
        if currency == "NOK":
            if item.foreign_amount is not None or item.exchange_rate is not None:
                raise InvalidTravelClaimError(
                    "foreign_amount og exchange_rate kan bare oppgis når valuta ikke er NOK"
                )
            continue
        _check_positive_money(item.foreign_amount, field="beløp i utenlandsk valuta")
        if item.tax_code is not None and item.tax_code.strip() not in ("", NO_VAT_CODE):
            raise InvalidTravelClaimError(
                "utenlandske utlegg i fremmed valuta gir ikke norsk mva-fradrag. Bruk mva-kode 0"
            )
        if item.exchange_rate is None and item.gross_amount is None:
            pair = (currency, item.occurred_on)
            if pair not in seen:
                seen.add(pair)
                pairs.append(pair)
    return pairs


async def prefetch_fx_rates(
    items: Sequence[ClaimItemInput],
) -> dict[tuple[str, date], norgesbank.Rate]:
    """Fetch any needed Norges Bank midkurs values before acquiring DB write/row locks."""
    pairs = _fx_lookup_pairs(items)
    rates: dict[tuple[str, date], norgesbank.Rate] = {}
    for currency, occurred_on in pairs:
        try:
            rates[(currency, occurred_on)] = await norgesbank.rate_for(currency, on=occurred_on)
        except norgesbank.RateUnavailableError as exc:
            raise InvalidTravelClaimError(
                f"Fant ikke Norges Bank-midkurs for {currency} rundt "
                f"{occurred_on.isoformat()}. Oppgi valutakurs (exchange_rate) manuelt."
            ) from exc
    return rates


async def _resolve_fx_item(
    item: ClaimItemInput,
    *,
    prefetched_rates: Mapping[tuple[str, date], norgesbank.Rate] | None = None,
) -> ClaimItemInput:
    """Normalize currency and convert foreign-currency outlays via Norges Bank midkurs."""
    currency = (item.currency or "NOK").strip().upper()
    if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
        raise InvalidTravelClaimError(
            f"ugyldig valutakode «{item.currency}». Bruk tresifret ISO 4217-kode som NOK, EUR, USD"
        )
    if item.item_kind is not ItemKind.UTLEGG:
        if currency != "NOK" or item.foreign_amount is not None or item.exchange_rate is not None:
            raise InvalidTravelClaimError(
                "valutaomregning (currency, foreign_amount, exchange_rate) gjelder bare "
                "utleggslinjer"
            )
        return replace(item, currency="NOK")

    if currency == "NOK":
        if item.foreign_amount is not None or item.exchange_rate is not None:
            raise InvalidTravelClaimError(
                "foreign_amount og exchange_rate kan bare oppgis når valuta ikke er NOK"
            )
        return replace(item, currency="NOK")

    # Foreign currency outlay
    fx_amt = _check_positive_money(item.foreign_amount, field="beløp i utenlandsk valuta")
    if item.tax_code is not None and item.tax_code.strip() not in ("", NO_VAT_CODE):
        raise InvalidTravelClaimError(
            "utenlandske utlegg i fremmed valuta gir ikke norsk mva-fradrag. Bruk mva-kode 0"
        )

    if item.exchange_rate is not None:
        resolved_rate = _check_positive_rate(item.exchange_rate, field="valutakurs")
        if item.gross_amount is not None:
            resolved_gross = _check_positive_money(
                item.gross_amount, field="bruttobeløp for utlegg"
            )
        else:
            raw_nok = fx_amt * resolved_rate
            if not raw_nok.is_finite() or raw_nok > MAX_TRAVEL_AMOUNT:
                raise InvalidAmountError("omregnet beløp i NOK er for stort")
            resolved_gross = posting.quantize_money(raw_nok)
            if resolved_gross <= ZERO:
                raise InvalidAmountError("omregnet beløp i NOK må være større enn null")
    elif item.gross_amount is not None:
        resolved_gross = _check_positive_money(item.gross_amount, field="bruttobeløp for utlegg")
        raw_rate = resolved_gross / fx_amt
        if not raw_rate.is_finite() or raw_rate > MAX_EXCHANGE_RATE:
            raise InvalidAmountError("beregnet valutakurs er for høy")
        resolved_rate = raw_rate.quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)
        if resolved_rate <= ZERO:
            raise InvalidAmountError("beregnet valutakurs må være større enn null")
    else:
        pair = (currency, item.occurred_on)
        nb_rate = prefetched_rates.get(pair) if prefetched_rates is not None else None
        if nb_rate is None:
            try:
                nb_rate = await norgesbank.rate_for(currency, on=item.occurred_on)
            except norgesbank.RateUnavailableError as exc:
                raise InvalidTravelClaimError(
                    f"Fant ikke Norges Bank-midkurs for {currency} rundt "
                    f"{item.occurred_on.isoformat()}. Oppgi valutakurs (exchange_rate) manuelt."
                ) from exc
        if not nb_rate.kroner_per_unit.is_finite() or nb_rate.kroner_per_unit > MAX_EXCHANGE_RATE:
            raise InvalidAmountError("beregnet valutakurs er for høy")
        resolved_rate = nb_rate.kroner_per_unit.quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)
        if resolved_rate <= ZERO:
            raise InvalidAmountError("beregnet valutakurs må være større enn null")
        raw_nok = fx_amt * nb_rate.kroner_per_unit
        if not raw_nok.is_finite() or raw_nok > MAX_TRAVEL_AMOUNT:
            raise InvalidAmountError("omregnet beløp i NOK er for stort")
        resolved_gross = nb_rate.to_kroner(fx_amt)
        if resolved_gross <= ZERO:
            raise InvalidAmountError("omregnet beløp i NOK må være større enn null")

    return replace(
        item,
        currency=currency,
        foreign_amount=fx_amt,
        exchange_rate=resolved_rate,
        gross_amount=resolved_gross,
        tax_code=NO_VAT_CODE,
    )


def _check_optional_odometer(value: Decimal | None, *, field: str) -> Decimal | None:
    if value is None:
        return None
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidAmountError(f"{field} må være et gyldig desimaltall")
    if value < ZERO:
        raise InvalidAmountError(f"{field} kan ikke være negativ")
    if abs(value.adjusted()) > MAX_DECIMAL_EXPONENT or value > MAX_ODOMETER:
        raise InvalidAmountError(f"{field} er for stort")
    return value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def _validate_trip_metadata(item: ClaimItemInput) -> tuple[Decimal | None, Decimal | None, str]:
    """Validate optional GPS/odometer/timestamp metadata on a mileage line."""
    odo_start = _check_optional_odometer(item.odometer_start, field="kilometerstand ved start")
    odo_end = _check_optional_odometer(item.odometer_end, field="kilometerstand ved slutt")
    if odo_start is not None and odo_end is not None and odo_end < odo_start:
        raise InvalidTravelClaimError("kilometerstand ved slutt kan ikke være lavere enn ved start")
    if (
        item.started_at is not None
        and item.ended_at is not None
        and as_utc(item.ended_at) < as_utc(item.started_at)
    ):
        raise InvalidTravelClaimError(
            "sluttidspunkt for kjøreturen kan ikke være før starttidspunkt"
        )
    source = (
        item.tracking_source.value
        if isinstance(item.tracking_source, TrackingSource)
        else str(item.tracking_source or TrackingSource.MANUAL.value).strip().lower()
    )
    if source not in {TrackingSource.MANUAL.value, TrackingSource.GPS.value}:
        raise InvalidTravelClaimError(
            "ugyldig registreringskilde for kjøretur (bruk manual eller gps)"
        )
    return odo_start, odo_end, source


def _build_item(
    *,
    company: Company,
    claim_type: ClaimType,
    rate_scheme: RateScheme,
    claim_purpose: str | None,
    line_no: int,
    item: ClaimItemInput,
    accounts: dict[str, Account],
) -> TravelClaimItem:
    """Validate and compute exact Decimal amounts for one claim line item."""
    company_is_enk = is_enk(company)
    rates = rate_rules.rates_for_year(item.occurred_on.year)

    if claim_type is ClaimType.KJOREBOK:
        if not company_is_enk:
            raise InvalidTravelClaimError(
                "kjørebok mot konto 7080/2060 gjelder enkeltpersonforetak (ENK). "
                "For AS og andre arbeidsgivere føres kjøregodtgjørelse som reiseregning "
                "(konto 7100 mot 2910)"
            )
        if rate_scheme is not RateScheme.SKATTEETATEN_TREKKFRI:
            raise InvalidTravelClaimError(
                "kjørebok for ENK bruker alltid Skatteetatens sats (3,50 kr/km pluss "
                "skattefrie tillegg), ikke statens reiseregulativ"
            )
        if item.item_kind is not ItemKind.KJORING:
            raise InvalidTravelClaimError(
                "en kjørebok kan bare inneholde kjørelinjer (item_kind='kjoring')"
            )

    if claim_type is ClaimType.UTLEGG and item.item_kind is not ItemKind.UTLEGG:
        raise InvalidTravelClaimError(
            "en utleggsrapport kan bare inneholde utleggslinjer (item_kind='utlegg'). "
            "Bruk reiseregning når kjøring eller diett inngår"
        )

    if company_is_enk and item.item_kind in (ItemKind.DIETT, ItemKind.NATTILLEGG):
        raise EnkDiettNotAllowedError(
            "Enkeltpersonforetak (ENK) kan ikke kreve diett eller ulegitimert nattillegg etter "
            "fast sats (skatteloven § 6-1). Faktiske, dokumenterte utgifter til kost og losji på "
            "yrkesreise føres som utlegg med kvittering på konto 7140 eller 7160."
        )

    if item.item_kind is not ItemKind.DIETT and item.country_code and item.country_code.strip():
        raise InvalidTravelClaimError(
            "country_code (utenlandsdiett) kan bare brukes på diettlinjer (item_kind='diett')"
        )

    if item.item_kind is ItemKind.KJORING:
        if item.tax_code is not None and item.tax_code.strip() not in ("", NO_VAT_CODE):
            raise InvalidTravelClaimError("kjøregodtgjørelse er alltid uten mva (mva-kode 0)")
        if item.km is None:
            raise InvalidTravelClaimError("kjørelinje må oppgi antall kilometer")
        from_place = _clean_text(
            item.from_place,
            field="fra-adresse",
            max_len=MAX_PLACE,
            required=claim_type is ClaimType.KJOREBOK,
        )
        to_place = _clean_text(
            item.to_place,
            field="til-adresse",
            max_len=MAX_PLACE,
            required=claim_type is ClaimType.KJOREBOK,
        )
        vehicle_reg = normalise_vehicle_reg(item.vehicle_reg)
        raw_desc = (item.description or "").strip() or (claim_purpose or "").strip()
        if claim_type is ClaimType.KJOREBOK and not raw_desc:
            raise InvalidTravelClaimError(
                "kjørebok må oppgi formål for turen (på linjen eller i kravets formål)"
            )
        if not raw_desc:
            if from_place and to_place:
                raw_desc = f"Kjøring {from_place} - {to_place}"
            else:
                raw_desc = "Kjøregodtgjørelse"
        description = _clean_text(
            raw_desc, field="beskrivelse", max_len=MAX_DESCRIPTION, required=True
        )
        assert description is not None  # noqa: S101

        split = rate_rules.calculate_kjoring(
            rates,
            km=item.km,
            scheme=rate_scheme,
            passengers=item.passengers,
            trailer=item.trailer,
            off_road=item.off_road,
        )
        if claim_type is ClaimType.KJOREBOK:
            account_number = ENK_PRIVATE_CAR_ACCOUNT
            if item.account_number and item.account_number.strip() != ENK_PRIVATE_CAR_ACCOUNT:
                raise InvalidTravelClaimError("ENK kjørebok føres alltid på konto 7080")
        else:
            account_number = CAR_ALLOWANCE_ACCOUNT
            if item.account_number and item.account_number.strip() != CAR_ALLOWANCE_ACCOUNT:
                raise InvalidTravelClaimError(
                    "kjøregodtgjørelse på reiseregning føres på konto 7100"
                )

        odo_start, odo_end, tracking_source = _validate_trip_metadata(item)
        return TravelClaimItem(
            company_id=company.id,
            line_no=line_no,
            item_kind=ItemKind.KJORING.value,
            occurred_on=item.occurred_on,
            description=description,
            from_place=from_place,
            to_place=to_place,
            vehicle_reg=vehicle_reg,
            km=item.km.quantize(ORE),
            started_at=_normalize_utc(item.started_at),
            ended_at=_normalize_utc(item.ended_at),
            odometer_start=odo_start,
            odometer_end=odo_end,
            tracking_source=tracking_source,
            project_id=item.project_id,
            passengers=item.passengers,
            trailer=item.trailer,
            off_road=item.off_road,
            diett_type=None,
            quantity=1,
            breakfast_covered=False,
            lunch_covered=False,
            dinner_covered=False,
            gross_amount=split.total,
            currency="NOK",
            foreign_amount=None,
            exchange_rate=None,
            tax_code=NO_VAT_CODE,
            account_number=account_number,
            tax_free_amount=split.tax_free,
            taxable_amount=split.taxable,
        )

    if item.item_kind is ItemKind.DIETT:
        if item.tax_code is not None and item.tax_code.strip() not in ("", NO_VAT_CODE):
            raise InvalidTravelClaimError("diettgodtgjørelse er alltid uten mva (mva-kode 0)")
        if item.diett_type is None:
            raise InvalidTravelClaimError("diettlinje må oppgi diettype (diett_type)")
        normalized_country = (
            item.country_code.strip().upper()
            if item.country_code and item.country_code.strip()
            else None
        )
        split = rate_rules.calculate_diett(
            rates,
            diett_type=item.diett_type,
            scheme=rate_scheme,
            days=item.quantity,
            breakfast_covered=item.breakfast_covered,
            lunch_covered=item.lunch_covered,
            dinner_covered=item.dinner_covered,
            country_code=normalized_country,
        )
        if normalized_country is not None:
            foreign_entry = rate_rules.foreign_diett_rate(
                normalized_country, year=item.occurred_on.year
            )
            default_label = f"{foreign_entry.label} ({rates.diett[item.diett_type].label})"
        else:
            default_label = rates.diett[item.diett_type].label
        description = _clean_text(
            item.description or default_label,
            field="beskrivelse",
            max_len=MAX_DESCRIPTION,
            required=True,
        )
        assert description is not None  # noqa: S101
        account_number = DIETT_REPORTABLE_ACCOUNT
        if item.account_number and item.account_number.strip() != DIETT_REPORTABLE_ACCOUNT:
            raise InvalidTravelClaimError("diettgodtgjørelse etter sats føres på konto 7150")
        return TravelClaimItem(
            company_id=company.id,
            line_no=line_no,
            item_kind=ItemKind.DIETT.value,
            occurred_on=item.occurred_on,
            description=description,
            from_place=None,
            to_place=None,
            vehicle_reg=None,
            km=None,
            started_at=None,
            ended_at=None,
            odometer_start=None,
            odometer_end=None,
            tracking_source=TrackingSource.MANUAL.value,
            project_id=item.project_id,
            passengers=0,
            trailer=False,
            off_road=False,
            diett_type=item.diett_type.value,
            country_code=normalized_country,
            quantity=item.quantity,
            breakfast_covered=item.breakfast_covered,
            lunch_covered=item.lunch_covered,
            dinner_covered=item.dinner_covered,
            gross_amount=split.total,
            currency="NOK",
            foreign_amount=None,
            exchange_rate=None,
            tax_code=NO_VAT_CODE,
            account_number=account_number,
            tax_free_amount=split.tax_free,
            taxable_amount=split.taxable,
        )

    if item.item_kind is ItemKind.NATTILLEGG:
        if item.tax_code is not None and item.tax_code.strip() not in ("", NO_VAT_CODE):
            raise InvalidTravelClaimError("nattillegg er alltid uten mva (mva-kode 0)")
        split = rate_rules.calculate_nattillegg(rates, nights=item.quantity)
        description = _clean_text(
            item.description or "Ulegitimert nattillegg (innland)",
            field="beskrivelse",
            max_len=MAX_DESCRIPTION,
            required=True,
        )
        assert description is not None  # noqa: S101
        account_number = DIETT_REPORTABLE_ACCOUNT
        if item.account_number and item.account_number.strip() != DIETT_REPORTABLE_ACCOUNT:
            raise InvalidTravelClaimError("ulegitimert nattillegg føres på konto 7150")
        return TravelClaimItem(
            company_id=company.id,
            line_no=line_no,
            item_kind=ItemKind.NATTILLEGG.value,
            occurred_on=item.occurred_on,
            description=description,
            from_place=None,
            to_place=None,
            vehicle_reg=None,
            km=None,
            started_at=None,
            ended_at=None,
            odometer_start=None,
            odometer_end=None,
            tracking_source=TrackingSource.MANUAL.value,
            project_id=item.project_id,
            passengers=0,
            trailer=False,
            off_road=False,
            diett_type=None,
            quantity=item.quantity,
            breakfast_covered=False,
            lunch_covered=False,
            dinner_covered=False,
            gross_amount=split.total,
            currency="NOK",
            foreign_amount=None,
            exchange_rate=None,
            tax_code=NO_VAT_CODE,
            account_number=account_number,
            tax_free_amount=split.tax_free,
            taxable_amount=split.taxable,
        )

    # ItemKind.UTLEGG (receipt outlay)
    gross = _check_positive_money(item.gross_amount, field="bruttobeløp for utlegg")
    description = _clean_text(
        item.description,
        field="beskrivelse for utlegg",
        max_len=MAX_DESCRIPTION,
        required=True,
    )
    assert description is not None  # noqa: S101
    tax_code = (item.tax_code or "").strip() or NO_VAT_CODE
    if tax_code not in ALLOWED_OUTLAY_TAX_CODES:
        raise InvalidTravelClaimError(
            f"mva-kode {tax_code} kan ikke brukes på utlegg. "
            "Bruk kode 0 (ingen mva), 1 (25 %), 11 (15 %), 12 (11,11 %) eller 13 (12 %)"
        )
    if tax_code != NO_VAT_CODE and not vatstatus.registered_on(company, item.occurred_on):
        raise TaxCodeNotAllowedError(
            f"selskapet var ikke mva-registrert {item.occurred_on.isoformat()}, så mva-kode "
            f"{tax_code} kan ikke gi fradrag på utlegg. Bruk kode 0."
        )
    account_number = _resolve_outlay_account(item.account_number, accounts=accounts)
    return TravelClaimItem(
        company_id=company.id,
        line_no=line_no,
        item_kind=ItemKind.UTLEGG.value,
        occurred_on=item.occurred_on,
        description=description,
        from_place=None,
        to_place=None,
        vehicle_reg=None,
        km=None,
        project_id=item.project_id,
        passengers=0,
        trailer=False,
        off_road=False,
        diett_type=None,
        country_code=None,
        quantity=1,
        breakfast_covered=False,
        lunch_covered=False,
        dinner_covered=False,
        gross_amount=gross,
        currency=item.currency,
        foreign_amount=item.foreign_amount,
        exchange_rate=item.exchange_rate,
        tax_code=tax_code,
        account_number=account_number,
        tax_free_amount=gross,
        taxable_amount=ZERO,
    )


def _apply_totals(claim: TravelClaim, items: Sequence[TravelClaimItem]) -> None:
    total = sum((item.gross_amount for item in items), start=ZERO)
    if total > MAX_CLAIM_TOTAL_AMOUNT:
        raise InvalidAmountError("samlet beløp på kravet er for stort")
    claim.total_amount = total
    claim.tax_free_amount = sum((item.tax_free_amount for item in items), start=ZERO)
    claim.taxable_amount = sum((item.taxable_amount for item in items), start=ZERO)
