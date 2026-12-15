"""Import prior-year annual accounts comparative figures into Myntos.

Pure parsers (no DB or network I/O) supporting four practical sources an
auditor or accountant has on hand when switching to Myntos:

1. **Brønnøysundregistrene Regnskapsregisteret open API JSON**
   (``https://data.brreg.no/regnskapsregisteret/regnskap/{orgnr}``).
2. **Brønnøysund RR-0002 / RR-0002-U XML** (or a ZIP archive containing both
   Hovedskjema and Underskjema). Reads exact line-by-line figures by ORID and
   optional Hovedskjema/Note 2 metadata.
3. **Skatteetaten Næringsspesifikasjon XML** (standalone XML, Skatteetaten
   Request/Response envelope with base64 ``<dokument>``, or ZIP). Maps NS 4102
   næringsposter into Brønnøysund RR-0002-U lines using the company's custom
   ``account_mapping`` when set.
4. **Saldobalanse CSV/TSV** exported from any Norwegian accounting system
   (Tripletex, Fiken, PowerOffice, Visma, 24SevenOffice, etc.), classified
   through the same Brønnøysund account mapping.

Every monetary calculation uses :class:`decimal.Decimal` (never ``float``) and
XML inputs reject ``<!DOCTYPE`` / ``<!ENTITY`` declarations before parsing.
"""

from __future__ import annotations

import base64
import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any
from xml.parsers import expat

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
from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError
from myntos.core import xml_safe
from myntos.domain.ledger.models import AccountType
from myntos.skattemelding import codes as skatt_codes
from myntos.skattemelding.naeringsspesifikasjon import SECTIONS as NSP_SECTIONS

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


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _digits(raw: str | None) -> str:
    return "".join(ch for ch in (raw or "") if ch.isdigit())


def _parse_amount(raw: Any) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, Decimal):
        return raw if (raw.is_finite() and abs(raw.adjusted()) <= 15) else None
    if isinstance(raw, int):
        val = Decimal(raw)
        return val if abs(val.adjusted()) <= 15 else None
    text = str(raw).strip()
    if not text:
        return None
    # Strip spaces and NBSP; handle Norwegian "1.234,56" or "1 234,56" or "-1234.56".
    cleaned = text.replace("\u00a0", "").replace(" ", "").replace("\u2212", "-")
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    elif cleaned.count(".") > 1:
        if re.fullmatch(r"[+-]?\d{1,3}(?:\.\d{3})+", cleaned):
            cleaned = cleaned.replace(".", "")
        else:
            return None
    try:
        val = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not val.is_finite() or abs(val.adjusted()) > 15:
        return None
    return val


def _round_opt(raw: Any) -> int | None:
    val = _parse_amount(raw)
    if val is None:
        return None
    try:
        return round_kr(val)
    except (InvalidOperation, ValueError, OverflowError):
        return None


def _nested(obj: Any, *keys: str) -> Any:
    cur = obj
    for key in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _record_year(record: dict[str, Any]) -> int | None:
    for field_name in ("tilDato", "fraDato"):
        raw = _nested(record, "regnskapsperiode", field_name)
        if isinstance(raw, str) and len(raw) >= 4 and raw[:4].isdigit():
            return int(raw[:4])
    return None


