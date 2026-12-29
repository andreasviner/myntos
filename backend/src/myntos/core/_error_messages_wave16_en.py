"""Wave 16 English error, warning, and status message translations."""

from __future__ import annotations

import re

WAVE16_EXTRA_EXACT_EN: dict[str, str] = {
    # --- Wave 16 #20: attestering owner-rule guards ---
    "bare eier kan opprette, endre eller slette attesteringsregler som krever eier": (
        "Only an owner can create, edit, or delete approval rules that require an owner."
    ),
    "bare eier kan sette høyere eller lik prioritet som en aktiv eier-regel": (
        "Only an owner can set higher or equal priority than an active owner approval rule."
    ),
    # --- Wave 16 #1 / #5 / #53 / #54 (auth-sec) ---
    "OAuth-klienten er tilbakekalt": "The OAuth client has been revoked.",
    "desimaltallet er utenfor gyldig område": "The decimal value is outside the valid range.",
    "bokføre innkommende e-faktura med tilleggsvedlegg fra Mottatt e-post": (
        "Post an incoming e-invoice with extra attachments from Received email"
    ),
    # --- Wave 16 #63: Altinn Dialogporten status_melding ---
    (
        "Altinn Dialogporten krever 9-sifret organisasjonsnummer og er ikke tilgjengelig "
        "for privatperson uten org.nr."
    ): (
        "Altinn Dialogporten requires a 9-digit organisation number and is not available for "
        "private individuals without an organisation number."
    ),
    "Altinn Dialogporten er ikke satt opp i denne installasjonen.": (
        "Altinn Dialogporten is not configured in this deployment."
    ),
    (
        "Selskapet må ha en godkjent Altinn-systembruker for å hente meldinger og "
        "kvitteringer fra Altinn. Sett opp systembrukeren under Innstillinger for selskapet."
    ): (
        "The company must have an approved Altinn system user to fetch messages and receipts "
        "from Altinn. Set up the system user under Company settings."
    ),
    "Klarte ikke å hente meldinger fra Altinn Dialogporten akkurat nå.": (
        "Could not fetch messages from Altinn Dialogporten right now."
    ),
    # --- Wave 16 #643 (domain-core) ---
    "Innstillinger for automatisk bokføring ble endret underveis": (
        "Automatic posting settings were changed while processing."
    ),
    (
        "EHF-sendingen fikk et usikkert svar på grunn av en uventet feil under overføring "
        "(usikker levering). Spør kunden om fakturaen har kommet frem før eventuell ny utsending"
    ): (
        "The EHF transmission received an uncertain response due to an unexpected error during "
        "delivery (uncertain delivery). Ask the customer whether the invoice arrived before "
        "resending."
    ),
    # --- Wave 16 #650 (api-routes) ---
    "nøkkelen har ikke tilgang til å koble e-post fra Innboks til innkommende EHF": (
        "The key does not have access to link Inbox emails to incoming EHF invoices."
    ),
    "organisasjonsnummeret ble endret mens oppslaget mot Enhetsregisteret pågikk. Prøv igjen.": (
        "The organisation number changed while querying the Brønnøysund Register. Try again."
    ),
    (
        "en API-nøkkel kan ikke sette depositumskonto på leieforhold. "
        "Personen må legge inn kontonummer selv i Myntos."
    ): (
        "An API key cannot set the deposit account on a lease. "
        "The person must enter the account number themselves in Myntos."
    ),
    (
        "en API-nøkkel kan ikke endre depositumskonto på leieforhold. "
        "Personen må endre kontonummer selv i Myntos."
    ): (
        "An API key cannot change the deposit account on a lease. "
        "The person must change the account number themselves in Myntos."
    ),
    "nøkkelen er stoppet eller refresh_token er ugyldig": (
        "The key has been stopped or the refresh token is invalid."
    ),
    "bare publiserte vakter kan byttes": "Only published shifts can be swapped.",
    "refresh-tokenet er ugyldig, utløpt eller nøkkelen er stoppet": (
        "The refresh token is invalid or expired, or the key has been stopped."
    ),
    "Testforetak kan ikke sende fakturaer, tilbud eller purringer på e-post.": (
        "Test companies cannot send invoices, quotes, or reminders by email."
    ),
    "E-postutsending av dokumenter er aktiv og klar til bruk.": (
        "Email delivery of documents is active and ready to use."
    ),
    "Ikke gjenkjent format": "Unrecognised format",
    (
        "Samlet størrelse på PDF-filer i ett søk overstiger 250 MB. "
        "Last opp færre PDF-filer om gangen."
    ): (
        "Total size of PDF files in a single detection request exceeds 250 MB. "
        "Upload fewer PDF files at a time."
    ),
    # --- Wave 16 #651 (w16-hr-timer) ---
    "kan bare be om bytte på en publisert vakt": (
        "You can only request a swap for a published shift."
    ),
    "kan ikke godkjenne vaktbytte på en upublisert vakt": (
        "Cannot approve a shift swap for an unpublished shift."
    ),
    "NAV returnerte data for et annet organisasjonsnummer enn forespurt.": (
        "NAV returned data for a different organisation number than requested."
    ),
    "Ugyldig beløp i innsending til NAV.": "Invalid amount in submission to NAV.",
    # --- Wave 16 #661 (w16-mva-skatt) ---
    "Organisasjonsnummeret ble endret under synkronisering mot Altinn. Prøv igjen.": (
        "The organisation number changed during Altinn synchronisation. Try again."
    ),
    (
        "Mva-innstillingene (terminlengde eller meldingskategori) ble endret under "
        "synkronisering mot Altinn. Kjør synkroniseringen på nytt."
    ): (
        "VAT settings (period length or return category) changed during Altinn synchronisation. "
        "Run the synchronisation again."
    ),
    "opprinnelig kjøpsbeløp må være et gyldig beløp": (
        "Original purchase amount must be a valid amount."
    ),
    "opprinnelig kjøpsbeløp kan ikke være negativt": (
        "Original purchase amount cannot be negative."
    ),
    "opprinnelig kjøpsbeløp kan ha høyst to desimaler": (
        "Original purchase amount can have at most two decimal places."
    ),
    "opprinnelig kjøpsbeløp overstiger maksimalt tillatt beløp": (
        "Original purchase amount exceeds the maximum allowed amount."
    ),
    "konto 2400 krever en leverandør som motpart": (
        "Account 2400 requires a supplier as counterparty."
    ),
    "konto 1500 krever en kunde som motpart": ("Account 1500 requires a customer as counterparty."),
    # --- Wave 16 #664 (w16-filings) ---
    "Samlet inngående antall aksjer i RF-1086-filen overstiger maksgrense på 15 siffer.": (
        "Combined opening share count in the RF-1086 file exceeds the 15-digit limit."
    ),
    # --- Wave 16 #665 (w16-commerce) ---
    "EHF-sendingen pågår fortsatt. Vent noen minutter før du avklarer den manuelt.": (
        "The EHF transmission is still in progress. Wait a few minutes before settling it manually."
    ),
    "EHF-filen inneholder beløp som overskrider maks tillatt beløpsgrense": (
        "The EHF file contains amounts that exceed the maximum allowed amount limit."
    ),
    (
        "Forskuddstrekk for denne lønnskjøringen har allerede en fullført bankbetaling "
        "og kan ikke godkjennes på nytt i BankID."
    ): (
        "Withholding tax for this payroll run already has a completed bank payment and "
        "cannot be approved again with BankID."
    ),
    (
        "Lønnskjøringen har allerede en fullført bankbetaling for denne mottakeren "
        "og kan ikke godkjennes på nytt i BankID."
    ): (
        "This payroll run already has a completed bank payment for this recipient and "
        "cannot be approved again with BankID."
    ),
    (
        "Kansellering av den eksisterende betalingen krever bekreftelse i banken før "
        "ny valutakurs kan hentes."
    ): (
        "Cancelling the existing payment requires confirmation in the bank before a new "
        "exchange rate quote can be fetched."
    ),
    (
        "Betalingen har allerede startet BankID-godkjenning. Oppdater status eller "
        "kanseller betalingen før du henter ny valutakurs."
    ): (
        "This payment has already started BankID approval. Refresh its status or cancel "
        "it before fetching a new exchange rate quote."
    ),
    (
        "Fikk ikke kontakt med ZTL Payment for å kansellere eksisterende valutakurs. "
        "Kontroller status på betalingen før du prøver igjen."
    ): (
        "Could not reach ZTL Payment to cancel the existing exchange rate quote. "
        "Check the payment status before trying again."
    ),
    "Kansellering krever bekreftelse i banken før ny valutakurs kan hentes": (
        "Cancellation requires confirmation in the bank before a new exchange rate quote "
        "can be fetched."
    ),
    (
        "Kunne ikke bekrefte at den eksisterende betalingen er kansellert eller utløpt "
        "hos ZTL. Kontroller status før du henter ny valutakurs."
    ): (
        "Could not confirm that the existing payment is cancelled or expired at ZTL. "
        "Check its status before fetching a new exchange rate quote."
    ),
    # --- Wave 16 #667 (w16-assets) ---
    "rentefond og obligasjoner omfattes ikke av fritaksmetoden (skatteloven § 2-38)": (
        "Bond funds and bonds are not eligible for the exemption method (Tax Act § 2-38)."
    ),
    "kan ikke reversere et tidligere salg før senere salg på samme verdipapir er reversert": (
        "Cannot reverse an earlier sale before later sales on the same security are reversed."
    ),
    "ugyldig antall eller kurs i CSV-filen": "Invalid quantity or price in the CSV file.",
    "Kontrollskjemaet er allerede signert og kan ikke endres": (
        "The checklist is already signed and cannot be modified."
    ),
    "Kontrollskjemaet er allerede signert": "The checklist is already signed.",
    "beløpet er ugyldig eller for stort": "The amount is invalid or too large.",
    "Skattekostnaden må være et gyldig tall.": "Tax expense must be a valid number.",
    "Skattekostnaden er for stor.": "Tax expense is too large.",
    "Midlertidige forskjeller er ugyldig eller for stort.": (
        "Temporary differences is invalid or too large."
    ),
    # --- Wave 16 #668 (w16-identity-gov) ---
    "bare administrator eller eier kan endre attesteringsregler": (
        "Only administrators or owners can modify approval rules."
    ),
    "valgt godkjenner må ha rollen eier når regelen krever eier": (
        "The selected approver must have the owner role when the rule requires an owner."
    ),
    (
        "attesteringsreglene har blitt strengere etter innsending. "
        "Trekk tilbake og send inn dokumentet på nytt"
    ): (
        "The approval rules have become stricter since submission. "
        "Withdraw and resubmit the document."
    ),
    (
        "valgt godkjenner har ikke lenger tilgang til selskapet; "
        "bare eier kan godkjenne som reserve"
    ): (
        "The selected approver no longer has access to the company; "
        "only an owner can approve as fallback."
    ),
}

