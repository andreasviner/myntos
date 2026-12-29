"""Pass-2 audit regression tests for ``be-core-i18n`` (all 26 cross-part handoffs + hardening)."""

from __future__ import annotations

import ast
import logging
import re
import time
from collections import defaultdict
from pathlib import Path

import pytest

from myntos.core import (
    _error_messages_analyse_en as m_analyse,
)
from myntos.core import (
    _error_messages_domain_en as m_domain,
)
from myntos.core import (
    _error_messages_review_en as m_review,
)
from myntos.core import (
    _error_messages_skatt_en as m_skatt,
)
from myntos.core import (
    _error_messages_toll_en as m_toll,
)
from myntos.core import (
    _error_messages_wave16_en as m_w16,
)
from myntos.core import (
    _error_messages_waves_en as m_waves,
)
from myntos.core import (
    error_messages_en as em,
)
from myntos.core import i18n_audit
from myntos.core.findings_en import (
    aarsregnskap as f_aar,
)
from myntos.core.findings_en import (
    accounting_checks as f_acc,
)
from myntos.core.findings_en import (
    arsoppgjor as f_ars,
)
from myntos.core.findings_en import (
    saft_errors as f_se,
)
from myntos.core.findings_en import (
    saft_export as f_sx,
)
from myntos.core.findings_en import (
    saft_import as f_si,
)
from myntos.core.findings_en import (
    skattemelding as f_sk,
)
from myntos.domain.server_errors import recorder

_CORE_DIR = Path(__file__).resolve().parents[1] / "src" / "myntos" / "core"


