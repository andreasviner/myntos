"""Business logic for travel claims (reiseregning), employee outlays (utlegg), and ENK kjørebok.

All writes follow the same transaction boundary as the rest of Myntos: nothing
here commits, so creating, booking, paying out, or reversing a claim with its
vouchers and explanations succeeds atomically or rolls back cleanly.

**Accounting model:**
- AS / employer ``reiseregning`` and ``utlegg`` book onto ``7100`` (mileage),
  ``7150`` (diett and nattillegg), and ``7140``/``7160`` (receipt outlays, with
  net + ``2710`` input VAT split when VAT-registered and a deductible input VAT
  code is selected), crediting ``2910 Gjeld til ansatte``. Payout debits
  ``2910`` and credits ``1920 Bankinnskudd`` (or ``1900 Kontanter``).
- ENK ``kjorebok`` enforces the statutory ``< 6 000 km/year`` cumulative cap
  per vehicle (at ``>= 6 000 km`` the car becomes a yrkesbil taxed on actual
  operating costs instead of the flat ``3.50 kr/km`` deduction) and books
  VAT-free Debit ``7080 Bruk av privat bil i næring (ENK)`` / Credit ``2060
  Privatkonto``.
- All vouchers land in the dedicated ``REISE`` journal and are reversed only
  through :func:`reverse_claim` with a written reason (bokføringsforskriften
  § 5-12), keeping claim status and ledger history strictly in sync.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, utc_now
from myntos.domain.arsoppgjor.closing import CLOSING_ACCOUNTS
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import Attachment, VoucherExplanation
from myntos.domain.identity.models import User
from myntos.domain.ledger import kontoplan, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    CAR_ALLOWANCE_ACCOUNT,
    DIETT_REPORTABLE_ACCOUNT,
    EMPLOYEE_PAYABLES_ACCOUNT,
    ENK_PRIVATE_CAR_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    NO_VAT_CODE,
    OUTPUT_VAT_ACCOUNT,
    PRIVATE_ACCOUNT,
    REISE_ACCOUNTS_BY_NUMBER,
    REISE_CLAIM_VOUCHER_TYPE,
    REISE_JOURNAL_DESCRIPTION,
    REISE_JOURNAL_ID,
    REISE_JOURNAL_TYPE,
    REISE_KJOREBOK_VOUCHER_TYPE,
    REISE_OUTLAY_VOUCHER_TYPE,
    REISE_PAYOUT_VOUCHER_TYPE,
    TRAVEL_NON_REPORTABLE_ACCOUNT,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    InactiveAccountError,
    InvalidAmountError,
    TaxCodeNotAllowedError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.lonn.errors import EmployeeNotFoundError
from myntos.domain.lonn.models import Employee
from myntos.domain.reise import autopass as autopass_parser
from myntos.domain.reise import rates as rate_rules
from myntos.domain.reise.errors import (
    ClaimNotApprovableError,
    ClaimNotBookableError,
    ClaimNotDeletableError,
    ClaimNotEditableError,
    ClaimNotPayableError,
    ClaimNotReversibleError,
    EnkDiettNotAllowedError,
    EnkKmCapExceededError,
    InvalidTravelClaimError,
    TravelClaimNotFoundError,
)
from myntos.domain.reise.models import (
    ClaimStatus,
    ClaimType,
    ItemKind,
    TravelClaim,
    TravelClaimItem,
)
from myntos.domain.reise.rates import (
    ENK_ANNUAL_KM_CAP,
    ENK_APPROACHING_KM_THRESHOLD,
    DiettType,
    RateScheme,
)
from myntos.integrations import norgesbank
from myntos.storage.base import DocumentStorage

MAX_CLAIMANT_NAME = 200
MAX_TITLE = 255
MAX_PURPOSE = 500
MAX_DESTINATION = 255
MAX_PLACE = 255
MAX_DESCRIPTION = 255
MAX_VEHICLE_REG = 32
MIN_EXPLANATION = 10
MAX_EXPLANATION = 4000

# Deductible domestic purchase VAT codes allowed on receipt outlays (utlegg),
# alongside "0" (no VAT / non-deductible food, tolls, foreign receipts).
ALLOWED_OUTLAY_TAX_CODES: frozenset[str] = frozenset({NO_VAT_CODE, "1", "11", "12", "13"})

_FORBIDDEN_OUTLAY_ACCOUNTS: frozenset[str] = (
    frozenset({INPUT_VAT_ACCOUNT, OUTPUT_VAT_ACCOUNT, ENK_PRIVATE_CAR_ACCOUNT}) | CLOSING_ACCOUNTS
)


def is_enk(company: Company) -> bool:
    """Whether ``company`` is an enkeltpersonforetak (sole proprietorship)."""
    return (company.organisation_form or "").strip().upper() == "ENK"


def normalise_vehicle_reg(raw: str | None) -> str | None:
    """Normalise a Norwegian vehicle registration identifier (e.g. 'ev 12345' -> 'EV12345')."""
    if raw is None:
        return None
    cleaned = "".join(raw.upper().split())
    if not cleaned:
        return None
    if len(cleaned) > MAX_VEHICLE_REG:
        raise InvalidTravelClaimError(f"registreringsnummer kan være høyst {MAX_VEHICLE_REG} tegn")
    return cleaned


# --- Input & output dataclasses --------------------------------------------------


@dataclass(frozen=True)
class ClaimItemInput:
    """Validated request shape for one line item on a travel claim."""

    item_kind: ItemKind
    occurred_on: date
    description: str = ""
    from_place: str | None = None
    to_place: str | None = None
    vehicle_reg: str | None = None
    km: Decimal | None = None
    passengers: int = 0
    trailer: bool = False
    off_road: bool = False
    diett_type: DiettType | None = None
    country_code: str | None = None
    quantity: int = 1
    breakfast_covered: bool = False
    lunch_covered: bool = False
    dinner_covered: bool = False
    gross_amount: Decimal | None = None
    currency: str = "NOK"
    foreign_amount: Decimal | None = None
    exchange_rate: Decimal | None = None
    tax_code: str | None = None
    account_number: str | None = None


@dataclass(frozen=True)
class ClaimInput:
    """Validated request shape for creating a travel claim or kjørebok."""

    claim_type: ClaimType
    claimant_name: str
    title: str
    items: tuple[ClaimItemInput, ...]
    employee_id: int | None = None
    purpose: str | None = None
    departure_at: datetime | None = None
    return_at: datetime | None = None
    destination: str | None = None
    rate_scheme: RateScheme = RateScheme.SKATTEETATEN_TREKKFRI


@dataclass(frozen=True)
class ClaimUpdateInput:
    """Partial update payload for a draft travel claim."""

    claimant_name: str | None = None
    employee_id: int | None = None
    clear_employee_id: bool = False
    title: str | None = None
    purpose: str | None = None
    clear_purpose: bool = False
    departure_at: datetime | None = None
    clear_departure_at: bool = False
    return_at: datetime | None = None
    clear_return_at: bool = False
    destination: str | None = None
    clear_destination: bool = False
    rate_scheme: RateScheme | None = None
    items: tuple[ClaimItemInput, ...] | None = None


@dataclass(frozen=True)
class ClaimAttachmentView:
    """One receipt attached to a booked travel claim's voucher."""

    id: int
    filename: str
    content_type: str
    byte_size: int


