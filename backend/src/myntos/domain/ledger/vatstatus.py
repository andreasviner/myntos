"""Whether a company was VAT-registered on a given day, and what follows from it.

Pure functions over a :class:`~myntos.domain.ledger.models.Company`, so the rule
is in one place and testable without a database.

**Registration is a property of a date.** ``company.vat_registered`` says what
is true now; ``vat_registered_from`` says since when; ``vat_registered_until``
says until when (inclusive) for a company that deregistered or is deregistering.
A purchase dated before registration took effect carried no right to deduct,
and an entry dated after deregistration carries no VAT, while late invoices or
corrections dated on or before ``vat_registered_until`` still retain full VAT
codes so they book accurately into the registered period's VAT return. Every
caller asks :func:`registered_on` with the entry's own date.

**What it decides, and what it never touches.** It decides the VAT code the
cash-flow register *proposes* for a new entry and the codes it *accepts* for
one. It never rewrites a posted voucher: a voucher is history (bokføringsloven),
it already carries the code and the rate it was posted with, and switching the
company's status is a statement about entries yet to come. A business that
registers in May does not thereby acquire deductions on April's purchases
through Myntos; that is tilbakegående avgiftsoppgjør (merverdiavgiftsloven
§ 8-6), which is a claim made in a melding, not an edit.

What an unregistered business gets, and why:

- **No VAT split.** It has no right to deduct input VAT
  (merverdiavgiftsloven § 8-1 gives it to registered businesses), so the whole
  amount it paid is the cost. Splitting 25 % off onto 2710 would put a
  receivable from Skatteetaten on the balance sheet that no melding will ever
  claim.
- **No output VAT on its sales.** It may not charge VAT, and it files no
  ordinary melding. Its sales are booked gross with code 0.
- **The reverse-charge codes without deduction stay open** (82, 84, 87, 89, 92).
  An unregistered business that buys remote services from abroad does owe the
  VAT on them (merverdiavgiftsloven § 11-3) and reports it in a melding of the
  category ``omvendtAvgiftsplikt``, which Myntos does not file yet; the books
  can still say the debt is there.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date

from myntos.domain.ledger.chart import NO_VAT_CODE, STANDARD_TAX_CODES
from myntos.domain.ledger.models import Company
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.periods import PeriodType, UnknownPeriodError, parse_period_type, termin_for

#: SAF-T code for turnover outside the scope of the Value Added Tax Act (0 % VAT).
#: Allowed on pre-registration dates inside a company's first registered MVA
#: termin so mid-termin registrations can report pre-threshold turnover on the
#: first MVA-melding without claiming deductions or charging output VAT.
OUTSIDE_VAT_ACT_CODE = "6"

#: Codes an unregistered business may post with. Everything else either claims
#: a deduction or charges output VAT, and both belong to registered businesses.
UNREGISTERED_TAX_CODES: frozenset[str] = frozenset(
    {NO_VAT_CODE}
    | {
        seed.code
        for seed in STANDARD_TAX_CODES
        if seed.reverse_charge and not seed.deductible and seed.rate > 0
    }
)

#: Cash-flow categories that only make sense for a registered business, because
#: their account *is* a VAT account. Border VAT on a tollpass booked to 2710 by
#: an unregistered importer would be a deduction it has no right to; for it the
#: amount is part of what the goods cost, and belongs on the purchase.
REGISTERED_ONLY_TYPES: frozenset[str] = frozenset({"mva_innforsel", "refusjon_mva_innforsel"})


def registered_on(company: Company, day: date) -> bool:
    """Whether ``company`` was in Merverdiavgiftsregisteret on ``day``.

    A private individual without an organisasjonsnummer (``company.orgnr is
    None``) can never register in Merverdiavgiftsregisteret, so this returns
    ``False`` unconditionally for them.

    A business has a VAT registration window whenever ``vat_registered`` is True
    OR ``vat_registered_until`` is set (a deregistered company retaining its
    historical registration period for late invoices and corrections dated on
    or before ``vat_registered_until``). Both bounds are inclusive.
    """
    if company.orgnr is None:
        return False
    until = company.vat_registered_until
    if not company.vat_registered and until is None:
        return False
    since = company.vat_registered_from
    if since is not None and day < since:
        return False
    return until is None or day <= until


def parse_register_date(value: object) -> date | None:
    """Parse an ISO date string stored in a Brønnøysund register snapshot, or return ``None``."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if len(raw) < 10:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def effective_registered_from(
    company: Company, register_unit: Mapping[str, object] | None = None
) -> date | None:
    """Best known start date for ``company``'s VAT registration.

    An explicit ``company.vat_registered_from`` always wins so a user-chosen
    effective date (for example a retroactive registration termin from
    Skatteetaten's vedtak) is never overridden by Brønnøysund's register date.
    When it is unset, fall back to the stored Enhetsregisteret snapshot:
    ``registered_in_vat_register_on`` first, and then ``established_on`` /
    ``registered_on`` because a company cannot have owed MVA before it existed.
    """
    if company.vat_registered_from is not None:
        return company.vat_registered_from
    if register_unit is None or (
        not company.vat_registered and company.vat_registered_until is None
    ):
        return None
    inferred = (
        parse_register_date(register_unit.get("registered_in_vat_register_on"))
        or parse_register_date(register_unit.get("established_on"))
        or parse_register_date(register_unit.get("registered_on"))
    )
    if inferred is None:
        return None
    if company.vat_registered_until is not None and inferred > company.vat_registered_until:
        return None
    return inferred


