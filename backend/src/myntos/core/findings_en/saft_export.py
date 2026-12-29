"""English translations for SAF-T export validation findings (saft/check.py & service.py)."""

from __future__ import annotations

import re

EXACT_EN: dict[str, str] = {
    "SAF-T Financial XML krever et 9-sifret organisasjonsnummer. Bruk portabel "
    "regnskapsdump (ZIP) eller Excel-eksport (.xlsx) i stedet.": (
        "SAF-T Financial XML requires a 9-digit organisation number. Use portable "
        "accounting dump (ZIP) or Excel export (.xlsx) instead."
    ),
    "Selskapets organisasjonsnummer er for langt for SAF-T.": (
        "The company's organisation number is too long for SAF-T."
    ),
    "Selskapsnavnet mangler eller er lengre enn 256 tegn.": (
        "The company name is missing or exceeds 256 characters."
    ),
    "Navnet på kontaktpersonen i Header/Contact er for langt for SAF-T (maks 70 tegn).": (
        "The contact name in Header/Contact is too long for SAF-T (max 70 characters)."
    ),
    "Programversjonen er lengre enn 18 tegn.": ("The software version exceeds 18 characters."),
    "Filkommentaren i HeaderComment er lengre enn 256 tegn.": (
        "The file comment in HeaderComment exceeds 256 characters."
    ),
    "Bruker-ID i Header/UserID er lengre enn 256 tegn.": (
        "User ID in Header/UserID exceeds 256 characters."
    ),
    "En konto i kontoplanen mangler kontonummer.": (
        "An account in the chart of accounts is missing an account number."
    ),
    "En rad i mva-tabellen mangler mva-kode.": ("A row in the VAT table is missing a VAT code."),
    "En dimensjon i dimensjonstabellen mangler type eller verdi.": (
        "A dimension in the analysis table is missing a type or value."
    ),
    "En eier i eieroversikten mangler Eier-ID (OwnerID).": (
        "An owner in the owner register is missing an OwnerID."
    ),
    "En journal mangler JournalID.": "A journal is missing a JournalID.",
    "Et bilag mangler TransactionID.": "A voucher is missing a TransactionID.",
}

PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    # Header & company checks
    (
        re.compile(r"^Adressen til (.+) er for lang for SAF-T\.$"),
        r"The address for \1 is too long for SAF-T.",
    ),
    (
        re.compile(
            r"^Landkoden «([^»]+)» på (.+) er ikke en gyldig toboks-landkode "
            r"\(ISO 3166-1\)\.$"
        ),
        r"Country code '\1' on \2 is not a valid two-letter country code (ISO 3166-1).",
    ),
    (
        re.compile(r"^Startdato \(([^)]+)\) er etter sluttdato \(([^)]+)\)\.$"),
        r"Start date (\1) is after end date (\2).",
    ),
    (
        re.compile(r"^SAF-T tillater maksimalt ett regnskapsår per fil \(([^ ]+) til ([^)]+)\)\.$"),
        r"SAF-T allows at most one financial year per file (\1 to \2).",
    ),
    (
        re.compile(r"^Selskapets telefonnummer \(([^)]+)\) er lengre enn 18 tegn\.$"),
        r"The company telephone number (\1) exceeds 18 characters.",
    ),
    (
        re.compile(r"^Selskapets e-postadresse \(([^)]+)\) er lengre enn 70 tegn\.$"),
        r"The company email address (\1) exceeds 70 characters.",
    ),
    # Chart of accounts & bank accounts
    (
        re.compile(r"^Konto (\S+) finnes (\d+) ganger i kontoplanen\.$"),
        r"Account \1 appears \2 times in the chart of accounts.",
    ),
    (
        re.compile(r"^Bankkontoen (.+) har nummer eller navn som er for langt for SAF-T\.$"),
        r"Bank account \1 has a number or name that is too long for SAF-T.",
    ),
    (
        re.compile(r"^IBAN-nummeret (\S+) er ugyldig\.$"),
        r"IBAN \1 is invalid.",
    ),
    (
        re.compile(r"^BIC-koden (\S+) er lengre enn 18 tegn\.$"),
        r"BIC code \1 exceeds 18 characters.",
    ),
    (
        re.compile(r"^Valutakoden «([^»]+)» på bankkontoen er ugyldig \(ISO 4217\)\.$"),
        r"Currency code '\1' on the bank account is invalid (ISO 4217).",
    ),
    (
        re.compile(r"^Bankkontoen peker til hovedbokskonto (\S+), som ikke er i kontoplanen\.$"),
        r"The bank account points to general ledger account \1, which is not in the "
        r"chart of accounts.",
    ),
    (
        re.compile(
            r"^Skatteetaten har ikke publisert en grupperingsliste for (\d{4}) som "
            r"Myntos kjenner til, så kontoenes næringsspesifikasjonskoder er ikke "
            r"kontrollert mot den\.$"
        ),
        r"The Tax Administration has not published a grouping list for \1 known to "
        r"Myntos, so account business statement codes were not validated against it.",
    ),
    (
        re.compile(r"^Kontonummeret (\S+) er for langt for SAF-T\.$"),
        r"Account number \1 is too long for SAF-T.",
    ),
    (
        re.compile(r"^Kontonavnet på konto (\S+) er lengre enn 256 tegn\.$"),
        r"The name of account \1 exceeds 256 characters.",
    ),
    (
        re.compile(r"^Konto (\S+) har ingen næringsspesifikasjonskode for (\d{4})\.$"),
        r"Account \1 has no business statement grouping code for \2.",
    ),
    (
        re.compile(r"^Grupperingen på konto (\S+) er for lang for SAF-T\.$"),
        r"The grouping code on account \1 is too long for SAF-T.",
    ),
    (
        re.compile(
            r"^Konto (\S+) er knyttet til (\S+) (\S+), som ikke finnes i Skatteetatens "
            r"liste for (\d{4})\.$"
        ),
        r"Account \1 is mapped to \2 \3, which does not exist in the Tax "
        r"Administration's list for \4.",
    ),
    (
        re.compile(
            r"^Konto (\S+) er ført som positiv egenkapital, men har debetsaldo ved årets "
            r"slutt\. Negativ egenkapital skal grupperes som 2080\.$"
        ),
        r"Account \1 is mapped as positive equity but has a debit balance at year-end. "
        r"Negative equity should be grouped as 2080.",
    ),
    # Customers & suppliers
    (
        re.compile(r"^(.+) mangler kunde- eller leverandørnummer\.$"),
        r"\1 is missing a customer or supplier ID.",
    ),
    (
        re.compile(r"^(.+) (\S+) finnes (\d+) ganger i registeret\.$"),
        r"\1 \2 appears \3 times in the register.",
    ),
    (
        re.compile(r"^Kunde- eller leverandørnummeret (\S+) er lengre enn 35 tegn\.$"),
        r"Customer or supplier ID \1 exceeds 35 characters.",
    ),
    (
        re.compile(r"^Navnet på eier (\S+) er lengre enn 256 tegn\.$"),
        r"The name of owner \1 exceeds 256 characters.",
    ),
    (
        re.compile(r"^Navnet på (\S+) er lengre enn 256 tegn\.$"),
        r"The name of \1 exceeds 256 characters.",
    ),
    (
        re.compile(r"^Organisasjonsnummeret på eier (.+) er lengre enn 35 tegn\.$"),
        r"The organisation number on owner \1 exceeds 35 characters.",
    ),
    (
        re.compile(r"^Organisasjonsnummeret på (.+) er lengre enn 35 tegn\.$"),
        r"The organisation number on \1 exceeds 35 characters.",
    ),
    (
        re.compile(r"^(.+) har reskontrokonto (\S+) oppført flere ganger\.$"),
        r"\1 lists subledger account \2 more than once.",
    ),
    (
        re.compile(r"^(.+) avregnes mot konto (\S+), som ikke er i kontoplanen\.$"),
        r"\1 settles against account \2, which is not in the chart of accounts.",
    ),
    # Tax table, dimensions, owners
    (
        re.compile(r"^Mva-koden (\S+) er lengre enn 70 tegn\.$"),
        r"VAT code \1 exceeds 70 characters.",
    ),
    (
        re.compile(r"^Beskrivelsen på mva-kode (\S+) er lengre enn 256 tegn\.$"),
        r"The description on VAT code \1 exceeds 256 characters.",
    ),
    (
        re.compile(r"^Mva-kode (\S+) har negativ sats \(([^)]+)\)\.$"),
        r"VAT code \1 has a negative rate (\2).",
    ),
    (
        re.compile(r"^Mva-kode (\S+) har utløpsdato før eller lik startdato\.$"),
        r"VAT code \1 has an expiration date on or before its effective date.",
    ),
    (
        re.compile(
            r"^Mva-kode (\S+) er knyttet til standardkode (\S+), som ikke er i "
            r"Skatteetatens liste\.$"
        ),
        r"VAT code \1 is mapped to standard code \2, which is not in the Tax "
        r"Administration's list.",
    ),
    (
        re.compile(
            r"^Mva-kode (\S+) finnes flere ganger i mva-tabellen med overlappende eller "
            r"utløpte perioder for (\d{4})\.$"
        ),
        r"VAT code \1 appears multiple times in the VAT table with overlapping or "
        r"expired periods for \2.",
    ),
    (
        re.compile(r"^Dimensjonen (\S+) finnes (\d+) ganger i dimensjonstabellen\.$"),
        r"Dimension \1 appears \2 times in the analysis table.",
    ),
    (
        re.compile(r"^Dimensjonen (\S+) er for lang for SAF-T\.$"),
        r"Dimension \1 is too long for SAF-T.",
    ),
    (
        re.compile(r"^Beskrivelsen på dimensjon (\S+) er lengre enn 256 tegn\.$"),
        r"The description on dimension \1 exceeds 256 characters.",
    ),
    (
        re.compile(r"^Dimensjonen (\S+) har ugyldig status «([^»]+)»\.$"),
        r"Dimension \1 has invalid status '\2'.",
    ),
    (
        re.compile(r"^Eier-ID (\S+) finnes (\d+) ganger i eieroversikten\.$"),
        r"OwnerID \1 appears \2 times in the owner register.",
    ),
    (
        re.compile(r"^Eier-ID (\S+) er lengre enn 35 tegn\.$"),
        r"OwnerID \1 exceeds 35 characters.",
    ),
    (
        re.compile(
            r"^Eier (\S+) inneholder et 11-sifret fødselsnummer, som ikke skal "
            r"eksporteres\.$"
        ),
        r"Owner \1 contains an 11-digit national identity number, which must not be "
        r"exported.",
    ),
    (
        re.compile(r"^Eier (.+) peker til konto (\S+), som ikke er i kontoplanen\.$"),
        r"Owner \1 points to account \2, which is not in the chart of accounts.",
    ),
    # Journals, transactions, and lines
    (
        re.compile(r"^Journalen (\S+) finnes (\d+) ganger i filen\.$"),
        r"Journal \1 appears \2 times in the file.",
    ),
    (
        re.compile(
            r"^Bilagsnummer (\S+) finnes (\d+) ganger i filen\. TransactionID må være "
            r"unikt på tvers av alle journaler i SAF-T\.$"
        ),
        r"Voucher number \1 appears \2 times in the file. TransactionID must be unique "
        r"across all journals in SAF-T.",
    ),
    (
        re.compile(r"^Journalen (\S+) mangler journaltype\.$"),
        r"Journal \1 is missing a journal type.",
    ),
    (
        re.compile(r"^Journalen (\S+) har en id eller type som er for lang for SAF-T\.$"),
        r"Journal \1 has an ID or type that is too long for SAF-T.",
    ),
    (
        re.compile(r"^Journalen (\S+): beskrivelsen er lengre enn 256 tegn\.$"),
        r"Journal \1: the description exceeds 256 characters.",
    ),
    (
        re.compile(r"^(.+) har en id eller type som er for lang for SAF-T\.$"),
        r"\1 has an ID or type that is too long for SAF-T.",
    ),
    (
        re.compile(r"^(.+): SourceID er lengre enn 35 tegn\.$"),
        r"\1: SourceID exceeds 35 characters.",
    ),
    (
        re.compile(r"^(.+): SystemID er lengre enn 18 tegn\.$"),
        r"\1: SystemID exceeds 18 characters.",
    ),
    (
        re.compile(r"^(.+): beskrivelsen er lengre enn 256 tegn\.$"),
        r"\1: the description exceeds 256 characters.",
    ),
    (
        re.compile(r"^(.+) har ugyldig periode (\S+) \(må være 1 til 12\)\.$"),
        r"\1 has invalid period \2 (must be 1 to 12).",
    ),
    (
        re.compile(r"^(.+) er datert (\S+), utenfor regnskapsåret (\d{4})\.$"),
        r"\1 is dated \2, outside financial year \3.",
    ),
    (
        re.compile(r"^(.+) har periode (\S+), utenfor utvalgsperioden for (\d{4})\.$"),
        r"\1 has period \2, outside the selection period for \3.",
    ),
    (
        re.compile(r"^(.+) er ført i periode (\S+), men datert (\S+)\.$"),
        r"\1 is posted in period \2, but dated \3.",
    ),
    (
        re.compile(r"^(.+) har ingen bilagslinjer\.$"),
        r"\1 has no voucher lines.",
    ),
    (
        re.compile(r"^(.+) går ikke i null: debet (\S+) mot kredit (\S+)\.$"),
        r"\1 does not balance: debit \2 against credit \3.",
    ),
    (
        re.compile(r"^(.+) har en linje uten linjenummer \(RecordID\)\.$"),
        r"\1 has a line without a line number (RecordID).",
    ),
    (
        re.compile(r"^(.+) har to linjer med samme linjenummer\.$"),
        r"\1 has two lines with the same line number.",
    ),
    (
        re.compile(r"^(.+): linjenummeret er for langt for SAF-T\.$"),
        r"\1: the line number is too long for SAF-T.",
    ),
    (
        re.compile(r"^(.+) har negativt beløp\. Beløp i SAF-T skal være uten fortegn\.$"),
        r"\1 has a negative amount. Amounts in SAF-T must be unsigned.",
    ),
    (
        re.compile(r"^(.+) har både debet- og kreditbeløp på samme linje\.$"),
        r"\1 has both debit and credit amounts on the same line.",
    ),
    (
        re.compile(r"^(.+) har beløp med mer enn to desimaler\.$"),
        r"\1 has an amount with more than two decimal places.",
    ),
    (
        re.compile(r"^(.+) har ugyldig valutakode «([^»]+)»\.$"),
        r"\1 has invalid currency code '\2'.",
    ),
    (
        re.compile(
            r"^((?>(?:(?! har ugyldig valutakurs ).)+)) har ugyldig valutakurs "
            r"\(([^)]+)\)\. Valutakurs må være større enn null\.$"
        ),
        r"\1 has invalid exchange rate (\2). Exchange rate must be greater than zero.",
    ),
    (
        re.compile(r"^(.+) er ført på konto (\S+), som ikke er i kontoplanen\.$"),
        r"\1 is posted to account \2, which is not in the chart of accounts.",
    ),
    (
        re.compile(r"^(.+) oppgir både CustomerID og SupplierID på samme linje\.$"),
        r"\1 specifies both CustomerID and SupplierID on the same line.",
    ),
    (
        re.compile(r"^(.+) viser til en kunde som ikke er i kunderegisteret\.$"),
        r"\1 references a customer that is not in the customer register.",
    ),
    (
        re.compile(
            r"^(.+) har CustomerID (\S+) på konto (\S+), som ikke er en reskontrokonto "
            r"for kunden\.$"
        ),
        r"\1 has CustomerID \2 on account \3, which is not a subledger account for "
        r"the customer.",
    ),
    (
        re.compile(r"^(.+) viser til en leverandør som ikke er i leverandørregisteret\.$"),
        r"\1 references a supplier that is not in the supplier register.",
    ),
    (
        re.compile(
            r"^(.+) har SupplierID (\S+) på konto (\S+), som ikke er en reskontrokonto "
            r"for leverandøren\.$"
        ),
        r"\1 has SupplierID \2 on account \3, which is not a subledger account for "
        r"the supplier.",
    ),
    (
        re.compile(r"^(.+): dokumentreferansen er lengre enn 35 tegn\.$"),
        r"\1: the document reference exceeds 35 characters.",
    ),
    (
        re.compile(r"^(.+) er fordelt på en dimensjon som ikke er i dimensjonstabellen\.$"),
        r"\1 is allocated to a dimension that is not in the analysis table.",
    ),
    (
        re.compile(r"^(.+) har negativt dimensjonsbeløp\.$"),
        r"\1 has a negative dimension amount.",
    ),
    (
        re.compile(r"^(.+) har dimensjonsbeløp med mer enn to desimaler\.$"),
        r"\1 has a dimension amount with more than two decimal places.",
    ),
    (
        re.compile(
            r"^(.+): fordeling på dimensjon (\S+) \(([^)]+)\) overstiger linjebeløpet "
            r"\(([^)]+)\)\.$"
        ),
        r"\1: allocation to dimension \2 (\3) exceeds the line amount (\4).",
    ),
    (
        re.compile(r"^(.+) har negativ mva-sats \(([^)]+)\)\.$"),
        r"\1 has a negative VAT rate (\2).",
    ),
    (
        re.compile(r"^(.+) har negativt mva-grunnlag\. Beløp i SAF-T skal være uten fortegn\.$"),
        r"\1 has a negative VAT base. Amounts in SAF-T must be unsigned.",
    ),
    (
        re.compile(r"^(.+) har mva-grunnlag med mer enn to desimaler\.$"),
        r"\1 has a VAT base with more than two decimal places.",
    ),
    (
        re.compile(r"^(.+) har negativt mva-beløp\. Beløp i SAF-T skal være uten fortegn\.$"),
        r"\1 has a negative VAT amount. Amounts in SAF-T must be unsigned.",
    ),
    (
        re.compile(r"^(.+) har både debet- og kredit-mva i samme TaxInformation\.$"),
        r"\1 has both debit and credit VAT in the same TaxInformation element.",
    ),
    (
        re.compile(r"^(.+) har mva-beløp med mer enn to desimaler\.$"),
        r"\1 has a VAT amount with more than two decimal places.",
    ),
    (
        re.compile(r"^(.+) bruker mva-kode (\S+), som ikke er i mva-tabellen\.$"),
        r"\1 uses VAT code \2, which is not in the VAT table.",
    ),
    (
        re.compile(
            r"^(.+) har mva-informasjon på selve mva-kontoen\. Den hører hjemme på "
            r"linjen med grunnlaget\.$"
        ),
        r"\1 has VAT information on the VAT account itself. It belongs on the base line.",
    ),
    # Balance & reconciliation checks
    (
        re.compile(r"^Hovedboken går ikke i null for (\d{4}): debet (\S+) mot kredit (\S+)\.$"),
        r"The general ledger does not balance for \1: debit \2 against credit \3.",
    ),
    (
        re.compile(r"^Inngående balanse for (\d{4}) går ikke i null \(differanse (\S+)\)\.$"),
        r"Opening balance for \1 does not balance (difference \2).",
    ),
    (
        re.compile(r"^Utgående saldobalanse for (\d{4}) går ikke i null \(differanse (\S+)\)\.$"),
        r"Closing trial balance for \1 does not balance (difference \2).",
    ),
    (
        re.compile(
            r"^Konto (\S+): inngående saldo pluss årets bevegelser \(([^)]+)\) stemmer "
            r"ikke med utgående saldo \(([^)]+)\)\.$"
        ),
        r"Account \1: opening balance plus year movements (\2) does not match closing "
        r"balance (\3).",
    ),
    (
        re.compile(
            r"^(.+) på konto (\S+): inngående saldo pluss bevegelser \(([^)]+)\) stemmer "
            r"ikke med utgående saldo \(([^)]+)\)\.$"
        ),
        r"\1 on account \2: opening balance plus movements (\3) does not match closing "
        r"balance (\4).",
    ),
    (
        re.compile(
            r"^Sum reskontrosaldo på konto (\S+) \(([^)]+)\) avviker fra "
            r"hovedbokssaldoen \(([^)]+)\)\.$"
        ),
        r"Total subledger balance on account \1 (\2) differs from the general ledger "
        r"balance (\3).",
    ),
    # saft/service.py
    (
        re.compile(
            r"^Inngående balanse for (\d{4}) kommer fra åpningsbilaget i journalen "
            r"(\S+)\. Den står som inngående saldo på kontoene og er ikke med blant "
            r"årets transaksjoner\.$"
        ),
        r"Opening balance for \1 comes from the opening voucher in journal \2. It is "
        r"exported as opening balances on the accounts and is not included among this "
        r"year's transactions.",
    ),
    (
        re.compile(
            r"^Resultatet for tidligere år er ikke disponert i Myntos, fordi året ikke "
            r"er avsluttet der\. Den inngående balansen fører det på konto (\S+) slik at "
            r"den går i null\. Avslutt året under Årsavslutning, så disponeres det med "
            r"riktige kontoer\.$"
        ),
        r"Prior-year profit or loss has not been allocated in Myntos because that year "
        r"has not been closed yet. The opening balance places it on account \1 so the "
        r"balance balances. Close the year under Year-end closing to allocate it to the "
        r"proper accounts.",
    ),
)
