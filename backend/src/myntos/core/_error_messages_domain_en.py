"""Additional English error and warning translations for audit and hardening flows."""

from __future__ import annotations

import re

DOMAIN_EXTRA_EXACT_EN: dict[str, str] = {
    (
        "Det pågår allerede en innsending av aksjonærregisteroppgaven for denne "
        "aksjeklassen og året, eller en tidligere innsending stoppet underveis. "
        "Kontroller status i Altinn før du sender på nytt."
    ): (
        "A Shareholder Register return submission is already in progress for this share class "
        "and year, or an earlier submission stopped mid-way. Check status in Altinn before "
        "submitting again."
    ),
    (
        "Lønnsutbetalingen er delvis avvist av banken og kan ikke bokføres samlet. "
        "Bokfør de faktisk gjennomførte utbetalingene via Bankavstemming."
    ): (
        "The salary payout was partially rejected by the bank and cannot be booked as a single "
        "lump sum. Book the actually settled payouts through Bank Reconciliation."
    ),
    "oppgi enten nok_amount eller exchange_rate, ikke begge samtidig": (
        "Provide either nok_amount or exchange_rate, not both at the same time."
    ),
    "omregnet NOK-beløp må være større enn null": (
        "Converted NOK amount must be greater than zero."
    ),
    "Refusjonen mangler linjefordeling for mva. Kontroller mva-koden før bokføring.": (
        "The refund lacks a line-level VAT breakdown. Verify the VAT code before booking."
    ),
    "velg minst ett dokument fra Innboks å koble til bilaget": (
        "Select at least one document from Inbox to attach to the voucher."
    ),
    "konto 1500 (Kundefordringer) brukes ved innbetalinger fra kunder (penger inn)": (
        "Account 1500 (Accounts receivable) is used for incoming customer payments (money in)."
    ),
    "konto 2400 (Leverandørgjeld) brukes ved utbetalinger til leverandører (penger ut)": (
        "Account 2400 (Accounts payable) is used for outgoing supplier payments (money out)."
    ),
    "oppgi kategori (type_code), kontonummer (account_number) eller linjer (lines)": (
        "Provide a category (type_code), an account number (account_number), or lines."
    ),
    "prosjektet har registrerte timer, utlegg, fakturaer, kjøreturer, bokførte bilag "
    "eller underprosjekter og kan ikke slettes. Deaktiver prosjektet i stedet": (
        "This project has logged hours, expenses, invoices, drives, posted vouchers, "
        "or subprojects and cannot be deleted. Deactivate the project instead."
    ),
    "du kan ha høyst 12 favoritter i hurtigmenyen": (
        "You can pin at most 12 shortcuts to the quick bar."
    ),
    "du kan koble høyst 10 dokumenter fra Innboks samtidig": (
        "You can attach at most 10 Inbox documents at once."
    ),
    "ugyldig JSON i Shopify webhook": "Invalid JSON in Shopify webhook.",
    "ugyldig refusjonsdata i Shopify webhook": "Invalid refund data in Shopify webhook.",
    (
        "grunnlaget for forespørselen er endret etter at den ble sendt til godkjenning. "
        "Avvis denne forespørselen og be agenten sende en ny forespørsel."
    ): (
        "The underlying record for this request changed after it was held for approval. "
        "Reject this request and ask the agent to submit a new request."
    ),
    (
        "invitasjonen er ikke lenger gyldig fordi avsenderen ikke lenger har tilgang til å invitere"
    ): (
        "This invitation is no longer valid because the sender no longer has permission "
        "to invite members."
    ),
    (
        "bekreft e-postadressen din først (lenken i e-posten fra Myntos) før du sender "
        "dokumenter på e-post"
    ): (
        "Confirm your email address first (using the link in the email from Myntos) "
        "before sending documents by email."
    ),
    "du har sendt for mange dokument-e-poster på kort tid. Vent litt og prøv igjen.": (
        "You have sent too many document emails in a short time. Wait a moment and try again."
    ),
    "selskapet har sendt for mange dokument-e-poster den siste timen. Vent litt og prøv igjen.": (
        "The company has sent too many document emails in the last hour. "
        "Wait a moment and try again."
    ),
    "for mange innloggingsforsøk fra denne tilkoblingen. Vent litt og prøv igjen.": (
        "Too many sign-in attempts from this connection. Wait a moment and try again."
    ),
    "For mange testvarsler på kort tid. Vent litt og prøv igjen.": (
        "Too many test notifications in a short time. Wait a moment and try again."
    ),
    "oppgi både grupperingskategori og grupperingskode, eller utelat begge": (
        "Provide both grouping category and grouping code, or omit both."
    ),
    "ukjent dokumenttype": "Unknown document type.",
    (
        "signaturdokumentet inneholder fødselsnummer og kan bare lastes ned av et menneske "
        "i Myntos."
    ): (
        "The signature document contains a national identity number and can only be downloaded "
        "by a human in Myntos."
    ),
    # M1: Auto-purring, recurring, quotes, leases, dues
    "Kunden mangler registrert e-postadresse": "The customer has no registered email address.",
    (
        "kunne ikke slå opp kundens EHF-mottak i Peppol akkurat nå; utsetter kjøringen "
        "for nytt forsøk i stedet for å sende PDF"
    ): (
        "Could not look up the customer's Peppol e-invoice capability right now; deferring "
        "this run for retry instead of falling back to PDF."
    ),
    (
        "EHF-sendingen fikk tidsavbrudd eller usikkert svar (usikker levering): "
        "tilgangspunktet svarte ikke sikkert, så vi vet ikke om fakturaen gikk. "
        "Spør kunden om de har fått den før eventuell ny utsending"
    ): (
        "EHF transmission timed out or received an uncertain response (uncertain delivery): "
        "the access point did not respond reliably, so delivery could not be confirmed. "
        "Check with the customer before resending."
    ),
    "Usikker EHF-levering (tidsavbrudd)": "Uncertain EHF delivery (timeout)",
    (
        "et akseptert tilbud kan ikke endres. Opprett et nytt tilbud dersom vilkår "
        "eller priser skal endres"
    ): (
        "An accepted quote cannot be edited. Create a new quote if terms or prices need to change."
    ),
    (
        "tilbudet ble endret etter at innholdet ble hentet. Last inn på nytt og "
        "kontroller tilbudet før du aksepterer"
    ): (
        "The quote was modified after it was loaded. Reload and review the quote before accepting."
    ),
    (
        "tilbudet ble endret etter at du åpnet det. Last inn siden på nytt og "
        "kontroller innholdet før du aksepterer"
    ): (
        "The quote was modified after you opened it. Reload the page and review the "
        "contents before accepting."
    ),
    (
        "en API-nøkkel kan ikke endre en kunde mens automatisk e-postutsending for "
        "purreplan er aktivert; gjør endringen selv i Myntos"
    ): (
        "An API key cannot edit a customer while automatic email delivery for the "
        "payment reminder plan is enabled; make the change yourself in Myntos."
    ),
    # M2: Payroll & HR
    "avlønningstype kan ikke være tom": "Remuneration type cannot be empty.",
    "en avsluttet arbeidsavtale kan ikke settes tilbake til signert": (
        "A terminated employment contract cannot be reverted to signed."
    ),
    # M3: Currency revaluation, MVA settlement, RF-1086
    "bilaget er ikke et valutavurderingsbilag": "This voucher is not a currency revaluation entry.",
    "valutavurderingsbilaget er allerede reversert": (
        "This currency revaluation voucher has already been reversed."
    ),
    "kan ikke bokføre mva-oppgjør for en melding som ikke er sendt inn": (
        "Cannot post a VAT settlement for a return that has not been submitted."
    ),
    (
        "Tidligere innsending ble avbrutt før Skatteetaten bekreftet mottak og er "
        "frigjort for nytt forsøk."
    ): (
        "The previous submission was interrupted before the Tax Administration confirmed "
        "receipt and has been released for retry."
    ),
    # M4: Connectors, ZTL payments, Firmakort
    (
        "når du endrer adresse eller miljø for tilkoblingen, må du legge inn nye "
        "tilgangsnøkler samtidig"
    ): (
        "When changing the connection address or environment, you must supply new API "
        "credentials at the same time."
    ),
    "Shopify avviste tilgang til oppdaterte ordrer (read_orders)": (
        "Shopify denied access to updated orders (read_orders)."
    ),
    "Mva-meldingen er oppgitt flere ganger i samme betalingsforespørsel.": (
        "The VAT return is listed more than once in the same payment request."
    ),
    (
        "Forskuddstrekk for denne lønnskjøringen er oppgitt flere ganger i samme "
        "betalingsforespørsel."
    ): (
        "Tax withholding for this payroll run is listed more than once in the same payment request."
    ),
    (
        "Lønnsutbetaling til samme mottaker i denne lønnskjøringen er oppgitt flere "
        "ganger i samme betalingsforespørsel."
    ): (
        "A salary payout to the same recipient in this payroll run is listed more than "
        "once in the same payment request."
    ),
    "et reverseringsbilag kan ikke matches mot en korttransaksjon": (
        "A reversal voucher cannot be matched against a card transaction."
    ),
    "et reversert bilag kan ikke matches mot en korttransaksjon": (
        "A reversed voucher cannot be matched against a card transaction."
    ),
    # Peppol uncertain send & manual settlement
    "bare usikre EHF-sendinger som venter på avklaring kan avklares manuelt": (
        "Only uncertain EHF transmissions awaiting clarification can be settled manually."
    ),
    "finner ikke EHF-sendingen": "EHF transmission not found.",
    (
        "Sendingen fikk et usikkert svar fra tilgangspunktet, så vi vet ikke om fakturaen "
        "kom frem. Spør kunden om fakturaen har kommet frem før du sender på nytt."
    ): (
        "The transmission received an uncertain response from the access point, so delivery could "
        "not be confirmed. Ask the customer if they received the invoice before sending again."
    ),
    (
        "Sendingen fikk et usikkert svar på grunn av en uventet feil under overføring. "
        "Spør kunden om fakturaen har kommet frem før du sender på nytt."
    ): (
        "The transmission received an uncertain response due to an unexpected transfer error. "
        "Ask the customer if they received the invoice before sending again."
    ),
    (
        "tilbudet må bekreftes med gyldig kontrollsum (expected_fingerprint). "
        "Last inn tilbudet på nytt før du aksepterer"
    ): (
        "The quote must be confirmed with a valid checksum (expected_fingerprint). "
        "Reload the quote before accepting."
    ),
    # Stocktake, FX revaluation, annual accounts, and A-melding hardening
    "begrunnelsen for reversering må være minst 10 tegn (bokføringsforskriften § 5-12)": (
        "The reversal reason must be at least 10 characters (Bookkeeping Regulation § 5-12)."
    ),
    "bilaget er ikke et varetellingsbilag": "This voucher is not a stocktake voucher.",
    "varetellingsbilaget er allerede reversert": (
        "This stocktake voucher has already been reversed."
    ),
    "varetellings- og lagerbilag reverseres under Lager, med en begrunnelse": (
        "Stocktake and inventory vouchers are reversed under Inventory, with a reason."
    ),
    "ugyldig reverseringsmodus: bruk 'nytt_aar' eller 'rett'": (
        "Invalid reversal mode: use 'nytt_aar' or 'rett'."
    ),
    (
        "Svaret fra Altinn gikk tapt under signering. Årsregnskapet kan likevel være signert "
        "og innsendt i Altinn. Oppdater status eller kontroller Altinn før du eventuelt "
        "forsøker å signere på nytt."
    ): (
        "The response from Altinn was lost during signing. The annual accounts may still have "
        "been signed and submitted in Altinn. Refresh status or check Altinn before attempting "
        "to sign again."
    ),
    "ugyldig beløp for foreslått utbytte": "Invalid amount for proposed dividend.",
    (
        "kan ikke kombinere replacement_meldings_id med "
        "confirm_not_filed_at_skatteetaten=true. Oppgi enten meldingsId fra det andre "
        "programmet for erstatningsmelding, eller bekreft at måneden aldri ble sendt "
        "til Skatteetaten."
    ): (
        "Cannot combine replacement_meldings_id with confirm_not_filed_at_skatteetaten=true. "
        "Provide either the meldingsId from the other program for a replacement filing, or "
        "confirm that the month was never submitted to Skatteetaten."
    ),
    (
        "kan ikke angre «Sendt fra et annet program» uten å oppgi det andre programmets "
        "meldingsId (replacement_meldings_id), fordi en ny a-melding fra Myntos uten "
        "erstatterMeldingsId vil gjøre at Skatteetaten teller begge a-meldingene dobbelt. "
        "Oppgi meldingsId fra det andre programmet (eller fra A07 i Altinn), eller bekreft "
        "med confirm_not_filed_at_skatteetaten=true hvis måneden ble merket ved en feil og "
        "aldri ble sendt til Skatteetaten."
    ): (
        "Cannot withdraw 'Filed from another program' without providing the other program's "
        "meldingsId (replacement_meldings_id), because sending a new A-melding from Myntos "
        "without erstatterMeldingsId causes Skatteetaten to count both filings. Provide the "
        "meldingsId from the other program (or from A07 in Altinn), or confirm with "
        "confirm_not_filed_at_skatteetaten=true if the month was marked by mistake and never "
        "submitted to Skatteetaten."
    ),
    "a-meldingen ble ikke sendt fra Myntos og kan ikke oppdateres med A03 fra Skatteetaten": (
        "This A-melding was not sent from Myntos and cannot be updated with A03 from Skatteetaten."
    ),
    # Mandatory 2FA session & attestering account binding
    (
        "selskapet krever tofaktorautentisering (TOTP, passnøkkel eller BankID), men denne "
        "innloggingen ble gjort uten tofaktor. Logg ut og logg inn på nytt med passnøkkel, "
        "TOTP eller BankID."
    ): (
        "This company requires two-factor authentication (TOTP, passkey, or BankID), but this "
        "session was signed in without two-factor authentication. Sign out and sign in again "
        "with a passkey, TOTP, or BankID."
    ),
    (
        "kontonummeret på leverandørfakturaen har endret seg etter innsending til attestering. "
        "Trekk tilbake og send inn fakturaen på nytt"
    ): (
        "The bank account number on this supplier invoice changed after it was submitted for "
        "approval. Withdraw the request and submit the invoice again."
    ),
    # Multi-client API key administration (/klienter/#api-nokler)
    ("samlet nøkkeladministrasjon må åpnes i Myntos, ikke fra ansatt- eller timelisteportalen."): (
        "Multi-client API key administration must be opened in Myntos, not from the "
        "employee or timesheet portal."
    ),
    "velg minst ett selskap å opprette nøkkel for": (
        "Select at least one company to create a key for."
    ),
    "velg minst en nøkkel å stoppe": "Select at least one key to stop.",
    "du har ikke regnskapstilgang i alle valgte selskaper.": (
        "You do not have accounting access in all selected companies."
    ),
    "betalingsbunten er ikke eksportert som pain.001 ennå; eksporter den først i Myntos": (
        "The payment batch has not been exported as pain.001 yet; export it first in Myntos."
    ),
    "nøkkelen mangler tilgangen «post» for å synkronisere banktransaksjoner inn i bilagsarkivet": (
        "The key lacks the 'post' scope required to sync bank transactions into the "
        "voucher archive."
    ),
    "Fant ikke banktransaksjonen i lagrede kontoutskrifter.": (
        "Could not find the bank transaction in stored bank statements."
    ),
    (
        "en API-nøkkel kan ikke endre forfallsdato på en faktura mens automatisk "
        "e-postutsending for purreplan er aktivert eller en purrekjøring pågår; "
        "gjør endringen selv i Myntos"
    ): (
        "An API key cannot change an invoice due date while automatic email delivery for "
        "the reminder plan is enabled or a reminder run is in progress; make the change "
        "yourself in Myntos"
    ),
}