@dataclass(frozen=True)
class ClaimItemView:
    """One persisted line item read back for API responses and PDF rendering."""

    id: int
    line_no: int
    item_kind: ItemKind
    occurred_on: date
    description: str
    from_place: str | None
    to_place: str | None
    vehicle_reg: str | None
    km: Decimal | None
    passengers: int
    trailer: bool
    off_road: bool
    diett_type: DiettType | None
    country_code: str | None
    quantity: int
    breakfast_covered: bool
    lunch_covered: bool
    dinner_covered: bool
    gross_amount: Decimal
    currency: str
    foreign_amount: Decimal | None
    exchange_rate: Decimal | None
    tax_code: str | None
    account_number: str
    tax_free_amount: Decimal
    taxable_amount: Decimal


@dataclass(frozen=True)
class AutopassImportResult:
    """Outcome of appending AutoPASS / bompenger CSV rows to a draft travel claim."""

    claim_id: int
    imported_count: int
    skipped_count: int
    added_amount: Decimal
    warnings: tuple[str, ...]
    claim: ClaimView


@dataclass(frozen=True)
class ClaimView:
    """Full travel claim read back with linked voucher numbers, actors, and receipts."""

    id: int
    company_id: int
    claim_number: int
    claim_type: ClaimType
    status: ClaimStatus
    journal: str
    employee_id: int | None
    payroll_run_id: int | None
    claimant_name: str
    title: str
    purpose: str | None
    departure_at: datetime | None
    return_at: datetime | None
    destination: str | None
    rate_scheme: RateScheme
    total_amount: Decimal
    tax_free_amount: Decimal
    taxable_amount: Decimal
    transaction_id: int | None
    voucher_no: str | None
    payout_transaction_id: int | None
    payout_voucher_no: str | None
    reversal_transaction_id: int | None
    reversal_voucher_no: str | None
    payout_reversal_transaction_id: int | None
    payout_reversal_voucher_no: str | None
    approved_by_id: int | None
    approved_by_name: str | None
    approved_at: datetime | None
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime
    items: list[ClaimItemView]
    attachments: list[ClaimAttachmentView]


@dataclass(frozen=True)
class VehicleKmStatus:
    """Annual ENK kjørebok mileage status for one vehicle."""

    vehicle_reg: str | None
    booked_km: Decimal
    draft_km: Decimal
    booked_amount: Decimal
    cap_km: Decimal
    remaining_km: Decimal
    percent_used: Decimal
    approaching_cap: bool
    cap_reached: bool


@dataclass(frozen=True)
class KjorebokStatusView:
    """Company-level ENK kjørebok status for one calendar year."""

    company_id: int
    year: int
    is_enk: bool
    km_rate: Decimal
    cap_km: Decimal
    total_booked_km: Decimal
    total_draft_km: Decimal
    total_booked_amount: Decimal
    vehicles: list[VehicleKmStatus]


# --- Validation and calculation --------------------------------------------------


def _clean_text(value: str | None, *, field: str, max_len: int, required: bool) -> str | None:
    text = (value or "").strip()
    if not text:
        if required:
            raise InvalidTravelClaimError(f"{field} må fylles ut")
        return None
    if len(text) > max_len:
        raise InvalidTravelClaimError(f"{field} kan være høyst {max_len} tegn")
    return text


def _check_positive_money(value: Decimal | None, *, field: str) -> Decimal:
    if value is None or not isinstance(value, Decimal):
        raise InvalidAmountError(f"{field} må være et desimaltall")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidAmountError(f"{field} kan ikke ha brøkdeler av et øre")
    if value <= ZERO:
        raise InvalidAmountError(f"{field} må være større enn null")
    return value.quantize(ORE)


async def _company_accounts(db: AsyncSession, company: Company) -> dict[str, Account]:
    rows = await db.scalars(select(Account).where(Account.company_id == company.id))
    return {account.account_number: account for account in rows}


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


_RATE_QUANT = Decimal("0.000001")


def _check_positive_rate(value: Decimal, *, field: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidAmountError(f"{field} må være et gyldig desimaltall")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -6:
        raise InvalidAmountError(f"{field} kan ha høyst seks desimaler")
    if value <= ZERO:
        raise InvalidAmountError(f"{field} må være større enn null")
    return value.quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)


async def _resolve_fx_item(item: ClaimItemInput) -> ClaimItemInput:
    """Normalize currency and convert foreign-currency outlays via Norges Bank midkurs."""
    currency = (item.currency or "NOK").strip().upper()
    if len(currency) != 3 or not currency.isalpha():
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
            resolved_gross = posting.quantize_money(fx_amt * resolved_rate)
            if resolved_gross <= ZERO:
                raise InvalidAmountError("omregnet beløp i NOK må være større enn null")
    elif item.gross_amount is not None:
        resolved_gross = _check_positive_money(item.gross_amount, field="bruttobeløp for utlegg")
        resolved_rate = (resolved_gross / fx_amt).quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)
        if resolved_rate <= ZERO:
            raise InvalidAmountError("beregnet valutakurs må være større enn null")
    else:
        try:
            nb_rate = await norgesbank.rate_for(currency, on=item.occurred_on)
        except norgesbank.RateUnavailableError as exc:
            raise InvalidTravelClaimError(
                f"Fant ikke Norges Bank-midkurs for {currency} rundt "
                f"{item.occurred_on.isoformat()}. Oppgi valutakurs (exchange_rate) manuelt."
            ) from exc
        resolved_rate = nb_rate.kroner_per_unit.quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)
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
            passengers=item.passengers,
            trailer=item.trailer,
            off_road=item.off_road,
            diett_type=None,
            quantity=1,
            breakfast_covered=False,
            lunch_covered=False,
            dinner_covered=False,
            gross_amount=split.total,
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
            foreign_entry = rate_rules.foreign_diett_rate(normalized_country)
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
            passengers=0,
            trailer=False,
            off_road=False,
            diett_type=None,
            quantity=item.quantity,
            breakfast_covered=False,
            lunch_covered=False,
            dinner_covered=False,
            gross_amount=split.total,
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
    claim.total_amount = sum((item.gross_amount for item in items), start=ZERO)
    claim.tax_free_amount = sum((item.tax_free_amount for item in items), start=ZERO)
    claim.taxable_amount = sum((item.taxable_amount for item in items), start=ZERO)


# --- Queries and hydration -------------------------------------------------------


def _claim_query() -> Select[tuple[TravelClaim]]:
    return select(TravelClaim).options(selectinload(TravelClaim.items))


