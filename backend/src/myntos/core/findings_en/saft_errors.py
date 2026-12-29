"""English translations for SAF-T, non-SAF-T ledger, printout, and import job errors.

Covers every refusal and background-job error message across ``myntos.saft``
(formats, xlsx_reader, intake, reader, move, opening_import, compare, archive,
documents, printout, jobs) and ``myntos.api.v1.import_detect`` so English API
responses and polled import jobs never leak untranslated Norwegian text.
"""

from __future__ import annotations

import re

EXACT_EN: dict[str, str] = {
    # --- import_detect.py ------------------------------------------------------------
    "velg minst en fil for å gjenkjenne eksportformatet": (
        "Choose at least one file to detect the export format."
    ),
    # --- intake.py -------------------------------------------------------------------
    "velg regnskapsfilene fra det gamle programmet først": (
        "Choose the accounting files from the previous program first."
    ),
    "velg utskriften av bilagene først": ("Choose the voucher printout first."),
    "Tripletex CSV-filene er til sammen større enn 200 MB. Last opp ett år om gangen": (
        "The Tripletex CSV files exceed 200 MB in total. Upload one year at a time."
    ),
    # --- formats/common.py -----------------------------------------------------------
    "CSV-filen er skadet eller har ugyldige anførselstegn": (
        "The CSV file is damaged or contains invalid quotation marks."
    ),
    # --- formats/journal_tabular.py --------------------------------------------------
    "fant ingen gyldige bilagslinjer i filen": ("No valid voucher lines were found in the file."),
    (
        "fant ingen hovedbok eller bilagsjournal i Excel-filen (mangler kolonnene dato, "
        "konto og debet/kredit eller beløp)"
    ): (
        "No general ledger or voucher journal sheet was found in the Excel file "
        "(missing date, account, and debit/credit or amount columns)."
    ),
    (
        "fant ikke kolonnene for hovedbok/bilagsjournal i filen (trenger dato, konto og "
        "debet/kredit eller beløp)"
    ): (
        "Could not find general ledger / voucher journal columns in the file "
        "(requires date, account, and debit/credit or amount)."
    ),
    # --- formats/tripletex_csv.py ----------------------------------------------------
    "CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses": (
        "The CSV file contains invalid binary data (NUL bytes) and cannot be read."
    ),
    ("fant ingen bilagslinjer i Tripletex-eksporten (Kontospesifikasjon eller Bilagsoversikt)"): (
        "No voucher lines were found in the Tripletex export "
        "(Kontospesifikasjon or Bilagsoversikt)."
    ),
    "fant ingen regnskapsår i Tripletex-eksporten": (
        "No financial years were found in the Tripletex export."
    ),
    "Tripletex ZIP-filen er skadet og kan ikke åpnes": (
        "The Tripletex ZIP file is damaged and cannot be opened."
    ),
    "Tripletex-eksporten pakker ut mer enn 200 MB CSV og ble stoppet": (
        "The Tripletex export unpacks to more than 200 MB of CSV data and was stopped."
    ),
    # --- formats/sie4.py -------------------------------------------------------------
    "filen er ikke en gyldig SIE4-fil (mangler #FLAGGA)": (
        "The file is not a valid SIE4 file (missing #FLAGGA)."
    ),
    "SIE4-filen har mer enn 600 000 linjer og kan ikke leses på en gang": (
        "The SIE4 file has more than 600,000 lines and cannot be read at once."
    ),
    "SIE4-filen mangler både regnskapsår (#RAR) og bilag (#VER)": (
        "The SIE4 file is missing both financial year (#RAR) and vouchers (#VER)."
    ),
    # --- formats/gbat10.py -----------------------------------------------------------
    "GBAT10-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses": (
        "The GBAT10 file contains invalid binary data (NUL bytes) and cannot be read."
    ),
    "filen er ikke en gyldig GBAT10-fil (må begynne med GBAT10;)": (
        "The file is not a valid GBAT10 file (must start with GBAT10;)."
    ),
    "GBAT10-filen er skadet eller har ugyldige anførselstegn": (
        "The GBAT10 file is damaged or contains invalid quotation marks."
    ),
    "fant ingen GBAT10-posteringer i filen": ("No GBAT10 postings were found in the file."),
    # --- formats/regnskap_dump.py ----------------------------------------------------
    "regnskapsdumpen kan ikke åpnes som ZIP. Last den ned på nytt": (
        "The accounting dump cannot be opened as a ZIP archive. Download it again."
    ),
    ("filen er ikke en gyldig regnskapsdump (mangler manifest.json eller data/bilag.json)"): (
        "The file is not a valid accounting dump (missing manifest.json or data/bilag.json)."
    ),
    "data/bilag.json i regnskapsdumpen er ugyldig": (
        "data/bilag.json in the accounting dump is invalid."
    ),
    "regnskapsdumpen inneholder ingen bilag eller regnskapsår å lese inn": (
        "The accounting dump contains no vouchers or financial years to import."
    ),
    "regnskapsdumpen inneholder ugyldig regnskapsår": (
        "The accounting dump contains an invalid financial year."
    ),
    "regnskapsdumpen spenner over for mange år (maks 100 år)": (
        "The accounting dump spans too many years (maximum 100 years)."
    ),
    "regnskapsdumpen har ugyldig dato på et bilag": (
        "The accounting dump contains an invalid date on a voucher."
    ),
    "regnskapsdumpen har ugyldig beløp i et bilag": (
        "The accounting dump contains an invalid amount on a voucher."
    ),
    # --- xlsx_reader.py --------------------------------------------------------------
    "Excel-filen inneholder en DTD-deklarasjon og blir ikke lest": (
        "The Excel file contains a DTD declaration and will not be read."
    ),
    "Excel-filen inneholder ugyldig XML": ("The Excel file contains invalid XML."),
    "Excel-filen er passordbeskyttet og kan ikke leses": (
        "The Excel file is password-protected and cannot be read."
    ),
    "Excel-filen pakker ut for mye XML og kan ikke leses": (
        "The Excel file unpacks to too much XML data and cannot be read."
    ),
    "Excel-filen er skadet og kan ikke pakkes ut": (
        "The Excel file is damaged and cannot be extracted."
    ),
    "Excel-filen inneholder for mye tekstdata og kan ikke leses": (
        "The Excel file contains too much text data and cannot be read."
    ),
    "Excel-filen har flere ark som peker til samme arkfil og kan ikke leses": (
        "The Excel file has multiple sheets pointing to the same worksheet file and cannot be read."
    ),
    "Excel-filen inneholder for mange celler og kan ikke leses": (
        "The Excel file contains too many cells and cannot be read."
    ),
    "filen er ikke et gyldig Excel-regneark (.xlsx)": (
        "The file is not a valid Excel workbook (.xlsx)."
    ),
    "Excel-filen er skadet og kan ikke åpnes": ("The Excel file is damaged and cannot be opened."),
    # --- reader/archives.py & reader/parser.py ---------------------------------------
    "ZIP-filen kan ikke åpnes. Last den ned på nytt": (
        "The ZIP file cannot be opened. Download it again."
    ),
    "kontoplanen og kunde- og leverandørlistene i filen er for store til å leses her": (
        "The chart of accounts and customer/supplier lists in the file are too large to read here."
    ),
    "filen er for stor til at bilagene kan leses her. Ta ut SAF-T-filen for en kortere periode": (
        "The file is too large to read vouchers here. Export the SAF-T file for a shorter period."
    ),
    ("filen inneholder en DTD-deklarasjon. Det gjør aldri en SAF-T-fil, så den blir ikke lest"): (
        "The file contains a DTD declaration. A valid SAF-T file never includes one, "
        "so it will not be read."
    ),
    "filen er ikke gyldig XML. Last ned SAF-T-filen på nytt fra det gamle systemet": (
        "The file is not valid XML. Download the SAF-T file again from the previous system."
    ),
    "filen er ikke en SAF-T Financial-fil (AuditFile)": (
        "The file is not a SAF-T Financial file (AuditFile)."
    ),
    "filen sier ikke hvilken periode den gjelder": (
        "The file does not state which accounting period it covers."
    ),
    "en konto i filen har ikke AccountID": ("An account in the file is missing AccountID."),
    "et bilag i filen har ikke TransactionID": ("A voucher in the file is missing TransactionID."),
    (
        "filen sier ikke hvilket organisasjonsnummer den gjelder "
        "(Header/Company/RegistrationNumber), så Myntos kan ikke se at det er dette "
        "selskapets regnskap"
    ): (
        "The file does not state its organisation number (Header/Company/RegistrationNumber), "
        "so Myntos cannot verify that it belongs to this company."
    ),
    # --- move/ordering.py ------------------------------------------------------------
    "ingen SAF-T-fil å lese": ("No SAF-T file to read."),
    # --- archive.py ------------------------------------------------------------------
    "eksportfilen pakker ut mer enn 8 GB dokumenter og ble stoppet av sikkerhetshensyn": (
        "The export archive unpacks to more than 8 GB of documents and was stopped for safety."
    ),
    # --- jobs/ledger_worker.py, documents_worker.py, lifecycle.py, state.py ----------
    "Filene kunne ikke leses.": ("The files could not be read."),
    "finner ikke selskapet innlesingen gjelder": (
        "Could not find the company this import belongs to."
    ),
    "finner ikke innlesingen": ("Import not found."),
    "kopien av filen hos Myntos kan ikke leses. Last den opp på nytt": (
        "The stored copy of the file in Myntos could not be read. Upload it again."
    ),
    "Noe gikk galt hos oss mens filene ble lest. Prøv igjen, eller ta kontakt.": (
        "Something went wrong on our end while reading the files. Try again, or contact us."
    ),
    "Noe gikk galt hos oss mens utskriftene ble lest. Prøv igjen, eller ta kontakt.": (
        "Something went wrong on our end while reading the printouts. Try again, or contact us."
    ),
    "Noe gikk galt hos oss, og ingenting ble ført. Prøv igjen, eller ta kontakt.": (
        "Something went wrong on our end, and nothing was posted. Try again, or contact us."
    ),
    (
        "Noe gikk galt hos oss, og ingenting ble lagt i bilagsarkivet. Prøv igjen, "
        "eller ta kontakt."
    ): (
        "Something went wrong on our end, and nothing was added to the voucher archive. "
        "Try again, or contact us."
    ),
    "Noe gikk galt hos oss. Prøv igjen, eller ta kontakt.": (
        "Something went wrong on our end. Try again, or contact us."
    ),
    "Lageret for dokumenter svarte ikke. Prøv igjen om litt.": (
        "Document storage did not respond. Please try again in a moment."
    ),
    (
        "Ingenting ble ført: regnskapet har endret seg siden filene ble lest. "
        "Se over gjennomgangen på nytt."
    ): (
        "Nothing was posted: the books changed after the files were read. Review the summary again."
    ),
    (
        "Ingenting ble lagt i bilagsarkivet: bilagene i Myntos eller arkivet har endret seg "
        "siden utskriftene ble lest. Se over gjennomgangen på nytt."
    ): (
        "Nothing was added to the voucher archive: the vouchers or archive in Myntos changed "
        "after the printouts were read. Review the summary again."
    ),
    "den som ba om føringen, har ikke lenger tilgang til å føre i dette regnskapet": (
        "The user who requested posting no longer has permission to post in these books."
    ),
    "den som ba om det, har ikke lenger tilgang til å føre i dette regnskapet": (
        "The user who requested this no longer has permission to post in these books."
    ),
    "en sammenligning fører ingenting": ("A comparison does not post anything."),
    "gjennomgangen har funn som stopper føringen, eller ingenting nytt å føre": (
        "The review has blocking findings, or there is nothing new to post."
    ),
    (
        "filene fører på kontoer som ikke er i kontoplanen, og bare en administrator eller "
        "eier kan legge dem til. Be en av dem om å føre regnskapet fra filene"
    ): (
        "The files post to accounts not in the chart of accounts, and only an administrator "
        "or owner can add them. Ask one of them to post the import."
    ),
    (
        "filene fører på avdelinger eller produkter som ikke er satt opp, og bare en "
        "administrator eller eier kan legge dem til. Be en av dem om å føre regnskapet fra filene"
    ): (
        "The files post to departments or products not set up yet, and only an administrator "
        "or owner can add them. Ask one of them to post the import."
    ),
    "en annen innlesing føres akkurat nå. Vent til den er ferdig": (
        "Another import is currently being posted. Wait until it finishes."
    ),
}

PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    # --- import_detect.py ------------------------------------------------------------
    (
        re.compile(r"^[Mm]yntos gjenkjenner høyst (\d+) filer om gangen\.?$"),
        r"Myntos detects at most \1 files at a time.",
    ),
    # --- intake.py -------------------------------------------------------------------
    (
        re.compile(r"^[Uu]kjent eksportformat: «([^»]+)»\.?$"),
        r"Unknown export format: '\1'.",
    ),
    (
        re.compile(
            r"^[Mm]yntos leser høyst (\d+) utskrifter i samme opplasting\. "
            r"Last opp resten etterpå\.?$"
        ),
        r"Myntos reads at most \1 printouts in one upload. Upload the rest afterwards.",
    ),
    (
        re.compile(
            r"^[Ss]ammenligningen leser bare ett år: SAF-T-filen for året det gamle "
            r"programmet fører nå\. Her er det (\d+)\.?$"
        ),
        r"Comparison reads only one year: the SAF-T file for the year the previous program "
        r"is keeping now. Found \1.",
    ),
    (
        re.compile(
            r"^[Ss]ammenligningen leser bare ett år om gangen\. Filen inneholder (\d+) år\.?$"
        ),
        r"Comparison reads only one year at a time. The file contains \1 years.",
    ),
    (
        re.compile(r"^«([^»]+)» er ikke en gyldig regnskapsdump \(\.zip\)\.?$"),
        r"'\1' is not a valid accounting dump (.zip).",
    ),
    (
        re.compile(
            r"^«([^»]+)» er ikke en gyldig regnskapsdump "
            r"\(mangler manifest\.json eller data/bilag\.json\)\.?$"
        ),
        r"'\1' is not a valid accounting dump (missing manifest.json or data/bilag.json).",
    ),
    (
        re.compile(r"^«([^»]+)» kan ikke åpnes som ZIP\. Last den ned på nytt\.?$"),
        r"'\1' cannot be opened as a ZIP archive. Download it again.",
    ),
    (
        re.compile(r"^«([^»]+)» inneholder ingen gjenkjent regnskapseksport\.?$"),
        r"'\1' does not contain a recognized accounting export.",
    ),
    (
        re.compile(r"^«([^»]+)» i «([^»]+)» kan ikke pakkes ut\. Last ZIP-filen ned på nytt\.?$"),
        r"'\1' inside '\2' cannot be extracted. Download the ZIP file again.",
    ),
    (
        re.compile(
            r"^«([^»]+)» pakker ut mer enn 200 MB og ble stoppet\. Last opp ett år om gangen\.?$"
        ),
        r"'\1' unpacks to more than 200 MB and was stopped. Upload one year at a time.",
    ),
    (
        re.compile(
            r"^«([^»]+)» er mer enn 1 GB XML, og så mye leser ikke Myntos fra en SAF-T-fil\. "
            r"Ta ut SAF-T-filen for en kortere periode\.?$"
        ),
        r"'\1' is more than 1 GB of XML, which exceeds what Myntos reads from a single SAF-T "
        r"file. Export the SAF-T file for a shorter period.",
    ),
    (
        re.compile(
            r"^«([^»]+)» er en SAF-T-fil eller en ZIP, ikke en utskrift av bilag\. "
            r"SAF-T-filene lastes opp under «Last opp SAF-T-filene»\.?$"
        ),
        r"'\1' is a SAF-T file or a ZIP archive, not a voucher printout. "
        r"Upload SAF-T files under 'Upload SAF-T files'.",
    ),
    (
        re.compile(r"^«([^»]+)» er ikke en PDF\. Last opp utskriften av bilagene som PDF\.?$"),
        r"'\1' is not a PDF. Upload the voucher printout as a PDF.",
    ),
    (
        re.compile(
            r"^(.+?) er et regneark, ikke en SAF-T-fil\. "
            r"Last opp SAF-T-filen \(XML eller ZIP\)\. "
            r"Fra Fiken er det «Komplett eksport» og SAF-T-filen for hvert år "
            r"som har regnskapet i seg\.?$"
        ),
        r"\1 is a spreadsheet, not a SAF-T file. Upload the SAF-T file (XML or ZIP). "
        r"From Fiken, use 'Complete export' or the SAF-T file for each year.",
    ),
    (
        re.compile(
            r"^(.+?) er et regneark, ikke en SAF-T-fil\. "
            r"Last opp SAF-T-filen \(XML eller ZIP\)\.?$"
        ),
        r"\1 is a spreadsheet, not a SAF-T file. Upload the SAF-T file (XML or ZIP).",
    ),
    (
        re.compile(
            r"^(.+?) har dokumenter, men ingen SAF-T-fil\. "
            r"Last opp SAF-T-filen for hvert år, eller en eksport som har dem med\. "
            r"Fra Fiken er det «Komplett eksport» og SAF-T-filen for hvert år "
            r"som har regnskapet i seg\.?$"
        ),
        r"\1 contains documents, but no SAF-T file. Upload the SAF-T file for each year, "
        r"or a complete export that includes them. From Fiken, use 'Complete export' or the "
        r"SAF-T file for each year.",
    ),
    (
        re.compile(
            r"^(.+?) har dokumenter, men ingen SAF-T-fil\. "
            r"Last opp SAF-T-filen for hvert år, eller en eksport som har dem med\.?$"
        ),
        r"\1 contains documents, but no SAF-T file. Upload the SAF-T file for each year, "
        r"or a complete export that includes them.",
    ),
    (
        re.compile(
            r"^(.+?) har ingen SAF-T-fil i seg\. "
            r"Last opp SAF-T-filen for hvert år fra det gamle programmet\. "
            r"Fra Fiken er det «Komplett eksport» og SAF-T-filen for hvert år "
            r"som har regnskapet i seg\.?$"
        ),
        r"\1 contains no SAF-T file. Upload the SAF-T file for each year from the previous "
        r"program. From Fiken, use 'Complete export' or the SAF-T file for each year.",
    ),
    (
        re.compile(
            r"^(.+?) har ingen SAF-T-fil i seg\. "
            r"Last opp SAF-T-filen for hvert år fra det gamle programmet\.?$"
        ),
        r"\1 contains no SAF-T file. Upload the SAF-T file for each year from the previous "
        r"program.",
    ),
    # --- formats/common.py, gbat10.py, sie4.py, tripletex_csv.py, regnskap_dump.py ---
    (
        re.compile(r"^CSV-filen har mer enn (\d+) rader og kan ikke leses her\.?$"),
        r"The CSV file has more than \1 rows and cannot be read here.",
    ),
    (
        re.compile(r"^GBAT10-filen har mer enn (\d+) linjer og kan ikke leses her\.?$"),
        r"The GBAT10 file has more than \1 lines and cannot be read here.",
    ),
    (
        re.compile(r"^[Ll]inje (\d+) i GBAT10-filen har ugyldig dato: (.+?)\.?$"),
        r"Line \1 in the GBAT10 file has an invalid date: \2.",
    ),
    (
        re.compile(r"^[Ll]inje (\d+) i GBAT10-filen mangler kontonummer\.?$"),
        r"Line \1 in the GBAT10 file is missing an account number.",
    ),
    (
        re.compile(r"^[Ll]inje (\d+) i GBAT10-filen har ugyldig beløp: (.+?)\.?$"),
        r"Line \1 in the GBAT10 file has an invalid amount: \2.",
    ),
    (
        re.compile(r"^[Uu]gyldig dato (.+?) på bilag (.+?) i SIE4-filen\.?$"),
        r"Invalid date \1 on voucher \2 in the SIE4 file.",
    ),
    (
        re.compile(r"^[Bb]ilag (.+?) i SIE4-filen mangler transaksjonsblokk \(\{ \.\.\. \}\)\.?$"),
        r"Voucher \1 in the SIE4 file is missing a transaction block ({ ... }).",
    ),
    (
        re.compile(
            r"^SIE4-filen tilhører org\.nr\. (\S+) \(([^)]+)\), ikke (.+?)\. "
            r"Velg riktig selskap, eller eksporter riktig firma\.?$"
        ),
        r"The SIE4 file belongs to org. no. \1 (\2), not \3. "
        r"Select the right company, or export the right company.",
    ),
    (
        re.compile(r"^«([^»]+)» i Tripletex-arkivet er passordbeskyttet\.?$"),
        r"'\1' in the Tripletex archive is password-protected.",
    ),
    (
        re.compile(r"^«([^»]+)» i Tripletex-arkivet kunne ikke pakkes ut\.?$"),
        r"'\1' in the Tripletex archive could not be extracted.",
    ),
    (
        re.compile(r"^«([^»]+)» i regnskapsdumpen er for stor til å leses\.?$"),
        r"'\1' in the accounting dump is too large to read.",
    ),
    (
        re.compile(r"^«([^»]+)» i regnskapsdumpen kan ikke pakkes ut\. Last filen ned på nytt\.?$"),
        r"'\1' in the accounting dump cannot be extracted. Download the file again.",
    ),
    (
        re.compile(r"^[Kk]opien av «([^»]+)» hos Myntos kan ikke leses\. Last den opp på nytt\.?$"),
        r"The stored copy of '\1' in Myntos could not be read. Upload it again.",
    ),
    # --- xlsx_reader.py --------------------------------------------------------------
    (
        re.compile(r"^Excel-filen mangler (.+?)\.?$"),
        r"The Excel file is missing \1.",
    ),
    (
        re.compile(r"^Excel-arket har mer enn (\d+) rader og kan ikke leses her\.?$"),
        r"The Excel sheet has more than \1 rows and cannot be read here.",
    ),
    # --- reader/archives.py & reader/parser.py ---------------------------------------
    (
        re.compile(
            r"^ZIP-filen har (\d+) SAF-T-filer, en for hvert år\. Her leses en fil om gangen: "
            r"pakk ut og last opp den for riktig år, eller hent alle årene samlet under "
            r"«Hent regnskapet fra et annet program»\.?$"
        ),
        r"The ZIP file contains \1 SAF-T files, one per year. This endpoint reads one file "
        r"at a time: extract and upload the file for the desired year, or import all years "
        r"together under 'Import books from another program'.",
    ),
    (
        re.compile(
            r"^(.+?) er en PDF, ikke en SAF-T-fil\. Utskriften av bilagene fra Tripletex "
            r"lastes opp under «Vedlegg fra Tripletex»\.?$"
        ),
        r"\1 is a PDF, not a SAF-T file. Upload voucher printouts from Tripletex under "
        r"'Attachments from Tripletex'.",
    ),
    (
        re.compile(
            r"^(.+?) er ikke en SAF-T-fil\. Last opp XML- eller ZIP-filen det gamle "
            r"programmet laget som SAF-T\.?$"
        ),
        r"\1 is not a SAF-T file. Upload the XML or ZIP file exported as SAF-T from the "
        r"previous program.",
    ),
    (
        re.compile(r"^(.+?) er en kontoutskrift fra banken \(camt\), ikke en SAF-T-fil\.?$"),
        r"\1 is a bank statement (camt), not a SAF-T file.",
    ),
    (
        re.compile(r"^(.+?) er en EHF-faktura, ikke en SAF-T-fil\.?$"),
        r"\1 is an EHF invoice, not a SAF-T file.",
    ),
    (
        re.compile(
            r"^(.+?) er en XML-fil, men ikke en SAF-T-fil "
            r"\(den begynner med «([^»]+)», ikke «AuditFile»\)\.?$"
        ),
        r"\1 is an XML file, but not a SAF-T file (it starts with '\2', not 'AuditFile').",
    ),
    (
        re.compile(r"^«([^»]+)» i ZIP-filen er låst med passord\. Last den ned uten passord\.?$"),
        r"'\1' inside the ZIP file is password-protected. Download it without a password.",
    ),
    (
        re.compile(r"^«([^»]+)» i ZIP-filen kan ikke pakkes ut\. Last ZIP-filen ned på nytt\.?$"),
        r"'\1' inside the ZIP file cannot be extracted. Download the ZIP file again.",
    ),
    (
        re.compile(r"^«([^»]+)» i det indre ZIP-arkivet er større enn tillatt grense\.?$"),
        r"'\1' inside the nested ZIP archive exceeds the maximum allowed size.",
    ),
    (
        re.compile(
            r"^[Ff]ilen har mer enn ([\d\s\u00a0]+) bilagslinjer, som er flere enn Myntos "
            r"henter på en gang\. Ta ut SAF-T-filen for en kortere periode\.?$"
        ),
        r"The file has more than \1 voucher lines, which exceeds what Myntos imports at once. "
        r"Export the SAF-T file for a shorter period.",
    ),
    (
        re.compile(
            r"^[Ff]ilen har mer enn ([\d\s\u00a0]+) bilag, som er flere enn Myntos "
            r"henter på en gang\. Ta ut SAF-T-filen for en kortere periode\.?$"
        ),
        r"The file has more than \1 vouchers, which exceeds what Myntos imports at once. "
        r"Export the SAF-T file for a shorter period.",
    ),
    (
        re.compile(r"^[Bb]eløpet (.+?) i (\S+) kan ikke leses\.?$"),
        r"The amount \1 in \2 cannot be read.",
    ),
    (
        re.compile(r"^[Bb]eløpet (.+?) i (\S+) har brøkdeler av et øre\.?$"),
        r"The amount \1 in \2 has fractions of an øre.",
    ),
    (
        re.compile(r"^[Mm]va-satsen i filen, (.+?), er ugyldig\.?$"),
        r"VAT rate \1 in the file is invalid.",
    ),
    (
        re.compile(r"^[Ff]ilen sier ikke når utvalget starter\.?$"),
        r"The file does not state when the selection period starts.",
    ),
    (
        re.compile(r"^[Ff]ilen sier ikke når utvalget slutter\.?$"),
        r"The file does not state when the selection period ends.",
    ),
    (
        re.compile(r"^[Ff]ilen sier ikke datoen på bilag (.+?)\.?$"),
        r"The file is missing the date on voucher \1.",
    ),
    (
        re.compile(r"^[Ff]ilen sier ikke føringsdatoen på bilag (.+?)\.?$"),
        r"The file is missing the posting date on voucher \1.",
    ),
    (
        re.compile(r"^[Ff]ilen sier ikke datoen på en linje på bilag (.+?)\.?$"),
        r"The file is missing the date on a line in voucher \1.",
    ),
    (
        re.compile(r"^[Ff]ilen sier ikke (.+?)\.?$"),
        r"The file is missing a required date (\1).",
    ),
    (
        re.compile(r"^[Nn]år utvalget starter i filen, (.+?), er ikke en dato\.?$"),
        r"Selection start date \1 in the file is not a valid date.",
    ),
    (
        re.compile(r"^[Nn]år utvalget slutter i filen, (.+?), er ikke en dato\.?$"),
        r"Selection end date \1 in the file is not a valid date.",
    ),
    (
        re.compile(r"^[Dd]atoen på bilag (.+?) i filen, (.+?), er ikke en dato\.?$"),
        r"The date \2 on voucher \1 in the file is not a valid date.",
    ),
    (
        re.compile(r"^[Ff]øringsdatoen på bilag (.+?) i filen, (.+?), er ikke en dato\.?$"),
        r"The posting date \2 on voucher \1 in the file is not a valid date.",
    ),
    (
        re.compile(r"^[Dd]atoen på en linje på bilag (.+?) i filen, (.+?), er ikke en dato\.?$"),
        r"The line date \2 on voucher \1 in the file is not a valid date.",
    ),
    (
        re.compile(r"^(.+?) i filen, (.+?), er ikke en dato\.?$"),
        r"Invalid date value \2 in the file (\1).",
    ),
    (
        re.compile(r"^[Mm]va-satsen i filen, (.+?), er ikke et tall\.?$"),
        r"VAT rate \1 in the file is not a valid number.",
    ),
    (
        re.compile(r"^[Vv]alutakursen i filen, (.+?), er ikke et tall\.?$"),
        r"Exchange rate \1 in the file is not a valid number.",
    ),
    (
        re.compile(r"^TotalDebit i filen, (.+?), er ikke et tall\.?$"),
        r"TotalDebit \1 in the file is not a valid number.",
    ),
    (
        re.compile(r"^(.+?) i filen, (.+?), er ikke et tall\.?$"),
        r"Invalid numeric value \2 in the file (\1).",
    ),
    (
        re.compile(r"^[Ee]n linje på bilag (.+?) har ikke AccountID\.?$"),
        r"A line on voucher \1 is missing AccountID.",
    ),
    (
        re.compile(
            r"^[Ff]ilen sier at den har (\d+) bilag, men Myntos fant (\d+)\. "
            r"Den kan være avkortet: last den ned på nytt\.?$"
        ),
        r"The file reports \1 vouchers, but Myntos found \2. "
        r"It may be truncated: download it again.",
    ),
    (
        re.compile(
            r"^[Ff]ilen sier at bilagene har (\S+) i debet, men linjene summerer til (\S+)\. "
            r"Den kan være avkortet: last den ned på nytt\.?$"
        ),
        r"The file reports total debit \1, but the lines sum to \2. "
        r"It may be truncated: download it again.",
    ),
    # --- move/ordering.py & move/runner.py -------------------------------------------
    (
        re.compile(
            r"^«([^»]+)» gjelder (\S+) til (\S+)\. Hver fil må gjelde ett regnskapsår, "
            r"fra 1\. januar: ta ut en fil per år i det gamle programmet\.?$"
        ),
        r"'\1' covers \2 to \3. Each file must cover one financial year starting 1 January: "
        r"export one file per year from the previous program.",
    ),
    (
        re.compile(r"^«([^»]+)» og «([^»]+)» gjelder begge (\d{4})\. Last opp en fil per år\.?$"),
        r"'\1' and '\2' both cover \3. Upload one file per year.",
    ),
    (
        re.compile(
            r"^[Ff]ilen for ([^.]+) mangler\. Årene må komme etter hverandre, "
            r"ellers vet ikke Myntos hva året etter startet med\.?$"
        ),
        r"The file for \1 is missing. Years must be consecutive so Myntos knows each "
        r"following year's opening balance.",
    ),
    (
        re.compile(
            r"^«([^»]+)» slutter (\S+)\. Bare det siste året kan være uferdig: "
            r"ta ut filen for hele (\d{4})\.?$"
        ),
        r"'\1' ends on \2. Only the final year may be incomplete: export the file for all "
        r"of \3.",
    ),
    (
        re.compile(
            r"^[Rr]egnskapsåret (\d{4}) er avsluttet i Myntos\. År før (\d{4}) kan bare "
            r"hentes inn mens årene etter er åpne, fordi de endrer saldoene de startet med: "
            r"gjenåpne (\d{4}) under Årsavslutning først\.?$"
        ),
        r"Financial year \1 is closed in Myntos. Years before \2 can only be imported while "
        r"later years are open, because they affect opening balances: reopen \3 under "
        r"Year-end closing first.",
    ),
    (
        re.compile(
            r"^[Rr]egnskapet i Myntos starter i (\d{4}), men filene starter i (\d{4})\. "
            r"Last opp filene fra og med (\d{4}), så kommer inngående balanse fra den første "
            r"av dem\.?$"
        ),
        r"Accounting in Myntos starts in \1, but the files start in \2. "
        r"Upload files from \3 onwards so the opening balance comes from the first year.",
    ),
    # --- opening_import.py & compare.py ----------------------------------------------
    (
        re.compile(
            r"^[Ff]ilen er regnskapet til org\.nr\. (\S+) \(([^)]+)\), ikke til (.+?) "
            r"\(privatperson uten org\.nr\.\)\. Velg riktig selskap, eller last ned filen "
            r"for denne profilen\.?$"
        ),
        r"This file belongs to org. no. \1 (\2), not \3 (private individual without org. no.). "
        r"Select the right company, or download the file for this profile.",
    ),
    (
        re.compile(
            r"^[Ff]ilen gjelder en privatperson uten org\.nr\. \(([^)]+)\), ikke til (.+?) "
            r"\(org\.nr\. (\S+)\)\. Velg riktig profil, eller last ned filen for dette "
            r"selskapet\.?$"
        ),
        r"This file belongs to a private individual without org. no. (\1), not \2 "
        r"(org. no. \3). Select the right profile, or download the file for this company.",
    ),
    (
        re.compile(
            r"^[Ff]ilen er regnskapet til org\.nr\. (\S+) \(([^)]+)\), ikke til (.+?)\. "
            r"Velg riktig selskap, eller last ned filen for dette selskapet\.?$"
        ),
        r"This file belongs to org. no. \1 (\2), not \3. "
        r"Select the right company, or download the file for this company.",
    ),
    (
        re.compile(
            r"^[Ff]ilen gjelder (\S+) til (\S+)\. Inngående balanse i Myntos er per "
            r"1\. januar (\d{4}): last opp SAF-T-filen for (\d{4}) \(fra 1\. januar\) "
            r"eller for hele (\d{4})\.?$"
        ),
        r"This file covers \1 to \2. Opening balance in Myntos is as of 1 January \3: "
        r"upload the SAF-T file for \4 (starting 1 January) or for all of \5.",
    ),
    (
        re.compile(
            r"^[Ff]ilen gjelder (\S+) til (\S+)\. Sammenligningen trenger en fil fra "
            r"1\. januar: ta ut SAF-T-filen for hele året\.?$"
        ),
        r"This file covers \1 to \2. Comparison requires a file starting 1 January: "
        r"export the SAF-T file for the whole year.",
    ),
    (
        re.compile(
            r"^[Ff]ilen gjelder (\S+) til (\S+)\. Sammenligningen trenger en fil for "
            r"ett regnskapsår: ta ut SAF-T-filen for ett år om gangen\.?$"
        ),
        r"This file covers \1 to \2. Comparison requires a file for a single financial "
        r"year: export the SAF-T file one year at a time.",
    ),
    (
        re.compile(r"^«Til og med» må være 1\. januar (\d{4}) eller senere\.?$"),
        r"'To date' must be 1 January \1 or later.",
    ),
    # --- jobs/lifecycle.py & jobs/state.py -------------------------------------------
    (
        re.compile(
            r"^[Ff]ilene ble slettet etter (\d+) dager uten at noe ble ført\. "
            r"Last dem opp på nytt\.?$"
        ),
        r"The uploaded files were deleted after \1 days without posting. Upload them again.",
    ),
    (
        re.compile(r"^[Ff]ilene ble slettet etter (\d+) dager\. Last dem opp på nytt\.?$"),
        r"The uploaded files were deleted after \1 days. Upload them again.",
    ),
    (
        re.compile(
            r"^[Ee]ksporten ble slettet etter (\d+) dager\. Last den opp på nytt for å "
            r"ta vare på resten av dokumentene\.?$"
        ),
        r"The export archive was deleted after \1 days. Upload it again to save the remaining "
        r"documents.",
    ),
    # --- documents.py & printout.py --------------------------------------------------
    (
        re.compile(
            r"^«([^»]+)» er bilagene til org\.nr\. (\S+), ikke til (.+?)\. "
            r"Velg riktig selskap øverst, eller skriv ut dette selskapets bilag\.?$"
        ),
        r"'\1' contains vouchers for org. no. \2, not \3. "
        r"Select the right company at the top, or print vouchers for this company.",
    ),
    (
        re.compile(
            r"^«([^»]+)» sier ikke hvilket selskap bilagene er til\. Myntos leser "
            r"utskriften fra Tripletex, der hvert bilag har «Org\.nr\.» øverst\.?$"
        ),
        r"'\1' does not state which company the vouchers belong to. Myntos reads printouts "
        r"from Tripletex where each voucher shows 'Org.nr.' at the top.",
    ),
    (
        re.compile(r"^[Bb]ilag (\S+) finnes ikke lenger\.?$"),
        r"Voucher \1 no longer exists.",
    ),
    (
        re.compile(r"^«([^»]+)» er ikke en PDF\.?$"),
        r"'\1' is not a PDF.",
    ),
    (
        re.compile(r"^«([^»]+)» er passordbeskyttet\.?$"),
        r"'\1' is password-protected.",
    ),
    (
        re.compile(r"^«([^»]+)» kunne ikke leses som PDF\.?$"),
        r"'\1' could not be read as a PDF.",
    ),
    (
        re.compile(r"^«([^»]+)» kunne ikke skilles ut som PDF\.?$"),
        r"'\1' could not be split as a PDF.",
    ),
    (
        re.compile(r"^«([^»]+)» kunne ikke leses: en side er skadet\.?$"),
        r"'\1' could not be read: a page is damaged.",
    ),
    (
        re.compile(
            r"^«([^»]+)» har (\d+) sider\. Myntos leser høyst (\d+) sider i hver utskrift: "
            r"skriv ut en kortere periode om gangen\.?$"
        ),
        r"'\1' has \2 pages. Myntos reads at most \3 pages per printout: "
        r"print a shorter period at a time.",
    ),
    (
        re.compile(
            r"^[Ff]ant ingen bilag i «([^»]+)»\. Myntos leser utskriften av bilag med "
            r"vedlegg fra Tripletex: Bilag → Bilagsoversikt, huk av bilagene og velg "
            r"«Skriv ut valgte bilag»\.?$"
        ),
        r"No vouchers were found in '\1'. Myntos reads voucher printouts with attachments "
        r"from Tripletex: Vouchers -> Voucher overview, select the vouchers, and choose "
        r"'Print selected vouchers'.",
    ),
    (
        re.compile(r"^«([^»]+)»: bilag (\S+) ble ikke det samme som da filen ble lest\.?$"),
        r"'\1': voucher \2 no longer matches what was read earlier.",
    ),
    (
        re.compile(
            r"^«([^»]+)» tok for lang tid å lese\. Skriv ut en kortere periode om gangen\.?$"
        ),
        r"'\1' took too long to read. Print a shorter period at a time.",
    ),
)
