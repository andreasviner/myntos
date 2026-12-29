"""Statutory compliance findings and deterministic RR-0002 content hashing."""

from __future__ import annotations

import hashlib
import json
from datetime import date

from myntos.aarsregnskap.compute.notes import (
    MAX_NOTE_LOAN_TERMS_LENGTH,
    MAX_NOTE_LONG_TEXT_LENGTH,
    build_combined_extra_note_text,
    exceeds_note_decimal_bounds,
)
from myntos.aarsregnskap.compute.schema import (
    AUDIT_THRESHOLD_ASSETS,
    AUDIT_THRESHOLD_FTE,
    AUDIT_THRESHOLD_REVENUE,
    MAX_TALLRESTRIKSJON,
    MIN_SHARE_CAPITAL_AS,
    MIN_SHARE_CAPITAL_ASA,
    SUPPORTED_FORMS,
    ZERO,
)
from myntos.aarsregnskap.compute.types import DraftInput, ResolvedNotes
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.arsoppgjor.findings import Finding, feil, merknad
from myntos.domain.ledger.models import Company


def _evaluate_findings(
    *,
    form: str | None,
    year: int,
    end_date: date,
    year_closed: bool,
    today: date | None,
    curr: dict[str, int],
    prior_values: dict[str, int | None] | None = None,
    draft: DraftInput,
    resolved_notes: ResolvedNotes,
    has_prior: bool,
) -> tuple[tuple[Finding, ...], int, str]:
    """Evaluate statutory blocking errors and advisory notices for RR-0002 filing."""
    findings: list[Finding] = []
    if form not in SUPPORTED_FORMS:
        findings.append(
            feil(
                "organisasjonsform_ikke_stottet",
                f"Myntos sender årsregnskap for AS og ASA. Selskapet er registrert som "
                f"{form or 'ukjent organisasjonsform'}.",
            )
        )
    if not year_closed:
        findings.append(
            feil(
                "aar_ikke_avsluttet",
                f"Regnskapsåret {year} er ikke avsluttet ennå. Fullfør årsavslutningen på "
                "Årsavslutning-siden før årsregnskapet sendes til Regnskapsregisteret.",
            )
        )
    if today is not None and end_date > today:
        findings.append(
            feil(
                "periode_ikke_over",
                f"Regnskapsperioden slutter {end_date.strftime('%d.%m.%Y')}, som er fram i tid. "
                "Brønnøysundregistrene godtar ikke sluttdato fram i tid.",
            )
        )

    balance_diff = curr["sum_eiendeler"] - curr["sum_egenkapital_og_gjeld"]
    if balance_diff != 0:
        findings.append(
            feil(
                "balanse_stemmer_ikke",
                f"Sum eiendeler ({curr['sum_eiendeler']} kr) stemmer ikke med sum egenkapital "
                f"og gjeld ({curr['sum_egenkapital_og_gjeld']} kr). Differanse: {balance_diff} kr.",
            )
        )
    disp_diff = curr["aarsresultat"] - curr["sum_overfoeringer"]
    if disp_diff != 0:
        findings.append(
            feil(
                "disponering_stemmer_ikke",
                f"Sum overføringer og disponeringer ({curr['sum_overfoeringer']} kr) stemmer "
                f"ikke med årsresultatet ({curr['aarsresultat']} kr). Differanse: {disp_diff} kr.",
            )
        )
    if (
        curr["sum_eiendeler"] == 0
        and curr["sum_egenkapital_og_gjeld"] == 0
        and curr["sum_driftsinntekter"] == 0
    ):
        findings.append(
            merknad(
                "tomt_regnskap",
                f"Regnskapet for {year} har ingen bokførte tall ennå.",
            )
        )

    if draft.approval_date is None:
        findings.append(
            feil(
                "mangler_fastsettelsedato",
                "Oppgi dato for fastsettelse av årsregnskapet (generalforsamlingsdato) før "
                "innsending til Regnskapsregisteret.",
            )
        )
    elif draft.approval_date < end_date:
        findings.append(
            feil(
                "fastsettelsedato_for_tidlig",
                f"Fastsettelsesdato ({draft.approval_date.strftime('%d.%m.%Y')}) kan ikke være "
                f"før regnskapsårets slutt ({end_date.strftime('%d.%m.%Y')}).",
            )
        )

    rep = strip_illegal_xml_chars(draft.confirming_representative or "").strip()
    if len(rep) < 3:
        findings.append(
            feil(
                "mangler_bekreftende_representant",
                "Oppgi fullt navn på representant (minst 3 tegn) som bekrefter at "
                "årsregnskapet er fastsatt.",
            )
        )

    if resolved_notes.antall_aarsverk < ZERO:
        findings.append(
            feil(
                "negativt_aarsverk",
                "Antall årsverk kan ikke være et negativt tall.",
            )
        )
    # Validate Brreg RR-0002-U (including Jan 2027) numeric XSD limits:
    # - NoteDesimalverdiTolvTegn (xs:decimal totalDigits=9, fractionDigits=2)
    # - Tallrestriksjon (xs:integer +/- 999 999 999 999 999)
    for dec_label, dec_val in (
        ("Antall årsverk", resolved_notes.antall_aarsverk),
        ("Rentesats lån til styret", resolved_notes.laan_rentesats_styret),
        ("Rentesats lån til daglig leder", resolved_notes.laan_rentesats_daglig_leder),
    ):
        if dec_val is not None and exceeds_note_decimal_bounds(dec_val):
            findings.append(
                feil(
                    "noteverdi_utenfor_grense",
                    f"{dec_label} ({dec_val}) overstiger Brønnøysundregistrenes grense på "
                    "maks 9 siffer (med inntil 2 desimaler) i RR-0002-U.",
                )
            )
    for rate_label, rate_val in (
        ("Rentesats lån til styret", resolved_notes.laan_rentesats_styret),
        ("Rentesats lån til daglig leder", resolved_notes.laan_rentesats_daglig_leder),
    ):
        if rate_val is not None and rate_val < ZERO:
            findings.append(
                feil(
                    "noteverdi_utenfor_grense",
                    f"{rate_label} ({rate_val}) kan ikke være negativt i RR-0002-U.",
                )
            )
    non_negative_int_checks: tuple[tuple[str, int], ...] = (
        ("Egne aksjer (antall)", resolved_notes.egne_aksjer_antall),
        ("Bundne bankinnskudd", resolved_notes.bundne_bankinnskudd),
        ("Gjeld over fem år", resolved_notes.gjeld_over_fem_aar),
        ("Pantstillelser (gjeld)", resolved_notes.pantstillelser_gjeld),
        ("Pantsatte eiendeler (verdi)", resolved_notes.pantsatte_eiendeler_verdi),
        ("Garantiforpliktelser", resolved_notes.garantiforpliktelser),
        ("Lån til styret", resolved_notes.laan_til_styret),
        ("Lån til daglig leder", resolved_notes.laan_til_daglig_leder),
        ("Sikkerhetsstillelse for styret", resolved_notes.sikkerhet_styret),
        ("Sikkerhetsstillelse for daglig leder", resolved_notes.sikkerhet_daglig_leder),
    )
    for int_label, int_val in non_negative_int_checks:
        if int_val < 0:
            findings.append(
                feil(
                    "noteverdi_utenfor_grense",
                    f"{int_label} ({int_val}) kan ikke være negativt i RR-0002-U.",
                )
            )
    anl = resolved_notes.anleggsmidler
    int_checks: tuple[tuple[str, int], ...] = (
        *non_negative_int_checks,
        (
            "Note 2 (lønnskostnader)",
            max(
                abs(resolved_notes.lonn_aarets),
                abs(resolved_notes.lonn_fjoraarets or 0),
                abs(resolved_notes.arbeidsgiveravgift_aarets),
                abs(resolved_notes.arbeidsgiveravgift_fjoraarets or 0),
                abs(resolved_notes.pensjon_aarets),
                abs(resolved_notes.pensjon_fjoraarets or 0),
                abs(resolved_notes.andre_ytelser_aarets),
                abs(resolved_notes.andre_ytelser_fjoraarets or 0),
                abs(resolved_notes.sum_lonnskostnad_aarets),
                abs(resolved_notes.sum_lonnskostnad_fjoraarets or 0),
            ),
        ),
        (
            "Note 4 (varige driftsmidler)",
            max(
                abs(anl.tangible_opening_cost),
                abs(anl.tangible_additions),
                abs(anl.tangible_disposals),
                abs(anl.tangible_closing_cost),
                abs(anl.tangible_year_depreciation),
                abs(anl.tangible_accumulated_depreciation),
                abs(anl.tangible_carrying_value),
            ),
        ),
        (
            "Note 4 (immaterielle eiendeler)",
            max(
                abs(anl.intangible_opening_cost),
                abs(anl.intangible_additions),
                abs(anl.intangible_disposals),
                abs(anl.intangible_closing_cost),
                abs(anl.intangible_year_depreciation),
                abs(anl.intangible_accumulated_depreciation),
                abs(anl.intangible_carrying_value),
            ),
        ),
    )
    for int_label, int_val in int_checks:
        if abs(int_val) > MAX_TALLRESTRIKSJON:
            findings.append(
                feil(
                    "noteverdi_utenfor_grense",
                    f"{int_label} ({int_val}) overstiger Brønnøysundregistrenes maksgrense "
                    "på 15 siffer (999 999 999 999 999) i RR-0002-U.",
                )
            )
    if any(abs(v) > MAX_TALLRESTRIKSJON for v in curr.values()) or (
        prior_values is not None
        and any(v is not None and abs(v) > MAX_TALLRESTRIKSJON for v in prior_values.values())
    ):
        findings.append(
            feil(
                "noteverdi_utenfor_grense",
                "En eller flere regnskapslinjer overstiger Brønnøysundregistrenes maksgrense "
                "på 15 siffer (999 999 999 999 999) i RR-0002-U.",
            )
        )
    if (
        resolved_notes.usikkerhet_fortsatt_drift
        and not resolved_notes.usikkerhet_fortsatt_drift_tekst
    ):
        findings.append(
            feil(
                "mangler_fortsatt_drift_beskrivelse",
                "Når det er oppgitt usikkerhet om fortsatt drift, må begrunnelsen beskrives i "
                "noten for regnskapsprinsipper.",
            )
        )

    # Validate Brreg RR-0002-U XSD string length limits across all 8 NoteLangFritekst
    # fields (maxLength="9999") and loan terms fields (maxLength="3000").
    combined_extra = build_combined_extra_note_text(year, resolved_notes)
    note_length_checks: tuple[tuple[str, str, int], ...] = (
        (
            "Note 1 (regnskapsprinsipper)",
            resolved_notes.regnskapsprinsipper,
            MAX_NOTE_LONG_TEXT_LENGTH,
        ),
        (
            "Note 1 (usikkerhet om fortsatt drift)",
            (
                resolved_notes.usikkerhet_fortsatt_drift_tekst
                if resolved_notes.usikkerhet_fortsatt_drift
                else ""
            ),
            MAX_NOTE_LONG_TEXT_LENGTH,
        ),
        (
            "Note 2 (lønnskostnader)",
            resolved_notes.lonnskostnad_fritekst,
            MAX_NOTE_LONG_TEXT_LENGTH,
        ),
        (
            "Note 3 (aksjekapital og aksjonærer)",
            resolved_notes.aksjekapital_tekst,
            MAX_NOTE_LONG_TEXT_LENGTH,
        ),
        (
            "Note 4 (anleggsmidler)",
            resolved_notes.anleggsmidler_fritekst,
            MAX_NOTE_LONG_TEXT_LENGTH,
        ),
        (
            "Note 7 (gjeld og sikkerhetsstillelse)",
            resolved_notes.gjeld_fritekst,
            MAX_NOTE_LONG_TEXT_LENGTH,
        ),
        (
            "Note 7 (lån til ledende personer)",
            resolved_notes.laan_fritekst,
            MAX_NOTE_LONG_TEXT_LENGTH,
        ),
        (
            "Note 5-8 (skatt, egenkapital og tilleggsnoter)",
            combined_extra,
            MAX_NOTE_LONG_TEXT_LENGTH,
        ),
        (
            "Note 7 (hovedvilkår lån til styret)",
            resolved_notes.laan_vilkaar_styret,
            MAX_NOTE_LOAN_TERMS_LENGTH,
        ),
        (
            "Note 7 (hovedvilkår lån til daglig leder)",
            resolved_notes.laan_vilkaar_daglig_leder,
            MAX_NOTE_LOAN_TERMS_LENGTH,
        ),
    )
    for label, text, limit in note_length_checks:
        if len(text) > limit:
            findings.append(
                feil(
                    "notetekst_for_lang",
                    f"Noteteksten for {label} er {len(text)} tegn, men Brønnøysundregistrene "
                    f"tillater maks {limit} tegn. Forkort teksten før innsending.",
                )
            )

    if form == "AS" and curr["selskapskapital"] < MIN_SHARE_CAPITAL_AS:
        findings.append(
            merknad(
                "lav_aksjekapital",
                f"Aksjekapital i balansen er {curr['selskapskapital']} kr. Et AS har lovpålagt "
                "minstekrav på 30 000 kr i aksjekapital (aksjeloven § 3-1).",
            )
        )
    elif form == "ASA" and curr["selskapskapital"] < MIN_SHARE_CAPITAL_ASA:
        findings.append(
            merknad(
                "lav_aksjekapital",
                f"Aksjekapital i balansen er {curr['selskapskapital']} kr. Et ASA har lovpålagt "
                "minstekrav på 1 000 000 kr i aksjekapital.",
            )
        )

    if draft.auditor_elected_out and (
        curr["sum_driftsinntekter"] >= AUDIT_THRESHOLD_REVENUE
        or curr["sum_eiendeler"] >= AUDIT_THRESHOLD_ASSETS
        or resolved_notes.antall_aarsverk > AUDIT_THRESHOLD_FTE
    ):
        findings.append(
            merknad(
                "revisjonsplikt_terskel",
                "Selskapet passerer en eller flere terskelverdier for fravalg av revisjon "
                "(7 mill. kr i driftsinntekter, 27 mill. kr i balansesum eller over 10 årsverk). "
                "Kontroller om revisjonsberetning må legges ved.",
            )
        )

    if not draft.auditor_elected_out:
        findings.append(
            merknad(
                "revisjonsberetning_kreves",
                "Når årsregnskapet skal revideres, må revisjonsberetning fra revisor legges ved "
                "innsendingen i Altinn før signering.",
            )
        )

    if not has_prior:
        findings.append(
            merknad(
                "mangler_sammenligningstall",
                f"Det finnes ingen tall for {year - 1} i Myntos. Hvis selskapet eksisterte i "
                f"{year - 1}, kan du hente fjorårstall fra Brønnøysundregistrene, importere "
                "XML eller CSV, eller fylle inn sammenligningstall manuelt før innsending "
                "(regnskapsloven § 6-6).",
            )
        )

    if curr["sum_egenkapital"] <= 0 and curr["sum_eiendeler"] > 0:
        findings.append(
            merknad(
                "negativ_egenkapital",
                "Sum egenkapital er null eller negativ. Husk styrets handleplikt etter "
                "aksjeloven § 3-5 og vurder om det er usikkerhet om fortsatt drift.",
            )
        )

    return tuple(findings), balance_diff, rep