def parse_brreg_regnskap_json(
    records: list[dict[str, Any]],
    *,
    for_year: int,
    known_share_capital: int | None = None,
) -> ImportedAarsregnskapPrior:
    """Map Brønnøysundregistrene's open Regnskapsregisteret JSON to RR-0002-U overrides."""
    if not records:
        raise InvalidAarsregnskapDataError(
            "Brønnøysundregistrene har ingen offentlig tilgjengelige årsregnskap for dette "
            "organisasjonsnummeret."
        )

    target_year = for_year - 1

    def _is_company(rec: dict[str, Any]) -> bool:
        return str(rec.get("regnskapstype") or "").upper() != "KONSERN"

    # Prefer exact target_year + SELSKAP; fall back to latest SELSKAP strictly before for_year;
    # finally fall back to exact target_year even if KONSERN.
    chosen: dict[str, Any] | None = None
    chosen_year: int | None = None
    exact_selskap = [r for r in records if _record_year(r) == target_year and _is_company(r)]
    if exact_selskap:
        chosen = exact_selskap[0]
        chosen_year = target_year
    else:
        earlier_selskap = [
            (yr, r)
            for r in records
            if (yr := _record_year(r)) is not None and yr < for_year and _is_company(r)
        ]
        if earlier_selskap:
            earlier_selskap.sort(key=lambda pair: pair[0], reverse=True)
            chosen_year, chosen = earlier_selskap[0]
        else:
            exact_any = [r for r in records if _record_year(r) == target_year]
            if exact_any:
                chosen = exact_any[0]
                chosen_year = target_year

    if chosen is None:
        raise InvalidAarsregnskapDataError(
            f"Fant ikke noe innlevert årsregnskap for {target_year} eller tidligere i "
            "Regnskapsregisteret hos Brønnøysundregistrene."
        )

    overrides: dict[str, int] = {}
    notes: list[str] = []
    draft_hints: dict[str, Any] = {}

    if chosen_year is not None and chosen_year != target_year:
        notes.append(
            f"Regnskapsregisteret hadde ikke {target_year} ennå, så tallene er hentet fra "
            f"{chosen_year}. Kontroller årstallene før innsending."
        )

    # --- Resultatregnskap ---
    res = chosen.get("resultatregnskapResultat") or {}
    drift = res.get("driftsresultat") or {}
    driftsinnt = drift.get("driftsinntekter") or {}
    driftskost = drift.get("driftskostnad") or {}
    finans = res.get("finansresultat") or {}
    fin_inn = finans.get("finansinntekt") or {}
    fin_kost = finans.get("finanskostnad") or {}

    sum_driftsinnt = _round_opt(driftsinnt.get("sumDriftsinntekter"))
    salgsinnt = _round_opt(driftsinnt.get("salgsinntekter"))
    if salgsinnt is not None:
        overrides["salgsinntekt"] = salgsinnt
        if sum_driftsinnt is not None and sum_driftsinnt != salgsinnt:
            overrides["annen_driftsinntekt"] = sum_driftsinnt - salgsinnt
    elif sum_driftsinnt is not None:
        overrides["salgsinntekt"] = sum_driftsinnt

    sum_driftskost = _round_opt(driftskost.get("sumDriftskostnad"))
    lonn = _round_opt(driftskost.get("loennskostnad"))
    if lonn is not None:
        overrides["lonnskostnad"] = lonn
    if sum_driftskost is not None:
        residual_cost = sum_driftskost - (lonn or 0)
        if residual_cost != 0 or lonn is None:
            overrides["annen_driftskostnad"] = residual_cost

    sum_fin_inn = _round_opt(fin_inn.get("sumFinansinntekter"))
    sum_fin_kost = _round_opt(fin_kost.get("sumFinanskostnad"))
    rente_konsern = _round_opt(fin_kost.get("rentekostnadSammeKonsern"))
    annen_rente = _round_opt(fin_kost.get("annenRentekostnad"))
    netto_finans = _round_opt(finans.get("nettoFinans"))

    if sum_fin_inn is not None and sum_fin_inn != 0:
        overrides["annen_finansinntekt"] = sum_fin_inn
    if rente_konsern is not None and rente_konsern != 0:
        overrides["rentekostnad_konsern"] = rente_konsern
    if annen_rente is not None and annen_rente != 0:
        overrides["annen_rentekostnad"] = annen_rente
    if sum_fin_kost is not None:
        rem_fin_kost = sum_fin_kost - (rente_konsern or 0) - (annen_rente or 0)
        if rem_fin_kost != 0:
            overrides["annen_finanskostnad"] = rem_fin_kost
    elif sum_fin_inn is None and netto_finans is not None and netto_finans != 0:
        if netto_finans > 0:
            overrides["annen_finansinntekt"] = netto_finans
        else:
            overrides["annen_finanskostnad"] = -netto_finans

    skatt = _round_opt(res.get("ordinaertResultatSkattekostnad"))
    if skatt is not None:
        overrides["skattekostnad"] = skatt

    # --- Balanse: Eiendeler ---
    eiendeler = chosen.get("eiendeler") or {}
    anlegg = eiendeler.get("anleggsmidler") or {}
    omlop = eiendeler.get("omloepsmidler") or {}

    goodwill = _round_opt(eiendeler.get("goodwill"))
    sum_anlegg = _round_opt(anlegg.get("sumAnleggsmidler"))
    if goodwill is not None and goodwill != 0:
        overrides["goodwill"] = goodwill
    if sum_anlegg is not None:
        rem_anlegg = sum_anlegg - (goodwill or 0)
        if rem_anlegg != 0:
            overrides["driftslosore_inventar"] = rem_anlegg

    varer = _round_opt(eiendeler.get("sumVarer"))
    fordringer = _round_opt(eiendeler.get("sumFordringer"))
    investeringer = _round_opt(eiendeler.get("sumInvesteringer"))
    bank = _round_opt(eiendeler.get("sumBankinnskuddOgKontanter"))
    sum_omlop = _round_opt(omlop.get("sumOmloepsmidler"))

    if varer is not None and varer != 0:
        overrides["varer"] = varer
    if fordringer is not None and fordringer != 0:
        overrides["andre_kortsiktige_fordringer"] = fordringer
    if investeringer is not None and investeringer != 0:
        overrides["andre_fin_instrumenter"] = investeringer
    if bank is not None and bank != 0:
        overrides["bankinnskudd_kontanter"] = bank
    if sum_omlop is not None:
        known_omlop = (varer or 0) + (fordringer or 0) + (investeringer or 0) + (bank or 0)
        rem_omlop = sum_omlop - known_omlop
        if rem_omlop != 0:
            overrides["andre_kortsiktige_fordringer"] = (
                overrides.get("andre_kortsiktige_fordringer", 0) + rem_omlop
            )

    # --- Balanse: Egenkapital og gjeld ---
    ek_gjeld = chosen.get("egenkapitalGjeld") or {}
    ek = ek_gjeld.get("egenkapital") or {}
    innskutt = ek.get("innskuttEgenkapital") or {}
    opptjent = ek.get("opptjentEgenkapital") or {}
    gjeld = ek_gjeld.get("gjeldOversikt") or {}

    # Brreg's public JSON API spells this "sumInnskuttEgenkaptial" (official typo).
    sum_innskutt = _round_opt(
        innskutt.get("sumInnskuttEgenkapital")
        if innskutt.get("sumInnskuttEgenkapital") is not None
        else innskutt.get("sumInnskuttEgenkaptial")
    )
    sum_opptjent = _round_opt(opptjent.get("sumOpptjentEgenkapital"))
    sum_ek = _round_opt(ek.get("sumEgenkapital"))

    if sum_innskutt is not None:
        if (
            known_share_capital is not None
            and known_share_capital > 0
            and known_share_capital <= sum_innskutt
        ):
            overrides["selskapskapital"] = known_share_capital
            if sum_innskutt > known_share_capital:
                overrides["overkurs"] = sum_innskutt - known_share_capital
        else:
            overrides["selskapskapital"] = sum_innskutt

    if sum_opptjent is not None:
        if sum_opptjent >= 0:
            overrides["annen_egenkapital"] = sum_opptjent
        else:
            overrides["udekket_tap"] = -sum_opptjent
    elif sum_innskutt is None and sum_ek is not None:
        if sum_ek >= 0:
            overrides["annen_egenkapital"] = sum_ek
        else:
            overrides["udekket_tap"] = -sum_ek

    sum_lang = _round_opt(_nested(gjeld, "langsiktigGjeld", "sumLangsiktigGjeld"))
    sum_kort = _round_opt(_nested(gjeld, "kortsiktigGjeld", "sumKortsiktigGjeld"))
    sum_gjeld = _round_opt(gjeld.get("sumGjeld"))

    if sum_lang is not None and sum_lang != 0:
        overrides["ovrig_langsiktig_gjeld"] = sum_lang
    if sum_kort is not None and sum_kort != 0:
        overrides["annen_kortsiktig_gjeld"] = sum_kort
    elif sum_gjeld is not None:
        rem_gjeld = sum_gjeld - (sum_lang or 0)
        if rem_gjeld != 0:
            overrides["annen_kortsiktig_gjeld"] = rem_gjeld

    # --- Metadata hints (handle Brreg's "regnkapsprinsipper" typo) ---
    prinsipper = chosen.get("regnskapsprinsipper") or chosen.get("regnkapsprinsipper") or {}
    if isinstance(prinsipper.get("smaaForetak"), bool):
        draft_hints["small_company"] = prinsipper["smaaForetak"]
    virksomhet = chosen.get("virksomhet") or {}
    if isinstance(virksomhet.get("morselskap"), bool):
        draft_hints["is_parent"] = virksomhet["morselskap"]
    revisjon = chosen.get("revisjon") or {}
    if isinstance(revisjon.get("ikkeRevidertAarsregnskap"), bool):
        draft_hints["auditor_elected_out"] = revisjon["ikkeRevidertAarsregnskap"]
    elif isinstance(revisjon.get("fravalgRevisjon"), bool):
        draft_hints["auditor_elected_out"] = revisjon["fravalgRevisjon"]

    if not overrides:
        raise InvalidAarsregnskapDataError(
            "Regnskapsregisteret returnerte ingen tall for dette regnskapsåret."
        )

    notes.append(
        "Brønnøysundregistrenes åpne API leverer summerte hovedposter (f.eks. sum anleggsmidler, "
        "sum driftskostnader og sum fordringer). Kontroller og fordel gjerne underpostene i "
        "sammenligningstallene, eller last opp fjorårets RR-0002-U XML for eksakte enkeltlinjer."
    )

    return ImportedAarsregnskapPrior(
        source="brreg_api",
        source_year=chosen_year,
        prior_year_overrides=overrides,
        draft_hints=draft_hints,
        notes=notes,
        lines_imported=len(overrides),
    )