_HANDOFF_CASES: tuple[tuple[str, str, str], ...] = (
    # 1. be-amelding
    (
        "be-amelding: inflight",
        "En innsending av a-melding for 2026-03 pågår allerede. "
        "Vent et øyeblikk og oppdater status før du prøver igjen.",
        "An A-melding submission for 2026-03 is already in progress. "
        "Wait a moment and refresh status before trying again.",
    ),
    (
        "be-amelding: orgnr changed during submit",
        "Selskapets organisasjonsnummer ble endret under innsendingen av a-melding. Prøv igjen.",
        "The company's organisation number changed during A-melding submission. Try again.",
    ),
    (
        "be-amelding: orgnr changed during a07",
        "Selskapets organisasjonsnummer ble endret under henting av A07. Prøv igjen.",
        "The company's organisation number changed while fetching the A07 report. Try again.",
    ),
    (
        "be-amelding: a03 different orgnr",
        "Tilbakemeldingen (A03) i Altinn tilhører et annet organisasjonsnummer.",
        "The feedback report (A03) in Altinn belongs to a different organisation number.",
    ),
    (
        "be-amelding: xmlwriter opplysningspliktig",
        "ugyldig opplysningspliktig for a-melding: må bestå av nøyaktig 9 siffer",
        "Invalid reporting entity organisation number for A-melding: must be exactly 9 digits.",
    ),
    (
        "be-amelding: xmlwriter virksomhet",
        "ugyldig virksomhet for a-melding: må bestå av nøyaktig 9 siffer",
        "Invalid sub-entity organisation number for A-melding: must be exactly 9 digits.",
    ),
    (
        "be-amelding: xmlwriter fødselsnummer",
        "ugyldig fødselsnummer for a-melding: må bestå av nøyaktig 11 siffer",
        "Invalid national identity number for A-melding: must be exactly 11 digits.",
    ),
    (
        "be-amelding: a07 arbeidsforhold-ID",
        "A07-filen inneholder en arbeidsforhold-ID med ugyldige tegn "
        "(kun bokstavene A-Z, tall og _, . eller - er tillatt).",
        "The A07 file contains an employment ID with invalid characters "
        "(only letters A-Z, digits, and _, . or - are allowed).",
    ),
    (
        "be-amelding: elsewhere amount",
        "beløp på a-melding må være et gyldig tall",
        "A-melding amounts must be valid numbers.",
    ),
    (
        "be-amelding: reconcile month range",
        "ugyldig månedsintervall for avstemming: 5 til 2",
        "Invalid month range for reconciliation: 5 to 2.",
    ),
    # 2. be-avstemming-periodisering-anlegg
    ("be-avstemming: Beløpet er for stort", "Beløpet er for stort", "The amount is too large."),
    (
        "be-avstemming: Fastsatt skatt er for stort",
        "Fastsatt skatt er for stort",
        "Assessed tax is too large.",
    ),
    ("be-avstemming: Renter er for stort", "Renter er for stort", "Interest amount is too large."),
    (
        "be-avstemming: Betalt forskuddsskatt er for stort",
        "Betalt forskuddsskatt er for stort",
        "Paid advance tax is too large.",
    ),
    (
        "be-avstemming: Tidligere avsatt skatt (2500) er for stort",
        "Tidligere avsatt skatt (2500) er for stort",
        "Previously accrued tax (2500) is too large.",
    ),
    (
        "be-avstemming: Fastsatt skatt gyldig beløp",
        "Fastsatt skatt må være et gyldig beløp",
        "Assessed tax must be a valid amount.",
    ),
    (
        "be-avstemming: forskuddsskatt unpostable",
        "forskuddsskatten kan ikke bokføres med oppgitte beløp",
        "Advance tax cannot be posted with the specified amount.",
    ),
    ("be-periodisering: beløpet er for stort", "beløpet er for stort", "The amount is too large."),
    (
        "be-anlegg: kostprisen gyldig beløp",
        "kostprisen må være et gyldig beløp",
        "Cost price must be a valid amount.",
    ),
    (
        "be-anlegg: kostprisen er for stort",
        "kostprisen er for stort",
        "Cost price is too large.",
    ),
    (
        "be-anlegg: tilskuddet er for stort",
        "tilskuddet er for stort",
        "Grant is too large.",
    ),
    (
        "be-anlegg: inngående verdi er for stort",
        "inngående verdi er for stort",
        "Opening value is too large.",
    ),
    (
        "be-anlegg: utrangeringsverdien er for stort",
        "utrangeringsverdien er for stort",
        "Residual value is too large.",
    ),
    (
        "be-anlegg: salgssummen er for stort",
        "salgssummen er for stort",
        "Sale proceeds is too large.",
    ),
    (
        "be-anlegg: nedskrivningsbeløpet er for stort",
        "nedskrivningsbeløpet er for stort",
        "Write-down amount is too large.",
    ),
    (
        "be-anlegg: opening line amount invalid",
        "linje 2: beløpet må være et gyldig beløp",
        "Line 2: the amount must be a valid amount.",
    ),
    (
        "be-anlegg: opening line amount too large",
        "linje 2: beløpet er for stort",
        "Line 2: the amount is too large.",
    ),
    (
        "be-anlegg: delivery date after depreciation",
        "leveringsdatoen kan ikke settes etter allerede bokførte regnskapsmessige "
        "avskrivninger eller nedskrivninger. Reverser hendelsene først",
        "The delivery date cannot be set after already posted accounting depreciation or "
        "write-downs. Reverse those events first.",
    ),
    (
        "be-anlegg: start date after monthly depreciation",
        "startdato for avskrivning kan ikke settes etter allerede bokførte månedlige "
        "avskrivninger. Reverser hendelsene først",
        "The depreciation start date cannot be set after already posted monthly depreciation. "
        "Reverse those events first.",
    ),
    (
        "be-anlegg: disposal before monthly depreciation",
        "avgangsdatoen kan ikke være i en måned før allerede bokførte månedlige "
        "avskrivninger. Reverser avskrivningene først",
        "The disposal date cannot be in a month prior to already posted monthly depreciation. "
        "Reverse the depreciation entries first.",
    ),
    (
        "be-anlegg: disposal before write-down",
        "avgangsdatoen kan ikke være før en bokført nedskrivning. Reverser nedskrivningen først",
        "The disposal date cannot be before a posted write-down. Reverse the write-down first.",
    ),
    # 3. be-bank-matching-import
    (
        "be-bank-matching: camt.054 entry currency",
        "Melding 1, postering 2 er i EUR, men OCR/camt.054 støtter bare norske kroner (NOK)",
        "Notification 1, entry 2 is in EUR, but OCR/camt.054 only supports Norwegian kroner (NOK).",
    ),
    (
        "be-bank-matching: camt.054 tx currency",
        "Melding 1, postering 2, transaksjon 3 er i USD, "
        "men OCR/camt.054 støtter bare norske kroner (NOK)",
        "Notification 1, entry 2, transaction 3 is in USD, "
        "but OCR/camt.054 only supports Norwegian kroner (NOK).",
    ),
    (
        "be-bank-matching: ocr non-NOK",
        "betalingen er i EUR og kan ikke bokføres automatisk fra en NOK OCR-fil",
        "The payment is in EUR and cannot be booked automatically from a NOK OCR file.",
    ),
    (
        "be-bank-matching: pdf saldo",
        "ugyldig saldo i PDF-importen",
        "Invalid balance in the PDF import.",
    ),
    (
        "be-bank-matching: concurrent reconciliation",
        "avstemmingen på banklinjen ble endret samtidig. Prøv igjen",
        "The bank line reconciliation was modified concurrently. Please try again.",
    ),
    (
        "be-bank-matching: mva-beløp too large",
        "mva-beløpet er for stort",
        "The VAT amount is too large.",
    ),
    (
        "be-bank-matching: rule minstebeløp",
        "minstebeløp er for stort",
        "Minimum amount is too large.",
    ),
    (
        "be-bank-matching: rule maksbeløp",
        "maksbeløp er for stort",
        "Maximum amount is too large.",
    ),
    # 4. be-bank-payments-pain
    (
        "be-bank-payments: max decimals",
        "beløpet kan ikke ha mer enn to desimaler (hele øre)",
        "The amount cannot have more than two decimal places (whole øre).",
    ),
    (
        "be-bank-payments: max payment limit",
        "beløpet overstiger maksgrensen for betalingsfiler",
        "The amount exceeds the maximum limit for payment files.",
    ),
    (
        "be-bank-payments: prefixed invoice valid number",
        "leverandørfaktura F-10: beløpet må være et gyldig tall",
        "Supplier invoice F-10: the amount must be a valid number.",
    ),
    (
        "be-bank-payments: prefixed invoice gt zero",
        "leverandørfaktura F-10: beløpet må være større enn null",
        "Supplier invoice F-10: the amount must be greater than zero.",
    ),
    (
        "be-bank-payments: prefixed line decimals",
        "betalingslinje E2E-1: beløpet kan ikke ha mer enn to desimaler (hele øre)",
        "Payment line E2E-1: the amount cannot have more than two decimal places (whole øre).",
    ),
    (
        "be-bank-payments: prefixed creditor max limit",
        "Acme AS: beløpet overstiger maksgrensen for betalingsfiler",
        "Acme AS: the amount exceeds the maximum limit for payment files.",
    ),
    (
        "be-bank-payments: missing MsgId",
        "betalingsreferanse (MsgId) mangler for pain.001-fil",
        "Payment reference (MsgId) is missing for the pain.001 file.",
    ),
    (
        "be-bank-payments: missing company name",
        "selskapsnavn mangler for pain.001-fil",
        "Company name is missing for the pain.001 file.",
    ),
    (
        "be-bank-payments: duplicate EndToEndId",
        "betalingslinjene i en pain.001-fil må ha unike EndToEndId-referanser",
        "Payment lines in a pain.001 file must have unique EndToEndId references.",
    ),
    (
        "be-bank-payments: missing creditor name",
        "mottakers navn mangler på betalingslinje E2E-1",
        "Recipient name is missing on payment line E2E-1.",
    ),
    (
        "be-bank-payments: already paid via PSD2",
        "betalingsbunten er allerede betalt via PSD2 og kan ikke eksporteres som pain.001",
        "The payment batch has already been paid via PSD2 and cannot be exported as pain.001.",
    ),
    (
        "be-bank-payments: pain.002 no match",
        "pain.002-filen inneholder ingen transaksjoner som samsvarer med denne betalingsbunten",
        "The pain.002 file contains no transactions matching this payment batch.",
    ),
    (
        "be-bank-payments: missing invoice",
        "en leverandørfaktura i betalingsbunten finnes ikke lenger og kan ikke eksporteres",
        "A supplier invoice in the payment batch no longer exists and cannot be exported.",
    ),
    (
        "be-bank-payments: invoice paid/reversed export",
        "leverandørfaktura F-10 er allerede betalt eller reversert og kan ikke "
        "eksporteres for remittering",
        "Supplier invoice F-10 is already paid or reversed and cannot be exported for payment.",
    ),
    (
        "be-bank-payments: exceeds outstanding export",
        "betalingsbeløpet for leverandørfaktura F-10 (500.00 kr) overstiger "
        "gjenværende utestående (300.00 kr) og kan ikke eksporteres",
        "The payment amount for supplier invoice F-10 (500.00 NOK) exceeds the remaining "
        "unpaid balance (300.00 NOK) and cannot be exported.",
    ),
    # 5. be-byraa-konsern-budsjett-klima
    (
        "be-byraa: portal blocked",
        "klientoversikten må åpnes i Myntos, ikke fra ansatt- eller timelisteportalen.",
        "The client overview must be opened in Myntos, not from the employee or timesheet portal.",
    ),
    (
        "be-byraa: månedspris valid number",
        "månedspris må være et gyldig tall",
        "Monthly fee must be a valid number.",
    ),
    (
        "be-byraa: timepris max amount",
        "timepris overstiger tillatt maksimumsbeløp",
        "Hourly rate exceeds the maximum allowed amount.",
    ),
    (
        "be-konsern: circular ownership",
        "Kan ikke legge til selskapet fordi det skaper en sirkulær eierstruktur "
        "(mor/datter-løkke) i konsernet",
        "Cannot add the company because it creates a circular ownership structure "
        "(parent/subsidiary loop) in the group.",
    ),
    (
        "be-konsern: mor 100%",
        "Eierandel for morselskap må være 100,00 %",
        "Ownership percentage for a parent company must be 100.00%.",
    ),
    (
        "be-konsern: duplicate mor",
        "Konsernet har allerede et morselskap",
        "The group already has a parent company.",
    ),
    (
        "be-konsern: parent as datter",
        "Morselskapet kan ikke legges til som datterselskap i eget konsern",
        "The parent company cannot be added as a subsidiary in its own group.",
    ),
    (
        "be-konsern: year range",
        "Regnskapsår må være mellom 2000 og 2100",
        "Financial year must be between 2000 and 2100.",
    ),
    (
        "be-konsern: elimination bounds",
        "Debet og kredit må være endelige beløp innenfor tillatt område",
        "Debit and credit must be finite amounts within the allowed range.",
    ),
    (
        "be-konsern: skattefunn max rows",
        "SkatteFUNN-skjemaet støtter høyst 500 ansattlinjer",
        "The SkatteFUNN schedule supports at most 500 employee lines.",
    ),
    (
        "be-konsern: deltaker max rows",
        "Deltakerfastsetting støtter høyst 500 deltakere",
        "Partner tax assessment supports at most 500 partners.",
    ),
    (
        "be-konsern: headcount range",
        "Antall ansatte må være mellom 1 og 100000",
        "Number of employees must be between 1 and 100000.",
    ),
    (
        "be-konsern: finite schedule field",
        "Timer (Ola Nordmann) må være et endelig tall innenfor tillatt område",
        "Hours (Ola Nordmann) must be a finite number within the allowed range.",
    ),
    (
        "be-budsjett: scenario control chars",
        "scenarionavn kan ikke inneholde linjeskift eller kontrolltegn",
        "Scenario name cannot contain line breaks or control characters.",
    ),
    (
        "be-budsjett: finite amount",
        "beløp for konto 3000 måned 1 må være et gyldig tall innenfor tillatt område",
        "Amount for account 3000 month 1 must be a valid number within the allowed range.",
    ),
    (
        "be-klima: category length",
        "Kategori kan være høyst 80 tegn",
        "Category can be at most 80 characters.",
    ),
    (
        "be-klima: description length",
        "Beskrivelse kan være høyst 255 tegn",
        "Description can be at most 255 characters.",
    ),
    (
        "be-klima: activity amount bounds",
        "Aktivitetsmengde må være et endelig tall innenfor tillatt område",
        "Activity quantity must be a finite number within the allowed range.",
    ),
    (
        "be-klima: co2e bounds",
        "CO2e-utslipp (kg) må være et endelig tall innenfor tillatt område",
        "CO2e emissions (kg) must be a finite number within the allowed range.",
    ),
    (
        "be-klima: computed co2e max",
        "Beregnet CO2e-utslipp overstiger tillatt maksimumsverdi",
        "Calculated CO2e emissions exceed the maximum allowed value.",
    ),
    # 6. be-faktura-core
    ("be-faktura-core: fx rate", "valutakursen er for høy", "The exchange rate is too high."),
    (
        "be-faktura-core: discount",
        "fakturarabatten i kroner er for høy",
        "The invoice discount amount in NOK is too high.",
    ),
    ("be-faktura-core: qty", "antallet er for høyt", "The quantity is too high."),
    ("be-faktura-core: price", "prisen er for høy", "The unit price is too high."),
    ("be-faktura-core: line amount", "linjebeløpet er for høyt", "The line amount is too high."),
    (
        "be-faktura-core: credit note zero NOK",
        "kreditnotaen gir et omregnet beløp på 0,00 kr i NOK",
        "The credit note converts to NOK 0.00.",
    ),
    ("be-faktura-core: amount", "beløpet er for høyt", "The amount is too high."),
    (
        "be-faktura-core: 4-digit invoice year",
        "fakturadatoen må ha et firesifret årstall",
        "The invoice date must have a four-digit year.",
    ),
    # 7. be-auth-sessions
    (
        "be-auth-sessions: passkey sign counter",
        "ugyldig signaturteller i authenticatorData",
        "Invalid sign counter in authenticatorData.",
    ),
    # 8. be-ledger-core
    (
        "be-ledger-core: line valid number",
        "Linje 2 (konto 1920): beløpet må være et gyldig tall.",
        "Line 2 (account 1920): the amount must be a valid number.",
    ),
    (
        "be-ledger-core: line amount too large",
        "Linje 2 (konto 1920): beløpet er for stort.",
        "Line 2 (account 1920): the amount is too large.",
    ),
    (
        "be-ledger-core: line without account too large",
        "Linje 2: beløpet er for stort.",
        "Line 2: the amount is too large.",
    ),
    # 9. be-faktura-portal-recurring
    (
        "be-faktura-portal: amount not valid number",
        "beløpet er ikke et gyldig tall",
        "The amount is not a valid number.",
    ),
    (
        "be-faktura-portal: reminder fee high",
        "purregebyr er for høyt",
        "The reminder fee is too high.",
    ),
    (
        "be-faktura-portal: missing reminder PDF",
        "purrings-PDF ble ikke funnet i lagringen",
        "The reminder PDF was not found in storage.",
    ),
    (
        "be-faktura-recurring: next_issue_date range",
        "neste fakturadato 1999-01-01 er utenfor gyldig område",
        "Next invoice date 1999-01-01 is outside the valid range.",
    ),
    (
        "be-faktura-recurring: end_date range",
        "sluttdato 2200-01-01 er utenfor gyldig område",
        "End date 2200-01-01 is outside the valid range.",
    ),
    (
        "be-faktura-validation: invoice_date range",
        "fakturadatoen 1999-01-01 er utenfor gyldig område",
        "Invoice date 1999-01-01 is outside the valid range.",
    ),
    # 10. be-open-banking-ztl
    (
        "be-open-banking-ztl: tax paid in ledger",
        "Forskuddstrekk for denne lønnskjøringen er allerede betalt i regnskapet "
        "og kan ikke godkjennes i BankID.",
        "Tax withholding for this payroll run is already paid in the ledger "
        "and cannot be approved in BankID.",
    ),
    (
        "be-open-banking-ztl: salary paid in ledger",
        "Lønnsutbetalingen for denne lønnskjøringen er allerede betalt i regnskapet "
        "og kan ikke godkjennes i BankID.",
        "Salary payout for this payroll run is already paid in the ledger "
        "and cannot be approved in BankID.",
    ),
    (
        "be-open-banking-ztl: payout exceeds remaining",
        "Utbetalingsbeløpet (5000.00 kr) overstiger gjenstående ubetalt beløp "
        "(2000.00 kr) på lønnskjøringen og kan ikke godkjennes i BankID.",
        "The payout amount (5000.00 NOK) exceeds the remaining unpaid amount "
        "(2000.00 NOK) on this payroll run and cannot be approved in BankID.",
    ),
    (
        "be-open-banking-ztl: missing original consent",
        "Banksamtykket for den opprinnelige betalingen mangler.",
        "The bank consent for the original payment is missing.",
    ),
    (
        "be-open-banking-ztl: already cancelling",
        "Betalingen er allerede under kansellering og kan ikke kanselleres på nytt.",
        "This payment is already being cancelled and cannot be cancelled again.",
    ),
    # 11. be-mva
    (
        "be-mva: tilbakegaaende no lines",
        "bilag 2026-0001 har ingen kostnads- eller eiendelslinjer som kan inngå i "
        "tilbakegående avgiftsoppgjør",
        "Voucher 2026-0001 has no expense or asset lines eligible for retroactive "
        "input VAT deduction.",
    ),
    (
        "be-mva: tilbakegaaende vat >= orig",
        "mva-beløpet må være lavere enn opprinnelig kjøpsbeløp",
        "The VAT amount must be lower than the original purchase amount.",
    ),
    (
        "be-mva: altinn xml max lines",
        "Mva-meldingen inneholder for mange linjer (maks 500).",
        "The VAT return contains too many lines (max 500).",
    ),
    (
        "be-mva: etterfakturert without suffix",
        "faktura 1001 er allerede etterfakturert",
        "Invoice 1001 has already been supplementally VAT-invoiced.",
    ),
    (
        "be-mva: etterfakturert with suffix",
        "faktura 1001 er allerede etterfakturert (faktura 1002)",
        "Invoice 1001 has already been supplementally VAT-invoiced (invoice 1002).",
    ),
    # 12. be-tilbud-produkter-crm
    (
        "be-tilbud-lager: date range",
        "datoen 1999-01-01 er utenfor gyldig område",
        "Date 1999-01-01 is outside the valid range.",
    ),
    (
        "be-tilbud-lager: reserved batch prefix",
        "batchnummer kan ikke starte med reservert prefiks VARETELLING- eller REV-VARETELLING-",
        "Batch number cannot start with reserved prefix VARETELLING- or REV-VARETELLING-.",
    ),
    (
        "be-tilbud-lager: sub-ore",
        "beløpet har brøkdeler av et øre",
        "The amount has fractions of an øre.",
    ),
    # 13. be-gdpr-closure-erasure
    (
        "be-gdpr-closure: newer books exist",
        "det er satt opp et nytt regnskap for 912345678 etter at dette ble slettet. "
        "Slett det nye først hvis du vil åpne dette igjen",
        "A newer set of books has been created for 912345678 after this one was deleted. "
        "Delete the newer set of books first if you want to reopen this one.",
    ),
    # 14. be-mottak
    (
        "be-mottak: autopost rule max amount",
        "maksbeløp på regelen må være større enn 0 og høyst 10 000 000 kr",
        "Maximum rule amount must be greater than 0 and at most NOK 10,000,000.",
    ),
    (
        "be-mottak: spam move to Mottatt",
        "e-posten ligger i søppelpost. Flytt den til Mottatt før du bokfører den",
        "This email is in Spam. Move it to Received before booking it.",
    ),
    (
        "be-mottak: legacy spam move to Innboks preserved",
        "e-posten ligger i søppelpost. Flytt den til Innboks før du bokfører den",
        "This email is in Spam. Move it to Inbox before booking it.",
    ),
    # 15. be-skattemelding
    (
        "be-skattemelding: unreadable stored xml",
        "det lagrede skattemeldingsdokumentet er ikke lesbart",
        "The stored tax return document is not readable.",
    ),
    (
        "be-skattemelding: zip max entries",
        "ZIP-arkivet inneholder mer enn 10000 oppføringer.",
        "The ZIP archive contains more than 10000 entries.",
    ),
    # 16. be-leverandor-attestering
    (
        "be-leverandor: too many fx rates",
        "for mange valutakurser (maks 50)",
        "Too many exchange rates (max 50).",
    ),
    (
        "be-leverandor: reversal year out of range",
        "reverseringsdato er utenfor gyldig år",
        "Reversal date is outside the valid year range.",
    ),
    (
        "be-attestering: priority max",
        "prioritet kan være høyst 10000",
        "Priority can be at most 10000.",
    ),
    (
        "be-attestering: minstebeløp valid number",
        "minstebeløp må være et gyldig tall",
        "Minimum amount must be a valid number.",
    ),
    (
        "be-attestering: invoice gone",
        "leverandørfakturaen finnes ikke lenger",
        "The supplier invoice no longer exists.",
    ),
    (
        "be-attestering: invoice amount changed",
        "beløpet på leverandørfakturaen har endret seg etter innsending til attestering. "
        "Trekk tilbake og send inn fakturaen på nytt",
        "The amount on the supplier invoice has changed since it was submitted for approval. "
        "Withdraw and resubmit the invoice.",
    ),
    (
        "be-avtaler: notice period max",
        "Oppsigelsesfrist kan være høyst 3650 dager",
        "Notice period can be at most 3650 days.",
    ),
    (
        "be-avtaler: computed rent high",
        "Beregnet ny husleie er for høy",
        "Calculated new rent is too high.",
    ),
    (
        "be-avtaler: Husleie er for høyt",
        "Husleie er for høyt",
        "Rent is too high.",
    ),
    (
        "be-avtaler: KPI-basisindeks er for høy",
        "KPI-basisindeks er for høy",
        "CPI base index is too high.",
    ),
    (
        "be-firmakort: CSV columns max",
        "CSV-filen har for mange kolonner (maks 200)",
        "The CSV file has too many columns (max 200).",
    ),
    (
        "be-firmakort: converted NOK line too large",
        "Omregnet NOK-beløp på linje 3 er for stort.",
        "Converted NOK amount on line 3 is too large.",
    ),
    (
        "be-firmakort: nok_amount NOK mismatch",
        "nok_amount må være lik transaksjonsbeløpet for korttransaksjoner i NOK",
        "nok_amount must equal the transaction amount for card transactions in NOK.",
    ),
    (
        "be-firmakort: fx rate NOK must be 1",
        "valutakurs må være 1 for korttransaksjoner i NOK",
        "Exchange rate must be 1 for card transactions in NOK.",
    ),
    # 17. be-core-infra
    (
        "be-core-infra: email attachments max MB",
        "samlet størrelse på e-postvedlegg kan ikke overstige 20 MB",
        "Total email attachment size cannot exceed 20 MB.",
    ),
    # 18. be-koblinger
    (
        "be-koblinger: event bounds",
        "hendelsen har beløp eller antall utenfor tillatt område",
        "The event has an amount or quantity outside the allowed range.",
    ),
    (
        "be-koblinger: concurrent config change",
        "tilkoblingen ble endret under synkronisering. Prøv igjen",
        "The connection was modified during synchronisation. Please try again.",
    ),
    (
        "be-koblinger: invalid sync date",
        "ugyldig synkroniseringsdato (må være mellom 1971-01-01 og 9998-12-31)",
        "Invalid sync date (must be between 1971-01-01 and 9998-12-31).",
    ),
    (
        "be-koblinger: url path params Shopify",
        "Shopify-domene: nettadressen kan ikke inneholde sti-parametere, "
        "omvendt skråstrek eller «..»",
        "Shopify domain: the URL cannot contain path parameters, backslashes, or '..'.",
    ),
    (
        "be-koblinger: url path params Store",
        "Nettbutikkens adresse: nettadressen kan ikke inneholde sti-parametere, "
        "omvendt skråstrek eller «..»",
        "Store URL: the URL cannot contain path parameters, backslashes, or '..'.",
    ),
    (
        "be-koblinger: vipps invalid ledger id",
        "Vipps returnerte en ugyldig oppgjørskonto-ID",
        "Vipps returned an invalid settlement ledger ID.",
    ),
    (
        "be-koblinger: zettle invalid amount",
        "Zettle returnerte ugyldig beløp",
        "Zettle returned an invalid amount.",
    ),
    # 19. be-fravaer-nav-hr
    (
        "be-fravaer: draft changed during a-inntekt",
        "utkastet ble endret mens A-inntekt ble hentet fra NAV; prøv på nytt",
        "The draft was modified while fetching A-inntekt from NAV; please try again.",
    ),
    (
        "be-fravaer: draft changed during status",
        "utkastet ble endret eller sendt på nytt mens status ble hentet fra NAV",
        "The draft was modified or resubmitted while fetching status from NAV.",
    ),
    (
        "be-fravaer: NAV IM 9-digit orgnr",
        "NAV Inntektsmelding krever et 9-sifret organisasjonsnummer.",
        "NAV income report requires a 9-digit organisation number.",
    ),
    (
        "be-fravaer: max 1096 days",
        "en enkelt fraværsregistrering kan ikke overstige 1096 dager",
        "A single absence record cannot exceed 1096 days.",
    ),
    (
        "be-fravaer: employer period both dates",
        "oppgi både startdato og sluttdato for arbeidsgiverperioden",
        "Provide both start date and end date for the employer-paid period.",
    ),
    (
        "be-fravaer: overridden monthly income",
        "overstyrt månedsinntekt må være et gyldig ikke-negativt beløp",
        "Overridden monthly income must be a valid non-negative amount.",
    ),
    (
        "be-fravaer: monthly reimbursement",
        "refusjonsbeløp per måned må være et gyldig ikke-negativt beløp",
        "Monthly reimbursement amount must be a valid non-negative amount.",
    ),
    (
        "be-fravaer: naturalytelser",
        "bortfalte naturalytelser må være et gyldig ikke-negativt beløp",
        "Discontinued benefits in kind must be a valid non-negative amount.",
    ),
    (
        "be-fravaer: feriepengerefusjon",
        "feriepengerefusjon må være et gyldig ikke-negativt beløp",
        "Holiday pay reimbursement must be a valid non-negative amount.",
    ),
    (
        "be-hr: månedslønn",
        "månedslønn må være et gyldig ikke-negativt beløp",
        "Monthly salary must be a valid non-negative amount.",
    ),
    (
        "be-hr: timesats",
        "timesats må være et gyldig ikke-negativt beløp",
        "Hourly rate must be a valid non-negative amount.",
    ),
    (
        "be-hr: verdi i NOK",
        "verdi i NOK må være et gyldig ikke-negativt beløp",
        "Value in NOK must be a valid non-negative amount.",
    ),
    (
        "be-fravaer: refusjonsbeløpet NOK",
        "refusjonsbeløpet må være et gyldig beløp i kroner",
        "The reimbursement amount must be a valid amount in NOK.",
    ),
    (
        "be-hr: temporary contract end date",
        "midlertidig ansettelse krever en sluttdato (arbeidsmiljøloven § 14-6)",
        "Temporary employment requires an end date (Working Environment Act § 14-6).",
    ),
    (
        "be-hr: expiring_within_days",
        "expiring_within_days må være mellom 0 og 36500",
        "expiring_within_days must be between 0 and 36500.",
    ),
    (
        "be-fravaer: date range 1900-2150",
        "startdato for arbeidsgiverperioden må ligge mellom år 1900 og 2150",
        "Employer-paid period start date must be between 1900 and 2150.",
    ),
    # 20. be-ledger-cashflow
    (
        "be-ledger-cashflow: blank description",
        "beskrivelsen kan ikke være tom",
        "The description cannot be empty.",
    ),
    (
        "be-ledger-cashflow: more than N rows",
        "Filen har flere enn 5000 rader, som er over grensen på 5000 rader per opplasting. "
        "Del filen opp og last inn i flere omganger.",
        "The file has more than 5000 rows, exceeding the limit of 5000 rows per upload. "
        "Split the file and upload in smaller batches.",
    ),
    # 21. be-ledger-chart-dims
    (
        "be-ledger-dims: approval rules on dimension",
        "2 attesteringsregler er knyttet til verdier i «Avdeling», så den kan ikke slettes. "
        "Endre eller slett attesteringsreglene eller deaktiver dimensjonen i stedet",
        "2 approval rule(s) are linked to values in 'Avdeling', so it cannot be deleted. "
        "Edit or delete the approval rules or deactivate the dimension instead.",
    ),
    (
        "be-ledger-dims: approval rules on value",
        "2 attesteringsregler er knyttet til AVD1 Salg, så den kan ikke slettes. "
        "Endre eller slett attesteringsreglene eller deaktiver verdien i stedet",
        "2 approval rule(s) are linked to AVD1 Salg, so it cannot be deleted. "
        "Edit or delete the approval rules or deactivate the value instead.",
    ),
    (
        "be-ledger-kontoplan: second VAT return",
        "konto 3000 kan ikke slettes fordi den er valgt for selskapets andre mva-melding. "
        "Deaktiver den i stedet, så forsvinner den fra nye føringer",
        "Account 3000 cannot be deleted because it is selected for the company's second VAT "
        "return. Deactivate it instead so it no longer appears for new entries.",
    ),
    (
        "be-ledger-kontoplan: linked bank account",
        "konto 1920 kan ikke slettes fordi den er koblet til en registrert bankkonto. "
        "Deaktiver den i stedet, så forsvinner den fra nye føringer",
        "Account 1920 cannot be deleted because it is linked to a registered bank account. "
        "Deactivate it instead so it no longer appears for new entries.",
    ),
    (
        "be-ledger-kontoplan: posted vouchers",
        "konto 4000 kan ikke slettes fordi det er ført på den. "
        "Deaktiver den i stedet, så forsvinner den fra nye føringer",
        "Account 4000 cannot be deleted because vouchers have been posted to it. "
        "Deactivate it instead so it no longer appears for new entries.",
    ),
    (
        "be-ledger-parties: no free number",
        "kunne ikke generere et ledig nummer",
        "Could not generate an available number.",
    ),
    # 22. be-verdipapirer-laan
    (
        "be-verdipapirer: missing sale proceeds",
        "Mangler gyldig salgssum i NOK.",
        "Missing a valid sale proceeds amount in NOK.",
    ),
    # 23. be-skatt-ekstra
    (
        "be-skatt-ekstra: bilag zip max entries",
        "ZIP-arkivet inneholder for mange filer (maks 5000 oppføringer)",
        "The ZIP archive contains too many files (max 5000 entries).",
    ),
    (
        "be-skatt-ekstra: avvikling vedtak",
        "ugyldig dato for oppløsningsvedtak: 1850-01-01",
        "Invalid dissolution resolution date: 1850-01-01.",
    ),
    (
        "be-skatt-ekstra: avvikling melding",
        "ugyldig dato for oppløsningsmelding: 1850-01-01",
        "Invalid notice of dissolution date: 1850-01-01.",
    ),
    (
        "be-skatt-ekstra: avvikling slettemelding",
        "ugyldig dato for slettemelding: 1850-01-01",
        "Invalid strike-off notice date: 1850-01-01.",
    ),
    (
        "be-skatt-ekstra: sales_invoices row amount",
        "rad 4: beløpet er for stort",
        "Row 4: the amount is too large.",
    ),
    (
        "be-skatt-ekstra: invalid year",
        "ugyldig regnskapsår: 1899",
        "Invalid financial year: 1899.",
    ),
    (
        "be-skatt-ekstra: deactivated account",
        "konto 4000 er deaktivert i kontoplanen",
        "Account 4000 is deactivated in the chart of accounts.",
    ),
    # 24. be-saft-export-read
    (
        "be-saft-export-read: duplicate source account",
        "kildekonto 1920 er oppgitt flere ganger i kontokoblingen",
        "Source account 1920 is specified multiple times in the account mapping.",
    ),
    # 25. be-timer-ansattportal
    (
        "be-timer: starttidspunkt year range",
        "starttidspunkt må ligge mellom år 1900 og 2150",
        "Start time must be between 1900 and 2150.",
    ),
    (
        "be-timer: påslag out of range",
        "påslag (%) er utenfor gyldig område",
        "Markup (%) is outside the valid range.",
    ),
    (
        "be-timer: timepris out of range",
        "timepris er utenfor gyldig område",
        "Hourly rate is outside the valid range.",
    ),
    (
        "be-timer: generic field out of range",
        "custom_field er utenfor gyldig område",
        "custom_field is outside the valid range.",
    ),
    # 26. be-reise
    (
        "be-reise: kilometer range",
        "kilometer er utenfor gyldig område",
        "Kilometres is outside the valid range.",
    ),
    (
        "be-reise: foreign amount too large",
        "beløp i utenlandsk valuta er for stort",
        "Foreign currency amount is too large.",
    ),
    (
        "be-reise: gross amount too large",
        "bruttobeløp for utlegg er for stort",
        "Gross expense amount is too large.",
    ),
    (
        "be-reise: bompenger too large",
        "bompenger er for stort",
        "Toll charges amount is too large.",
    ),
    (
        "be-reise: valutakurs too large",
        "valutakurs er for stort",
        "Exchange rate is too large.",
    ),
    (
        "be-reise: odometer start too large",
        "kilometerstand ved start er for stort",
        "Starting odometer reading is too large.",
    ),
    (
        "be-reise: odometer end too large",
        "kilometerstand ved slutt er for stort",
        "Ending odometer reading is too large.",
    ),
    (
        "be-reise: converted NOK too large",
        "omregnet beløp i NOK er for stort",
        "Converted amount in NOK is too large.",
    ),
    (
        "be-reise: computed fx high",
        "beregnet valutakurs er for høy",
        "Calculated exchange rate is too high.",
    ),
    (
        "be-reise: total claim too large",
        "samlet beløp på kravet er for stort",
        "Total claim amount is too large.",
    ),
    (
        "be-reise: bompenger decimal",
        "bompenger må være et gyldig desimaltall",
        "Toll charges must be a valid decimal number.",
    ),
    (
        "be-reise: bompenger negative",
        "bompenger kan ikke være negativt",
        "Toll charges cannot be negative.",
    ),
    (
        "be-reise: awaiting approval direct approve",
        "kravet ligger til attestering og kan ikke godkjennes direkte før forespørselen "
        "er behandlet eller trukket tilbake",
        "This claim is awaiting approval and cannot be approved directly until the approval "
        "request is processed or withdrawn.",
    ),
    (
        "be-reise: awaiting approval post",
        "kravet ligger til attestering og kan ikke bokføres før forespørselen er godkjent "
        "eller trukket tilbake",
        "This claim is awaiting approval and cannot be posted until the approval request "
        "is approved or withdrawn.",
    ),
    (
        "be-reise: awaiting approval payout",
        "kravet ligger til attestering og kan ikke utbetales før forespørselen er godkjent "
        "eller trukket tilbake",
        "This claim is awaiting approval and cannot be paid out until the approval request "
        "is approved or withdrawn.",
    ),
    (
        "be-reise: autopass max columns",
        "AutoPASS CSV-filen har for mange kolonner (maks 200)",
        "The AutoPASS CSV file has too many columns (max 200).",
    ),
)


