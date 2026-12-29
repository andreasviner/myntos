"""Shared types, constants, ORID/tag maps, and balance helpers for prior-year import."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from myntos.aarsregnskap.compute import (
    ALL_OVERRIDE_KEYS,
    BALANCE_LEAF_KEYS,
    LEAF_ORID_MAP,
    LedgerAccountBalance,
    _account_int,
    _aggregate_year,
    _compute_totals,
    round_kr,
)
from myntos.aarsregnskap.compute.engine import (
    _absorb_rounding_residual,
    _max_rounding_residual,
)
from myntos.aarsregnskap.compute.schema import MAX_TALLRESTRIKSJON
from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError
from myntos.core.amount_parse import parse_optional_decimal_or_none
from myntos.core.xml_safe import local_name
from myntos.domain.ledger.models import AccountType

ZERO = Decimal("0")
_MAX_UPLOAD_FILES = 200
_MAX_UNPACKED_BYTES = 25 * 1024 * 1024
_ZIP_CHUNK_BYTES = 64 * 1024

# Reverse ORID lookup tables: orid -> leaf_key
_ORID_CURRENT_TO_KEY: dict[int, str] = {
    orid_curr: key for key, (orid_curr, _orid_prior) in LEAF_ORID_MAP.items()
}
_ORID_PRIOR_TO_KEY: dict[int, str] = {
    orid_prior: key for key, (_orid_curr, orid_prior) in LEAF_ORID_MAP.items()
}

# Fallback element-name lookup in case an external RR-0002-U XML omitted orid attributes.
_TAG_TO_KEY: dict[tuple[str, str], str] = {
    ("inntekt", "salgsinntekt"): "salgsinntekt",
    ("inntekt", "driftsinntekt"): "annen_driftsinntekt",
    ("kostnad", "beholdningsendringVarer"): "beholdningsendring_varer",
    ("kostnad", "varekostnad"): "varekostnad",
    ("kostnad", "loennskostnad"): "lonnskostnad",
    ("kostnad", "avskrivning"): "avskrivning",
    ("kostnad", "nedskrivning"): "nedskrivning",
    ("kostnad", "annenDriftskostnad"): "annen_driftskostnad",
    ("finansinntekt", "investeringDatterforetakTilknyttetSelskap"): "finansinntekt_konsern",
    ("finansinntekt", "andreInvesteringer"): "finansinntekt_andre_inv",
    ("finansinntekt", "renteinntektSammeKonsern"): "renteinntekt_konsern",
    ("finansinntekt", "annenRenteinntekt"): "annen_renteinntekt",
    ("finansinntekt", "annenFinansinntekt"): "annen_finansinntekt",
    ("finanskostnad", "verdireduksjonFinansielleInstrumenter"): "verdireduksjon_fin_instr",
    ("finanskostnad", "nedskrivningFinansielleEiendeler"): "nedskrivning_fin_eiendeler",
    ("finanskostnad", "rentekostnad"): "rentekostnad_konsern",
    ("finanskostnad", "annenRentekostnad"): "annen_rentekostnad",
    ("finanskostnad", "annenFinanskostnad"): "annen_finanskostnad",
    ("resultat", "skattekostnad"): "skattekostnad",
    ("overfoeringer", "overfoeringTilFraFond"): "disp_fond",
    ("overfoeringer", "utbytte"): "disp_utbytte",
    ("overfoeringer", "konsernbidrag"): "disp_konsernbidrag_mottatt",
    ("overfoeringer", "avgittKonsernbidrag"): "disp_konsernbidrag_avgitt",
    ("overfoeringer", "udekketTap"): "disp_udekket_tap",
    ("overfoeringer", "overfoeringTilFraAnnenEgenkapital"): "disp_annen_egenkapital",
    ("immaterielleEiendeler", "forskningUtvikling"): "utvikling",
    (
        "immaterielleEiendeler",
        "konsesjonerPatenterLisenserVaremerkerRettigheter",
    ): "konsesjoner_rettigheter",
    ("immaterielleEiendeler", "utsattSkattefordel"): "utsatt_skattefordel",
    ("immaterielleEiendeler", "goodwill"): "goodwill",
    ("varigeDriftsmidler", "tomterBygningerAnnenFastEiendom"): "tomter_bygninger",
    ("varigeDriftsmidler", "maskinAnlegg"): "maskiner_anlegg",
    ("varigeDriftsmidler", "skipRiggFly"): "skip_rigg_fly",
    ("varigeDriftsmidler", "driftsloesoereInventarVerktoeyKontormaskin"): "driftslosore_inventar",
    ("balanseFinansielleAnleggsmidler", "investeringDatterselskap"): "inv_datterselskap",
    (
        "balanseFinansielleAnleggsmidler",
        "investeringAnnetForetakSammeKonsern",
    ): "inv_samme_konsern",
    ("balanseFinansielleAnleggsmidler", "laanForetakSammeKonsern"): "laan_samme_konsern",
    ("balanseFinansielleAnleggsmidler", "investeringTilknyttetSelskap"): "inv_tilknyttet",
    (
        "balanseFinansielleAnleggsmidler",
        "laanTilknyttetSelskapFelleskontrollertVirksomhet",
    ): "laan_tilknyttet",
    ("balanseFinansielleAnleggsmidler", "investeringAksjerAndeler"): "inv_aksjer_andeler",
    ("balanseFinansielleAnleggsmidler", "obligasjon"): "obligasjoner",
    ("balanseFinansielleAnleggsmidler", "annenFordring"): "andre_langsiktige_fordringer",
    ("varer", "lagerbeholdning"): "varer",
    ("fordringer", "kundefordringer"): "kundefordringer",
    ("fordringer", "andreFordringer"): "andre_kortsiktige_fordringer",
    ("fordringer", "konsernfordringer"): "konsernfordringer",
    ("investering", "markedsbaserteAksjer"): "markedsbaserte_aksjer",
    ("investering", "andreFinansielleInstrumenter"): "andre_fin_instrumenter",
    ("bankinnskuddKontanter", "bankinnskuddKontanter"): "bankinnskudd_kontanter",
    ("innskuttEgenkapital", "selskapskapital"): "selskapskapital",
    ("innskuttEgenkapital", "egneAksjer"): "egne_aksjer",
    ("innskuttEgenkapital", "overkursfond"): "overkurs",
    ("innskuttEgenkapital", "annenInnskuttEgenkapital"): "annen_innskutt_egenkapital",
    ("opptjentEgenkaiptal", "fond"): "fond",
    ("opptjentEgenkapital", "fond"): "fond",
    ("opptjentEgenkaiptal", "avsattUtbytte"): "avsatt_utbytte",
    ("opptjentEgenkapital", "avsattUtbytte"): "avsatt_utbytte",
    ("opptjentEgenkaiptal", "annenEgenkapital"): "annen_egenkapital",
    ("opptjentEgenkapital", "annenEgenkapital"): "annen_egenkapital",
    ("opptjentEgenkaiptal", "udekketTap"): "udekket_tap",
    ("opptjentEgenkapital", "udekketTap"): "udekket_tap",
    ("avsetningForpliktelser", "pensjonsforpliktelse"): "pensjonsforpliktelser",
    ("avsetningForpliktelser", "utsattSkatt"): "utsatt_skatt",
    ("avsetningForpliktelser", "andreAvsetningerForpliktelser"): "andre_avsetninger",
    ("annenLangsiktigGjeld", "konvertibleLaan"): "konvertible_laan_lang",
    ("annenLangsiktigGjeld", "obligasjonslaan"): "obligasjonslaan",
    ("annenLangsiktigGjeld", "gjeldKredittinstitusjoner"): "gjeld_kredittinst_lang",
    ("annenLangsiktigGjeld", "langsiktigKonserngjeld"): "langsiktig_konserngjeld",
    ("annenLangsiktigGjeld", "ansvarligLaanekapital"): "ansvarlig_laanekapital",
    ("annenLangsiktigGjeld", "oevrigLangsiktigGjeld"): "ovrig_langsiktig_gjeld",
    ("balanseKortsiktigGjeld", "gjeldKredittinstitusjoner"): "gjeld_kredittinst_kort",
    ("balanseKortsiktigGjeld", "leverandoergjeld"): "leverandorgjeld",
    ("balanseKortsiktigGjeld", "betalbarSkatt"): "betalbar_skatt",
    ("balanseKortsiktigGjeld", "skyldigeOffentligeAvgifter"): "skyldige_offentlige_avgifter",
    ("balanseKortsiktigGjeld", "utbytte"): "utbytte_gjeld",
    ("balanseKortsiktigGjeld", "kortsiktigKonserngjeld"): "kortsiktig_konserngjeld",
    ("balanseKortsiktigGjeld", "annenKortsiktigGjeld"): "annen_kortsiktig_gjeld",
    ("posterUtenomBalansen", "garantistillelser"): "garantistillelser",
    ("posterUtenomBalansen", "pantstillelser"): "pantstillelser",
}


@dataclass(frozen=True)
class ImportedAarsregnskapPrior:
    """Normalized prior-year figures ready to store on :class:`AarsregnskapDraft`."""

    source: str  # "brreg_api" | "rr0002_xml" | "naeringsspesifikasjon_xml" | "saldobalanse_csv"
    source_year: int | None
    prior_year_overrides: dict[str, int]
    draft_hints: dict[str, Any] = field(default_factory=dict)
    note_hints: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    lines_imported: int = 0


def _effective_limit(name: str, default: int) -> int:
    """Resolve module-level limit through the package namespace so monkeypatches apply."""
    pkg = sys.modules.get("myntos.aarsregnskap.prior_import")
    val = getattr(pkg, name, default) if pkg is not None else default
    return int(val)


def _digits(raw: str | None) -> str:
    return "".join(ch for ch in (raw or "") if "0" <= ch <= "9")


_local = local_name
_parse_amount = parse_optional_decimal_or_none


def _round_opt(raw: Any) -> int | None:
    val = _parse_amount(raw)
    if val is None:
        return None
    try:
        return round_kr(val)
    except (InvalidOperation, ValueError, OverflowError):
        return None


def _account_type_for_code(code: str, *, result_side: bool, credit_side: bool) -> AccountType:
    num = _account_int(code)
    if result_side:
        if num is not None and 3000 <= num <= 3999:
            return AccountType.INNTEKT
        if num is not None and 8000 <= num <= 8099:
            return AccountType.INNTEKT
        return AccountType.INNTEKT if credit_side else AccountType.KOSTNAD
    if num is not None and 1000 <= num <= 1999:
        return AccountType.EIENDEL
    if num is not None and 2000 <= num <= 2099:
        return AccountType.EGENKAPITAL
    if num is not None and 2100 <= num <= 2999:
        return AccountType.GJELD
    return AccountType.GJELD if credit_side else AccountType.EIENDEL


def _balances_to_overrides(
    movements: list[LedgerAccountBalance],
    cumulative: list[LedgerAccountBalance],
    *,
    account_mapping: dict[str, str] | None,
) -> dict[str, int]:
    exact, _payroll, _extras, _acc_map, _assignments = _aggregate_year(
        movements, cumulative, account_mapping=account_mapping
    )
    leaf: dict[str, int] = {}
    for key, val in exact.items():
        try:
            rounded = round_kr(val)
        except (InvalidOperation, ValueError, OverflowError) as err:
            raise InvalidAarsregnskapDataError(
                f"sammenligningstall for {key} overstiger maksgrense på 15 siffer"
            ) from err
        if abs(rounded) > MAX_TALLRESTRIKSJON:
            raise InvalidAarsregnskapDataError(
                f"sammenligningstall for {key} overstiger maksgrense på 15 siffer"
            )
        leaf[key] = rounded
    totals = _compute_totals(leaf)

    # Absorb whole-krone rounding residual when exact balance matches.
    exact_assets = sum((exact[k] for k in BALANCE_LEAF_KEYS[:23]), ZERO)
    exact_eq_liab = (
        sum((exact[k] for k in BALANCE_LEAF_KEYS[23:] if k != "udekket_tap"), ZERO)
        - exact["udekket_tap"]
    )
    if (
        abs(exact_assets - exact_eq_liab) < Decimal("0.05")
        and totals["sum_eiendeler"] != totals["sum_egenkapital_og_gjeld"]
    ):
        diff = totals["sum_eiendeler"] - totals["sum_egenkapital_og_gjeld"]
        if abs(diff) <= _max_rounding_residual(exact, BALANCE_LEAF_KEYS):
            _absorb_rounding_residual(leaf, diff)

    return {k: v for k, v in leaf.items() if k in ALL_OVERRIDE_KEYS and v != 0}
