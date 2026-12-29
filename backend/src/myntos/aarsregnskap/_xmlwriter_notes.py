"""Structured RR-0002-U note XML serialization (Notes 1-8, regnskapsloven § 7-35 ff.).

Extracted from :mod:`myntos.aarsregnskap.xmlwriter` so both statement rendering
and note rendering stay focused and well under the file-size soft cap. Every
``NoteLangFritekst`` element is capped at Brønnøysundregistrene's vendored XSD
``maxLength="9999"`` (and loan terms at ``maxLength="3000"``); exceeding texts
are also blocked upfront in :mod:`myntos.aarsregnskap.compute.findings`.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from decimal import ROUND_HALF_UP, Decimal

from myntos.aarsregnskap.compute import ComputedAarsregnskap
from myntos.aarsregnskap.compute.notes import (
    MAX_NOTE_LOAN_TERMS_LENGTH,
    MAX_NOTE_LONG_TEXT_LENGTH,
    build_combined_extra_note_text,
)
from myntos.core.xml_safe import strip_illegal_xml_chars

UNDER_NS = "http://schema.brreg.no/regnsys/aarsregnskap_vanlig/underskjema"


def _bool_str(flag: bool) -> str:
    return "true" if flag else "false"


def _fmt_decimal_2(value: Decimal) -> str:
    """Format a decimal value matching both live string and Jan 2027 xs:decimal(9,2)."""
    quantized = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if quantized == Decimal("0"):
        return "0"
    text = format(quantized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _clean_text(raw: str | None) -> str:
    """Strip illegal XML control chars and surrounding whitespace before truthiness checks."""
    return strip_illegal_xml_chars(raw or "").strip()


def _el(
    parent: ET.Element,
    ns: str,
    tag: str,
    text: str | None = None,
    *,
    orid: int | None = None,
) -> ET.Element:
    attrs = {"orid": str(orid)} if orid is not None else {}
    node = ET.SubElement(parent, f"{{{ns}}}{tag}", attrs)
    if text is not None:
        node.text = strip_illegal_xml_chars(text)
    return node


def append_notes(innhold: ET.Element, computed: ComputedAarsregnskap) -> None:
    """Append ``<noter>`` (Notes 1-8) onto ``Skjemainnhold-RR0002U``."""
    notes = computed.notes
    noter = _el(innhold, UNDER_NS, "noter")

    # Note 1: Regnskapsprinsipper og fortsatt drift
    n_prins = _el(noter, UNDER_NS, "noteRegnskapsPrinsipp")
    _el(n_prins, UNDER_NS, "noteNummerRegnskapsPrinsipp", "1", orid=39009)
    regnskapsprinsipper_clean = _clean_text(notes.regnskapsprinsipper)
    _el(
        n_prins,
        UNDER_NS,
        "regnskapsPrinsippFritekst",
        regnskapsprinsipper_clean[:MAX_NOTE_LONG_TEXT_LENGTH],
        orid=37442,
    )
    if notes.usikkerhet_fortsatt_drift:
        _el(n_prins, UNDER_NS, "noteNummerUsikkerhetFortsattDrift", "1", orid=39010)
    _el(
        n_prins,
        UNDER_NS,
        "usikkerhetDrift",
        _bool_str(notes.usikkerhet_fortsatt_drift),
        orid=37443,
    )
    usikkerhet_clean = _clean_text(notes.usikkerhet_fortsatt_drift_tekst)
    if notes.usikkerhet_fortsatt_drift and usikkerhet_clean:
        _el(
            n_prins,
            UNDER_NS,
            "usikkerhetDriftFritekst",
            usikkerhet_clean[:MAX_NOTE_LONG_TEXT_LENGTH],
            orid=37444,
        )

    # Note 3: Aksjekapital og aksjonærer
    aksjekapital_clean = _clean_text(notes.aksjekapital_tekst)
    if aksjekapital_clean or notes.egne_aksjer_antall > 0:
        n_aksje = _el(noter, UNDER_NS, "noteAksjeOpplysninger")
        _el(n_aksje, UNDER_NS, "noteNummerAksjer", "3", orid=39011)
        if notes.egne_aksjer_antall > 0:
            beh = _el(n_aksje, UNDER_NS, "beholdningEgneAksjer")
            _el(beh, UNDER_NS, "egneAksjerAntall", str(notes.egne_aksjer_antall), orid=39939)
        if aksjekapital_clean:
            _el(
                n_aksje,
                UNDER_NS,
                "antallAksjerFritekst",
                aksjekapital_clean[:MAX_NOTE_LONG_TEXT_LENGTH],
                orid=37455,
            )

    # Note 2: Antall årsverk (mandatory by Brreg VAL_37467 for small companies)
    n_aarsverk = _el(noter, UNDER_NS, "noteAarsverkTjenestePensjon")
    _el(n_aarsverk, UNDER_NS, "noteNummerAarsverk", "2", orid=39016)
    _el(n_aarsverk, UNDER_NS, "antallAarsverk", _fmt_decimal_2(notes.antall_aarsverk), orid=37467)

    # Lån og sikkerhetsstillelse til ledende personer (if any)
    vilkaar_styret_clean = _clean_text(notes.laan_vilkaar_styret)
    vilkaar_dl_clean = _clean_text(notes.laan_vilkaar_daglig_leder)
    laan_fritekst_clean = _clean_text(notes.laan_fritekst)
    has_laan = any(
        [
            notes.laan_til_styret,
            notes.laan_til_daglig_leder,
            notes.sikkerhet_styret,
            notes.sikkerhet_daglig_leder,
            notes.laan_rentesats_styret is not None,
            notes.laan_rentesats_daglig_leder is not None,
            vilkaar_styret_clean,
            vilkaar_dl_clean,
            laan_fritekst_clean,
        ]
    )
    if has_laan:
        n_laan = _el(noter, UNDER_NS, "noteLaanLedendePerson")
        _el(n_laan, UNDER_NS, "noteNummerLaanSikkerhetLedendePerson", "7", orid=39018)
        if notes.laan_til_styret:
            _el(
                n_laan,
                UNDER_NS,
                "samletLaanMedlemmerStyret",
                str(notes.laan_til_styret),
                orid=39889,
            )
        if notes.laan_til_daglig_leder:
            _el(
                n_laan,
                UNDER_NS,
                "samletLaanAndreMedlemmer",
                str(notes.laan_til_daglig_leder),
                orid=39890,
            )
        if notes.sikkerhet_styret:
            _el(
                n_laan,
                UNDER_NS,
                "samletSikkerhetsstillelseMedlemmerStyret",
                str(notes.sikkerhet_styret),
                orid=39891,
            )
        if notes.sikkerhet_daglig_leder:
            _el(
                n_laan,
                UNDER_NS,
                "samletSikkerhetsstillelseAndreMedlemmer",
                str(notes.sikkerhet_daglig_leder),
                orid=39892,
            )
        if notes.laan_rentesats_styret is not None:
            _el(
                n_laan,
                UNDER_NS,
                "rentesatsMedlemmerStyret",
                _fmt_decimal_2(notes.laan_rentesats_styret),
                orid=39893,
            )
        if notes.laan_rentesats_daglig_leder is not None:
            _el(
                n_laan,
                UNDER_NS,
                "rentesatsAndreMedlemmer",
                _fmt_decimal_2(notes.laan_rentesats_daglig_leder),
                orid=39894,
            )
        if vilkaar_styret_clean:
            _el(
                n_laan,
                UNDER_NS,
                "hovedvilkaarMedlemmerStyret",
                vilkaar_styret_clean[:MAX_NOTE_LOAN_TERMS_LENGTH],
                orid=39895,
            )
        if vilkaar_dl_clean:
            _el(
                n_laan,
                UNDER_NS,
                "hovedvilkaarAndreMedlemmer",
                vilkaar_dl_clean[:MAX_NOTE_LOAN_TERMS_LENGTH],
                orid=39896,
            )
        if laan_fritekst_clean:
            _el(
                n_laan,
                UNDER_NS,
                "laanSikkerhetLedendeFritekst",
                laan_fritekst_clean[:MAX_NOTE_LONG_TEXT_LENGTH],
                orid=37477,
            )

    # Note 2: Spesifisering av lønnskostnader og OTP
    lonn_fritekst_clean = _clean_text(notes.lonnskostnad_fritekst)
    has_lonn_curr = any(
        (
            notes.lonn_aarets,
            notes.arbeidsgiveravgift_aarets,
            notes.pensjon_aarets,
            notes.andre_ytelser_aarets,
            notes.sum_lonnskostnad_aarets,
        )
    )
    has_lonn_prior = any(
        (
            notes.lonn_fjoraarets,
            notes.arbeidsgiveravgift_fjoraarets,
            notes.pensjon_fjoraarets,
            notes.andre_ytelser_fjoraarets,
            notes.sum_lonnskostnad_fjoraarets,
        )
    )
    if has_lonn_curr or has_lonn_prior or lonn_fritekst_clean:
        n_lonn = _el(noter, UNDER_NS, "noteSpesifiseringResultatregnskap")
        _el(n_lonn, UNDER_NS, "noteNummerSpesifiseringResultat", "2", orid=39022)
        if notes.lonn_aarets != 0:
            _el(n_lonn, UNDER_NS, "noteLoennAarets", str(notes.lonn_aarets), orid=37525)
        if notes.lonn_fjoraarets:
            _el(n_lonn, UNDER_NS, "noteLoennFjoraarets", str(notes.lonn_fjoraarets), orid=37526)
        if notes.arbeidsgiveravgift_aarets != 0:
            _el(
                n_lonn,
                UNDER_NS,
                "noteArbGivAvgAarets",
                str(notes.arbeidsgiveravgift_aarets),
                orid=37527,
            )
        if notes.arbeidsgiveravgift_fjoraarets:
            _el(
                n_lonn,
                UNDER_NS,
                "noteArbGivAvgFjoraarets",
                str(notes.arbeidsgiveravgift_fjoraarets),
                orid=37528,
            )
        if notes.pensjon_aarets != 0:
            _el(
                n_lonn,
                UNDER_NS,
                "notePensjonskostnaderAarets",
                str(notes.pensjon_aarets),
                orid=37529,
            )
        if notes.pensjon_fjoraarets:
            _el(
                n_lonn,
                UNDER_NS,
                "notePensjonskostnaderFjoraarets",
                str(notes.pensjon_fjoraarets),
                orid=37530,
            )
        if notes.andre_ytelser_aarets != 0:
            _el(
                n_lonn,
                UNDER_NS,
                "noteAndreYtelserAarets",
                str(notes.andre_ytelser_aarets),
                orid=37531,
            )
        if notes.andre_ytelser_fjoraarets:
            _el(
                n_lonn,
                UNDER_NS,
                "noteAndreYtelserFjoraarets",
                str(notes.andre_ytelser_fjoraarets),
                orid=37532,
            )
        if has_lonn_curr:
            _el(
                n_lonn,
                UNDER_NS,
                "noteSumLoennAarets",
                str(notes.sum_lonnskostnad_aarets),
                orid=37533,
            )
        if has_lonn_prior and notes.sum_lonnskostnad_fjoraarets is not None:
            _el(
                n_lonn,
                UNDER_NS,
                "noteSumLoennFjoraarets",
                str(notes.sum_lonnskostnad_fjoraarets),
                orid=37534,
            )
        if lonn_fritekst_clean:
            _el(
                n_lonn,
                UNDER_NS,
                "spesifiseringResultatregnskapFritekst",
                lonn_fritekst_clean[:MAX_NOTE_LONG_TEXT_LENGTH],
                orid=37494,
            )

    # Note 7: Gjeld, pantstillelser, garantier og bundne bankinnskudd
    gjeld_fritekst_clean = _clean_text(notes.gjeld_fritekst)
    has_gjeld_note = any(
        [
            notes.gjeld_over_fem_aar,
            notes.pantstillelser_gjeld,
            notes.pantsatte_eiendeler_verdi,
            notes.garantiforpliktelser,
            gjeld_fritekst_clean,
        ]
    )
    if has_gjeld_note:
        n_gjeld = _el(noter, UNDER_NS, "noteGjeld")
        _el(n_gjeld, UNDER_NS, "noteNummerGjeld", "7", orid=39026)
        if notes.gjeld_over_fem_aar:
            _el(
                n_gjeld,
                UNDER_NS,
                "noteGjeldForfallerEtterFemAar",
                str(notes.gjeld_over_fem_aar),
                orid=40005,
            )
        if notes.pantstillelser_gjeld:
            _el(
                n_gjeld,
                UNDER_NS,
                "noteGjeldMedSikkerhetIRegnskapsplEiendeler",
                str(notes.pantstillelser_gjeld),
                orid=40006,
            )
        if notes.pantsatte_eiendeler_verdi:
            _el(
                n_gjeld,
                UNDER_NS,
                "noteGjeldBalansefoertVerdiPantsatteEiendeler",
                str(notes.pantsatte_eiendeler_verdi),
                orid=40008,
            )
        if notes.garantiforpliktelser:
            _el(
                n_gjeld,
                UNDER_NS,
                "sumGarantiforpliktelserIkkeRegnskapsfoert",
                str(notes.garantiforpliktelser),
                orid=39936,
            )
        if gjeld_fritekst_clean:
            _el(
                n_gjeld,
                UNDER_NS,
                "noteMerOmGjeldFritekst",
                gjeld_fritekst_clean[:MAX_NOTE_LONG_TEXT_LENGTH],
                orid=38601,
            )

    # Note 4: Varige driftsmidler og immaterielle eiendeler
    assets_note = notes.anleggsmidler
    anlegg_fritekst_clean = _clean_text(notes.anleggsmidler_fritekst)
    has_tangible_note = any(
        [
            assets_note.tangible_opening_cost,
            assets_note.tangible_additions,
            assets_note.tangible_disposals,
            assets_note.tangible_closing_cost,
            assets_note.tangible_year_depreciation,
            assets_note.tangible_accumulated_depreciation,
            assets_note.tangible_carrying_value,
        ]
    )
    has_intangible_note = any(
        [
            assets_note.intangible_opening_cost,
            assets_note.intangible_additions,
            assets_note.intangible_disposals,
            assets_note.intangible_closing_cost,
            assets_note.intangible_year_depreciation,
            assets_note.intangible_accumulated_depreciation,
            assets_note.intangible_carrying_value,
        ]
    )
    if has_tangible_note or has_intangible_note or anlegg_fritekst_clean:
        n_anl = _el(noter, UNDER_NS, "noteAnleggsmidlerDriftsmidler")
        _el(n_anl, UNDER_NS, "noteNummerDriftsmidlerAnleggsmidler", "4", orid=39029)
        if has_tangible_note:
            _el(
                n_anl,
                UNDER_NS,
                "noteAnskaffelseskostJanuarVarigeDriftsmidler",
                str(assets_note.tangible_opening_cost),
                orid=39982,
            )
            _el(
                n_anl,
                UNDER_NS,
                "noteTilgangAaretsVarigeDriftsmidler",
                str(assets_note.tangible_additions),
                orid=39983,
            )
            _el(
                n_anl,
                UNDER_NS,
                "noteAvgangAaretsVarigeDriftsmidler",
                str(assets_note.tangible_disposals),
                orid=39984,
            )
            _el(
                n_anl,
                UNDER_NS,
                "noteAnskaffelseskostDesemberVarigeDriftsmidler",
                str(assets_note.tangible_closing_cost),
                orid=39985,
            )
            _el(
                n_anl,
                UNDER_NS,
                "noteAaretsAvNedskrivningerReverseringVarigeDriftsmidler",
                str(assets_note.tangible_year_depreciation),
                orid=39987,
            )
            # Official Brreg XSD spelling: ``Vedi`` (not Verdi).
            _el(
                n_anl,
                UNDER_NS,
                "noteBalansefoertVediDesemberVarigeDriftsmidler",
                str(assets_note.tangible_carrying_value),
                orid=39999,
            )
            _el(
                n_anl,
                UNDER_NS,
                "noteSamledeAvNedskrivningerReverseringVarigeDriftsmidler",
                str(assets_note.tangible_accumulated_depreciation),
                orid=39986,
            )
        if has_intangible_note:
            _el(
                n_anl,
                UNDER_NS,
                "noteAnskaffelseskostJanuarImmaterielleEiendeler",
                str(assets_note.intangible_opening_cost),
                orid=39998,
            )
            _el(
                n_anl,
                UNDER_NS,
                "noteTilgangAaretsImmaterielleEiendeler",
                str(assets_note.intangible_additions),
                orid=39988,
            )
            _el(
                n_anl,
                UNDER_NS,
                "noteAvgangAaretsImmaterielleEiendeler",
                str(assets_note.intangible_disposals),
                orid=39989,
            )
            _el(
                n_anl,
                UNDER_NS,
                "noteAnskaffelseskostDesemberImmaterielleEiendeler",
                str(assets_note.intangible_closing_cost),
                orid=39990,
            )
            _el(
                n_anl,
                UNDER_NS,
                "noteAaretsAvNedskrivningerReverseringImmaterielleEiendeler",
                str(assets_note.intangible_year_depreciation),
                orid=39992,
            )
            _el(
                n_anl,
                UNDER_NS,
                "noteBalansefoertVediDesemberImmaterielleEiendeler",
                str(assets_note.intangible_carrying_value),
                orid=40000,
            )
            _el(
                n_anl,
                UNDER_NS,
                "noteSamledeAvNedskrivningerReverseringImmaterielleEiendeler",
                str(assets_note.intangible_accumulated_depreciation),
                orid=39991,
            )
        if anlegg_fritekst_clean:
            _el(
                n_anl,
                UNDER_NS,
                "anleggsmidlerFritekst",
                anlegg_fritekst_clean[:MAX_NOTE_LONG_TEXT_LENGTH],
                orid=37496,
            )

    # Note 5 (Skatt), Note 6 (Egenkapital), custom notes, and additional disclosures.
    combined_extra = _clean_text(build_combined_extra_note_text(computed.year, notes))
    if combined_extra:
        _el(noter, UNDER_NS, "noteNummerUtenforMinimumskravSmaaForetak", "5-8", orid=39031)
        _el(
            noter,
            UNDER_NS,
            "noteYtterligereOpplysninger",
            combined_extra[:MAX_NOTE_LONG_TEXT_LENGTH],
            orid=37551,
        )
