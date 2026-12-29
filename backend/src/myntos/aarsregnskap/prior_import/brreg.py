"""Brønnøysundregistrene Regnskapsregisteret open API JSON parser."""

from __future__ import annotations

from typing import Any

from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError

from .types import ImportedAarsregnskapPrior, _round_opt


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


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
        if isinstance(raw, str) and len(raw) >= 4 and raw[:4].isascii() and raw[:4].isdigit():
            parsed = int(raw[:4])
            if 1900 <= parsed <= 2100:
                return parsed
    return None


def parse_brreg_regnskap_json(
    records: list[dict[str, Any]],
    *,
    for_year: int,
    known_share_capital: int | None = None,
) -> ImportedAarsregnskapPrior:
    """Map Brønnøysundregistrene's open Regnskapsregisteret JSON to RR-0002-U overrides."""
    dict_records = [r for r in records if isinstance(r, dict)]
    if not dict_records:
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
    exact_selskap = [r for r in dict_records if _record_year(r) == target_year and _is_company(r)]
    if exact_selskap:
        chosen = exact_selskap[0]
        chosen_year = target_year
    else:
        earlier_selskap = [
            (yr, r)
            for r in dict_records
            if (yr := _record_year(r)) is not None and yr < for_year and _is_company(r)
        ]
        if earlier_selskap:
            earlier_selskap.sort(key=lambda pair: pair[0], reverse=True)
            chosen_year, chosen = earlier_selskap[0]
        else:
            exact_any = [r for r in dict_records if _record_year(r) == target_year]
            if exact_any:
                chosen = exact_any[0]
                chosen_year = target_year

    if chosen is None:
        raise InvalidAarsregnskapDataError(
            f"Fant ikke noe innlevert årsregnskap for {target_year} eller tidligere i "
            "Regnskapsregisteret hos Brønnøysundregistrene."
        )

    raw_valuta = chosen.get("valuta")
    if isinstance(raw_valuta, str):
        valuta = raw_valuta.strip().upper()
        if valuta and valuta != "NOK":
            raise InvalidAarsregnskapDataError(
                f"Årsregnskapet i Regnskapsregisteret er oppgitt i {valuta}, men Myntos støtter "
                "bare import av årsregnskap i NOK."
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
    res = _as_dict(chosen.get("resultatregnskapResultat"))
    drift = _as_dict(res.get("driftsresultat"))
    driftsinnt = _as_dict(drift.get("driftsinntekter"))
    driftskost = _as_dict(drift.get("driftskostnad"))
    finans = _as_dict(res.get("finansresultat"))
    fin_inn = _as_dict(finans.get("finansinntekt"))
    fin_kost = _as_dict(finans.get("finanskostnad"))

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

    known_fin_kost = (rente_konsern or 0) + (annen_rente or 0)
    if sum_fin_inn is not None and sum_fin_inn != 0:
        overrides["annen_finansinntekt"] = sum_fin_inn
    if rente_konsern is not None and rente_konsern != 0:
        overrides["rentekostnad_konsern"] = rente_konsern
    if annen_rente is not None and annen_rente != 0:
        overrides["annen_rentekostnad"] = annen_rente
    if sum_fin_kost is not None:
        rem_fin_kost = sum_fin_kost - known_fin_kost
        if rem_fin_kost != 0:
            overrides["annen_finanskostnad"] = rem_fin_kost
        if sum_fin_inn is None and netto_finans is not None:
            implied_fin_inn = netto_finans + sum_fin_kost
            if implied_fin_inn != 0:
                overrides["annen_finansinntekt"] = implied_fin_inn
    elif sum_fin_inn is not None and netto_finans is not None:
        implied_fin_kost = sum_fin_inn - netto_finans
        rem_fin_kost = implied_fin_kost - known_fin_kost
        if rem_fin_kost != 0:
            overrides["annen_finanskostnad"] = rem_fin_kost
    elif netto_finans is not None:
        residual_net = netto_finans + known_fin_kost
        if residual_net > 0:
            overrides["annen_finansinntekt"] = residual_net
        elif residual_net < 0:
            overrides["annen_finanskostnad"] = -residual_net

    skatt = _round_opt(res.get("ordinaertResultatSkattekostnad"))
    if skatt is not None:
        overrides["skattekostnad"] = skatt

    # --- Balanse: Eiendeler ---
    eiendeler = _as_dict(chosen.get("eiendeler"))
    anlegg = _as_dict(eiendeler.get("anleggsmidler"))
    omlop = _as_dict(eiendeler.get("omloepsmidler"))

    goodwill = _round_opt(eiendeler.get("goodwill"))
    sum_anlegg = _round_opt(anlegg.get("sumAnleggsmidler"))
    sum_eiendeler = _round_opt(eiendeler.get("sumEiendeler"))

    varer = _round_opt(eiendeler.get("sumVarer"))
    fordringer = _round_opt(eiendeler.get("sumFordringer"))
    investeringer = _round_opt(eiendeler.get("sumInvesteringer"))
    bank = _round_opt(eiendeler.get("sumBankinnskuddOgKontanter"))
    sum_omlop = _round_opt(omlop.get("sumOmloepsmidler"))

    # Derive missing asset category totals from sumEiendeler when Brreg omits
    # anleggsmidler or omloepsmidler sub-objects (mirroring sumGjeld below).
    if sum_anlegg is None and sum_omlop is not None and sum_eiendeler is not None:
        sum_anlegg = sum_eiendeler - sum_omlop
    elif sum_omlop is None and sum_anlegg is not None and sum_eiendeler is not None:
        sum_omlop = sum_eiendeler - sum_anlegg
    elif sum_anlegg is None and sum_omlop is None and sum_eiendeler is not None:
        sum_omlop = sum_eiendeler - (goodwill or 0)

    if goodwill is not None and goodwill != 0:
        overrides["goodwill"] = goodwill
    if sum_anlegg is not None:
        rem_anlegg = sum_anlegg - (goodwill or 0)
        if rem_anlegg != 0:
            overrides["driftslosore_inventar"] = rem_anlegg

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
    ek_gjeld = _as_dict(chosen.get("egenkapitalGjeld"))
    ek = _as_dict(ek_gjeld.get("egenkapital"))
    innskutt = _as_dict(ek.get("innskuttEgenkapital"))
    opptjent = _as_dict(ek.get("opptjentEgenkapital"))
    gjeld = _as_dict(ek_gjeld.get("gjeldOversikt"))

    # Brreg's public JSON API spells this "sumInnskuttEgenkaptial" (official typo).
    sum_innskutt = _round_opt(
        innskutt.get("sumInnskuttEgenkapital")
        if innskutt.get("sumInnskuttEgenkapital") is not None
        else innskutt.get("sumInnskuttEgenkaptial")
    )
    sum_opptjent = _round_opt(opptjent.get("sumOpptjentEgenkapital"))
    sum_ek = _round_opt(ek.get("sumEgenkapital"))

    if sum_innskutt is None and sum_opptjent is not None and sum_ek is not None:
        derived_innskutt = sum_ek - sum_opptjent
        if derived_innskutt != 0:
            sum_innskutt = derived_innskutt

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
    elif sum_ek is not None:
        derived_opptjent = sum_ek - (sum_innskutt or 0)
        if derived_opptjent > 0:
            overrides["annen_egenkapital"] = derived_opptjent
        elif derived_opptjent < 0:
            overrides["udekket_tap"] = -derived_opptjent
        elif sum_innskutt is None:
            overrides["annen_egenkapital"] = 0

    sum_lang = _round_opt(_nested(gjeld, "langsiktigGjeld", "sumLangsiktigGjeld"))
    sum_kort = _round_opt(_nested(gjeld, "kortsiktigGjeld", "sumKortsiktigGjeld"))
    sum_gjeld = _round_opt(gjeld.get("sumGjeld"))

    # Derive the missing debt side from sumGjeld without misclassifying long-term
    # debt as short-term when sumKortsiktigGjeld is explicitly 0.
    if sum_lang is None and sum_kort is not None and sum_gjeld is not None:
        sum_lang = sum_gjeld - sum_kort
    elif sum_kort is None and sum_lang is not None and sum_gjeld is not None:
        sum_kort = sum_gjeld - sum_lang
    elif sum_lang is None and sum_kort is None and sum_gjeld is not None:
        sum_kort = sum_gjeld

    if sum_lang is not None and sum_lang != 0:
        overrides["ovrig_langsiktig_gjeld"] = sum_lang
    if sum_kort is not None and sum_kort != 0:
        overrides["annen_kortsiktig_gjeld"] = sum_kort

    # --- Metadata hints (handle Brreg's "regnkapsprinsipper" typo) ---
    prinsipper = _as_dict(chosen.get("regnskapsprinsipper")) or _as_dict(
        chosen.get("regnkapsprinsipper")
    )
    if isinstance(prinsipper.get("smaaForetak"), bool):
        draft_hints["small_company"] = prinsipper["smaaForetak"]
    virksomhet = _as_dict(chosen.get("virksomhet"))
    if isinstance(virksomhet.get("morselskap"), bool):
        draft_hints["is_parent"] = virksomhet["morselskap"]
    revisjon = _as_dict(chosen.get("revisjon"))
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
