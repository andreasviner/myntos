"""English translations for Norwegian tax return (skattemelding / næringsspesifikasjon) findings."""

from __future__ import annotations

import re

EXACT_EN: dict[str, str] = {
    "Årets avskrivning er ikke ført under Anlegg. Næringsspesifikasjonen sender saldoene "
    "med den avskrivningen regnskapet har, så før den først.": (
        "This year's depreciation has not been posted under Fixed assets. The business "
        "statement sends balances with the depreciation booked in the accounts, so post "
        "it first."
    ),
    "Eiendelene er over 20 millioner kroner, så enkeltpersonforetaket sendes med full "
    "regnskapsplikt (regnskapsloven § 1-2).": (
        "Total assets exceed NOK 20 million, so the sole proprietorship is filed with "
        "full statutory accounting obligation (Accounting Act Section 1-2)."
    ),
    "Permanente forskjeller etter fritaksmetoden (skatteloven § 2-38) er tatt med fra "
    "verdipapirregisteret (utbytte med 3 %-sjablong og realisert gevinst/tap).": (
        "Permanent differences under the exemption method (Tax Act Section 2-38) are "
        "included from the securities register (dividends with the 3% rule and realised "
        "gains/losses)."
    ),
    "Salgsinntektene og balansesummen er begge over grensene for små foretak "
    "(regnskapsloven § 1-6), så næringsspesifikasjonen sier at årsregnskapet følger "
    "regnskapslovens alminnelige regler.": (
        "Operating revenue and total assets both exceed the small-undertaking thresholds "
        "(Accounting Act Section 1-6), so the business statement reports that the annual "
        "accounts follow the general rules of the Accounting Act."
    ),
    "Skatteetaten overfører næringsformue og næringsgjeld fra balansen (driftsmidler, "
    "varelager, kundefordringer, leverandørgjeld og skyldig mva) til din personlige "
    "skattemelding. Bankinnskudd (1920) og banklån (2220) er allerede forhåndsutfylt fra "
    "banken i din personlige skattemelding og overføres derfor ikke herfra.": (
        "The Norwegian Tax Administration transfers business wealth and business debt "
        "from the balance sheet (fixed assets, inventory, accounts receivable, accounts "
        "payable, and VAT payable) to your personal tax return. Bank deposits (1920) and "
        "bank loans (2220) are already prefilled from your bank in your personal tax "
        "return and are therefore not transferred from here."
    ),
    "Øvrig formue i skattemeldingen er satt til verdiene i balansen. For driftsmidler "
    "følger regnskapet i Myntos skatteverdiene, og for bank, fordringer og varer er det "
    "normalt det samme. Er en verdi en annen for skatt, registrer den skattemessige "
    "formuesverdien under Verdipapirer og formue før innsending.": (
        "Other wealth in the tax return is set to the balance sheet carrying amounts. For "
        "fixed assets, Myntos accounts follow tax values, and for bank, receivables, and "
        "inventory they are normally identical. If a tax value differs, register the tax "
        "wealth value under Securities and wealth before submitting."
    ),
    "Selskapet er slettet fra Enhetsregisteret, som da ikke lenger viser hvem som hadde "
    "roller i det. Myntos vet derfor ikke om selskapet hadde revisor, og spør deg når du "
    "kontrollerer skattemeldingen.": (
        "The company has been deleted from the Central Coordinating Register, which no "
        "longer lists its historical roles. Myntos therefore does not know whether the "
        "company had an auditor and will ask you when you validate the tax return."
    ),
    "Myntos vet ikke om selskapet har revisor. Hent opplysningene fra Enhetsregisteret "
    "under Selskap, så ser Myntos det der. Det avgjør om revisoren skal bekrefte "
    "næringsspesifikasjonen før Skatteetaten behandler den.": (
        "Myntos does not know whether the company has an auditor. Fetch company details "
        "from the Central Coordinating Register under Company so Myntos can check this. "
        "It determines whether the auditor must attest the business statement before the "
        "Tax Administration processes it."
    ),
    "Du har oppgitt at selskapet har revisor. Når du har sendt, må revisoren bekrefte "
    "næringsspesifikasjonen i Skatteetatens løsning før Skatteetaten behandler "
    "skattemeldingen.": (
        "You have indicated that the company has an auditor. After submission, the "
        "auditor must attest the business statement in the Tax Administration portal "
        "before the tax return is processed."
    ),
    "Registrerte skattemessige formuesverdier under Verdipapirer og formue sendes ikke "
    "i næringsspesifikasjonen for enkeltpersonforetak uten full regnskapsplikt med "
    "100 % eierandel. Kontroller at formuesverdiene står riktig i din personlige "
    "skattemelding på skatteetaten.no.": (
        "Registered tax wealth values under Securities and wealth are not sent in the "
        "business statement for sole proprietorships without full statutory accounting "
        "obligation and 100% ownership. Verify that the wealth values are correct in your "
        "personal tax return on skatteetaten.no."
    ),
    "XML-filen manglet beregnet utgående fremførbart underskudd "
    "(fremfoerbartUnderskuddIInntekt), så fjorårets inngående underskudd ble brukt som "
    "utgangspunkt. Kontroller beløpet.": (
        "The XML file was missing the calculated closing tax loss carryforward "
        "(fremfoerbartUnderskuddIInntekt), so last year's opening loss was used as the "
        "starting point. Verify the amount."
    ),
}

PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"^Myntos lager næringsspesifikasjonen bare for aksjeselskap \(AS\) og "
            r"enkeltpersonforetak \(ENK\) foreløpig, ikke for organisasjonsformen "
            r"«ukjent»\.$"
        ),
        "Myntos currently generates the business statement for private limited companies "
        "(AS) and sole proprietorships (ENK) only, not for an unknown legal form.",
    ),
    (
        re.compile(
            r"^Myntos lager næringsspesifikasjonen bare for aksjeselskap \(AS\) og "
            r"enkeltpersonforetak \(ENK\) foreløpig, ikke for organisasjonsformen "
            r"«([^»]+)»\.$"
        ),
        r"Myntos currently generates the business statement for private limited companies "
        r"(AS) and sole proprietorships (ENK) only, not for legal form '\1'.",
    ),
    (
        re.compile(
            r"^Konto (\d{4}) (.+) har saldo, men ingen post i næringsspesifikasjonen\. "
            r"Velg posten under Kontoplan\.$"
        ),
        r"Account \1 \2 has a balance, but no business statement grouping code. Select a "
        r"grouping code under Chart of accounts.",
    ),
    (
        re.compile(
            r"^Konto (\d{4}) (.+) står på en post for (.+), som Myntos ikke sender i "
            r"næringsspesifikasjonen\. Den er for banker, forsikringsselskaper og "
            r"liknende\.$"
        ),
        r"Account \1 \2 is mapped to a \3 category, which Myntos does not file in the "
        r"business statement. That category is for banks, insurers, and similar institutions.",
    ),
    (
        re.compile(
            r"^Konto (\d{4}) (.+) står på post (\S+), som ikke finnes i Skatteetatens "
            r"liste for (.+)\. Velg en annen post under Kontoplan\.$"
        ),
        r"Account \1 \2 is mapped to code \3, which does not exist in the Tax "
        r"Administration's list for \4. Choose another code under Chart of accounts.",
    ),
    (
        re.compile(
            r"^Post (\S+) ((?>(?:(?! kan ikke brukes av ).)+)) kan ikke brukes av "
            r"((?>(?:(?! \(kontoene ).)+)) \(kontoene ([^)]+)\)\. "
            r"Skatteetaten avviser den\. Velg en annen post under Kontoplan\.$"
        ),
        r"Code \1 \2 cannot be used by \3 (accounts \4). The Tax Administration will "
        r"reject it. Choose another code under Chart of accounts.",
    ),
    (
        re.compile(r"^Post (\S+) (.+) kan ikke være negativ, og er ([^ ]+) i regnskapet\.$"),
        r"Code \1 \2 cannot be negative, and is \3 in the accounts.",
    ),
    (
        re.compile(
            r"^Avslutt (\d{4}) under Årsavslutning først\. Næringsspesifikasjonen lages "
            r"fra et avsluttet år, fordi det er avslutningen som flytter årets resultat og "
            r"privatkontoen til egenkapitalen\.$"
        ),
        r"Close \1 under Year-end closing first. The business statement is built from a "
        r"closed year, because closing transfers net profit and drawings to equity.",
    ),
    (
        re.compile(
            r"^Avslutt (\d{4}) under Årsavslutning først\. Næringsspesifikasjonen lages "
            r"fra et avsluttet år, fordi det er avslutningen som fører skattekostnaden og "
            r"flytter årets resultat til egenkapitalen\.$"
        ),
        r"Close \1 under Year-end closing first. The business statement is built from a "
        r"closed year, because closing posts tax expense and transfers net profit to "
        r"equity.",
    ),
    (
        re.compile(
            r"^Eiendelene \(([^)]+)\) og gjeld og egenkapital \(([^)]+)\) er ikke like "
            r"store\. Det betyr at noe står på en konto uten post, eller at årets resultat "
            r"ikke er flyttet til egenkapitalen\.$"
        ),
        r"Total assets (\1) and total equity and liabilities (\2) do not match. This "
        r"means an account is missing a grouping code, or net profit has not been "
        r"transferred to equity.",
    ),
    (
        re.compile(
            r"^Post 6000 i regnskapet \(([^)]+) kr\) avviker fra årets avskrivning i "
            r"anleggsregisteret \(([^)]+) kr\)\. For et enkeltpersonforetak uten "
            r"regnskapsplikt regner Skatteetaten ut post 6000 fra saldoskjemaet\.$"
        ),
        r"Code 6000 in the accounts (\1 NOK) differs from this year's depreciation in the "
        r"fixed asset register (\2 NOK). For a sole proprietorship without statutory "
        r"accounting obligation, the Tax Administration calculates code 6000 from the "
        r"depreciation schedule.",
    ),
    (
        re.compile(r"^Ukjent midlertidig forskjellstype «([^»]+)» for inntektsår (\d{4})\.$"),
        r"Unknown temporary difference type '\1' for income year \2.",
    ),
    (
        re.compile(
            r"^Jordbrukskonto \(skatteloven § 14-82\) er tatt med i "
            r"næringsspesifikasjonen med sats ([^ ]+) % \(utgående saldo ([^)]+) kr\)\.$"
        ),
        r"Agricultural equalisation account (Tax Act Section 14-82) is included in the "
        r"business statement at \1% (closing balance \2 NOK).",
    ),
    (
        re.compile(
            r"^Tømmerkonto \(skatteloven § 14-81\) er tatt med i næringsspesifikasjonen "
            r"med sats ([^ ]+) % \(utgående saldo ([^)]+) kr\)\.$"
        ),
        r"Timber equalisation account (Tax Act Section 14-81) is included in the business "
        r"statement at \1% (closing balance \2 NOK).",
    ),
    (
        re.compile(
            r"^Egenkapitalen ble redusert med ([^ ]+) utover årets resultat\. For et "
            r"oppløst selskap er det normalt utbetalingen til aksjonærene, og den står "
            r"som «andre negative endringer i egenkapital»\. Beløpet aksjonærene fikk, "
            r"oppgir du når du kontrollerer skattemeldingen\.$"
        ),
        r"Equity decreased by \1 beyond net profit. For a dissolved company this is "
        r"normally the liquidation payout to shareholders and is reported as 'other "
        r"negative changes in equity'. Enter the amount paid to shareholders when "
        r"validating the tax return.",
    ),
    (
        re.compile(
            r"^Egenkapitalen endret seg med ([^ ]+) utover årets resultat og "
            r"privatkontoen\. Den står som «andre endringer i egenkapital»\. Var det et "
            r"kontantinnskudd, tinginnskudd eller privat uttak, kan typen rettes på "
            r"skatteetaten\.no etter innsendingen\.$"
        ),
        r"Equity changed by \1 beyond net profit and drawings. It is reported as 'other "
        r"changes in equity'. If it was a cash contribution, contribution in kind, or "
        r"private withdrawal, you can adjust the category on skatteetaten.no after "
        r"submission.",
    ),
    (
        re.compile(
            r"^Egenkapitalen endret seg med ([^ ]+) utover årets resultat\. Den står som "
            r"«andre endringer i egenkapital»\. Var det en kapitalforhøyelse eller et "
            r"utbytte og du ønsker en egen type på posten, må skattemeldingen leveres via "
            r"et årsoppgjørsprogram som støtter denne spesifikasjonen\.$"
        ),
        r"Equity changed by \1 beyond net profit. It is reported as 'other changes in "
        r"equity'. If it was a capital increase or dividend and you need a dedicated line "
        r"type, the tax return must be filed through year-end software that supports that "
        r"specification.",
    ),
    # personlig.py & upersonlig.py
    (
        re.compile(
            r"^Registrert skattemessig formuesverdi for fast eiendom \(([^)]+) kr før "
            r"verdsettingsrabatt\) er tatt med i næringsformuen i stedet for bokført "
            r"verdi\.$"
        ),
        r"Registered tax wealth value for real estate (\1 NOK before valuation discount) "
        r"is included in business wealth instead of carrying amount.",
    ),
    (
        re.compile(
            r"^Fast eiendom overføres ikke fra næringsspesifikasjonen til formuen "
            r"\(([^)]+)\)\. Formuesverdien fastsettes på skatteetaten\.no under eiendom i "
            r"din personlige skattemelding\.$"
        ),
        r"Real estate is not transferred from the business statement to personal wealth "
        r"(\1). Set the wealth value on skatteetaten.no under real estate in your "
        r"personal tax return.",
    ),
    (
        re.compile(
            r"^Registrert skattemessig formuesverdi for aksjer og verdipapirer "
            r"\(([^)]+) kr før verdsettingsrabatt\) er tatt med i næringsformuen i stedet "
            r"for bokført verdi\.$"
        ),
        r"Registered tax wealth value for shares and securities (\1 NOK before valuation "
        r"discount) is included in business wealth instead of carrying amount.",
    ),
    (
        re.compile(
            r"^Aksjer og fondsandeler overføres ikke fra næringsspesifikasjonen "
            r"\(([^)]+)\)\. Kontroller at de står riktig i din personlige skattemelding "
            r"på skatteetaten\.no\.$"
        ),
        r"Shares and fund units are not transferred from the business statement (\1). "
        r"Check that they are reported correctly in your personal tax return on "
        r"skatteetaten.no.",
    ),
    (
        re.compile(
            r"^Registrert skattemessig formuesverdi for andre eiendeler \(([^)]+) kr\) er "
            r"tatt med i næringsformuen uten verdsettingsrabatt\.$"
        ),
        r"Registered tax wealth value for other assets (\1 NOK) is included in business "
        r"wealth without valuation discount.",
    ),
    (
        re.compile(
            r"^Regnskapet har ([^ ]+) kr på post 8150 Rentekostnad, men ingen langsiktig "
            r"foretaksgjeld i balansen\. Rentekostnaden er derfor ikke trukket fra i "
            r"beregnet personinntekt\. Gjelder den et næringslån, kan du legge den inn "
            r"som rentekostnad på foretaksgjeld på skatteetaten\.no\.$"
        ),
        r"The accounts have \1 NOK on code 8150 Interest expense, but no long-term "
        r"business debt on the balance sheet. Interest expense is therefore not deducted "
        r"in calculated personal income. If it relates to a business loan, you can add it "
        r"as interest on business debt on skatteetaten.no.",
    ),
    (
        re.compile(
            r"^Registrert skattemessig formuesverdi for fast eiendom \(([^)]+) kr før "
            r"verdsettingsrabatt\) er tatt med i formuen i stedet for bokført verdi\.$"
        ),
        r"Registered tax wealth value for real estate (\1 NOK before valuation discount) "
        r"is included in taxable wealth instead of carrying amount.",
    ),
    (
        re.compile(
            r"^Fast eiendom er ikke med i formuen Myntos sender \(([^)]+)\)\. "
            r"Formuesverdien settes etter Skatteetatens egne regler, ikke etter "
            r"regnskapsverdien\. Registrer den skattemessige formuesverdien under "
            r"Verdipapirer og formue så Myntos tar eiendommen med i skattemeldingen\.$"
        ),
        r"Real estate is not included in the wealth Myntos sends (\1). Wealth value "
        r"follows the Tax Administration's rules, not carrying amount. Register the tax "
        r"wealth value under Securities and wealth so Myntos includes it in the tax "
        r"return.",
    ),
    (
        re.compile(
            r"^Registrert skattemessig formuesverdi for aksjer og verdipapirer "
            r"\(([^)]+) kr før verdsettingsrabatt\) er tatt med i formuen i stedet for "
            r"bokført verdi\.$"
        ),
        r"Registered tax wealth value for shares and securities (\1 NOK before valuation "
        r"discount) is included in taxable wealth instead of carrying amount.",
    ),
    (
        re.compile(
            r"^Aksjer og fondsandeler er ikke med i formuen Myntos sender \(([^)]+)\)\. "
            r"Verdien for formue er selskapets formuesverdi eller kursen, ikke kostprisen\. "
            r"Registrer den skattemessige formuesverdien under Verdipapirer og formue så "
            r"Myntos tar dem med i skattemeldingen\.$"
        ),
        r"Shares and fund units are not included in the wealth Myntos sends (\1). Wealth "
        r"value is the company's tax wealth value or market price, not historical cost. "
        r"Register the tax wealth value under Securities and wealth so Myntos includes "
        r"them in the tax return.",
    ),
    (
        re.compile(
            r"^Registrert skattemessig formuesverdi for andre eiendeler \(([^)]+) kr\) er "
            r"tatt med i formuen uten verdsettingsrabatt\.$"
        ),
        r"Registered tax wealth value for other assets (\1 NOK) is included in taxable "
        r"wealth without valuation discount.",
    ),
    (
        re.compile(
            r"^Skattemeldingen fra Skatteetaten har allerede «([^»]+)»\. Myntos lar den "
            r"stå som den er\.$"
        ),
        r"The tax return from the Tax Administration already contains '\1'. Myntos leaves "
        r"it as is.",
    ),
    # service.py
    (
        re.compile(
            r"^Enhetsregisteret oppgir en revisor som revisor\. Når du har sendt, må "
            r"revisoren bekrefte næringsspesifikasjonen i Skatteetatens løsning før "
            r"Skatteetaten behandler skattemeldingen\.$"
        ),
        "The Central Coordinating Register lists an auditor for this company. After "
        "submission, the auditor must attest the business statement in the Tax "
        "Administration portal before the tax return is processed.",
    ),
    (
        re.compile(
            r"^Enhetsregisteret oppgir (.+) som revisor\. Når du har sendt, må revisoren "
            r"bekrefte næringsspesifikasjonen i Skatteetatens løsning før Skatteetaten "
            r"behandler skattemeldingen\.$"
        ),
        r"The Central Coordinating Register lists \1 as auditor. After submission, the "
        r"auditor must attest the business statement in the Tax Administration portal "
        r"before the tax return is processed.",
    ),
    # Wave 14 (#453): excluded wealth items & prior-year saldo preservation
    (
        re.compile(
            r"^Formuesfrie balanseposter er holdt utenfor formuen \((.+?)\)\. "
            r"Utsatt skattefordel og goodwill inngår ikke i skattemessig formue\.$"
        ),
        r"Wealth-exempt balance sheet items were excluded from taxable wealth (\1). "
        r"Deferred tax assets and goodwill are not included in taxable wealth.",
    ),
    (
        re.compile(
            r"^Ikke-fradragsberettigede gjeldsposter er holdt utenfor gjelden i "
            r"formuesberegningen \((.+?)\)\. Utsatt skatt, avsatt utbytte og ikke fastsatt "
            r"betalbar skatt gir ikke gjeldsfradrag per 31\.12\.$"
        ),
        r"Non-deductible liabilities were excluded from debt in the wealth calculation "
        r"(\1). Deferred tax, accrued dividends, and unassessed tax payable do not "
        r"qualify for debt deduction as of 31 December.",
    ),
    (
        re.compile(
            r"^Inngående saldogrupper for (\d{4}) ble ikke overskrevet fordi "
            r"anleggsregisteret allerede har inngående saldoer for (.+?)\.$"
        ),
        r"Opening depreciation pools for \1 were not overwritten because the fixed asset "
        r"register already has opening balances for \2.",
    ),
    # Wave 15 (#562): farm opening import notes (jordbrukskonto / tømmerkonto)
    (
        re.compile(
            r"^Inngående jordbrukskonto \(([^)]+?) kr\) ble ikke lagret fordi "
            r"jordbrukskonto først gjelder fra (\d{4})\.$"
        ),
        r"Opening agricultural equalisation account (\1 NOK) was not saved because "
        r"agricultural equalisation accounts only apply from \2.",
    ),
    (
        re.compile(
            r"^Overførte inngående saldo for jordbrukskonto \(([^)]+?) kr\) og "
            r"tømmerkonto \(([^)]+?) kr\) til landbrukets skattekort for (\d{4})\.$"
        ),
        r"Transferred opening balances for the agricultural equalisation account (\1 NOK) "
        r"and timber account (\2 NOK) to the farm tax card for \3.",
    ),
    (
        re.compile(
            r"^Overførte inngående saldo for jordbrukskonto \(([^)]+?) kr\) til "
            r"landbrukets skattekort for (\d{4})\.$"
        ),
        r"Transferred opening balance for the agricultural equalisation account (\1 NOK) "
        r"to the farm tax card for \2.",
    ),
    (
        re.compile(
            r"^Overførte inngående saldo for tømmerkonto \(([^)]+?) kr\) til "
            r"landbrukets skattekort for (\d{4})\.$"
        ),
        r"Transferred opening balance for the timber account (\1 NOK) to the farm tax "
        r"card for \2.",
    ),
    (
        re.compile(
            r"^Inngående saldo for jordbrukskonto \(([^)]+?) kr\) og "
            r"tømmerkonto \(([^)]+?) kr\) kunne ikke lagres automatisk på skattekortet: (.+)$"
        ),
        r"Opening balances for the agricultural equalisation account (\1 NOK) and "
        r"timber account (\2 NOK) could not be saved automatically to the tax card: \3",
    ),
    (
        re.compile(
            r"^Inngående saldo for jordbrukskonto \(([^)]+?) kr\) kunne ikke lagres "
            r"automatisk på skattekortet: (.+)$"
        ),
        r"Opening balance for the agricultural equalisation account (\1 NOK) could not "
        r"be saved automatically to the tax card: \2",
    ),
    (
        re.compile(
            r"^Inngående saldo for tømmerkonto \(([^)]+?) kr\) kunne ikke lagres "
            r"automatisk på skattekortet: (.+)$"
        ),
        r"Opening balance for the timber account (\1 NOK) could not be saved "
        r"automatically to the tax card: \2",
    ),
    (
        re.compile(
            r"^Filen inneholdt inngående saldo for jordbrukskonto \(([^)]+?) kr\) og "
            r"tømmerkonto \(([^)]+?) kr\)\. Registrer denne manuelt under Landbruk "
            r"\(skattekort\) når landbrukstillegget er slått på for et enkeltpersonforetak\.$"
        ),
        r"The file contained opening balances for the agricultural equalisation account "
        r"(\1 NOK) and timber account (\2 NOK). Register them manually under Agriculture "
        r"(tax card) once the agriculture add-on is enabled for a sole proprietorship.",
    ),
    (
        re.compile(
            r"^Filen inneholdt inngående saldo for jordbrukskonto \(([^)]+?) kr\)\. "
            r"Registrer denne manuelt under Landbruk \(skattekort\) når "
            r"landbrukstillegget er slått på for et enkeltpersonforetak\.$"
        ),
        r"The file contained an opening balance for the agricultural equalisation account "
        r"(\1 NOK). Register it manually under Agriculture (tax card) once the "
        r"agriculture add-on is enabled for a sole proprietorship.",
    ),
    (
        re.compile(
            r"^Filen inneholdt inngående saldo for tømmerkonto \(([^)]+?) kr\)\. "
            r"Registrer denne manuelt under Landbruk \(skattekort\) når "
            r"landbrukstillegget er slått på for et enkeltpersonforetak\.$"
        ),
        r"The file contained an opening balance for the timber account (\1 NOK). "
        r"Register it manually under Agriculture (tax card) once the agriculture add-on "
        r"is enabled for a sole proprietorship.",
    ),
)
