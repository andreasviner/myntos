"""Serializing a :class:`Naeringsspesifikasjon` into the XSD-ordered XML tree."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal
from typing import cast

from myntos.skattemelding.naeringsspesifikasjon.types import (
    _NEGATIVE_SALDO_EQUITY_GROUPS,
    _SALDO_BALANCE_POST,
    FORDELT_ID,
    SECTIONS,
    ZERO,
    EnkDocumentDetails,
    GainLossLine,
    JordbrukskontoSpec,
    LinearAssetLine,
    Naeringsspesifikasjon,
    NonDepreciableAssetLine,
    Regnskapsplikt,
    SaldoLine,
    ToemmerkontoSpec,
    Virksomhetstype,
    _money,
)
from myntos.skattemelding.xmlwriter import Node


def _beloep(amount: Decimal) -> Node:
    return {"beloep": {"beloep": _money(amount)}}


def _lines(tree: dict[str, object], path: Iterable[str], item: str) -> list[object]:
    """The list of ``item`` elements at ``path``, made on the way down if it is not there.

    Only this module puts anything at these paths, and only dicts and lists, so
    the casts say what was put there rather than guess at it.
    """
    node = tree
    for name in path:
        node = cast(dict[str, object], node.setdefault(name, {}))
    return cast(list[object], node.setdefault(item, []))


def _omloepsmiddel_spec(
    nsp: Naeringsspesifikasjon,
) -> tuple[dict[str, object], set[tuple[str, str]]]:
    """Build ``spesifikasjonAvOmloepsmiddel`` for ENK ``ingenRegnskapsplikt``.

    Returns the XML node and the balance posts Skatteetaten auto-creates from it
    (1500, 1400, 1401), which are omitted from ``balanseregnskap`` to avoid
    double-counting.
    """
    if nsp.regnskapsplikt is not Regnskapsplikt.INGEN:
        return {}, set()
    by_key = {(p.category, p.code): p.natural for p in nsp.posts}
    post_1500 = by_key.get(("balanseverdiForOmloepsmiddel", "1500"), ZERO)
    post_1400 = by_key.get(("balanseverdiForOmloepsmiddel", "1400"), ZERO)
    post_1401 = by_key.get(("balanseverdiForOmloepsmiddel", "1401"), ZERO)

    spec: dict[str, object] = {}
    omitted: set[tuple[str, str]] = set()

    if post_1500 > 0:
        spec["spesifikasjonAvSkattemessigVerdiPaaFordring"] = {
            "kundefordringOgIkkeFakturertDriftsinntekt": _beloep(post_1500)
        }
        omitted.add(("balanseverdiForOmloepsmiddel", "1500"))

    if post_1400 > 0 or post_1401 > 0:
        varelager: dict[str, object] = {}
        farm = dict(nsp.farm_count_totals)
        buskap_val = _money(max(ZERO, farm.get("buskap", ZERO)))
        raavare_val = _money(max(ZERO, farm.get("raavareOgInnkjoeptHalvfabrikata", ZERO)))
        if post_1400 > 0:
            counted_1400 = buskap_val + raavare_val
            if counted_1400 > 0 and counted_1400 <= post_1400:
                if raavare_val > 0:
                    varelager["raavareOgInnkjoeptHalvfabrikata"] = _beloep(raavare_val)
                remainder = _money(post_1400 - counted_1400)
                if remainder > 0:
                    varelager["innkjoeptVareForVideresalg"] = _beloep(remainder)
                if buskap_val > 0:
                    varelager["buskap"] = _beloep(buskap_val)
            else:
                varelager["innkjoeptVareForVideresalg"] = _beloep(post_1400)
            omitted.add(("balanseverdiForOmloepsmiddel", "1400"))
        if post_1401 > 0:
            varelager["selvprodusertVareBenyttetIEgenProduksjon"] = _beloep(post_1401)
            omitted.add(("balanseverdiForOmloepsmiddel", "1401"))
        if varelager:
            spec["spesifikasjonAvSkattemessigVarelager"] = varelager

    return spec, omitted


def _auto_derived_posts(
    nsp: Naeringsspesifikasjon, omloeps_omitted: set[tuple[str, str]]
) -> set[tuple[str, str]]:
    """Posts Skatteetaten auto-creates under ``ingenRegnskapsplikt`` from specifications."""
    if nsp.regnskapsplikt is not Regnskapsplikt.INGEN:
        return set()
    omitted = set(omloeps_omitted)
    if nsp.saldi or nsp.linear_assets:
        total_dep = sum((s.depreciation for s in nsp.saldi), ZERO) + sum(
            (a.depreciation for a in nsp.linear_assets), ZERO
        )
        if total_dep > 0:
            omitted.add(("annenDriftskostnad", "6000"))
    if nsp.linear_assets and sum((a.closing for a in nsp.linear_assets if a.closing > 0), ZERO) > 0:
        omitted.add(("balanseverdiForAnleggsmiddel", "1295"))
    if nsp.saldi:
        if sum((s.income for s in nsp.saldi), ZERO) > 0:
            omitted.add(("annenDriftsinntekt", "3895"))
        positive_by_group: dict[str, Decimal] = defaultdict(lambda: ZERO)
        has_negative_equity_saldo = False
        for saldo in nsp.saldi:
            if saldo.closing > 0:
                positive_by_group[saldo.saldogruppe] += saldo.closing
            elif saldo.closing < 0 and saldo.saldogruppe in _NEGATIVE_SALDO_EQUITY_GROUPS:
                has_negative_equity_saldo = True
        for group, total in positive_by_group.items():
            post_code = _SALDO_BALANCE_POST.get(group)
            if total > 0 and post_code is not None:
                omitted.add(("balanseverdiForAnleggsmiddel", post_code))
        if has_negative_equity_saldo:
            omitted.add(("egenkapital", "2095"))
    if nsp.gain_loss is not None:
        if nsp.gain_loss.income > 0:
            omitted.add(("annenDriftsinntekt", "3890"))
        if nsp.gain_loss.deduction > 0:
            omitted.add(("annenDriftskostnad", "7890"))
        if nsp.gain_loss.closing < 0:
            omitted.add(("balanseverdiForAnleggsmiddel", "1296"))
        elif nsp.gain_loss.closing > 0:
            omitted.add(("egenkapital", "2096"))
    if nsp.toemmerkonto is not None:
        if nsp.toemmerkonto.income > 0:
            omitted.add(("annenDriftsinntekt", "3910"))
        if nsp.toemmerkonto.transferred != 0:
            omitted.add(("annenDriftskostnad", "7910"))
        if nsp.toemmerkonto.deduction > 0:
            omitted.add(("annenDriftskostnad", "7911"))
        if nsp.toemmerkonto.closing < 0:
            omitted.add(("balanseverdiForAnleggsmiddel", "1298"))
        elif nsp.toemmerkonto.closing > 0:
            omitted.add(("egenkapital", "2098"))
    if nsp.jordbrukskonto is not None:
        if nsp.jordbrukskonto.income > 0:
            omitted.add(("annenDriftsinntekt", "3911"))
        if nsp.jordbrukskonto.transferred != 0:
            omitted.add(("annenDriftskostnad", "7912"))
        if nsp.jordbrukskonto.deduction > 0:
            omitted.add(("annenDriftskostnad", "7913"))
        if nsp.jordbrukskonto.closing < 0:
            omitted.add(("balanseverdiForAnleggsmiddel", "1299"))
        elif nsp.jordbrukskonto.closing > 0:
            omitted.add(("egenkapital", "2099"))
    return omitted


def document(
    nsp: Naeringsspesifikasjon,
    *,
    partsreferanse: int,
    enk_details: EnkDocumentDetails | None = None,
) -> dict[str, object]:
    """The tree :func:`myntos.skattemelding.xmlwriter.write` turns into the XML.

    ``partsreferanse`` is Skatteetaten's number for the taxpayer, read off the
    skattemelding fetched for the year (``partsnummer`` in an upersonlig one,
    ``partsreferanse`` in a personlig one).
    """
    tree: dict[str, object] = {"partsreferanse": partsreferanse, "inntektsaar": nsp.year}
    omloeps_spec, omloeps_omitted = _omloepsmiddel_spec(nsp)
    omitted = _auto_derived_posts(nsp, omloeps_omitted)
    for post in nsp.posts:
        if (post.category, post.code) in omitted:
            continue
        section = SECTIONS[post.category]
        _lines(tree, section.path, section.item).append(
            {
                "id": post.code,
                "beloep": _beloep(post.amount),
                "type": {"resultatOgBalanseregnskapstype": post.code},
            }
        )

    if nsp.non_depreciable_assets or nsp.saldi or nsp.linear_assets or nsp.gain_loss:
        spec: dict[str, object] = {}
        if nsp.non_depreciable_assets:
            spec["ikkeAvskrivbartAnleggsmiddel"] = [
                _ikke_avskrivbart_node(line) for line in nsp.non_depreciable_assets
            ]
        if nsp.saldi:
            spec["saldoavskrevetAnleggsmiddel"] = [_saldo_node(line) for line in nsp.saldi]
        if nsp.linear_assets:
            spec["lineaertavskrevetAnleggsmiddel"] = [
                _lineaert_node(line) for line in nsp.linear_assets
            ]
        if nsp.gain_loss:
            spec["gevinstOgTapskonto"] = [_gain_loss_node(nsp.gain_loss)]
        tree["spesifikasjonAvAnleggsmiddel"] = spec

    if omloeps_spec:
        tree["spesifikasjonAvOmloepsmiddel"] = omloeps_spec

    if nsp.business_type is Virksomhetstype.OEVRIG_SELSKAP:
        tree["beregnetNaeringsinntekt"] = {
            "fordeltBeregnetNaeringsinntektForUpersonligSkattepliktig": [
                {"id": FORDELT_ID, "fordeltSkattemessigResultat": _beloep(nsp.taxable_result)}
            ]
        }
    elif nsp.business_type is Virksomhetstype.ENKELTPERSONFORETAK:
        details = enk_details or EnkDocumentDetails()
        fordelt_naering: dict[str, object] = {
            "id": FORDELT_ID,
            "identifikatorForFordeltBeregnetPersoninntekt": {"tekst": "1"},
            "identifikatorForFordeltBeregnetNaeringsinntekt": {"tekst": "1"},
            "naeringstype": {"naeringstype": details.naeringstype},
            "fordeltSkattemessigResultat": _beloep(nsp.taxable_result),
            "andelAvFordeltSkattemessigResultatTilordnetInnehaver": {
                "prosent": details.andel_innehaver
            },
        }
        if details.kommunenummer:
            fordelt_naering["kommunenummer"] = {"kommunenummer": details.kommunenummer}
        if details.naeringsbeskrivelse:
            fordelt_naering["naeringsbeskrivelse"] = {"tekst": details.naeringsbeskrivelse}
        tree["beregnetNaeringsinntekt"] = {
            "fordeltBeregnetNaeringsinntektForPersonligSkattepliktigEllerSdf": [fordelt_naering]
        }

        fordelt_person: dict[str, object] = {
            "id": "fordeltBeregnetPersoninntekt",
            "identifikatorForFordeltBeregnetPersoninntekt": {"tekst": "1"},
            "identifikatorForFordeltBeregnetNaeringsinntekt": {"tekst": "1"},
            "antallMaanederDrevetIAar": {"heltall": details.antall_maaneder},
            "andelAvPersoninntektTilordnetInnehaver": {"prosent": details.andel_innehaver},
        }
        if details.rentekostnad_foretaksgjeld > 0:
            fordelt_person["rentekostnadPaaForetaksgjeld"] = _beloep(
                details.rentekostnad_foretaksgjeld
            )
        if details.kapitalinntekt > 0:
            fordelt_person["kapitalinntektTilKorrigeringAvPersoninntekt"] = _beloep(
                details.kapitalinntekt
            )
        if details.kapitalkostnad > 0:
            fordelt_person["kapitalkostnadTilKorrigeringAvPersoninntekt"] = _beloep(
                details.kapitalkostnad
            )
        if details.skjermingsgrunnlag:
            fordelt_person["spesifikasjonAvSkjermingsgrunnlag"] = [
                {
                    "id": stype,
                    "skjermingsgrunnlagstype": {"skjermingsgrunnlagstype": stype},
                    "inngaaendeVerdi": _beloep(opening),
                    "utgaaendeVerdi": _beloep(closing),
                }
                for stype, opening, closing in details.skjermingsgrunnlag
            ]
        if details.skjermingsrente is not None:
            fordelt_person["skjermingsrente"] = {"prosent": details.skjermingsrente}
        tree["beregnetPersoninntekt"] = {"fordeltBeregnetPersoninntekt": [fordelt_person]}

        has_formue_split = any(
            v is not None and v > 0
            for v in (
                details.formue_with_discount,
                details.formue_without_discount,
                details.formue_debt,
            )
        )
        if has_formue_split:
            formue_item: dict[str, object] = {"id": "1"}
            if details.kommunenummer:
                formue_item["kommunenummer"] = {"kommunenummer": details.kommunenummer}
            if details.formue_with_discount and details.formue_with_discount > 0:
                formue_item[
                    "verdiFoerVerdsettingsrabattForFormuesobjekterOmfattetAvVerdsettingsrabattTilordnetInnehaver"
                ] = _beloep(details.formue_with_discount)
            if details.formue_without_discount and details.formue_without_discount > 0:
                formue_item[
                    "formuesverdiForFormuesobjekterIkkeOmfattetAvVerdsettingsrabattTilordnetInnehaver"
                ] = _beloep(details.formue_without_discount)
            if details.formue_debt and details.formue_debt > 0:
                formue_item["samletGjeldTilordnetInnehaver"] = _beloep(details.formue_debt)
            tree["samletGjeldOgFormuesobjekter"] = {
                "samletGjeldOgFormuesobjekterTilordnetInnehaverPerKommune": [formue_item]
            }

    if nsp.permanent or nsp.temporary_differences:
        forskjell_node: dict[str, object] = {}
        if nsp.permanent:
            forskjell_node["permanentForskjell"] = [
                {
                    "id": difference.type,
                    "permanentForskjellstype": {"permanentForskjellstype": difference.type},
                    "beloep": _beloep(difference.amount),
                }
                for difference in nsp.permanent
            ]
        if nsp.temporary_differences:
            mf_nodes: list[dict[str, object]] = []
            for idx, td in enumerate(nsp.temporary_differences, start=1):
                node: dict[str, object] = {
                    "id": f"mf-{idx}-{td.type}",
                    "midlertidigForskjellstype": {"midlertidigForskjellstype": td.type},
                }
                tk = td.tilleggskategori
                if td.regnskapsmessig is not None and tk != "skattemessig":
                    node["regnskapsmessigVerdi"] = _beloep(td.regnskapsmessig)
                if td.skattemessig is not None and tk != "regnskapsmessig":
                    node["skattemessigVerdi"] = _beloep(td.skattemessig)
                if td.regnskapsmessig_forrige is not None and tk not in ("skattemessig", None):
                    node["regnskapsmessigVerdiForrigeInntektsaar"] = _beloep(
                        td.regnskapsmessig_forrige
                    )
                if td.skattemessig_forrige is not None and tk not in ("regnskapsmessig", None):
                    node["skattemessigVerdiForrigeInntektsaar"] = _beloep(td.skattemessig_forrige)
                if td.beskrivelse:
                    node["beskrivelse"] = {"tekst": td.beskrivelse}
                mf_nodes.append(node)
            forskjell_node["midlertidigForskjell"] = mf_nodes
        tree["forskjellMellomRegnskapsmessigOgSkattemessigVerdi"] = forskjell_node

    virksomhet: dict[str, object] = {
        "regnskapspliktstype": {"regnskapspliktstype": nsp.regnskapsplikt.value},
        "regnskapsperiode": {"start": {"dato": nsp.start}, "slutt": {"dato": nsp.end}},
        "virksomhetstype": {"virksomhetstype": nsp.business_type.value},
    }
    if nsp.rules is not None:
        virksomhet["regeltypeForAarsregnskap"] = {"regeltypeForAarsregnskap": nsp.rules}
    tree["virksomhet"] = virksomhet

    tree["egenkapitalavstemming"] = {
        "inngaaendeEgenkapital": _beloep(nsp.equity_opening),
        "egenkapitalendring": [
            {
                "id": change.type,
                "egenkapitalendringstype": {"egenkapitalendringstype": change.type},
                "beloep": _beloep(change.amount),
            }
            for change in nsp.equity_changes
        ],
    }
    tree["skalBekreftesAvRevisor"] = nsp.has_auditor
    if nsp.is_enk and nsp.toemmerkonto is not None:
        tree["skogbruk"] = {"skogOgToemmerkonto": [_toemmerkonto_node(nsp.toemmerkonto)]}
    if nsp.is_enk and nsp.jordbrukskonto is not None:
        tree["jordbruk"] = {"jordbrukskonto": [_jordbrukskonto_node(nsp.jordbrukskonto)]}
    return tree


def _jordbrukskonto_node(spec: JordbrukskontoSpec) -> Node:
    """Non-derived inputs of ``Jordbrukskonto`` (XSD v6/v7); Skatteetaten derives the rest."""
    node: dict[str, object] = {
        "id": "jordbrukskonto-1",
        "driftsenhet": {"tekst": spec.driftsenhet},
        "satsForInntektsfoeringOgInntektsfradrag": {"prosent": spec.rate_percent},
    }
    if spec.kommunenummer:
        node["kommunenummer"] = {"kommunenummer": spec.kommunenummer}
    if spec.opening:
        node["inngaaendeVerdiPaaJordbrukskonto"] = _beloep(spec.opening)
    if spec.transferred:
        node["andelAvDriftsresultatSomOverfoeresTilJordbrukskonto"] = _beloep(spec.transferred)
    return node


def _toemmerkonto_node(spec: ToemmerkontoSpec) -> Node:
    """Non-derived inputs of ``SkogOgToemmerkonto`` (XSD v6/v7); Skatteetaten derives the rest."""
    node: dict[str, object] = {
        "id": "toemmerkonto-1",
        "driftsenhet": {"tekst": spec.driftsenhet},
        "satsForInntektsfoeringOgInntektsfradrag": {"prosent": spec.rate_percent},
    }
    if spec.opening:
        node["inngaaendeVerdiPaaToemmerkonto"] = _beloep(spec.opening)
    if spec.transferred:
        node["andelAvDriftsresultatSomOverfoeresTilToemmerkonto"] = _beloep(spec.transferred)
    return node


def _saldo_node(line: SaldoLine) -> Node:
    node: dict[str, object] = {
        "id": f"saldo-{line.key}",
        "objektidentifikator": {"tekst": line.key},
        "objektbeskrivelse": {"tekst": line.label},
        "saldogruppe": {"saldogruppe": line.saldogruppe},
        "avskrivningssats": {"prosent": line.rate_percent},
        "erDetFysiskAnleggsmiddelIUtgaaendeVerdi": {"boolsk": line.physical},
    }
    for name, amount in (
        ("inngaaendeVerdi", line.opening),
        ("nyanskaffelse", line.additions),
        ("offentligTilskudd", line.grants),
        ("vederlagVedRealisasjonOgUttak", line.disposals),
    ):
        if amount:
            node[name] = _beloep(amount)
    if line.to_gain_loss_account > 0:
        node["gevinstOverfoertTilGevinstOgTapskonto"] = _beloep(line.to_gain_loss_account)
    elif line.to_gain_loss_account < 0:
        node["tapOverfoertTilGevinstOgTapskonto"] = _beloep(-line.to_gain_loss_account)
    return node


def _lineaert_node(line: LinearAssetLine) -> Node:
    """Non-derived inputs of ``LineaertavskrevetAnleggsmiddel`` (XSD v6/v7)."""
    node: dict[str, object] = {
        "id": f"lineaer-{line.key}",
        "objektidentifikator": {"tekst": line.key},
        "objektbeskrivelse": {"tekst": line.label},
    }
    if line.acquired_on is not None:
        node["ervervsdato"] = {"dato": line.acquired_on}
    if line.disposed_on is not None:
        node["realisasjonsdato"] = {"dato": line.disposed_on}
    if line.opening:
        node["inngaaendeVerdi"] = _beloep(line.opening)
    if line.grants:
        node["offentligTilskudd"] = _beloep(line.grants)
    if line.disposals:
        node["vederlagVedRealisasjonOgUttak"] = _beloep(line.disposals)
    if line.to_gain_loss_account > 0:
        node["gevinstOverfoertTilGevinstOgTapskonto"] = _beloep(line.to_gain_loss_account)
    elif line.to_gain_loss_account < 0:
        node["tapOverfoertTilGevinstOgTapskonto"] = _beloep(-line.to_gain_loss_account)
    if line.cost:
        node["anskaffelseskost"] = _beloep(line.cost)
    if line.useful_life_years is not None:
        node["levetid"] = {"heltall": line.useful_life_years}
    if line.depreciation:
        node["aaretsAvskrivning"] = _beloep(line.depreciation)
    return node


def _ikke_avskrivbart_node(line: NonDepreciableAssetLine) -> Node:
    """Non-derived inputs of ``IkkeAvskrivbartAnleggsmiddel`` (XSD v6/v7)."""
    node: dict[str, object] = {
        "id": f"ikkeavskrivbar-{line.key}",
        "objektidentifikator": {"tekst": line.key},
        "objektbeskrivelse": {"tekst": line.label},
    }
    if line.acquired_on is not None:
        node["ervervsdato"] = {"dato": line.acquired_on}
    if line.disposed_on is not None:
        node["realisasjonsdato"] = {"dato": line.disposed_on}
    if line.opening:
        node["inngaaendeVerdi"] = _beloep(line.opening)
    if line.grants:
        node["offentligTilskudd"] = _beloep(line.grants)
    if line.disposals:
        node["vederlagVedRealisasjonOgUttak"] = _beloep(line.disposals)
    if line.to_gain_loss_account > 0:
        node["gevinstOverfoertTilGevinstOgTapskonto"] = _beloep(line.to_gain_loss_account)
    elif line.to_gain_loss_account < 0:
        node["tapOverfoertTilGevinstOgTapskonto"] = _beloep(-line.to_gain_loss_account)
    if line.additions:
        node["nyanskaffelse"] = _beloep(line.additions)
    return node


def _gain_loss_node(line: GainLossLine) -> Node:
    node: dict[str, object] = {
        "id": "gevinstOgTapskonto",
        "gevinstOgTapskontoIdentifikator": {"tekst": "gevinst- og tapskonto"},
        "satsForInntektsfoeringOgInntektsfradrag": {"prosent": line.rate_percent},
    }
    if line.opening:
        node["inngaaendeVerdi"] = _beloep(line.opening)
    if line.gains:
        node["sumGevinstVedRealisasjonOgUttak"] = _beloep(line.gains)
    if line.losses:
        node["sumTapVedRealisasjonOgUttak"] = _beloep(line.losses)
    return node