def was_registered_during(
    company: Company,
    start: date,
    end: date,
    *,
    register_unit: Mapping[str, object] | None = None,
) -> bool:
    """Whether ``company`` was VAT-registered on at least one day in ``[start, end]``.

    When ``register_unit`` (a stored Enhetsregisteret snapshot) is passed and
    ``company.vat_registered_from`` is unset, its registration/founding date
    bounds the start so pre-registration terms are not treated as active.
    """
    if company.orgnr is None:
        return False
    if start > end:
        return False
    until = company.vat_registered_until
    if not company.vat_registered and until is None:
        return False
    since = effective_registered_from(company, register_unit)
    if since is not None and until is not None and since > until:
        return False
    if since is not None and since > end:
        return False
    return until is None or until >= start


def _company_period_type(company: Company) -> PeriodType:
    """Return ``company``'s configured VAT termin length, falling back to two-monthly."""
    raw = getattr(company, "vat_period_type", None) or PeriodType.TO_MAANEDER.value
    try:
        return parse_period_type(raw)
    except UnknownPeriodError:
        return PeriodType.TO_MAANEDER


def is_pre_registration_in_first_termin(company: Company, day: date) -> bool:
    """Whether ``day`` is before ``vat_registered_from`` yet inside the first registered termin.

    When a company crosses the 50 000 kr threshold and registers mid-termin
    (for instance ``vat_registered_from = 2026-10-15`` inside 5. termin
    September-October, or mid-year on an annual termin), the company files an
    ordinary MVA-melding for that whole termin. Pre-threshold sales earlier in
    the same termin carry no VAT (0 %) and may be reported under SAF-T code 6
    («Omsetning utenfor merverdiavgiftsloven») without claiming deductions or
    charging output VAT.

    Returns False for ``omvendtAvgiftsplikt`` companies (whose quarterly
    melding forbids code 6) and for dates in earlier termins before
    registration (which must not receive reportable code-6 lines because no
    MVA-melding is filed for those termins).
    """
    if company.orgnr is None:
        return False
    if not company.vat_registered and company.vat_registered_until is None:
        return False
    since = company.vat_registered_from
    if since is None or day >= since:
        return False
    if company.vat_registered_until is not None and since > company.vat_registered_until:
        return False
    if getattr(company, "vat_category", None) == Meldingskategori.OMVENDT_AVGIFTSPLIKT.value:
        return False
    first_termin = termin_for(_company_period_type(company), since)
    return first_termin.start <= day < since


def allowed_tax_codes(registered: bool) -> frozenset[str] | None:
    """The codes a new entry may carry, or ``None`` for "any the company has"."""
    return None if registered else UNREGISTERED_TAX_CODES


def allowed_tax_codes_on(company: Company, day: date) -> frozenset[str] | None:
    """The codes a new entry dated ``day`` may carry, or ``None`` for any code.

    Private individuals without an organisasjonsnummer cannot be registered for
    VAT or file reverse-charge VAT returns, so only ``NO_VAT_CODE`` (``0``) is
    allowed.

    For businesses, extends :func:`allowed_tax_codes` with SAF-T code ``6``
    (0 %, outside the VAT act) for dates before ``vat_registered_from`` that
    fall inside the company's first registered MVA termin.
    """
    if company.orgnr is None:
        return frozenset({NO_VAT_CODE})
    if registered_on(company, day):
        return None
    if is_pre_registration_in_first_termin(company, day):
        return UNREGISTERED_TAX_CODES | {OUTSIDE_VAT_ACT_CODE}
    return UNREGISTERED_TAX_CODES


def code_refusal_reason(company: Company, code: str, day: date) -> str:
    """Norwegian explanation for why ``code`` cannot be used on ``day``."""
    if company.orgnr is None:
        return (
            f"privatperson uten organisasjonsnummer kan ikke bruke mva-kode {code}. "
            "Bruk mva-kode 0 (ingen mva)"
        )
    if code == OUTSIDE_VAT_ACT_CODE:
        since = company.vat_registered_from
        until = company.vat_registered_until
        is_reverse_charge_only = (
            getattr(company, "vat_category", None) == Meldingskategori.OMVENDT_AVGIFTSPLIKT.value
        )
        if (
            (company.vat_registered or until is not None)
            and not is_reverse_charge_only
            and since is not None
            and (until is None or since <= until)
            and day < since
        ):
            return (
                f"selskapet var ikke mva-registrert i terminen {day.isoformat()} tilhører "
                f"(registrert fra {since.isoformat()}), så mva-kode 6 hører ikke hjemme i "
                "en mva-melding for denne datoen. Før uten mva-kode (eller kode 0), eller "
                "omposter til kode 6 i første mva-termin under MVA-justeringer"
            )
        return (
            f"selskapet var ikke mva-registrert {day.isoformat()}, så det leveres ingen "
            "alminnelig mva-melding å rapportere mva-kode 6 i. Før uten mva-kode (eller kode 0)"
        )
    return (
        f"selskapet var ikke mva-registrert {day.isoformat()}, så mva-kode {code} kan ikke "
        "brukes: den gir fradrag eller krever inn mva"
    )


def default_tax_code(type_default: str, registered: bool) -> str:
    """The code to propose for a category, given the registration status.

    A registered business gets the catalogue's default, which states its own
    assumption next to it. An unregistered one gets code 0 for everything:
    gross to the category's account, nothing to 2700 or 2710.
    """
    return type_default if registered else NO_VAT_CODE
