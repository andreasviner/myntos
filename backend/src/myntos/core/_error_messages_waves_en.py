"""English error, warning, and finding translations for Waves 1-2 features.

Covers:
- GAP-P1: Bank statement PDF preview & import
- GAP-P2: Account display name & two-step verified email change
- GAP-P3: Proactive deadline email 1-click unsubscribe
- GAP-P4: Opening balance saldobalanse / årsregnskap PDF preview
- GAP-P5: Optional alphanumeric invoice number prefix
- GAP-P10: Direct bank connections (the bank's name is carried through from the message)
- GAP-P11: Brokerage trade-history CSV/TSV preview & atomic VERD import
- GAP-P13: Supplier credit-note offset against open 2400 supplier invoices
- GAP-P15: MVA threshold external prior-turnover attestation
"""

from __future__ import annotations

import re

from myntos.core._error_messages_wave16_en import (
    WAVE16_EXTRA_EXACT_EN,
    WAVE16_EXTRA_PATTERNS_EN,
)

WAVES_EXTRA_EXACT_EN: dict[str, str] = {
    # --- GAP-P1: Bank statement PDF import ---
    ("filen er ikke en gyldig PDF-fil (mangler %PDF-signatur). Last opp en PDF-kontoutskrift"): (
        "The file is not a valid PDF file (missing %PDF signature). Upload a PDF bank statement."
    ),
    (
        "PDF-filen er passordbeskyttet og kan ikke leses. "
        "Fjern passordbeskyttelsen eller last ned camt.053 eller CSV fra nettbanken"
    ): (
        "The PDF file is password-protected and cannot be read. "
        "Remove the password protection or download camt.053 or CSV from your online bank."
    ),
    (
        "kunne ikke lese PDF-filen. Kontroller at filen ikke er skadet, "
        "eller last ned camt.053 eller CSV fra nettbanken"
    ): (
        "Could not read the PDF file. Check that the file is not damaged, "
        "or download camt.053 or CSV from your online bank."
    ),
    (
        "PDF-filen inneholder ingen lesbar tekst (ser ut som et skannet bilde). "
        "Last ned en digital kontoutskrift som PDF, CSV eller camt.053 fra nettbanken"
    ): (
        "The PDF file contains no readable text (it appears to be a scanned image). "
        "Download a digital bank statement as PDF, CSV, or camt.053 from your online bank."
    ),
    (
        "fant ingen bokførte transaksjoner i PDF-filen, heller ikke med KI-tolkning. "
        "Last ned camt.053 eller CSV fra nettbanken i stedet"
    ): (
        "No booked transactions were found in the PDF file, even with AI interpretation. "
        "Download camt.053 or CSV from your online bank instead."
    ),
    (
        "fant ingen bokførte transaksjoner i PDF-filen. Kontroller at filen er en digital "
        "kontoutskrift, eller last ned camt.053 eller CSV fra nettbanken"
    ): (
        "No booked transactions were found in the PDF file. Check that the file is a digital "
        "bank statement, or download camt.053 or CSV from your online bank."
    ),
    (
        "PDF-kontoutskriften mangler tydelig inngående eller utgående saldo. Bevegelsene "
        "importeres som vanlig, men saldoen lagres ikke som bekreftet sluttbeholdning."
    ): (
        "The PDF bank statement lacks a clear opening or closing balance. The transactions "
        "will be imported as normal, but the balance is not saved as a verified closing balance."
    ),
    (
        "Saldoen i PDF-kontoutskriften stemmer ikke med summen av transaksjonene. "
        "Kontroller linjene nøye før import; saldoen lagres ikke som bekreftet sluttbeholdning."
    ): (
        "The balance in the PDF bank statement does not match the sum of the transactions. "
        "Review the lines carefully before importing; the balance is not saved as a verified "
        "closing balance."
    ),
    (
        "Transaksjonene ble tolket med KI-hjelp fordi PDF-formatet ikke kunne leses fullstendig "
        "deterministisk. Kontroller datoer, beløp og fortegn nøye før du importerer."
    ): (
        "The transactions were interpreted with AI assistance because the PDF layout could not "
        "be parsed fully deterministically. Review dates, amounts, and signs carefully before "
        "importing."
    ),
    (
        "Saldoen i PDF-kontoutskriften kunne ikke bekreftes eksakt mot de KI-tolkede linjene "
        "og lagres derfor ikke som bekreftet sluttbeholdning."
    ): (
        "The balance in the PDF bank statement could not be verified exactly against the "
        "AI-parsed lines and is therefore not saved as a verified closing balance."
    ),
    "ugyldig JSON i transaksjonslisten (transactions_json)": (
        "Invalid JSON in the transaction list (transactions_json)."
    ),
    "transaksjonslisten (transactions_json) må være en ikke-tom JSON-liste": (
        "The transaction list (transactions_json) must be a non-empty JSON list."
    ),
    "ugyldige felt i transaksjonslisten (transactions_json)": (
        "Invalid fields in the transaction list (transactions_json)."
    ),
    "velg hvilken registrert bankkonto PDF-filen gjelder før du importerer": (
        "Select which registered bank account the PDF file belongs to before importing."
    ),
    (
        "Selskapet har ingen registrert bankkonto ennå. Legg til kontoen under Selskapet "
        "før du importerer PDF-filen."
    ): (
        "The company has no registered bank account yet. Add the account under Company "
        "before importing the PDF file."
    ),
    "Denne nøyaktige PDF-filen er importert fra før. Ingenting nytt vil bli lagret.": (
        "This exact PDF file has already been imported. Nothing new will be saved."
    ),
    # --- GAP-P2: Account profile & verified email change ---
    "skriv inn navnet ditt": "Enter your name.",
    "skriv inn en gyldig e-postadresse": "Enter a valid email address.",
    "navnet må ha minst 2 tegn": "Name must be at least 2 characters.",
    "navnet kan være høyst 120 tegn": "Name may be at most 120 characters.",
    "navnet kan ikke inneholde linjeskift eller kontrolltegn": (
        "Name cannot contain line breaks or control characters."
    ),
    "den nye e-postadressen må være forskjellig fra den nåværende": (
        "The new email address must be different from your current email address."
    ),
    "skriv inn passordet ditt for å endre e-postadressen": (
        "Enter your password to change your email address."
    ),
    "feil engangskode": "Incorrect one-time code.",
    "vi fikk ikke sendt engangskoden på e-post. Prøv igjen om litt.": (
        "Could not send the one-time code by email. Please try again shortly."
    ),
    "du har bedt om for mange engangskoder på e-post. Vent litt og prøv igjen.": (
        "You have requested too many one-time email codes. Please wait a little and try again."
    ),
    "skriv inn passordet ditt, eller logg inn på nytt, for å endre e-postadressen": (
        "Enter your password, or sign in again, to change your email address."
    ),
    (
        "logg ut og inn igjen for å endre e-postadressen. "
        "Det må gjøres innen 10 minutter etter innloggingen"
    ): (
        "Sign out and sign in again to change your email address. "
        "This must be done within 10 minutes of signing in."
    ),
    # --- GAP-P3: Proactive deadline emails ---
    "Ugyldig eller utløpt avmeldingslenke.": "Invalid or expired unsubscribe link.",
    # --- GAP-P4: Opening balance PDF preview ---
    "PDF-filen er tom.": "The PDF file is empty.",
    "PDF-filen er for stor til å være en saldobalanse (maks 15 MB).": (
        "The PDF file is too large to be a trial balance (max 15 MB)."
    ),
    "Filen er ikke en gyldig PDF-fil.": "The file is not a valid PDF file.",
    "Klarte ikke å lese PDF-filen. Kontroller at den ikke er skadet.": (
        "Could not read the PDF file. Check that it is not damaged."
    ),
    (
        "PDF-filen inneholder ingen lesbar tekst (ser ut som et skannet bilde). "
        "Eksporter saldobalansen som digital PDF, CSV eller Excel (.xlsx)."
    ): (
        "The PDF file contains no readable text (it appears to be a scanned image). "
        "Export the trial balance as a digital PDF, CSV, or Excel (.xlsx) file."
    ),
    (
        "PDF-filen inneholder bare resultatkontoer (klasse 3-8) og ingen "
        "balansekontoer (1000-2999). Last opp saldobalansen etter årsoppgjøret "
        "eller balansen fra årsregnskapet."
    ): (
        "The PDF file contains only income-statement accounts (class 3-8) and no "
        "balance-sheet accounts (1000-2999). Upload the post-closing trial balance "
        "or the balance sheet from the annual accounts."
    ),
    (
        "Linjene ble tolket med KI-støtte fordi tabelloppsettet i PDF-en ikke lot "
        "seg lese helt ut deterministisk. Kontroller alle beløp nøye før føring."
    ): (
        "The lines were interpreted with AI assistance because the table layout in the PDF "
        "could not be read completely deterministically. Review all amounts carefully before "
        "posting."
    ),
    (
        "Fant ingen kontoer med saldo i PDF-filen. Kontroller at filen er en "
        "saldobalanse eller et årsregnskap med firesifrede kontonumre."
    ): (
        "No accounts with balances were found in the PDF file. Check that the file is a "
        "trial balance or annual accounts with four-digit account numbers."
    ),
    # --- GAP-P5: Invoice number prefix ---
    (
        "prefiks må bestå av 1 til 8 bokstaver eller tall (A-Z, 0-9), starte med en "
        "bokstav, og kan valgfritt avsluttes med bindestrek (f.eks. «INV-» eller «FAK-»)"
    ): (
        "Prefix must be 1 to 8 letters or digits (A-Z, 0-9), start with a letter, "
        "and may optionally end with a hyphen (for example 'INV-' or 'FAK-')."
    ),
    "prefikset «TEST-» er forbeholdt testforetak og kan ikke brukes på vanlige fakturaer": (
        "The prefix 'TEST-' is reserved for test companies and cannot be used on regular invoices."
    ),
    (
        "kan ikke endre prefiks etter at det allerede er utstedt fakturaer eller "
        "kreditnotaer (bokføringsforskriften § 5-1-3 krever en sammenhengende nummerserie)"
    ): (
        "Cannot change the prefix after invoices or credit notes have already been issued "
        "(Bookkeeping Regulation § 5-1-3 requires a continuous number series)."
    ),
    # --- GAP-P10: Direct bank connections ---
    "Blokkerte ugyldig Folio-adresse": "Blocked invalid Folio URL.",
    "Folio avviste API-nøkkelen. Kontroller nøkkelen på app.folio.no/til/api-tilgang.": (
        "Folio rejected the API key. Check the key at app.folio.no/til/api-tilgang."
    ),
    "Hovedbokskonto for bank må bestå av fire sifre (for eksempel 1920)": (
        "Bank general ledger account must be four digits (for example 1920)."
    ),
    "En annen synkronisering av samme konto ble lagret samtidig. Prøv igjen.": (
        "Another sync for the same account was saved at the same time. Please try again."
    ),
    # --- GAP-P11: Brokerage trade-history CSV import ---
    (
        "filen er en Excel- eller ZIP-fil, ikke en CSV-fil. "
        "Eksporter transaksjonshistorikk som CSV fra megleren"
    ): (
        "The file is an Excel or ZIP file, not a CSV file. "
        "Export transaction history as CSV from your broker."
    ),
    "filen er en PDF, ikke en CSV-fil. Eksporter transaksjonshistorikk som CSV": (
        "The file is a PDF, not a CSV file. Export transaction history as CSV."
    ),
    "CSV-filen er tom": "The CSV file is empty.",
    "kunne ikke lese tegnsettet i CSV-filen": "Could not decode the character encoding in the CSV.",
    (
        "fant ingen gjenkjennelig kolonneoverskrift i CSV-filen "
        "(trenger minst dato og transaksjonstype)"
    ): (
        "No recognizable column header was found in the CSV file "
        "(requires at least date and transaction type)."
    ),
    (
        "Bankoverføring (innskudd/uttak) hoppes over for å unngå dobbeltføring. "
        "Bokfør overføringer mellom bank (1920) og meglerkonto (1960) som egen "
        "kontooverføring (1920 <-> 1960) eller via bankavstemming."
    ): (
        "Bank transfer (deposit/withdrawal) is skipped to avoid double booking. "
        "Record transfers between bank (1920) and brokerage account (1960) as a separate "
        "account transfer (1920 <-> 1960) or via bank reconciliation."
    ),
    "Makulert transaksjon i meglerfilen (hoppes over).": (
        "Cancelled transaction in the broker file (skipped)."
    ),
    "Utenlandsk kildeskatt uten tilhørende utbytte på samme dato. Før manuelt.": (
        "Foreign withholding tax without a matching dividend on the same date. Book manually."
    ),
    "Frittstående kurtasjelinje uten entydig handel på samme dato.": (
        "Standalone brokerage fee line without a unique trade on the same date."
    ),
    "Rente/gebyr på meglerkonto hoppes over. Før mot meglerkonto (1960) via kontantstrøm.": (
        "Interest/fee on the brokerage account is skipped. Book against account 1960 via cash flow."
    ),
    (
        "Innskudd og uttak i filen ble hoppet over automatisk. Bokfør overføringer mellom "
        "bank (1920) og meglerkonto (1960) som egen kontooverføring for å unngå dobbeltføring."
    ): (
        "Deposits and withdrawals in the file were skipped automatically. Book transfers between "
        "bank (1920) and brokerage account (1960) as a separate account transfer to avoid double "
        "booking."
    ),
    "Mangler gyldig handels- eller bokføringsdato.": "Missing a valid trade or booking date.",
    "Mangler både verdipapirnavn og ISIN.": "Missing both security name and ISIN.",
    "Mangler gyldig antall andeler for kjøp/salg.": (
        "Missing a valid quantity of shares/units for buy/sell."
    ),
    "Mangler gyldig kjøpesum i NOK.": "Missing a valid purchase amount in NOK.",
    "Mangler gyldig salgssum i NOK.": "Missing a valid sale proceeds amount in NOK.",
    "Mangler gyldig brutto utbytte i NOK.": "Missing a valid gross dividend in NOK.",
    "Kildeskatt er større enn eller lik brutto utbytte.": (
        "Withholding tax is greater than or equal to the gross dividend."
    ),
    (
        "Verdipapiret finnes ikke i registeret ennå. "
        "Kontroller type, konto og fritaksmetoden før opprettelse."
    ): (
        "This security is not in the register yet. "
        "Verify security type, balance-sheet account, and tax-exemption eligibility before "
        "creating it."
    ),
    (
        "Nytt verdipapir: kontroller verdipapirtype, balansekonto (1350/1810) "
        "og fritaksmetoden (skatteloven § 2-38) før bokføring."
    ): (
        "New security: verify security type, balance-sheet account (1350/1810), "
        "and tax-exemption method eligibility (Tax Act § 2-38) before booking."
    ),
    "ingen transaksjoner valgt for import": "No transactions selected for import.",
    # --- GAP-P13: Supplier credit-note offset ---
    "begrunnelse for reversering må være minst 5 tegn": (
        "Reversal reason must be at least 5 characters."
    ),
    "begrunnelse kan være høyst 4000 tegn": "Reason may be at most 4000 characters.",
    "finner ikke kreditnotaavregningen": "Supplier credit-note offset application not found.",
    "finner ikke leverandørkreditnotaen": "Supplier credit note not found.",
    "finner ikke leverandørfakturaen": "Supplier invoice not found.",
    "bilaget er ikke en leverandørkreditnota. Velg en leverandørkreditnota for avregning": (
        "This document is not a supplier credit note. Select a supplier credit note to offset."
    ),
    (
        "en leverandørkreditnota kan bare avregnes mot en leverandørfaktura, "
        "ikke mot en annen kreditnota"
    ): (
        "A supplier credit note can only be offset against a supplier invoice, "
        "not against another credit note."
    ),
    "leverandørkreditnotaen er reversert og kan ikke avregnes": (
        "This supplier credit note has been reversed and cannot be offset."
    ),
    "leverandørkreditnotaen er allerede gjort opp i sin helhet": (
        "This supplier credit note has already been settled in full."
    ),
    "leverandørfakturaen er reversert og kan ikke avregnes": (
        "This supplier invoice has been reversed and cannot be offset."
    ),
    "leverandørfakturaen er allerede gjort opp i sin helhet": (
        "This supplier invoice has already been settled in full."
    ),
    "denne kreditnotaavregningen er allerede reversert": (
        "This supplier credit-note offset has already been reversed."
    ),
    (
        "leverandørkreditnotaen er avregnet mot en eller flere leverandørfakturaer. "
        "Reverser avregningene først før kreditnotaen kan reverseres"
    ): (
        "This supplier credit note is offset against one or more supplier invoices. "
        "Reverse the offset applications first before reversing the credit note."
    ),
    (
        "leverandørfakturaen er avregnet mot en eller flere leverandørkreditnotaer. "
        "Reverser avregningene først før fakturaen kan reverseres"
    ): (
        "This supplier invoice is offset against one or more supplier credit notes. "
        "Reverse the offset applications first before reversing the invoice."
    ),
    # --- GAP-P15: MVA external prior turnover ---
    "ekstern omsetning må være et gyldig beløp": (
        "External prior turnover must be a valid amount."
    ),
    "ekstern omsetning kan ikke være negativ": "External prior turnover cannot be negative.",
    "ekstern omsetning kan ha høyst to desimaler": (
        "External prior turnover may have at most two decimal places."
    ),
    "ekstern omsetning overstiger maksimalt tillatt beløp": (
        "External prior turnover exceeds the maximum allowed amount."
    ),
    "oppgi dato (per dato) for ekstern omsetning": (
        "Provide an as-of date for external prior turnover."
    ),
    "dato for ekstern omsetning kan ikke være frem i tid": (
        "The date for external prior turnover cannot be in the future."
    ),
    "ugyldig dato for ekstern omsetning": "Invalid date for external prior turnover.",
    "merknad for ekstern omsetning kan være høyst 255 tegn": (
        "Note for external prior turnover may be at most 255 characters."
    ),
    # --- Wave 15 (#545: w15-ops errors & commerce review warnings) ---
    (
        "kan ikke endre gjeldskonto på et firmakort som har bokførte transaksjoner. "
        "Reverser de bokførte transaksjonene først eller opprett et nytt kort"
    ): (
        "Cannot change the liability account on a corporate card that has posted "
        "transactions. Reverse the posted transactions first or create a new card."
    ),
    "kan ikke bokføre verdiendring når beholdningen er 0 andeler": (
        "Cannot post a valuation change when the holding is 0 shares."
    ),
    (
        "kan ikke endre balansekonto på et driftsmiddel som har bokførte regnskapsmessige "
        "avskrivninger eller nedskrivninger. Reverser hendelsene først"
    ): (
        "Cannot change the balance sheet account on a fixed asset that has posted "
        "accounting depreciation or write-downs. Reverse those events first."
    ),
    (
        "kan ikke endre regnskapsmessig avskrivningsmetode på et driftsmiddel som har "
        "bokførte regnskapsmessige avskrivninger eller nedskrivninger. "
        "Reverser hendelsene først"
    ): (
        "Cannot change the accounting depreciation method on a fixed asset that has "
        "posted accounting depreciation or write-downs. Reverse those events first."
    ),
    (
        "kan ikke reversere utbetalingen så lenge det finnes aktive avdrag, utvidelser "
        "eller renteføringer på lånet. Reverser disse først"
    ): (
        "Cannot reverse the disbursement while active repayments, additions, or interest "
        "postings exist on the loan. Reverse those first."
    ),
    (
        "Refusjonen inneholder en manuell justering uten mva-fordeling. "
        "Kontroller mva-koden før bokføring."
    ): (
        "The refund contains a manual adjustment without a VAT breakdown. "
        "Review the VAT code before booking."
    ),
    (
        "Refusjonsbeløpet er lavere enn summen av refunderte vare- og fraktlinjer "
        "(for eksempel retur- eller håndteringsgebyr). Kontroller mva-koden på "
        "differansen før bokføring."
    ): (
        "The refund amount is lower than the sum of refunded item and shipping lines "
        "(for example a restocking or handling fee). Review the VAT code on the "
        "difference before booking."
    ),
    **WAVE16_EXTRA_EXACT_EN,
}