# --- File upload extraction and format detection ----------------------------


def _read_zip_member_bounded(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    remaining_bytes: int,
    archive_name: str,
) -> bytes:
    """Stream-read a ZIP member without trusting its header ``file_size``."""
    if info.flag_bits & 0x1:
        raise InvalidAarsregnskapDataError(
            f"ZIP-arkivet «{archive_name}» inneholder passordbeskyttede filer."
        )
    if info.file_size > remaining_bytes:
        raise InvalidAarsregnskapDataError(
            "De opplastede filene er for store (maks 25 MB utpakket)."
        )
    chunks: list[bytes] = []
    read_total = 0
    try:
        with zf.open(info) as stream:
            while chunk := stream.read(_ZIP_CHUNK_BYTES):
                read_total += len(chunk)
                if read_total > remaining_bytes:
                    raise InvalidAarsregnskapDataError(
                        "De opplastede filene er for store (maks 25 MB utpakket)."
                    )
                chunks.append(chunk)
    except (zipfile.BadZipFile, EOFError, zlib.error, RuntimeError, NotImplementedError) as err:
        raise InvalidAarsregnskapDataError(
            f"Kunne ikke pakke ut «{info.filename}» fra ZIP-arkivet «{archive_name}»."
        ) from err
    return b"".join(chunks)


