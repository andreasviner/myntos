"""English translations for accrual, fixed asset, manual voucher, and invoice/VAT checks."""

from __future__ import annotations

import re

from myntos.core.findings_en.arsoppgjor import _line_patterns

EXACT_EN: dict[str, str] = {
    # anlegg/register.py
    "en fast teknisk installasjon hører til en bygning i saldogruppe h eller i "
    "(skatteloven § 14-41 første ledd j)": (
        "A permanent technical installation belongs to a building in depreciation group "
        "h or i (Tax Act Section 14-41(1)(j))."
    ),
    # manuelt_bilag/service.py
    "Bilaget mangler tekst. Skriv kort hva det er, som «Avskrivning 2026».": (
        "The voucher is missing a description. Write a short description, such as "
        "'Depreciation 2026'."
    ),
    "Skriv hvorfor bilaget føres. Et bilag uten kvittering eller faktura skal dokumenteres "
    "med årsaken til føringen (bokføringsforskriften § 5-12), og for et anslag også hvordan "
    "det er beregnet (§ 6-4).": (
        "Explain why this voucher is being posted. A voucher without a receipt or invoice "
        "must document the reason for posting (Bookkeeping Regulation Section 5-12), and "
        "for an estimate also how it was calculated (Section 6-4)."
    ),
    "Et bilag har minst to linjer: noe i debet og noe i kredit.": (
        "A voucher must have at least two lines: a debit entry and a credit entry."
    ),
    "Skriv hvorfor bilaget reverseres. En retting skal dokumenteres med årsaken "
    "(bokføringsforskriften § 5-12).": (
        "Explain why this voucher is being reversed. A correction must document the reason "
        "(Bookkeeping Regulation Section 5-12)."
    ),
    # faktura/date_checks.py & redate.py
    "et nytt salgsdokument skal som hovedregel dateres på utstedelsesdatoen "
    "(bokføringsforskriften § 5-1-3). Tilbakedatering er bare lov innen de første 15 "
    "virkedagene i måneden, og da til siste dato i forrige måned dersom leveringen skjedde "
    "før månedsskiftet. Ble fakturaen opprinnelig utstedt i et annet program på denne "
    "datoen, bør den i stedet bokføres med originalfakturaen som bilag under Betalinger "
    "eller Hent regnskap": (
        "A new sales document must generally be dated on its issue date (Bookkeeping "
        "Regulation Section 5-1-3). Backdating is only permitted within the first 15 "
        "business days of a month, and then only to the last day of the previous month "
        "when delivery occurred before month-end. If the invoice was originally issued in "
        "another system on this date, book the original invoice under Payments or Import "
        "accounting instead."
    ),
    "finner ingen åpen periode å overføre eksisterende innbetalinger i. Lås opp perioden "
    "under Periodelås først": (
        "No open period is available to transfer existing payments into. Unlock the "
        "period under Period locks first."
    ),
}

PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    # --- periodisering/service/preview.py --------------------------------------------
    (
        re.compile(
            r"^Omklassifiseringen \((\d{4}-\d{2}-\d{2})\) faller etter oppløsningsdatoen "
            r"(\d{2}\.\d{2}\.\d{4})\.$"
        ),
        r"The reclassification (\1) falls after the dissolution date (\2).",
    ),
    (
        re.compile(
            r"^Termin (\d+) \((\d{4}-\d{2}-\d{2})\) faller etter oppløsningsdatoen "
            r"(\d{2}\.\d{2}\.\d{4})\.$"
        ),
        r"Installment \1 (\2) falls after the dissolution date (\3).",
    ),
    (
        re.compile(
            r"^Selskapets første regnskapsår i Myntos er (\d{4}), så omklassifiseringen "
            r"i (\d{4}) kan ikke bokføres\.$"
        ),
        r"The company's first financial year in Myntos is \1, so the reclassification "
        r"in \2 cannot be posted.",
    ),
    (
        re.compile(
            r"^Selskapets første regnskapsår i Myntos er (\d{4}), så termin (\d+) i "
            r"(\d{4}) kan ikke bokføres\.$"
        ),
        r"The company's first financial year in Myntos is \1, so installment \2 in \3 "
        r"cannot be posted.",
    ),
    (
        re.compile(
            r"^Regnskapsåret (\d{4}) er avsluttet\. Bilag i (\d{4}) kan ikke bokføres "
            r"før året eventuelt gjenåpnes under Årsavslutning\.$"
        ),
        r"Financial year \1 is closed. Vouchers in \2 cannot be posted unless the year "
        r"is reopened under Year-end closing.",
    ),
    (
        re.compile(
            r"^Regnskapsåret (\d{4}) er ikke åpnet ennå og åpnes automatisk når "
            r"terminene i det året bokføres\.$"
        ),
        r"Financial year \1 has not been opened yet and will open automatically when "
        r"installments in that year are posted.",
    ),
    (
        re.compile(
            r"^Konto (\d{4}) (.+) finnes ikke i kontoplanen ennå og blir lagt til "
            r"automatisk når planen opprettes\.$"
        ),
        r"Account \1 \2 does not exist in the chart of accounts yet and will be added "
        r"automatically when the schedule is created.",
    ),
    # --- faktura/service/date_checks.py, redate.py, mva/etterfakturering.py ----------
    (
        re.compile(
            r"^fakturadatoen \((\d{2}\.\d{2}\.\d{4})\) er tidligere enn leveringsdatoen "
            r"\((\d{2}\.\d{2}\.\d{4})\)\. Salgsdokument med merverdiavgift kan som "
            r"hovedregel ikke utstedes før levering$"
        ),
        r"Invoice date (\1) is earlier than delivery date (\2). Sales documents with VAT "
        r"cannot generally be issued before delivery.",
    ),
    (
        re.compile(
            r"^mva-meldingen for (.+) er allerede sendt inn\. Kontroller om du må sende "
            r"en endringsmelding under Mva etterpå$"
        ),
        r"The VAT return for \1 has already been submitted. Check whether you need to "
        r"submit a corrected VAT return under VAT afterwards.",
    ),
    (
        re.compile(
            r"^det finnes allerede utstedte dokumenter i (\d{4}) med en senere dato "
            r"\((\d{2}\.\d{2}\.\d{4})\)\. Kontroller at fakturadato og nummerrekkefølge "
            r"er i samsvar med bokføringsreglene$"
        ),
        r"Issued documents already exist in \1 with a later date (\2). Verify that the "
        r"invoice date and numbering sequence comply with Norwegian bookkeeping rules.",
    ),
    (
        re.compile(
            r"^kreditnotaen får dagens dato \((\d{2}\.\d{2}\.\d{4})\) etter "
            r"bokføringsforskriften § 5-2-7 og GBS 1 \(kreditnotaer tilbakedateres "
            r"ikke\)\. Fordi opprinnelig faktura var datert (\d{2}\.\d{2}\.\d{4}), føres "
            r"kreditnotaen i inneværende periode og ikke i den opprinnelige måneden$"
        ),
        r"The credit note is dated today (\1) under Bookkeeping Regulation Section 5-2-7 "
        r"and GBS 1 (credit notes are not backdated). Because the original invoice was "
        r"dated \2, the credit note is posted in the current period rather than the "
        r"original month.",
    ),
    (
        re.compile(
            r"^ny fakturadato \((\d{2}\.\d{2}\.\d{4})\) er den samme som dagens "
            r"fakturadato\. Velg en annen dato for å flytte fakturaen$"
        ),
        r"The new invoice date (\1) is the same as the current invoice date. Choose a "
        r"different date to redate the invoice.",
    ),
    (
        re.compile(
            r"^faktura (\S+) er allerede sendt til kunden via (.+)\. Når du endrer dato, "
            r"opprettes både en kreditnota og en ny faktura med nytt fakturanummer og ny "
            r"KID\. Husk å sende begge dokumentene til kunden$"
        ),
        r"Invoice \1 has already been sent to the customer via \2. Changing the date "
        r"creates both a credit note and a new invoice with a new invoice number and KID. "
        r"Remember to send both documents to the customer.",
    ),
    (
        re.compile(
            r"^selskapet er ikke registrert i Merverdiavgiftsregisteret på "
            r"(\d{2}\.\d{2}\.\d{4})\. Aktiver mva-registrering først$"
        ),
        r"The company is not registered in the VAT Register on \1. Enable VAT "
        r"registration first.",
    ),
    (
        re.compile(
            r"^kunden har allerede betalt (.+) på faktura (\S+)\. Innbetalingen "
            r"overføres automatisk til ny faktura (\S+) slik at bare mva-differansen "
            r"\(([^)]+)\) står åpen$"
        ),
        r"The customer has already paid \1 on invoice \2. The payment will be transferred "
        r"automatically to new invoice \3 so that only the VAT difference (\4) remains "
        r"open.",
    ),
    # --- anlegg/avskrivning.py & register.py -----------------------------------------
    (
        re.compile(r"^Selskapet har ikke noe regnskapsår (\d{4}) i Myntos\.$"),
        r"The company does not have financial year \1 in Myntos.",
    ),
    (
        re.compile(
            r"^Regnskapsåret (\d{4}) varer til ([^.]+(?:\.\d{2}\.\d{4})?)\. "
            r"Avskrivningene føres når året er over, fordi kjøp og salg fram til "
            r"årsskiftet endrer saldoen\.$"
        ),
        r"Financial year \1 runs until \2. Post depreciation after the year has ended, "
        r"since additions and disposals up to year-end change the balance.",
    ),
    (
        re.compile(
            r"^Regnskapsåret (\d{4}) er avsluttet, og et avsluttet år tar ikke imot "
            r"bilag\. Gjenåpne det under Årsavslutning hvis avskrivningene må føres eller "
            r"rettes\.$"
        ),
        r"Financial year \1 is closed and does not accept new vouchers. Reopen it under "
        r"Year-end closing if depreciation must be posted or corrected.",
    ),
    (
        re.compile(
            r"^Myntos har satsene og beløpsgrensene fra inntektsåret (\d{4}), og regner "
            r"ikke ut avskrivninger for (\d{4})\.$"
        ),
        r"Myntos holds tax depreciation rates and thresholds from income year \1 onwards "
        r"and does not calculate depreciation for \2.",
    ),
    (
        re.compile(
            r"^Satsene for (\d{4}) er ikke kontrollert mot loven ennå\. Myntos bruker "
            r"satsene fra (\d{4}); sjekk at de ikke er endret i statsbudsjettet\.$"
        ),
        r"Tax depreciation rates for \1 have not been verified against legislation yet. "
        r"Myntos is using the \2 rates; verify that they were not changed in the national "
        r"budget.",
    ),
    (
        re.compile(
            r"^Anleggsregisteret begynner i (\d{4})\. Avskrivningene for (\d{4}) ble "
            r"ført i det gamle programmet\.$"
        ),
        r"The fixed asset register starts in \1. Depreciation for \2 was posted in the "
        r"previous accounting system.",
    ),
    (
        re.compile(
            r"^«([^»]+)» ble levert før (\d{4}), det første året registeret dekker, og "
            r"har ingen skattemessig verdi ved inngangen til året\. Oppgi den på "
            r"driftsmidlet\.$"
        ),
        r"'\1' was delivered before \2, the first year covered by the register, and has "
        r"no opening tax value. Enter the opening tax value on the asset.",
    ),
    (
        re.compile(
            r"^Konto (\d{4}) finnes ikke i kontoplanen\. Legg den til, eller flytt "
            r"driftsmidlene som står på den til en konto som finnes\.$"
        ),
        r"Account \1 does not exist in the chart of accounts. Add it, or move the assets "
        r"assigned to it to an existing account.",
    ),
    (
        re.compile(
            r"^Det er ikke ført avskrivninger fra registeret for (.+)\. Saldoen er da "
            r"regnet uten avskrivning de årene; før dem først hvis de skulle vært tatt\.$"
        ),
        r"Depreciation has not been posted from the register for \1. The balance is "
        r"calculated without depreciation for those years; post them first if they should "
        r"have been claimed.",
    ),
    (
        re.compile(r"^Beløpet for saldo (\S+) er ikke et gyldig kronebeløp\.$"),
        r"The amount for depreciation group \1 is not a valid NOK amount.",
    ),
    (
        re.compile(r"^Det finnes ingen saldo (\S+) i (\d{4})\.$"),
        r"Depreciation group \1 does not exist in \2.",
    ),
    (
        re.compile(r"^(.+): høyst ([^ ]+) kan avskrives i (\d{4})\.$"),
        r"\1: at most \2 can be depreciated in \3.",
    ),
    (
        re.compile(
            r"^(.+): minst ([^ ]+) og høyst ([^ ]+) av den negative saldoen skal "
            r"inntektsføres\.$"
        ),
        r"\1: at least \2 and at most \3 of the negative balance must be recognised as "
        r"income.",
    ),
    (
        re.compile(r"^(.+): her er det ingenting å velge i (\d{4})\.$"),
        r"\1: there is no depreciation choice to make in \2.",
    ),
    (
        re.compile(
            r"^Konto (\d{4}) står med ([^ ]+) i regnskapet, men registeret har ([^ ]+) "
            r"på den før årets avskrivning\. Det kan være et kjøp som ikke er registrert, "
            r"et salg ført på en annen konto, eller en inngående saldo som ikke stemmer "
            r"med balansen\.$"
        ),
        r"Account \1 shows \2 in the ledger, while the register holds \3 before this "
        r"year's depreciation. There may be an unregistered purchase, a disposal posted to "
        r"another account, or an opening balance that does not match the balance sheet.",
    ),
    (
        re.compile(
            r"^Disse bilagene fører noe på en konto for anleggsmidler uten at det står i "
            r"registeret: (.+)\. Registrer driftsmidlet, og knytt det til bilaget\.$"
        ),
        r"These vouchers post to a fixed asset account without a matching asset in the "
        r"register: \1. Register the fixed asset and link it to the voucher.",
    ),
    (
        re.compile(
            r"^Kostet under ([^ ]+(?: [^ ]+)*) kroner: (.+)\. Slike kjøp kan også føres "
            r"som kostnad med en gang \(skatteloven § 14-40 annet ledd\)\. Påkostning på "
            r"et driftsmiddel som avskrives, skal likevel på saldo\.$"
        ),
        r"Cost below NOK \1: \2. Such purchases may also be expensed immediately (Tax "
        r"Act Section 14-40(2)). Improvements to a depreciable asset must still be "
        r"capitalised.",
    ),
    (
        re.compile(
            r"^Avskrivningene for (\d{4}) er ført, men registeret gir ikke lenger det "
            r"samme bilaget\. Rett dem hvis endringen i registeret er riktig\.$"
        ),
        r"Depreciation for \1 has already been posted, but the register now produces a "
        r"different voucher. Correct the depreciation entry if the register changes are "
        r"intended.",
    ),
    (
        re.compile(r"^Registeret har ingen avskrivning å føre for (\d{4})\.$"),
        r"The fixed asset register has no depreciation to post for \1.",
    ),
    (
        re.compile(
            r"^Anleggsregisteret har avskrivninger for (\d{4}) som ikke er ført "
            r"\(([^)]+) kr\)\. Før dem under Anlegg før året avsluttes; et avsluttet år "
            r"tar ikke imot flere bilag\.$"
        ),
        r"The fixed asset register has unposted depreciation for \1 (\2 NOK). Post it "
        r"under Fixed assets before closing the year, as a closed year does not accept "
        r"more vouchers.",
    ),
    (
        re.compile(r"^konto (\d{4}) finnes ikke i kontoplanen$"),
        r"Account \1 does not exist in the chart of accounts.",
    ),
    (
        re.compile(
            r"^konto (\d{4}) er ikke en konto for anleggsmidler\. Driftsmidler står på "
            r"kontoene 1000 til 1299 i kontoplanen$"
        ),
        r"Account \1 is not a fixed asset account. Fixed assets belong on accounts "
        r"1000-1299 in the chart of accounts.",
    ),
    # --- manuelt_bilag/service.py & tax_codes.py -------------------------------------
    (
        re.compile(
            r"^Regnskapsåret (\d{4}) er avsluttet, og et avsluttet år tar ikke imot "
            r"bilag\. Hører justeringen til det året, gjenåpne det under Årsavslutning "
            r"først\. Er årsregnskapet fastsatt, føres rettingen i inneværende år\.$"
        ),
        r"Financial year \1 is closed and does not accept new vouchers. If the adjustment "
        r"belongs to that year, reopen it under Year-end closing first. If the annual "
        r"accounts are already approved, post the correction in the current year.",
    ),
    (
        re.compile(
            r"^Selskapets første regnskapsår i Myntos er (\d{4}), så det går ikke an å "
            r"føre på (\d{4})\. Det som skjedde før, hører hjemme i inngående balanse\.$"
        ),
        r"The company's first financial year in Myntos is \1, so you cannot post in \2. "
        r"Earlier balances belong in the opening balance.",
    ),
    (
        re.compile(
            r"^Regnskapsåret (\d{4}) er ikke åpnet i Myntos ennå\. Det åpnes når bilaget "
            r"føres\.$"
        ),
        r"Financial year \1 is not open in Myntos yet. It will be opened automatically "
        r"when the voucher is posted.",
    ),
    (
        re.compile(
            r"^Bilaget er datert (\d{4}-\d{2}-\d{2}), som er fram i tid\. Det går an, "
            r"men et bilag dateres normalt den dagen det gjelder\.$"
        ),
        r"The voucher is dated \1, which is in the future. This is allowed, though "
        r"vouchers are normally dated on the date they relate to.",
    ),
    (
        re.compile(r"^Begrunnelsen kan være høyst (\d+) tegn\.$"),
        r"The explanation can be at most \1 characters.",
    ),
    (
        re.compile(
            r"^Konto (\d{4}) \(([^)]+)\) finnes ikke i kontoplanen ennå og opprettes "
            r"automatisk når bilaget bokføres\.$"
        ),
        r"Account \1 (\2) does not exist in the chart of accounts yet and will be created "
        r"automatically when the voucher is posted.",
    ),
    (
        re.compile(
            r"^Linjen på (\d{4}) har ingen kunde eller leverandør\. Da endres saldoen på "
            r"kontoen uten at noen part skylder mer eller mindre, og reskontroen stemmer "
            r"ikke lenger med kontoen\. Velg parten hvis føringen gjelder én\.$"
        ),
        r"The line on account \1 has no customer or supplier selected. That changes the "
        r"control account balance without updating any party balance, causing the "
        r"subledger to go out of sync. Select the party if the entry belongs to one.",
    ),
    (
        re.compile(
            r"^Bilaget fører på (.+)\. Betalinger føres i registeret under Kontantstrøm, "
            r"der de får kategori og kan avstemmes mot kontoutskriften\. Et manuelt "
            r"bilag på bankkontoen passer for omklassifiseringer og rettinger\.$"
        ),
        r"This voucher posts to \1. Payments are normally recorded under Cash flow so "
        r"they get categories and can be reconciled against bank statements. A manual "
        r"voucher on a bank account is suitable for reclassifications and corrections.",
    ),
    (
        re.compile(
            r"^Bilaget har mva-kode og kommer med i mva-meldingen for terminen "
            r"(\d{4}-\d{2}-\d{2}) hører til\. Er den terminen allerede sendt, viser "
            r"mva-siden at den er endret etter innsending\.$"
        ),
        r"This voucher carries a VAT code and will be included in the VAT return for the "
        r"period containing \1. If that period has already been submitted, the VAT page "
        r"will show that it changed after filing.",
    ),
    (
        re.compile(r"^Debet (\S+) og kredit (\S+) går ikke i null \(differanse (\S+)\)\.$"),
        r"Debit \1 and credit \2 do not balance (difference \3).",
    ),
    (
        re.compile(
            r"^Bilag (\S+) er selv en reversering\. Den reverseres ikke; før det som "
            r"skal stå, som et nytt manuelt bilag\.$"
        ),
        r"Voucher \1 is itself a reversal. It cannot be reversed; post the intended "
        r"entry as a new manual voucher.",
    ),
    (
        re.compile(
            r"^Bilag (\S+) er allerede reversert eller rettet\. Rett det nyeste bilaget "
            r"i stedet\.$"
        ),
        r"Voucher \1 has already been reversed or corrected. Correct the latest voucher "
        r"instead.",
    ),
    (
        re.compile(
            r"^Bilag (\S+) er i regnskapsåret (\d{4}), som er avsluttet, og reverseringen "
            r"skal stå i samme periode\. Før rettingen som et nytt manuelt bilag i "
            r"inneværende år, eller gjenåpne året under Årsavslutning\.$"
        ),
        r"Voucher \1 is in financial year \2, which is closed, and the reversal must sit "
        r"in the same period. Post the correction as a new manual voucher in the current "
        r"year, or reopen the year under Year-end closing.",
    ),
    # Line-level manual voucher findings
    *_line_patterns(
        r"kontoen finnes ikke i kontoplanen\. Legg den til under Kontoplan, eller før "
        r"på kontoen den hører sammen med\.",
        "this account does not exist in the chart of accounts. Add it under Chart of "
        "accounts, or post to the account it belongs to.",
    ),
    *_line_patterns(
        r"(.+) er deaktivert\. Aktiver den under Kontoplan, eller velg en annen konto\.",
        r"\1 is inactive. Activate it under Chart of accounts, or choose another account.",
    ),
    *_line_patterns(
        r"mva føres ikke rett på (\d{4})\. Velg mva-kode på linjen det gjelder, så lager "
        r"Myntos mva-linjen selv og mva-meldingen og kontoene stemmer med hverandre\.",
        r"VAT must not be posted directly to \1. Select a VAT code on the base line so "
        r"Myntos generates the VAT line automatically and the VAT return matches the "
        r"ledger.",
    ),
    *_line_patterns(
        r"(\d{4}) (.+) føres av årsavslutningen selv\. Ført her ville årsavslutningen "
        r"nekte å avslutte året\.",
        r"\1 \2 is posted automatically by year-end closing. Posting it here would block "
        r"closing the year.",
    ),
    *_line_patterns(
        r"(.+) avregnes mot en annen konto enn (\d{4}), så saldoen hos parten ville ikke "
        r"stemt med kontoen\.",
        r"\1 settles against an account other than \2, so the party balance would not "
        r"match the control account.",
    ),
    *_line_patterns(
        r"mva-kode (\S+) har ingen sats (\d{4}-\d{2}-\d{2})\.",
        r"VAT code \1 has no effective rate on \2.",
    ),
    *_line_patterns(
        r"mva-kode (\S+) finnes ikke for dette selskapet\.",
        r"VAT code \1 does not exist for this company.",
    ),
    *_line_patterns(
        r"Myntos vet ikke hvordan mva-kode (\S+) skal føres, og fører den ikke i et "
        r"manuelt bilag\.",
        r"Myntos does not know how to post VAT code \1 and will not post it in a manual "
        r"voucher.",
    ),
    *_line_patterns(
        r"mva-kode (\S+) er mva betalt ved innførsel, der hele beløpet er avgiften\. "
        r"Den føres i registeret som «Mva ved innførsel»\.",
        r"VAT code \1 is import VAT where the entire amount is the tax. Record it in the "
        r"register under 'Import VAT'.",
    ),
    *_line_patterns(
        r"mva-kode (\S+) er omvendt avgiftsplikt uten fradrag, der avgiften blir en "
        r"kostnad på en linje av sin egen\. Den føres i registeret\.",
        r"VAT code \1 is non-deductible reverse-charge VAT where the tax becomes its own "
        r"expense line. Record it in the register.",
    ),
    *_line_patterns(
        r"privatperson uten organisasjonsnummer kan ikke bruke mva-kode (\S+)\. Bruk "
        r"mva-kode 0 \(ingen mva\)\.",
        r"a private individual without an organisation number cannot use VAT code \1. "
        r"Use VAT code 0 (no VAT).",
    ),
    *_line_patterns(
        r"selskapet var ikke mva-registrert i terminen (\d{4}-\d{2}-\d{2}) tilhører "
        r"\(registrert fra (\d{4}-\d{2}-\d{2})\), så mva-kode 6 hører ikke hjemme i en "
        r"mva-melding for denne datoen\. Før uten mva-kode \(eller kode 0\), eller "
        r"omposter til kode 6 i første mva-termin under MVA-justeringer\.",
        r"the company was not VAT-registered in the period containing \1 (registered "
        r"from \2), so VAT code 6 does not belong in a VAT return for this date. Post "
        r"without a VAT code (or code 0), or reclassify to code 6 in the first VAT period "
        r"under VAT adjustments.",
    ),
    *_line_patterns(
        r"selskapet var ikke mva-registrert (\d{4}-\d{2}-\d{2}), så det leveres ingen "
        r"alminnelig mva-melding å rapportere mva-kode 6 i\. Før uten mva-kode \(eller "
        r"kode 0\)\.",
        r"the company was not VAT-registered on \1, so no ordinary VAT return is filed "
        r"to report VAT code 6. Post without a VAT code (or code 0).",
    ),
    *_line_patterns(
        r"selskapet var ikke mva-registrert (\d{4}-\d{2}-\d{2}), så mva-kode (\S+) kan "
        r"ikke brukes: den gir fradrag eller krever inn mva\.",
        r"the company was not VAT-registered on \1, so VAT code \2 cannot be used: it "
        r"claims input VAT or charges output VAT.",
    ),
    # Standalone vatstatus.code_refusal_reason forms (outside manual voucher line prefix)
    (
        re.compile(
            r"^privatperson uten organisasjonsnummer kan ikke bruke mva-kode (\S+)\. "
            r"Bruk mva-kode 0 \(ingen mva\)\.?$"
        ),
        r"A private individual without an organisation number cannot use VAT code \1. "
        r"Use VAT code 0 (no VAT).",
    ),
    (
        re.compile(
            r"^selskapet var ikke mva-registrert i terminen (\d{4}-\d{2}-\d{2}) tilhører "
            r"\(registrert fra (\d{4}-\d{2}-\d{2})\), så mva-kode 6 hører ikke hjemme i "
            r"en mva-melding for denne datoen\. Før uten mva-kode \(eller kode 0\), eller "
            r"omposter til kode 6 i første mva-termin under MVA-justeringer\.?$"
        ),
        r"The company was not VAT-registered in the period containing \1 (registered "
        r"from \2), so VAT code 6 does not belong in a VAT return for this date. Post "
        r"without a VAT code (or code 0), or reclassify to code 6 in the first VAT period "
        r"under VAT adjustments.",
    ),
    (
        re.compile(
            r"^selskapet var ikke mva-registrert (\d{4}-\d{2}-\d{2}), så det leveres "
            r"ingen alminnelig mva-melding å rapportere mva-kode 6 i\. Før uten mva-kode "
            r"\(eller kode 0\)\.?$"
        ),
        r"The company was not VAT-registered on \1, so no ordinary VAT return is filed "
        r"to report VAT code 6. Post without a VAT code (or code 0).",
    ),
    (
        re.compile(
            r"^selskapet var ikke mva-registrert (\d{4}-\d{2}-\d{2}), så mva-kode (\S+) "
            r"kan ikke brukes: den gir fradrag eller krever inn mva\.?$"
        ),
        r"The company was not VAT-registered on \1, so VAT code \2 cannot be used: it "
        r"claims input VAT or charges output VAT.",
    ),
)
