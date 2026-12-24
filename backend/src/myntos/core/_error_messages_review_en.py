"""English error and warning translations for Dec 2026 review hardening flows."""

from __future__ import annotations

import re

REVIEW_EXTRA_EXACT_EN: dict[str, str] = {
    # Payroll draft freshness
    (
        "skattetrekk, arbeidsgiveravgift, OTP eller feriepenger har endret seg siden "
        "lønnsutkastet ble opprettet (for eksempel på grunn av bokførte lønnskjøringer, "
        "oppdaterte skattekort eller endrede innstillinger). Oppdater utkastet før bokføring."
    ): (
        "Withholding tax, employer national insurance (AGA), pension (OTP), or holiday pay "
        "figures have changed since this payroll draft was created (for example due to posted "
        "payroll runs, updated tax cards, or changed settings). Refresh the draft before posting."
    ),
    # Payments, pain.001 & ZTL PSD2
    "samme leverandørfaktura kan ikke legges inn flere ganger i samme betalingsbunt": (
        "The same supplier invoice cannot be included more than once in the same payment batch."
    ),
    (
        "betalingsbunten er allerede sendt til banken via PSD2. Bekreft kanalbytte "
        "(confirm_channel_switch=true) hvis du likevel vil laste ned en pain.001-fil."
    ): (
        "This payment batch has already been sent to the bank via PSD2. Confirm a channel switch "
        "(confirm_channel_switch=true) if you still want to download a pain.001 file."
    ),
    "en API-nøkkel kan ikke bekrefte kanalbytte for en betalingsbunt": (
        "An API key cannot confirm a channel switch for a payment batch."
    ),
    (
        "Betalingsbunten er allerede eksportert som pain.001-fil. Bekreft kanalbytte "
        "(confirm_channel_switch=true) hvis du likevel vil sende den via PSD2."
    ): (
        "This payment batch has already been exported as a pain.001 file. Confirm a channel "
        "switch (confirm_channel_switch=true) if you still want to send it via PSD2."
    ),
    (
        "Alle linjene i betalingsbunten er allerede sendt til banken (eller har ukjent status "
        "etter tidligere forsøk)."
    ): (
        "All lines in this payment batch have already been sent to the bank (or have an unknown "
        "status after a previous attempt)."
    ),
    (
        "Fikk ikke kontakt med ZTL Payment under opprettelse av betaling. Betalingen er lagret "
        "med ukjent status; kontroller nettbanken før du prøver igjen."
    ): (
        "Could not reach ZTL Payment while creating the payment. The payment has been saved with "
        "unknown status; check your online bank before trying again."
    ),
    "Lønnskjøringen har allerede en aktiv eller fullført bankbetaling.": (
        "This payroll run already has an active or completed bank payment."
    ),
    "Leverandørfakturaen finnes ikke lenger og kan ikke godkjennes i BankID.": (
        "The supplier invoice no longer exists and cannot be approved in BankID."
    ),
    "Mva-meldingen er allerede betalt i regnskapet og kan ikke godkjennes i BankID.": (
        "The VAT return is already paid in the ledger and cannot be approved in BankID."
    ),
    "Lønnskjøringen er reversert eller ikke bokført lenger og kan ikke godkjennes i BankID.": (
        "The payroll run has been reversed or is no longer posted and cannot be approved in BankID."
    ),
    (
        "Ukjent status etter nettverksfeil eller tidsavbrudd mot ZTL. Kontroller nettbanken før "
        "du eventuelt oppretter betalingen på nytt."
    ): (
        "Unknown status after a network error or timeout against ZTL. Check your online bank "
        "before creating the payment again."
    ),
    (
        "Forskuddstrekk for denne lønnskjøringen er allerede opprettet eller betalt og ble hoppet "
        "over ved nytt forsøk på feilede lønnsmottakere."
    ): (
        "Tax withholding for this payroll run has already been created or paid and was skipped "
        "while retrying failed salary recipients."
    ),
    "Erstattet av ny valutakurs (kansellert hos ZTL)": (
        "Replaced by a new exchange rate (cancelled at ZTL)"
    ),
    "Erstattet av ny valutakurs (kansellering krever bekreftelse i banken)": (
        "Replaced by a new exchange rate (cancellation requires confirmation in the bank)"
    ),
    "Erstattet av ny valutakurs (kun kansellert lokalt)": (
        "Replaced by a new exchange rate (cancelled locally only)"
    ),
    # Government filings (MVA, NAV)
    (
        "det pågår allerede en innsending av mva-melding for denne terminen; kontroller status i "
        "Altinn før du prøver igjen"
    ): (
        "A VAT return submission is already in progress for this period; check status in Altinn "
        "before trying again."
    ),
    (
        "inntektsmeldingen er allerede under innsending eller har usikker status hos NAV; oppdater "
        "status fra NAV eller oppgi aarsak_innsending='Endring' hvis du skal sende en "
        "endringsmelding"
    ): (
        "This income report (inntektsmelding) is already being submitted or has an uncertain "
        "status at NAV; refresh status from NAV or pass aarsak_innsending='Endring' to submit "
        "an amended report."
    ),
    (
        "Tilkoblingen mot NAV feilet eller ga tidsavbrudd under innsending. Inntektsmeldingen kan "
        "likevel være mottatt av NAV. Oppdater status fra NAV eller hent forespørsler før du "
        "prøver på nytt."
    ): (
        "The connection to NAV failed or timed out during submission. NAV may still have received "
        "the income report. Refresh status from NAV or sync requests before trying again."
    ),
    (
        "NAV oppga at inntektsmeldingen allerede er sendt inn. Innsendings-ID er hentet fra NAV; "
        "bruk oppdater-status for å kontrollere behandling."
    ): (
        "NAV reported that this income report has already been submitted. The submission ID was "
        "retrieved from NAV; refresh status to check processing."
    ),
    (
        "NAV oppga at inntektsmeldingen allerede er sendt inn. Synkroniser forespørsler fra NAV "
        "eller sjekk Altinn for innsendings-ID før eventuell endringsmelding."
    ): (
        "NAV reported that this income report has already been submitted. Sync requests from NAV "
        "or check Altinn for the submission ID before sending an amendment."
    ),
    (
        "Forespørselen står fortsatt åpen hos NAV uten mottatt inntektsmelding. Du kan sende på "
        "nytt."
    ): ("The request is still open at NAV without a received income report. You can submit again."),
    # Commerce connectors (Shopify, Stripe, Zettle, SumUp, Klarna, Vipps, WooCommerce)
    "Shopify returnerte en ugyldig pagineringslenke": (
        "Shopify returned an invalid pagination link."
    ),
    "SumUp returnerte en ugyldig pagineringslenke": ("SumUp returned an invalid pagination link."),
    "Stripe avviste fornyelse av OAuth-token (koble til på nytt)": (
        "Stripe rejected OAuth token refresh (please reconnect)."
    ),
    "Zettle avviste fornyelse av OAuth-token (koble til på nytt)": (
        "Zettle rejected OAuth token refresh (please reconnect)."
    ),
    "SumUp avviste fornyelse av OAuth-token (koble til på nytt)": (
        "SumUp rejected OAuth token refresh (please reconnect)."
    ),
    (
        "Shopify nådde maks sidegrense ved henting av utbetalinger; synkroniser på nytt eller "
        "del opp perioden for å sikre fullstendig import."
    ): (
        "Shopify reached the maximum page limit while fetching payouts; sync again or split the "
        "date range to ensure a complete import."
    ),
    (
        "Shopify nådde maks sidegrense i en henting; kontroller at dagsoppgjøret er fullstendig "
        "før bokføring."
    ): (
        "Shopify reached the maximum page limit in one sync; verify the daily settlement is "
        "complete before booking."
    ),
    (
        "Stripe nådde maks sidegrense for balansebevegelser i denne utbetalingen; kontroller at "
        "oppgjøret er fullstendig før bokføring."
    ): (
        "Stripe reached the maximum page limit for balance transactions in this payout; verify "
        "the settlement is complete before booking."
    ),
    (
        "Stripe nådde maks sidegrense for utbetalinger i perioden; kontroller at alle utbetalinger "
        "er kommet med før bokføring."
    ): (
        "Stripe reached the maximum page limit for payouts in this period; verify all payouts "
        "were included before booking."
    ),
    (
        "Zettle nådde maks sidegrense i en henting; kontroller at dagsoppgjøret er fullstendig "
        "før bokføring."
    ): (
        "Zettle reached the maximum page limit in one sync; verify the daily settlement is "
        "complete before booking."
    ),
    (
        "SumUp nådde maks sidegrense i perioden; kontroller at dagsoppgjøret er fullstendig før "
        "bokføring."
    ): (
        "SumUp reached the maximum page limit in this period; verify the daily settlement is "
        "complete before booking."
    ),
    (
        "Klarna nådde maks sidegrense i en henting; kontroller at alle utbetalinger i perioden "
        "er kommet med."
    ): (
        "Klarna reached the maximum page limit in one sync; verify all payouts in this period "
        "were included."
    ),
    (
        "WooCommerce nådde grensen på 1 000 ordrer i en henting; kontroller at dagsoppgjøret er "
        "fullstendig før bokføring."
    ): (
        "WooCommerce reached the 1,000-order limit in one sync; verify the daily settlement is "
        "complete before booking."
    ),
    (
        "Vipps-oppgjøret for denne dagen er ikke lukket ennå (tryLater); nye transaksjoner kan "
        "fortsatt komme inn."
    ): (
        "The Vipps settlement for this day is not closed yet (tryLater); additional transactions "
        "may still arrive."
    ),
    (
        "Vipps nådde maks sidegrense i denne hentingen; kontroller at dagsoppgjøret er "
        "fullstendig før bokføring."
    ): (
        "Vipps reached the maximum page limit in this sync; verify the daily settlement is "
        "complete before booking."
    ),
    # Konsern & Byrå AML
    "Inntektsår må være et heltall": "Income year must be an integer.",
    "Inntektsår må være mellom 2000 og 2100": "Income year must be between 2000 and 2100.",
    (
        "fullført hvitvaskingskontroll må oppbevares i fem år etter hvitvaskingsloven § 30 og "
        "kan ikke slettes før oppbevaringsplikten utløper"
    ): (
        "Completed AML/KYC due-diligence records must be retained for five years under the "
        "Norwegian Anti-Money Laundering Act § 30 and cannot be deleted before the retention "
        "period expires."
    ),
    # Feedback Dec 2026: Payroll, Sales/Products/Portal, VAT, Cashflow/Mottatt, Bank
    "feriepengeoppgjør gjelder bare for juni (måned 6)": (
        "Holiday pay settlement only applies to June (month 6)."
    ),
    "bare et utkast til lønnskjøring kan forhåndsvises som utkast": (
        "Only a draft payroll run can be previewed as a draft."
    ),
    "e-postadressen er ikke gyldig": "The email address is not valid.",
    (
        "produktet har lagerbevegelser og kan ikke slettes fordi lagerhistorikken er grunnlag "
        "for varelagerverdien i regnskapet. Deaktiver produktet i stedet."
    ): (
        "The product has stock movements and cannot be deleted because inventory history "
        "underpins the stock valuation in the accounts. Deactivate the product instead."
    ),
    (
        "E-postutsending av dokumenter er midlertidig utilgjengelig. Prøv igjen senere, eller "
        "bruk kundelenke eller last ned PDF i stedet."
    ): (
        "Email delivery of documents is temporarily unavailable. Please try again later, "
        "or use a share link or download the PDF instead."
    ),
    (
        "E-postutsending av dokumenter er midlertidig utilgjengelig. Bruk kundelenke eller "
        "last ned PDF i stedet."
    ): (
        "Email delivery of documents is temporarily unavailable. "
        "Use a share link or download the PDF instead."
    ),
    (
        "E-postutsending av dokumenter er midlertidig utilgjengelig. Prøv igjen senere eller "
        "last ned PDF."
    ): (
        "Email delivery of documents is temporarily unavailable. Please try again later or "
        "download the PDF."
    ),
    ("E-postutsending av dokumenter er midlertidig utilgjengelig og kunden kan ikke motta EHF."): (
        "Email delivery of documents is temporarily unavailable and the customer cannot receive "
        "EHF."
    ),
    "E-postutsending av dokumenter er midlertidig utilgjengelig": (
        "Email delivery of documents is temporarily unavailable."
    ),
    "EHF-sending er midlertidig utilgjengelig. Prøv igjen senere eller last ned PDF.": (
        "EHF delivery is temporarily unavailable. Please try again later or download the PDF."
    ),
    "merke en mva-termin som sendt fra et annet program og bokføre mva-oppgjøret": (
        "mark a VAT period as filed from another program and post the VAT settlement"
    ),
    (
        "merke avsluttede mva-terminer i et år som sendt fra et annet program og bokføre "
        "mva-oppgjørene"
    ): (
        "mark ended VAT periods in a year as filed from another program and post the VAT "
        "settlements"
    ),
    (
        "angre merking av mva-termin som sendt fra et annet program og reversere "
        "mva-oppgjørsbilaget"
    ): ("undo a VAT period's filed-elsewhere mark and reverse the VAT settlement voucher"),
    "importere tidligere mva-melding fra Altinn-XML og bokføre mva-oppgjøret": (
        "import a prior VAT return from Altinn XML and post the VAT settlement"
    ),
    "et bilag kan ikke føres både som ubetalt leverandørfaktura og som privat utlegg": (
        "A voucher cannot be posted both as an unpaid supplier invoice and as a private outlay."
    ),
    "oppgi beløp (gross_amount) når du ikke sender linjer (lines)": (
        "Provide an amount (gross_amount) when not sending lines (lines)."
    ),
    "inntekt kan ikke føres som privat utlegg. Før inntekter via bank eller faktura": (
        "Income cannot be booked as a private outlay. Record income via bank or invoice."
    ),
    "inntektslinjer kan ikke føres som privat utlegg. Før inntekter via bank eller faktura": (
        "Income lines cannot be booked as a private outlay. Record income via bank or invoice."
    ),
    ("et sammensatt bilag må ha minst to linjer. En enkelt linje føres som et vanlig utlegg"): (
        "A composite voucher must have at least two lines. A single line is posted as an "
        "ordinary outlay."
    ),
    (
        "linjene går i null, så utlegget har ikke noe beløp å føre mot privatkonto eller "
        "ansattgjeld"
    ): (
        "The lines net to zero, so the outlay has no amount to post against the private "
        "account or employee payable."
    ),
    "overbetaling med restkonto støttes bare ved innbetaling på kundefakturaer": (
        "Overpayment with a remainder account is only supported for customer invoice payments."
    ),
    "en bankregel for kundefordringer (1500) må ha en valgt kunde": (
        "A bank rule for accounts receivable (1500) must have a selected customer."
    ),
    "en bankregel for leverandørgjeld (2400) må ha en valgt leverandør": (
        "A bank rule for accounts payable (2400) must have a selected supplier."
    ),
    (
        "konto 1500 (Kundefordringer) krever at du velger kunde, eller avstemmer banklinjen "
        "mot en åpen kundefaktura"
    ): (
        "Account 1500 (Accounts receivable) requires selecting a customer, or reconciling the "
        "bank line against an open customer invoice."
    ),
    (
        "konto 2400 (Leverandørgjeld) krever at du velger leverandør, eller avstemmer "
        "banklinjen mot en åpen leverandørfaktura"
    ): (
        "Account 2400 (Accounts payable) requires selecting a supplier, or reconciling the "
        "bank line against an open supplier invoice."
    ),
}

