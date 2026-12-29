"""What Myntos computes and preserves for an enkeltpersonforetak's personal skattemelding.

An enkeltpersonforetak (ENK) is not a taxpayer of its own: its næringsspesifikasjon
is filed together with the owner's own personal skattemelding, on the owner's
fødselsnummer. Every personal item Skatteetaten prefilled or the owner added
(salary, bank accounts, loans, property, deductions) is kept untouched. Derived
fields (``skatt:erAvledet``) and non-overridden derived business summaries under
``<naering>`` are stripped on a re-filing so Skatteetaten recomputes them cleanly
from the new næringsspesifikasjon.

Unlike an aksjeselskap, an ENK computes **beregnet personinntekt** (skatteloven
§ 12-10 ff.): taxable business profit adjusted for capital income/costs, interest
on business debt (``foretaksgjeld``), and the shielding deduction
(``skjermingsfradrag``, computed from the average opening/closing tax values of
fixed assets, inventory, receivables, supplier debt, and business loans). This
module computes the exact figures Skatteetaten's published Kotlin rules derive
(``FordeltBeregnetPersoninntektBeregningFra2023.kt`` and
``BalanseFormueOgGjeld2025.kt``) so the owner sees them before checking, while
the XML writer never sends any derived field.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from myntos.core.xml_safe import local_name as _local
from myntos.core.xml_safe import parse_xml_clark, serialize_xml_bytes
from myntos.domain.arsoppgjor.findings import Finding, merknad
from myntos.domain.verdipapirer.service import FormueEntry
from myntos.skattemelding import codes, schema, upersonlig, xmlwriter
from myntos.skattemelding.envelope import FetchedMelding, Innsendingstype
from myntos.skattemelding.naeringsspesifikasjon import (
    AccountFigures,
    EnkDocumentDetails,
    Naeringsspesifikasjon,
    Regnskapsplikt,
)

ZERO = Decimal("0.00")
_CENT = Decimal("0.01")
_TWO = Decimal("2")
_HUNDRED = Decimal("100")
_TWELVE = Decimal("12")

DEFAULT_NAERINGSTYPE = "annenNaering"
DEFAULT_MONTHS = 12
DEFAULT_OWNER_SHARE = Decimal("100")

# Saldogruppe -> skjermingsgrunnlagstype code in Skatteetaten's code list.
_SALDO_SKJERMING: dict[str, str] = {
    "a": "saldogruppeA",
    "b": "saldogruppeB",
    "c": "saldogruppeC",
    "c2": "saldogruppeC",
    "d": "saldogruppeD",
    "e": "saldogruppeE",
    "f": "saldogruppeF",
    "g": "saldogruppeG",
    "h": "saldogruppeH",
    "i": "saldogruppeI",
    "j": "saldogruppeJ",
}

# Fallback balance post -> skjermingsgrunnlagstype when the company has fixed
# assets on balance accounts without anleggsregister saldi.
_POST_SKJERMING: dict[str, str] = {
    "1280": "saldogruppeA",
    "1080": "saldogruppeB",
    "1238": "saldogruppeC",
    "1205": "saldogruppeD",
    "1221": "saldogruppeE",
    "1225": "saldogruppeF",
    "1117": "saldogruppeG",
    "1115": "saldogruppeH",
    "1105": "saldogruppeI",
    "1120": "saldogruppeJ",
}

_DEBT_TYPES = frozenset({"leverandoergjeld", "foretaksgjeld"})

# Child elements under <naering> in skattemeldingPersonlig whose values are
# derived from the næringsspesifikasjon. On a re-filing of a Fastsatt personal
# return, stripping derived leaves inside <naeringsinntektMv> would remove its
# required-but-derived <naeringstype>; removing non-overridden occurrences
# lets Skatteetaten regenerate them cleanly without breaking the personal XSD.
_DERIVED_NAERING_ITEMS = frozenset({"naeringsinntektMv", "samletGjeldOgFormuesobjekterINaering"})

_ENK_FORMUE_FINDING_CODES = frozenset(
    {
        "formue_eiendom_fra_register",
        "formue_eiendom_utelatt",
        "formue_aksjer_fra_register",
        "formue_aksjer_utelatt",
        "formue_annet_fra_register",
        "formue_enk_verdier_ikke_sendt",
        "formue_enk_overfores",
    }
)


@dataclass(frozen=True)
class EnkAnswers:
    """What the ENK owner states before checking and filing."""

    naeringstype: str = DEFAULT_NAERINGSTYPE
    kommunenummer: str | None = None
    naeringsbeskrivelse: str | None = None
    innsendingstype: Innsendingstype = Innsendingstype.IKKE_KOMPLETT
    antall_maaneder: int = DEFAULT_MONTHS
    andel_innehaver: Decimal = DEFAULT_OWNER_SHARE


@dataclass(frozen=True)
class SkjermingsgrunnlagLine:
    """One row of ``spesifikasjonAvSkjermingsgrunnlag`` for ENK personinntekt."""

    type: str
    name: str
    opening: Decimal
    closing: Decimal
    average: Decimal
    is_debt: bool


@dataclass(frozen=True)
class Personinntekt:
    """Beregnet personinntekt preview (skatteloven § 12-10 ff.)."""

    skjermingsgrunnlag: tuple[SkjermingsgrunnlagLine, ...]
    sum_foer_gjeld: Decimal
    sum_etter_gjeld: Decimal
    skjermingsrente: Decimal
    skjermingsfradrag: Decimal
    kapitalinntekt: Decimal
    kapitalkostnad: Decimal
    rentekostnad_foretaksgjeld: Decimal
    antall_maaneder: int
    andel_innehaver: Decimal
    beregnet_personinntekt: Decimal
    tilordnet_innehaver: Decimal
    skjermingsrente_foreloepig: bool = False


def _money(value: Decimal) -> Decimal:
    quantized = value.quantize(_CENT, rounding=ROUND_HALF_UP)
    return ZERO if quantized == 0 else quantized


def _kroner(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def suggest_naeringstype(*, industry_code: str | None, landbruk_enabled: bool) -> str:
    """Best guess for Skatteetaten's ``naeringstype`` from the farm add-on or NACE code."""
    if landbruk_enabled:
        return "jordbrukGartneriPelsdyrnaeringMv"
    prefix = (industry_code or "").strip()[:2]
    if prefix == "01":
        return "jordbrukGartneriPelsdyrnaeringMv"
    if prefix == "02":
        return "skogbruk"
    if prefix == "03":
        return "fiskeOgFangst"
    return DEFAULT_NAERINGSTYPE


