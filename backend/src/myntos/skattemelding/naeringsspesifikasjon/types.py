"""Types, constants, section metadata, and input/output models for næringsspesifikasjon."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from myntos.domain.anlegg.saldo import SaldoSpecification
from myntos.domain.arsoppgjor.findings import Finding, Severity
from myntos.domain.verdipapirer.service import FritaksmetodenSummary

ZERO = Decimal("0.00")
_CENT = Decimal("0.01")
_HUNDRED = Decimal("100")
# Ten decimals of a percentage: what the XSD's Prosent allows, and enough that
# grunnlag x sats comes back to the øre for any saldo under a billion kroner.
_RATE = Decimal("0.0000000001")

# The id of the one share of the skattemessig resultat an AS has.
FORDELT_ID = "fordeltBeregnetNaeringsinntekt"

# Skatteetaten's tolerance between fordeltSkattemessigResultat and its own
# skattemessig resultat (N_AVVIK_SKATTEMESSIG_RESULTAT). Myntos sends its own
# figure exactly; this is what the review compares with when it explains a
# finding that came back.
FORDELT_TOLERANCE = Decimal("1000")

# Above both, an AS is not «små foretak» (regnskapsloven § 1-5 from FY 2024,
# retained under the 1 Jan 2027 § 1-5 simplification: two of three criteria,
# where the third, 50 årsverk, is not in the books; pre-2024 used § 1-6 limits
# of 70M sales / 35M assets / 50 årsverk).
SMALL_COMPANY_REVENUE = Decimal("168000000")
SMALL_COMPANY_BALANCE = Decimal("84000000")
SMALL_COMPANY_EMPLOYEES = 50
SMALL_COMPANY_REVENUE_PRE_2024 = Decimal("70000000")
SMALL_COMPANY_BALANCE_PRE_2024 = Decimal("35000000")


def small_company_thresholds(year: int) -> tuple[Decimal, Decimal, int, str]:
    """Return ``(revenue_limit, balance_limit, employee_limit, law_section)`` for ``year``."""
    if year >= 2024:
        return (SMALL_COMPANY_REVENUE, SMALL_COMPANY_BALANCE, SMALL_COMPANY_EMPLOYEES, "§ 1-5")
    return (
        SMALL_COMPANY_REVENUE_PRE_2024,
        SMALL_COMPANY_BALANCE_PRE_2024,
        SMALL_COMPANY_EMPLOYEES,
        "§ 1-6",
    )


# Above 20 million kroner in total assets, an ENK has full regnskapsplikt
# (regnskapsloven § 1-2 første ledd nr. 11; the other trigger, > 20 årsverk,
# is not in the books).
ENK_FULL_REGNSKAPSPLIKT_ASSETS = Decimal("20000000")

# Under ingenRegnskapsplikt, Skatteetaten auto-creates balance posts for each
# saldogruppe from saldoavskrevetAnleggsmiddel (Balanse.kt).
_SALDO_BALANCE_POST: dict[str, str] = {
    "a": "1280",
    "b": "1080",
    "c": "1238",
    "c2": "1238",
    "d": "1205",
    "e": "1221",
    "f": "1225",
    "g": "1117",
    "h": "1115",
    "i": "1105",
    "j": "1120",
}
_NEGATIVE_SALDO_EQUITY_GROUPS = frozenset({"a", "c", "c2", "d", "j"})

# Posts the controls refuse with a minus sign (N_FEIL_NEGATIV_*). Others may be
# negative: a bank account overdrawn at year end is a negative 1920.
_NEVER_NEGATIVE = frozenset({"2080", "6998", "7099"})


class Regnskapsplikt(enum.StrEnum):
    FULL = "fullRegnskapsplikt"
    BEGRENSET = "begrensetRegnskapsplikt"
    INGEN = "ingenRegnskapsplikt"

    @property
    def text(self) -> str:
        """In a sentence a person reads: «full regnskapsplikt»."""
        return {
            Regnskapsplikt.FULL: "full regnskapsplikt",
            Regnskapsplikt.BEGRENSET: "begrenset regnskapsplikt",
            Regnskapsplikt.INGEN: "ingen regnskapsplikt",
        }[self]


class Virksomhetstype(enum.StrEnum):
    ENKELTPERSONFORETAK = "enkeltpersonforetak"
    # Every company that is not one of the special kinds (banks, insurers,
    # samvirkeforetak, NOKUS, SDF): an AS is «øvrig selskap».
    OEVRIG_SELSKAP = "oevrigSelskap"


SMALL_COMPANY_RULES = "regnskapslovensReglerForSmaaForetak"
GENERAL_RULES = "regnskapslovensAlminneligeRegler"


@dataclass(frozen=True)
class _Section:
    category: str
    #: Where its lines go, from the root, and the element each line is.
    path: tuple[str, ...]
    item: str
    #: Read as credit less debit: income, liabilities, equity.
    credit_side: bool
    #: On the result side; otherwise the balance.
    result: bool


SECTIONS: dict[str, _Section] = {
    section.category: section
    for section in (
        _Section(
            "salgsinntekt",
            ("resultatregnskap", "driftsinntekt", "salgsinntekt"),
            "inntekt",
            True,
            True,
        ),
        _Section(
            "annenDriftsinntekt",
            ("resultatregnskap", "driftsinntekt", "annenDriftsinntekt"),
            "inntekt",
            True,
            True,
        ),
        _Section(
            "varekostnad",
            ("resultatregnskap", "driftskostnad", "varekostnad"),
            "kostnad",
            False,
            True,
        ),
        _Section(
            "loennskostnad",
            ("resultatregnskap", "driftskostnad", "loennskostnad"),
            "kostnad",
            False,
            True,
        ),
        _Section(
            "annenDriftskostnad",
            ("resultatregnskap", "driftskostnad", "annenDriftskostnad"),
            "kostnad",
            False,
            True,
        ),
        _Section("finansinntekt", ("resultatregnskap", "finansinntekt"), "inntekt", True, True),
        _Section("finanskostnad", ("resultatregnskap", "finanskostnad"), "kostnad", False, True),
        _Section("skattekostnad", ("resultatregnskap", "skattekostnad"), "kostnad", False, True),
        _Section(
            "balanseverdiForAnleggsmiddel",
            ("balanseregnskap", "anleggsmiddel", "balanseverdiForAnleggsmiddel"),
            "balanseverdi",
            False,
            False,
        ),
        _Section(
            "balanseverdiForOmloepsmiddel",
            ("balanseregnskap", "omloepsmiddel", "balanseverdiForOmloepsmiddel"),
            "balanseverdi",
            False,
            False,
        ),
        _Section(
            "langsiktigGjeld",
            ("balanseregnskap", "gjeldOgEgenkapital", "langsiktigGjeld"),
            "gjeld",
            True,
            False,
        ),
        _Section(
            "kortsiktigGjeld",
            ("balanseregnskap", "gjeldOgEgenkapital", "kortsiktigGjeld"),
            "gjeld",
            True,
            False,
        ),
        _Section(
            "egenkapital",
            ("balanseregnskap", "gjeldOgEgenkapital", "egenkapital"),
            "kapital",
            True,
            False,
        ),
    )
}

# The categories on the result side whose amounts reduce the result.
_COST_CATEGORIES = frozenset(
    s.category for s in SECTIONS.values() if s.result and not s.credit_side
)
_EQUITY = "egenkapital"
_TAX = "skattekostnad"


def _money(value: Decimal) -> Decimal:
    return value.quantize(_CENT)


# --- What goes in ------------------------------------------------------------------------


@dataclass(frozen=True)
class AccountFigures:
    """One account in one year, as the SAF-T snapshot has it. Debit less credit."""

    number: str
    name: str
    #: The næringsspesifikasjon post (SAF-T grouping) for the year; None when
    #: the account has none.
    category: str | None
    code: str | None
    opening: Decimal
    closing: Decimal


@dataclass(frozen=True)
class TemporaryDifferenceInput:
    """User- or prior-year-supplied midlertidigForskjell row for the næringsspesifikasjon."""

    type: str
    regnskapsmessig: Decimal | None = None
    skattemessig: Decimal | None = None
    regnskapsmessig_forrige: Decimal | None = None
    skattemessig_forrige: Decimal | None = None
    beskrivelse: str | None = None


@dataclass(frozen=True)
class JordbrukskontoSpec:
    """Active jordbrukskonto inputs and computed preview (skatteloven § 14-82)."""

    driftsenhet: str
    kommunenummer: str | None
    opening: Decimal
    transferred: Decimal
    rate_percent: Decimal
    basis: Decimal
    income: Decimal
    deduction: Decimal
    closing: Decimal


@dataclass(frozen=True)
class ToemmerkontoSpec:
    """Active skog og tømmerkonto inputs and computed preview (skatteloven § 14-81)."""

    driftsenhet: str
    opening: Decimal
    transferred: Decimal
    rate_percent: Decimal
    basis: Decimal
    income: Decimal
    deduction: Decimal
    closing: Decimal


@dataclass(frozen=True)
class Grunnlag:
    """Everything the næringsspesifikasjon is built from. Plain figures, no database."""

    year: int
    start: date
    end: date
    organisation_form: str | None
    #: Whether the year is closed in Myntos: the tax and the disposition are
    #: posted, so the equity on the balance includes the year's result.
    year_closed: bool
    #: Whether Enhetsregisteret names a revisor for the company.
    has_auditor: bool
    accounts: tuple[AccountFigures, ...]
    saldo: SaldoSpecification | None = None
    #: The company's last year: it was wound up, and ``end`` is the last day
    #: of its books (myntos.domain.arsoppgjor.winding_up).
    wound_up: bool = False
    #: ENK only: net private withdrawals (debit on 2060/2055) and cash injections
    #: (credit on 2060/2055) during the year before the closing voucher, so
    #: egenkapitalavstemming names them as ``privatkonto`` and ``kontantinnskudd``.
    private_withdrawals: Decimal = ZERO
    private_injections: Decimal = ZERO
    #: ENK with landbruk add-on: closing totals from ``buskap.year_count``, keyed
    #: by ``SpesifikasjonAvSkattemessigVarelager`` element name.
    farm_count_totals: tuple[tuple[str, Decimal], ...] = ()
    #: ENK with landbruk add-on: optional jordbrukskonto (§ 14-82) and
    #: skogOgToemmerkonto (§ 14-81) cards configured for the year.
    jordbrukskonto: JordbrukskontoSpec | None = None
    toemmerkonto: ToemmerkontoSpec | None = None
    #: AS only: fritaksmetoden permanent differences derived from owned_security.
    fritaksmetoden: FritaksmetodenSummary | None = None
    #: Prior-year / current-year midlertidige forskjeller (fullRegnskapsplikt).
    temporary_differences: tuple[TemporaryDifferenceInput, ...] = ()
    #: Optional override for egenkapitalavstemming/inngaaendeEgenkapital.
    opening_equity_override: Decimal | None = None
    #: The income year whose code lists and XSD schema are used to build and
    #: serialize this næringsspesifikasjon. Defaults to ``year``; set to
    #: ``year - 1`` when Skatteetaten requests a forhåndsfastsetting in last
    #: year's format (``fjoraaretsSkattemelding``).
    schema_year: int | None = None

    @property
    def effective_schema_year(self) -> int:
        return self.schema_year if self.schema_year is not None else self.year


@dataclass(frozen=True)
class EnkDocumentDetails:
    """ENK-specific inputs placed into the næringsspesifikasjon XML."""

    naeringstype: str = "annenNaering"
    kommunenummer: str | None = None
    naeringsbeskrivelse: str | None = None
    andel_innehaver: Decimal = Decimal("100")
    antall_maaneder: int = 12
    skjermingsgrunnlag: tuple[tuple[str, Decimal, Decimal], ...] = ()
    skjermingsrente: Decimal | None = None
    rentekostnad_foretaksgjeld: Decimal = ZERO
    kapitalinntekt: Decimal = ZERO
    kapitalkostnad: Decimal = ZERO
    formue_with_discount: Decimal | None = None
    formue_without_discount: Decimal | None = None
    formue_debt: Decimal | None = None


# --- What comes out ---------------------------------------------------------------------


@dataclass(frozen=True)
class Post:
    """One line of the result or the balance: a post, its amount, and the accounts behind it."""

    category: str
    code: str
    name: str
    #: As sent: the books' own side, turned round where Skatteetaten subtracts.
    amount: Decimal
    #: ``kategori`` ``negativ``: Skatteetaten subtracts it within its section.
    subtracted: bool
    #: As the books read it on the post's own side (income as credit, costs as
    #: debit), before any turning round. What the result is computed from.
    natural: Decimal
    accounts: tuple[str, ...]

    @property
    def result_side(self) -> bool:
        return SECTIONS[self.category].result


@dataclass(frozen=True)
class SaldoLine:
    """One saldo of the specification, with the rate that carries the year's choice."""

    key: str
    saldogruppe: str
    label: str
    opening: Decimal
    additions: Decimal
    grants: Decimal
    disposals: Decimal
    basis: Decimal
    depreciation: Decimal
    income: Decimal
    to_gain_loss_account: Decimal
    closing: Decimal
    #: The percentage sent, from which Skatteetaten computes the depreciation
    #: (or a negative saldo's income) of the year.
    rate_percent: Decimal
    physical: bool