async def get_claim_row(
    db: AsyncSession, *, company: Company, claim_id: int, for_update: bool = False
) -> TravelClaim:
    """Load one claim scoped strictly to ``company.id`` or raise 404."""
    stmt = _claim_query().where(TravelClaim.id == claim_id, TravelClaim.company_id == company.id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    claim = await db.scalar(stmt)
    if claim is None:
        raise TravelClaimNotFoundError("finner ikke reiseregningen eller kjøreboken")
    return claim


async def _voucher_numbers(
    db: AsyncSession, company: Company, pks: Sequence[int | None]
) -> dict[int, str]:
    ids = sorted({pk for pk in pks if pk is not None})
    if not ids:
        return {}
    rows = await db.execute(
        select(Transaction.id, Transaction.transaction_id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(Journal.company_id == company.id, Transaction.id.in_(ids))
    )
    return {int(row[0]): str(row[1]) for row in rows}


async def _user_names(db: AsyncSession, user_ids: Sequence[int | None]) -> dict[int, str]:
    ids = sorted({uid for uid in user_ids if uid is not None})
    if not ids:
        return {}
    rows = await db.execute(select(User.id, User.full_name).where(User.id.in_(ids)))
    return {int(row[0]): str(row[1]) for row in rows}


async def _hydrate(
    db: AsyncSession, company: Company, claims: Sequence[TravelClaim]
) -> list[ClaimView]:
    if not claims:
        return []
    tx_pks: list[int | None] = []
    booked_pks: list[int] = []
    user_ids: list[int | None] = []
    for claim in claims:
        tx_pks.extend(
            (
                claim.transaction_pk,
                claim.payout_transaction_pk,
                claim.reversal_transaction_pk,
                claim.payout_reversal_transaction_pk,
            )
        )
        if claim.transaction_pk is not None:
            booked_pks.append(claim.transaction_pk)
        user_ids.extend((claim.approved_by_user_id, claim.created_by_user_id))

    voucher_map = await _voucher_numbers(db, company, tx_pks)
    user_map = await _user_names(db, user_ids)
    attachments_by_tx = await bilag_service.list_attachments(
        db, company=company, voucher_pks=booked_pks
    )

    views: list[ClaimView] = []
    for claim in claims:
        raw_attachments = (
            attachments_by_tx.get(claim.transaction_pk, [])
            if claim.transaction_pk is not None
            else []
        )
        views.append(
            ClaimView(
                id=claim.id,
                company_id=claim.company_id,
                claim_number=claim.claim_number,
                claim_type=ClaimType(claim.claim_type),
                status=ClaimStatus(claim.status),
                journal=REISE_JOURNAL_ID,
                employee_id=claim.employee_id,
                payroll_run_id=claim.payroll_run_id,
                claimant_name=claim.claimant_name,
                title=claim.title,
                purpose=claim.purpose,
                departure_at=claim.departure_at,
                return_at=claim.return_at,
                destination=claim.destination,
                rate_scheme=RateScheme(claim.rate_scheme),
                total_amount=claim.total_amount,
                tax_free_amount=claim.tax_free_amount,
                taxable_amount=claim.taxable_amount,
                transaction_id=claim.transaction_pk,
                voucher_no=(
                    voucher_map.get(claim.transaction_pk)
                    if claim.transaction_pk is not None
                    else None
                ),
                payout_transaction_id=claim.payout_transaction_pk,
                payout_voucher_no=(
                    voucher_map.get(claim.payout_transaction_pk)
                    if claim.payout_transaction_pk is not None
                    else None
                ),
                reversal_transaction_id=claim.reversal_transaction_pk,
                reversal_voucher_no=(
                    voucher_map.get(claim.reversal_transaction_pk)
                    if claim.reversal_transaction_pk is not None
                    else None
                ),
                payout_reversal_transaction_id=claim.payout_reversal_transaction_pk,
                payout_reversal_voucher_no=(
                    voucher_map.get(claim.payout_reversal_transaction_pk)
                    if claim.payout_reversal_transaction_pk is not None
                    else None
                ),
                approved_by_id=claim.approved_by_user_id,
                approved_by_name=(
                    user_map.get(claim.approved_by_user_id)
                    if claim.approved_by_user_id is not None
                    else None
                ),
                approved_at=claim.approved_at,
                created_by_id=claim.created_by_user_id,
                created_by_name=(
                    user_map.get(claim.created_by_user_id)
                    if claim.created_by_user_id is not None
                    else None
                ),
                created_at=claim.created_at,
                items=[
                    ClaimItemView(
                        id=item.id,
                        line_no=item.line_no,
                        item_kind=ItemKind(item.item_kind),
                        occurred_on=item.occurred_on,
                        description=item.description,
                        from_place=item.from_place,
                        to_place=item.to_place,
                        vehicle_reg=item.vehicle_reg,
                        km=item.km,
                        passengers=item.passengers,
                        trailer=item.trailer,
                        off_road=item.off_road,
                        diett_type=DiettType(item.diett_type) if item.diett_type else None,
                        country_code=item.country_code,
                        quantity=item.quantity,
                        breakfast_covered=item.breakfast_covered,
                        lunch_covered=item.lunch_covered,
                        dinner_covered=item.dinner_covered,
                        gross_amount=item.gross_amount,
                        currency=item.currency,
                        foreign_amount=item.foreign_amount,
                        exchange_rate=item.exchange_rate,
                        tax_code=item.tax_code,
                        account_number=item.account_number,
                        tax_free_amount=item.tax_free_amount,
                        taxable_amount=item.taxable_amount,
                    )
                    for item in claim.items
                ],
                attachments=[
                    ClaimAttachmentView(
                        id=att.id,
                        filename=att.filename,
                        content_type=att.content_type,
                        byte_size=att.byte_size,
                    )
                    for att in raw_attachments
                ],
            )
        )
    return views


async def list_claims(
    db: AsyncSession,
    *,
    company: Company,
    claim_type: ClaimType | None = None,
    status_filter: ClaimStatus | None = None,
    year: int | None = None,
) -> list[ClaimView]:
    """List travel claims and kjørebok entries for ``company``, newest first."""
    query = _claim_query().where(TravelClaim.company_id == company.id)
    if claim_type is not None:
        query = query.where(TravelClaim.claim_type == claim_type.value)
    if status_filter is not None:
        query = query.where(TravelClaim.status == status_filter.value)
    rows = list(
        await db.scalars(query.order_by(TravelClaim.claim_number.desc(), TravelClaim.id.desc()))
    )
    if year is not None:
        rows = [
            claim
            for claim in rows
            if any(item.occurred_on.year == year for item in claim.items)
            or (not claim.items and claim.created_at.year == year)
        ]
    return await _hydrate(db, company, rows)


async def get_claim(db: AsyncSession, *, company: Company, claim_id: int) -> ClaimView:
    """Return one hydrated travel claim or raise 404."""
    claim = await get_claim_row(db, company=company, claim_id=claim_id)
    return (await _hydrate(db, company, [claim]))[0]


async def hydrate_claims(
    db: AsyncSession, *, company: Company, claims: list[TravelClaim]
) -> list[ClaimView]:
    """Batch-hydrate a pre-filtered list of travel claims without N+1 queries."""
    return await _hydrate(db, company, claims)


# --- ENK kjørebok YTD tracking ---------------------------------------------------


async def _booked_enk_km_by_vehicle(
    db: AsyncSession, company: Company, year: int
) -> tuple[dict[str, Decimal], dict[str, Decimal]]:
    """Return ``(booked_km, booked_amount)`` per normalised vehicle key for ``year``."""
    rows = await db.execute(
        select(
            TravelClaimItem.vehicle_reg,
            func.coalesce(func.sum(TravelClaimItem.km), ZERO),
            func.coalesce(func.sum(TravelClaimItem.gross_amount), ZERO),
        )
        .join(TravelClaim, TravelClaim.id == TravelClaimItem.claim_id)
        .where(
            TravelClaim.company_id == company.id,
            TravelClaimItem.company_id == company.id,
            TravelClaim.claim_type == ClaimType.KJOREBOK.value,
            TravelClaim.status.in_((ClaimStatus.BOKFORT.value, ClaimStatus.UTBETALT.value)),
            TravelClaimItem.item_kind == ItemKind.KJORING.value,
            TravelClaimItem.occurred_on >= date(year, 1, 1),
            TravelClaimItem.occurred_on <= date(year, 12, 31),
        )
        .group_by(TravelClaimItem.vehicle_reg)
    )
    km_map: dict[str, Decimal] = {}
    amt_map: dict[str, Decimal] = {}
    for vehicle_reg, km_total, amt_total in rows:
        key = str(vehicle_reg) if vehicle_reg else ""
        km_map[key] = Decimal(str(km_total)).quantize(ORE)
        amt_map[key] = Decimal(str(amt_total)).quantize(ORE)
    return km_map, amt_map


async def kjorebok_status(db: AsyncSession, *, company: Company, year: int) -> KjorebokStatusView:
    """Return ENK kjørebok YTD mileage per vehicle against the statutory < 6 000 km cap."""
    rates = rate_rules.rates_for_year(year)
    booked_km_map, booked_amt_map = await _booked_enk_km_by_vehicle(db, company, year)

    draft_rows = await db.execute(
        select(
            TravelClaimItem.vehicle_reg,
            func.coalesce(func.sum(TravelClaimItem.km), ZERO),
        )
        .join(TravelClaim, TravelClaim.id == TravelClaimItem.claim_id)
        .where(
            TravelClaim.company_id == company.id,
            TravelClaimItem.company_id == company.id,
            TravelClaim.claim_type == ClaimType.KJOREBOK.value,
            TravelClaim.status.in_((ClaimStatus.UTKAST.value, ClaimStatus.GODKJENT.value)),
            TravelClaimItem.item_kind == ItemKind.KJORING.value,
            TravelClaimItem.occurred_on >= date(year, 1, 1),
            TravelClaimItem.occurred_on <= date(year, 12, 31),
        )
        .group_by(TravelClaimItem.vehicle_reg)
    )
    draft_km_map: dict[str, Decimal] = {}
    for vehicle_reg, km_total in draft_rows:
        key = str(vehicle_reg) if vehicle_reg else ""
        draft_km_map[key] = Decimal(str(km_total)).quantize(ORE)

    all_keys = sorted(set(booked_km_map) | set(draft_km_map))
    vehicles: list[VehicleKmStatus] = []
    for key in all_keys:
        booked_km = booked_km_map.get(key, ZERO)
        draft_km = draft_km_map.get(key, ZERO)
        booked_amt = booked_amt_map.get(key, ZERO)
        remaining = max(ZERO, rates.enk_km_cap - booked_km)
        percent_used = posting.quantize_money((booked_km / rates.enk_km_cap) * Decimal("100"))
        vehicles.append(
            VehicleKmStatus(
                vehicle_reg=key or None,
                booked_km=booked_km,
                draft_km=draft_km,
                booked_amount=booked_amt,
                cap_km=rates.enk_km_cap,
                remaining_km=remaining,
                percent_used=percent_used,
                approaching_cap=booked_km >= ENK_APPROACHING_KM_THRESHOLD,
                cap_reached=booked_km >= rates.enk_km_cap,
            )
        )

    return KjorebokStatusView(
        company_id=company.id,
        year=year,
        is_enk=is_enk(company),
        km_rate=rates.km_tax_free,
        cap_km=rates.enk_km_cap,
        total_booked_km=sum((v.booked_km for v in vehicles), start=ZERO),
        total_draft_km=sum((v.draft_km for v in vehicles), start=ZERO),
        total_booked_amount=sum((v.booked_amount for v in vehicles), start=ZERO),
        vehicles=vehicles,
    )


async def _enforce_enk_km_cap(db: AsyncSession, company: Company, claim: TravelClaim) -> None:
    """Refuse booking an ENK kjørebok if any vehicle would reach >= 6 000 km in a calendar year."""
    by_year_vehicle: dict[tuple[int, str], Decimal] = {}
    for item in claim.items:
        if item.item_kind != ItemKind.KJORING.value or item.km is None:
            continue
        key = (item.occurred_on.year, item.vehicle_reg or "")
        by_year_vehicle[key] = by_year_vehicle.get(key, ZERO) + item.km

    for (year, vehicle_key), batch_km in sorted(by_year_vehicle.items()):
        booked_km_map, _ = await _booked_enk_km_by_vehicle(db, company, year)
        ytd_km = booked_km_map.get(vehicle_key, ZERO)
        projected = ytd_km + batch_km
        if projected >= ENK_ANNUAL_KM_CAP:
            car_label = f"bil {vehicle_key}" if vehicle_key else "bilen"
            raise EnkKmCapExceededError(
                f"ENK kjørebok kan bare føres etter standardsats (3,50 kr/km) inntil "
                f"6 000 km per år per bil. For {car_label} i {year} er det allerede bokført "
                f"{ytd_km:.2f} km, og denne kjøreboken legger til {batch_km:.2f} km "
                f"(samlet {projected:.2f} km). Ved 6 000 km eller mer i næring regnes bilen "
                f"som yrkesbil, og faktiske bilkostnader skal føres på 7000-kontoer i stedet "
                f"for standardsats på konto 7080."
            )


# --- CRUD on drafts --------------------------------------------------------------


async def _next_claim_number(db: AsyncSession, company: Company) -> int:
    highest = await db.scalar(
        select(func.max(TravelClaim.claim_number)).where(TravelClaim.company_id == company.id)
    )
    return int(highest or 0) + 1


async def _resolve_employee_id(
    db: AsyncSession, company: Company, employee_id: int | None
) -> int | None:
    if employee_id is None:
        return None
    found = await db.scalar(
        select(Employee.id).where(Employee.id == employee_id, Employee.company_id == company.id)
    )
    if found is None:
        raise EmployeeNotFoundError("finner ikke den ansatte i dette selskapet")
    return int(found)


async def create_claim(
    db: AsyncSession,
    *,
    company: Company,
    data: ClaimInput,
    created_by_user_id: int | None,
) -> TravelClaim:
    """Create a new draft travel claim, outlay report, or ENK kjørebok."""
    claimant = _clean_text(
        data.claimant_name, field="navn på innsender", max_len=MAX_CLAIMANT_NAME, required=True
    )
    title = _clean_text(data.title, field="tittel", max_len=MAX_TITLE, required=True)
    purpose = _clean_text(data.purpose, field="formål", max_len=MAX_PURPOSE, required=False)
    destination = _clean_text(
        data.destination, field="reisemål", max_len=MAX_DESTINATION, required=False
    )
    assert claimant is not None and title is not None  # noqa: S101

    if data.departure_at and data.return_at and as_utc(data.return_at) < as_utc(data.departure_at):
        raise InvalidTravelClaimError("hjemkomsttidspunkt kan ikke være før avreisetidspunkt")
    if not data.items:
        raise InvalidTravelClaimError("kravet må ha minst en linje")

    resolved_employee_id = await _resolve_employee_id(db, company, data.employee_id)
    if resolved_employee_id is not None and data.claim_type is ClaimType.KJOREBOK:
        raise InvalidTravelClaimError("ENK kjørebok kan ikke kobles til en ansatt i lønn")

    accounts = await _company_accounts(db, company)
    resolved_items = [await _resolve_fx_item(item_in) for item_in in data.items]
    built_items = [
        _build_item(
            company=company,
            claim_type=data.claim_type,
            rate_scheme=data.rate_scheme,
            claim_purpose=purpose,
            line_no=idx,
            item=item_in,
            accounts=accounts,
        )
        for idx, item_in in enumerate(resolved_items, start=1)
    ]

    claim = TravelClaim(
        company_id=company.id,
        claim_number=await _next_claim_number(db, company),
        claim_type=data.claim_type.value,
        status=ClaimStatus.UTKAST.value,
        employee_id=resolved_employee_id,
        claimant_name=claimant,
        title=title,
        purpose=purpose,
        departure_at=data.departure_at,
        return_at=data.return_at,
        destination=destination,
        rate_scheme=data.rate_scheme.value,
        created_by_user_id=created_by_user_id,
    )
    claim.items = built_items
    _apply_totals(claim, built_items)
    db.add(claim)
    await db.flush()
    return claim


async def update_claim(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    data: ClaimUpdateInput,
) -> TravelClaim:
    """Edit a draft (utkast) travel claim and recompute its totals."""
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.status != ClaimStatus.UTKAST.value:
        raise ClaimNotEditableError(
            "bare utkast kan endres. Et godkjent eller bokført krav må ikke endres direkte"
        )
    # Prevent four-eyes approval bypass: once a draft claim is submitted to
    # attestering, editing its lines or amount would let the claimant inflate
    # the claim after rules were evaluated or step-1 was signed.
    from myntos.domain.attestering.models import (
        AttesteringRequest,
        DocumentKind,
        RequestStatus,
    )

    open_approval = await db.scalar(
        select(AttesteringRequest.id).where(
            AttesteringRequest.company_id == company.id,
            AttesteringRequest.document_kind == DocumentKind.REISE.value,
            AttesteringRequest.document_id == claim.id,
            AttesteringRequest.status.in_(
                (RequestStatus.VENTER.value, RequestStatus.DELVIS_GODKJENT.value)
            ),
        )
    )
    if open_approval is not None:
        raise ClaimNotEditableError(
            "kravet ligger til attestering og kan ikke endres før forespørselen er trukket tilbake "
            "eller avvist"
        )

    if data.claimant_name is not None:
        cleaned = _clean_text(
            data.claimant_name,
            field="navn på innsender",
            max_len=MAX_CLAIMANT_NAME,
            required=True,
        )
        assert cleaned is not None  # noqa: S101
        claim.claimant_name = cleaned
    if data.clear_employee_id:
        claim.employee_id = None
    elif data.employee_id is not None:
        if ClaimType(claim.claim_type) is ClaimType.KJOREBOK:
            raise InvalidTravelClaimError("ENK kjørebok kan ikke kobles til en ansatt i lønn")
        claim.employee_id = await _resolve_employee_id(db, company, data.employee_id)
    if data.title is not None:
        cleaned = _clean_text(data.title, field="tittel", max_len=MAX_TITLE, required=True)
        assert cleaned is not None  # noqa: S101
        claim.title = cleaned
    if data.clear_purpose:
        claim.purpose = None
    elif data.purpose is not None:
        claim.purpose = _clean_text(
            data.purpose, field="formål", max_len=MAX_PURPOSE, required=False
        )
    if data.clear_departure_at:
        claim.departure_at = None
    elif data.departure_at is not None:
        claim.departure_at = data.departure_at
    if data.clear_return_at:
        claim.return_at = None
    elif data.return_at is not None:
        claim.return_at = data.return_at
    if data.clear_destination:
        claim.destination = None
    elif data.destination is not None:
        claim.destination = _clean_text(
            data.destination, field="reisemål", max_len=MAX_DESTINATION, required=False
        )
    if (
        claim.departure_at
        and claim.return_at
        and as_utc(claim.return_at) < as_utc(claim.departure_at)
    ):
        raise InvalidTravelClaimError("hjemkomsttidspunkt kan ikke være før avreisetidspunkt")

    new_scheme = data.rate_scheme or RateScheme(claim.rate_scheme)
    claim.rate_scheme = new_scheme.value

    if data.items is not None:
        if not data.items:
            raise InvalidTravelClaimError("kravet må ha minst en linje")
        accounts = await _company_accounts(db, company)
        resolved_items = [await _resolve_fx_item(item_in) for item_in in data.items]
        claim.items.clear()
        await db.flush()
        rebuilt = [
            _build_item(
                company=company,
                claim_type=ClaimType(claim.claim_type),
                rate_scheme=new_scheme,
                claim_purpose=claim.purpose,
                line_no=idx,
                item=item_in,
                accounts=accounts,
            )
            for idx, item_in in enumerate(resolved_items, start=1)
        ]
        claim.items = rebuilt
        _apply_totals(claim, rebuilt)
    elif data.rate_scheme is not None:
        # Rate scheme changed without sending new items: recalculate existing items.
        accounts = await _company_accounts(db, company)
        existing_inputs = [
            ClaimItemInput(
                item_kind=ItemKind(existing.item_kind),
                occurred_on=existing.occurred_on,
                description=existing.description,
                from_place=existing.from_place,
                to_place=existing.to_place,
                vehicle_reg=existing.vehicle_reg,
                km=existing.km,
                passengers=existing.passengers,
                trailer=existing.trailer,
                off_road=existing.off_road,
                diett_type=DiettType(existing.diett_type) if existing.diett_type else None,
                country_code=existing.country_code,
                quantity=existing.quantity,
                breakfast_covered=existing.breakfast_covered,
                lunch_covered=existing.lunch_covered,
                dinner_covered=existing.dinner_covered,
                gross_amount=existing.gross_amount,
                currency=existing.currency,
                foreign_amount=existing.foreign_amount,
                exchange_rate=existing.exchange_rate,
                tax_code=existing.tax_code,
                account_number=existing.account_number,
            )
            for existing in claim.items
        ]
        claim.items.clear()
        await db.flush()
        rebuilt = [
            _build_item(
                company=company,
                claim_type=ClaimType(claim.claim_type),
                rate_scheme=new_scheme,
                claim_purpose=claim.purpose,
                line_no=idx,
                item=item_in,
                accounts=accounts,
            )
            for idx, item_in in enumerate(existing_inputs, start=1)
        ]
        claim.items = rebuilt
        _apply_totals(claim, rebuilt)

    await db.flush()
    return claim


async def import_autopass_csv(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    content: bytes,
) -> AutopassImportResult:
    """Parse an AutoPASS / Fremtind / Flyt / bompenger CSV and append outlays to a draft claim."""
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.status != ClaimStatus.UTKAST.value:
        raise ClaimNotEditableError(
            "bare utkast kan motta AutoPASS-import. Et godkjent eller bokført krav kan ikke endres"
        )
    if ClaimType(claim.claim_type) is ClaimType.KJOREBOK:
        raise InvalidTravelClaimError(
            "ENK kjørebok inneholder bare kjørelinjer. Opprett en reiseregning eller "
            "utleggsrapport for å importere AutoPASS-bompenger"
        )

    parsed = autopass_parser.parse_autopass_csv(content)
    accounts = await _company_accounts(db, company)
    next_line_no = max((item.line_no for item in claim.items), default=0) + 1
    added_amount = ZERO

    for offset, row in enumerate(parsed.rows):
        built = _build_item(
            company=company,
            claim_type=ClaimType(claim.claim_type),
            rate_scheme=RateScheme(claim.rate_scheme),
            claim_purpose=claim.purpose,
            line_no=next_line_no + offset,
            item=ClaimItemInput(
                item_kind=ItemKind.UTLEGG,
                occurred_on=row.occurred_on,
                description=row.description,
                gross_amount=row.amount,
                currency="NOK",
                tax_code=NO_VAT_CODE,
                account_number=TRAVEL_NON_REPORTABLE_ACCOUNT,
            ),
            accounts=accounts,
        )
        claim.items.append(built)
        added_amount += built.gross_amount

    _apply_totals(claim, claim.items)
    await db.flush()
    view = await get_claim(db, company=company, claim_id=claim.id)
    return AutopassImportResult(
        claim_id=claim.id,
        imported_count=len(parsed.rows),
        skipped_count=parsed.skipped_count,
        added_amount=added_amount.quantize(ORE),
        warnings=parsed.warnings,
        claim=view,
    )


async def delete_claim(db: AsyncSession, *, company: Company, claim_id: int) -> None:
    """Delete an unposted claim (utkast or godkjent); refuse posted/paid/reversed."""
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.payroll_run_id is not None:
        raise ClaimNotDeletableError(
            "kravet er koblet til en lønnskjøring og kan ikke slettes. Slett eller reverser "
            "lønnskjøringen først"
        )
    if claim.status not in (ClaimStatus.UTKAST.value, ClaimStatus.GODKJENT.value):
        raise ClaimNotDeletableError(
            "et bokført, utbetalt eller reversert krav kan ikke slettes (bokføringsloven). "
            "Bruk reversering hvis bokføringen var feil"
        )
    await db.delete(claim)
    await db.flush()


# --- Approval, booking, payout, reversal -----------------------------------------


async def approve_claim(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    approved_by_user_id: int | None,
    _via_attestering: bool = False,
) -> TravelClaim:
    """Approve a draft claim so it is ready for booking."""
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.status != ClaimStatus.UTKAST.value:
        raise ClaimNotApprovableError("bare krav med status «utkast» kan godkjennes")
    if not claim.items or claim.total_amount <= ZERO:
        raise InvalidTravelClaimError("kravet må ha minst en linje med positivt beløp")
    if not _via_attestering:
        from myntos.domain.attestering import service as attestering_service
        from myntos.domain.attestering.errors import ApprovalRequiredBeforePaymentError

        matched = await attestering_service.active_rule_for_travel_claim(db, company, claim)
        if matched is not None:
            raise ApprovalRequiredBeforePaymentError(
                f"krav nr. {claim.claim_number} omfattes av attesteringsregel «{matched.name}» "
                "og må godkjennes via attestering i stedet for direkte godkjenning"
            )
    if ClaimType(claim.claim_type) is ClaimType.KJOREBOK:
        await _enforce_enk_km_cap(db, company, claim)

    claim.status = ClaimStatus.GODKJENT.value
    claim.approved_by_user_id = approved_by_user_id
    claim.approved_at = utc_now()
    await db.flush()
    return claim


async def _reise_journal(db: AsyncSession, company: Company) -> Journal:
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company.id, Journal.journal_id == REISE_JOURNAL_ID
        )
    )
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=REISE_JOURNAL_ID,
            description=REISE_JOURNAL_DESCRIPTION,
            journal_type=REISE_JOURNAL_TYPE,
        )
        db.add(journal)
        await db.flush()
    return journal


