"""Dataclasses and rounding/parsing helpers for computed årsregnskap."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from myntos.aarsregnskap.compute.schema import ONE_KR, ZERO
from myntos.domain.arsoppgjor.findings import Finding, Severity
from myntos.domain.ledger.models import AccountType


@dataclass(frozen=True)
class LedgerAccountBalance:
    """One GL account's movement or closing balance (debit minus credit)."""

    account_number: str
    description: str
    account_type: AccountType
    net: Decimal  # debit minus credit


@dataclass(frozen=True)
class StatementLine:
    """One rendered line in resultatregnskap or balanse."""

    key: str
    label: str
    kind: str  # "post" or "sum"
    section: str
    orid_current: int | None
    orid_prior: int | None
    current: int
    prior: int | None
    exact_current: Decimal
    note_ref: str | None = None
    editable_prior: bool = True
    accounts: tuple[str, ...] = ()


@dataclass(frozen=True)
class AccountMappingAssignment:
    """Mapping from one active GL account to a Brønnøysund RR-0002-U leaf line."""

    account_number: str
    description: str
    statement: str  # "resultat" or "balanse"
    default_key: str
    mapped_key: str
    is_custom: bool
    amount: int


@dataclass(frozen=True)
class ShareholderSummary:
    """Summary of one shareholder for Note 3 (Aksjekapital og aksjonærer)."""

    name: str
    shares: int
    ownership_percent: Decimal
    share_class: str = "Ordinære aksjer"


@dataclass(frozen=True)
class FixedAssetNoteSummary:
    """Summary of tangible/intangible fixed assets for Note 4."""

    tangible_opening_cost: int = 0
    tangible_additions: int = 0
    tangible_disposals: int = 0
    tangible_closing_cost: int = 0
    tangible_year_depreciation: int = 0
    tangible_accumulated_depreciation: int = 0
    tangible_carrying_value: int = 0
    intangible_opening_cost: int = 0
    intangible_additions: int = 0
    intangible_disposals: int = 0
    intangible_closing_cost: int = 0
    intangible_year_depreciation: int = 0
    intangible_accumulated_depreciation: int = 0
    intangible_carrying_value: int = 0


@dataclass(frozen=True)
class DraftInput:
    """Normalized user-editable settings and notes for one annual accounts year."""

    small_company: bool = True
    is_parent: bool = False
    consolidated: bool = False
    winding_up_accounts: bool = False
    auditor_elected_out: bool = True
    prepared_by_external_accountant: bool = False
    external_accountant_assistance: bool = False
    approval_date: date | None = None
    confirming_representative: str | None = None
    contact_email: str | None = None
    board_meeting_date: date | None = None
    board_place: str | None = None
    board_members: tuple[dict[str, Any], ...] = ()
    general_meeting_date: date | None = None
    general_meeting_place: str | None = None
    general_meeting_chair: str | None = None
    general_meeting_cosigner: str | None = None
    dividend_proposed: Decimal = ZERO
    prior_year_overrides: dict[str, int] = field(default_factory=dict)
    account_mapping: dict[str, str] = field(default_factory=dict)
    notes: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ResolvedNotes:
    """Resolved small-company notes ready for UI, PDF, and RR-0002-U XML."""

    regnskapsprinsipper: str
    usikkerhet_fortsatt_drift: bool
    usikkerhet_fortsatt_drift_tekst: str
    antall_aarsverk: Decimal
    har_otp_plikt: bool
    otp_tekst: str
    lonn_aarets: int
    lonn_fjoraarets: int | None
    arbeidsgiveravgift_aarets: int
    arbeidsgiveravgift_fjoraarets: int | None
    pensjon_aarets: int
    pensjon_fjoraarets: int | None
    andre_ytelser_aarets: int
    andre_ytelser_fjoraarets: int | None
    sum_lonnskostnad_aarets: int
    sum_lonnskostnad_fjoraarets: int | None
    lonnskostnad_fritekst: str
    aksjekapital_tekst: str
    antall_aksjer: int | None
    paalydende: Decimal | None
    aksjonaerer: tuple[ShareholderSummary, ...]
    egne_aksjer_antall: int
    anleggsmidler: FixedAssetNoteSummary
    anleggsmidler_fritekst: str
    bundne_bankinnskudd: int
    gjeld_over_fem_aar: int
    pantstillelser_gjeld: int
    pantsatte_eiendeler_verdi: int
    garantiforpliktelser: int
    gjeld_fritekst: str
    laan_til_styret: int
    laan_til_daglig_leder: int
    sikkerhet_styret: int
    sikkerhet_daglig_leder: int
    laan_rentesats_styret: Decimal | None
    laan_rentesats_daglig_leder: Decimal | None
    laan_vilkaar_styret: str
    laan_vilkaar_daglig_leder: str
    laan_fritekst: str
    egenkapital_ib: int
    egenkapital_aarsresultat: int
    egenkapital_utbytte: int
    egenkapital_andre_endringer: int
    egenkapital_ub: int
    skatt_tekst: str
    ytterligere_opplysninger: str
    egendefinerte_noter: tuple[dict[str, str], ...]


@dataclass(frozen=True)
class ComputedAarsregnskap:
    """Complete computed annual accounts ready for UI, XML, PDF, and filing."""

    year: int
    start_date: date
    end_date: date
    year_closed: bool
    organisation_form: str | None
    has_prior_year_in_books: bool
    uses_prior_year_overrides: bool
    result_lines: tuple[StatementLine, ...]
    disposition_lines: tuple[StatementLine, ...]
    balance_asset_lines: tuple[StatementLine, ...]
    balance_equity_liability_lines: tuple[StatementLine, ...]
    off_balance_lines: tuple[StatementLine, ...]
    current_values: dict[str, int]
    prior_values: dict[str, int | None]
    driftsinntekter: int
    driftsresultat: int
    resultat_for_skatt: int
    skattekostnad: int
    aarsresultat: int
    sum_anleggsmidler: int
    sum_omlopsmidler: int
    sum_eiendeler: int
    sum_innskutt_egenkapital: int
    sum_opptjent_egenkapital: int
    sum_egenkapital: int
    sum_langsiktig_gjeld: int
    sum_kortsiktig_gjeld: int
    sum_gjeld: int
    sum_egenkapital_og_gjeld: int
    balance_diff: int
    rounding_adjustment: int
    notes: ResolvedNotes
    draft: DraftInput
    findings: tuple[Finding, ...]
    content_hash: str
    account_assignments: tuple[AccountMappingAssignment, ...] = ()
    brreg_last_submitted_year: int | None = None

    @property
    def blocked(self) -> bool:
        return any(f.severity is Severity.FEIL for f in self.findings)


def round_kr(value: Decimal) -> int:
    """Round a Decimal NOK amount to the nearest whole krone (half up)."""
    return int(value.quantize(ONE_KR, rounding=ROUND_HALF_UP))


def _parse_decimal(raw: Any, default: Decimal = ZERO) -> Decimal:
    if raw is None or raw == "":
        return default
    if isinstance(raw, Decimal):
        return raw
    try:
        return Decimal(str(raw).replace(" ", "").replace(",", "."))
    except (InvalidOperation, ValueError):
        return default


def _parse_int(raw: Any, default: int = 0) -> int:
    if raw is None or raw == "":
        return default
    try:
        return int(round_kr(_parse_decimal(raw, Decimal(default))))
    except (ValueError, InvalidOperation):
        return default


def _parse_optional_decimal(raw: Any) -> Decimal | None:
    if raw is None or raw == "":
        return None
    try:
        return Decimal(str(raw).replace(" ", "").replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