@dataclass(frozen=True)
class LinearAssetLine:
    """Linearly depreciated time-limited right (§ 14-50) for ``lineaertavskrevetAnleggsmiddel``."""

    key: str
    label: str
    acquired_on: date | None
    disposed_on: date | None
    opening: Decimal
    additions: Decimal
    cost: Decimal
    useful_life_years: int | None
    grants: Decimal
    disposals: Decimal
    basis: Decimal
    depreciation: Decimal
    to_gain_loss_account: Decimal
    closing: Decimal


@dataclass(frozen=True)
class NonDepreciableAssetLine:
    """One non-depreciable asset (land, milk quota, art) for ``ikkeAvskrivbartAnleggsmiddel``."""

    key: str
    label: str
    acquired_on: date | None
    disposed_on: date | None
    opening: Decimal
    additions: Decimal
    grants: Decimal
    disposals: Decimal
    basis: Decimal
    to_gain_loss_account: Decimal
    closing: Decimal


@dataclass(frozen=True)
class GainLossLine:
    opening: Decimal
    gains: Decimal
    losses: Decimal
    income: Decimal
    deduction: Decimal
    closing: Decimal
    rate_percent: Decimal


@dataclass(frozen=True)
class PermanentDifference:
    type: str
    name: str
    amount: Decimal
    adds: bool