def sends_municipality_formue(
    nsp: Naeringsspesifikasjon,
    *,
    andel_innehaver: Decimal = DEFAULT_OWNER_SHARE,
) -> bool:
    """Whether ``naeringsspesifikasjon`` emits explicit ``samletGjeldOgFormuesobjekter``.

    For a standard 100 %-owned ENK under ``ingenRegnskapsplikt``, Skatteetaten
    derives business wealth and debt directly from ``balanseregnskap`` and
    Myntos omits ``samletGjeldOgFormuesobjekter``. Only under
    ``fullRegnskapsplikt`` or when ownership is split (< 100 %) are explicit
    municipality totals sent in the XML.
    """
    return nsp.regnskapsplikt is Regnskapsplikt.FULL or andel_innehaver < DEFAULT_OWNER_SHARE


def formue(
    nsp: Naeringsspesifikasjon,
    *,
    valuations: Sequence[FormueEntry] = (),
    andel_innehaver: Decimal = DEFAULT_OWNER_SHARE,
) -> tuple[upersonlig.Formue, list[Finding]]:
    """Business wealth and debt Skatteetaten transfers from an ENK's balance sheet.

    Mirrors ``BalanseFormueOgGjeld2025.kt``: only posts marked ``overfoeresTilSME``
    in Skatteetaten's code list are summed into business wealth and debt. Bank
    deposits (1920), bank loans (2220), real estate, shares, and tax-exempt
    self-produced farm feed (1401) are intentionally excluded at book value.
    Registered tax formue valuations are included only when
    :func:`sends_municipality_formue` is true (so preview numbers and XML stay
    aligned).
    """
    posts = codes.posts(nsp.effective_schema_year)
    with_discount = without_discount = debt = ZERO
    left_out: dict[str, list[str]] = {"eiendom": [], "aksjer": []}
    for post in nsp.posts:
        if post.result_side:
            continue
        entry = posts.get((post.category, post.code))
        if entry is None:
            continue
        if post.category in ("kortsiktigGjeld", "langsiktigGjeld"):
            if entry.transfers_to_sme:
                if post.natural < 0:
                    # Debit balance on a liability post (e.g. 2740 MVA til gode)
                    # is a receivable owned by the business, not negative debt.
                    without_discount -= post.natural
                else:
                    debt += post.natural
            continue
        if not post.category.startswith("balanseverdi"):
            continue
        if post.code in upersonlig.REAL_ESTATE:
            left_out["eiendom"].append(f"{post.code} {post.name}")
            continue
        if post.code in upersonlig.SHARES:
            left_out["aksjer"].append(f"{post.code} {post.name}")
            continue
        if not entry.transfers_to_sme:
            continue
        if post.natural < 0:
            debt -= post.natural
        elif entry.gives_discount:
            with_discount += post.natural
        else:
            without_discount += post.natural

    emits_explicit_formue = sends_municipality_formue(nsp, andel_innehaver=andel_innehaver)
    eiendom_vals = [v for v in valuations if v.asset_kind == "eiendom"]
    verdipapir_vals = [v for v in valuations if v.asset_kind == "verdipapir"]
    annet_vals = [v for v in valuations if v.asset_kind == "annet"]

    findings: list[Finding] = []
    if emits_explicit_formue and eiendom_vals:
        eiendom_total = sum((v.formue_value for v in eiendom_vals), ZERO)
        with_discount += eiendom_total
        findings.append(
            merknad(
                "formue_eiendom_fra_register",
                f"Registrert skattemessig formuesverdi for fast eiendom ({_kroner(eiendom_total)}"
                " kr før verdsettingsrabatt) er tatt med i næringsformuen i stedet for"
                " bokført verdi.",
            )
        )
    elif left_out["eiendom"]:
        findings.append(
            merknad(
                "formue_eiendom_utelatt",
                "Fast eiendom overføres ikke fra næringsspesifikasjonen til formuen ("
                + ", ".join(left_out["eiendom"])
                + "). Formuesverdien fastsettes på skatteetaten.no under eiendom i din "
                "personlige skattemelding.",
            )
        )
    if emits_explicit_formue and verdipapir_vals:
        verdipapir_total = sum((v.formue_value for v in verdipapir_vals), ZERO)
        with_discount += verdipapir_total
        findings.append(
            merknad(
                "formue_aksjer_fra_register",
                f"Registrert skattemessig formuesverdi for aksjer og verdipapirer "
                f"({_kroner(verdipapir_total)} kr før verdsettingsrabatt) er tatt med i "
                "næringsformuen i stedet for bokført verdi.",
            )
        )
    elif left_out["aksjer"]:
        findings.append(
            merknad(
                "formue_aksjer_utelatt",
                "Aksjer og fondsandeler overføres ikke fra næringsspesifikasjonen ("
                + ", ".join(left_out["aksjer"])
                + "). Kontroller at de står riktig i din personlige skattemelding på "
                "skatteetaten.no.",
            )
        )
    if emits_explicit_formue and annet_vals:
        annet_total = sum((v.formue_value for v in annet_vals), ZERO)
        without_discount += annet_total
        findings.append(
            merknad(
                "formue_annet_fra_register",
                f"Registrert skattemessig formuesverdi for andre eiendeler ({_kroner(annet_total)}"
                " kr) er tatt med i næringsformuen uten verdsettingsrabatt.",
            )
        )
    if not emits_explicit_formue and (eiendom_vals or verdipapir_vals or annet_vals):
        findings.append(
            merknad(
                "formue_enk_verdier_ikke_sendt",
                "Registrerte skattemessige formuesverdier under Verdipapirer og formue sendes "
                "ikke i næringsspesifikasjonen for enkeltpersonforetak uten full regnskapsplikt "
                "med 100 % eierandel. Kontroller at formuesverdiene står riktig i din personlige "
                "skattemelding på skatteetaten.no.",
            )
        )
    findings.append(
        merknad(
            "formue_enk_overfores",
            "Skatteetaten overfører næringsformue og næringsgjeld fra balansen (driftsmidler, "
            "varelager, kundefordringer, leverandørgjeld og skyldig mva) til din personlige "
            "skattemelding. Bankinnskudd (1920) og banklån (2220) er allerede forhåndsutfylt fra "
            "banken i din personlige skattemelding og overføres derfor ikke herfra.",
        )
    )
    return upersonlig.Formue(
        _kroner(with_discount),
        _kroner(without_discount),
        _kroner(debt),
        _valuations=tuple(valuations),
        _andel_innehaver=andel_innehaver,
    ), findings


