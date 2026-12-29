"""English translations for year-end closing, opening balance, and farm inventory findings."""

from __future__ import annotations

import re

EXACT_EN: dict[str, str] = {
    # closing.py
    "Selskapet har ingen registrert organisasjonsform, og disponeringen av resultatet "
    "avhenger av den. Hent opplysningene fra Enhetsregisteret under Selskapet.": (
        "The company has no registered legal form, and allocation of profit or loss "
        "depends on it. Fetch company details from the Central Coordinating Register "
        "under Company."
    ),
    "Skattekostnaden kan ikke være negativ.": "Tax expense cannot be negative.",
    "Skattekostnaden har brøkdeler av et øre.": "Tax expense has fractions of an øre.",
    "Et enkeltpersonforetak betaler ikke skatt selv. Skatten er innehaverens og føres ikke "
    "i foretakets regnskap.": (
        "A sole proprietorship (ENK) does not pay income tax itself. Income tax is "
        "personal to the owner and is not posted in the business accounts."
    ),
    "Midlertidige forskjeller har brøkdeler av et øre.": (
        "Temporary differences have fractions of an øre."
    ),
    "Et enkeltpersonforetak fører ikke utsatt skatt i foretakets regnskap.": (
        "A sole proprietorship (ENK) does not record deferred tax in the business accounts."
    ),
    "Det er ikke ført noen skattekostnad. Et aksjeselskap med overskudd skal normalt "
    "kostnadsføre betalbar skatt (og eventuelt utsatt skatt) før resultatet disponeres.": (
        "No tax expense has been entered. A private limited company (AS) with a profit "
        "normally recognises payable tax (and deferred tax if applicable) before "
        "allocating net profit."
    ),
    # opening.py
    "Selskapet har ikke noe regnskapsår i Myntos.": (
        "The company does not have a financial year in Myntos."
    ),
    "Inngående balanse har ingen linjer.": "The opening balance has no lines.",
    # buskap.py
    "Tellingen har ingen linjer for 31. desember.": (
        "The inventory count has no lines for 31 December."
    ),
    # uttak.py
    "Et aksjeselskap har ingen privatkonto: det eieren tar ut av selskapet er lønn, lån "
    "eller utbytte, og føres som det. Private uttak gjelder enkeltpersonforetak.": (
        "A private limited company (AS) has no drawings account: what an owner takes out "
        "is salary, a loan, or a dividend, and must be booked accordingly. Private "
        "withdrawals apply to sole proprietorships (ENK)."
    ),
    "Listen over private uttak har ingen linjer.": (
        "The list of private withdrawals has no lines."
    ),
    "Uttaket er avgiftspliktig her, og mva-grunnlaget er det produktet ville fått ved salg "
    "(merverdiavgiftsloven § 4-9). Normene er skattereglenes verdi; er omsetningsverdien en "
    "annen, før den i stedet.": (
        "This withdrawal is subject to VAT, and the VAT base is the product's fair market "
        "sale price (VAT Act Section 4-9). Standard rates reflect tax valuation rules; if "
        "the market value differs, enter that instead."
    ),
    "Uttaket kommer med i mva-meldingen for terminen datoen hører til. Er den terminen "
    "allerede sendt, viser mva-siden forskjellen.": (
        "The withdrawal will be included in the VAT return for the period of its date. If "
        "that period has already been submitted, the VAT page will show the difference."
    ),
}

# Prefix patterns for line-numbered findings ("Linje N (konto XXXX)", "Linje N",
# "Inngående linje N") mapped to clean English prefixes.
_LINE_PREFIX_EN = (
    (r"Inngående linje (\d+)", r"Opening line \1"),
    (r"Linje (\d+) \(konto ([^)]+)\)", r"Line \1 (account \2)"),
    (r"Linje (\d+)", r"Line \1"),
)


def _line_patterns(
    body_regex: str,
    body_en: str,
) -> tuple[tuple[re.Pattern[str], str], ...]:
    """Expand a line-level Norwegian finding across all ``where`` prefix variants."""
    out: list[tuple[re.Pattern[str], str]] = []
    for prefix_nb, prefix_en in _LINE_PREFIX_EN:
        # Shift group numbers in body_en by the number of capture groups in prefix_nb.
        prefix_groups = re.compile(prefix_nb).groups

        def _shift(match: re.Match[str], offset: int = prefix_groups) -> str:
            return f"\\{int(match.group(1)) + offset}"

        shifted_en = re.sub(r"\\(\d+)", _shift, body_en)
        out.append((re.compile(rf"^{prefix_nb}: {body_regex}$"), f"{prefix_en}: {shifted_en}"))
    return tuple(out)


PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    # --- closing.py ------------------------------------------------------------------
    (
        re.compile(
            r"^Selskapet er oppløst, og regnskapet slutter "
            r"(\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})\. Dette er "
            r"selskapets siste regnskapsår: ingen nye år åpnes etter at det er avsluttet\.$"
        ),
        r"The company has been dissolved, and the accounts end on \1. This is the "
        r"company's final financial year: no new year will be opened after it is closed.",
    ),
    (
        re.compile(
            r"^Et oppløst selskap skal ikke eie eller skylde noe\. Disse kontoene har "
            r"fortsatt saldo: (.+)\. Er det utbetalingen til aksjonærene eller et siste "
            r"oppgjør som mangler, før det før du avslutter året\.$"
        ),
        r"A dissolved company should not own assets or owe liabilities. These accounts "
        r"still have balances: \1. If a final payout to shareholders or settlement is "
        r"missing, post it before closing the year.",
    ),
    (
        re.compile(r"^Regnskapsåret (\d{4}) er allerede avsluttet\.$"),
        r"Financial year \1 is already closed.",
    ),
    (
        re.compile(
            r"^Regnskapsåret (\d{4}) varer til "
            r"(\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})\. Et år avsluttes etter "
            r"at det er over, ellers låses det mens det fortsatt skjer ting\.$"
        ),
        r"Financial year \1 runs until \2. Close a year only after it has ended, otherwise "
        r"it would be locked while transactions are still occurring.",
    ),
    (
        re.compile(
            r"^Regnskapsåret (\d{4}) er ikke avsluttet\. Årene avsluttes i rekkefølge, "
            r"fordi egenkapitalen ved årets start kommer fra året før\.$"
        ),
        r"Financial year \1 is not closed yet. Close years in chronological order, because "
        r"opening equity comes from the previous year.",
    ),
    (
        re.compile(
            r"^Myntos avslutter foreløpig bare aksjeselskap \(AS\) og enkeltpersonforetak "
            r"\(ENK\)\. For (.+) gjelder egne regler for hvordan resultatet fordeles, og en "
            r"disponering som for et AS ville vært feil\.$"
        ),
        r"Myntos currently supports year-end closing for private limited companies (AS) "
        r"and sole proprietorships (ENK) only. \1 has separate profit-allocation rules, "
        r"and closing it like an AS would be incorrect.",
    ),
    (
        re.compile(
            r"^Året har allerede (.+?) på skatte- og disponeringskontoene "
            r"\(8300, 8800, 8960, 8990\) som ikke er reversert\. Myntos fører disse selv "
            r"ved årsavslutningen\.$"
        ),
        r"This year already has \1 posted on the tax and allocation accounts "
        r"(8300, 8800, 8960, 8990) that has not been reversed. Myntos posts these "
        r"automatically during year-end closing.",
    ),
    (
        re.compile(
            r"^Det gamle programmet har ført skattekostnad (.+?) for (\d{4})\. Den står, "
            r"så oppgi ikke skatt på nytt her\.$"
        ),
        r"The previous system already posted tax expense \1 for \2. That entry remains in "
        r"place, so do not enter tax again here.",
    ),
    (
        re.compile(
            r"^Bilagene fra det gamle programmet har skattekostnad (.+?) og disponering "
            r"(.+?) for (\d{4})\. De står som de ble ført, og Myntos fører bare det som "
            r"er igjen av resultatet\.$"
        ),
        r"The imported vouchers already include tax expense \1 and allocation \2 for \3. "
        r"They remain as posted, and Myntos will only allocate the remaining result.",
    ),
    (
        re.compile(
            r"^Negative midlertidige forskjeller gir en beregnet utsatt skattefordel på "
            r"(.+?) kr \(22 %\)\. Etter NRS 8 kan små foretak la være å balanseføre "
            r"utsatt skattefordel, så konto 1070 settes til 0,00 kr\.$"
        ),
        r"Negative temporary differences give a calculated deferred tax asset of \1 NOK "
        r"(22%). Under NRS 8, small undertakings may omit recognising a deferred tax "
        r"asset, so account 1070 is set to 0.00 NOK.",
    ),
    (
        re.compile(
            r"^Konto (\d{4}) Privatkonto har en saldo på (.+?)\. Et aksjeselskap har "
            r"ingen privatkonto: penger tatt ut til en aksjonær er lån \(aksjeloven § 8-7\) "
            r"eller utbytte \(§ 8-1\), og bør føres om\. Saldoen står urørt ved avslutningen\.$"
        ),
        r"Account \1 Drawings has a balance of \2. A private limited company (AS) has no "
        r"drawings account: money paid to a shareholder is a loan (Private Limited "
        r"Liability Companies Act Section 8-7) or a dividend (Section 8-1) and should be "
        r"reclassified. The balance is left untouched on closing.",
    ),
    (
        re.compile(
            r"^Mva for (.+) er ikke gjort opp mot 2740\. Oppgjøret føres i (\d{4}), og det "
            r"går ikke an å føre noe i et avsluttet år\. Send meldingen fra Mva-siden først "
            r"hvis den skal sendes fra Myntos\.$"
        ),
        r"VAT for \1 has not been settled against account 2740. The settlement is posted "
        r"in \2, and closed years do not accept new vouchers. Submit the VAT return from "
        r"the VAT page first if it is to be filed from Myntos.",
    ),
    (
        re.compile(
            r"^Det er ikke ført noen inngående balanse for (\d{4})\. Hvis selskapet drev "
            r"før det kom til Myntos, mangler balansen ved årets start, og egenkapitalen "
            r"disponeringen regner med er for lav\.$"
        ),
        r"No opening balance has been posted for \1. If the company operated before "
        r"moving to Myntos, the start-of-year balance is missing and the equity used for "
        r"profit allocation will be too low.",
    ),
    (
        re.compile(
            r"^Det er ikke ført noen telling av buskap og varelager for (\d{4})\. Dyr, fôr "
            r"og korn står da i balansen med verdien fra i fjor\. Før tellingen under Buskap "
            r"og lager før året avsluttes, hvis gården har noe å telle\.$"
        ),
        r"No livestock and inventory count has been posted for \1. Animals, feed, and grain "
        r"remain on the balance sheet at last year's values. Post the count under Livestock "
        r"and inventory before closing the year if the farm has items to count.",
    ),
    # --- opening.py ------------------------------------------------------------------
    (
        re.compile(
            r"^[Rr]egnskapsåret (\d{4}) er avsluttet, og inngående balanse kan bare føres "
            r"i et åpent år\. Gjenåpne året først hvis balansen må rettes\.?$"
        ),
        r"Financial year \1 is closed, and an opening balance can only be posted in an "
        r"open year. Reopen the year first if the opening balance must be corrected.",
    ),
    (
        re.compile(
            r"^Konto (\d{4}) er delvis fordelt på kunder eller leverandører\. Enten fordeles "
            r"hele saldoen på åpne poster, eller ingenting av den: halvparten av en "
            r"reskontro kan ikke avstemmes mot kontoen\.$"
        ),
        r"Account \1 is only partially allocated to customers or suppliers. Allocate either "
        r"the entire balance to open items or none of it: half a subledger cannot be "
        r"reconciled against the control account.",
    ),
    (
        re.compile(
            r"^Saldoen på (\d{4}) er ikke fordelt på kunder\. Det går an, men SAF-T-filen "
            r"får da ingen inngående saldo per part, og innbetalinger kan ikke avstemmes "
            r"mot åpne poster\.$"
        ),
        r"The balance on account \1 is not broken down by customer. This is allowed, but "
        r"the SAF-T file will have no opening balance per customer and incoming payments "
        r"cannot be matched against open items.",
    ),
    (
        re.compile(
            r"^Saldoen på (\d{4}) er ikke fordelt på leverandører\. Det går an, men "
            r"SAF-T-filen får da ingen inngående saldo per part, og innbetalinger kan ikke "
            r"avstemmes mot åpne poster\.$"
        ),
        r"The balance on account \1 is not broken down by supplier. This is allowed, but "
        r"the SAF-T file will have no opening balance per supplier and payments cannot be "
        r"matched against open items.",
    ),
    # --- buskap.py & uttak.py year/top-level findings --------------------------------
    (
        re.compile(
            r"^[Ss]elskapet har ikke regnskapsåret (\d{4}) i Myntos\. En telling føres i "
            r"et år regnskapet føres her\.?$"
        ),
        r"The company does not have financial year \1 in Myntos. A count must be posted "
        r"in a year managed here.",
    ),
    (
        re.compile(
            r"^[Rr]egnskapsåret (\d{4}) er avsluttet\. Gjenåpne året først hvis tellingen "
            r"må rettes\.?$"
        ),
        r"Financial year \1 is closed. Reopen the year first if the count must be "
        r"corrected.",
    ),
    (
        re.compile(
            r"^Inngående balanse er tellingen for (\d{4}), uendret \(takseringsreglene "
            r"§ 5-2 siste ledd\)\. Send ingen inngående linjer; er den feil, rett tellingen "
            r"for (\d{4})\.$"
        ),
        r"The opening balance is carried forward unchanged from the \1 count (Norwegian "
        r"tax valuation rules Section 5-2). Do not send opening lines; if it is wrong, "
        r"correct the \2 count instead.",
    ),
    (
        re.compile(
            r"^Konto (\d{4}) \(([^)]+)\) har en saldo på ([^ ]+) kr, men ingen linje i "
            r"tellingen\. Tell det som står der \(også 0 hvis det er borte\), ellers ville "
            r"verdien stått i balansen to ganger eller ikke blitt skrevet ned\.$"
        ),
        r"Account \1 (\2) has a balance of \3 NOK, but no line in the count. Count what "
        r"is there (including 0 if nothing remains), otherwise the value would be "
        r"double-counted or not written down.",
    ),
    (
        re.compile(
            r"^Konto (\d{4}) sto i ([^ ]+) kr 1\. januar, men tellingen har ingen inngående "
            r"linjer\. Voksne dyr fra inngående balanse verdsettes til gjennomsnittet av "
            r"dem \(takseringsreglene § 5-2\), og det regnes av de inngående linjene\.$"
        ),
        r"Account \1 stood at \2 NOK on 1 January, but the count has no opening lines. "
        r"Adult animals carried from the opening balance are valued at their average "
        r"(tax valuation rules Section 5-2), calculated from the opening lines.",
    ),
    (
        re.compile(
            r"^Inngående linjer på konto (\d{4}) er ([^ ]+) kr, men regnskapet sto i "
            r"([^ ]+) kr 1\. januar\. Det kan være riktig \(en fjorårstelling som ble ført "
            r"et annet sted\), men da bør forskjellen kunne forklares\.$"
        ),
        r"Opening lines on account \1 total \2 NOK, while the books stood at \3 NOK on "
        r"1 January. This may be valid (a prior-year count posted elsewhere), but you "
        r"should be able to explain the difference.",
    ),
    (
        re.compile(
            r"^Takseringsreglene for (\d{4}) er ikke publisert ennå\. Linjer med "
            r"gjennomsnittsverdi og kostpris kan føres; normalverdiene kommer i desember\.$"
        ),
        r"Tax valuation rates for \1 have not been published yet. Lines using average "
        r"value and cost price can be entered; standard values are published in December.",
    ),
    (
        re.compile(r"^Datoen (\d{2}\.\d{2}\.\d{4}) er ikke i regnskapsåret (\d{4})\.$"),
        r"The date \1 is not in financial year \2.",
    ),
    (
        re.compile(
            r"^Selskapet er et (.+)\. Uttaket føres på privatkonto 2060; fordelingen "
            r"mellom deltakerne er deres egen\.$"
        ),
        r"The company is a \1. The withdrawal is posted to drawings account 2060; "
        r"allocation between partners is handled separately.",
    ),
    # --- Line-level findings across opening.py, buskap.py, uttak.py, manuelt_bilag ---
    *_line_patterns(
        r"et beløp kan ikke være negativt; før det på motsatt side i stedet\.",
        "an amount cannot be negative; enter it on the opposite side instead.",
    ),
    *_line_patterns(
        r"beløpet må være et gyldig tall\.?",
        "the amount must be a valid number.",
    ),
    *_line_patterns(
        r"beløpet er for stort\.?",
        "the amount is too large.",
    ),
    *_line_patterns(
        r"beløpet har brøkdeler av et øre\.",
        "the amount has fractions of an øre.",
    ),
    *_line_patterns(
        r"en linje har beløp enten i debet eller i kredit, ikke begge\.",
        "a line must have an amount in either debit or credit, not both.",
    ),
    *_line_patterns(
        r"linjen har ikke noe beløp\.",
        "the line has no amount.",
    ),
    *_line_patterns(
        r"mangler kontonummer\. Velg en konto fra kontoplanen\.",
        "missing account number. Choose an account from the chart of accounts.",
    ),
    *_line_patterns(
        r"kontoen finnes ikke i kontoplanen\. Legg den til i kontoplanen, eller før "
        r"saldoen på kontoen den hører sammen med\.",
        "this account does not exist in the chart of accounts. Add it to the chart of "
        "accounts, or post the balance to the account it belongs to.",
    ),
    *_line_patterns(
        r"konto (\d{4}) er en resultatkonto \(klasse 3-8\) og hører ikke hjemme i "
        r"inngående balanse\. Bruk saldobalansen etter årsoppgjøret, eller importer "
        r"årets bilag under «Tidligere program» \(/tidligere-program/\) hvis du bytter "
        r"midt i året\.",
        r"account \1 is an income or expense account (classes 3-8) and does not belong in "
        r"an opening balance. Use the post-closing trial balance, or import this year's "
        r"vouchers under Previous system (/tidligere-program/) if switching mid-year.",
    ),
    *_line_patterns(
        r"klasse 9 \(9000-9999\) er interne kontroll- eller sumkontoer og kan ikke legges "
        r"til i kontoplanen\. Fjern linjen hvis den er en sum- eller kontrollinje, eller "
        r"før saldoen på riktig balansekonto \(1000-2999\)\.",
        "class 9 (9000-9999) accounts are internal control or subtotal accounts and "
        "cannot be added to the chart of accounts. Remove the line if it is a subtotal "
        "line, or post the balance to the proper balance sheet account (1000-2999).",
    ),
    *_line_patterns(
        r"ugyldig kontonummer for NS 4102 \(fire siffer i klasse 1-2 for balansekontoer\)\. "
        r"Fjern linjen hvis den er en sumlinje, eller før saldoen på riktig balansekonto "
        r"\(1000-2999\)\.",
        "invalid NS 4102 account number (four digits in classes 1-2 for balance sheet "
        "accounts). Remove the line if it is a subtotal line, or post the balance to the "
        "proper balance sheet account (1000-2999).",
    ),
    *_line_patterns(
        r"konto (\d{4}) er deaktivert i kontoplanen\. Aktiver kontoen eller før saldoen "
        r"på en aktiv balansekonto\.",
        r"account \1 is inactive in the chart of accounts. Activate the account or post "
        r"the balance to an active balance sheet account.",
    ),
    *_line_patterns(
        r"(.+) er en resultatkonto\. Inngående balanse har bare balansekontoer; "
        r"resultatet for fjoråret skal allerede stå på egenkapitalen\. Bruk saldobalansen "
        r"etter årsoppgjøret\. Bytter du til Myntos midt i året og skal få inn årets "
        r"inntekter og kostnader, importerer du bilagene under «Tidligere program» "
        r"\(/tidligere-program/\) i stedet\.",
        r"\1 is an income statement account. An opening balance contains only balance sheet "
        r"accounts; last year's profit or loss should already sit in equity. Use the "
        r"post-closing trial balance, or import this year's vouchers under Previous system "
        r"(/tidligere-program/) if switching mid-year.",
    ),
    *_line_patterns(
        r"mva som ikke var gjort opp ved årsskiftet føres på 2740 Oppgjørskonto "
        r"merverdiavgift, der betalingen avregner den\. På (\d{4}) ville den blitt med "
        r"i årets første mva-oppgjør\.",
        r"unsettled VAT at year-end must be posted to 2740 VAT settlement account, where "
        r"the payment clears it. On \1 it would be included in this year's first VAT "
        r"return.",
    ),
    *_line_patterns(
        r"kunden eller leverandøren finnes ikke\.",
        "the customer or supplier was not found.",
    ),
    *_line_patterns(
        r"(.+) avregnes mot en annen konto enn (\d{4})\. Åpne poster føres på kontoen "
        r"parten hører til\.",
        r"\1 settles against an account other than \2. Post open items on the account "
        r"belonging to that party.",
    ),
    # --- buskap.py & uttak.py line-level findings ------------------------------------
    *_line_patterns(
        r"konto (\d{4}) hører ikke til (.+)\. Buskap føres på 1450-1459, innkjøpte varer "
        r"på 1400-1439 og egenproduserte varer på 1440-1449 eller 1490\.",
        r"account \1 does not match this inventory category (\2). Livestock uses "
        r"1450-1459, purchased goods use 1400-1439, and farm-produced goods use 1440-1449 "
        r"or 1490.",
    ),
    *_line_patterns(
        r"konto (\d{4}) finnes ikke i kontoplanen\. Legg den til under Kontoplan først\.",
        r"account \1 does not exist in the chart of accounts. Add it under Chart of "
        r"accounts first.",
    ),
    *_line_patterns(
        r"konto (\d{4}) er ikke en eiendelskonto\.",
        r"account \1 is not an asset account.",
    ),
    *_line_patterns(
        r"«Annet» må si om det er buskap, innkjøpt eller egenprodusert\.",
        "'Other' must specify whether the item is livestock, purchased, or farm-produced.",
    ),
    *_line_patterns(
        r"«([^»]+)» er ikke en kategori Myntos kjenner\.",
        r"'\1' is not a category recognised by Myntos.",
    ),
    *_line_patterns(
        r"«([^»]+)» er ikke en kategori i takseringsreglene\.",
        r"'\1' is not a category in the Norwegian tax valuation rules.",
    ),
    *_line_patterns(
        r"«([^»]+)» er ikke en verdsetting\.",
        r"'\1' is not a valid valuation method.",
    ),
    *_line_patterns(
        r"«([^»]+)» er verken inngaende eller utgaende\.",
        r"'\1' is neither opening (inngaende) nor closing (utgaende).",
    ),
    *_line_patterns(
        r"inngående verdi må oppgis, slik den sto i fjorårets utgående balanse\.",
        "opening value must be entered as it stood in last year's closing balance.",
    ),
    *_line_patterns(
        r"antallet kan ikke være negativ\.",
        "quantity cannot be negative.",
    ),
    *_line_patterns(
        r"antallet må være et gyldig tall\.",
        "quantity must be a valid number.",
    ),
    *_line_patterns(
        r"antallet er for stort\.",
        "quantity is too large.",
    ),
    *_line_patterns(
        r"antallet har for mange desimaler\.",
        "quantity has too many decimal places.",
    ),
    *_line_patterns(
        r"enhetsverdien kan ikke være negativ\.",
        "unit value cannot be negative.",
    ),
    *_line_patterns(
        r"enhetsverdien må være et gyldig tall\.",
        "unit value must be a valid number.",
    ),
    *_line_patterns(
        r"enhetsverdien er for stort\.",
        "unit value is too large.",
    ),
    *_line_patterns(
        r"enhetsverdien har for mange desimaler\.",
        "unit value has too many decimal places.",
    ),
    *_line_patterns(
        r"mengden kan ikke være negativ\.",
        "quantity cannot be negative.",
    ),
    *_line_patterns(
        r"mengden må være et gyldig tall\.",
        "quantity must be a valid number.",
    ),
    *_line_patterns(
        r"mengden er for stort\.",
        "quantity is too large.",
    ),
    *_line_patterns(
        r"mengden har for mange desimaler\.",
        "quantity has too many decimal places.",
    ),
    *_line_patterns(
        r"mengden må være større enn null\.",
        "quantity must be greater than zero.",
    ),
    *_line_patterns(
        r"verdien kan ikke være negativ\.",
        "value cannot be negative.",
    ),
    *_line_patterns(
        r"verdien må være et gyldig tall\.",
        "value must be a valid number.",
    ),
    *_line_patterns(
        r"verdien er for stort\.",
        "value is too large.",
    ),
    *_line_patterns(
        r"verdien har for mange desimaler\.",
        "value has too many decimal places.",
    ),
    *_line_patterns(
        r"(.+) har ingen normalverdi i takseringsreglene\. Velg kostpris eller oppgitt "
        r"verdi\.",
        r"\1 has no standard value in the tax valuation rules. Choose cost price or "
        r"stated value.",
    ),
    *_line_patterns(
        r"Skattedirektoratet har ikke publisert takseringsreglene for (\d{4}) ennå "
        r"\(de kommer i desember\)\. (.+) kan ikke verdsettes med fjorårets satser; "
        r"verdiene endres hvert år\.",
        r"The Norwegian Tax Administration has not published the \1 tax valuation rules "
        r"yet (published in December). \2 cannot be valued using last year's rates, as "
        r"values change each year.",
    ),
    *_line_patterns(
        r"normalverdien for (.+) er ([^ ]+) kr i (\d{4})\. En annen verdi føres som "
        r"«oppgitt verdi», med begrunnelsen i beskrivelsen\.",
        r"the standard value for \1 is \2 NOK in \3. Enter any other value as a 'stated "
        r"value', with the rationale in the description.",
    ),
    *_line_patterns(
        r"gjennomsnittsverdien gjelder bare voksne dyr som var med i inngående balanse "
        r"\(kyr, avlsgriser, sauer og geiter fra inngående balanse\)\.",
        "average value applies only to adult animals carried from the opening balance "
        "(cows, breeding pigs, sheep, and goats from the opening balance).",
    ),
    *_line_patterns(
        r"inngående balanse har ingen voksne dyr av samme art å regne gjennomsnittet av\. "
        r"Før (.+) inn i inngående linjer først\.",
        r"the opening balance has no adult animals of the same species to average. Add "
        r"\1 to the opening lines first.",
    ),
    *_line_patterns(
        r"(.+) verdsettes til kostpris, og enhetsverdien må oppgis\.",
        r"\1 is valued at cost price, and the unit value must be entered.",
    ),
    *_line_patterns(
        r"(.+) verdsettes til en oppgitt verdi, og enhetsverdien må oppgis\.",
        r"\1 is valued at a stated value, and the unit value must be entered.",
    ),
    *_line_patterns(
        r"en oppgitt verdi trenger en begrunnelse i beskrivelsen \(for eksempel dokumentert "
        r"tilvirkningsverdi\)\.",
        "a stated value requires a rationale in the description (for example documented "
        "production cost).",
    ),
    *_line_patterns(
        r"«([^»]+)» er ikke et produkt Myntos kjenner\.",
        r"'\1' is not a product recognised by Myntos.",
    ),
    *_line_patterns(
        r"Skattedirektoratet har ikke publisert normene for (\d{4}) ennå "
        r"\(de kommer i desember\)\. (.+) kan ikke verdsettes med fjorårets sats\.",
        r"The Norwegian Tax Administration has not published the \1 standard rates yet "
        r"(published in December). \2 cannot be valued using last year's rate.",
    ),
    *_line_patterns(
        r"normen for (.+) er ([^ ]+) kr\. En annen verdi trenger en begrunnelse i "
        r"beskrivelsen\.",
        r"the standard rate for \1 is \2 NOK. Any other value requires a rationale in "
        r"the description.",
    ),
    *_line_patterns(
        r"normen for (.+) er ([^ ]+) kr, og listen bruker ([^ ]+) kr \(([^)]+)\)\.",
        r"the standard rate for \1 is \2 NOK, and the list uses \3 NOK (\4).",
    ),
    *_line_patterns(
        r"(.+) har ingen norm, og verdien er det varen ville fått ved salg "
        r"\(takseringsreglene § 3-2-2\)\. Oppgi den per (.+)\.",
        r"\1 has no standard rate, and its value is the fair market sale price (tax "
        r"valuation rules Section 3-2-2). Enter the value per \2.",
    ),
    *_line_patterns(
        r"konto (\d{4}) finnes ikke i kontoplanen\.",
        r"account \1 does not exist in the chart of accounts.",
    ),
    *_line_patterns(
        r"et uttak er en inntekt, og konto (\d{4}) er ikke en inntektskonto\.",
        r"a private withdrawal is income, and account \1 is not a revenue account.",
    ),
    *_line_patterns(
        r"samlet verdi må være større enn 0,00 kr etter avrunding\.",
        "total value must be greater than 0.00 NOK after rounding.",
    ),
)