async def _ensure_account(
    db: AsyncSession, company: Company, accounts: dict[str, Account], number: str
) -> Account:
    account = accounts.get(number)
    if account is None and number in REISE_ACCOUNTS_BY_NUMBER:
        account = await kontoplan.ensure_seeded_account(db, company=company, number=number)
        accounts[number] = account
    if account is None:
        raise AccountNotFoundError(f"kontoplanen har ingen konto {number}")
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {number} er deaktivert. Aktiver den i kontoplanen før bokføring"
        )
    return account


async def _resolve_tax_code(db: AsyncSession, company: Company, code: str) -> TaxCode:
    tax = await db.scalar(
        select(TaxCode)
        .options(selectinload(TaxCode.rates))
        .where(TaxCode.company_id == company.id, TaxCode.code == code)
    )
    if tax is None:
        raise InvalidTravelClaimError(f"selskapet har ingen mva-kode {code}")
    return tax


async def _write_explanation(
    db: AsyncSession, company: Company, transaction: Transaction, text: str
) -> None:
    db.add(
        VoucherExplanation(
            company_id=company.id,
            transaction_pk=transaction.id,
            text=text[:MAX_EXPLANATION],
        )
    )
    await db.flush()


def _default_posting_date(claim: TravelClaim, today: date) -> date:
    if claim.return_at is not None:
        return claim.return_at.date()
    if claim.items:
        return max(item.occurred_on for item in claim.items)
    return today