DOMAIN_EXTRA_PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    # M1: Leases & association dues & prepaid EHF
    (
        re.compile(
            r"^Husleie for (.+?) (\d{4}) er allerede fakturert for de valgte leieforholdene$"
        ),
        r"Rent for \1 \2 has already been invoiced for the selected leases.",
    ),
    (
        re.compile(r"^Ingen valgte leieforhold løper i (.+?) (\d{4}) \(sluttdato er passert\)$"),
        r"None of the selected leases are active in \1 \2 (end date has passed).",
    ),
    (
        re.compile(r"^Årskontingent for (\d{4}) er allerede fakturert for alle valgte medlemmer$"),
        r"Annual membership dues for \1 have already been invoiced for all selected members.",
    ),
    (
        re.compile(r"^Forskuddsbetalt beløp på EHF-faktura (.+?), (.+)$"),
        r"Prepaid amount on EHF invoice \1, \2",
    ),
    # M2: Payroll warnings & errors
    (
        re.compile(
            r"^(.+?) fyller 60 år i (\d{4}) og har rett på ekstra 2,3 % feriepenger i (\d{4}), "
            r"men tidligere bokførte lønnskjøringer har lavere avsetning "
            r"\(mangler ([0-9.,]+) kr\)\. "
            r"Kjør «Etterberegn feriepenger for året» under Lønnsinnstillinger før "
            r"regnskapsåret (\d{4}) avsluttes\.$"
        ),
        r"\1 turns 60 in \2 and is entitled to the extra 2.3% holiday pay in \3, but earlier "
        r"posted payroll runs accrued less (shortfall \4 NOK). Run 'Recalculate holiday pay "
        r"for the year' under Payroll settings before closing financial year \5.",
    ),
    (
        re.compile(
            r"^(.+?) har negativ nettolønn \((-?[0-9.,]+) kr\)\. Kontroller ferietrekk, "
            r"trekk i lønn og forskuddstrekk før bokføring\.$"
        ),
        r"\1 has negative net pay (\2 NOK). Check holiday deductions, payroll deductions, "
        r"and tax withholding before posting.",
    ),
    (
        re.compile(
            r"^(.+?) får utbetalt feriepenger \(([0-9.,]+) kr\) samtidig med fastlønn "
            r"\(([0-9.,]+) kr\) uten ferietrekk \(trekk i lønn for ferie\)\. Kontroller om "
            r"det skal legges inn ferietrekk for feriedager i juni\.$"
        ),
        r"\1 is receiving holiday pay (\2 NOK) alongside fixed salary (\3 NOK) without a "
        r"holiday deduction. Check whether a holiday deduction should be entered for June.",
    ),
    (
        re.compile(
            r"^(.+?) har flere arbeidsforhold i perioden: samlet fastlønn er beregnet "
            r"forholdsmessig til ([0-9.,]+) kr\. Overstyr grunnlønnen dersom bedriften "
            r"beregner delmåned etter arbeidsdager\.$"
        ),
        r"\1 has multiple employments in the period: combined base salary was prorated to "
        r"\2 NOK. Override base salary if the company prorates partial months by working days.",
    ),
    (
        re.compile(
            r"^feriepenger for (.+?) for (\d{4}) er allerede utbetalt ved sluttoppgjør "
            r"\(([0-9.,]+) kr\) og kan ikke utbetales på nytt\.$"
        ),
        r"Holiday pay for \1 for \2 was already paid out on final settlement (\3 NOK) and "
        r"cannot be paid out again.",
    ),
    # M3: Currency revaluation, Skattemelding, MVA filing, Z-report, Loans, Accruals
    (
        re.compile(
            r"^Tidligere års valutavurdering \((.+?)\) er ikke reversert per 1\. januar\. "
            r"Reverser den på 1\. januar i påfølgende år for å unngå at gammel kursdifferanse "
            r"blir liggende igjen på 1500/2400 etter betaling\.$"
        ),
        r"Prior-year currency revaluation (\1) has not been reversed on 1 January. Reverse "
        r"it on 1 January of the following year to prevent stale FX differences remaining "
        r"on accounts 1500/2400 after payment.",
    ),
    (
        re.compile(
            r"^det finnes allerede en ikke-reversert valutavurdering per (\d{2}\.\d{2}\.\d{4})\. "
            r"Reverser det eksisterende bilaget før du bokfører på nytt$"
        ),
        r"An unreversed currency revaluation already exists as of \1. Reverse the existing "
        r"voucher before posting again.",
    ),
    (
        re.compile(
            r"^reverseringsdato \((\d{2}\.\d{2}\.\d{4})\) kan ikke være før "
            r"valutavurderingsdatoen \((\d{2}\.\d{2}\.\d{4})\)$"
        ),
        r"Reversal date (\1) cannot be before the currency revaluation date (\2).",
    ),
    (
        re.compile(
            r"^Skjermingsrenten for (\d{4}) \(([0-9.,]+) %\) er merket som foreløpig i "
            r"Skatteetatens kodeliste og kan bli endret når endelig sats fastsettes i januar "
            r"(\d{4})\. Kontroller satsen før endelig innsending av skattemeldingen\.$"
        ),
        r"The shielding interest rate for \1 (\2%) is marked provisional in the Tax "
        r"Administration's code list and may change when finalized in January \3. Verify "
        r"the rate before final tax return submission.",
    ),
    (
        re.compile(
            r"^Meldingen er sendt og godkjent av Altinn, men oppgjøret mot 2740 ble ikke "
            r"ført: (.+)$"
        ),
        r"The return was submitted and accepted by Altinn, but the settlement to account "
        r"2740 was not posted: \1",
    ),
    (
        re.compile(
            r"^skattemeldingen for (\d{4}) er allerede sendt med de samme tallene\. Gjør "
            r"endringer i regnskapet eller grunnlaget og bekreft erstatningsmelding hvis du "
            r"skal sende en ny$"
        ),
        r"The tax return for \1 has already been submitted with identical figures. Make "
        r"changes to the books or tax basis and confirm a replacement return to submit again.",
    ),
    (
        re.compile(
            r"^skattemeldingen for (\d{4}) er allerede sendt til Skatteetaten\. Bekreft "
            r"eksplisitt erstatningsmelding \(erstatning=true\) for å erstatte den tidligere "
            r"innsendingen$"
        ),
        r"The tax return for \1 has already been submitted to the Tax Administration. "
        r"Explicitly confirm a replacement return (erstatning=true) to replace the previous "
        r"submission.",
    ),
    (
        re.compile(
            r"^(?:Z-rapport (.+?)|Et identisk dagsoppgjør) per (\d{2}\.\d{2}\.\d{4}) er "
            r"allerede bokført \(bilag (.+?)\)\. Reverser eksisterende bilag før du bokfører "
            r"på nytt\.$"
        ),
        r"Z-report / daily settlement for \2 has already been posted (voucher \3). Reverse "
        r"the existing voucher before booking again.",
    ),
    (
        re.compile(
            r"^(?:Dagsoppgjøret (.+?)|Et identisk dagsoppgjør) per (\d{2}\.\d{2}\.\d{4}) er "
            r"allerede bokført \(bilag (.+?)\)\. Reverser det eksisterende bilaget først "
            r"dersom du vil bokføre dagsoppgjøret på nytt\.$"
        ),
        r"Daily settlement for \2 has already been posted (voucher \3). Reverse the existing "
        r"voucher first if you want to book the daily settlement again.",
    ),
    (
        re.compile(
            r"^det er allerede bokført en lånetermin for dette lånet per (\d{2}\.\d{2}\.\d{4})\. "
            r"Reverser den eksisterende terminen først hvis den må rettes, eller bruk ekstra "
            r"avdrag$"
        ),
        r"A loan installment has already been posted for this loan on \1. Reverse the "
        r"existing installment first if it needs correction, or post an extra principal payment.",
    ),
    (
        re.compile(
            r"^det er allerede bokført et identisk ekstra avdrag på ([0-9.,]+) kr for dette "
            r"lånet per (\d{2}\.\d{2}\.\d{4})\. Reverser det eksisterende bilaget først hvis "
            r"det skal rettes$"
        ),
        r"An identical extra principal payment of \1 NOK has already been posted for this "
        r"loan on \2. Reverse the existing voucher first if it needs correction.",
    ),
    (
        re.compile(
            r"^bilag (.+?) har allerede en aktiv periodisering på konto (.+?)\. Reverser den "
            r"eksisterende periodiseringen først dersom bilaget skal periodiseres på nytt$"
        ),
        r"Voucher \1 already has an active accrual schedule on account \2. Reverse the "
        r"existing accrual first if the voucher needs to be accrued again.",
    ),
    # M4: Connectors, ZTL payments, Firmakort, Open banking
    (
        re.compile(r"^Shopify oppdaterte ordrer ga HTTP (\d+)$"),
        r"Shopify updated orders returned HTTP \1.",
    ),
    (
        re.compile(r"^WooCommerce oppdaterte ordrer ga HTTP (\d+)$"),
        r"WooCommerce updated orders returned HTTP \1.",
    ),
    (
        re.compile(
            r"^Mva-meldingen har allerede en aktiv eller fullført bankbetaling "
            r"\(status: (.+?)\)\. Avbryt eller bokfør den eksisterende betalingen før du "
            r"oppretter en ny\.$"
        ),
        r"This VAT return already has an active or completed bank payment (status: \1). "
        r"Cancel or book the existing payment before creating a new one.",
    ),
    (
        re.compile(
            r"^Forskuddstrekk for denne lønnskjøringen har allerede en aktiv eller fullført "
            r"bankbetaling \(status: (.+?)\)\. Avbryt eller bokfør den eksisterende "
            r"betalingen før du oppretter en ny\.$"
        ),
        r"Tax withholding for this payroll run already has an active or completed bank "
        r"payment (status: \1). Cancel or book the existing payment before creating a new one.",
    ),
    (
        re.compile(
            r"^Lønnskjøringen har allerede en aktiv eller fullført bankbetaling "
            r"\(status: (.+?)\)\. Avbryt eller bokfør den eksisterende betalingen før du "
            r"oppretter en ny\.$"
        ),
        r"This payroll run already has an active or completed bank payment (status: \1). "
        r"Cancel or book the existing payment before creating a new one.",
    ),
    (
        re.compile(
            r"^kortoppgjøret for ((?>(?:(?! den \d{4}-\d{2}-\d{2}).)+)) den "
            r"(\d{4}-\d{2}-\d{2}) er allerede bokført \(bilag ([^)]+)\)\. "
            r"Reverser det eksisterende oppgjørsbilaget først hvis beløpet eller "
            r"kontoen var feil$"
        ),
        r"The card settlement for \1 on \2 has already been posted (voucher \3). Reverse "
        r"the existing settlement voucher first if the amount or account was wrong.",
    ),
    (
        re.compile(
            r"^Linje (\d+): beløpet er oppgitt i NOK selv om valutakolonnen viser (.+?); "
            r"importert som NOK uten valutaomregning\.$"
        ),
        r"Line \1: amount is stated in NOK even though the currency column shows \2; "
        r"imported as NOK without FX conversion.",
    ),
    (
        re.compile(
            r"^bilaget \((.+?)\) har netto 0,00 kr på konto (.+?) og kan ikke matches mot "
            r"korttransaksjonen$"
        ),
        r"Voucher \1 has a net balance of 0.00 NOK on account \2 and cannot be matched "
        r"to the card transaction.",
    ),
    (
        re.compile(
            r"^bilaget \((.+?)\) har motsatt fortegn av korttransaksjonen \((-?[0-9.,]+) kr\) "
            r"på konto (.+?)$"
        ),
        r"Voucher \1 has the opposite sign from the card transaction (\2 NOK) on account \3.",
    ),
    (
        re.compile(
            r"^beløpet på bilaget \((.+?), ([0-9.,]+) kr\) avviker for mye fra "
            r"korttransaksjonen \(([0-9.,]+) kr\)$"
        ),
        r"Voucher \1 amount (\2 NOK) differs too much from the card transaction (\3 NOK).",
    ),
    (
        re.compile(
            r"^bilaget \((.+?)\) har ingen beløpslinjer som kan matches mot korttransaksjonen$"
        ),
        r"Voucher \1 has no monetary lines that can be matched against the card transaction.",
    ),
    (
        re.compile(
            r"^(.+?) er ikke integrert i Myntos ennå\. Bruk en aktivert PSD2-leverandør for "
            r"direkte bankkobling, eller importer camt\.053-kontoutskrifter og "
            r"OCR/camt\.054-filer manuelt\.$"
        ),
        r"\1 is not integrated into Myntos yet. Use an enabled PSD2 provider for direct bank "
        r"connectivity, or import camt.053 bank statements and OCR/camt.054 files manually.",
    ),
    # Partial credit notes per VAT code
    (
        re.compile(
            r"^kreditnotaen krediterer ([0-9.,]+) ([^,\s)]+) i mva under mva-kode ([^,]+), som "
            r"overstiger gjenstående fakturert mva \(([0-9.,]+) ([^,\s)]+)\) på faktura (.+)$"
        ),
        r"The credit note credits \1 \2 in VAT under VAT code \3, which exceeds the remaining "
        r"invoiced VAT (\4 \5) on invoice \6.",
    ),
    (
        re.compile(
            r"^kreditnotaen krediterer ([0-9.,]+) ([^,\s)]+) eks\. mva under mva-kode ([^,]+), som "
            r"overstiger gjenstående fakturert grunnlag \(([0-9.,]+) ([^,\s)]+)\) på faktura (.+)$"
        ),
        r"The credit note credits \1 \2 ex. VAT under VAT code \3, which exceeds the remaining "
        r"invoiced net amount (\4 \5) on invoice \6.",
    ),
    # Stocktake 1460 confirmation guard & FX revaluation
    (
        re.compile(
            r"^Telleavviket for de talte varene er (-?[0-9 ]+,[0-9]{2}) kr, men bokføring vil "
            r"justere hovedbokskonto 1460 fra (-?[0-9 ]+,[0-9]{2}) kr til (-?[0-9 ]+,[0-9]{2}) kr "
            r"\(bokført beholdningsendring (-?[0-9 ]+,[0-9]{2}) kr, avvik (-?[0-9 ]+,[0-9]{2}) kr"
            r"\)\. Dette skjer når konto 1460 inneholder varelager som ikke samsvarer med "
            r"lagermodulen\. Bekreft bare hvis konto 1460 faktisk skal justeres til "
            r"lagermodulens totale verdi\.$"
        ),
        r"The counted variance for the counted items is \1 NOK, but posting will adjust general "
        r"ledger account 1460 from \2 NOK to \3 NOK (posted inventory change \4 NOK, difference "
        r"\5 NOK). This happens when account 1460 holds inventory that does not match the stock "
        r"module. Confirm only if account 1460 should be adjusted to the stock module's "
        r"total value.",
    ),
    (
        re.compile(
            r"^valutavurderingsbilaget er allerede tilbakeført per (\d{2}\.\d{2}\.\d{4}) "
            r"\(nytt år\) og kan ikke reverseres på nytt på (\d{2}\.\d{2}\.\d{4})\. Bruk "
            r"mode=rett ved reversering når en feil valutavurdering skal rettes samme år$"
        ),
        r"This currency revaluation voucher was already reversed on \1 (new year) and cannot be "
        r"reversed again on \2. Use mode=rett when reversing an erroneous revaluation in the "
        r"same year.",
    ),
    (
        re.compile(
            r"^reverseringsdato \((\d{2}\.\d{2}\.\d{4})\) kan ikke være før bilagsdatoen "
            r"\((\d{2}\.\d{2}\.\d{4})\)$"
        ),
        r"Reversal date (\1) cannot be earlier than the voucher date (\2).",
    ),
    (
        re.compile(
            r"^Det finnes allerede et bokført valutavurderingsbilag per (\d{2}\.\d{2}\.\d{4}) "
            r"\((.+?)\) som er tilbakeført i nytt år \((\d{2}\.\d{2}\.\d{4})\), slik at bilaget "
            r"fortsatt står per (\d{2}\.\d{2}\.\d{4})\. Bruk mode=rett ved reversering for å "
            r"rette en feil valutavurdering på samme dato\.$"
        ),
        r"A posted currency revaluation voucher already exists as of \1 (\2) and was reversed in "
        r"the new year (\3), so it still stands as of \4. Use mode=rett when reversing to "
        r"correct an erroneous revaluation on the same date.",
    ),
    (
        re.compile(
            r"^Det finnes allerede et bokført valutavurderingsbilag per (\d{2}\.\d{2}\.\d{4}) "
            r"\((.+?)\)\. Reverser eksisterende bilag på samme dato \(mode=rett\) før du "
            r"bokfører på nytt for å unngå dobbeltføring\.$"
        ),
        r"A posted currency revaluation voucher already exists as of \1 (\2). Reverse the "
        r"existing voucher on the same date (mode=rett) before booking again to avoid double "
        r"counting.",
    ),
    # Uncertain RF-1086 & annual accounts notes/loans
    (
        re.compile(
            r"^Svaret fra Skatteetaten gikk tapt eller ble avbrutt etter at "
            r"aksjonærregisteroppgaven ble sendt \((.+?)\)\. Oppgaven kan likevel være mottatt\. "
            r"Kontroller status i Altinn før du eventuelt sender på nytt\.$"
        ),
        r"The response from Skatteetaten was lost or interrupted after the Shareholder Register "
        r"return was sent (\1). The filing may still have been received. Check status in Altinn "
        r"before submitting again.",
    ),
    (
        re.compile(
            r"^Tilkoblingen mot Skatteetaten ble avbrutt etter innsending\. Oppgaven kan likevel "
            r"være mottatt\. Kontroller status i Altinn før du eventuelt sender på nytt "
            r"\((.+?)\)\.$"
        ),
        r"The connection to Skatteetaten was interrupted after submission. The filing may still "
        r"have been received. Check status in Altinn before submitting again (\1).",
    ),
    (re.compile(r"^ugyldig beløp for (.+?): (.+)$"), r"Invalid amount for \1: \2."),
    (re.compile(r"^ugyldig tall for (.+?): (.+)$"), r"Invalid number for \1: \2."),
    (
        re.compile(
            r"^det er allerede bokført en lånetermin for dette lånet i (\d{2}\.\d{4}) "
            r"\(per (\d{2}\.\d{2}\.\d{4})\)\. Reverser den eksisterende terminen først hvis den "
            r"må rettes, bruk ekstra avdrag, eller oppgi allow_duplicate=true hvis lånet har "
            r"flere terminer i samme måned$"
        ),
        r"A loan instalment has already been posted for this loan in \1 (as of \2). Reverse the "
        r"existing instalment first if it needs correction, use an extra repayment, or pass "
        r"allow_duplicate=true if the loan has multiple instalments in the same month.",
    ),
    # Holiday pay earning year, grunnbeløp, and A-melding elsewhere
    (
        re.compile(
            r"^grunnbeløp \(1G\) er ikke definert for dato (\d{4}-\d{2}-\d{2}) "
            r"\(støttet periode: (\d{4}-\d{2}-\d{2})-(\d{4}-\d{2}-\d{2})\)\.$"
        ),
        r"National Insurance basic amount (1G) is not defined for date \1 "
        r"(supported range: \2 to \3).",
    ),
    (
        re.compile(
            r"^ugyldig opptjeningsår for feriepenger for (.+?) \(«(.+?)»\)\. Velg «prior» "
            r"\((\d{4}), trekkfritt\) eller «current» \((\d{4}), skattepliktig\)\.$"
        ),
        r"Invalid holiday-pay earning year for \1 ('\2'). Choose 'prior' (\3, tax-free) or "
        r"'current' (\4, taxable).",
    ),
    (
        re.compile(
            r"^ugyldig opptjeningsår for feriepenger for (.+?) \((.+?)\)\. Velg (\d{4}) "
            r"\(«prior», trekkfritt\) eller (\d{4}) \(«current», skattepliktig\)\.$"
        ),
        r"Invalid holiday-pay earning year for \1 (\2). Choose \3 ('prior', tax-free) or \4 "
        r"('current', taxable).",
    ),
    (
        re.compile(
            r"^ugyldig opptjeningsår for feriepenger for (.+?)\. Velg «prior» \((\d{4}), "
            r"trekkfritt\) eller «current» \((\d{4}), skattepliktig\)\.$"
        ),
        r"Invalid holiday-pay earning year for \1. Choose 'prior' (\2, tax-free) or 'current' "
        r"(\3, taxable).",
    ),
    (
        re.compile(r"^feriepenger fra i fjor for (.+?) kan ikke være negativ$"),
        r"Prior-year holiday pay for \1 cannot be negative.",
    ),
    (
        re.compile(r"^feriepenger opptjent i år for (.+?) kan ikke være negativ$"),
        r"Current-year holiday pay for \1 cannot be negative.",
    ),
    (
        re.compile(
            r"^fordeling av feriepenger for (.+?) stemmer ikke med feriepengeutbetaling "
            r"\(0\.00 kr\)$"
        ),
        r"Holiday-pay split for \1 does not match the holiday-pay payout (0.00 NOK).",
    ),
    (
        re.compile(
            r"^kan ikke kombinere valg av opptjeningsår og manuell fordeling av feriepenger "
            r"for (.+?)$"
        ),
        r"Cannot combine earning-year selection and manual holiday-pay split for \1.",
    ),
    (
        re.compile(
            r"^fordeling av feriepenger for (.+?) \(([0-9.,]+) kr \+ ([0-9.,]+) kr\) må summere "
            r"til feriepengeutbetalingen \(([0-9.,]+) kr\)$"
        ),
        r"Holiday-pay split for \1 (\2 NOK + \3 NOK) must sum to the holiday-pay payout (\4 NOK).",
    ),
    (
        re.compile(
            r"^feriepenger fra i fjor \(([0-9.,]+) kr\) kan ikke overstige "
            r"feriepengeutbetalingen \(([0-9.,]+) kr\) for (.+?)$"
        ),
        r"Prior-year holiday pay (\1 NOK) cannot exceed the holiday-pay payout (\2 NOK) for \3.",
    ),
    (
        re.compile(
            r"^feriepenger opptjent i år \(([0-9.,]+) kr\) kan ikke overstige "
            r"feriepengeutbetalingen \(([0-9.,]+) kr\) for (.+?)$"
        ),
        r"Current-year holiday pay (\1 NOK) cannot exceed the holiday-pay payout (\2 NOK) for \3.",
    ),
    (
        re.compile(
            r"^kan ikke bokføre feriepengeutbetaling \(([0-9.,]+) kr\) for (.+?) uten å vite "
            r"hvilket år feriepengene ble opptjent\. Oppdater utkastet og oppgi om feriepengene "
            r"er opptjent i (\d{4}) \(trekkfritt\) eller i (\d{4}) \(skattepliktig\), eller "
            r"fordel beløpet mellom årene\.$"
        ),
        r"Cannot post holiday-pay payout (\1 NOK) for \2 without knowing which year the holiday "
        r"pay was earned. Update the draft and specify whether it was earned in \3 (tax-free) "
        r"or in \4 (taxable), or split the amount between the years.",
    ),
    (
        re.compile(r"^ugyldig (.+?) for a-melding: kan være høyst 128 tegn$"),
        r"Invalid \1 for A-melding: may be at most 128 characters.",
    ),
    (
        re.compile(
            r"^A-melding for (\d{4}-\d{2}) er merket som sendt fra et annet program\. Angre "
            r"merkingen først hvis du vil sende en erstatningsmelding fra Myntos "
            r"\(erstatterMeldingsId er lagret og vil bli brukt automatisk\)\.$"
        ),
        r"A-melding for \1 is marked as filed from another program. Withdraw the mark first if "
        r"you want to send a replacement filing from Myntos (erstatterMeldingsId is stored and "
        r"will be used automatically).",
    ),
    (
        re.compile(
            r"^A-melding for (\d{4}-\d{2}) er merket som sendt fra et annet program uten "
            r"meldingsId\. Skal du sende en erstatningsmelding fra Myntos, må du først angre "
            r"merkingen og oppgi det andre programmets meldingsId \(fra A07/Altinn\) slik at "
            r"Skatteetaten ikke teller begge a-meldingene dobbelt\.$"
        ),
        r"A-melding for \1 is marked as filed from another program without a meldingsId. To send "
        r"a replacement filing from Myntos, withdraw the mark first and provide the other "
        r"program's meldingsId (from A07/Altinn) so Skatteetaten does not count both "
        r"filings twice.",
    ),
    # Attestering account binding & ZTL payments
    (
        re.compile(
            r"^leverandørfaktura ((?>(?:(?! ble attestert ).)+)) ble attestert uten "
            r"kontonummer og må attesteres på nytt med kontonummer før betaling "
            r"\(regel «([^»]+)»\)$"
        ),
        r"Supplier invoice \1 was approved without a bank account number and must be re-approved "
        r"with the bank account number before payment (rule '\2').",
    ),
    (
        re.compile(
            r"^kontonummeret for betaling av leverandørfaktura "
            r"((?>(?:(?! stemmer ikke med ).)+)) stemmer ikke med det attesterte "
            r"kontonummeret \(regel «([^»]+)»\)\. Fakturaen må attesteres på nytt før betaling$"
        ),
        r"The payment bank account for supplier invoice \1 does not match the approved bank "
        r"account (rule '\2'). The invoice must be re-approved before payment.",
    ),
    (
        re.compile(
            r"^kontonummeret på leverandørfaktura "
            r"((?>(?:(?! stemmer ikke med ).)+)) stemmer ikke med det attesterte "
            r"kontonummeret \(regel «([^»]+)»\)\. Fakturaen må attesteres på nytt før betaling$"
        ),
        r"The bank account on supplier invoice \1 does not match the approved bank account "
        r"(rule '\2'). The invoice must be re-approved before payment.",
    ),
    (
        re.compile(
            r"^Utenlandsbetaling krever selskapets fullstendige adresse \((.+?)\)\. Legg inn "
            r"selskapets adresse under Innstillinger → Selskap før du sender betalingen\.$"
        ),
        r"International payment requires the company's full address (\1). Add the company's "
        r"address under Settings → Company before sending the payment.",
    ),
    (
        re.compile(r"^KID-nummeret \((.+?)\) for (.+?) feilet MOD10/MOD11-kontroll\.$"),
        r"The KID number (\1) for \2 failed MOD10/MOD11 validation.",
    ),
    (
        re.compile(
            r"^Mva-betalingen på ([0-9.,]+) kr for denne terminen er allerede bokført via en "
            r"annen bankbetaling\. Kontroller Bankavstemming eller bilaget før du bokfører "
            r"på nytt\.$"
        ),
        r"The VAT payment of \1 NOK for this period has already been booked via another bank "
        r"payment. Check Bank Reconciliation or the voucher before booking again.",
    ),
    (
        re.compile(
            r"^Forskuddstrekk for denne lønnskjøringen er allerede bokført\. "
            r"Kontroller Bankavstemming eller lønnsoversikten før du bokfører på nytt\.$"
        ),
        "Tax withholding for this payroll run has already been booked. Check Bank "
        "Reconciliation or the payroll overview before booking again.",
    ),
    (
        re.compile(
            r"^Lønnsutbetaling for denne lønnskjøringen er allerede bokført\. "
            r"Kontroller Bankavstemming eller lønnsoversikten før du bokfører på nytt\.$"
        ),
        "Salary payout for this payroll run has already been booked. Check Bank "
        "Reconciliation or the payroll overview before booking again.",
    ),
    (
        re.compile(
            r"^(.+?) for denne lønnskjøringen er allerede bokført\. Kontroller Bankavstemming "
            r"eller lønnsoversikten før du bokfører på nytt\.$"
        ),
        r"\1 for this payroll run has already been booked. Check Bank Reconciliation or the "
        r"payroll overview before booking again.",
    ),
    (
        re.compile(
            r"^prosjektet «(.+?)» er deaktivert\. Aktiver det igjen før du kobler bilag "
            r"eller fakturaer til det$"
        ),
        r"Project '\1' is deactivated. Re-activate it before linking vouchers or invoices to it.",
    ),
    (
        re.compile(
            r"^«(.+?)» er registrert som kunde, ikke leverandør\. Opprett eller velg en "
            r"leverandør$"
        ),
        r"'\1' is registered as a customer, not a supplier. Create or choose a supplier.",
    ),
    (
        re.compile(r"^dokumentet «(.+?)» i Innboks er allerede bokført$"),
        r"Inbox document '\1' has already been booked.",
    ),
    (
        re.compile(
            r"^dokumentet «(.+?)» ligger i søppelpost\. "
            r"Flytt det til Innboks før du kobler det til et bilag$"
        ),
        r"Document '\1' is in Spam. Move it to Inbox before attaching it to a voucher.",
    ),
    (
        re.compile(r"^dokumentet «(.+?)» er avvist\. Åpne det på nytt før du kobler det$"),
        r"Document '\1' is dismissed. Re-open it before attaching it.",
    ),
    (
        re.compile(r"^ugyldig favorittlenke: (.+)$"),
        r"Invalid favorite shortcut path: \1",
    ),
    (
        re.compile(
            r"^Forskuddstrekk på ([0-9.,]+) kr overstiger gjenstående ubetalt beløp "
            r"\(([0-9.,]+) kr\) på denne lønnskjøringen\. Kontroller Bankavstemming før du "
            r"bokfører på nytt\.$"
        ),
        r"Tax withholding of \1 NOK exceeds the remaining unpaid amount (\2 NOK) on this "
        r"payroll run. Check Bank Reconciliation before booking again.",
    ),
    (
        re.compile(
            r"^Lønnsutbetaling på ([0-9.,]+) kr overstiger gjenstående ubetalt beløp "
            r"\(([0-9.,]+) kr\) på denne lønnskjøringen\. Kontroller Bankavstemming før du "
            r"bokfører på nytt\.$"
        ),
        r"Salary payout of \1 NOK exceeds the remaining unpaid amount (\2 NOK) on this "
        r"payroll run. Check Bank Reconciliation before booking again.",
    ),
    (
        re.compile(
            r"^(.+?) på ([0-9.,]+) kr overstiger gjenstående ubetalt beløp \(([0-9.,]+) kr\) på "
            r"denne lønnskjøringen\. Kontroller Bankavstemming før du bokfører på nytt\.$"
        ),
        r"\1 of \2 NOK exceeds the remaining unpaid amount (\3 NOK) on this payroll run. "
        r"Check Bank Reconciliation before booking again.",
    ),
    (
        re.compile(r"^du kan opprette nøkler for høyst (\d+) selskaper om gangen$"),
        r"You can create keys for at most \1 companies at a time.",
    ),
    (
        re.compile(r"^du kan stoppe høyst (\d+) nøkler om gangen$"),
        r"You can stop at most \1 keys at a time.",
    ),
    (
        re.compile(
            r"^nøkler for KI-agenter og API er slått av for (.+?), og bare en eier eller "
            r"administrator kan slå dem på\.$"
        ),
        r"AI agent and API keys are turned off for \1, and only an owner or administrator "
        r"can turn them on.",
    ),
    (
        re.compile(
            r"^nøkler for KI-agenter og API er slått av for (.+?)\. Bekreft at du vil slå på "
            r"nøkler for de valgte selskapene før du oppretter\.$"
        ),
        r"AI agent and API keys are turned off for \1. Confirm that you want to enable keys "
        r"for the selected companies before creating.",
    ),
    (
        re.compile(
            r"^selskapet har allerede (\d+) aktive sammenligninger\. "
            r"Slett en eksisterende sammenligning før du laster opp en ny\.$"
        ),
        r"The company already has \1 active comparisons. "
        r"Delete an existing comparison before uploading a new one.",
    ),
    (
        re.compile(
            r"^selskapet har allerede (\d+) aktive vedleggsopplastinger\. "
            r"Slett eller arkiver en eksisterende opplasting før du laster opp en ny\.$"
        ),
        r"The company already has \1 active attachment uploads. "
        r"Delete or archive an existing upload before uploading a new one.",
    ),
    (
        re.compile(r"^opplastede filer overstiger maksgrensen på (\d+) MB samlet$"),
        r"Uploaded files exceed the combined \1 MB limit.",
    ),
    (
        re.compile(r"^du kan laste opp høyst (\d+) filer om gangen$"),
        r"You can upload at most \1 files at a time.",
    ),
)
