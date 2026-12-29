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
    # Wave 15 (#523 #35): aarsregnskap schema validation messages
    "egendefinerte_noter må være en liste": "Custom notes must be a list.",
    "hver egendefinert note må være et objekt": "Each custom note must be an object.",
    # Wave 15 (#562): RR-0002 prior-import & XSD numeric limit errors/findings
    "RR-0002-filen inneholder et beløp utenfor gyldig tallområde.": (
        "The RR-0002 file contains an amount outside the valid numeric range."
    ),
    (
        "En eller flere regnskapslinjer overstiger Brønnøysundregistrenes maksgrense "
        "på 15 siffer (999 999 999 999 999) i RR-0002-U."
    ): (
        "One or more financial statement lines exceed the Brønnøysund Register Centre "
        "maximum of 15 digits (999,999,999,999,999) in RR-0002-U."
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
        re.compile(
            r"^Sum overføringer og disponeringer \(([^)]+) kr\) stemmer ikke med "
            r"årsresultatet \(([^)]+) kr\)\. Differanse: (.+?) kr\.$"
        ),
        r"Total transfers and allocations (\1 NOK) do not match the profit/loss for the "
        r"year (\2 NOK). Difference: \3 NOK.",
    ),
    *(
        (
            re.compile(
                rf"^Noteteksten for {re.escape(nb_label)} er (\d+) tegn, men "
                r"Brønnøysundregistrene tillater maks (\d+) tegn\. "
                r"Forkort teksten før innsending\.$"
            ),
            f"The note text for {en_label} is \\1 characters, but the Brønnøysund Register "
            "Centre allows at most \\2 characters. Shorten the text before submitting.",
        )
        for nb_label, en_label in (
            ("Note 1 (regnskapsprinsipper)", "Note 1 (accounting principles)"),
            ("Note 1 (usikkerhet om fortsatt drift)", "Note 1 (going-concern uncertainty)"),
            ("Note 2 (lønnskostnader)", "Note 2 (payroll expenses)"),
            ("Note 3 (aksjekapital og aksjonærer)", "Note 3 (share capital and shareholders)"),
            ("Note 4 (anleggsmidler)", "Note 4 (fixed assets)"),
            ("Note 7 (gjeld og sikkerhetsstillelse)", "Note 7 (liabilities and collateral)"),
            ("Note 7 (lån til ledende personer)", "Note 7 (loans to senior executives)"),
            (
                "Note 5-8 (skatt, egenkapital og tilleggsnoter)",
                "Note 5-8 (tax, equity, and additional notes)",
            ),
            ("Note 7 (hovedvilkår lån til styret)", "Note 7 (key terms for board loans)"),
            (
                "Note 7 (hovedvilkår lån til daglig leder)",
                "Note 7 (key terms for CEO loan)",
            ),
        )
    ),
    (
        re.compile(
            r"^Noteteksten for (.+?) er (\d+) tegn, men Brønnøysundregistrene tillater "
            r"maks (\d+) tegn\. Forkort teksten før innsending\.$"
        ),
        r"The note text for \1 is \2 characters, but the Brønnøysund Register Centre allows "
        r"at most \3 characters. Shorten the text before submitting.",
    ),
    (
        re.compile(r"^Årsregnskapet har feil som må rettes før innsending: (.+)$"),
        r"The annual accounts have errors that must be fixed before submission: \1",
    ),
    # Wave 15 (#523 #35): aarsregnskap/schemas.py Pydantic 422 validator messages
    (
        re.compile(r"^ugyldig boolsk verdi for (\S+)$"),
        r"Invalid boolean value for \1.",
    ),
    (
        re.compile(r"^ukjent notefelt: (.+)$"),
        r"Unknown note field: \1.",
    ),
    (
        re.compile(
            r"^(regnskapsprinsipper|usikkerhet_fortsatt_drift_tekst|otp_tekst|"
            r"lonnskostnad_fritekst|aksjekapital_tekst|anleggsmidler_fritekst|"
            r"gjeld_fritekst|laan_vilkaar_styret|laan_vilkaar_daglig_leder|"
            r"laan_fritekst|skatt_tekst|ytterligere_opplysninger) må være tekst$"
        ),
        r"\1 must be text.",
    ),
    (
        re.compile(
            r"^(regnskapsprinsipper|usikkerhet_fortsatt_drift_tekst|otp_tekst|"
            r"lonnskostnad_fritekst|aksjekapital_tekst|anleggsmidler_fritekst|"
            r"gjeld_fritekst|laan_vilkaar_styret|laan_vilkaar_daglig_leder|"
            r"laan_fritekst|skatt_tekst|ytterligere_opplysninger) kan være høyst (\d+) tegn$"
        ),
        r"\1 can be at most \2 characters.",
    ),
    (
        re.compile(r"^du kan ha høyst (\d+) egendefinerte noter$"),
        r"You can have at most \1 custom notes.",
    ),
    (
        re.compile(r"^tittel på egendefinert note kan være høyst (\d+) tegn$"),
        r"Custom note title can be at most \1 characters.",
    ),
    (
        re.compile(r"^tekst i egendefinert note kan være høyst (\d+) tegn$"),
        r"Custom note text can be at most \1 characters.",
    ),
    # Wave 15 (#562): RR-0002 prior-import & XSD numeric bounds
    (
        re.compile(
            r"^RR-0002-filen er oppgitt i (.+?), men Myntos støtter bare import av "
            r"årsregnskap i NOK\.$"
        ),
        r"The RR-0002 file is denominated in \1, but Myntos only supports importing "
        r"annual accounts in NOK.",
    ),
    (
        re.compile(r"^Ukjent valør «([^»]+)» i RR-0002-filen \(forventet H, T eller M\)\.$"),
        r"Unknown unit scale '\1' in the RR-0002 file (expected H, T, or M).",
    ),
    (
        re.compile(r"^sammenligningstall for (\S+) overstiger maksgrense på 15 siffer\.?$"),
        r"Comparative figure for \1 exceeds the 15-digit limit.",
    ),
    (
        re.compile(r"^beløp for (\S+) overstiger maksgrense på 15 siffer\.?$"),
        r"Amount for \1 exceeds the 15-digit limit.",
    ),
    (
        re.compile(r"^verdi for (\S+) overstiger maks 9 siffer \(inntil 2 desimaler\)\.?$"),
        r"Value for \1 exceeds the maximum of 9 digits (up to 2 decimal places).",
    ),
    *(
        (
            re.compile(
                rf"^{re.escape(nb_label)} \(([^)]+)\) overstiger "
                r"Brønnøysundregistrenes grense på maks 9 siffer "
                r"\(med inntil 2 desimaler\) i RR-0002-U\.$"
            ),
            f"{en_label} (\\1) exceeds the Brønnøysund Register Centre limit of at most "
            "9 digits (with up to 2 decimal places) in RR-0002-U.",
        )
        for nb_label, en_label in (
            ("Antall årsverk", "Full-time equivalents (FTEs)"),
            ("Rentesats lån til styret", "Interest rate on board loans"),
            ("Rentesats lån til daglig leder", "Interest rate on CEO loan"),
        )
    ),
    (
        re.compile(
            r"^(.+?) \(([^)]+)\) overstiger Brønnøysundregistrenes grense på maks "
            r"9 siffer \(med inntil 2 desimaler\) i RR-0002-U\.$"
        ),
        r"\1 (\2) exceeds the Brønnøysund Register Centre limit of at most 9 digits "
        r"(with up to 2 decimal places) in RR-0002-U.",
    ),
    *(
        (
            re.compile(
                rf"^{re.escape(nb_label)} \(([^)]+)\) overstiger "
                r"Brønnøysundregistrenes maksgrense på 15 siffer "
                r"\(999 999 999 999 999\) i RR-0002-U\.$"
            ),
            f"{en_label} (\\1) exceeds the Brønnøysund Register Centre maximum of 15 "
            "digits (999,999,999,999,999) in RR-0002-U.",
        )
        for nb_label, en_label in (
            ("Egne aksjer (antall)", "Treasury shares (count)"),
            ("Bundne bankinnskudd", "Restricted bank deposits"),
            ("Gjeld over fem år", "Debt maturing after five years"),
            ("Pantstillelser (gjeld)", "Pledged debt"),
            ("Pantsatte eiendeler (verdi)", "Pledged assets (value)"),
            ("Garantiforpliktelser", "Guarantee obligations"),
            ("Lån til styret", "Loans to the board"),
            ("Lån til daglig leder", "Loan to the CEO"),
            ("Sikkerhetsstillelse for styret", "Security provided for the board"),
            ("Sikkerhetsstillelse for daglig leder", "Security provided for the CEO"),
            ("Note 4 (varige driftsmidler)", "Note 4 (tangible fixed assets)"),
            ("Note 4 (immaterielle eiendeler)", "Note 4 (intangible assets)"),
            ("Note 2 (lønnskostnader)", "Note 2 (payroll expenses)"),
        )
    ),
    (
        re.compile(
            r"^(.+?) \(([^)]+)\) overstiger Brønnøysundregistrenes maksgrense på "
            r"15 siffer \(999 999 999 999 999\) i RR-0002-U\.$"
        ),
        r"\1 (\2) exceeds the Brønnøysund Register Centre maximum of 15 digits "
        r"(999,999,999,999,999) in RR-0002-U.",
    ),
)
