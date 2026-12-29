"""English texts for what comes from Skatteetaten: claims, payments and deadlines.

Covers the status sentences of Krav og betalinger and the Frister API, and the
tax check in the reconciliation report, which repeats the former.
"""

from __future__ import annotations

import re

SKATT_EXACT_EN: dict[str, str] = {
    # --- Krav og betalinger ---
    (
        "Skatteetatens Krav og betalinger API er i pilotperiode i produksjon og krever "
        "at selskapet har levert minst en melding via Myntos og godkjent Altinn-systembruker "
        "med tilgang til «Krav og betalinger hos Skatteetaten». Opplysningene vises kun for "
        "dette selskapet."
    ): (
        "Skatteetaten's claims and payments API is in a pilot period in production. It "
        "requires that the company has filed at least one report through Myntos and has "
        "approved an Altinn system user with access to “Krav og betalinger hos "
        "Skatteetaten”. The information is shown for this company only."
    ),
    (
        "Skatteetaten har skjermet noen av kravene for dette selskapet, så oversikten er ikke "
        "fullstendig. Se alle kravene hos Skatteetaten."
    ): (
        "Skatteetaten has withheld some of the claims for this company, so the overview is "
        "not complete. See all the claims at Skatteetaten."
    ),
    (
        "Myntos kunne ikke lese alle kravene fra Skatteetaten, så oversikten er ikke "
        "fullstendig. Se alle kravene hos Skatteetaten."
    ): (
        "Myntos could not read all the claims from Skatteetaten, so the overview is not "
        "complete. See all the claims at Skatteetaten."
    ),
    (
        "Skatteetaten svarte at deler av oversikten mangler akkurat nå. Det kan finnes krav som "
        "ikke står her. Prøv igjen senere."
    ): (
        "Skatteetaten answered that parts of the overview are missing right now. There may be "
        "claims that are not listed here. Try again later."
    ),
    "Åpne krav er hentet, men listen over betalinger er ikke fullstendig. Prøv igjen senere.": (
        "The open claims have been fetched, but the list of payments is not complete. Try "
        "again later."
    ),
    "Krav og betalinger fra Skatteetaten er ikke tilgjengelig i et testforetak.": (
        "Claims and payments from Skatteetaten are not available in a test company."
    ),
    (
        "Krav og betalinger fra Skatteetaten krever 9-sifret organisasjonsnummer og er ikke "
        "tilgjengelig for privatperson uten org.nr."
    ): (
        "Claims and payments from Skatteetaten require a 9-digit organisation number and are "
        "not available for a private person without one."
    ),
    "Krav og betalinger fra Skatteetaten er ikke satt opp i denne installasjonen.": (
        "Claims and payments from Skatteetaten are not set up in this installation."
    ),
    (
        "Selskapet har ikke en godkjent Altinn-systembruker med tilgang til «Krav og betalinger "
        "hos Skatteetaten» ennå. Opprett eller oppdater systembrukeren under Innstillinger for "
        "selskapet."
    ): (
        "The company does not have an approved Altinn system user with access to “Krav og "
        "betalinger hos Skatteetaten” yet. Create or update the system user under the "
        "company's Settings."
    ),
    (
        "Klarte ikke å hente tilgang fra Maskinporten for systembrukeren. Kontroller at "
        "systembrukeren fortsatt er aktiv i Altinn."
    ): (
        "Could not get access from Maskinporten for the system user. Check that the system "
        "user is still active in Altinn."
    ),
    (
        "Skatteetaten ga ikke tilgang til krav og betalinger for dette selskapet nå. Under "
        "Skatteetatens pilotperiode gjelder oppslag bare selskaper med innvilget tilgang og "
        "tidligere innrapportering via Myntos."
    ): (
        "Skatteetaten did not give access to claims and payments for this company now. During "
        "Skatteetaten's pilot period, lookups only work for companies that have been granted "
        "access and have filed through Myntos before."
    ),
    (
        "Skatteetaten kjente ikke igjen organisasjonsnummeret i oversikten over krav og "
        "betalinger. Det betyr ikke at selskapet er uten krav. Se kravene hos Skatteetaten."
    ): (
        "Skatteetaten did not recognise the organisation number in its overview of claims and "
        "payments. That does not mean that the company has no claims. See the claims at "
        "Skatteetaten."
    ),
    (
        "Klarte ikke å hente krav og betalinger fra Skatteetaten akkurat nå. Det betyr ikke at "
        "selskapet er uten krav. Prøv igjen senere."
    ): (
        "Could not fetch claims and payments from Skatteetaten right now. That does not mean "
        "that the company has no claims. Try again later."
    ),
    # --- Frister ---
    ("Privatperson uten organisasjonsnummer har ikke frister fra Skatteetatens virksomhets-API."): (
        "A private person without an organisation number has no deadlines in Skatteetaten's API "
        "for businesses."
    ),
    (
        "Skatteetatens Frister API er ikke satt opp i denne installasjonen. Viser beregnede "
        "lovpålagte frister."
    ): (
        "Skatteetaten's deadlines API is not set up in this installation. Showing the "
        "deadlines computed from the law."
    ),
    (
        "Selskapet mangler godkjent Altinn-systembruker med tilgang til «Frister hos "
        "Skatteetaten». Viser beregnede lovpålagte frister."
    ): (
        "The company does not have an approved Altinn system user with access to “Frister hos "
        "Skatteetaten”. Showing the deadlines computed from the law."
    ),
    (
        "Skatteetaten returnerte ingen egne frister for perioden. Viser beregnede lovpålagte "
        "frister."
    ): (
        "Skatteetaten returned no deadlines of its own for the period. Showing the deadlines "
        "computed from the law."
    ),
    (
        "Klarte ikke å hente tilgang fra Maskinporten for systembrukeren. Viser beregnede "
        "lovpålagte frister."
    ): (
        "Could not get access from Maskinporten for the system user. Showing the deadlines "
        "computed from the law."
    ),
    (
        "Skatteetaten ga ikke tilgang til Frister API for dette selskapet. Selskapet må ha "
        "levert minst en melding via Myntos og godkjent systembruker for «Frister hos "
        "Skatteetaten». Viser beregnede frister."
    ): (
        "Skatteetaten did not give access to the deadlines API for this company. The company "
        "must have filed at least one report through Myntos and approved a system user for "
        "“Frister hos Skatteetaten”. Showing computed deadlines."
    ),
    (
        "Klarte ikke å hente frister fra Skatteetaten akkurat nå. Viser beregnede lovpålagte "
        "frister."
    ): (
        "Could not fetch deadlines from Skatteetaten right now. Showing the deadlines computed "
        "from the law."
    ),
    (
        "Kommende frister er hentet fra Skatteetaten, men ikke listen over frister som er gått "
        "ut. Prøv igjen senere."
    ): (
        "Upcoming deadlines have been fetched from Skatteetaten, but not the list of deadlines "
        "that have passed. Try again later."
    ),
    (
        "Skatteetaten ga ikke alle fristene for skatt akkurat nå. Fristene som mangler, er "
        "beregnet etter loven."
    ): (
        "Skatteetaten did not give all the tax deadlines right now. The missing ones are "
        "computed from the law."
    ),
    (
        "Skatteetaten ga ikke alle fristene for mva akkurat nå. Fristene som mangler, er "
        "beregnet etter loven."
    ): (
        "Skatteetaten did not give all the VAT deadlines right now. The missing ones are "
        "computed from the law."
    ),
    (
        "Skatteetaten ga bare en del av fristene akkurat nå. Fristene som mangler, er beregnet "
        "etter loven."
    ): (
        "Skatteetaten gave only some of the deadlines right now. The missing ones are computed "
        "from the law."
    ),
    # --- The tax check in the reconciliation report ---
    (
        "Enkeltpersonforetak skal ikke ha saldo på 2500/2540. Privat skatt for ENK føres mot "
        "2060 Privatkonto."
    ): (
        "A sole proprietorship should have no balance on 2500/2540. The owner's private tax is "
        "posted to 2060 Private account."
    ),
    (
        "Enkeltpersonforetak fører ikke selskapsskatt på 2500/2540. Privat forskuddsskatt og "
        "restskatt føres mot 2060 Privatkonto."
    ): (
        "A sole proprietorship does not post corporate tax on 2500/2540. The owner's advance "
        "tax and residual tax are posted to 2060 Private account."
    ),
    # --- Aksjonærregisteroppgaven (RF-1086) validation errors (Wave 14 #453) ---
    "pålydende etter hendelsen må være et ikke-negativt tall": (
        "Par value after the event must be a non-negative number."
    ),
    "samlet beløp på hendelsen må være et ikke-negativt tall": (
        "Total event amount must be a non-negative number."
    ),
    "overkurs på hendelsen må være et ikke-negativt tall": (
        "Share premium on the event must be a non-negative number."
    ),
    "beløp per aksje må være et ikke-negativt tall": (
        "Amount per share must be a non-negative number."
    ),
    "beløp på hendelseslinjen må være et ikke-negativt tall": (
        "Amount on the event line must be a non-negative number."
    ),
    "innbetalt overkurs på hendelseslinjen må være et ikke-negativt tall": (
        "Paid-in share premium on the event line must be a non-negative number."
    ),
    "kildeskatt på hendelseslinjen må være et ikke-negativt tall": (
        "Withholding tax on the event line must be a non-negative number."
    ),
    "inngående innbetalt aksjekapital må være et gyldig tall": (
        "Opening paid-in share capital must be a valid number."
    ),
    "antall aksjer på hendelsen kan ikke være negativt": (
        "Number of shares on the event cannot be negative."
    ),
    "antall aksjer på en hendelseslinje må være minst 1": (
        "Number of shares on an event line must be at least 1."
    ),
    # --- MVA, skatt_ekstra & Skatteetaten validation errors (Wave 14 #462) ---
    "beløpet er for lite til å inneholde mva": ("The amount is too small to include VAT."),
    "Mva-meldingen mangler organisasjonsnummer og kan ikke importeres.": (
        "The VAT return is missing an organisation number and cannot be imported."
    ),
    "et upostert bilag kan ikke inngå i oppgjøret": (
        "An unposted voucher cannot be included in the settlement."
    ),
    "oppløsningsmelding til Brønnøysund (aksjeloven § 16-4) må registreres før slettemelding": (
        "A notice of dissolution to the Brønnøysund Register Centre "
        "(Limited Liability Companies Act Section 16-4) must be registered before "
        "the strike-off notice."
    ),
    "fangstmengde (kg) overstiger maksgrensen": ("Catch quantity (kg) exceeds the maximum limit."),
    "kan bare registrere mengde på et bokført bilag": (
        "Quantity can only be registered on a posted voucher."
    ),
    "mengde overstiger maksgrensen": "Quantity exceeds the maximum limit.",
    "produktnavn kan være maks 255 tegn": "Product name can be at most 255 characters.",
    "produktnummer kan være maks 64 tegn": "Product number can be at most 64 characters.",
    "enhet kan være maks 16 tegn": "Unit can be at most 16 characters.",
    (
        "oppgitt mva-beløp stemmer ikke med en gyldig norsk mva-sats "
        "(25 %, 15 %, 12 % eller 11,11 %); oppgi mva-kode eksplisitt "
        "(eller 0 hvis uten fradrag)"
    ): (
        "The specified VAT amount does not match a valid Norwegian VAT rate "
        "(25%, 15%, 12%, or 11.11%); specify the VAT code explicitly "
        "(or 0 if non-deductible)."
    ),
    "MVA-meldingen fra Skatteetaten tilhører et annet organisasjonsnummer.": (
        "The VAT return from the Tax Administration belongs to another organisation number."
    ),
    "MVA-meldingen fra Skatteetaten var for stor.": (
        "The VAT return from the Tax Administration was too large."
    ),
    "Svaret fra Skatteetaten ved innsending av a-melding var for stort.": (
        "The response from the Tax Administration when submitting the a-melding was too large."
    ),
    "Tilbakemeldingen (A03) fra Skatteetaten var for stor.": (
        "The feedback report (A03) from the Tax Administration was too large."
    ),
    "Avstemmingsrapporten (A07) fra Skatteetaten var for stor.": (
        "The reconciliation report (A07) from the Tax Administration was too large."
    ),
    # --- Wave 15 (#546: parties_csv & sales_invoices length limits) ---
    "navn kan være maks 255 tegn": "Name can be at most 255 characters.",
    "partnummer kan være maks 64 tegn": "Party number can be at most 64 characters.",
    "adresse kan være maks 255 tegn": "Address can be at most 255 characters.",
    "postnummer kan være maks 16 tegn": "Postal code can be at most 16 characters.",
    "poststed kan være maks 128 tegn": "City can be at most 128 characters.",
    "poststedet er lengre enn 128 tegn": "City exceeds 128 characters.",
    "postnummeret er lengre enn 16 tegn": "Postal code exceeds 16 characters.",
    "leveringsstedet er lengre enn 255 tegn": "Delivery place exceeds 255 characters.",
    # --- Wave 15 (#554: domain/mva/elsewhere & integrations/skatteetaten) ---
    "dette mva-oppgjørsbilaget er allerede koblet til en annen termin": (
        "This VAT settlement voucher is already linked to another period."
    ),
    "terminen passer ikke med selskapets terminlengde for mva": (
        "The period does not match the company's VAT period length."
    ),
    "Svaret fra Skatteetatens MVA-register API var for stort.": (
        "The response from Skatteetaten's VAT register API was too large."
    ),
    "Svaret fra Skatteetatens API for MVA innsendingsstatus var for stort.": (
        "The response from Skatteetaten's VAT submission status API was too large."
    ),
    "Svaret fra Skatteetatens Frister API var for stort.": (
        "The response from Skatteetaten's deadlines API was too large."
    ),
    "Svaret fra Skatteetatens tjeneste for krav og betalinger var for stort.": (
        "The response from Skatteetaten's tax claims and payments service was too large."
    ),
    "Svaret fra Skatteetatens tjeneste for skattekort var for stort.": (
        "The response from Skatteetaten's tax card service was too large."
    ),
    "Svaret fra Skatteetatens tjeneste for aksjonærregisteroppgaven var for stort.": (
        "The response from Skatteetaten's shareholder register service was too large."
    ),
    "Prefill-svaret fra Skatteetaten var for stort.": (
        "The prefill response from Skatteetaten was too large."
    ),
    "Skattekort-svaret fra Skatteetaten tilhører et annet organisasjonsnummer.": (
        "The tax card response from Skatteetaten belongs to another organisation number."
    ),
    "Avstemmingsrapporten (A07) fra Skatteetaten tilhører et annet organisasjonsnummer.": (
        "The reconciliation report (A07) from Skatteetaten belongs to another organisation number."
    ),
    "Svaret fra Skatteetatens MVA-register API tilhører et annet organisasjonsnummer.": (
        "The response from Skatteetaten's VAT register API belongs to another organisation number."
    ),
    (
        "Svaret fra Skatteetatens API for MVA innsendingsstatus tilhører et annet "
        "organisasjonsnummer."
    ): (
        "The response from Skatteetaten's VAT submission status API belongs to another "
        "organisation number."
    ),
    # --- Wave 15 (#562: aksjonaer RF-1086 prefill & import validation) ---
    "inngående aksjer, pålydende, aksjekapital og overkurs kan ikke være negative": (
        "Opening shares, par value, share capital, and share premium cannot be negative."
    ),
    "ugyldig fødselsnummer i RF-1086-importen": (
        "Invalid national identity number in the RF-1086 import."
    ),
    "ugyldig utenlandsk aksjonær-ID i RF-1086-importen": (
        "Invalid foreign shareholder ID in the RF-1086 import."
    ),
    "Ugyldig fødselsnummer i RF-1086-filen (forventet 11 siffer).": (
        "Invalid national identity number in the RF-1086 file (expected 11 digits)."
    ),
    "Inngående antall aksjer i RF-1086-filen kan ikke være negativt.": (
        "Opening number of shares in the RF-1086 file cannot be negative."
    ),
    "Inngående pålydende i RF-1086-filen kan ikke være negativt.": (
        "Opening par value in the RF-1086 file cannot be negative."
    ),
    "Inngående aksjekapital i RF-1086-filen kan ikke være negativt.": (
        "Opening share capital in the RF-1086 file cannot be negative."
    ),
    "Inngående overkurs i RF-1086-filen kan ikke være negativt.": (
        "Opening share premium in the RF-1086 file cannot be negative."
    ),
    "Ugyldig landkode i RF-1086-filen (forventet to bokstaver, f.eks. NO).": (
        "Invalid country code in the RF-1086 file (expected two letters, e.g. NO)."
    ),
    "Ugyldig utenlandsk aksjonær-ID i RF-1086-filen (maks 12 tegn).": (
        "Invalid foreign shareholder ID in the RF-1086 file (maximum 12 characters)."
    ),
    # --- Audit pass-2: MVA, Skattemelding & skatt_ekstra exact errors ---
    "mva-beløpet må være lavere enn opprinnelig kjøpsbeløp": (
        "The VAT amount must be lower than the original purchase amount."
    ),
    "det lagrede skattemeldingsdokumentet er ikke lesbart": (
        "The stored tax return document is not readable."
    ),
}