def _compute_content_hash(
    *,
    company: Company,
    year: int,
    start_date: date,
    end_date: date,
    curr: dict[str, int],
    prior_values: dict[str, int | None],
    draft: DraftInput,
    confirming_representative: str,
    resolved_notes: ResolvedNotes,
) -> str:
    """Deterministic content hash over everything sent in RR-0002 + RR-0002-U."""
    anl = resolved_notes.anleggsmidler
    hash_payload = {
        "orgnr": company.orgnr,
        "company_name": (company.name or "").strip(),
        "organisation_form": (company.organisation_form or "").strip().upper(),
        "year": year,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "current": curr,
        "prior": prior_values,
        "small_company": draft.small_company,
        "is_parent": draft.is_parent,
        "consolidated": draft.consolidated,
        "winding_up_accounts": draft.winding_up_accounts,
        "auditor_elected_out": draft.auditor_elected_out,
        "prepared_by_external_accountant": draft.prepared_by_external_accountant,
        "external_accountant_assistance": draft.external_accountant_assistance,
        "approval_date": draft.approval_date.isoformat() if draft.approval_date else None,
        "confirming_representative": confirming_representative,
        "contact_email": (draft.contact_email or "").strip(),
        "notes": {
            "regnskapsprinsipper": resolved_notes.regnskapsprinsipper,
            "usikkerhet_fortsatt_drift": resolved_notes.usikkerhet_fortsatt_drift,
            "usikkerhet_fortsatt_drift_tekst": resolved_notes.usikkerhet_fortsatt_drift_tekst,
            "antall_aarsverk": str(resolved_notes.antall_aarsverk),
            "lonn_aarets": resolved_notes.lonn_aarets,
            "lonn_fjoraarets": resolved_notes.lonn_fjoraarets,
            "arbeidsgiveravgift_aarets": resolved_notes.arbeidsgiveravgift_aarets,
            "arbeidsgiveravgift_fjoraarets": resolved_notes.arbeidsgiveravgift_fjoraarets,
            "pensjon_aarets": resolved_notes.pensjon_aarets,
            "pensjon_fjoraarets": resolved_notes.pensjon_fjoraarets,
            "andre_ytelser_aarets": resolved_notes.andre_ytelser_aarets,
            "andre_ytelser_fjoraarets": resolved_notes.andre_ytelser_fjoraarets,
            "sum_lonnskostnad_aarets": resolved_notes.sum_lonnskostnad_aarets,
            "sum_lonnskostnad_fjoraarets": resolved_notes.sum_lonnskostnad_fjoraarets,
            "lonnskostnad_fritekst": resolved_notes.lonnskostnad_fritekst,
            "aksjekapital_tekst": resolved_notes.aksjekapital_tekst,
            "egne_aksjer_antall": resolved_notes.egne_aksjer_antall,
            "anleggsmidler": {
                "tangible_opening_cost": anl.tangible_opening_cost,
                "tangible_additions": anl.tangible_additions,
                "tangible_disposals": anl.tangible_disposals,
                "tangible_closing_cost": anl.tangible_closing_cost,
                "tangible_year_depreciation": anl.tangible_year_depreciation,
                "tangible_accumulated_depreciation": anl.tangible_accumulated_depreciation,
                "tangible_carrying_value": anl.tangible_carrying_value,
                "intangible_opening_cost": anl.intangible_opening_cost,
                "intangible_additions": anl.intangible_additions,
                "intangible_disposals": anl.intangible_disposals,
                "intangible_closing_cost": anl.intangible_closing_cost,
                "intangible_year_depreciation": anl.intangible_year_depreciation,
                "intangible_accumulated_depreciation": anl.intangible_accumulated_depreciation,
                "intangible_carrying_value": anl.intangible_carrying_value,
            },
            "anleggsmidler_fritekst": resolved_notes.anleggsmidler_fritekst,
            "bundne_bankinnskudd": resolved_notes.bundne_bankinnskudd,
            "gjeld_over_fem_aar": resolved_notes.gjeld_over_fem_aar,
            "pantstillelser_gjeld": resolved_notes.pantstillelser_gjeld,
            "pantsatte_eiendeler_verdi": resolved_notes.pantsatte_eiendeler_verdi,
            "garantiforpliktelser": resolved_notes.garantiforpliktelser,
            "gjeld_fritekst": resolved_notes.gjeld_fritekst,
            "laan_til_styret": resolved_notes.laan_til_styret,
            "laan_til_daglig_leder": resolved_notes.laan_til_daglig_leder,
            "sikkerhet_styret": resolved_notes.sikkerhet_styret,
            "sikkerhet_daglig_leder": resolved_notes.sikkerhet_daglig_leder,
            "laan_rentesats_styret": (
                str(resolved_notes.laan_rentesats_styret)
                if resolved_notes.laan_rentesats_styret is not None
                else None
            ),
            "laan_rentesats_daglig_leder": (
                str(resolved_notes.laan_rentesats_daglig_leder)
                if resolved_notes.laan_rentesats_daglig_leder is not None
                else None
            ),
            "laan_vilkaar_styret": resolved_notes.laan_vilkaar_styret,
            "laan_vilkaar_daglig_leder": resolved_notes.laan_vilkaar_daglig_leder,
            "laan_fritekst": resolved_notes.laan_fritekst,
            "egenkapital_ib": resolved_notes.egenkapital_ib,
            "egenkapital_aarsresultat": resolved_notes.egenkapital_aarsresultat,
            "egenkapital_utbytte": resolved_notes.egenkapital_utbytte,
            "egenkapital_andre_endringer": resolved_notes.egenkapital_andre_endringer,
            "egenkapital_ub": resolved_notes.egenkapital_ub,
            "skatt_tekst": resolved_notes.skatt_tekst,
            "ytterligere_opplysninger": resolved_notes.ytterligere_opplysninger,
            "egendefinerte_noter": list(resolved_notes.egendefinerte_noter),
        },
    }
    return hashlib.sha256(
        json.dumps(hash_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
