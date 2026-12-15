"""Statutory compliance findings and deterministic RR-0002 content hashing."""

from __future__ import annotations

import hashlib
import json
from datetime import date

from myntos.aarsregnskap.compute.schema import (
    AUDIT_THRESHOLD_ASSETS,
    AUDIT_THRESHOLD_FTE,
    AUDIT_THRESHOLD_REVENUE,
    MIN_SHARE_CAPITAL_AS,
    MIN_SHARE_CAPITAL_ASA,
    SUPPORTED_FORMS,
    ZERO,
)
from myntos.aarsregnskap.compute.types import DraftInput, ResolvedNotes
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

    rep = (draft.confirming_representative or "").strip()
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
    hash_payload = {
        "orgnr": company.orgnr,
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
            "lonnskostnad_fritekst": resolved_notes.lonnskostnad_fritekst,
            "aksjekapital_tekst": resolved_notes.aksjekapital_tekst,
            "anleggsmidler_fritekst": resolved_notes.anleggsmidler_fritekst,
            "bundne_bankinnskudd": resolved_notes.bundne_bankinnskudd,
            "gjeld_over_fem_aar": resolved_notes.gjeld_over_fem_aar,
            "pantstillelser_gjeld": resolved_notes.pantstillelser_gjeld,
            "pantsatte_eiendeler_verdi": resolved_notes.pantsatte_eiendeler_verdi,
            "garantiforpliktelser": resolved_notes.garantiforpliktelser,
            "gjeld_fritekst": resolved_notes.gjeld_fritekst,
            "laan_til_styret": resolved_notes.laan_til_styret,
            "laan_til_daglig_leder": resolved_notes.laan_til_daglig_leder,
            "ytterligere_opplysninger": resolved_notes.ytterligere_opplysninger,
            "egendefinerte_noter": list(resolved_notes.egendefinerte_noter),
        },
    }
    return hashlib.sha256(
        json.dumps(hash_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