@pytest.mark.parametrize(("label", "nb", "expected"), _HANDOFF_CASES)
def test_all_pass2_handoff_translations_render_cleanly(label: str, nb: str, expected: str) -> None:
    """Every handoff Norwegian string translates cleanly to English with zero audit errors."""
    root_myntos = logging.getLogger("myntos")
    had_handler = recorder.RECORDER in root_myntos.handlers
    if not had_handler:
        root_myntos.addHandler(recorder.RECORDER)
    recorder.RECORDER.take()
    try:
        out = em.translate_error_detail("", nb, language="en")
        assert out == expected, f"[{label}] mismatch: {out!r} != {expected!r}"
        assert not i18n_audit.looks_like_untranslated_norwegian(out), f"[{label}] leak: {out!r}"
        assert recorder.RECORDER.take() == [], f"[{label}] emitted unexpected i18n_audit ERROR"
        # Norwegian mode always preserves the original string verbatim.
        assert em.translate_error_detail("", nb, language="nb") == nb
    finally:
        recorder.RECORDER.take()
        if not had_handler:
            root_myntos.removeHandler(recorder.RECORDER)


def test_reopen_blocked_fallback_reflects_current_closure_rules() -> None:
    fallback = em.translate_error_detail("reopen_blocked", "ukjent blokkering", language="en")
    assert "confirmed set of books" not in fallback.lower()
    assert "retention period" in fallback.lower()
    assert "same account" in fallback.lower()