WAVES_EXTRA_PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    # --- GAP-P1: Bank statement PDF import ---
    (
        re.compile(r"^filen er større enn (\d+) MB$"),
        r"The file is larger than \1 MB.",
    ),
    (
        re.compile(
            r"^kontoutskriften er i ([A-Z]{3}), som ikke er en støttet kontoutskriftsvaluta$"
        ),
        r"The bank statement is in \1, which is not a supported bank statement currency.",
    ),
    (
        re.compile(r"^PDF-filen har flere enn (\d+) transaksjoner\. Importer en kortere periode$"),
        r"The PDF file has more than \1 transactions. Import a shorter period.",
    ),
    (
        re.compile(
            r"^Fant ikke årstall i PDF-kontoutskriften og brukte (\d{4})\. "
            r"Kontroller datoene før du importerer\.$"
        ),
        r"No year was found in the PDF bank statement and \1 was assumed. "
        r"Check the dates before importing.",
    ),
    (
        re.compile(
            r"^PDF-filen nevner konto (.+?), som ikke er registrert på dette selskapet\. "
            r"Sjekk at riktig bankkonto er valgt før du importerer\.$"
        ),
        r"The PDF file mentions account \1, which is not registered on this company. "
        r"Check that the right bank account is selected before importing.",
    ),
    (
        re.compile(r"^PDF-importen blander flere valutaer \((.+)\)$"),
        r"The PDF import mixes multiple currencies (\1).",
    ),
    (
        re.compile(
            r"^kontoutskriften gjelder (.+?), som ikke er registrert på dette selskapet\. "
            r"Legg kontoen til under Selskapet først, eller sjekk at du har valgt riktig selskap$"
        ),
        r"The bank statement is for account \1, which is not registered on this company. "
        r"Add the account under Company first, or check that you selected the right company.",
    ),
    # --- GAP-P4: Opening balance PDF preview ---
    (
        re.compile(r"^PDF-filen har (\d+) sider; bare de første (\d+) sidene ble lest\.$"),
        r"The PDF file has \1 pages; only the first \2 pages were read.",
    ),
    (
        re.compile(
            r"^(\d+) resultatkontoer \(klasse 3-8\) ble hoppet over fordi inngående balanse "
            r"bare omfatter balansekontoer \(1000-2999\)\. Kontroller at PDF-en er "
            r"saldobalansen etter årsoppgjøret\.$"
        ),
        r"\1 income-statement accounts (class 3-8) were skipped because an opening balance "
        r"only includes balance-sheet accounts (1000-2999). Check that the PDF is the "
        r"post-closing trial balance.",
    ),
    (
        re.compile(
            r"^Balansekontoene fra PDF-filen går ikke i null \(debet (-?[0-9.,]+), "
            r"kredit (-?[0-9.,]+), differanse (-?[0-9.,]+)\)\. Kontroller linjene før føring\.$"
        ),
        r"The balance-sheet accounts from the PDF do not balance (debit \1, credit \2, "
        r"difference \3). Review the lines before posting.",
    ),
    # --- GAP-P10: Direct bank connections. The name of the bank is group 1 or 2, never written
    # out, so the next bank is covered without a new line here. ---
    (
        re.compile(r"^(.+?) returnerte et ugyldig beløp for (.+)$"),
        r"\1 returned an invalid amount for \2.",
    ),
    (
        re.compile(r"^(.+?) returnerte ugyldig kontoliste$"),
        r"\1 returned an invalid account list.",
    ),
    (
        re.compile(r"^(.+?) returnerte ugyldig transaksjonssvar$"),
        r"\1 returned an invalid transactions response.",
    ),
    (
        re.compile(r"^(.+?) returnerte ugyldig saldosvar$"),
        r"\1 returned an invalid balance response.",
    ),
    (
        re.compile(r"^(.+?) avviste tilgang til kontotransaksjoner\. Kontroller API-nøkkelen\.$"),
        r"\1 denied access to account transactions. Check the API key.",
    ),
    (
        re.compile(r"^(.+?) avviste tilgang til kontosaldo\. Kontroller API-nøkkelen\.$"),
        r"\1 denied access to account balance. Check the API key.",
    ),
    (
        re.compile(r"^(.+?) svarte med HTTP (\d+) ved henting av kontoer$"),
        r"\1 responded with HTTP \2 while fetching accounts.",
    ),
    (
        re.compile(r"^(.+?) fant ikke konto (.+?) \(HTTP 404\)$"),
        r"\1 could not find account \2 (HTTP 404).",
    ),
    (
        re.compile(r"^(.+?) svarte med HTTP (\d+) ved henting av transaksjoner$"),
        r"\1 responded with HTTP \2 while fetching transactions.",
    ),
    (
        re.compile(r"^(.+?) svarte med HTTP (\d+) ved henting av kontosaldo$"),
        r"\1 responded with HTTP \2 while fetching account balance.",
    ),
    (
        re.compile(r"^Kontonummer i (.+) må bestå av 11 sifre \(norsk kontonummer\)$"),
        r"The account number in \1 must be 11 digits (Norwegian bank account number).",
    ),
    (
        re.compile(r"^Fant ingen kontoer i (.+) for denne tilkoblingen$"),
        r"No accounts were found in \1 for this connection.",
    ),
    (
        re.compile(
            r"^Fant ikke kontonummer ((?>(?:(?! i ).)+)) i "
            r"((?>(?:(?! \(fant: ).)+)) \(fant: ([^)]+)\)$"
        ),
        r"Account number \1 was not found in \2 (found: \3).",
    ),
    (
        re.compile(
            r"^Selskapet har ingen registrert bankkonto ennå\. Legg til kontonummeret fra (.+) "
            r"under Selskapet før du synkroniserer\.$"
        ),
        r"The company has no registered bank account yet. "
        r"Add the account number from \1 under Company before syncing.",
    ),
    (
        re.compile(
            r"^Fant ikke valutakurs fra Norges Bank for ([A-Z]{3}) per (\d{4}-\d{2}-\d{2})\.$"
        ),
        r"Could not find a Norges Bank exchange rate for \1 as of \2.",
    ),
    (
        re.compile(
            r"^((?>(?:(?!-konto ).)+))-konto ((?>(?:(?! ble hoppet over ).)+)) "
            r"ble hoppet over fordi flere bankkontoer i Myntos deler "
            r"hovedbokskonto (\d+)\. Registrer kontonummeret under Selskapet for "
            r"entydig kobling\.$"
        ),
        r"\1 account \2 was skipped because multiple bank accounts in Myntos share "
        r"general ledger account \3. Register the account number under Company for "
        r"an unambiguous link.",
    ),
    (
        re.compile(
            r"^((?>(?:(?!-konto ).)+))-konto ((?>(?:(?! ble hoppet over ).)+)) "
            r"ble hoppet over fordi den ikke er registrert på selskapet "
            r"og ingen entydig bankkonto på hovedbokskonto (\d+) ble funnet\.$"
        ),
        r"\1 account \2 was skipped because it is not registered on the company and no "
        r"unique bank account on general ledger account \3 was found.",
    ),
    (
        re.compile(
            r"^((?>(?:(?!-konto ).)+))-konto ((?>(?:(?! ble hoppet over ).)+)) "
            r"ble hoppet over fordi den ikke er registrert på selskapet\. "
            r"Legg til kontonummeret under Selskapet eller velg et kontonummer i tilkoblingen\.$"
        ),
        r"\1 account \2 was skipped because it is not registered on the company. "
        r"Add the account number under Company or select an account number in the connection.",
    ),
    (
        re.compile(r"^fikk ikke kontakt med (.+?): (.+)$"),
        r"Could not connect to \1: \2.",
    ),
    (
        re.compile(r"^blokkerte usikker adresse hos (.+?): (.+)$"),
        r"Blocked unsafe URL for \1: \2.",
    ),
    # --- GAP-P11: Brokerage trade-history CSV import ---
    (
        re.compile(
            r"^Valutaen er ([A-Z]{3}), men filen mangler både «Beløp NOK» og "
            r"«Vekslingskurs»\. Oppgi beløpet i NOK før bokføring\.$"
        ),
        r"The currency is \1, but the file is missing both 'Amount NOK' and 'Exchange rate'. "
        r"Enter the NOK amount before booking.",
    ),
    (
        re.compile(
            r"^Transaksjonstypen «(.+?)» støttes ikke i automatisk verdipapirimport og "
            r"hoppes over\.$"
        ),
        r"Transaction type '\1' is not supported in automatic securities import and is skipped.",
    ),
    (
        re.compile(r"^CSV-filen har mer enn (\d+) rader\. Del eksporten opp i mindre perioder$"),
        r"The CSV file has more than \1 rows. Split the export into smaller periods.",
    ),
    (
        re.compile(
            r"^(\d+) verdipapir finnes ikke i registeret fra før\. Kontroller foreslått type, "
            r"konto og fritaksmetoden før du importerer\.$"
        ),
        r"\1 securities are not yet in the register. Review the suggested type, account, "
        r"and tax-exemption eligibility before importing.",
    ),
    (
        re.compile(
            r"^rad (\d+): verdipapiret «(.+?)» finnes ikke i registeret\. Velg et "
            r"eksisterende verdipapir eller sett create_missing_securities til true$"
        ),
        r"Row \1: security '\2' is not in the register. Choose an existing security or set "
        r"create_missing_securities to true.",
    ),
    (
        re.compile(r"^rad (\d+): verdipapiret mangler navn og kan ikke opprettes$"),
        r"Row \1: security is missing a name and cannot be created.",
    ),
    (
        re.compile(r"^rad (\d+): ukjent hendelsestype «(.+?)» \(bruk kjop, salg eller utbytte\)$"),
        r"Row \1: unknown event type '\2' (use kjop, salg, or utbytte).",
    ),
    (
        re.compile(r"^rad (\d+): antall andeler må være større enn null for kjøp og salg$"),
        r"Row \1: quantity must be greater than zero for purchases and sales.",
    ),
    (
        re.compile(r"^rad (\d+): bruttobeløp må være større enn null$"),
        r"Row \1: gross amount must be greater than zero.",
    ),
    (
        re.compile(r"^rad (\d+): kildeskatt må være lavere enn brutto utbytte$"),
        r"Row \1: withholding tax must be less than the gross dividend.",
    ),
    # --- GAP-P13: Supplier credit-note offset ---
    (
        re.compile(
            r"^leverandørkreditnota ((?>(?:(?! tilhører ).)+)) tilhører "
            r"((?>(?:(?!, men faktura ).)+)), men faktura "
            r"((?>(?:(?! tilhører ).)+)) tilhører "
            r"((?>(?:(?!\. Kreditnota ).)+))\. "
            r"Kreditnota kan bare avregnes mot fakturaer fra samme leverandør$"
        ),
        r"Supplier credit note \1 belongs to \2, but invoice \3 belongs to \4. "
        r"A credit note can only be offset against invoices from the same supplier.",
    ),
    (
        re.compile(
            r"^leverandørkreditnota ((?>(?:(?! \().)+)) \(([A-Z]{3})\) og "
            r"leverandørfaktura ((?>(?:(?! \().)+)) \(([A-Z]{3})\) har ulike valutaer "
            r"og kan ikke avregnes direkte mot hverandre$"
        ),
        r"Supplier credit note \1 (\2) and supplier invoice \3 (\4) have different currencies "
        r"and cannot be offset directly against each other.",
    ),
    (
        re.compile(
            r"^beløpet \(([^)]+)\) overstiger gjenstående beløp på leverandørkreditnota "
            r"((?>(?:(?! \().)+)) \(([^)]+)\)$"
        ),
        r"The amount (\1) exceeds the remaining balance on supplier credit note \2 (\3).",
    ),
    (
        re.compile(
            r"^beløpet \(([^)]+)\) er høyere enn det som står igjen på leverandørfaktura "
            r"((?>(?:(?! \().)+)) \(([^)]+)\)$"
        ),
        r"The amount (\1) exceeds the remaining unpaid balance on supplier invoice \2 (\3).",
    ),
    # --- Wave 15 (#545: w15-ops parameterized errors) ---
    (
        re.compile(
            r"^ikke nok beholdning på ((?>(?:(?! etter ).)+)) etter (\S+) "
            r"\(tilgjengelig uten negativ fremtidig beholdning: ([^,)]+), "
            r"forsøkt overført: ([^)]+)\)\.?$"
        ),
        r"Insufficient stock at \1 after \2 (available without negative future stock: "
        r"\3, attempted transfer: \4).",
    ),
    (
        re.compile(
            r"^kostpris kan ikke settes lavere enn allerede bokførte regnskapsmessige "
            r"avskrivninger og nedskrivninger \((.+?) kr\)\.?$"
        ),
        r"Cost price cannot be set lower than already posted accounting depreciation and "
        r"write-downs (\1 NOK).",
    ),
    *WAVE16_EXTRA_PATTERNS_EN,
)

WAVES_BY_CODE_EN: dict[str, str] = {
    "invalid_unsubscribe_token": "Invalid or expired unsubscribe link.",
    "supplier_credit_note_application_not_found": (
        "Supplier credit-note offset application not found."
    ),
    "invalid_credit_note_offset": "Invalid supplier credit-note offset.",
    "credit_note_offset_supplier_mismatch": (
        "A supplier credit note can only be offset against an invoice from the same supplier."
    ),
    "credit_note_offset_exceeds_remaining": (
        "The offset amount exceeds the remaining open balance on the supplier credit note."
    ),
    "credit_note_offset_already_reversed": (
        "This supplier credit-note offset has already been reversed."
    ),
    "credit_note_has_offset_applications": (
        "Cannot reverse while active credit-note offset applications still stand. "
        "Reverse the offset applications first."
    ),
}