def _booking_explanation(claim: TravelClaim) -> str:
    kind_names = {
        ClaimType.REISEREGNING.value: "Reiseregning",
        ClaimType.UTLEGG.value: "Utleggsrapport",
        ClaimType.KJOREBOK.value: "ENK kjørebok",
    }
    label = kind_names.get(claim.claim_type, "Reisekrav")
    parts = [f"{label} nr. {claim.claim_number}: {claim.title} (innsender: {claim.claimant_name})"]
    if claim.purpose:
        parts.append(f"Formål: {claim.purpose}")
    if claim.claim_type == ClaimType.KJOREBOK.value:
        total_km = sum((item.km or ZERO for item in claim.items), start=ZERO)
        parts.append(f"Samlet kjørelengde: {total_km:.2f} km etter 3,50 kr/km (konto 7080/2060).")
    else:
        parts.append(
            f"Sum: {claim.total_amount:.2f} kr "
            f"(trekkfri del {claim.tax_free_amount:.2f} kr, "
            f"trekkpliktig del {claim.taxable_amount:.2f} kr)."
        )
    return " ".join(parts)


async def book_claim(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    today: date,
    posting_date: date | None = None,
    booked_by_user_id: int | None = None,
) -> tuple[TravelClaim, Transaction]:
    """Post a balanced double-entry voucher in the ``REISE`` journal for the claim."""
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.payroll_run_id is not None:
        raise ClaimNotBookableError(
            "kravet er koblet til en lønnskjøring og bokføres sammen med lønnskjøringen"
        )
    ctype = ClaimType(claim.claim_type)

    if ctype is ClaimType.KJOREBOK:
        if claim.status not in (ClaimStatus.UTKAST.value, ClaimStatus.GODKJENT.value):
            raise ClaimNotBookableError(
                "kjøreboken er allerede bokført eller reversert og kan ikke bokføres på nytt"
            )
    else:
        if claim.status == ClaimStatus.UTKAST.value:
            raise ClaimNotBookableError("reiseregningen eller utlegget må godkjennes før bokføring")
        if claim.status != ClaimStatus.GODKJENT.value:
            raise ClaimNotBookableError("kravet er allerede bokført, utbetalt eller reversert")

    if not claim.items or claim.total_amount <= ZERO:
        raise InvalidTravelClaimError("kravet må ha minst en linje med positivt beløp")

    from myntos.domain.attestering import service as attestering_service

    await attestering_service.assert_travel_claim_approved_for_booking_or_payout(db, company, claim)

    if ctype is ClaimType.KJOREBOK:
        if not is_enk(company):
            raise InvalidTravelClaimError("ENK kjørebok kan bare bokføres på enkeltpersonforetak")
        await _enforce_enk_km_cap(db, company, claim)

    book_date = posting_date or _default_posting_date(claim, today)
    financial_year = await ledger_service.ensure_financial_year(
        db, company, book_date.year, on=book_date
    )

    accounts = await _company_accounts(db, company)
    lines: list[TransactionLine] = []

    if ctype is ClaimType.KJOREBOK:
        car_account = await _ensure_account(db, company, accounts, ENK_PRIVATE_CAR_ACCOUNT)
        equity_account = await _ensure_account(db, company, accounts, PRIVATE_ACCOUNT)
        for item in claim.items:
            route = (
                f"{item.from_place} til {item.to_place}"
                if item.from_place and item.to_place
                else item.description
            )
            reg_suffix = f" ({item.vehicle_reg})" if item.vehicle_reg else ""
            km_label = f"{item.km:.2f} km" if item.km is not None else ""
            line_desc = f"{item.occurred_on.isoformat()} {route}{reg_suffix} {km_label}".strip()[
                :255
            ]
            lines.append(
                TransactionLine(
                    account=car_account,
                    description=line_desc,
                    debit=item.gross_amount,
                    credit=ZERO,
                )
            )
        lines.append(
            TransactionLine(
                account=equity_account,
                description=f"ENK kjørebok nr. {claim.claim_number}: {claim.title}"[:255],
                debit=ZERO,
                credit=claim.total_amount,
            )
        )
        voucher_type = REISE_KJOREBOK_VOUCHER_TYPE
    else:
        payable_account = await _ensure_account(db, company, accounts, EMPLOYEE_PAYABLES_ACCOUNT)
        vat_registered = vatstatus.registered_on(company, book_date)
        for item in claim.items:
            cost_account = await _ensure_account(db, company, accounts, item.account_number)
            item_tax_code = (item.tax_code or NO_VAT_CODE).strip() or NO_VAT_CODE
            if item.item_kind == ItemKind.UTLEGG.value and item_tax_code != NO_VAT_CODE:
                if not vat_registered:
                    raise TaxCodeNotAllowedError(
                        f"selskapet var ikke mva-registrert {book_date.isoformat()}, så mva-kode "
                        f"{item_tax_code} kan ikke gi mva-fradrag ved bokføring"
                    )
                tax = await _resolve_tax_code(db, company, item_tax_code)
                rate = posting.rate_on(tax, book_date)
                net, vat = posting.split_gross(item.gross_amount, rate)
                if net == ZERO:
                    net, vat = item.gross_amount, ZERO
                basis_line = TransactionLine(
                    account=cost_account,
                    description=item.description[:255],
                    debit=net,
                    credit=ZERO,
                )
                posting.set_tax_information(
                    basis_line, tax_code=tax, rate=rate, basis=net, amount=vat
                )
                lines.append(basis_line)
                if vat > ZERO:
                    input_vat = await _ensure_account(db, company, accounts, INPUT_VAT_ACCOUNT)
                    lines.append(
                        TransactionLine(
                            account=input_vat,
                            description=f"Inngående mva kode {item_tax_code} ({item.description})"[
                                :255
                            ],
                            debit=vat,
                            credit=ZERO,
                        )
                    )
            else:
                lines.append(
                    TransactionLine(
                        account=cost_account,
                        description=item.description[:255],
                        debit=item.gross_amount,
                        credit=ZERO,
                    )
                )

        lines.append(
            TransactionLine(
                account=payable_account,
                description=(
                    f"Gjeld til ansatt ({claim.claimant_name}), krav nr. {claim.claim_number}"
                )[:255],
                debit=ZERO,
                credit=claim.total_amount,
            )
        )
        voucher_type = (
            REISE_OUTLAY_VOUCHER_TYPE if ctype is ClaimType.UTLEGG else REISE_CLAIM_VOUCHER_TYPE
        )

    for idx, line in enumerate(lines, start=1):
        line.record_id = str(idx)

    journal = await _reise_journal(db, company)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=book_date.month,
        transaction_date=book_date,
        gl_posting_date=book_date,
        description=f"{claim.title} ({claim.claimant_name})"[:255],
        voucher_type=voucher_type,
        source_document_id=f"REISE-{claim.claim_number}",
        created_by_user_id=booked_by_user_id,
    )
    tx.lines = lines
    posting.post(tx)
    db.add(tx)
    await db.flush()
    await _write_explanation(db, company, tx, _booking_explanation(claim))

    if claim.approved_at is None:
        claim.approved_by_user_id = booked_by_user_id
        claim.approved_at = utc_now()
    claim.status = ClaimStatus.BOKFORT.value
    claim.transaction_pk = tx.id
    await db.flush()
    return claim, tx