def test_i18n_audit_detects_new_norwegian_clauses_with_zero_false_positives() -> None:
    for leak in (
        "Kostprisen er for stort",
        "Valutakursen er for høy",
        "Antallet er for høyt",
        "Startdato må ligge mellom år 1900 og 2150",
        "Kilometer er utenfor gyldig område",
    ):
        assert i18n_audit.looks_like_untranslated_norwegian(leak), f"Missed leak: {leak!r}"

    for val in em._EXACT_EN.values():
        assert not i18n_audit.looks_like_untranslated_norwegian(val), f"False positive: {val!r}"
    for val in em._BY_CODE_EN.values():
        assert not i18n_audit.looks_like_untranslated_norwegian(val), f"False positive: {val!r}"


def test_pass2_redos_hardening_and_zero_shadowed_keys() -> None:
    adversarial = [
        "kreditnotaen krediterer 1 "
        + "a i mva under mva-kode b, som overstiger gjenstående fakturert mva (1 c) på faktura "
        * 120
        + "FAIL\n",
        "kreditnotaen krediterer 1 "
        + "a eks. mva under mva-kode b, som overstiger gjenstående fakturert grunnlag (1 c) "
        "på faktura " * 120 + "FAIL\n",
        "Fakturanummer " + "1 har ulike organisasjonsnumre på ulike rader (a / b) " * 120 + "FAIL!",
        "Inngående saldo for jordbrukskonto ("
        + "1 kr) og tømmerkonto (2 kr) kunne ikke lagres automatisk på skattekortet: " * 120
        + "FAIL\n",
        "Fant ikke kontonummer " + "1 i b (fant: " * 150 + "FAIL!",
        "a-konto " * 250 + "ble hoppet over FAIL!",
        "Melding 1, postering 2 " + "er i EUR, " * 150 + "FAIL!",
        "betalingsbeløpet for leverandørfaktura " + "F-1 (100.00 kr) " * 150 + "FAIL!",
        "2 attesteringsregler er knyttet til " + "A, så den kan ikke slettes " * 150 + "FAIL!",
        "faktura " + "1 er allerede etterfakturert " * 150 + "FAIL!",
    ]
    t0 = time.monotonic()
    for sample in adversarial:
        em._translate_known_en(sample)
    elapsed = time.monotonic() - t0
    assert elapsed < 0.35, f"ReDoS regression: took {elapsed:.3f}s"

    # Zero duplicate/shadowed exact keys inside any file OR across modules (folded).
    inline_exact: dict[str, str] = {}
    tree_em = ast.parse((_CORE_DIR / "error_messages_en.py").read_text(encoding="utf-8"))
    for stmt in tree_em.body:
        if (
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and stmt.target.id == "_EXACT_EN"
            and isinstance(stmt.value, ast.Dict)
        ):
            seen_inline: set[str] = set()
            for k, v in zip(stmt.value.keys, stmt.value.values, strict=True):
                if (
                    isinstance(k, ast.Constant)
                    and isinstance(k.value, str)
                    and isinstance(v, ast.Constant)
                    and isinstance(v.value, str)
                ):
                    folded = k.value.strip().rstrip(".").casefold()
                    assert folded not in seen_inline, f"Duplicate inline _EXACT_EN key: {k.value!r}"
                    seen_inline.add(folded)
                    inline_exact[k.value] = v.value

    sources = [
        ("inline", inline_exact),
        ("aarsregnskap", f_aar.EXACT_EN),
        ("arsoppgjor", f_ars.EXACT_EN),
        ("skattemelding", f_sk.EXACT_EN),
        ("accounting_checks", f_acc.EXACT_EN),
        ("saft_export", f_sx.EXACT_EN),
        ("saft_import", f_si.EXACT_EN),
        ("saft_errors", f_se.EXACT_EN),
        ("analyse", m_analyse.ANALYSE_EXACT_EN),
        ("domain", m_domain.DOMAIN_EXTRA_EXACT_EN),
        ("review", m_review.REVIEW_EXTRA_EXACT_EN),
        ("skatt", m_skatt.SKATT_EXACT_EN),
        ("toll", m_toll.TOLL_EXACT_EN),
        ("wave16", m_w16.WAVE16_EXTRA_EXACT_EN),
        (
            "waves_own",
            {
                k: v
                for k, v in m_waves.WAVES_EXTRA_EXACT_EN.items()
                if k not in m_w16.WAVE16_EXTRA_EXACT_EN
            },
        ),
    ]
    by_folded: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for src_name, mapping in sources:
        for key in mapping:
            by_folded[key.strip().rstrip(".").casefold()].append((src_name, key))

    duplicates = {fk: hits for fk, hits in by_folded.items() if len(hits) > 1}
    assert duplicates == {}, f"Shadowed/duplicate exact keys: {duplicates}"

    # Every compiled pattern in _PATTERNS_EN must be anchored and have valid backreferences.
    for idx, (pat, repl) in enumerate(em._PATTERNS_EN):
        assert pat.pattern.startswith("^") and pat.pattern.endswith("$"), (
            f"Unanchored pattern [{idx}]: {pat.pattern!r}"
        )
        dummy = re.compile("()" * pat.groups).fullmatch("")
        assert dummy is not None
        dummy.expand(repl)
