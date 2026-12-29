"""Small-company note resolution and default regnskapsprinsipper text."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from myntos.aarsregnskap.compute.schema import MAX_NOTE_DECIMAL_DIGITS
from myntos.aarsregnskap.compute.types import (
    DraftInput,
    FixedAssetNoteSummary,
    ResolvedNotes,
    ShareholderSummary,
    _parse_decimal,
    _parse_int,
    _parse_optional_decimal,
    round_kr,
)
from myntos.core.xml_safe import strip_illegal_xml_chars

# Vendored Brønnøysundregistrene RR-0002-U XSD string limits:
# ``NoteLangFritekst`` -> maxLength="9999"; loan terms -> maxLength="3000".
MAX_NOTE_LONG_TEXT_LENGTH = 9999
MAX_NOTE_LOAN_TERMS_LENGTH = 3000


def exceeds_note_decimal_bounds(value: Decimal) -> bool:
    """Whether ``value`` violates Jan 2027 ``NoteDesimalverdiTolvTegn`` (9 digits, 2 frac)."""
    if not value.is_finite():
        return True
    if abs(value) >= Decimal(10) ** MAX_NOTE_DECIMAL_DIGITS:
        return True
    try:
        quantized = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return True
    text = format(quantized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    digits_only = text.lstrip("-").replace(".", "")
    return len(digits_only) > MAX_NOTE_DECIMAL_DIGITS


def build_combined_extra_note_text(year: int, notes: ResolvedNotes) -> str:
    """Build the combined Note 5-8 text written to ``noteYtterligereOpplysninger``."""
    extra_sections: list[str] = []
    if notes.skatt_tekst:
        extra_sections.append(f"Note 5 - Skatt:\n{notes.skatt_tekst}")
    ek_summary = (
        f"Note 6 - Egenkapital:\n"
        f"Egenkapital per 01.01.{year}: kr {notes.egenkapital_ib:,}\n"
        f"Årsresultat: kr {notes.egenkapital_aarsresultat:,}\n"
        f"Avsatt utbytte: kr {notes.egenkapital_utbytte:,}\n"
        f"Andre egenkapitalendringer: kr {notes.egenkapital_andre_endringer:,}\n"
        f"Egenkapital per 31.12.{year}: kr {notes.egenkapital_ub:,}"
    ).replace(",", " ")
    extra_sections.append(ek_summary)
    for idx, item in enumerate(notes.egendefinerte_noter, start=8):
        title = item.get("tittel") or f"Tilleggsnote {idx}"
        body = item.get("tekst") or ""
        extra_sections.append(f"Note {idx} - {title}:\n{body}")
    if notes.ytterligere_opplysninger:
        extra_sections.append(notes.ytterligere_opplysninger)
    return "\n\n".join(extra_sections).strip()


def default_accounting_principles_text(year: int, *, small_company: bool = True) -> str:
    """Standard Norwegian bokmål regnskapsprinsipper boilerplate (regnskapsloven § 7-35)."""
    rules_line = (
        "Årsregnskapet er satt opp i samsvar med regnskapsloven og god regnskapsskikk for "
        "små foretak."
        if small_company
        else "Årsregnskapet er satt opp i samsvar med regnskapsloven og god regnskapsskikk."
    )
    return (
        f"{rules_line}\n\n"
        "Driftsinntekter: Inntektsføring ved salg av varer og tjenester skjer på "
        "leveringstidspunktet.\n"
        "Skatt: Skattekostnaden i resultatregnskapet omfatter både periodens betalbare skatt "
        "og endring i utsatt skatt. Utsatt skatt beregnes med 22 % på grunnlag av midlertidige "
        "forskjeller mellom regnskapsmessige og skattemessige verdier.\n"
        "Klassifisering og vurdering av balanseposter: Eiendeler bestemt til varig eie eller "
        "bruk klassifiseres som anleggsmidler. Omløpsmidler og kortsiktig gjeld omfatter "
        "poster som forfaller til betaling innen ett år etter balansedagen. Omløpsmidler "
        "vurderes til laveste av anskaffelseskost og virkelig verdi.\n"
        "Varige driftsmidler: Varige driftsmidler balanseføres og avskrives lineært eller etter "
        "saldo over driftsmidlets forventede økonomiske levetid.\n"
        "Fordringer: Kundefordringer og andre fordringer oppføres til pålydende etter fradrag "
        "for avsetning til forventet tap.\n"
        f"Årsregnskapet for {year} er avlagt under forutsetning om fortsatt drift."
    )


def _clean_note_text(raw: object) -> str:
    """Strip illegal XML control chars before trimming whitespace."""
    return strip_illegal_xml_chars(str(raw or "")).strip()


def _format_par_value(value: Decimal) -> str:
    """Format share par value with 2 decimals normally, keeping sub-øre precision."""
    q2 = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if value == q2:
        return format(q2, "f").replace(".", ",")
    q6 = value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    if q6 == Decimal("0") and value != Decimal("0"):
        return format(value.normalize(), "f").replace(".", ",")
    text = format(q6, "f").rstrip("0")
    if "." in text and len(text.split(".", 1)[1]) < 2:
        text = format(q2, "f")
    return text.replace(".", ",")


def _parse_bool(raw: object, default: bool = False) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in {"true", "1", "ja", "yes"}:
            return True
        if low in {"false", "0", "nei", "no", ""}:
            return False
    return bool(raw)


def _build_notes(
    *,
    year: int,
    draft: DraftInput,
    current: dict[str, int],
    prior: dict[str, int | None],
    has_prior: bool,
    payroll_curr: dict[str, Decimal],
    payroll_prior: dict[str, Decimal] | None,
    extras_curr: dict[str, Decimal],
    shareholders: list[ShareholderSummary],
    share_count: int | None,
    par_value: Decimal | None,
    fixed_assets: FixedAssetNoteSummary,
) -> ResolvedNotes:
    raw = draft.notes or {}

    regnskapsprinsipper = _clean_note_text(raw.get("regnskapsprinsipper"))
    if not regnskapsprinsipper:
        regnskapsprinsipper = default_accounting_principles_text(
            year, small_company=draft.small_company
        )

    usikkerhet_drift = _parse_bool(raw.get("usikkerhet_fortsatt_drift"), False)
    usikkerhet_tekst = _clean_note_text(raw.get("usikkerhet_fortsatt_drift_tekst"))

    antall_aarsverk = _parse_decimal(raw.get("antall_aarsverk"), Decimal("0"))
    har_otp = _parse_bool(raw.get("har_otp_plikt"), False)
    otp_tekst = _clean_note_text(raw.get("otp_tekst"))
    if not otp_tekst:
        if har_otp:
            otp_tekst = (
                "Selskapet er pliktig til å ha tjenestepensjonsordning etter lov om obligatorisk "
                "tjenestepensjon. Selskapets pensjonsordning tilfredsstiller kravene i denne loven."
            )
        else:
            otp_tekst = (
                "Selskapet er ikke pliktig til å ha tjenestepensjonsordning etter lov om "
                "obligatorisk tjenestepensjon."
            )

    lonn_aarets = round_kr(payroll_curr["lonn"])
    aga_aarets = round_kr(payroll_curr["aga"])
    pensjon_aarets = round_kr(payroll_curr["pensjon"])
    andre_aarets = round_kr(payroll_curr["andre"])
    sum_lonn_aarets = lonn_aarets + aga_aarets + pensjon_aarets + andre_aarets
    # Align payroll note total with rounded P&L lonnskostnad if rounding differed by 1 kr.
    if (
        current["lonnskostnad"] != sum_lonn_aarets
        and abs(current["lonnskostnad"] - sum_lonn_aarets) <= 2
    ):
        andre_aarets += current["lonnskostnad"] - sum_lonn_aarets
        sum_lonn_aarets = current["lonnskostnad"]

    lonn_fjor: int | None = None
    aga_fjor: int | None = None
    pensjon_fjor: int | None = None
    andre_fjor: int | None = None
    sum_lonn_fjor: int | None = None
    if payroll_prior is not None:
        lonn_fjor = round_kr(payroll_prior["lonn"])
        aga_fjor = round_kr(payroll_prior["aga"])
        pensjon_fjor = round_kr(payroll_prior["pensjon"])
        andre_fjor = round_kr(payroll_prior["andre"])
        sum_lonn_fjor = lonn_fjor + aga_fjor + pensjon_fjor + andre_fjor
        prior_lonn_total = prior.get("lonnskostnad")
        if (
            prior_lonn_total is not None
            and prior_lonn_total != sum_lonn_fjor
            and abs(prior_lonn_total - sum_lonn_fjor) <= 2
        ):
            andre_fjor += prior_lonn_total - sum_lonn_fjor
            sum_lonn_fjor = prior_lonn_total
    elif has_prior and prior.get("lonnskostnad") is not None:
        sum_lonn_fjor = prior["lonnskostnad"]

    lonn_fritekst = _clean_note_text(raw.get("lonnskostnad_fritekst"))
    if not lonn_fritekst:
        lonn_fritekst = otp_tekst

    # Note 3: Aksjekapital og aksjonærer.
    aksjekapital_tekst = _clean_note_text(raw.get("aksjekapital_tekst"))
    if not aksjekapital_tekst:
        if share_count is not None and shareholders:
            distinct_classes = list(dict.fromkeys(sh.share_class for sh in shareholders))
            cap_str = f"{current['selskapskapital']:,}".replace(",", " ")
            shares_str = f"{share_count:,}".replace(",", " ")
            if len(distinct_classes) > 1:
                class_list = ", ".join(distinct_classes)
                if par_value is not None:
                    par_str = _format_par_value(par_value)
                    header = (
                        f"Aksjekapitalen utgjør kr {cap_str} fordelt på {shares_str} aksjer "
                        f"pålydende kr {par_str} i {len(distinct_classes)} aksjeklasser "
                        f"({class_list})."
                    )
                else:
                    header = (
                        f"Aksjekapitalen utgjør kr {cap_str} fordelt på {shares_str} aksjer "
                        f"i {len(distinct_classes)} aksjeklasser ({class_list})."
                    )
                lines = [header]
                for sh in shareholders[:20]:
                    q_pct = sh.ownership_percent.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    pct = f"{q_pct}".replace(".", ",")
                    lines.append(f"- {sh.name} ({sh.share_class}): {sh.shares} aksjer ({pct} %)")
                aksjekapital_tekst = "\n".join(lines)
            elif par_value is not None:
                par_str = _format_par_value(par_value)
                lines = [
                    f"Aksjekapitalen utgjør kr {cap_str} fordelt på {shares_str} "
                    f"aksjer pålydende kr {par_str}. Alle aksjer har like rettigheter."
                ]
                for sh in shareholders[:20]:
                    q_pct = sh.ownership_percent.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    pct = f"{q_pct}".replace(".", ",")
                    lines.append(f"- {sh.name}: {sh.shares} aksjer ({pct} %)")
                aksjekapital_tekst = "\n".join(lines)
            elif current["selskapskapital"] > 0:
                aksjekapital_tekst = f"Selskapets aksjekapital per 31.12.{year} er kr {cap_str}."
        elif current["selskapskapital"] > 0:
            cap_str = f"{current['selskapskapital']:,}".replace(",", " ")
            aksjekapital_tekst = f"Selskapets aksjekapital per 31.12.{year} er kr {cap_str}."

    egne_aksjer_antall = _parse_int(raw.get("egne_aksjer_antall"), 0)

    # Note 4: Varige driftsmidler og immaterielle eiendeler.
    anlegg_fritekst = _clean_note_text(raw.get("anleggsmidler_fritekst"))
    if not anlegg_fritekst and (
        fixed_assets.tangible_carrying_value > 0 or current["sum_varige_driftsmidler"] > 0
    ):
        anlegg_fritekst = (
            "Varige driftsmidler avskrives planmessig over forventet økonomisk levetid."
        )

    # Bundne bankinnskudd (skattetrekkskonto 1950 + optional user override).
    auto_bundne = max(0, round_kr(extras_curr["bundne_bankinnskudd"]))
    bundne = _parse_int(raw.get("bundne_bankinnskudd"), auto_bundne)
    gjeld_over_fem = _parse_int(raw.get("gjeld_over_fem_aar"), 0)
    pant_gjeld = _parse_int(raw.get("pantstillelser_gjeld"), 0)
    pantsatte_verdi = _parse_int(raw.get("pantsatte_eiendeler_verdi"), 0)
    garantier = _parse_int(raw.get("garantiforpliktelser"), 0)
    gjeld_fritekst = _clean_note_text(raw.get("gjeld_fritekst"))
    if not gjeld_fritekst and bundne > 0:
        bundne_str = f"{bundne:,}".replace(",", " ")
        gjeld_fritekst = f"Bundne skattetrekksmidler utgjør kr {bundne_str} per 31.12.{year}."

    laan_styret = _parse_int(raw.get("laan_til_styret"), 0)
    laan_dl = _parse_int(raw.get("laan_til_daglig_leder"), 0)
    sikk_styret = _parse_int(raw.get("sikkerhet_styret"), 0)
    sikk_dl = _parse_int(raw.get("sikkerhet_daglig_leder"), 0)
    rente_styret = _parse_optional_decimal(raw.get("laan_rentesats_styret"))
    rente_dl = _parse_optional_decimal(raw.get("laan_rentesats_daglig_leder"))
    vilkaar_styret = _clean_note_text(raw.get("laan_vilkaar_styret"))
    vilkaar_dl = _clean_note_text(raw.get("laan_vilkaar_daglig_leder"))
    laan_fritekst = _clean_note_text(raw.get("laan_fritekst"))

    # Egenkapital note (IB + årsresultat - utbytte + andre endringer = UB).
    # Use only booked disp_utbytte here; falling back to unbooked draft.dividend_proposed
    # would fabricate a matching phantom +dividend in egenkapital_andre_endringer.
    ek_ub = current["sum_egenkapital"]
    prior_ek = prior.get("sum_egenkapital") if has_prior else None
    ek_ib = prior_ek if prior_ek is not None else 0
    ek_res = current["aarsresultat"]
    ek_utbytte = current["disp_utbytte"]
    ek_andre = ek_ub - (ek_ib + ek_res - ek_utbytte)

    skatt_tekst = _clean_note_text(raw.get("skatt_tekst"))
    if not skatt_tekst:
        skatt_str = f"{current['skattekostnad']:,}".replace(",", " ")
        bet_str = f"{current['betalbar_skatt']:,}".replace(",", " ")
        skatt_tekst = (
            f"Årets skattekostnad utgjør kr {skatt_str}. Betalbar skatt i balansen per "
            f"31.12.{year} er kr {bet_str}."
        )

    custom_raw = raw.get("egendefinerte_noter")
    custom_notes: list[dict[str, str]] = []
    if isinstance(custom_raw, list):
        for entry in custom_raw:
            if isinstance(entry, dict):
                title = _clean_note_text(entry.get("tittel"))
                text = _clean_note_text(entry.get("tekst"))
                if title or text:
                    custom_notes.append({"tittel": title[:120], "tekst": text[:4000]})

    ytterligere = _clean_note_text(raw.get("ytterligere_opplysninger"))

    return ResolvedNotes(
        regnskapsprinsipper=regnskapsprinsipper,
        usikkerhet_fortsatt_drift=usikkerhet_drift,
        usikkerhet_fortsatt_drift_tekst=usikkerhet_tekst,
        antall_aarsverk=antall_aarsverk,
        har_otp_plikt=har_otp,
        otp_tekst=otp_tekst,
        lonn_aarets=lonn_aarets,
        lonn_fjoraarets=lonn_fjor,
        arbeidsgiveravgift_aarets=aga_aarets,
        arbeidsgiveravgift_fjoraarets=aga_fjor,
        pensjon_aarets=pensjon_aarets,
        pensjon_fjoraarets=pensjon_fjor,
        andre_ytelser_aarets=andre_aarets,
        andre_ytelser_fjoraarets=andre_fjor,
        sum_lonnskostnad_aarets=sum_lonn_aarets,
        sum_lonnskostnad_fjoraarets=sum_lonn_fjor,
        lonnskostnad_fritekst=lonn_fritekst,
        aksjekapital_tekst=aksjekapital_tekst,
        antall_aksjer=share_count,
        paalydende=par_value,
        aksjonaerer=tuple(shareholders),
        egne_aksjer_antall=egne_aksjer_antall,
        anleggsmidler=fixed_assets,
        anleggsmidler_fritekst=anlegg_fritekst,
        bundne_bankinnskudd=bundne,
        gjeld_over_fem_aar=gjeld_over_fem,
        pantstillelser_gjeld=pant_gjeld,
        pantsatte_eiendeler_verdi=pantsatte_verdi,
        garantiforpliktelser=garantier,
        gjeld_fritekst=gjeld_fritekst,
        laan_til_styret=laan_styret,
        laan_til_daglig_leder=laan_dl,
        sikkerhet_styret=sikk_styret,
        sikkerhet_daglig_leder=sikk_dl,
        laan_rentesats_styret=rente_styret,
        laan_rentesats_daglig_leder=rente_dl,
        laan_vilkaar_styret=vilkaar_styret,
        laan_vilkaar_daglig_leder=vilkaar_dl,
        laan_fritekst=laan_fritekst,
        egenkapital_ib=ek_ib,
        egenkapital_aarsresultat=ek_res,
        egenkapital_utbytte=ek_utbytte,
        egenkapital_andre_endringer=ek_andre,
        egenkapital_ub=ek_ub,
        skatt_tekst=skatt_tekst,
        ytterligere_opplysninger=ytterligere,
        egendefinerte_noter=tuple(custom_notes),
    )