async def payout_claim(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    today: date,
    paid_on: date | None = None,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    paid_by_user_id: int | None = None,
) -> tuple[TravelClaim, Transaction]:
    """Record payout of a booked reiseregning or utlegg: Dr 2910 / Cr 1920 (or 1900)."""
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.payroll_run_id is not None:
        raise ClaimNotPayableError(
            "kravet er koblet til en lønnskjøring og gjøres opp via lønnsutbetalingen (kan ikke "
            "utbetales separat her for å unngå dobbeltutbetaling)"
        )
    if ClaimType(claim.claim_type) is ClaimType.KJOREBOK:
        raise ClaimNotPayableError(
            "ENK kjørebok gjøres opp mot privatkonto (2060) ved bokføring og skal ikke "
            "utbetales som ansattgjeld"
        )
    if claim.status != ClaimStatus.BOKFORT.value or claim.payout_transaction_pk is not None:
        raise ClaimNotPayableError(
            "bare bokførte krav som ikke allerede er utbetalt kan registreres som utbetalt"
        )

    from myntos.domain.attestering import service as attestering_service

    await attestering_service.assert_travel_claim_approved_for_booking_or_payout(db, company, claim)

    pay_date = paid_on or today
    financial_year = await ledger_service.ensure_financial_year(
        db, company, pay_date.year, on=pay_date
    )

    accounts = await _company_accounts(db, company)
    payable_account = await _ensure_account(db, company, accounts, EMPLOYEE_PAYABLES_ACCOUNT)
    cash_account = await _ensure_account(db, company, accounts, payment_method.account_number)

    desc = f"Utbetaling krav nr. {claim.claim_number} til {claim.claimant_name}"[:255]
    journal = await _reise_journal(db, company)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=pay_date.month,
        transaction_date=pay_date,
        gl_posting_date=pay_date,
        description=desc,
        voucher_type=REISE_PAYOUT_VOUCHER_TYPE,
        source_document_id=f"REISE-{claim.claim_number}",
        created_by_user_id=paid_by_user_id,
    )
    tx.lines = [
        TransactionLine(
            record_id="1",
            account=payable_account,
            description=desc,
            debit=claim.total_amount,
            credit=ZERO,
        ),
        TransactionLine(
            record_id="2",
            account=cash_account,
            description=desc,
            debit=ZERO,
            credit=claim.total_amount,
        ),
    ]
    posting.post(tx)
    db.add(tx)
    await db.flush()
    await _write_explanation(
        db,
        company,
        tx,
        f"Utbetaling av krav nr. {claim.claim_number} ({claim.title}) til "
        f"{claim.claimant_name}, beløp {claim.total_amount:.2f} kr over konto "
        f"{payment_method.account_number}.",
    )

    claim.status = ClaimStatus.UTBETALT.value
    claim.payout_transaction_pk = tx.id
    await db.flush()
    return claim, tx