def reconcile_formue_findings(
    existing_findings: Sequence[Finding],
    nsp: Naeringsspesifikasjon,
    *,
    valuations: Sequence[FormueEntry],
    andel_innehaver: Decimal,
) -> tuple[Finding, ...]:
    """Replace ENK ``formue_*`` findings so persisted findings match ``andel_innehaver``."""
    _, fresh_formue_findings = formue(nsp, valuations=valuations, andel_innehaver=andel_innehaver)
    kept = [f for f in existing_findings if f.code not in _ENK_FORMUE_FINDING_CODES]
    return (*kept, *fresh_formue_findings)


def compute_personinntekt(
    nsp: Naeringsspesifikasjon,
    *,
    accounts: Sequence[AccountFigures],
    answers: EnkAnswers | None = None,
) -> tuple[Personinntekt, list[Finding]]:
    """Compute ENK personinntekt and skjermingsgrunnlag per Skatteetaten's Kotlin rules."""
    chosen = answers or EnkAnswers()
    schema_year = nsp.effective_schema_year
    labels = codes.by_code(schema_year, codes.SKJERMINGSGRUNNLAG)

    opening_by_type: dict[str, Decimal] = defaultdict(lambda: ZERO)
    closing_by_type: dict[str, Decimal] = defaultdict(lambda: ZERO)

    # 1. Fixed assets: from anleggsregister saldi, linear & non-depreciable assets when present,
    # else from balance accounts.
    if nsp.saldi or nsp.linear_assets or nsp.non_depreciable_assets:
        for saldo in nsp.saldi:
            stype = _SALDO_SKJERMING.get(saldo.saldogruppe)
            if stype is None:
                continue
            opening_by_type[stype] += max(ZERO, saldo.opening)
            closing_by_type[stype] += max(ZERO, saldo.closing)
        for linear in nsp.linear_assets:
            opening_by_type["lineaertavskrevetAnleggsmiddel"] += max(ZERO, linear.opening)
            closing_by_type["lineaertavskrevetAnleggsmiddel"] += max(ZERO, linear.closing)
        for non_dep in nsp.non_depreciable_assets:
            opening_by_type["ikkeAvskrivbartAnleggsmiddel"] += max(ZERO, non_dep.opening)
            closing_by_type["ikkeAvskrivbartAnleggsmiddel"] += max(ZERO, non_dep.closing)
    else:
        for account in accounts:
            if (
                account.category == "balanseverdiForAnleggsmiddel"
                and account.code in _POST_SKJERMING
            ):
                stype = _POST_SKJERMING[account.code]
                opening_by_type[stype] += account.opening
                closing_by_type[stype] += account.closing

    # 2. Inventory (1400, 1401), customer receivables (1500), supplier debt (2400),
    # and long-term business debt (foretaksgjeld, e.g. 2220).
    for account in accounts:
        if account.category == "balanseverdiForOmloepsmiddel":
            if account.code in ("1400", "1401"):
                opening_by_type["varelager"] += account.opening
                closing_by_type["varelager"] += account.closing
            elif account.code == "1500":
                opening_by_type["kundefordring"] += account.opening
                closing_by_type["kundefordring"] += account.closing
        elif account.category == "kortsiktigGjeld" and account.code == "2400":
            # Debt is a credit balance, stored negative in AccountFigures.
            opening_by_type["leverandoergjeld"] += -account.opening
            closing_by_type["leverandoergjeld"] += -account.closing
        elif account.category == "langsiktigGjeld":
            opening_by_type["foretaksgjeld"] += -account.opening
            closing_by_type["foretaksgjeld"] += -account.closing

    # Build ordered skjermingsgrunnlag lines, clamping negative debt/asset totals to zero
    # (N_SKJERMINGSGRUNNLAG_GJELD_NEGATIVT warns against negative debt values).
    ordered_types = list(
        dict.fromkeys(
            [
                *_SALDO_SKJERMING.values(),
                "lineaertavskrevetAnleggsmiddel",
                "ikkeAvskrivbartAnleggsmiddel",
                "varelager",
                "kundefordring",
                "leverandoergjeld",
                "foretaksgjeld",
            ]
        )
    )
    lines: list[SkjermingsgrunnlagLine] = []
    for stype in ordered_types:
        opening = _money(max(ZERO, opening_by_type.get(stype, ZERO)))
        closing = _money(max(ZERO, closing_by_type.get(stype, ZERO)))
        if opening == 0 and closing == 0:
            continue
        entry = labels.get(stype)
        lines.append(
            SkjermingsgrunnlagLine(
                type=stype,
                name=entry.name if entry is not None else stype,
                opening=opening,
                closing=closing,
                average=_money((opening + closing) / _TWO),
                is_debt=stype in _DEBT_TYPES,
            )
        )

    asset_avg = sum((line.average for line in lines if not line.is_debt), ZERO)
    supplier_avg = sum((line.average for line in lines if line.type == "leverandoergjeld"), ZERO)
    business_debt_avg = sum((line.average for line in lines if line.type == "foretaksgjeld"), ZERO)

    sum_foer_gjeld = _money(max(ZERO, asset_avg - supplier_avg))
    sum_etter_gjeld = _money(max(ZERO, sum_foer_gjeld - business_debt_avg))
    rate, rate_provisional = codes.skjermingsrente_info(schema_year)
    faktor = Decimal(chosen.antall_maaneder) / _TWELVE
    skjermingsfradrag = _money(sum_etter_gjeld * faktor * rate / _HUNDRED)

    # Capital income and costs (skatteloven § 12-11):
    # - finansinntekt is subtracted (not personal effort income)
    # - finanskostnad is added back in full
    # - interest cost (8150) on foretaksgjeld is then subtracted when the business holds
    #   foretaksgjeld on the balance sheet.
    kapitalinntekt = _money(
        max(ZERO, sum((p.natural for p in nsp.posts if p.category == "finansinntekt"), ZERO))
    )
    kapitalkostnad = _money(
        max(ZERO, sum((p.natural for p in nsp.posts if p.category == "finanskostnad"), ZERO))
    )
    interest_8150 = _money(
        max(
            ZERO,
            sum(
                (
                    p.natural
                    for p in nsp.posts
                    if p.category == "finanskostnad" and p.code == "8150"
                ),
                ZERO,
            ),
        )
    )
    has_foretaksgjeld = any(line.type == "foretaksgjeld" for line in lines)
    rentekostnad_foretaksgjeld = interest_8150 if has_foretaksgjeld else ZERO

    findings: list[Finding] = []
    if rate_provisional:
        findings.append(
            merknad(
                "skjermingsrente_foreloepig",
                f"Skjermingsrenten for {nsp.year} ({rate} %) er merket som foreløpig i "
                "Skatteetatens kodeliste og kan bli endret når endelig sats fastsettes i januar "
                f"{nsp.year + 1}. Kontroller satsen før endelig innsending av skattemeldingen.",
            )
        )
    if interest_8150 > 0 and not has_foretaksgjeld:
        findings.append(
            merknad(
                "rentekostnad_uten_foretaksgjeld",
                f"Regnskapet har {interest_8150} kr på post 8150 Rentekostnad, men ingen "
                "langsiktig foretaksgjeld i balansen. Rentekostnaden er derfor ikke trukket fra "
                "i beregnet personinntekt. Gjelder den et næringslån, kan du legge den inn som "
                "rentekostnad på foretaksgjeld på skatteetaten.no.",
            )
        )

    beregnet = _money(
        nsp.taxable_result
        - rentekostnad_foretaksgjeld
        - kapitalinntekt
        + kapitalkostnad
        - skjermingsfradrag
    )
    tilordnet = _money(beregnet * chosen.andel_innehaver / _HUNDRED)

    return (
        Personinntekt(
            skjermingsgrunnlag=tuple(lines),
            sum_foer_gjeld=sum_foer_gjeld,
            sum_etter_gjeld=sum_etter_gjeld,
            skjermingsrente=rate,
            skjermingsfradrag=skjermingsfradrag,
            kapitalinntekt=kapitalinntekt,
            kapitalkostnad=kapitalkostnad,
            rentekostnad_foretaksgjeld=rentekostnad_foretaksgjeld,
            antall_maaneder=chosen.antall_maaneder,
            andel_innehaver=chosen.andel_innehaver,
            beregnet_personinntekt=beregnet,
            tilordnet_innehaver=tilordnet,
            skjermingsrente_foreloepig=rate_provisional,
        ),
        findings,
    )


