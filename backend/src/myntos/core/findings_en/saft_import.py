"""English translations for SAF-T / previous-system import, move, compare, and job steps."""

from __future__ import annotations

import re

EXACT_EN: dict[str, str] = {
    # jobs progress steps
    "Venter på å lese filene": "Waiting to read the files",
    "Venter på å føre": "Waiting to post",
    "Finner bilagene i Myntos": "Matching vouchers in Myntos",
    "Legger dokumentene i bilagsarkivet": "Adding documents to the voucher archive",
    "Går gjennom det som blir ført": "Reviewing entries to be posted",
    "Fører regnskapet": "Posting the accounts",
    "Oppdaterer gjennomgang med ny kontokobling": "Updating review with new account mapping",
    # mapping.py & lifecycle.py
    "ugyldig kildekonto i kontokoblingen": "Invalid source account in account mapping.",
    "kontokobling gjelder bare ved import, ikke sammenligning": (
        "Account mapping only applies to imports, not comparisons."
    ),
    "innlesingen er i gang og kan ikke endres nå": (
        "The import is currently running and cannot be changed right now."
    ),
    "kontokobling kan bare endres før regnskapet føres": (
        "Account mapping can only be changed before the books are posted."
    ),
    # move.py & planner.py
    "Selskapet har ikke noe regnskapsår.": "The company does not have a financial year.",
    "Bilagene har mva, og Mva-siden i Myntos regner dem med i terminene sine. Har det "
    "gamle programmet sendt mva-meldingen for en termin, skal den ikke sendes på nytt fra "
    "Myntos: merk den «Sendt fra et annet program» på Mva-siden, der Myntos foreslår "
    "terminene det gamle programmet gjorde opp.": (
        "These vouchers include VAT, and the VAT page in Myntos includes them in its "
        "periods. If the previous system already submitted a period's VAT return, do not "
        "submit it again from Myntos: mark it 'Submitted from another system' on the VAT "
        "page, where Myntos suggests the periods the previous system settled."
    ),
    "Bilagene har mva, og Mva-siden i Myntos regner dem med i terminene sine. Har det "
    "gamle programmet sendt mva-meldingen for en termin, skal den ikke sendes på nytt fra "
    "Myntos: Myntos vet ikke at den er sendt.": (
        "These vouchers include VAT, and the VAT page in Myntos includes them in its "
        "periods. If the previous system already submitted a period's VAT return, do not "
        "submit it again from Myntos: Myntos does not know it was already filed."
    ),
    # documents.py
    "Ingenting å legge i bilagsarkivet: ingen bilag i utskriften har vedlegg som ikke alt "
    "ligger på et bilag i Myntos.": (
        "Nothing to add to the voucher archive: no vouchers in the export have "
        "attachments that are not already attached to a voucher in Myntos."
    ),
    # compare.py
    "Mva-kontoene (2700, 2710, 2740 og andre gruppert som skyldig merverdiavgift) er "
    "sammenlignet som én, fordi hvert program flytter dem til 2740 når det selv sender "
    "mva-meldingen. Mva-en sammenlignes per termin og kode i stedet.": (
        "VAT accounts (2700, 2710, 2740, and others grouped as VAT payable) are compared "
        "as one, because each system transfers them to 2740 when submitting its own VAT "
        "return. VAT is compared per period and code instead."
    ),
    # dimensions.py
    "Kontonumrene i filen har avdelingen etter de fire sifrene, og noen også et produkt "
    "(145120512 er konto 1451, avdeling 20, produkt 512). Linjene får dem som «Avdeling» "
    "og «Produkt».": (
        "Account numbers in the file include the department after the first four digits, "
        "and some also include a product (145120512 is account 1451, department 20, "
        "product 512). Lines receive them as 'Department' and 'Product'."
    ),
}

PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    # --- jobs progress steps ---------------------------------------------------------
    (
        re.compile(r"^Leser «([^»]+)» \((\d+) av (\d+)\)$"),
        r"Reading '\1' (\2 of \3)",
    ),
    (
        re.compile(r"^Går gjennom (\d{4}) \((\d+) av (\d+)\)$"),
        r"Reviewing \1 (\2 of \3)",
    ),
    (
        re.compile(r"^Fører (\d{4}) \((\d+) av (\d+)\)$"),
        r"Posting \1 (\2 of \3)",
    ),
    (
        re.compile(r"^Tar vare på dokumentene i «([^»]+)» \((\d+) av (\d+)\)$"),
        r"Saving documents in '\1' (\2 of \3)",
    ),
    # --- intake.py -------------------------------------------------------------------
    (
        re.compile(r"^«([^»]+)» er større enn ([^.]+)\. Skriv ut en kortere periode om gangen\.?$"),
        r"'\1' is larger than \2. Export a shorter period at a time.",
    ),
    (
        re.compile(r"^«([^»]+)» er større enn ([^,]+), det største Myntos tar imot\.?$"),
        r"'\1' is larger than \2, the maximum size Myntos accepts.",
    ),
    (
        re.compile(r"^«([^»]+)» er tom\.?$"),
        r"'\1' is empty.",
    ),
    (
        re.compile(
            r"^Filen har flere bankkontoer under samme hovedkonto, og Myntos foreslår egne "
            r"bankkontoer \(([^)]+)\) så hver bankkonto beholder egen saldo og egne bilag\. "
            r"Du kan endre eller slå dem sammen under «Bankkontoer i filen» før føring\.$"
        ),
        r"The file has multiple bank accounts under the same parent account, so Myntos "
        r"proposes separate bank accounts (\1) so each bank account keeps its own balance "
        r"and vouchers. You can adjust or merge them under 'Bank accounts in the file' "
        r"before posting.",
    ),
    (
        re.compile(
            r"^Filen har flere underkontoer under samme firesifrede konto \(([^)]+)\)\. De "
            r"står som egne linjer på samme konto med koden fra filen i teksten\. Du kan "
            r"skille dem ut til egne kontoer i gjennomgangen før føring\.$"
        ),
        r"The file has multiple sub-accounts under the same four-digit account (\1). They "
        r"appear as separate lines on the same account with the source code in the "
        r"description. You can split them into separate accounts in the review before "
        r"posting.",
    ),
    (
        re.compile(
            r"^Filen har flere underkontoer under samme firesifrede konto \(([^)]+)\)\. De "
            r"føres på samme konto med koden fra filen i teksten; du kan skille dem ut til "
            r"egne kontoer i gjennomgangen før føring\.$"
        ),
        r"The file has multiple sub-accounts under the same four-digit account (\1). They "
        r"are posted on the same account with the source code in the description; you can "
        r"split them into separate accounts in the review before posting.",
    ),
    (
        re.compile(
            r"^Konto (\d{4}) (.+) er valgt som bankkonto\. Be en administrator eller eier "
            r"merke den som bankkonto under Kontoplan, så regner oversikten pengene der med "
            r"i banken\.$"
        ),
        r"Account \1 \2 is selected as a bank account. Ask an administrator or owner to mark "
        r"it as a bank account under Chart of accounts so the overview includes those funds.",
    ),
    (
        re.compile(r"^[Kk]ildekonto (\S+) finnes ikke i denne innlesingen\.?$"),
        r"Source account \1 does not exist in this import.",
    ),
    (
        re.compile(r"^[Kk]onto (\S+) er reskontro og må føres på (\d{4})\.?$"),
        r"Account \1 is a subledger account and must be posted to \2.",
    ),
    (
        re.compile(r"^[Kk]onto (\S+) er en mva-konto og må føres på (\d{4})\.?$"),
        r"Account \1 is a VAT account and must be posted to \2.",
    ),
    (
        re.compile(r"^[Kk]onto (\S+) kan ikke kobles til reskontrokonto (\S+)\.?$"),
        r"Account \1 cannot be mapped to subledger account \2.",
    ),
    (
        re.compile(r"^[Kk]onto (\S+) kan ikke kobles til mva-konto (\S+)\.?$"),
        r"Account \1 cannot be mapped to VAT account \2.",
    ),
    (
        re.compile(
            r"^[Kk]onto (\S+) har avdeling eller produkt i kontonummeret og må føres på (\d{4})\.?$"
        ),
        r"Account \1 encodes a department or product in the account number and must be posted "
        r"to \2.",
    ),
    (
        re.compile(
            r"^[Kk]onto (\S+) kan ikke kobles til (\d{4}): balansekontoer \(klasse 1-2\) "
            r"og resultatkontoer \(klasse 3-8\) kan ikke blandes\.?$"
        ),
        r"Account \1 cannot be mapped to \2: balance-sheet accounts (classes 1-2) and "
        r"income-statement accounts (classes 3-8) cannot be mixed.",
    ),
    (
        re.compile(
            r"^[Kk]onto (\d{4}) \(([^)]+)\) er deaktivert i kontoplanen\. Aktiver den under "
            r"Kontoplan, eller velg et annet kontonummer\.?$"
        ),
        r"Account \1 (\2) is deactivated in the chart of accounts. Reactivate it under "
        r"Chart of accounts, or choose another account number.",
    ),
    (
        re.compile(
            r"^[Kk]onto (\d{4}) brukes av Myntos til noe annet og kan ikke være en bankkonto\.?$"
        ),
        r"Account \1 is reserved by Myntos for another purpose and cannot be a bank account.",
    ),
    (
        re.compile(r"^[Kk]onto (\S+): kontonummeret må være fire siffer, som i NS 4102\.?$"),
        r"Account \1: the account number must be four digits, as in NS 4102.",
    ),
    (
        re.compile(
            r"^[Kk]onto (\S+): kontoklasse 1 til 8 kan brukes; klasse 9 er til intern bruk "
            r"og hører ikke hjemme i hovedboken\.?$"
        ),
        r"Account \1: account classes 1 to 8 may be used; class 9 is for internal use and "
        r"does not belong in the general ledger.",
    ),
    (
        re.compile(
            r"^[Kk]onto (\S+): konto (\d{4}) brukes av Myntos til noe annet og kan ikke være "
            r"en bankkonto\.?$"
        ),
        r"Account \1: account \2 is reserved by Myntos for another purpose and cannot be a "
        r"bank account.",
    ),
    (
        re.compile(
            r"^[Kk]onto (\S+): bare en konto i klasse 1 \(eiendeler\) eller 2 \(gjeld, som "
            r"en driftskreditt\) kan være en bankkonto\.?$"
        ),
        r"Account \1: only an account in class 1 (assets) or class 2 (liabilities, such as a "
        r"credit facility) can be marked as a bank account.",
    ),
    # Note: generic ``konto <id>: <inner>`` wrapping is handled by
    # ``_split_account_wrapper`` in ``error_messages_en`` so unknown Norwegian
    # tails are never silently returned half-translated.
    # --- move.py ---------------------------------------------------------------------
    (
        re.compile(
            r"^Konto (\d{4}) (.+) er bankkontoen ([^,]+), og er merket som bankkonto: "
            r"oversikten regner pengene der med i banken, sammen med 1920\. Bilagene "
            r"står der det gamle programmet førte dem, og nye betalinger føres på 1920\. "
            r"Merkingen kan tas av under Kontoplan\.$"
        ),
        r"Account \1 \2 is bank account \3 and has been marked as a bank account: the "
        r"overview includes funds there together with 1920. Imported vouchers stay where "
        r"the previous system posted them, and new payments are posted to 1920. You can "
        r"change this flag under Chart of accounts.",
    ),
    (
        re.compile(
            r"^Konto (\d{4}) (.+) er bankkontoen (.+?)\. Be en administrator eller "
            r"eier merke den som bankkonto under Kontoplan, så regner oversikten pengene "
            r"der med i banken\.$"
        ),
        r"Account \1 \2 is bank account \3. Ask an administrator or owner to mark it as "
        r"a bank account under Chart of accounts so the overview includes those funds.",
    ),
    (
        re.compile(
            r"^Filene fører på (\d+) kontoer som ikke er i kontoplanen, og bare en "
            r"administrator eller eier kan legge til kontoer\. Be en av dem om å føre "
            r"regnskapet fra filene\.$"
        ),
        r"The files post to \1 accounts that are not in the chart of accounts, and only "
        r"an administrator or owner can add accounts. Ask one of them to post the import.",
    ),
    (
        re.compile(
            r"^Filene fører på (\d+) avdelinger eller produkter som ikke er satt opp i "
            r"Myntos, og bare en administrator eller eier kan sette dem opp\. Be en av "
            r"dem om å føre regnskapet fra filene\.$"
        ),
        r"The files post to \1 departments or products that are not set up in Myntos, "
        r"and only an administrator or owner can create them. Ask one of them to post "
        r"the import.",
    ),
    (
        re.compile(
            r"^Inngående balanse for (\d{4}) \(bilag (\S+)\) reverseres, og en ny føres "
            r"per 1\. januar (\d{4}) fra filen for (\d{4})\. (\d{4}) åpner da med det "
            r"(\d{4}) sluttet med i Myntos\. Kontoene du hadde flyttet i den, er flyttet "
            r"i den nye også \(([^)]+)\)\.$"
        ),
        r"The opening balance for \1 (voucher \2) will be reversed, and a new one will "
        r"be posted as of 1 January \3 from the \4 file. \5 will then open with the "
        r"closing balance of \6 in Myntos. Account remappings you made will be kept "
        r"(\7).",
    ),
    (
        re.compile(
            r"^Inngående balanse for (\d{4}) \(bilag (\S+)\) reverseres, og en ny føres "
            r"per 1\. januar (\d{4}) fra filen for (\d{4})\. (\d{4}) åpner da med det "
            r"(\d{4}) sluttet med i Myntos\.$"
        ),
        r"The opening balance for \1 (voucher \2) will be reversed, and a new one will "
        r"be posted as of 1 January \3 from the \4 file. \5 will then open with the "
        r"closing balance of \6 in Myntos.",
    ),
    (
        re.compile(
            r"^Filen for (\d{4}) har ingen saldoer per 1\. januar: regnskapet i det "
            r"gamle programmet startet i (\d{4}), og det starter på null her også\. Alt "
            r"står i bilagene\. Inngående balanse for (\d{4}) \(bilag (\S+)\) reverseres, "
            r"fordi (\d{4}) nå åpner med det (\d{4}) sluttet med\.$"
        ),
        r"The file for \1 has no opening balances on 1 January: the books in the "
        r"previous system started in \2, so they start at zero here too and everything "
        r"is in the vouchers. The opening balance for \3 (voucher \4) will be reversed "
        r"because \5 now opens with what \6 ended with.",
    ),
    (
        re.compile(
            r"^Filen for (\d{4}) har ingen saldoer per 1\. januar: regnskapet i det "
            r"gamle programmet startet i (\d{4}), og det starter på null her også\. Alt "
            r"står i bilagene\.$"
        ),
        r"The file for \1 has no opening balances on 1 January: the books in the "
        r"previous system started in \2, so they start at zero here too and everything "
        r"is in the vouchers.",
    ),
    (
        re.compile(
            r"^(\d{4}) åpner med det (\d{4}) sluttet med i Myntos\. Saldoene per 1\. "
            r"januar (\d{4}) i filen brukes ikke\.$"
        ),
        r"\1 opens with what \2 closed with in Myntos. The 1 January \3 balances in the "
        r"file will not be used.",
    ),
    (
        re.compile(
            r"^Regnskapet i Myntos starter i (\d{4}), ikke i (\d{4}): (.+) legges til "
            r"foran\.$"
        ),
        r"Accounting in Myntos will start in \1 instead of \2: \3 will be added before "
        r"it.",
    ),
    (
        re.compile(
            r"^Regnskapsåret (\d{4}) er avsluttet i Myntos, og bilag kan bare føres i "
            r"et åpent år\. Gjenåpne det under Årsavslutning, eller ta filen for året ut "
            r"av opplastingen\.$"
        ),
        r"Financial year \1 is closed in Myntos, and vouchers can only be posted in an "
        r"open year. Reopen it under Year-end closing, or remove that year's file from "
        r"the upload.",
    ),
    (
        re.compile(
            r"^Årene (.+) er ferdige i det gamle programmet, men åpne i Myntos\. Avslutt "
            r"dem under Årsavslutning, eldste først: skatten og disponeringen det gamle "
            r"programmet førte, blir stående, og Myntos fører bare det som mangler\.$"
        ),
        r"Years \1 were completed in the previous system, but are still open in Myntos. "
        r"Close them under Year-end closing, oldest first: tax and profit allocations "
        r"posted by the previous system remain as is, and Myntos only posts what is "
        r"missing.",
    ),
    # --- opening_import.py -----------------------------------------------------------
    (
        re.compile(
            r"^Konto (\d{4}) (.+) er gruppert som (\S+) (\S+) i Myntos og som (\S+) "
            r"(\S+) i filen\. Grupperingen bestemmer posten i næringsspesifikasjonen; "
            r"velg den på Kontoplan hvis filens er riktig\.$"
        ),
        r"Account \1 \2 is grouped as \3 \4 in Myntos and as \5 \6 in the file. The "
        r"grouping determines the business statement line; update it under Chart of "
        r"accounts if the file's mapping is correct.",
    ),
    (
        re.compile(
            r"^Filen grupperer (.+) som (\S+) (\S+), som ikke passer en konto i "
            r"(\d{2})xx, gjelder IFRS eller ikke er en post i listen for (\d{4})\. Ny "
            r"konto (\d{4}) får (\S+) (\S+); regnskapsføreren bør se på den\.$"
        ),
        r"The file groups \1 as \2 \3, which does not match an account in \4xx, is an "
        r"IFRS code, or is not in the \5 list. New account \6 receives \7 \8; your "
        r"accountant should review it.",
    ),
    (
        re.compile(
            r"^(.+) er mva som ikke var gjort opp ved årsskiftet\. Den står på 2740 "
            r"Oppgjørskonto merverdiavgift, der betalingen avregner den\.$"
        ),
        r"\1 is unsettled VAT at year-end. It is placed on 2740 VAT settlement account, "
        r"where the payment clears it.",
    ),
    (
        re.compile(
            r"^Kunde- og leverandørsaldoene i filen summerer ikke til saldoen på (\d{4}), "
            r"så kontoen står som én linje uten fordeling på åpne poster\.$"
        ),
        r"Customer and supplier balances in the file do not sum to the balance on \1, "
        r"so the account is entered as a single line without open-item breakdown.",
    ),
    (
        re.compile(
            r"^(\d+) kunder og leverandører med åpne poster i filen finnes ikke i Myntos "
            r"ennå\. Legg dem til, så fordeles 1500 og 2400 på dem\.$"
        ),
        r"\1 customers and suppliers with open items in the file do not exist in Myntos "
        r"yet. Add them so accounts 1500 and 2400 can be broken down by party.",
    ),
    (
        re.compile(
            r"^Saldoene i filen går ikke i null: differansen (.+) kr er underskudd for "
            r"(\d{4}), som det gamle systemet ikke hadde ført mot egenkapitalen\. Det "
            r"står på 2050 Annen egenkapital, slik Myntos sin årsavslutning fører et "
            r"resultat\. For et AS med underskudd kan deler av det høre hjemme på 2080 "
            r"Udekket tap: avklar det med regnskapsføreren\.$"
        ),
        r"Balances in the file do not balance: the difference of \1 NOK is a net loss "
        r"for \2 that the previous system had not transferred to equity. It is placed on "
        r"2050 Other equity, matching Myntos year-end closing. For an AS with a loss, "
        r"part of it may belong on 2080 Uncovered loss: confirm with your accountant.",
    ),
    (
        re.compile(
            r"^Saldoene i filen går ikke i null: differansen (.+) kr er overskudd for "
            r"(\d{4}), som det gamle systemet ikke hadde ført mot egenkapitalen\. Det "
            r"står på 2050 Annen egenkapital, slik Myntos sin årsavslutning fører et "
            r"resultat\. For et AS med underskudd kan deler av det høre hjemme på 2080 "
            r"Udekket tap: avklar det med regnskapsføreren\.$"
        ),
        r"Balances in the file do not balance: the difference of \1 NOK is a net profit "
        r"for \2 that the previous system had not transferred to equity. It is placed on "
        r"2050 Other equity, matching Myntos year-end closing.",
    ),
    (
        re.compile(
            r"^Filen fører samme konto på flere avdelinger eller produktkoder \(([^)]+)\)"
            r"\. Myntos har fire siffer, og inngående balanse føres uten avdeling, så de "
            r"står som egne linjer på samme konto, med koden fra filen i teksten\. "
            r"Bilagene i året får avdelingen når de hentes\.$"
        ),
        r"The file splits the same account across multiple departments or product codes "
        r"(\1). Myntos uses four-digit accounts and opening balances have no department, "
        r"so they appear as separate lines on the same account with the source code in "
        r"the description. Vouchers during the year keep their departments on import.",
    ),
    (
        re.compile(
            r"^(\d+) kontoer i filen finnes ikke i kontoplanen ennå\. Legg dem til med "
            r"navnet og grupperingen fra filen, eller før saldoene på kontoer du "
            r"allerede har\.$"
        ),
        r"\1 accounts in the file do not exist in the chart of accounts yet. Add them "
        r"with the name and grouping from the file, or map the balances to existing "
        r"accounts.",
    ),
    (
        re.compile(
            r"^(.+) er bankkontoen (.+?)\. Merk konto (\d{4}) som bankkonto under "
            r"Kontoplan, så regner oversikten pengene der med i banken\. Bilagene blir "
            r"stående på kontoen\. Vil regnskapsføreren heller ha saldoen på 1920 "
            r"Bankinnskudd, endre kontoen på linja til 1920\.$"
        ),
        r"\1 is bank account \2. Mark account \3 as a bank account under Chart of "
        r"accounts so the overview includes those funds. Vouchers remain on that account. "
        r"If your accountant prefers the balance on 1920 Bank deposits, change the line "
        r"to 1920.",
    ),
    # --- documents.py ----------------------------------------------------------------
    (
        re.compile(
            r"^«([^»]+)» har (\d+) sider før det første bilaget\. De hører ikke til noe "
            r"bilag og legges ikke i bilagsarkivet\.$"
        ),
        r"'\1' has \2 pages before the first voucher. They do not belong to any voucher "
        r"and will not be added to the voucher archive.",
    ),
    (
        re.compile(
            r"^Bilag (\S+): Tripletex-siden sier (.+) i debet, Myntos har (.+)\. Bilaget "
            r"kan være endret i Tripletex etter at SAF-T-filen ble tatt ut; sammenlign "
            r"med en ny SAF-T-fil\. Dokumentet legges likevel på bilaget med samme "
            r"nummer\.$"
        ),
        r"Voucher \1: the Tripletex page shows \2 in debit, while Myntos has \3. The "
        r"voucher may have been changed in Tripletex after the SAF-T export; compare "
        r"with a fresh SAF-T file. The document will still be attached to the matching "
        r"voucher.",
    ),
    (
        re.compile(
            r"^Bilag (\S+) er (\d+) MB med vedleggene, og bilagsarkivet tar høyst (\d+) "
            r"MB i ett dokument\. Det legges ikke på; ta vare på det i Tripletex\.$"
        ),
        r"Voucher \1 is \2 MB including attachments, and the voucher archive accepts at "
        r"most \3 MB per document. It will not be attached; keep a copy from Tripletex.",
    ),
    (
        re.compile(
            r"^(\d+) bilag i utskriften finnes ikke blant bilagene hentet fra Tripletex: "
            r"(.+)\. Hent dem med SAF-T-filen først, og last opp utskriften igjen; det "
            r"som alt er lagt på, hoppes da over\.$"
        ),
        r"\1 vouchers in the printout were not found among vouchers imported from "
        r"Tripletex: \2. Import them with the SAF-T file first and upload the printout "
        r"again; already-attached documents will be skipped.",
    ),
    (
        re.compile(
            r"^(\d+) bilag har bare Tripletex' egen side med posteringene, uten vedlegg, "
            r"og får ingenting i bilagsarkivet: (.+)\.$"
        ),
        r"\1 vouchers contain only Tripletex's own posting page without attachments and "
        r"will not receive a file in the voucher archive: \2.",
    ),
    (
        re.compile(r"^(\d+) bilag har fått det samme dokumentet før, og hoppes over\.$"),
        r"\1 vouchers already have this same document attached and will be skipped.",
    ),
    (
        re.compile(
            r"^(\d+) bilag ble delt på dato da de ble hentet, og dokumentet legges på "
            r"hver del: (.+)\.$"
        ),
        r"\1 vouchers were split by date on import, and the document will be attached "
        r"to each part: \2.",
    ),
    # --- compare.py ------------------------------------------------------------------
    (
        re.compile(
            r"^Sammenlignet fra (.+) til (.+), dagen for det siste bilaget i filen\. "
            r"Inngående balanse er holdt utenfor på begge sider\.$"
        ),
        r"Compared from \1 to \2, the date of the last voucher in the file. Opening "
        r"balances are excluded on both sides.",
    ),
    (
        re.compile(
            r"^Sammenlignet fra (.+?) til (.+?)\. Inngående balanse er holdt utenfor "
            r"på begge sider\.$"
        ),
        r"Compared from \1 to \2. Opening balances are excluded on both sides.",
    ),
    # --- voucher_import/planner.py & dimensions.py -----------------------------------
    (
        re.compile(
            r"^Inngående balanse for (\d{4}) er ikke ført\. Før den fra den samme "
            r"SAF-T-filen på siden Inngående balanse først: bilagene bygger videre på "
            r"den\.$"
        ),
        r"Opening balance for \1 has not been posted. Post it from the same SAF-T file "
        r"on the Opening balance page first, as the vouchers build on it.",
    ),
    (
        re.compile(
            r"^Regnskapsåret (\d{4}) er avsluttet i Myntos, og bilag kan bare føres i "
            r"et åpent år\.$"
        ),
        r"Financial year \1 is closed in Myntos, and vouchers can only be posted in an "
        r"open year.",
    ),
    (
        re.compile(
            r"^Myntos har allerede (\d+) bilag fra ((?>(?:(?! til ).)+)) til "
            r"((?>(?:(?! som ikke kom fra filen\.).)+)) som ikke kom fra filen\. "
            r"Bilagene i filen ville kommet i tillegg, og de samme kjøpene og salgene "
            r"ville stått to ganger\. Hent bilagene til og med dagen før "
            r"((?>(?:(?!, eller reverser ).)+)), eller reverser bilagene i Myntos først\.$"
        ),
        r"Myntos already has \1 vouchers from \2 to \3 that did not come from this file. "
        r"Importing the file would duplicate purchases and sales. Import vouchers up to "
        r"the day before \4, or reverse the existing vouchers in Myntos first.",
    ),
    (
        re.compile(
            r"^(\d+) bilag i filen går ikke i null og kan ikke føres: (.+)\. Ta ut filen "
            r"på nytt; rett dem i det gamle programmet hvis det gjentar seg\.$"
        ),
        r"\1 vouchers in the file do not balance and cannot be posted: \2. Re-export the "
        r"file; fix them in the previous system if this repeats.",
    ),
    (
        re.compile(
            r"^Disse kontoene i filen begynner ikke med et firesifret kontonummer i "
            r"klasse 1 til 8, og Myntos vet ikke hvor de skal: (.+)\.$"
        ),
        r"These accounts in the file do not start with a four-digit account number in "
        r"classes 1-8, so Myntos cannot map them: \1.",
    ),
    (
        re.compile(
            r"^Bilagene bruker mva-koder Myntos ikke fører: (.+)\. Koder for "
            r"kompensasjon \(-K\) gjelder kommuner og ideelle organisasjoner\.$"
        ),
        r"The vouchers use VAT codes that Myntos does not post: \1. Compensation codes "
        r"(-K) apply to municipalities and non-profit organisations.",
    ),
    (
        re.compile(
            r"^(\d+) av linjene har flere mva-koder med grunnlag som til sammen er mer "
            r"enn linjens beløp, så Myntos kan ikke se hvor mye av linjen hver kode "
            r"gjelder\. Bilag (.+)\. Si fra under «Meld feil eller ønsker», så ser vi på "
            r"hvordan det gamle programmet har ført dem\.$"
        ),
        r"\1 lines carry multiple VAT codes whose bases exceed the line amount, so "
        r"Myntos cannot split the line by code. Vouchers \2. Contact us under 'Report "
        r"issue or request' so we can inspect how the previous system posted them.",
    ),
    (
        re.compile(
            r"^Bilagene fører på (\d+) kontoer som ikke finnes i kontoplanen ennå\. Legg "
            r"dem til med navnet og grupperingen fra filen\.$"
        ),
        r"The vouchers post to \1 accounts that do not exist in the chart of accounts "
        r"yet. Add them with the name and grouping from the file.",
    ),
    (
        re.compile(
            r"^Bilagene nevner (\d+) kunder og leverandører som ikke finnes i Myntos "
            r"ennå\. Legg dem til, så får linjene dem\.$"
        ),
        r"The vouchers reference \1 customers and suppliers that do not exist in Myntos "
        r"yet. Add them so the voucher lines link to them.",
    ),
    (
        re.compile(r"^Inngående balanse fører (.+), og bilagene følger den\.$"),
        r"The opening balance maps \1, and the vouchers follow that mapping.",
    ),
    (
        re.compile(
            r"^Filen fører mva på (.+)\. Myntos har en konto for utgående mva \(2700\) "
            r"og en for inngående \(2710\), og linjene står der, med kontoen fra filen i "
            r"teksten\.$"
        ),
        r"The file posts VAT to \1. Myntos uses one account for output VAT (2700) and "
        r"one for input VAT (2710), so those lines are placed there with the source "
        r"account in the description.",
    ),
    (
        re.compile(
            r"^(\d+) av linjene i filen fører omvendt avgiftsplikt \(kode ([^)]+)\) som "
            r"to mva-oppføringer på samme linje, en for mva-en som skal betales og en "
            r"for fradraget, slik Fiken gjør\. Myntos fører dem som en oppføring, med "
            r"linjens beløp som grunnlag når filen har 0, og mva-meldingen får både den "
            r"utgående mva-en og fradraget\.$"
        ),
        r"\1 lines in the file record reverse-charge VAT (code \2) as two VAT entries on "
        r"the same line, one for payable VAT and one for deductible VAT (as Fiken does). "
        r"Myntos posts them as a single entry using the line amount as base when the "
        r"file has 0, so the VAT return includes both output VAT and the deduction.",
    ),
    (
        re.compile(
            r"^(\d+) av linjene i filen har mva-beløpet på motsatt side av linjen\. "
            r"Fiken fører all mva som debet, også på salg; Myntos fører mva-en samme vei "
            r"som linjen, så et salg gir utgående mva og en kreditnota trekker den fra\.$"
        ),
        r"\1 lines in the file place the VAT amount on the opposite side of the line. "
        r"Fiken posts all VAT as debit even on sales; Myntos aligns VAT direction with "
        r"the line so a sale produces output VAT and a credit note subtracts it.",
    ),
    (
        re.compile(
            r"^(\d+) av linjene i filen har grunnlag 0, men mva som er satsen av linjens "
            r"beløp\. Myntos bruker linjens beløp som grunnlag, så mva-meldingen får "
            r"grunnlaget med\.$"
        ),
        r"\1 lines in the file have base 0 while VAT equals the rate times the line "
        r"amount. Myntos uses the line amount as the VAT base so it is included in the "
        r"VAT return.",
    ),
    (
        re.compile(
            r"^(\d+) av linjene i filen har flere mva-koder, som et salg med både 25 og "
            r"15 % mva på samme inntektskonto\. Myntos fører en kode per linje, så hver "
            r"av dem blir en linje per kode på samme konto, med grunnlaget og "
            r"mva-beløpet fra filen\.$"
        ),
        r"\1 lines in the file carry multiple VAT codes, such as a sale with both 25% "
        r"and 15% VAT on one revenue account. Myntos posts one code per line, splitting "
        r"each into one line per code on the same account.",
    ),
    (
        re.compile(
            r"^(\d+) bilag i filen har linjer på flere datoer, som en faktura og "
            r"betalingen av den\. Myntos fører hver dato for seg, med datoen bak "
            r"bilagsnummeret\.$"
        ),
        r"\1 vouchers in the file have lines on multiple dates, such as an invoice and "
        r"its payment. Myntos posts each date separately with the date appended to the "
        r"voucher number.",
    ),
    (
        re.compile(r"^(\d+) bilag er hentet før og hoppes over\.$"),
        r"\1 vouchers were imported previously and will be skipped.",
    ),
    (
        re.compile(r"^(\d+) bilag er datert etter (.+) og blir ikke med nå\.$"),
        r"\1 vouchers are dated after \2 and will not be included now.",
    ),
    (
        re.compile(
            r"^(\d+) bilag er datert før (.+)\. De hører til året før, og er med i "
            r"inngående balanse eller i filen for det året\.$"
        ),
        r"\1 vouchers are dated before \2. They belong to the prior year and are covered "
        r"by the opening balance or that year's file.",
    ),
    (
        re.compile(
            r"^(\d+) linjer har en mva-kode uten mva som ikke kommer med i mva-meldingen "
            r"\(0, 7 eller 20-22\)\. Linjene føres uten kode\.$"
        ),
        r"\1 lines carry a zero-VAT code excluded from the VAT return (0, 7, or 20-22). "
        r"They will be posted without a VAT code.",
    ),
    (
        re.compile(r"^Filen har ingen nye bilag til og med (.+)\.$"),
        r"The file has no new vouchers up to \1.",
    ),
    (
        re.compile(
            r"^Bilagene fører på (\d+) verdier for (.+) som ikke finnes i Myntos ennå\. "
            r"Legg dem til, så får linjene dem: en linje som er ført, kan ikke få en "
            r"avdeling etterpå\.$"
        ),
        r"The vouchers post to \1 values for \2 that do not exist in Myntos yet. Add "
        r"them first so the lines receive them: a posted line cannot be assigned a "
        r"department afterwards.",
    ),
    (
        re.compile(
            r"^Filen sorterer også linjene etter (.+)\. Myntos tar med avdelinger, "
            r"prosjekter, driftsgrener og produkter, og lar resten bli i det gamle "
            r"programmet\.$"
        ),
        r"The file also categorises lines by \1. Myntos imports departments, projects, "
        r"branches, and products, and leaves the rest in the previous system.",
    ),
    (
        re.compile(
            r"^På (\d+) linjer sier linjen selv en annen avdeling enn kontonummeret\. "
            r"Linjens egen avdeling er brukt, som i det gamle programmet\.$"
        ),
        r"On \1 lines, the line specifies a different department than the account "
        r"number. The line's own department is used, matching the previous system.",
    ),
    (
        re.compile(
            r"^(\d+) linjer er delt mellom to verdier i samme dimensjon\. Myntos fører "
            r"en linje på én verdi, og den første i filen er brukt\.$"
        ),
        r"\1 lines are split across two values in the same dimension. Myntos assigns one "
        r"value per line and uses the first value from the file.",
    ),
    (
        re.compile(
            r"^SAF-T-filen er delt i (\d+) deler, og bilagene leses bare fra en fil "
            r"som ikke er delt\. Ta ut filen for en kortere periode, for eksempel et halvår\.?$"
        ),
        r"The SAF-T file is split into \1 parts, and vouchers can only be read from a "
        r"single unsplit file. Export the file for a shorter period, such as six months.",
    ),
    (
        re.compile(
            r"^1 bilag i filen har en linje med 0,00 kr i beløp og mva-beløp samtidig, "
            r"som ikke kan føres: (.+?)\. Rett bilaget i det gamle programmet eller ta ut "
            r"filen på nytt\.$"
        ),
        r"1 voucher in the file has a line with both NOK 0.00 amount and a VAT amount, "
        r"which cannot be posted: \1. Fix the voucher in the previous system or export "
        r"the file again.",
    ),
    (
        re.compile(
            r"^(\d+) bilag i filen har en linje med 0,00 kr i beløp og mva-beløp samtidig, "
            r"som ikke kan føres: (.+?)\. Rett bilaget i det gamle programmet eller ta ut "
            r"filen på nytt\.$"
        ),
        r"\1 vouchers in the file have a line with both NOK 0.00 amount and a VAT amount, "
        r"which cannot be posted: \2. Fix the vouchers in the previous system or export "
        r"the file again.",
    ),
    (
        re.compile(
            r"^1 bilag i filen har en ugyldig mva-sats som ikke kan føres: (.+?)\. "
            r"Rett bilaget i det gamle programmet eller ta ut filen på nytt\.?$"
        ),
        r"1 voucher in the file has an invalid VAT rate that cannot be posted: \1. "
        r"Fix the voucher in the previous system or export the file again.",
    ),
    (
        re.compile(
            r"^(\d+) bilag i filen har en ugyldig mva-sats som ikke kan føres: (.+?)\. "
            r"Rett bilaget i det gamle programmet eller ta ut filen på nytt\.?$"
        ),
        r"\1 vouchers in the file have an invalid VAT rate that cannot be posted: \2. "
        r"Fix the vouchers in the previous system or export the file again.",
    ),
    (
        re.compile(r"^kildekonto (.+?) er oppgitt flere ganger i kontokoblingen$"),
        r"Source account \1 is specified multiple times in the account mapping.",
    ),
)