@dataclass(frozen=True)
class TemporaryDifferenceLine:
    """One resolved midlertidigForskjell row with Skatteetaten's exact change calculation."""

    type: str
    name: str
    tilleggskategori: str | None
    adds: bool
    regnskapsmessig: Decimal | None
    skattemessig: Decimal | None
    regnskapsmessig_forrige: Decimal | None
    skattemessig_forrige: Decimal | None
    beskrivelse: str | None
    forskjell: Decimal
    forskjell_forrige: Decimal
    endring: Decimal


@dataclass(frozen=True)
class EquityChange:
    type: str
    name: str
    amount: Decimal
    adds: bool


@dataclass(frozen=True)
class Naeringsspesifikasjon:
    year: int
    start: date
    end: date
    regnskapsplikt: Regnskapsplikt
    business_type: Virksomhetstype
    rules: str | None
    has_auditor: bool
    posts: tuple[Post, ...]
    saldi: tuple[SaldoLine, ...]
    gain_loss: GainLossLine | None
    permanent: tuple[PermanentDifference, ...]
    equity_opening: Decimal
    equity_changes: tuple[EquityChange, ...]
    equity_closing: Decimal
    # As Skatteetaten computes them from the inputs above.
    result: Decimal
    additions: Decimal
    deductions: Decimal
    temporary_change: Decimal
    taxable_result: Decimal
    findings: tuple[Finding, ...] = field(default=())
    #: The company's last year (see :class:`Grunnlag`).
    wound_up: bool = False
    #: Closing farm inventory totals from ``buskap.year_count`` for
    #: ``SpesifikasjonAvSkattemessigVarelager``.
    farm_count_totals: tuple[tuple[str, Decimal], ...] = ()
    jordbrukskonto: JordbrukskontoSpec | None = None
    toemmerkonto: ToemmerkontoSpec | None = None
    private_withdrawals: Decimal = ZERO
    private_injections: Decimal = ZERO
    linear_assets: tuple[LinearAssetLine, ...] = ()
    non_depreciable_assets: tuple[NonDepreciableAssetLine, ...] = ()
    temporary_differences: tuple[TemporaryDifferenceLine, ...] = ()
    #: The schema/code-list year this næringsspesifikasjon was built against
    #: (``year`` normally, or ``year - 1`` for ``fjoraaretsSkattemelding``).
    schema_year: int | None = None

    @property
    def effective_schema_year(self) -> int:
        return self.schema_year if self.schema_year is not None else self.year

    @property
    def is_enk(self) -> bool:
        return self.business_type is Virksomhetstype.ENKELTPERSONFORETAK

    @property
    def blocked(self) -> bool:
        return any(finding.severity is Severity.FEIL for finding in self.findings)

    @property
    def assets(self) -> Decimal:
        return sum((p.natural for p in self.posts if p.category.startswith("balanseverdi")), ZERO)

    @property
    def claims(self) -> Decimal:
        return sum(
            (
                p.natural
                for p in self.posts
                if not p.result_side and SECTIONS[p.category].credit_side
            ),
            ZERO,
        )