def document_details(
    nsp: Naeringsspesifikasjon,
    *,
    answers: EnkAnswers,
    personinntekt: Personinntekt,
    formue_values: upersonlig.Formue,
    valuations: Sequence[FormueEntry] | None = None,
) -> EnkDocumentDetails:
    """Build the ENK-specific XML inputs passed to ``naeringsspesifikasjon.document``.

    When ``answers.andel_innehaver`` differs from the share used to compute
    ``formue_values`` (for example, ``service.prepare()`` previewed 100 % while
    validation/submission chose 50 %), recomputes :func:`formue` for
    ``answers.andel_innehaver`` so municipality XML values never disagree with
    registered ``FormueValuation`` entries.
    """
    if valuations is not None or (
        formue_values._andel_innehaver is not None
        and formue_values._andel_innehaver != answers.andel_innehaver
    ):
        effective_valuations = (
            tuple(valuations) if valuations is not None else formue_values._valuations
        )
        formue_values, _ = formue(
            nsp,
            valuations=effective_valuations,
            andel_innehaver=answers.andel_innehaver,
        )
    include_municipality_formue = sends_municipality_formue(
        nsp, andel_innehaver=answers.andel_innehaver
    )
    share = answers.andel_innehaver / _HUNDRED
    return EnkDocumentDetails(
        naeringstype=answers.naeringstype,
        kommunenummer=answers.kommunenummer,
        naeringsbeskrivelse=answers.naeringsbeskrivelse,
        andel_innehaver=answers.andel_innehaver,
        antall_maaneder=answers.antall_maaneder,
        skjermingsgrunnlag=tuple(
            (line.type, line.opening, line.closing) for line in personinntekt.skjermingsgrunnlag
        ),
        # Send skjermingsrente whenever skjermingsgrunnlag after debt is positive
        # (avoids Skatteetaten's N_SKJERMINGSRENTE_MANGLER merknad).
        skjermingsrente=(
            personinntekt.skjermingsrente if personinntekt.sum_etter_gjeld > 0 else None
        ),
        rentekostnad_foretaksgjeld=personinntekt.rentekostnad_foretaksgjeld,
        kapitalinntekt=personinntekt.kapitalinntekt,
        kapitalkostnad=personinntekt.kapitalkostnad,
        formue_with_discount=(
            _money(Decimal(formue_values.with_discount) * share)
            if include_municipality_formue
            else None
        ),
        formue_without_discount=(
            _money(Decimal(formue_values.without_discount) * share)
            if include_municipality_formue
            else None
        ),
        formue_debt=(
            _money(Decimal(formue_values.debt) * share) if include_municipality_formue else None
        ),
    )