_KR = r"(-?[\d ]+,\d{2} kr)"
_DATED = r"(?: Kravene er slik de står i dag, ikke per (\d{2}\.\d{2}\.\d{4})\.)"
_DATED_EN = " The claims are as they stand today, not as of \\{}."


def _with_date(pattern: str, english: str, group: int) -> tuple[tuple[re.Pattern[str], str], ...]:
    """The sentence as it stands, and with the note that claims are only known for today."""
    return (
        (re.compile(f"^{pattern}$"), english),
        (re.compile(f"^{pattern}{_DATED}$"), english + _DATED_EN.format(group)),
    )


SKATT_PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    *_with_date(
        rf"Skatteetaten viser forfalte krav på {_KR} "
        r"\(inkluderer eventuelle mva- og avgiftskrav\)\.",
        r"Skatteetaten shows overdue claims of \1 (including any VAT and duty claims).",
        2,
    ),
    *_with_date(
        rf"Skatteetaten viser forfalte krav på {_KR} \(utestående totalt {_KR}\)\.",
        r"Skatteetaten shows overdue claims of \1 (total outstanding \2).",
        3,
    ),
    *_with_date(
        r"Ingen selskapsskatt på 2500/2540 \(ENK\), og Skatteetaten viser ingen forfalte krav\.",
        r"No corporate tax on 2500/2540 (sole proprietorship), and Skatteetaten shows no "
        r"overdue claims.",
        1,
    ),
    *_with_date(
        rf"Hovedbok viser 2500: {_KR}, 2540: {_KR}\. "
        rf"Skatteetaten viser {_KR} netto uten forfalte krav\.",
        r"The general ledger shows 2500: \1, 2540: \2. Skatteetaten shows \3 net with no "
        r"overdue claims.",
        4,
    ),
    (
        re.compile(
            rf"^Konto 2540 Forskuddsskatt har negativ saldo \({_KR}\)\. "
            r"Kontroller om forskuddsskatt er avregnet dobbelt\.$"
        ),
        r"Account 2540 Advance tax has a negative balance (\1). Check whether advance tax has "
        r"been settled twice.",
    ),
    (
        re.compile(
            rf"^Saldo per (\d{{2}}\.\d{{2}}\.\d{{4}}): 2500 {_KR}, 2540 {_KR} \(netto {_KR}\)\. "
            r"Aktiver oppslag mot Skatteetaten eller føring av skatteoppgjør ved behov\.$"
        ),
        r"Balance as of \1: 2500 \2, 2540 \3 (net \4). Turn on the lookup at Skatteetaten or "
        r"post the tax settlement when needed.",
    ),
    # --- Aksjonærregisteroppgaven (RF-1086) validation errors & findings (Wave 14 #453) ---
    (
        re.compile(r"^hendelsestypen «([^»]+)» støtter ikke undertype \((.+?)\)$"),
        r"Event type '\1' does not support a subtype (\2).",
    ),
    (
        re.compile(
            r"^ugyldig undertype «([^»]+)» for hendelsestypen «([^»]+)» "
            r"\(tillatte verdier: (.+?)\)$"
        ),
        r"Invalid subtype '\1' for event type '\2' (allowed values: \3).",
    ),
    (
        re.compile(
            r"^Hendelsen (\S+) har en ugyldig undertype \(«([^»]+)»\) for typen «([^»]+)»\.$"
        ),
        r"Event on \1 has an invalid subtype ('\2') for type '\3'.",
    ),
    (
        re.compile(
            r"^Hendelsen (\S+) inneholder negative eller ugyldige beløp eller aksjeantall\.$"
        ),
        r"Event on \1 contains negative or invalid amounts or share counts.",
    ),
    (
        re.compile(
            r"^Hendelsen (\S+) har en aksjonærlinje uten positivt antall aksjer "
            r"\(minst 1 aksje kreves\)\.$"
        ),
        r"Event on \1 has a shareholder line without a positive share count "
        r"(at least 1 share is required).",
    ),
    (
        re.compile(r"^Kapitalforhøyelsen (\S+) må ha et beløp større enn 0\.$"),
        r"The share capital increase on \1 must have an amount greater than 0.",
    ),
    (
        re.compile(
            r"^Kapitalforhøyelsen (\S+) har samlet beløp (-?[0-9.,\u00a0 ]+) kr, men summen på "
            r"aksjonærlinjene er (-?[0-9.,\u00a0 ]+) kr\.$"
        ),
        r"The share capital increase on \1 has total amount \2 NOK, but the sum across "
        r"shareholder lines is \3 NOK.",
    ),
    (
        re.compile(
            r"^Kapitalforhøyelsen (\S+) har samlet overkurs (-?[0-9.,\u00a0 ]+) kr, men summen på "
            r"aksjonærlinjene er (-?[0-9.,\u00a0 ]+) kr\.$"
        ),
        r"The share capital increase on \1 has total share premium \2 NOK, but the sum "
        r"across shareholder lines is \3 NOK.",
    ),
    (
        re.compile(r"^Kapitalnedsettelsen (\S+) må ha et beløp større enn 0\.$"),
        r"The share capital reduction on \1 must have an amount greater than 0.",
    ),
    (
        re.compile(
            r"^Kapitalnedsettelsen (\S+) har samlet beløp (-?[0-9.,\u00a0 ]+) kr, men summen på "
            r"aksjonærlinjene er (-?[0-9.,\u00a0 ]+) kr\.$"
        ),
        r"The share capital reduction on \1 has total amount \2 NOK, but the sum across "
        r"shareholder lines is \3 NOK.",
    ),
    # --- MVA & skatt_ekstra parameterized errors & findings (Wave 14 #462) ---
    (
        re.compile(r"^[Kk]ontoplanen har ingen konto (\S+)\.?$"),
        r"The chart of accounts has no account \1.",
    ),
    (
        re.compile(
            r"^[Kk]onto (\S+) er deaktivert\. Aktiver den i kontoplanen, eller velg en annen\.?$"
        ),
        r"Account \1 is deactivated. Reactivate it in the chart of accounts, or choose "
        r"another account.",
    ),
    (
        re.compile(r"^[Bb]ilag (.+?) fra journal (.+?) kan ikke inngå i oppgjøret\.?$"),
        r"Voucher \1 from journal \2 cannot be included in the settlement.",
    ),
    (
        re.compile(r"^[Mm]va-oppgjørsbilag (.+?) kan ikke inngå i oppgjøret\.?$"),
        r"VAT settlement voucher \1 cannot be included in the settlement.",
    ),
    (
        re.compile(
            r"^[Bb]ilag (.+?) er allerede bokført med mva og kan ikke inngå i "
            r"tilbakegående avgiftsoppgjør\.?$"
        ),
        r"Voucher \1 is already posted with VAT and cannot be included in a "
        r"retroactive VAT claim.",
    ),
    (
        re.compile(
            r"^[Ff]ilen har flere enn ([\d\s\u00a0]+) rader, som overstiger "
            r"maksgrensen per import\.?$"
        ),
        r"The file has more than \1 rows, which exceeds the maximum limit per import.",
    ),
    (
        re.compile(r"^Kreditorfristen løper ut i dag \((\d{2}\.\d{2}\.\d{4})\)\.$"),
        r"The creditor notice period expires today (\1).",
    ),
    (
        re.compile(
            r"^[Ss]lettemelding til Brønnøysund kan ikke sendes før etter "
            r"kreditorfristen \((\d{2}\.\d{2}\.\d{4}), 6 uker etter kunngjort "
            r"oppløsningsmelding\)\.?$"
        ),
        r"The strike-off notice to the Brønnøysund Register Centre cannot be filed until "
        r"after the creditor notice period (\1, 6 weeks after the published notice of "
        r"dissolution).",
    ),
    (
        re.compile(r"^[Kk]onto (\S+) krever at motpart oppgis\.?$"),
        r"Account \1 requires a counterparty to be specified.",
    ),
    (
        re.compile(r"^[Ss]elskapet er ikke mva-registrert og kan ikke bruke mva-kode (.+?)\.?$"),
        r"The company is not VAT-registered and cannot use VAT code \1.",
    ),
    (
        re.compile(
            r"^[Mm]va-beløpet \((-?\d+(?:\.\d+)?)\) må være lavere enn "
            r"totalbeløpet \((-?\d+(?:\.\d+)?)\)\.?$"
        ),
        r"The VAT amount (\1) must be less than the total amount (\2).",
    ),
    (
        re.compile(
            r"^[Oo]ppgitt mva-beløp \(([^)]+)\) overstiger mva-satsen for mva-kode (\S+)\.?$"
        ),
        r"The specified VAT amount (\1) exceeds the VAT rate for VAT code \2.",
    ),
    (
        re.compile(
            r"^[Oo]ppgitt mva-beløp \(([^)]+)\) stemmer ikke med mva-kode (\S+) "
            r"for ubetalt leverandørfaktura\.?$"
        ),
        r"The specified VAT amount (\1) does not match VAT code \2 for an unpaid "
        r"supplier invoice.",
    ),
    # --- Wave 15 (#546: skatt_ekstra reverse-charge, invoice group & avvikling) ---
    (
        re.compile(
            r"^[Ss]elskapet var ikke mva-registrert (\d{4}-\d{2}-\d{2}) og har ikke "
            r"fradragsrett for omvendt avgiftsplikt \(mva-kode (\d+)\); "
            r"bruk kode (\d+) uten fradragsrett\.?$"
        ),
        r"The company was not VAT-registered on \1 and cannot deduct reverse-charge VAT "
        r"(VAT code \2); use non-deductible code \3 instead.",
    ),
    *(
        (
            re.compile(
                rf"^[Ff]akturanummer ((?>(?:(?! har ulike ).)+)) har ulike {re.escape(nb_field)} "
                r"på ulike rader \(((?>(?:(?! / ).)+)) / ([^)]+)\)\.?$"
            ),
            f"Invoice number \\1 has differing {en_field} across rows (\\2 / \\3).",
        )
        for nb_field, en_field in (
            ("organisasjonsnumre", "organisation numbers"),
            ("valutaer", "currencies"),
            ("fakturadatoer", "invoice dates"),
            ("leveringsdatoer", "delivery dates"),
            ("forfallsdatoer", "due dates"),
            ("betalingsdatoer", "payment dates"),
            ("valutakurser", "exchange rates"),
            ("kundenavn", "customer names"),
        )
    ),
    (
        re.compile(r"^Gjelder kun aksjeselskap \(AS/ASA\), ikke (.+?)\.$"),
        r"Only applies to limited companies (AS/ASA), not \1.",
    ),
    # --- Wave 15 (#562: aksjonaer validation & compute findings) ---
    (
        re.compile(
            r"^Utbyttet (\S+) kan ikke tildeles egne aksjer \(«([^»]+)»\)\. "
            r"Selskapets egne aksjer gir ikke rett til utbytte "
            r"\(aksjeloven § 8-1 / § 9-2\)\.$"
        ),
        r"The dividend on \1 cannot be allocated to treasury shares ('\2'). "
        r"The company's own shares do not carry dividend rights "
        r"(Limited Liability Companies Act Sections 8-1 / 9-2).",
    ),
    (
        re.compile(
            r"^Aksjesplitten (\S+) har (\d+) nye aksjer, men (\d+) fordelt på aksjonærene\.$"
        ),
        r"The share split on \1 has \2 new shares, but \3 allocated across shareholders.",
    ),
    (
        re.compile(
            r"^Aksjespleisen (\S+) har (\d+) slettede aksjer, men (\d+) fordelt på aksjonærene\.$"
        ),
        r"The reverse share split on \1 has \2 cancelled shares, but \3 allocated "
        r"across shareholders.",
    ),
    (
        re.compile(
            r"^Fondsemisjonen (\S+) har (\d+) nye aksjer, men (\d+) fordelt på aksjonærene\.$"
        ),
        r"The bonus issue on \1 has \2 new shares, but \3 allocated across shareholders.",
    ),
    (
        re.compile(r"^Fondsemisjonen (\S+) må ha et beløp større enn 0\.$"),
        r"The bonus issue on \1 must have an amount greater than 0.",
    ),
    (
        re.compile(r"^Likvidasjonen (\S+) må ha slettede aksjer fordelt på aksjonærene\.$"),
        r"The liquidation on \1 must have cancelled shares allocated across shareholders.",
    ),
    (
        re.compile(
            r"^Likvidasjonen (\S+) har (\d+) slettede aksjer, men (\d+) fordelt på aksjonærene\.$"
        ),
        r"The liquidation on \1 has \2 cancelled shares, but \3 allocated across shareholders.",
    ),
    (
        re.compile(
            r"^Hendelsen (\S+) sletter (\d+) aksjer, men aksjeklassen har bare (\d+) aksjer\.$"
        ),
        r"The event on \1 cancels \2 shares, but the share class only has \3 shares.",
    ),
    (
        re.compile(
            r"^Full likvidasjon (\S+) må slette samtlige (\d+) aksjer i aksjeklassen "
            r"\(oppgitt (\d+) samlet, (\d+) på aksjonærene\)\.$"
        ),
        r"Full liquidation on \1 must cancel all \2 shares in the share class "
        r"(stated \3 total, \4 across shareholders).",
    ),
    (
        re.compile(
            r"^Kapitalnedsettelsen (\S+) \((.+?) kr\) overstiger aksjekapitalen i "
            r"aksjeklassen \((.+?) kr\)\.$"
        ),
        r"The share capital reduction on \1 (\2 NOK) exceeds the share capital in the "
        r"share class (\3 NOK).",
    ),
    # --- Audit pass-2: MVA, Skattemelding & skatt_ekstra patterns ---
    (
        re.compile(
            r"^[Bb]ilag (.+?) har ingen kostnads- eller eiendelslinjer som kan inngå i "
            r"tilbakegående avgiftsoppgjør\.?$"
        ),
        r"Voucher \1 has no expense or asset lines eligible for retroactive input VAT deduction.",
    ),
    (
        re.compile(r"^Mva-meldingen inneholder for mange linjer \(maks (\d+)\)\.$"),
        r"The VAT return contains too many lines (max \1).",
    ),
    (
        re.compile(r"^ZIP-arkivet inneholder mer enn (\d+) oppføringer\.$"),
        r"The ZIP archive contains more than \1 entries.",
    ),
    (
        re.compile(r"^ZIP-arkivet inneholder for mange filer \(maks (\d+) oppføringer\)$"),
        r"The ZIP archive contains too many files (max \1 entries).",
    ),
    (
        re.compile(r"^ugyldig dato for oppløsningsvedtak: (\d{4}-\d{2}-\d{2})$"),
        r"Invalid dissolution resolution date: \1.",
    ),
    (
        re.compile(r"^ugyldig dato for oppløsningsmelding: (\d{4}-\d{2}-\d{2})$"),
        r"Invalid notice of dissolution date: \1.",
    ),
    (
        re.compile(r"^ugyldig dato for slettemelding: (\d{4}-\d{2}-\d{2})$"),
        r"Invalid strike-off notice date: \1.",
    ),
    (
        re.compile(r"^rad (\d+): beløpet er for stort$"),
        r"Row \1: the amount is too large.",
    ),
    (
        re.compile(r"^ugyldig regnskapsår: (-?\d+)$"),
        r"Invalid financial year: \1.",
    ),
    (
        re.compile(r"^[Kk]onto (\S+) er deaktivert i kontoplanen\.?$"),
        r"Account \1 is deactivated in the chart of accounts.",
    ),
)