def _unpack_uploads(uploads: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    if not uploads:
        raise InvalidAarsregnskapDataError("Velg minst én fil å importere.")

    out: list[tuple[str, bytes]] = []
    total_bytes = 0

    for filename, raw in uploads:
        lower = (filename or "").lower()
        if lower.endswith(".zip") or raw[:4] == b"PK\x03\x04":
            try:
                zf = zipfile.ZipFile(io.BytesIO(raw))
            except zipfile.BadZipFile as err:
                raise InvalidAarsregnskapDataError(
                    f"Kunne ikke åpne ZIP-arkivet «{filename}»."
                ) from err
            with zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    inner = info.filename
                    base = inner.rsplit("/", 1)[-1]
                    if base.startswith(".") or inner.startswith("__MACOSX/"):
                        continue
                    if not base.lower().endswith((".xml", ".csv", ".tsv", ".txt")):
                        continue
                    if len(out) >= _MAX_UPLOAD_FILES:
                        raise InvalidAarsregnskapDataError(
                            f"ZIP-arkivet inneholder mer enn {_MAX_UPLOAD_FILES} filer."
                        )
                    remaining = _MAX_UNPACKED_BYTES - total_bytes
                    data = _read_zip_member_bounded(
                        zf,
                        info,
                        remaining_bytes=remaining,
                        archive_name=filename or "arkiv.zip",
                    )
                    total_bytes += len(data)
                    out.append((base, data))
        else:
            if len(out) >= _MAX_UPLOAD_FILES:
                raise InvalidAarsregnskapDataError(
                    f"For mange filer i samme import (maks {_MAX_UPLOAD_FILES})."
                )
            total_bytes += len(raw)
            if total_bytes > _MAX_UNPACKED_BYTES:
                raise InvalidAarsregnskapDataError(
                    "De opplastede filene er for store (maks 25 MB totalt)."
                )
            out.append((filename or "fil", raw))

    if not out:
        raise InvalidAarsregnskapDataError("Fant ingen XML- eller CSV-filer i opplastingen.")
    return out


def _parse_xml_root(data: bytes, filename: str) -> ET.Element:
    try:
        return xml_safe.parse_xml_bytes(data)
    except xml_safe.DeclarationRefusedError as err:
        raise InvalidAarsregnskapDataError(
            "XML-filen inneholder DOCTYPE/ENTITY-deklarasjoner og kan ikke importeres."
        ) from err
    except (expat.ExpatError, ET.ParseError) as err:
        raise InvalidAarsregnskapDataError(
            f"Kunne ikke lese XML-filen «{filename}»: {err}"
        ) from err


def _extract_embedded_nsp_xmls(root: ET.Element) -> list[ET.Element]:
    """Extract embedded base64 ``naeringsspesifikasjon`` documents from a Skatteetaten envelope."""
    found: list[ET.Element] = []
    if _local(root.tag) == "naeringsspesifikasjon":
        return [root]

    decoded_total = 0
    for elem in root.iter():
        content_node = None
        doc_type = ""
        for child in elem:
            loc = _local(child.tag)
            if loc == "type" and child.text:
                doc_type = child.text.strip().lower()
            elif loc == "content" and child.text:
                content_node = child
        if content_node is None or not content_node.text:
            continue
        if doc_type and "naeringsspesifikasjon" not in doc_type:
            continue
        raw_b64 = content_node.text.strip()
        if (len(raw_b64) * 3) // 4 > (_MAX_UNPACKED_BYTES - decoded_total) + 4:
            raise InvalidAarsregnskapDataError(
                "Vedlagte XML-dokumenter i konvolutten er for store (maks 25 MB totalt)."
            )
        try:
            decoded = base64.b64decode(raw_b64, validate=False)
        except ValueError:
            continue
        decoded_total += len(decoded)
        if decoded_total > _MAX_UNPACKED_BYTES:
            raise InvalidAarsregnskapDataError(
                "Vedlagte XML-dokumenter i konvolutten er for store (maks 25 MB totalt)."
            )
        if b"<" not in decoded:
            continue
        try:
            inner_root = xml_safe.parse_xml_bytes(decoded)
        except xml_safe.DeclarationRefusedError as err:
            raise InvalidAarsregnskapDataError(
                "XML-filen inneholder DOCTYPE/ENTITY-deklarasjoner og kan ikke importeres."
            ) from err
        except (expat.ExpatError, ET.ParseError):
            continue
        if _local(inner_root.tag) == "naeringsspesifikasjon":
            found.append(inner_root)
    return found


def _is_rr0002_root(root: ET.Element) -> bool:
    if _local(root.tag) == "melding":
        ns = root.tag.split("}")[0].lstrip("{") if "}" in root.tag else ""
        if "aarsregnskap" in ns.lower():
            return True
        if root.attrib.get("dataFormatId") in ("1266", "758"):
            return True
    for child in root:
        if _local(child.tag) in ("Skjemainnhold-RR0002U", "Rapport-RR0002U", "Skjemainnhold"):
            return True
    return False


def _parse_rr0002_documents(
    roots: list[ET.Element],
    *,
    for_year: int,
    expected_orgnr: str | None,
) -> ImportedAarsregnskapPrior:
    doc_year: int | None = None
    doc_orgnr: str | None = None
    draft_hints: dict[str, Any] = {}
    note_hints: dict[str, Any] = {}

    # Pass 1: inspect Hovedskjema metadata (if uploaded alongside Underskjema).
    for root in roots:
        for elem in root.iter():
            loc = _local(elem.tag)
            orid = elem.attrib.get("orid")
            text = (elem.text or "").strip()
            if not text:
                continue
            if loc == "organisasjonsnummer" or orid == "18":
                doc_orgnr = _digits(text)
            elif loc == "regnskapsaar" or orid == "17102":
                if text.isdigit():
                    doc_year = int(text)
            elif loc == "smaaForetak" or orid == "8079":
                if text.lower() in ("ja", "true"):
                    draft_hints["small_company"] = True
                elif text.lower() in ("nei", "false"):
                    draft_hints["small_company"] = False
            elif loc == "morselskap" or orid == "4168":
                if text.lower() in ("ja", "true"):
                    draft_hints["is_parent"] = True
                elif text.lower() in ("nei", "false"):
                    draft_hints["is_parent"] = False
            elif loc == "konsernregnskap" or orid == "25943":
                if text.lower() in ("ja", "true"):
                    draft_hints["consolidated"] = True
                elif text.lower() in ("nei", "false"):
                    draft_hints["consolidated"] = False
            elif loc == "aarsregnskapIkkeRevideres" or orid == "34669":
                if text.lower() in ("ja", "true"):
                    draft_hints["auditor_elected_out"] = True
                elif text.lower() in ("nei", "false"):
                    draft_hints["auditor_elected_out"] = False
            elif loc == "aarsregnskapUtarbeidetAutorisertRegnskapsfoerer" or orid == "34670":
                if text.lower() in ("ja", "true"):
                    draft_hints["prepared_by_external_accountant"] = True
                elif text.lower() in ("nei", "false"):
                    draft_hints["prepared_by_external_accountant"] = False
            elif loc == "tjenestebistandEksternAutorisertRegnskapsfoerer" or orid == "34671":
                if text.lower() in ("ja", "true"):
                    draft_hints["external_accountant_assistance"] = True
                elif text.lower() in ("nei", "false"):
                    draft_hints["external_accountant_assistance"] = False
            elif loc == "e-post" or orid == "19022":
                draft_hints["contact_email"] = text[:70]
            elif loc == "bekreftendeSelskapsrepresentant" or orid == "19023":
                draft_hints["confirming_representative"] = text[:70]
            elif loc == "antallAarsverk" or orid == "37467":
                val = _parse_amount(text)
                if val is not None and val >= ZERO:
                    note_hints["antall_aarsverk"] = str(val)

    if expected_orgnr and doc_orgnr and _digits(expected_orgnr) != doc_orgnr:
        raise InvalidAarsregnskapDataError(
            f"RR-0002-filen gjelder organisasjonsnummer {doc_orgnr}, ikke "
            f"{_digits(expected_orgnr)}."
        )

    # If the file is for `for_year` itself, take its `fjoraarets` column;
    # otherwise (prior year's filed return, or standalone RR-0002-U without year)
    # take its `aarets` column as our prior-year comparative figures.
    use_prior_column = doc_year is not None and doc_year >= for_year
    target_child_tag = "fjoraarets" if use_prior_column else "aarets"
    orid_map = _ORID_PRIOR_TO_KEY if use_prior_column else _ORID_CURRENT_TO_KEY

    overrides: dict[str, int] = {}
    for root in roots:
        # 1. Exact ORID match on <aarets> or <fjoraarets>.
        for elem in root.iter():
            loc = _local(elem.tag)
            if loc != target_child_tag:
                continue
            orid_raw = elem.attrib.get("orid")
            if orid_raw and orid_raw.isdigit():
                key = orid_map.get(int(orid_raw))
                if key is not None:
                    val_kr = _round_opt(elem.text)
                    if val_kr is not None:
                        overrides[key] = val_kr

        # 2. Fallback by parent/tag pair when an external file omitted `orid` attributes.
        for parent in root.iter():
            parent_loc = _local(parent.tag)
            for child in parent:
                child_loc = _local(child.tag)
                key = _TAG_TO_KEY.get((parent_loc, child_loc))
                if key is None or key in overrides:
                    continue
                for leaf in child:
                    if _local(leaf.tag) == target_child_tag:
                        leaf_kr = _round_opt(leaf.text)
                        if leaf_kr is not None:
                            overrides[key] = leaf_kr

    if not overrides:
        raise InvalidAarsregnskapDataError(
            "Fant ingen regnskapslinjer i RR-0002-filen. Last opp selve "
            "selskapsregnskapet (RR-0002-U Underskjema XML)."
        )

    source_year = (doc_year - 1) if (use_prior_column and doc_year is not None) else doc_year
    notes: list[str] = []
    if use_prior_column and doc_year is not None:
        notes.append(f"Leste fjorårskolonnen (sammenligningstall) fra RR-0002-U for {doc_year}.")
    else:
        yr_label = str(doc_year) if doc_year is not None else str(for_year - 1)
        notes.append(f"Importerte eksakte linjetall (årets kolonne) fra RR-0002-U for {yr_label}.")

    return ImportedAarsregnskapPrior(
        source="rr0002_xml",
        source_year=source_year,
        prior_year_overrides=overrides,
        draft_hints=draft_hints,
        note_hints=note_hints,
        notes=notes,
        lines_imported=len(overrides),
    )


def _extract_beloep(node: ET.Element) -> Decimal | None:
    """Extract numeric amount from Skatteetaten's nested <beloep><beloep><beloep>...</beloep>."""
    for child in node.iter():
        if (
            _local(child.tag) in ("beloep", "beloepSomHeltall")
            and child.text
            and child.text.strip()
        ):
            val = _parse_amount(child.text)
            if val is not None:
                return val
    return _parse_amount(node.text)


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
    leaf = {key: round_kr(val) for key, val in exact.items()}
    totals = _compute_totals(leaf)

    # Absorb any 1-5 kr whole-krone rounding residual when exact balance matches.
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
        if abs(diff) <= 5:
            if leaf["annen_egenkapital"] != 0 or leaf["udekket_tap"] == 0:
                leaf["annen_egenkapital"] += diff
            else:
                leaf["udekket_tap"] -= diff

    return {k: v for k, v in leaf.items() if k in ALL_OVERRIDE_KEYS and v != 0}


def _parse_naeringsspesifikasjon(
    nsp_root: ET.Element,
    *,
    for_year: int,
    account_mapping: dict[str, str] | None,
) -> ImportedAarsregnskapPrior:
    doc_year: int | None = None
    for child in nsp_root:
        if _local(child.tag) == "inntektsaar" and child.text and child.text.strip().isdigit():
            doc_year = int(child.text.strip())
            break

    code_year = doc_year if (doc_year in skatt_codes.YEARS) else max(skatt_codes.YEARS)
    post_meta = skatt_codes.posts(code_year)

    movements: list[LedgerAccountBalance] = []
    cumulative: list[LedgerAccountBalance] = []

    for section in NSP_SECTIONS.values():
        cur: ET.Element | None = nsp_root
        for segment in section.path:
            if cur is None:
                break
            nxt = None
            for child in cur:
                if _local(child.tag) == segment:
                    nxt = child
                    break
            cur = nxt
        if cur is None:
            continue

        for item in cur:
            if _local(item.tag) != section.item:
                continue
            code = ""
            amount: Decimal | None = None
            for sub in item:
                sloc = _local(sub.tag)
                if sloc == "type":
                    for leaf in sub:
                        if leaf.text and leaf.text.strip():
                            code = leaf.text.strip()
                            break
                    if not code and sub.text and sub.text.strip():
                        code = sub.text.strip()
                elif sloc == "beloep":
                    amount = _extract_beloep(sub)
            if not code or amount is None or amount == ZERO:
                continue

            meta = post_meta.get((section.category, code))
            subtracted = meta is not None and meta.kategori == "negativ"
            # Known fallback negative posts if code list year didn't contain an older code.
            if meta is None and code in ("2080", "2090", "3300", "7099"):
                subtracted = True
            natural = -amount if subtracted else amount
            net = -natural if section.credit_side else natural
            acc_type = _account_type_for_code(
                code, result_side=section.result, credit_side=section.credit_side
            )
            entry = LedgerAccountBalance(
                account_number=code,
                description=meta.name if meta is not None else code,
                account_type=acc_type,
                net=net,
            )
            if section.result:
                movements.append(entry)
            else:
                cumulative.append(entry)

    if not movements and not cumulative:
        raise InvalidAarsregnskapDataError(
            "Fant ingen resultat- eller balanseposter i næringsspesifikasjonen."
        )

    overrides = _balances_to_overrides(movements, cumulative, account_mapping=account_mapping)
    notes = [
        f"Importerte fjorårstall fra næringsspesifikasjon ({doc_year or for_year - 1}) "
        "og mappet postene til Brønnøysund-linjer (RR-0002-U)."
    ]
    return ImportedAarsregnskapPrior(
        source="naeringsspesifikasjon_xml",
        source_year=doc_year,
        prior_year_overrides=overrides,
        notes=notes,
        lines_imported=len(overrides),
    )


def _decode_text(raw: bytes) -> str:
    if b"\x00" in raw:
        raise InvalidAarsregnskapDataError(
            "CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses."
        )
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if "\x00" in text:
            raise InvalidAarsregnskapDataError(
                "CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses."
            )
        return text
    raise InvalidAarsregnskapDataError("Kunne ikke lese tegnsettet i CSV-filen.")


def _parse_saldobalanse_csv(
    raw: bytes,
    *,
    for_year: int,
    account_mapping: dict[str, str] | None,
) -> ImportedAarsregnskapPrior:
    text = _decode_text(raw)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        raise InvalidAarsregnskapDataError("CSV-filen inneholder for få rader til en saldobalanse.")

    # Auto-detect delimiter from the header/first rows.
    sample = "\n".join(lines[:10])
    delimiter = ";"
    if sample.count(";") >= sample.count(",") and sample.count(";") >= sample.count("\t"):
        delimiter = ";"
    elif sample.count("\t") > sample.count(","):
        delimiter = "\t"
    else:
        delimiter = ","

    try:
        reader = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as err:
        raise InvalidAarsregnskapDataError(
            "CSV-filen er skadet eller har ugyldige anførselstegn."
        ) from err
    if not reader:
        raise InvalidAarsregnskapDataError("Tom CSV-fil.")

    # Locate header row (first row containing something like "konto").
    header_idx: int | None = None
    acc_col: int | None = None
    name_col: int | None = None
    bal_col: int | None = None
    debit_col: int | None = None
    credit_col: int | None = None

    for idx, row in enumerate(reader[:15]):
        norm = [c.strip().lower().lstrip("\ufeff") for c in row]
        for ci, col in enumerate(norm):
            if col in (
                "konto",
                "kontonr",
                "kontonummer",
                "account",
                "account_number",
                "accountno",
                "nr",
            ) or col.startswith("kontonr"):
                acc_col = ci
                header_idx = idx
                break
        if header_idx is not None:
            for ci, col in enumerate(norm):
                if ci == acc_col:
                    continue
                if name_col is None and any(
                    k in col for k in ("kontonavn", "navn", "beskrivelse", "description", "name")
                ):
                    name_col = ci
                if (
                    any(
                        k in col
                        for k in (
                            "ub",
                            "utgående",
                            "utgaaende",
                            "sluttsaldo",
                            "closing",
                            "saldo",
                            "beløp",
                            "belop",
                            "netto",
                            "endring",
                        )
                    )
                    and (
                        bal_col is None
                        or any(
                            p in col
                            for p in ("ub", "utgående", "utgaaende", "closing", "sluttsaldo")
                        )
                    )
                    and not col.startswith(("ib", "inngående", "inngaaende", "opening"))
                ):
                    bal_col = ci
                if debit_col is None and col in ("debet", "debit", "ub debet", "debet ub"):
                    debit_col = ci
                if credit_col is None and col in ("kredit", "credit", "ub kredit", "kredit ub"):
                    credit_col = ci
            break

    if header_idx is None or acc_col is None:
        # Fallback: assume no header if first column starts with 4 digits.
        first_row = reader[0]
        if len(first_row) >= 2 and _account_int(first_row[0]) is not None:
            header_idx = -1
            acc_col = 0
            if len(first_row) >= 3 and _parse_amount(first_row[-1]) is not None:
                name_col = 1
                bal_col = len(first_row) - 1
            else:
                bal_col = 1
        else:
            raise InvalidAarsregnskapDataError(
                "Fant ikke kolonner for kontonummer og utgående saldo i CSV-filen. "
                "Forventet kolonneoverskrifter som «Konto» og «UB» / «Saldo»."
            )

    if bal_col is None and (debit_col is None or credit_col is None):
        raise InvalidAarsregnskapDataError(
            "Fant ikke saldokolonne (f.eks. «UB», «Utgående saldo», «Saldo», eller «Debet» + "
            "«Kredit») i CSV-filen."
        )

    movements: list[LedgerAccountBalance] = []
    balance_rows: list[LedgerAccountBalance] = []
    for row in reader[header_idx + 1 :]:
        if acc_col >= len(row):
            continue
        raw_acc = row[acc_col].strip()
        num = _account_int(raw_acc)
        if num is None or num < 1000 or num > 8999:
            continue
        acc_str = str(num)
        desc = row[name_col].strip() if name_col is not None and name_col < len(row) else acc_str

        net: Decimal | None = None
        if bal_col is not None and bal_col < len(row):
            net = _parse_amount(row[bal_col])
        elif debit_col is not None and credit_col is not None:
            d_val = _parse_amount(row[debit_col]) if debit_col < len(row) else ZERO
            c_val = _parse_amount(row[credit_col]) if credit_col < len(row) else ZERO
            net = (d_val or ZERO) - (c_val or ZERO)

        if net is None or net == ZERO:
            continue

        if num >= 3000:
            acc_type = (
                AccountType.INNTEKT
                if (3000 <= num <= 3999 or 8000 <= num <= 8099)
                else AccountType.KOSTNAD
            )
            movements.append(
                LedgerAccountBalance(
                    account_number=acc_str,
                    description=desc,
                    account_type=acc_type,
                    net=net,
                )
            )
        else:
            if 1000 <= num <= 1999:
                acc_type = AccountType.EIENDEL
            elif 2000 <= num <= 2099:
                acc_type = AccountType.EGENKAPITAL
            else:
                acc_type = AccountType.GJELD
            balance_rows.append(
                LedgerAccountBalance(
                    account_number=acc_str,
                    description=desc,
                    account_type=acc_type,
                    net=net,
                )
            )

    if not movements and not balance_rows:
        raise InvalidAarsregnskapDataError(
            "Fant ingen gyldige NS 4102-kontolinjer (1000-8999) med beløp i CSV-filen."
        )

    # Detect whether the trial balance is pre-closing (1000-2999 don't balance alone,
    # whereas 1000-8999 do) vs post-closing (1000-2999 balance on their own).
    bal_sum = sum((r.net for r in balance_rows), ZERO)
    all_sum = bal_sum + sum((r.net for r in movements), ZERO)
    if abs(bal_sum) > Decimal("1") and abs(all_sum) < abs(bal_sum):
        cumulative = [*balance_rows, *movements]
    else:
        cumulative = balance_rows

    overrides = _balances_to_overrides(movements, cumulative, account_mapping=account_mapping)
    notes = [
        f"Importerte {len(movements) + len(balance_rows)} kontolinjer fra saldobalanse (CSV) "
        "og mappet dem til Brønnøysund-linjer (RR-0002-U)."
    ]
    return ImportedAarsregnskapPrior(
        source="saldobalanse_csv",
        source_year=for_year - 1,
        prior_year_overrides=overrides,
        notes=notes,
        lines_imported=len(overrides),
    )


def parse_prior_year_uploads(
    uploads: list[tuple[str, bytes]],
    *,
    for_year: int,
    expected_orgnr: str | None = None,
    account_mapping: dict[str, str] | None = None,
) -> ImportedAarsregnskapPrior:
    """Detect and parse RR-0002 XML/ZIP, Næringsspesifikasjon XML/ZIP, or Saldobalanse CSV."""
    files = _unpack_uploads(uploads)

    rr0002_roots: list[ET.Element] = []
    nsp_roots: list[ET.Element] = []
    csv_files: list[tuple[str, bytes]] = []

    for filename, data in files:
        stripped = data.lstrip()
        lower = filename.lower()
        if lower.endswith(".xml") or stripped.startswith(b"<"):
            root = _parse_xml_root(data, filename)
            if _is_rr0002_root(root):
                rr0002_roots.append(root)
            else:
                embedded = _extract_embedded_nsp_xmls(root)
                if embedded:
                    nsp_roots.extend(embedded)
        elif lower.endswith((".csv", ".tsv", ".txt")):
            csv_files.append((filename, data))

    if rr0002_roots:
        return _parse_rr0002_documents(
            rr0002_roots,
            for_year=for_year,
            expected_orgnr=expected_orgnr,
        )
    if nsp_roots:
        return _parse_naeringsspesifikasjon(
            nsp_roots[0],
            for_year=for_year,
            account_mapping=account_mapping,
        )
    if csv_files:
        return _parse_saldobalanse_csv(
            csv_files[0][1],
            for_year=for_year,
            account_mapping=account_mapping,
        )

    raise InvalidAarsregnskapDataError(
        "Ukjent filformat. Last opp Brønnøysund RR-0002 / RR-0002-U XML (eller ZIP), "
        "Skatteetaten næringsspesifikasjon XML, eller en saldobalanse i CSV-format."
    )


__all__ = [
    "ImportedAarsregnskapPrior",
    "parse_brreg_regnskap_json",
    "parse_prior_year_uploads",
]