def _strip_derived_naering(content: bytes) -> bytes:
    """Remove non-overridden business summary nodes regenerated from the næringsspesifikasjon.

    A previously filed (Fastsatt) personal skattemelding carries ``naeringsinntektMv``
    and ``samletGjeldOgFormuesobjekterINaering`` under ``<naering>``. Inside
    ``naeringsinntektMv``, ``naeringstype`` is required (minOccurs=1) AND derived
    (``skatt:erAvledet="true"``), so stripping derived leaves alone would leave an
    invalid stub. Removing the whole non-overridden item lets Skatteetaten regenerate
    it cleanly from the new næringsspesifikasjon while preserving every other personal
    section (salary, banks, loans, deductions, property, and oppgavegiver).
    """
    root = parse_xml_clark(content)
    for child in list(root):
        if _local(child.tag) != "naering":
            continue
        for item in list(child):
            if _local(item.tag) in _DERIVED_NAERING_ITEMS and not xmlwriter.has_override_descendant(
                item
            ):
                child.remove(item)
        if len(child) == 0:
            root.remove(child)
    ns = root.tag[1:].split("}", 1)[0] if root.tag.startswith("{") else ""
    return serialize_xml_bytes(root, default_namespace=ns or None)


@dataclass(frozen=True)
class JordbruksfradragXmlInput:
    """Non-derived inputs for ``<naering><jordbruksfradrag>`` in ``skattemeldingPersonlig``."""

    vilkaar_oppfylt: bool
    kommunenummer: str | None = None


