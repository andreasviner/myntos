"""Database column bounds, RF-1086 XSD numeric limits, and replay checks for aksjonaer.

Kept as a focused helper module shared by :mod:`myntos.aksjonaer.service`,
:mod:`myntos.aksjonaer._prefill_import`, :mod:`myntos.aksjonaer.xmlwriter.prefill`,
:mod:`myntos.aksjonaer.validation`, and :mod:`myntos.aksjonaer.compute` so
database write validation and pre-flight XSD compliance never drift.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import TYPE_CHECKING, overload

from myntos.aksjonaer.codes import EventType
from myntos.aksjonaer.errors import InvalidAksjonaerDataError
from myntos.aksjonaer.models import ShareEvent, Shareholder
from myntos.aksjonaer.validation import _dec_detail, _int_detail, event_details
from myntos.domain.arsoppgjor.findings import Finding, Severity
from myntos.domain.ledger.posting import quantize_money as _q2

if TYPE_CHECKING:
    from myntos.aksjonaer.compute import ClassSnapshot, ShareholderYearEvent

ZERO = Decimal("0.00")
_TWO = Decimal("0.01")
_SIX = Decimal("0.000001")

# PostgreSQL column limits from ``aksjonaer/models.py``:
# - Integer (PK / FK): signed 32-bit integer
# - BigInteger: signed 64-bit integer
# - PER_SHARE: Numeric(18, 6) -> strictly < 10**12 after 6-decimal rounding
# - MONEY: Numeric(38, 2) -> bounded safely below column precision
MAX_DB_INT32 = 2_147_483_647
MAX_DB_BIGINT = 9_223_372_036_854_775_807
MAX_DB_PER_SHARE = Decimal("999999999999.999999")
MAX_DB_MONEY = Decimal("999999999999999999.99")

# Official Skatteetaten RF-1086 / RF-1086-U XSD limits:
# - Heltall15091 / PosHeltall15 / BelopHeltall15: totalDigits="15"
# - Desimal1502DesimalerPositiv(Negativ): totalDigits="15", max 2 decimals
# - BelopDesimal1506DesimalerPositiv: totalDigits="15", pattern [0-9]{1,11}(\.[0-9]{1,6})?
MAX_RF1086_INT = 999_999_999_999_999
MAX_RF1086_TOTAL_DIGITS = 15
MAX_RF1086_PER_SHARE_INT_DIGITS = 11


# --- DB write/import validators (raise 422 before hitting Postgres DataError) ---


def is_valid_db_int32(value: int) -> bool:
    """Whether ``value`` fits a positive PostgreSQL ``INTEGER`` primary/foreign key."""
    return not isinstance(value, bool) and 1 <= value <= MAX_DB_INT32


def reject_nul_chars(value: str | None) -> str | None:
    """Reject NUL bytes that PostgreSQL text/JSONB columns refuse with 500."""
    if value is not None and "\x00" in value:
        raise InvalidAksjonaerDataError("feltet inneholder ugyldige tegn")
    return value


def require_db_share_count(value: int | None, label: str) -> None:
    if value is None:
        return
    if isinstance(value, bool) or value < 0:
        raise InvalidAksjonaerDataError(f"{label} kan ikke være negativt")
    if value > MAX_DB_BIGINT:
        raise InvalidAksjonaerDataError(f"{label} overstiger tillatt tallgrense")


@overload
def require_db_per_share_decimal(value: None, label: str) -> None: ...


@overload
def require_db_per_share_decimal(value: Decimal, label: str) -> Decimal: ...


def require_db_per_share_decimal(value: Decimal | None, label: str) -> Decimal | None:
    if value is None:
        return None
    if not value.is_finite() or value < Decimal("0"):
        raise InvalidAksjonaerDataError(f"{label} må være et ikke-negativt tall")
    if value.adjusted() >= 12:
        raise InvalidAksjonaerDataError(
            f"{label} overstiger tillatt grense (må være under 1 000 000 000 000)"
        )
    try:
        rounded = value.quantize(_SIX, rounding=ROUND_HALF_UP)
    except InvalidOperation as err:
        raise InvalidAksjonaerDataError(f"{label} overstiger tillatt tallgrense") from err
    if rounded > MAX_DB_PER_SHARE:
        raise InvalidAksjonaerDataError(
            f"{label} overstiger tillatt grense (må være under 1 000 000 000 000)"
        )
    # Clamp excessive negative exponents (e.g. ``1e-50000``) that overflow
    # PostgreSQL's 16383-digit NUMERIC wire scale while keeping normal values intact.
    exp = value.as_tuple().exponent
    if isinstance(exp, int) and exp < -6:
        return rounded
    return value


@overload
def require_db_money_decimal(value: None, label: str, *, allow_negative: bool = False) -> None: ...


@overload
def require_db_money_decimal(
    value: Decimal, label: str, *, allow_negative: bool = False
) -> Decimal: ...


def require_db_money_decimal(
    value: Decimal | None,
    label: str,
    *,
    allow_negative: bool = False,
) -> Decimal | None:
    if value is None:
        return None
    if not value.is_finite():
        raise InvalidAksjonaerDataError(f"{label} må være et gyldig tall")
    if not allow_negative and value < Decimal("0"):
        raise InvalidAksjonaerDataError(f"{label} må være et ikke-negativt tall")
    if value.adjusted() >= 18:
        raise InvalidAksjonaerDataError(f"{label} overstiger tillatt tallgrense")
    try:
        rounded = value.quantize(_TWO, rounding=ROUND_HALF_UP)
    except InvalidOperation as err:
        raise InvalidAksjonaerDataError(f"{label} overstiger tillatt tallgrense") from err
    if abs(rounded) > MAX_DB_MONEY:
        raise InvalidAksjonaerDataError(f"{label} overstiger tillatt tallgrense")
    exp = value.as_tuple().exponent
    if isinstance(exp, int) and exp < -2:
        return rounded
    return value


# --- RF-1086 XSD digit-limit predicates -------------------------------------


def exceeds_rf1086_int(value: int) -> bool:
    """Whether ``value`` violates RF-1086 XSD ``totalDigits="15"`` integer types."""
    return abs(int(value)) > MAX_RF1086_INT


def exceeds_rf1086_decimal_2(value: Decimal, *, allow_negative: bool = False) -> bool:
    """Whether ``value`` violates RF-1086 XSD ``Desimal1502`` (totalDigits=15, 0-2 decimals)."""
    if not value.is_finite():
        return True
    if value.adjusted() >= MAX_RF1086_TOTAL_DIGITS:
        return True
    try:
        rounded = value.quantize(_TWO, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return True
    if not allow_negative and rounded < Decimal("0"):
        return True
    if rounded == Decimal("0"):
        return False
    text = format(rounded, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return len(text.lstrip("-").replace(".", "")) > MAX_RF1086_TOTAL_DIGITS


def exceeds_rf1086_decimal_6(value: Decimal) -> bool:
    """Whether ``value`` violates RF-1086 XSD ``BelopDesimal1506`` (1-11 int digits, total<=15)."""
    if not value.is_finite():
        return True
    if value < Decimal("0") or value.adjusted() >= MAX_RF1086_PER_SHARE_INT_DIGITS:
        return True
    try:
        rounded = value.quantize(_SIX, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return True
    if rounded < Decimal("0"):
        return True
    if rounded == Decimal("0"):
        return False
    text = format(rounded, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    int_part = text.split(".", 1)[0]
    if len(int_part) > MAX_RF1086_PER_SHARE_INT_DIGITS:
        return True
    return len(text.replace(".", "")) > MAX_RF1086_TOTAL_DIGITS


def _xsd_limit_finding(message: str) -> Finding:
    return Finding(severity=Severity.FEIL, code="verdi_overstiger_xsd_grense", message=message)


def _formatted_decimal_2_len(value: Decimal) -> int:
    """Character length of ``value`` after RF-1086 2-decimal formatting (e.g. ``12.5``)."""
    rounded = value.quantize(_TWO, rounding=ROUND_HALF_UP)
    if rounded == Decimal("0"):
        return 1
    text = format(rounded, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return len(text)


def check_event_xsd_bounds(event: ShareEvent) -> list[Finding]:
    """Emit blocking ``FEIL`` if any event/line/detail field exceeds RF-1086 XSD digit limits."""
    details = event_details(event)
    exceeded = False

    if event.total_shares is not None and exceeds_rf1086_int(event.total_shares):
        exceeded = True
    if event.par_value_after is not None and exceeds_rf1086_decimal_6(event.par_value_after):
        exceeded = True
    if event.amount_per_share is not None and exceeds_rf1086_decimal_6(event.amount_per_share):
        exceeded = True
    if event.total_amount is not None and exceeds_rf1086_decimal_2(event.total_amount):
        exceeded = True
    if event.premium_amount is not None and exceeds_rf1086_decimal_2(event.premium_amount):
        exceeded = True

    for int_key in ("counterparty_shares", "parent_shares", "own_shares_transferred"):
        ival = _int_detail(details, int_key)
        if ival is not None and exceeds_rf1086_int(ival):
            exceeded = True
    for dec6_key in ("counterparty_par_value", "parent_par_value", "deleted_avg_premium"):
        d6 = _dec_detail(details, dec6_key)
        if d6 is not None and exceeds_rf1086_decimal_6(d6):
            exceeded = True
    for dec2_key in ("paid_in_capital_change", "paid_in_premium_change"):
        d2 = _dec_detail(details, dec2_key)
        if d2 is not None and exceeds_rf1086_decimal_2(d2):
            exceeded = True

    needs_line_par_delta = event.amount_per_share is None and (
        event.event_type == EventType.KAPITALFORHOYELSE_PALYDENDE.value
        or (
            event.event_type == EventType.KAPITALNEDSETTELSE.value
            and (event.subtype or "utbetaling").strip().casefold() == "utbetaling"
        )
    )

    for line in event.lines:
        line_shares = int(line.shares or 0)
        if exceeds_rf1086_int(line_shares):
            exceeded = True
        if line.amount is not None:
            if exceeds_rf1086_decimal_2(line.amount) or (
                event.event_type == EventType.UTBYTTE.value
                # RF-1086-U Aksjeutbytte-datadef-29169 is Tekst15 (maxLength=15),
                # so the decimal point counts toward the 15-character limit.
                and _formatted_decimal_2_len(line.amount) > MAX_RF1086_TOTAL_DIGITS
            ):
                exceeded = True
            elif needs_line_par_delta and line_shares > 0:
                line_delta_par = (line.amount / Decimal(line_shares)).quantize(
                    _SIX, rounding=ROUND_HALF_UP
                )
                if exceeds_rf1086_decimal_6(line_delta_par):
                    exceeded = True
        if line.paid_in_premium is not None and exceeds_rf1086_decimal_2(line.paid_in_premium):
            exceeded = True
        if line.withholding_tax is not None:
            if not line.withholding_tax.is_finite() or exceeds_rf1086_decimal_2(
                line.withholding_tax
            ):
                exceeded = True
            else:
                wt_whole = int(line.withholding_tax.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                if exceeds_rf1086_int(wt_whole):
                    exceeded = True

    if not exceeded:
        return []
    return [
        _xsd_limit_finding(
            f"Hendelsen {event.event_date.isoformat()} inneholder antall aksjer, pålydende eller "
            "beløp som overstiger Skatteetatens siffergrense i RF-1086 (maks 15 siffer, pålydende "
            "inntil 11 heltallssiffer og 6 desimaler)."
        )
    ]


def check_class_xsd_bounds(
    *,
    share_class_code: str,
    opening: ClassSnapshot,
    closing: ClassSnapshot,
    company_open_cap: Decimal,
    company_close_cap: Decimal,
    year_events_stamped: Sequence[tuple[ShareEvent, int, Decimal]],
    holder_counts: Sequence[tuple[int, int]],
) -> list[Finding]:
    """Emit blocking ``FEIL`` if class/company/shareholder figures violate RF-1086 XSD limits."""
    exceeded = False
    if exceeds_rf1086_decimal_2(company_open_cap) or exceeds_rf1086_decimal_2(company_close_cap):
        exceeded = True
    for snap in (opening, closing):
        if (
            exceeds_rf1086_int(snap.shares)
            or exceeds_rf1086_decimal_6(snap.par_value)
            or exceeds_rf1086_decimal_2(snap.share_capital)
            or exceeds_rf1086_decimal_2(snap.paid_in_capital, allow_negative=True)
            or exceeds_rf1086_decimal_2(snap.paid_in_premium)
        ):
            exceeded = True
    for o_cnt, c_cnt in holder_counts:
        if exceeds_rf1086_int(o_cnt) or exceeds_rf1086_int(c_cnt):
            exceeded = True
    for ev, shares_after, par_after in year_events_stamped:
        if exceeds_rf1086_int(shares_after) or exceeds_rf1086_decimal_6(par_after):
            exceeded = True
        if ev.event_type in (EventType.STIFTELSE.value, EventType.NYEMISJON.value):
            new_cnt = int(ev.total_shares or 0)
            if ev.premium_amount and ev.premium_amount > ZERO and new_cnt > 0:
                ovk_per = (ev.premium_amount / Decimal(new_cnt)).quantize(
                    _SIX, rounding=ROUND_HALF_UP
                )
                if exceeds_rf1086_decimal_6(ovk_per):
                    exceeded = True
        elif (
            ev.event_type == EventType.UTBYTTE.value
            and (ev.subtype or "Y").strip().upper() == "Y"
            and ev.amount_per_share is None
            and ev.total_amount
            and ev.total_amount > ZERO
        ):
            div_shares = (
                sum(
                    int(line.shares or 0)
                    for line in ev.lines
                    if int(line.shares or 0) > 0 and (line.amount or ZERO) > ZERO
                )
                or shares_after
            )
            if div_shares > 0:
                per_share = (ev.total_amount / Decimal(div_shares)).quantize(
                    _SIX, rounding=ROUND_HALF_UP
                )
                if exceeds_rf1086_decimal_6(per_share):
                    exceeded = True
        elif (
            ev.amount_per_share is None
            and ev.total_amount
            and shares_after > 0
            and (
                (
                    ev.event_type == EventType.FONDSEMISJON.value
                    and (ev.subtype or "nye_aksjer").strip().casefold() == "okning_palydende"
                )
                or ev.event_type
                in (
                    EventType.KAPITALFORHOYELSE_PALYDENDE.value,
                    EventType.UTFISJONERING_PALYDENDE.value,
                )
                or (
                    ev.event_type == EventType.KAPITALNEDSETTELSE.value
                    and (ev.subtype or "utbetaling").strip().casefold()
                    in ("utbetaling", "tapsdekning")
                )
            )
        ):
            delta_par = (ev.total_amount / Decimal(shares_after)).quantize(
                _SIX, rounding=ROUND_HALF_UP
            )
            if exceeds_rf1086_decimal_6(delta_par):
                exceeded = True

    if not exceeded:
        return []
    return [
        _xsd_limit_finding(
            f"Aksjeklasse {share_class_code} har aksjeantall, pålydende eller kapitalbeløp som "
            "overstiger Skatteetatens siffergrense i RF-1086 (maks 15 siffer, pålydende inntil "
            "11 heltallssiffer og 6 desimaler)."
        )
    ]


# --- Replay bounds & mid-year holding / withholding checks ------------------


def _check_replay_bounds(state: ClassSnapshot, event: ShareEvent) -> list[Finding]:
    """Check event removals/reductions against pre-event shares, capital, paid-in, and premium."""
    findings: list[Finding] = []
    etype = EventType(event.event_type)
    if etype in (EventType.SPLEIS, EventType.FUSJON_AVGANG, EventType.FISJON_AVGANG):
        removed = int(event.total_shares or 0)
        if removed > state.shares:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="slettede_aksjer_overstiger_beholdning",
                    message=(
                        f"Hendelsen {event.event_date.isoformat()} sletter {removed} aksjer, "
                        f"men aksjeklassen har bare {state.shares} aksjer."
                    ),
                )
            )
    elif etype is EventType.KLASSEENDRING:
        if (event.subtype or "SD_INN").strip().upper() == "SD_UT":
            removed = int(event.total_shares or 0)
            if removed > state.shares:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="slettede_aksjer_overstiger_beholdning",
                        message=(
                            f"Hendelsen {event.event_date.isoformat()} sletter {removed} aksjer, "
                            f"men aksjeklassen har bare {state.shares} aksjer."
                        ),
                    )
                )
    elif etype is EventType.LIKVIDASJON:
        sub = (event.subtype or "L").strip().upper()
        if sub == "L":
            alloc = sum(int(line.shares or 0) for line in event.lines)
            stated = int(event.total_shares) if event.total_shares is not None else state.shares
            if stated != state.shares or alloc != state.shares:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="likvidasjon_sletter_ikke_alle",
                        message=(
                            f"Full likvidasjon {event.event_date.isoformat()} må slette samtlige "
                            f"{state.shares} aksjer i aksjeklassen (oppgitt {stated} samlet, "
                            f"{alloc} på aksjonærene)."
                        ),
                    )
                )
        else:
            removed = int(event.total_shares or 0)
            if removed > state.shares:
                findings.append(
                    Finding(
                        severity=Severity.FEIL,
                        code="slettede_aksjer_overstiger_beholdning",
                        message=(
                            f"Hendelsen {event.event_date.isoformat()} sletter {removed} aksjer, "
                            f"men aksjeklassen har bare {state.shares} aksjer."
                        ),
                    )
                )
    elif etype is EventType.KAPITALNEDSETTELSE:
        sub = (event.subtype or "utbetaling").strip().casefold()
        amt = _q2(event.total_amount or ZERO)
        if sub in ("utbetaling", "tapsdekning") and amt > state.share_capital:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="kapitalnedsettelse_overstiger_aksjekapital",
                    message=(
                        f"Kapitalnedsettelsen {event.event_date.isoformat()} ({amt} kr) "
                        f"overstiger aksjekapitalen i aksjeklassen ({state.share_capital} kr)."
                    ),
                )
            )
        elif sub == "overkurs" and amt > state.paid_in_premium:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="kapitalnedsettelse_overstiger_overkurs",
                    message=(
                        f"Tilbakebetalingen av overkurs {event.event_date.isoformat()} ({amt} kr) "
                        f"overstiger innbetalt overkurs i aksjeklassen "
                        f"({state.paid_in_premium} kr)."
                    ),
                )
            )
    elif etype is EventType.UTFISJONERING_PALYDENDE:
        amt = _q2(event.total_amount or ZERO)
        if amt > state.share_capital:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="kapitalnedsettelse_overstiger_aksjekapital",
                    message=(
                        f"Kapitalnedsettelsen {event.event_date.isoformat()} ({amt} kr) "
                        f"overstiger aksjekapitalen i aksjeklassen ({state.share_capital} kr)."
                    ),
                )
            )
    elif etype is EventType.TILBAKEBETALING_KAPITAL:
        amt = _q2(event.total_amount or ZERO)
        if amt > state.paid_in_capital:
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="tilbakebetaling_overstiger_innbetalt_kapital",
                    message=(
                        f"Tilbakebetalingen av innbetalt kapital {event.event_date.isoformat()} "
                        f"({amt} kr) overstiger innbetalt aksjekapital i aksjeklassen "
                        f"({state.paid_in_capital} kr)."
                    ),
                )
            )
    return findings


def check_mid_year_negative_holdings(
    before: Mapping[int, int],
    after: Mapping[int, int],
    event: ShareEvent,
    holder_by_id: Mapping[int, Shareholder],
) -> list[Finding]:
    """Emit blocking ``FEIL`` when an event drops a shareholder's holding below zero mid-year."""
    findings: list[Finding] = []
    for hid in dict.fromkeys(line.shareholder_id for line in event.lines):
        after_bal = after.get(hid, 0)
        before_bal = before.get(hid, 0)
        if after_bal < 0 and after_bal < before_bal:
            holder = holder_by_id.get(hid)
            holder_name = holder.name if holder is not None else f"ID {hid}"
            findings.append(
                Finding(
                    severity=Severity.FEIL,
                    code="negativ_beholdning_underveis",
                    message=(
                        f"Aksjonæren «{holder_name}» får negativ aksjebeholdning ({after_bal}) "
                        f"etter hendelsen {event.event_date.isoformat()}. Kontroller rekkefølgen "
                        "og tidspunktet for hendelsene."
                    ),
                )
            )
    return findings


def check_shareholder_withholding_consistency(
    holder: Shareholder,
    events: Sequence[ShareholderYearEvent],
) -> list[Finding]:
    """Emit blocking ``FEIL`` if a shareholder has conflicting withholding tax country/rate."""
    wt_pairs = {
        (
            (se.line.withholding_tax_country or "").strip().upper(),
            se.line.withholding_tax_rate,
        )
        for se in events
        if se.event.event_type == EventType.UTBYTTE.value
        and se.line.withholding_tax is not None
        and se.line.withholding_tax_rate is not None
        and (se.line.withholding_tax_country or "").strip()
    }
    if len(wt_pairs) <= 1:
        return []
    return [
        Finding(
            severity=Severity.FEIL,
            code="kildeskatt_ulike_satser",
            message=(
                f"Aksjonæren «{holder.name}» har ulike kildeskattesatser eller landkoder på "
                "flere utbytter i samme år. Skatteetatens RF-1086-U tillater bare en "
                "kildeskattesats og landkode per aksjonær i året."
            ),
        )
    ]