WAVE16_EXTRA_PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    # --- Wave 16 #643 (domain-core #208 accent normalization) & #658 (#114 budgets) ---
    (
        re.compile(
            r"^en linje kan ha bare en verdi for «(.+)»\. "
            r"Er beløpet delt mellom to, før det som to linjer$"
        ),
        r"A line can only have one value for '\1'. If the amount is split between two, "
        r"post it as two lines.",
    ),
    (
        re.compile(
            r"^(\d+) budsjett er knyttet til verdier i «(.+)», så den kan ikke slettes\. "
            r"Slett budsjettene eller deaktiver dimensjonen i stedet$"
        ),
        r"\1 budget(s) are linked to values in '\2', so it cannot be deleted. "
        r"Delete the budgets or deactivate the dimension instead.",
    ),
    (
        re.compile(
            r"^(\d+) budsjett er knyttet til (.+), så den kan ikke slettes\. "
            r"Slett budsjettene eller deaktiver verdien i stedet$"
        ),
        r"\1 budget(s) are linked to \2, so it cannot be deleted. "
        r"Delete the budgets or deactivate the value instead.",
    ),
    # --- Wave 16 #651 (w16-hr-timer #82) ---
    (
        re.compile(r"^Ugyldig organisasjonsnummer for (.+)\.$"),
        r"Invalid organisation number for \1.",
    ),
    # --- Wave 16 #660 (w16-finance #31, #111) ---
    (
        re.compile(
            r"^Forskuddsskatt for (\d{4}) \((\d)\. termin\) er allerede bokført "
            r"\(bilag (.+)\)\. Reverser bilaget først dersom du skal bokføre på nytt\.$"
        ),
        r"Advance tax for \1 (term \2) is already booked (voucher \3). "
        r"Reverse the voucher first if you need to book it again.",
    ),
    (
        re.compile(
            r"^Denne betalingen av forskuddsskatt for (\d{4}) er allerede bokført "
            r"\(bilag (.+)\)\. Reverser bilaget først dersom du skal bokføre på nytt\.$"
        ),
        r"This advance tax payment for \1 is already booked (voucher \2). "
        r"Reverse the voucher first if you need to book it again.",
    ),
    (
        re.compile(
            r"^Skatteoppgjør for (\d{4}) er allerede bokført "
            r"\(bilag (.+)\)\. Reverser bilaget først dersom du skal bokføre på nytt\.$"
        ),
        r"Tax settlement for \1 is already booked (voucher \2). "
        r"Reverse the voucher first if you need to book it again.",
    ),
    (
        re.compile(
            r"^Konto 2700/2710/2711 har uavklart saldo på (.+?) som ikke stemmer med "
            r"åpne mva-terminer per (\d{2}\.\d{2}\.\d{4})\.$"
        ),
        r"Accounts 2700/2710/2711 have an unexplained balance of \1 that does not match "
        r"open VAT periods as of \2.",
    ),
    # --- Wave 16 #661 (w16-mva-skatt) ---
    (
        re.compile(
            r"^startdatoen for (.+) kan ikke flyttes etter (.+), "
            r"som allerede er sendt eller merket som sendt fra et annet program$"
        ),
        r"The start date for \1 cannot be moved past \2, which has already been submitted "
        r"or marked as submitted from another program.",
    ),
    (
        re.compile(
            r"^bilag (.+) er datert (\d{4}-\d{2}-\d{2}), "
            r"som er etter oppgjørsdatoen (\d{4}-\d{2}-\d{2})$"
        ),
        r"Voucher \1 is dated \2, which is after the settlement date \3.",
    ),
    (
        re.compile(
            r"^XML-filen inneholder flere enn (\d+) deklarasjoner, "
            r"som overstiger maksgrensen per import$"
        ),
        r"The XML file contains more than \1 declarations, which exceeds the maximum limit "
        r"per import.",
    ),
    (
        re.compile(
            r"^Filen inneholder flere enn (\d+) deklarasjoner samlet, "
            r"som overstiger maksgrensen per import$"
        ),
        r"The file contains more than \1 declarations in total, which exceeds the maximum "
        r"limit per import.",
    ),
    (
        re.compile(
            r"^mva-kode (.+) har sats ([0-9.,]+) % på (\d{4}-\d{2}-\d{2}), "
            r"ikke ([0-9.,]+) %$"
        ),
        r"VAT code \1 has rate \2% on \3, not \4%.",
    ),
    # --- Wave 16 #664 (w16-filings) ---
    (
        re.compile(r"^RR-0002-filene gjelder ulike organisasjonsnumre \((\d+) og (\d+)\)\.$"),
        r"The RR-0002 files relate to different organisation numbers (\1 and \2).",
    ),
    (
        re.compile(r"^Næringsspesifikasjonen gjelder organisasjonsnummer (\d+), ikke (\d+)\.$"),
        r"The business statement relates to organisation number \1, not \2.",
    ),
    *(
        (
            re.compile(rf"^{re.escape(nb_label)} overstiger tillatt tallgrense$"),
            f"{en_label} exceeds the allowed numeric limit.",
        )
        for nb_label, en_label in (
            ("inngående antall aksjer", "Opening number of shares"),
            ("inngående pålydende", "Opening par value"),
            ("inngående aksjekapital", "Opening share capital"),
            ("inngående overkurs", "Opening share premium"),
            ("pålydende etter hendelsen", "Par value after the event"),
            ("pålydende", "Par value"),
            ("antall aksjer på hendelsen", "Number of shares on the event"),
            ("antall aksjer på en linje", "Number of shares on a line"),
            ("samlet beløp på hendelsen", "Total event amount"),
            ("overkurs på hendelsen", "Share premium on the event"),
            ("beløp per aksje", "Amount per share"),
            ("beløp på hendelseslinjen", "Amount on the event line"),
            ("innbetalt overkurs på hendelseslinjen", "Paid-in share premium on the event line"),
            ("kildeskatt på hendelseslinjen", "Withholding tax on the event line"),
        )
    ),
    (
        re.compile(r"^([a-z_][a-z0-9_]*) overstiger tillatt tallgrense$"),
        r"\1 exceeds the allowed numeric limit.",
    ),
    *(
        (
            re.compile(
                rf"^{re.escape(nb_label)} overstiger tillatt grense "
                r"\(må være under 1 000 000 000 000\)$"
            ),
            f"{en_label} exceeds the allowed limit (must be under 1,000,000,000,000).",
        )
        for nb_label, en_label in (
            ("inngående pålydende", "Opening par value"),
            ("pålydende etter hendelsen", "Par value after the event"),
            ("pålydende", "Par value"),
            ("beløp per aksje", "Amount per share"),
        )
    ),
    (
        re.compile(
            r"^([a-z_][a-z0-9_]*) overstiger tillatt grense "
            r"\(må være under 1 000 000 000 000\)$"
        ),
        r"\1 exceeds the allowed limit (must be under 1,000,000,000,000).",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) inneholder antall aksjer, pålydende eller "
            r"beløp som overstiger Skatteetatens siffergrense i RF-1086 "
            r"\(maks 15 siffer, pålydende inntil 11 heltallssiffer og 6 desimaler\)\.$"
        ),
        r"The event on \1 contains share counts, par value, or amounts exceeding the "
        r"Tax Administration digit limit in RF-1086 "
        r"(max 15 digits; par value up to 11 integer digits and 6 decimals).",
    ),
    (
        re.compile(
            r"^Aksjeklasse (.+) har aksjeantall, pålydende eller kapitalbeløp som "
            r"overstiger Skatteetatens siffergrense i RF-1086 "
            r"\(maks 15 siffer, pålydende inntil 11 heltallssiffer og 6 desimaler\)\.$"
        ),
        r"Share class \1 has share counts, par value, or capital amounts exceeding the "
        r"Tax Administration digit limit in RF-1086 "
        r"(max 15 digits; par value up to 11 integer digits and 6 decimals).",
    ),
    (
        re.compile(
            r"^Tilbakebetalingen av overkurs (\d{4}-\d{2}-\d{2}) \(([^)]+) kr\) overstiger "
            r"innbetalt overkurs i aksjeklassen \(([^)]+) kr\)\.$"
        ),
        r"The share premium repayment on \1 (\2 NOK) exceeds paid-in share premium "
        r"in the share class (\3 NOK).",
    ),
    (
        re.compile(
            r"^Tilbakebetalingen av innbetalt kapital (\d{4}-\d{2}-\d{2}) \(([^)]+) kr\) "
            r"overstiger innbetalt aksjekapital i aksjeklassen \(([^)]+) kr\)\.$"
        ),
        r"The repayment of paid-in capital on \1 (\2 NOK) exceeds paid-in share capital "
        r"in the share class (\3 NOK).",
    ),
    (
        re.compile(
            r"^Aksjonæren «(.+)» får negativ aksjebeholdning \((-\d+)\) etter hendelsen "
            r"(\d{4}-\d{2}-\d{2})\. Kontroller rekkefølgen og tidspunktet for hendelsene\.$"
        ),
        r"Shareholder '\1' reaches a negative holding (\2) after the event on \3. "
        r"Check the order and dates of the events.",
    ),
    (
        re.compile(
            r"^Aksjonæren «(.+)» har ulike kildeskattesatser eller landkoder på flere "
            r"utbytter i samme år\. Skatteetatens RF-1086-U tillater bare en "
            r"kildeskattesats og landkode per aksjonær i året\.$"
        ),
        r"Shareholder '\1' has different withholding tax rates or country codes across "
        r"multiple dividends in the same year. The Tax Administration RF-1086-U allows "
        r"only one withholding tax rate and country code per shareholder per year.",
    ),
    (
        re.compile(
            r"^RF-1086-filene inneholder flere underskjemaer for samme aksjonær "
            r"\(«(.+)»\) i aksjeklasse (.+)\.$"
        ),
        r"The RF-1086 files contain multiple sub-forms for the same shareholder "
        r"('\1') in share class \2.",
    ),
    (
        re.compile(
            r"^Bokført avskrivning for (.+) stemmer ikke lenger med saldogrunnlaget "
            r"\(([^)]+) kr\)\. Reverser og før årets avskrivning på nytt under Anlegg "
            r"før innsending\.$"
        ),
        r"Posted depreciation for \1 no longer matches the depreciation pool basis "
        r"(\2 NOK). Reverse and re-post this year's depreciation under Fixed assets "
        r"before submitting.",
    ),
    (
        re.compile(
            r"^Midlertidig forskjellstype «([^»]+)» \((.+)\) gjelder bare "
            r"petroleumsvirksomhet og støttes ikke\.$"
        ),
        r"Temporary difference type '\1' (\2) applies only to petroleum activities "
        r"and is not supported.",
    ),
    (
        re.compile(r"^Midlertidig forskjellstype «([^»]+)» \(([^)]+)\) kan ikke brukes av (.+)\.$"),
        r"Temporary difference type '\1' (\2) cannot be used by \3.",
    ),
    (
        re.compile(
            r"^Midlertidig forskjell «(.+)» beregnes allerede fra aktiv jordbrukskonto "
            r"og ble ikke talt dobbelt\.$"
        ),
        r"Temporary difference '\1' is already calculated from the active agricultural "
        r"equalisation account and was not double-counted.",
    ),
    (
        re.compile(
            r"^Midlertidig forskjell «(.+)» beregnes allerede fra aktiv tømmerkonto "
            r"og ble ikke talt dobbelt\.$"
        ),
        r"Temporary difference '\1' is already calculated from the active timber account "
        r"and was not double-counted.",
    ),
    (
        re.compile(
            r"^Midlertidig forskjellstype «([^»]+)» gjelder bare petroleumsvirksomhet "
            r"og støttes ikke\.$"
        ),
        r"Temporary difference type '\1' applies only to petroleum activities "
        r"and is not supported.",
    ),
    (
        re.compile(
            r"^Midlertidig forskjellstype «([^»]+)» kan ikke brukes av denne "
            r"selskapsformen\.$"
        ),
        r"Temporary difference type '\1' cannot be used by this legal form.",
    ),
    (
        re.compile(
            r"^Følgende midlertidige forskjellstyper er ikke tillatt i kodelisten for "
            r"(\d{4}) og ble hoppet over: (.+)\.$"
        ),
        r"The following temporary difference types are not allowed in the \1 code list "
        r"and were skipped: \2.",
    ),
    # --- Wave 16 #665 (w16-commerce) ---
    (
        re.compile(
            r"^Betalingen har status «([^»]+)» hos banken og kan ikke erstattes før "
            r"den er kansellert eller utløpt\.$"
        ),
        r"The payment has status '\1' at the bank and cannot be replaced until it is "
        r"cancelled or expired.",
    ),
    # --- Wave 16 #667 (w16-assets) ---
    (
        re.compile(
            r"^bilaget \((.+?)\) har motsatt fortegn av korttransaksjonen "
            r"\((-?\d+(?:\.\d{2})?) kr\)$"
        ),
        r"Voucher (\1) has the opposite sign of the card transaction (\2 NOK).",
    ),
    (
        re.compile(r"^bilaget \((.+?)\) er allerede koblet til en annen korttransaksjon$"),
        r"Voucher (\1) is already linked to another card transaction.",
    ),
    (
        re.compile(r"^Inngående linje (\d+): konto (\d+) er deaktivert i kontoplanen\.$"),
        r"Opening line \1: account \2 is deactivated in the chart of accounts.",
    ),
    (
        re.compile(r"^Utgående linje (\d+): konto (\d+) er deaktivert i kontoplanen\.$"),
        r"Closing line \1: account \2 is deactivated in the chart of accounts.",
    ),
    (
        re.compile(r"^[Ll]inje (\d+): konto (\d+) er deaktivert i kontoplanen\.$"),
        r"Line \1: account \2 is deactivated in the chart of accounts.",
    ),
    (
        re.compile(r"^Inngående linje (\d+): verdien er for stor\.$"),
        r"Opening line \1: the value is too large.",
    ),
    (
        re.compile(r"^Utgående linje (\d+): verdien er for stor\.$"),
        r"Closing line \1: the value is too large.",
    ),
    (
        re.compile(r"^[Ll]inje (\d+): verdien er for stor\.$"),
        r"Line \1: the value is too large.",
    ),
    # --- Wave 16 #53 (MCP argument validation) ---
    (
        re.compile(r"^ugyldig JSON-konstant: (.+)$"),
        r"Invalid JSON constant: \1.",
    ),
    (
        re.compile(r"^(\S+) er utenfor gyldig område \(([^)]+)\)$"),
        r"\1 is outside the valid range (\2).",
    ),
    # --- Wave 16 #61: field max-length translations (formerly shadowed by aarsregnskap) ---
    *(
        (
            re.compile(rf"^{re.escape(nb_field)} kan være høyst (\d+) tegn\.?$"),
            rf"{en_field} can be at most \1 characters.",
        )
        for nb_field, en_field in (
            ("regelnavnet", "The rule name"),
            ("registreringsnummer", "Registration number"),
            ("scenarionavn", "Scenario name"),
            ("notatet", "The note"),
            ("beskrivelsen", "The description"),
            ("beskrivelse for utlegg", "Expense description"),
            ("beskrivelse", "Description"),
            ("årsaken til avbrytelse", "Cancellation reason"),
            ("navn på innsender", "Submitter name"),
            ("navnet", "The name"),
            ("begrunnelse", "The reason"),
            ("merknad", "Note"),
            ("kommentar", "Comment"),
            ("tittel", "Title"),
            ("formål", "Purpose"),
            ("reisemål", "Destination"),
            ("fra-adresse", "Origin address"),
            ("til-adresse", "Destination address"),
            ("kortnavn", "Card name"),
            ("kortholder", "Cardholder name"),
        )
    ),
    (
        re.compile(r"^oppgjørsreferanse kan være høyst (\d+) tegn \(SAF-T-grense\)$"),
        r"Settlement reference can be at most \1 characters (SAF-T limit).",
    ),
    (
        re.compile(r"^Z-nummer kan være høyst (\d+) tegn \(SAF-T-grense\)$"),
        r"Z-number can be at most \1 characters (SAF-T limit).",
    ),
    (
        re.compile(r"^synkroniseringsperioden kan være høyst (\d+) dager om gangen$"),
        r"The sync period can be at most \1 days at a time.",
    ),
    # --- Wave 16 #63: AutoPASS, firmakort, timelister self-service & oppgjor warnings ---
    (
        re.compile(r"^Linje (\d+): hoppet over \(ugyldig dato «([^»]*)»\)$"),
        r"Line \1: skipped (invalid date '\2').",
    ),
    (
        re.compile(
            r"^Linje (\d+): hoppet over \((?:beløp er 0,00 eller mangler|"
            r"beløp mangler eller er 0,00)\)$"
        ),
        r"Line \1: skipped (amount is 0.00 or missing).",
    ),
    (
        re.compile(r"^Linje (\d+): hoppet over \(negativ kreditering/innbetaling (.+?) kr\)$"),
        r"Line \1: skipped (negative credit/payment \2 NOK).",
    ),
    (
        re.compile(
            r"^(\d{2}\.\d{2}\.\d{4}): (.+?) t overstiger alminnelig arbeidstid "
            r"9 t/dag \(aml\. § 10-4\)\.$"
        ),
        r"\1: \2 h exceeds ordinary working hours of 9 h/day (Working Environment Act § 10-4).",
    ),
    (
        re.compile(
            r"^Uke (\d+): (.+?) t overstiger alminnelig arbeidstid "
            r"40 t/uke \(aml\. § 10-4\)\.$"
        ),
        r"Week \1: \2 h exceeds ordinary working hours of 40 h/week "
        r"(Working Environment Act § 10-4).",
    ),
    (
        re.compile(r"^Linje (\d+): transaksjon med status (.+?) ble hoppet over\.$"),
        r"Line \1: transaction with status \2 was skipped.",
    ),
    (
        re.compile(r"^Linje (\d+): rad med utbetalingsstatus (.+?) ble hoppet over\.$"),
        r"Line \1: row with payout status \2 was skipped.",
    ),
    (
        re.compile(r"^Linje (\d+): ukjent transaksjonstype (.+?) ble hoppet over\.$"),
        r"Line \1: unknown transaction type \2 was skipped.",
    ),
    (
        re.compile(
            r"^(\d+) beløp i filen hadde mer enn to desimaler og ble avrundet til hele øre\.$"
        ),
        r"\1 amounts in the file had more than two decimal places and were rounded to whole øre.",
    ),
    (
        re.compile(
            r"^Sum gebyrer ble negativ \((.+?) kr\) etter gebyrrefusjoner; "
            r"kontroller oppgjøret\.$"
        ),
        r"Total fees became negative (\1 NOK) after fee refunds; check the settlement.",
    ),
    (
        re.compile(
            r"^Avvik i oppgjørsfilen: beregnet netto \(salg (-?[0-9.,\u00a0 ]+) - "
            r"refusjoner (-?[0-9.,\u00a0 ]+) - gebyrer (-?[0-9.,\u00a0 ]+) = "
            r"(-?[0-9.,\u00a0 ]+) kr\) avviker fra oppgitt netto i filen "
            r"\((-?[0-9.,\u00a0 ]+) kr\) med (-?[0-9.,\u00a0 ]+) kr\. "
            r"Kontroller tallene før bokføring\.$"
        ),
        r"Discrepancy in the settlement file: calculated net (sales \1 - refunds \2 - "
        r"fees \3 = \4 NOK) differs from reported net in the file (\5 NOK) by \6 NOK. "
        r"Verify the figures before booking.",
    ),
    (
        re.compile(
            r"^Kassamanko på (-?[0-9.,\u00a0 ]+) kr føres til debet på konto (\d{4}) "
            r"\((.+?), mva-kode 0\)\.$"
        ),
        r"Cash shortage of \1 NOK is posted to debit on account \2 (\3, VAT code 0).",
    ),
    (
        re.compile(
            r"^Kassaoverskudd på (-?[0-9.,\u00a0 ]+) kr føres til kredit på konto (\d{4}) "
            r"\((.+?), mva-kode 0\)\.$"
        ),
        r"Cash overage of \1 NOK is posted to credit on account \2 (\3, VAT code 0).",
    ),
    (
        re.compile(
            r"^(.+?) per (\d{2}\.\d{2}\.\d{4}) er allerede bokført \(bilag (\d+)\)\. "
            r"Reverser eksisterende bilag før du bokfører på nytt\.$"
        ),
        r"\1 as of \2 has already been booked (voucher \3). Reverse the existing voucher "
        r"before booking again.",
    ),
)