def complete(
    melding: FetchedMelding,
    nsp: Naeringsspesifikasjon,
    *,
    jordbruksfradrag: JordbruksfradragXmlInput | None = None,
) -> tuple[bytes, list[Finding]]:
    """Return the owner's personal skattemelding with all personal posts preserved.

    Strips Skatteetaten-derived fields (so re-filing a Fastsatt return does not
    fail with ``avvikSkattemelding``) while leaving every personal post untouched.
    When an ENK farm has configured ``jordbruksfradrag`` (skatteloven § 8-1),
    writes the non-derived ``<naering><jordbruksfradrag>`` marker if not already
    present in the fetched return; Skatteetaten derives the kroner amount itself.
    """
    personal_schema = schema.skattemelding_personlig(nsp.effective_schema_year)
    cleaned = _strip_derived_naering(melding.content)
    additions: dict[str, object] = {}
    jf_node: dict[str, object] | None = None
    if jordbruksfradrag is not None and jordbruksfradrag.vilkaar_oppfylt:
        jf_node = {"vilkaarForJordbruksfradragErOppfylt": {"boolsk": True}}
        if jordbruksfradrag.kommunenummer:
            jf_node["kommunenummer"] = {"kommunenummer": jordbruksfradrag.kommunenummer}
        additions["naering"] = {"jordbruksfradrag": jf_node}
    content, added = xmlwriter.merge(personal_schema, cleaned, additions)
    if jf_node is not None and "naering" not in added:
        content, _ = xmlwriter.merge_nested(
            personal_schema, content, ("naering",), "jordbruksfradrag", jf_node
        )
    return content, []