REVIEW_EXTRA_PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    # Payments, pain.001 & ZTL PSD2
    (
        re.compile(r"^(.+?) ligger allerede i betalingsbunt (.+?) \(status: (.+?)\)$"),
        r"\1 is already included in payment batch \2 (status: \3).",
    ),
    (
        re.compile(r"^(.+?) har allerede en aktiv eller fullført PSD2-betaling \(status: (.+?)\)$"),
        r"\1 already has an active or completed PSD2 payment (status: \2).",
    ),
    (
        re.compile(
            r"^Leverandørfaktura (.+?) er allerede eksportert i betalingsbunt (.+?) "
            r"\(status: (.+?)\)\. Kontroller betalingsbunten før du sender via PSD2\.$"
        ),
        r"Supplier invoice \1 has already been exported in payment batch \2 (status: \3). "
        r"Review the payment batch before sending via PSD2.",
    ),
    (
        re.compile(
            r"^Lønnskjøringen er allerede eksportert i betalingsbunt (.+?) \(status: (.+?)\)\. "
            r"Kontroller betalingsbunten før du sender via PSD2\.$"
        ),
        r"This payroll run has already been exported in payment batch \1 (status: \2). "
        r"Review the payment batch before sending via PSD2.",
    ),
    (
        re.compile(
            r"^Forskuddstrekk for denne lønnskjøringen er allerede eksportert i betalingsbunt "
            r"(.+?) \(status: (.+?)\)\. Kontroller betalingsbunten før du sender via PSD2\.$"
        ),
        r"Tax withholding for this payroll run has already been exported in payment batch \1 "
        r"(status: \2). Review the payment batch before sending via PSD2.",
    ),
    (
        re.compile(
            r"^Betalingslinjen har allerede en aktiv eller ukjent PSD2-betaling "
            r"\(status: (.+?)\)\.$"
        ),
        r"This payment line already has an active or unknown PSD2 payment (status: \1).",
    ),
    (
        re.compile(r"^Betalingsbunten har status «(.+?)» og kan ikke sendes via PSD2\.$"),
        r"Payment batch has status '\1' and cannot be sent via PSD2.",
    ),
    (
        re.compile(r"^Leverandørfaktura (.+?) er reversert og kan ikke godkjennes i BankID\.$"),
        r"Supplier invoice \1 has been reversed and cannot be approved in BankID.",
    ),
    (
        re.compile(
            r"^Leverandørfaktura (.+?) er allerede betalt i regnskapet og kan ikke godkjennes i "
            r"BankID\.$"
        ),
        r"Supplier invoice \1 is already paid in the ledger and cannot be approved in BankID.",
    ),
    (
        re.compile(
            r"^Betalingsbeløpet \(([0-9.,]+) ([A-Z]{3})\) overstiger gjenstående beløp "
            r"\(([0-9.,]+) ([A-Z]{3})\) på leverandørfaktura (.+?)\.$"
        ),
        r"Payment amount (\1 \2) exceeds remaining unpaid balance (\3 \4) on supplier invoice \5.",
    ),
    (
        re.compile(
            r"^(\d+) linje\(r\) i betalingsbunten har ukjent status etter tidligere nettverksfeil "
            r"og ble hoppet over\. Kontroller nettbanken for disse linjene\.$"
        ),
        r"\1 line(s) in the payment batch have unknown status after an earlier network error and "
        r"were skipped. Check your online bank for these lines.",
    ),
    (
        re.compile(
            r"^(\d+) linje\(r\) i betalingsbunten var allerede sendt til banken og ble hoppet "
            r"over\.$"
        ),
        r"\1 line(s) in the payment batch were already sent to the bank and were skipped.",
    ),
    (
        re.compile(
            r"^Hoppet over (\d+) ansatt\(e\) som allerede har en aktiv eller fullført "
            r"lønnsutbetaling\. Oppretter ny utbetaling kun for gjenstående eller feilede "
            r"mottakere\.$"
        ),
        r"Skipped \1 employee(s) who already have an active or completed salary payout. Creating "
        r"a new payout only for remaining or failed recipients.",
    ),
    (
        re.compile(
            r"^Erstattet av ny valutakurs \(kun kansellert lokalt; "
            r"ZTL kunne ikke kansellere: (.+)\)$"
        ),
        r"Replaced by a new exchange rate (cancelled locally only; ZTL could not cancel: \1)",
    ),
    # Government filings (Årsregnskap & 6G)
    (
        re.compile(
            r"^Det finnes allerede en aktiv innsending av årsregnskapet for (\d{4}) med de samme "
            r"tallene\. Signer den eksisterende innsendingen eller oppdater status fra Altinn\.$"
        ),
        r"An active annual accounts submission for \1 with the same figures already exists. Sign "
        r"the existing submission or refresh status from Altinn.",
    ),
    (
        re.compile(
            r"^Foreløpig 6G-grense \((.+?) kr/mnd basert på 1G = (.+?) kr\): inntekten er avkortet "
            r"mot foreløpig grunnbeløp fra 1\. mai (\d{4}); refusjonskravet kan være for lavt frem "
            r"til ny G-sats er oppdatert\.$"
        ),
        r"Provisional 6G cap (\1 NOK/month based on 1G = \2 NOK): income is capped using the "
        r"provisional National Insurance basic amount from 1 May \3; the refund claim may be too "
        r"low until the new G rate is published.",
    ),
    (
        re.compile(
            r"^Foreløpig 6G-grense \((.+?) kr/mnd basert på 1G = (.+?) kr\): grunnbeløpet fra "
            r"1\. mai (\d{4}) er ikke oppdatert ennå\. Kontroller beløpet når ny G-sats er "
            r"fastsatt\.$"
        ),
        r"Provisional 6G cap (\1 NOK/month based on 1G = \2 NOK): the basic amount from 1 May \3 "
        r"has not been updated yet. Review the amount once the new G rate is confirmed.",
    ),
    # Commerce connectors
    (
        re.compile(r"^OAuth-fornyelse er ikke støttet for (.+)$"),
        r"OAuth token refresh is not supported for \1.",
    ),
    (
        re.compile(r"^(Stripe|Zettle|SumUp) OAuth-fornyelse ga HTTP (\d+)$"),
        r"\1 OAuth refresh returned HTTP \2.",
    ),
    (
        re.compile(
            r"^Vipps fant ikke oppgjørskontoen eller datoen (\d{4}-\d{2}-\d{2}) \(HTTP 404\)$"
        ),
        r"Vipps could not find the settlement ledger or date \1 (HTTP 404).",
    ),
    (
        re.compile(r"^Vipps returnerte ugyldig svar for (\d{4}-\d{2}-\d{2})$"),
        r"Vipps returned an invalid response for \1.",
    ),
    # Leases & Konsern
    (
        re.compile(
            r"^Ingen valgte leieforhold løper i (.+?) (\d{4}) \(leieforholdene har ikke startet "
            r"ennå eller har utløpt\)$"
        ),
        r"None of the selected leases are active in \1 \2 "
        r"(leases have not started yet or have expired).",
    ),
    (
        re.compile(
            r"^Ingen valgte leieforhold har startet i (.+?) (\d{4}) \(startdato er ikke nådd\)$"
        ),
        r"None of the selected leases have started in \1 \2 (start date not reached).",
    ),
    (
        re.compile(
            r"^Skjermingsrenten for (\d{4}) er ikke fastsatt i tabellen ennå\. Foreløpig sats "
            r"([0-9.,]+) % fra (\d{4}) er brukt\.$"
        ),
        r"The shielding rate for \1 has not been published in the table yet. Provisional rate "
        r"\2% from \3 was used.",
    ),
    (
        re.compile(
            r"^Inntektsår og skjermingsrente ble ikke oppgitt\. Foreløpig sats ([0-9.,]+) % fra "
            r"(\d{4}) er brukt\.$"
        ),
        r"Income year and shielding rate were not provided. Provisional rate \1% from \2 was used.",
    ),
    # Feedback Dec 2026: Payroll, Quotes, Cashflow, Mottatt, Bank
    (
        re.compile(
            r"^kan ikke generere A02 (XML|JSON) uten yrkeskode \(STYRK-98\) for "
            r"arbeidsforhold (.+)$"
        ),
        r"Cannot generate A02 \1 without an occupation code (STYRK-98) for employment \2.",
    ),
    (
        re.compile(
            r"^(.+?) slutter i (\d{4}) og får utbetalt ([0-9.,]+) kr i feriepenger i juni, "
            r"men (.+?) har ingen registrert feriepengeopptjening fra (\d{4})\. Velg om "
            r"feriepengene er opptjent i (\d{4}) \(trekkfritt\) eller i (\d{4}) "
            r"\(skattepliktig\), eller fordel beløpet mellom årene før bokføring\.$"
        ),
        r"\1 is leaving in \2 and is receiving \3 NOK in holiday pay in June, but \4 has no "
        r"recorded holiday-pay accrual from \5. Choose whether the holiday pay was earned in "
        r"\6 (tax-free) or in \7 (taxable), or split the amount between the years before posting.",
    ),
    (
        re.compile(
            r"^(.+?) får utbetalt ([0-9.,]+) kr i feriepenger utenfor junioppgjøret, men (.+?) "
            r"har ingen registrert feriepengeopptjening fra (\d{4})\. Velg om feriepengene er "
            r"opptjent i (\d{4}) \(trekkfritt\) eller i (\d{4}) \(skattepliktig\), eller fordel "
            r"beløpet mellom årene før bokføring\.$"
        ),
        r"\1 is receiving \2 NOK in holiday pay outside the June settlement, but \3 has no "
        r"recorded holiday-pay accrual from \4. Choose whether the holiday pay was earned in "
        r"\5 (tax-free) or in \6 (taxable), or split the amount between the years before posting.",
    ),
    (
        re.compile(
            r"^(.+?) får utbetalt ([0-9.,]+) kr i feriepenger uten registrert opptjening fra "
            r"(\d{4}) i (.+?)\. Velg om feriepengene er opptjent i (\d{4}) \(trekkfritt\) eller "
            r"i (\d{4}) \(skattepliktig\) før bokføring\.$"
        ),
        r"\1 is receiving \2 NOK in holiday pay with no recorded accrual from \3 in \4. Choose "
        r"whether the holiday pay was earned in \5 (tax-free) or in \6 (taxable) before posting.",
    ),
    (
        re.compile(r"^kan ikke gjenåpne som utkast fra status '([^']+)'$"),
        r"Cannot reopen as draft from status '\1'.",
    ),
    (
        re.compile(
            r"^Et ([A-ZÆØÅ]+) er en egen juridisk person og har ikke privatkonto \(2060\)\. "
            r"Uttak til eier føres i stedet som lønn under Lønn \(/lonn/\), vedtatt utbytte "
            r"under Lån og utbytte \(/laan/\), eller et aksjonærlån som må innrapporteres\.$"
        ),
        r"A \1 is a separate legal entity and has no private account (2060). Owner payouts "
        r"must instead be recorded as salary under Payroll (/lonn/), approved dividends under "
        r"Loans and dividends (/laan/), or a shareholder loan that must be reported.",
    ),
    (
        re.compile(
            r"^utlegget kan ikke føres både mot og på konto (\d+)\. Velg en kostnads- eller "
            r"balansekonto for selve kjøpet$"
        ),
        r"The outlay cannot be posted both to and against account \1. Choose an expense or "
        r"balance-sheet account for the purchase itself.",
    ),
    (
        re.compile(
            r"^konto (\d+) kan ikke brukes som restkonto for overbetaling\. Velg for eksempel "
            r"2900 \(Forskudd fra kunder\), 7740 \(Øreavrunding\) eller 3900 \(Annen "
            r"driftsinntekt\)$"
        ),
        r"Account \1 cannot be used as an overpayment remainder account. Choose for example "
        r"2900 (Customer advances), 7740 (Rounding), or 3900 (Other operating income).",
    ),
    (
        re.compile(
            r"^konto (\d+) er en bankkonto og kan ikke brukes som restkonto for overbetaling$"
        ),
        r"Account \1 is a bank account and cannot be used as an overpayment remainder account.",
    ),
    (
        re.compile(r"^det finnes allerede en bankregel \(«(.+?)»\) med de samme treffkriteriene$"),
        r'A bank rule ("\1") with the same matching criteria already exists.',
    ),
    (
        re.compile(
            r"^regnskapsåret (\d{4}) er avsluttet\. Gjenåpne året under Årsavslutning før "
            r"banklinjen kan avstemmes$"
        ),
        r"Financial year \1 is closed. Reopen the year under Year-end closing before "
        r"reconciling the bank line.",
    ),
    (
        re.compile(
            r"^regnskapsåret (\d{4}) er avsluttet\. Gjenåpne året under Årsavslutning før "
            r"avstemmingen kan fjernes$"
        ),
        r"Financial year \1 is closed. Reopen the year under Year-end closing before "
        r"removing the reconciliation match.",
    ),
)