async def reverse_claim(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    explanation: str,
    created_by_user_id: int | None,
) -> tuple[TravelClaim, list[Transaction]]:
    """Reverse posted booking (and payout, if paid) vouchers with a written reason."""
    reason = explanation.strip()
    if len(reason) < MIN_EXPLANATION:
        raise InvalidTravelClaimError(
            f"begrunnelsen for reversering må være minst {MIN_EXPLANATION} tegn "
            "(bokføringsforskriften § 5-12)"
        )
    if len(reason) > MAX_EXPLANATION:
        raise InvalidTravelClaimError(f"begrunnelsen kan være høyst {MAX_EXPLANATION} tegn")

    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.payroll_run_id is not None:
        raise ClaimNotReversibleError(
            "kravet er koblet til en lønnskjøring. Reverser lønnskjøringen under Lønn først"
        )
    if claim.status not in (ClaimStatus.BOKFORT.value, ClaimStatus.UTBETALT.value):
        raise ClaimNotReversibleError("bare bokførte eller utbetalte krav kan reverseres")
    if claim.transaction_pk is None or claim.reversal_transaction_pk is not None:
        raise ClaimNotReversibleError("kravet har ingen u-reverserte bilag å reversere")

    targets: list[tuple[str, Transaction]] = []
    if claim.payout_transaction_pk is not None and claim.payout_reversal_transaction_pk is None:
        payout_tx = await ledger_service.get_voucher(
            db, company=company, voucher_pk=claim.payout_transaction_pk
        )
        targets.append(("payout", payout_tx))
    booking_tx = await ledger_service.get_voucher(
        db, company=company, voucher_pk=claim.transaction_pk
    )
    targets.append(("booking", booking_tx))

    # Validate every target period and financial year before posting any reversal
    # so a locked month or closed year never leaves a half-reversed claim.
    for _, original in targets:
        await ledger_service.ensure_financial_year(
            db, company, original.financial_year, on=original.gl_posting_date
        )

    reversals: list[Transaction] = []
    for role, original in targets:
        reversal = posting.build_reversal(
            original,
            transaction_id=await ledger_service._next_voucher_number(
                db, original.journal_id, original.financial_year
            ),
            gl_posting_date=original.gl_posting_date,
            period=original.period,
            financial_year=original.financial_year,
            description=f"Reversering av {original.transaction_id} (krav nr. {claim.claim_number})",
        )
        reversal.reverses_transaction_pk = original.id
        reversal.created_by_user_id = created_by_user_id
        posting.post(reversal)
        db.add(reversal)
        await db.flush()
        await _write_explanation(db, company, reversal, reason)
        reversals.append(reversal)
        if role == "payout":
            claim.payout_reversal_transaction_pk = reversal.id
        else:
            claim.reversal_transaction_pk = reversal.id

    claim.status = ClaimStatus.REVERSERT.value
    await db.flush()
    return claim, reversals


async def attach_receipt(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    claim_id: int,
    content: bytes,
    filename: str,
    uploaded_by_user_id: int | None,
) -> Attachment:
    """Attach a receipt PDF or image to a booked claim's ledger voucher."""
    claim = await get_claim_row(db, company=company, claim_id=claim_id, for_update=True)
    if claim.transaction_pk is None:
        raise ClaimNotBookableError(
            "kravet må bokføres før kvitteringer kan legges i bilagsarkivet"
        )
    tx = await ledger_service.get_voucher(db, company=company, voucher_pk=claim.transaction_pk)
    return await bilag_service.attach_document(
        db,
        storage,
        company=company,
        transaction=tx,
        content=content,
        filename=filename,
        uploaded_by_user_id=uploaded_by_user_id,
    )
