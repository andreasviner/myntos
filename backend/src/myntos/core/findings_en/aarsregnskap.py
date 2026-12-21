"""English translations for annual accounts (RR-0002 / årsregnskap) findings and errors."""

from __future__ import annotations

import re

EXACT_EN: dict[str, str] = {
    "Oppgi dato for fastsettelse av årsregnskapet (generalforsamlingsdato) før innsending "
    "til Regnskapsregisteret.": (
        "Enter the approval date for the annual accounts (general meeting date) before "
        "submitting to the Register of Company Accounts."
    ),
    "Oppgi fullt navn på representant (minst 3 tegn) som bekrefter at årsregnskapet er fastsatt.": (
        "Enter the full name of the representative (at least 3 characters) confirming that "
        "the annual accounts have been approved."
    ),
    "Antall årsverk kan ikke være et negativt tall.": (
        "Full-time equivalents (FTEs) cannot be a negative number."
    ),
    "Når det er oppgitt usikkerhet om fortsatt drift, må begrunnelsen beskrives i noten for "
    "regnskapsprinsipper.": (
        "When going-concern uncertainty is reported, the basis must be described in the "
        "accounting principles note."
    ),
    "Selskapet passerer en eller flere terskelverdier for fravalg av revisjon "
    "(7 mill. kr i driftsinntekter, 27 mill. kr i balansesum eller over 10 årsverk). "
    "Kontroller om revisjonsberetning må legges ved.": (
        "The company exceeds one or more audit-exemption thresholds (NOK 7 million in "
        "operating revenue, NOK 27 million in total assets, or more than 10 FTEs). Check "
        "whether an auditor's report must be attached."
    ),
    "Når årsregnskapet skal revideres, må revisjonsberetning fra revisor legges ved "
    "innsendingen i Altinn før signering.": (
        "When the annual accounts are subject to audit, the auditor's report must be "
        "attached to the submission in Altinn before signing."
    ),
    "Sum egenkapital er null eller negativ. Husk styrets handleplikt etter aksjeloven § 3-5 "
    "og vurder om det er usikkerhet om fortsatt drift.": (
        "Total equity is zero or negative. Remember the board's duty to act under Section "
        "3-5 of the Private Limited Liability Companies Act and assess whether there is "
        "going-concern uncertainty."
    ),
    "Innsending av årsregnskap til Altinn er ikke satt opp i denne installasjonen "
    "(ALTINN_AARSREGNSKAP_APP_URL mangler).": (
        "Annual accounts submission to Altinn is not configured in this deployment "
        "(ALTINN_AARSREGNSKAP_APP_URL is missing)."
    ),
    "Du må bekrefte at årsregnskapet og notene er kontrollert før innsending.": (
        "You must confirm that the annual accounts and notes have been reviewed before submission."
    ),
    "Regnskapet eller utkastet har endret seg siden tallene ble vist. Last siden på nytt "
    "og kontroller tallene før innsending.": (
        "The accounts or draft have changed since these figures were shown. Reload the page "
        "and review the figures before submitting."
    ),
}

PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"^Myntos sender årsregnskap for AS og ASA\. Selskapet er registrert som "
            r"ukjent organisasjonsform\.$"
        ),
        "Myntos submits annual accounts for AS and ASA companies. This company has an "
        "unknown legal form.",
    ),
    (
        re.compile(
            r"^Myntos sender årsregnskap for AS og ASA\. Selskapet er registrert som (.+)\.$"
        ),
        r"Myntos submits annual accounts for AS and ASA companies. This company is "
        r"registered as \1.",
    ),
    (
        re.compile(
            r"^Regnskapsåret (\d{4}) er ikke avsluttet ennå\. Fullfør årsavslutningen på "
            r"Årsavslutning-siden før årsregnskapet sendes til Regnskapsregisteret\.$"
        ),
        r"Financial year \1 has not been closed yet. Complete year-end closing on the "
        r"Year-end closing page before submitting annual accounts to the Register of "
        r"Company Accounts.",
    ),
    (
        re.compile(
            r"^Regnskapsperioden slutter (\d{2}\.\d{2}\.\d{4}), som er fram i tid\. "
            r"Brønnøysundregistrene godtar ikke sluttdato fram i tid\.$"
        ),
        r"The accounting period ends on \1, which is in the future. The Brønnøysund "
        r"Register Centre does not accept a future end date.",
    ),
    (
        re.compile(
            r"^Sum eiendeler \(([^)]+) kr\) stemmer ikke med sum egenkapital og gjeld "
            r"\(([^)]+) kr\)\. Differanse: ([^.]+) kr\.$"
        ),
        r"Total assets (\1 NOK) do not match total equity and liabilities (\2 NOK). "
        r"Difference: \3 NOK.",
    ),
    (
        re.compile(r"^Regnskapet for (\d{4}) har ingen bokførte tall ennå\.$"),
        r"The accounts for \1 have no posted figures yet.",
    ),
    (
        re.compile(
            r"^Fastsettelsesdato \((\d{2}\.\d{2}\.\d{4})\) kan ikke være før "
            r"regnskapsårets slutt \((\d{2}\.\d{2}\.\d{4})\)\.$"
        ),
        r"The approval date (\1) cannot be earlier than the end of the financial year (\2).",
    ),
    (
        re.compile(
            r"^Aksjekapital i balansen er ([^.]+) kr\. Et AS har lovpålagt minstekrav på "
            r"30 000 kr i aksjekapital \(aksjeloven § 3-1\)\.$"
        ),
        r"Share capital on the balance sheet is \1 NOK. An AS has a statutory minimum "
        r"share capital requirement of NOK 30,000 (Private Limited Liability Companies "
        r"Act Section 3-1).",
    ),
    (
        re.compile(
            r"^Aksjekapital i balansen er ([^.]+) kr\. Et ASA har lovpålagt minstekrav på "
            r"1 000 000 kr i aksjekapital\.$"
        ),
        r"Share capital on the balance sheet is \1 NOK. An ASA has a statutory minimum "
        r"share capital requirement of NOK 1,000,000.",
    ),
    (
        re.compile(
            r"^Det finnes ingen tall for (\d{4}) i Myntos\. Hvis selskapet eksisterte i "
            r"(\d{4}), kan du hente fjorårstall fra Brønnøysundregistrene, importere XML "
            r"eller CSV, eller fylle inn sammenligningstall manuelt før innsending "
            r"\(regnskapsloven § 6-6\)\.$"
        ),
        r"There are no figures for \1 in Myntos. If the company existed in \2, you can "
        r"fetch prior-year figures from the Brønnøysund Register Centre, import XML or CSV, "
        r"or enter comparative figures manually before submitting (Accounting Act "
        r"Section 6-6).",
    ),
    (
        re.compile(r"^Årsregnskapet har feil som må rettes før innsending: (.+)$"),
        r"The annual accounts have errors that must be fixed before submission: \1",
    ),
)
