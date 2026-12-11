"""English error-detail localization for API responses.

Domain exceptions in Myntos carry Norwegian Bokmål ``detail`` strings while
exposing a stable machine-readable ``code`` derived from the exception class
(see :mod:`myntos.api.errors`). When a client requests ``en`` (via
``Accept-Language: en``, ``X-Myntos-Language: en``, or ``User.preferred_language``),
this module renders clear, idiomatic English ``detail`` prose while keeping the
``code`` byte-identical.

When the active language is ``"nb"`` (the default), callers get the original
Norwegian string untouched with zero overhead.
"""

from __future__ import annotations

import re

from myntos.core.i18n import Language

# Exact-string translations for the most common domain & HTTP messages.
_EXACT_EN: dict[str, str] = {
    "ikke innlogget": "Not signed in.",
    "forespørselen kom fra et ukjent opphav": "The request came from an untrusted origin.",
    "ukjent innloggingsmetode": "Unknown sign-in method.",
    "denne installasjonen sender ikke e-post": "This deployment does not send email.",
    "finner ikke selskapet": "Company not found.",
    "finner ikke økten": "Session not found.",
    "kontoen logger allerede inn med BankID": "This account already signs in with BankID.",
    "Noe gikk galt hos oss.": "Something went wrong on our end.",
    "Det er ikke driftsnøkkelen.": "Invalid operator key.",
    "fant ikke driftsmeldingen": "Status incident not found.",
    "tittel på driftsmelding må være mellom 1 og 200 tegn": (
        "Incident title must be between 1 and 200 characters."
    ),
    "tekst på driftsmelding må være mellom 1 og 4000 tegn": (
        "Incident body must be between 1 and 4000 characters."
    ),
    "feil e-postadresse eller passord": "Incorrect email address or password.",
    "kontoen er deaktivert": "This account is disabled.",
    "for mange mislykkede forsøk": "Too many failed attempts. Please try again later.",
    "denne handlingen kan ikke vente på godkjenning": "This action cannot be held for approval.",
    "dette kan ikke gjøres med en API-nøkkel": "This action cannot be performed with an API key.",
    "dette kan ikke gjøres med en API-nøkkel, uansett hvilken tilgang den har. "
    "Personen må gjøre det selv, innlogget i Myntos.": (
        "This cannot be done with an API key, regardless of its scopes. "
        "The user must perform this action while signed in to Myntos."
    ),
    "dette kan bare gjøres innlogget i Myntos, ikke med en nøkkel.": (
        "This can only be done while signed in to Myntos, not with an API key."
    ),
    "for mange forespørsler med denne nøkkelen det siste minuttet. Vent litt og prøv igjen.": (
        "Too many requests with this key in the last minute. Wait a moment and try again."
    ),
    "dette kan ikke gjøres med en integrasjonsnøkkel. Den kan bare lage, utstede og "
    "sende fakturaer, og lese hva som skjedde med dem.": (
        "This cannot be done with an integration key. It can only create, issue, and send "
        "invoices, and read their status."
    ),
    "godkjenningen gjelder ikke denne forespørselen": (
        "This approval does not apply to this request."
    ),
    "godkjenningen gjelder ikke dette endepunktet": (
        "This approval does not apply to this endpoint."
    ),
    "godkjenningen gjelder ikke denne tilgangen": "This approval does not apply to this scope.",
    "godkjenningen gjelder ikke dette selskapet": "This approval does not apply to this company.",
    "innloggingen med BankID kunne ikke starte. Det er en feil hos oss, ikke hos deg.": (
        "Could not start BankID sign-in. This is an error on our end, not yours."
    ),
    "lenken til registreringen er utløpt eller allerede brukt. Start på nytt med BankID.": (
        "This registration link has expired or has already been used. Start again with BankID."
    ),
    "kontonummeret må være fire siffer, som i NS 4102": (
        "The account number must be four digits, as in NS 4102."
    ),
    "kontoen må ha et navn": "The account must have a name.",
    "kontoklasse 1 til 8 kan brukes; klasse 9 er til intern bruk og hører ikke "
    "hjemme i hovedboken": (
        "Account classes 1 to 8 may be used; class 9 is for internal use and does not "
        "belong in the general ledger."
    ),
    "linjebeskrivelsen kan ikke være tom": "Line description cannot be empty.",
    "antallet må være større enn null": "Quantity must be greater than zero.",
    "prisen kan ikke være negativ": "Unit price cannot be negative.",
    "rabatten må være mellom 0 og 100 prosent": "Discount must be between 0 and 100 percent.",
    "valutakurs må være større enn null": "Exchange rate must be greater than zero.",
    "fakturarabatt i prosent må være mellom 0 og 100": (
        "Invoice discount percentage must be between 0 and 100."
    ),
    "fakturarabatt i kroner kan ikke være negativ": ("Invoice discount amount cannot be negative."),
    "tittel kan ikke være tom": "Title cannot be empty.",
    "en fast faktura må ha minst en linje": "A recurring invoice must have at least one line.",
    "betalingsfrist må være mellom 0 og 365 dager": (
        "Payment terms must be between 0 and 365 days."
    ),
    "vedleggsfilen er tom": "The attachment file is empty.",
    "vedlegget kan være maks 10 MB": "Each attachment can be at most 10 MB.",
    (
        "ugyldig filformat for fakturavedlegg: bare PDF, PNG, JPEG, CSV, XLSX, ODS og WebP "
        "er støttet"
    ): (
        "Unsupported invoice attachment format: only PDF, PNG, JPEG, CSV, XLSX, ODS, and WebP "
        "are supported."
    ),
    "samlet størrelse på vedlegg til EHF-faktura kan være maks 15 MB": (
        "Total size of EHF invoice attachments cannot exceed 15 MB."
    ),
    "vedlegget er innebygd i den utstedte EHF-fakturaen og kan ikke slettes": (
        "This attachment is embedded in the issued EHF invoice and cannot be deleted."
    ),
    (
        "E-posttilkobling for KI er ikke tilgjengelig i denne installasjonen "
        "(krypteringsnøkkel mangler)."
    ): (
        "Email connections for AI are not available on this installation (encryption key missing)."
    ),
    "Microsoft 365 / Outlook-tilkobling er ikke satt opp i denne installasjonen ennå.": (
        "Microsoft 365 / Outlook connection is not configured on this installation yet."
    ),
    "Finner ikke den tilkoblede e-postboksen.": "Connected mailbox not found.",
    "Denne IMAP-postboksen er allerede koblet til selskapet.": (
        "This IMAP mailbox is already connected to this company."
    ),
    "Bekreft at dette er en delt selskapse-postboks og at du godtar lesing med KI.": (
        "Confirm that this is a shared company mailbox and that you accept read-only AI access."
    ),
    "Oppgi en gyldig e-postadresse.": "Enter a valid email address.",
    "Oppgi vertsnavnet til IMAP-tjeneren.": "Enter the IMAP server hostname.",
    "Bare krypterte IMAP-porter er støttet: 993 (SSL/TLS) eller 143 (STARTTLS).": (
        "Only encrypted IMAP ports are supported: 993 (SSL/TLS) or 143 (STARTTLS)."
    ),
    "Direkte SSL/TLS bruker port 993.": "Direct SSL/TLS uses port 993.",
    "STARTTLS bruker port 143.": "STARTTLS uses port 143.",
    "IMAP-tjeneren må være et offentlig domenenavn, ikke en IP-adresse.": (
        "The IMAP server must be a public domain name, not an IP address."
    ),
    "IMAP-tjeneren kan ikke peke på localhost eller lokale nettverksnavn.": (
        "The IMAP server cannot point to localhost or local network hostnames."
    ),
    "IMAP-tjeneren peker på en privat, lokal eller reservert IP-adresse og er blokkert.": (
        "The IMAP server resolves to a private, local, or reserved IP address and is blocked."
    ),
    "Oppgi passord eller app-passord for e-postboksen.": (
        "Enter the password or app password for the mailbox."
    ),
    (
        "Innlogging mot IMAP-tjeneren ble avvist. Kontroller brukernavn og passord "
        "(eller app-passord ved totrinnsbekreftelse)."
    ): (
        "IMAP login was rejected. Check your username and password "
        "(or app password if 2FA is enabled)."
    ),
    "Tilkobling OK (kun lesetilgang bekreftet).": "Connection OK (read-only access confirmed).",
    "Tilkobling OK (Microsoft Graph Mail.Read bekreftet).": (
        "Connection OK (Microsoft Graph Mail.Read confirmed)."
    ),
    "oppgi en gyldig fast månedslønn (skriv 0 ved ren timelønn)": (
        "Enter a valid fixed monthly salary (enter 0 for hourly-only employees)."
    ),
    "oppgi en gyldig stillingsprosent mellom 0 og 100": (
        "Enter a valid FTE percentage between 0 and 100."
    ),
    "oppgi et gyldig antall timer per uke for 100 % stilling": (
        "Enter valid weekly hours for a 100% position."
    ),
    "oppgi en gyldig startdato (ÅÅÅÅ-MM-DD)": "Enter a valid start date (YYYY-MM-DD).",
    "oppgi en gyldig sluttdato (ÅÅÅÅ-MM-DD)": "Enter a valid end date (YYYY-MM-DD).",
    "oppgi en gyldig utbetalingsdato (ÅÅÅÅ-MM-DD)": "Enter a valid payday (YYYY-MM-DD).",
    "oppgi et gyldig beløp i kroner": "Enter a valid amount in NOK.",
    "sluttdato kan ikke være før startdato": "End date cannot be earlier than start date.",
    "OTP-sats må være mellom 0 % og 25 % (0.00 til 0.25)": (
        "OTP pension rate must be between 0% and 25% (0.00 to 0.25)."
    ),
    (
        "ugyldig feriepengesats. Bruk 0.1020 (10,2 %), 0.1200 (12,0 %), "
        "0.1250 (12,5 %, 60+), 0.1430 (14,3 %, 60+) eller 0.0000 (ingen feriepenger)."
    ): (
        "Invalid holiday pay rate. Use 0.1020 (10.2%), 0.1200 (12.0%), "
        "0.1250 (12.5%, 60+), 0.1430 (14.3%, 60+) or 0.0000 (no holiday pay)."
    ),
    (
        "en bokført eller reversert lønnskjøring kan ikke endres. "
        "Bruk reversering for bokførte lønnskjøringer."
    ): ("A posted or reversed payroll run cannot be edited. Use reversal for posted payroll runs."),
    (
        "en bokført eller reversert lønnskjøring kan ikke slettes. "
        "Bruk reversering for bokførte lønnskjøringer."
    ): (
        "A posted or reversed payroll run cannot be deleted. Use reversal for posted payroll runs."
    ),
    "frivillig ekstra skattetrekk (beløp) kan ikke være negativt": (
        "Voluntary extra tax withholding (amount) cannot be negative."
    ),
    "minimum skatteprosent må være større enn 0 og høyst 100 %": (
        "Minimum tax rate must be greater than 0 and at most 100%."
    ),
    "minimum skatteprosent må være mellom 0 og 100 %": (
        "Minimum tax rate must be between 0 and 100%."
    ),
    "minimum skatteprosent må være mellom 0 og 100": (
        "Minimum tax rate must be between 0 and 100%."
    ),
    "oppgi et gyldig ekstra skattetrekk i kroner (0 eller høyere)": (
        "Enter a valid extra tax withholding amount in NOK (0 or higher)."
    ),
    "oppgi en gyldig minimum skatteprosent mellom 0 og 100": (
        "Enter a valid minimum tax rate between 0 and 100%."
    ),
    "oppgi et gyldig skattetrekk i kroner (0 eller høyere)": (
        "Enter a valid tax withholding amount in NOK (0 or higher)."
    ),
    "skattetrekk denne måneden kan ikke være negativt": (
        "Tax withheld this month cannot be negative."
    ),
    "ingen ansatte har aktivt arbeidsforhold med lønn for den valgte perioden": (
        "No employees have an active employment with salary for the selected period."
    ),
    (
        "ingen ansatte har aktivt arbeidsforhold med lønn for den valgte perioden. "
        "Oppgi grunnlønn for måneden eller legg til en variabel lønnslinje."
    ): (
        "No employees have an active employment with salary for the selected period. "
        "Enter a base salary for the month or add a variable payroll line."
    ),
    (
        "ingen ansatte har aktivt arbeidsforhold med lønn for den valgte perioden. "
        "Kontroller startdatoen under Ansatte og skattekort -> Arbeidsforhold hvis du "
        "registrerer en tidligere måned."
    ): (
        "No employees have an active employment with salary for the selected period. "
        "Check the start date under Employees & tax cards -> Employment if you are "
        "registering a previous month."
    ),
    (
        "A07-import bokfører ikke lenger samlet historisk lønnskjøring eller lønnsslipp, "
        "fordi A07 mangler fordeling per måned og bankutbetaling. Importer ansatte, "
        "arbeidsforhold og lønnsinnstillinger uten å bokføre lønn her, og bruk Tidligere "
        "program (SAF-T) eller Inngående balanse for historiske regnskapstall."
    ): (
        "A07 import no longer posts a combined historical payroll run or payslip, because "
        "A07 reports lack per-month splits and bank payouts. Import employees, employments, "
        "and payroll settings without booking payroll here, and use Previous software (SAF-T) "
        "or Opening balance for historical accounting figures."
    ),
    "det finnes ingen innbetalinger å overføre": "There are no payments to transfer.",
    "neste fakturanummer må være minst 1": "Next invoice number must be at least 1.",
    "neste fakturanummer er for høyt": "Next invoice number is too high.",
    "årstallet må være et firesifret årstall": "The year must be a four-digit year.",
    "finner ikke fakturaen": "Invoice not found.",
    "finner ikke lønnskjøringen": "Payroll run not found.",
    "finner ikke bankkontoen": "Bank account not found.",
    "Filen er større enn 5 MB": "The file exceeds the 5 MB size limit.",
    "Filen mangler overskrifter eller datarader": "The file is missing headers or data rows.",
    "Listen inneholder ingen betalingsrader å importere": (
        "The list contains no payment rows to import."
    ),
    "betaling av kredittkort må føres via bankkonto eller kontant, ikke kredittkort": (
        "Credit card bill payments must be booked via bank account or cash, not credit card."
    ),
    "innbetaling av kundefaktura må føres mot bankkonto eller kontant, ikke kredittkort": (
        "Customer invoice payments must be booked via bank account or cash, not credit card."
    ),
    "refusjon av kreditnota må føres mot bankkonto eller kontant, ikke kredittkort": (
        "Credit note refunds must be booked via bank account or cash, not credit card."
    ),
    (
        "utbetaling av reiseregning eller utlegg må føres mot bankkonto eller kontant, "
        "ikke kredittkort"
    ): (
        "Travel claim and expense reimbursements must be booked via bank account or cash, "
        "not credit card."
    ),
    "mva-beløpet må være et gyldig desimaltall": "VAT amount must be a valid decimal number.",
    "mva-beløpet kan ikke ha brøkdeler av et øre": (
        "VAT amount cannot have more than two decimal places."
    ),
    "mva-beløpet kan ikke være negativt": "VAT amount cannot be negative.",
    "mode må være 'utkast' eller 'utstedt'": "Mode must be 'utkast' or 'utstedt'.",
    "dokumentlagring mangler for utstedelse av fakturaer": (
        "Document storage is not configured for issuing invoices."
    ),
    "default_status må være 'betalt' eller 'ubetalt'": (
        "Default status must be 'betalt' or 'ubetalt'."
    ),
    "XML-filen er for stor (maks 10 MB).": "The XML file is too large (max 10 MB).",
    "Mva-meldingen mangler skattleggingsperiode.": "The VAT return is missing a tax period.",
    "Mva-meldingen mangler gyldig år i skattleggingsperiode.": (
        "The VAT return is missing a valid year in the tax period."
    ),
    "Mva-meldingen mangler periodeelement i skattleggingsperiode.": (
        "The VAT return is missing a period element in the tax period."
    ),
    "Mva-meldingen mangler skattegrunnlagOgBeregnetSkatt.": (
        "The VAT return is missing tax base and calculated VAT data."
    ),
    "En linje i mva-meldingen mangler mvaKode.": "A line in the VAT return is missing a VAT code.",
    "Klarte ikke å nå Skatteetatens MVA-melding API.": (
        "Could not reach Skatteetaten's VAT return API."
    ),
    "A07-filen er for stor (maks 25 MB).": "The A07 file is too large (max 25 MB).",
    "Ugyldig XML-format i A07-filen.": "Invalid XML format in the A07 file.",
    "Ugyldig JSON-format i A07-filen.": "Invalid JSON format in the A07 file.",
    "A07 JSON-filen må inneholde et JSON-objekt.": "The A07 JSON file must contain a JSON object.",
    "ZTL Payment returnerte en ugyldig bankliste.": "ZTL Payment returned an invalid bank list.",
    "ZTL Payment returnerte et ufullstendig lønnssvar.": (
        "ZTL Payment returned an incomplete payroll response."
    ),
    "Støttede land for ZTL-onboarding er NO, SE og DK.": (
        "Supported countries for ZTL onboarding are NO, SE, and DK."
    ),
    "Fant ingen aktiv onboarding å avbryte for dette selskapet.": (
        "No active onboarding found to cancel for this company."
    ),
    "Samtykketype (usage) må være BUSINESS eller PRIVATE.": (
        "Consent usage type must be BUSINESS or PRIVATE."
    ),
    "SCA-metode må være Redirect eller Qr.": "SCA method must be Redirect or Qr.",
    "Fant ikke banksamtykket for dette selskapet.": "Bank consent not found for this company.",
    "Samtykket mangler ekstern samtykke-ID.": "The consent is missing an external consent ID.",
    "Fant ikke den tilkoblede bankkontoen for dette selskapet.": (
        "Connected bank account not found for this company."
    ),
    "Fra-dato kan ikke være etter til-dato.": "From-date cannot be after to-date.",
    "Avsenderkonto mangler BBAN og IBAN.": "Source account is missing both BBAN and IBAN.",
    "Mottakers navn mangler.": "Recipient name is required.",
    "Betalingsbeløpet må være større enn null.": "Payment amount must be greater than zero.",
    "Fant ikke betalingsbunten for dette selskapet.": "Payment batch not found for this company.",
    "Oppgi minst en lønnsmottaker.": "Provide at least one payroll recipient.",
    "Fant ikke lønnskjøringen for dette selskapet.": "Payroll run not found for this company.",
    "Fant ikke betalingsinstruksjonen for dette selskapet.": (
        "Payment instruction not found for this company."
    ),
    "Velg minst en betaling å godkjenne.": "Select at least one payment to approve.",
    "Betalingen mangler tilknyttet banksamtykke.": (
        "The payment is missing an associated bank consent."
    ),
    "Banksamtykket mangler ekstern samtykke-ID.": (
        "The bank consent is missing an external consent ID."
    ),
    # HTTPException details from API routes
    "innloggingen kunne ikke starte. Det er en feil hos oss, ikke hos deg.": (
        "Could not start sign-in. This is an error on our end, not yours."
    ),
    "for mange forhåndsvisninger av automatisk bokføring det siste minuttet. Vent litt.": (
        "Too many automatic posting previews in the last minute. Please wait a moment."
    ),
    "kalenderlenken er ugyldig eller deaktivert": "The calendar link is invalid or disabled.",
    "finner ikke dokumentet": "Document not found.",
    "innsending av mva-melding er ikke satt opp på denne installasjonen": (
        "VAT return submission is not configured in this deployment."
    ),
    "Skatteetatens kontroll av mva-meldingen svarte ikke. Prøv igjen om litt.": (
        "Skatteetaten's VAT return validation did not respond. Please try again shortly."
    ),
    "MCP-endepunktet krever Authorization: Bearer myntos_at_…": (
        "The MCP endpoint requires Authorization: Bearer myntos_at_…"
    ),
    "for mange innloggingsforsøk med passnøkkel. Vent et øyeblikk og prøv igjen.": (
        "Too many passkey sign-in attempts. Wait a moment and try again."
    ),
    "innloggingen i ID-porten må gjøres på nytt": "You must sign in with ID-porten again.",
    (
        "ID-porten-innloggingen mangler fødselsnummer. Logg inn med ID-porten på nytt for å "
        "kontrollere og sende skattemeldingen for et enkeltpersonforetak."
    ): (
        "The ID-porten sign-in is missing a national ID number. Sign in with ID-porten again "
        "to validate and submit the tax return for a sole proprietorship."
    ),
    "skattemeldingen Skatteetaten sendte er ikke et selskaps skattemelding": (
        "The tax return returned by Skatteetaten is not a company tax return."
    ),
    "innsending av skattemelding er ikke satt opp på denne installasjonen": (
        "Tax return submission is not configured in this deployment."
    ),
    "skattemeldingen Skatteetaten sendte er ikke en personlig skattemelding": (
        "The tax return returned by Skatteetaten is not a personal tax return."
    ),
    "Skatteetaten svarte ikke med skattemeldingen for året. Prøv igjen om litt.": (
        "Skatteetaten did not respond with the tax return for this year. Please try again shortly."
    ),
    "Skatteetatens kontroll av skattemeldingen svarte ikke. Prøv igjen om litt.": (
        "Skatteetaten's tax return validation did not respond. Please try again shortly."
    ),
    "Skatteetaten svarte ikke på statusforespørsel for asynkron kontroll. Prøv igjen om litt.": (
        "Skatteetaten did not respond to the async validation status check. "
        "Please try again shortly."
    ),
    "Skatteetatens asynkrone kontroll av skattemeldingen svarte ikke. Prøv igjen om litt.": (
        "Skatteetaten's async tax return validation did not respond. Please try again shortly."
    ),
    "Skatteetaten returnerte et uleselig valideringsresultat.": (
        "Skatteetaten returned an unreadable validation result."
    ),
    "Logg inn med ID-porten for å sende årsregnskapet til Altinn.": (
        "Sign in with ID-porten to submit the annual accounts to Altinn."
    ),
    "Logg inn med ID-porten for å signere og sende inn årsregnskapet.": (
        "Sign in with ID-porten to sign and submit the annual accounts."
    ),
    "Logg inn med ID-porten for å hente status og kvittering fra Altinn.": (
        "Sign in with ID-porten to fetch status and receipts from Altinn."
    ),
    "logg inn med ID-porten for å hente selskapene fra Altinn": (
        "Sign in with ID-porten to fetch your companies from Altinn."
    ),
    "logg inn med ID-porten for å hente klienter fra Altinn": (
        "Sign in with ID-porten to fetch clients from Altinn."
    ),
    "logg inn med ID-porten for å kontrollere og sende mva-meldingen": (
        "Sign in with ID-porten to validate and submit the VAT return."
    ),
    "logg inn med ID-porten for å kontrollere og sende skattemeldingen": (
        "Sign in with ID-porten to validate and submit the tax return."
    ),
    "Logg inn med ID-porten for å hente fjorårets skattemelding fra Skatteetaten.": (
        "Sign in with ID-porten to fetch last year's tax return from Skatteetaten."
    ),
    # Document email & verification / 2FA / passkeys / OAuth specifics
    "emnefeltet kan ikke være tomt": "The email subject cannot be empty.",
    "mottakeradressen er ikke en gyldig e-postadresse": (
        "The recipient address is not a valid email address."
    ),
    "avsenderadressen er ikke en gyldig e-postadresse": (
        "The sender address is not a valid email address."
    ),
    "svaradressen er ikke en gyldig e-postadresse": (
        "The reply-to address is not a valid email address."
    ),
    (
        "bekreft e-postadressen din først (lenken i e-posten fra Myntos) før du registrerer "
        "en passnøkkel"
    ): (
        "Confirm your email address first (via the link in the email from Myntos) before "
        "registering a passkey."
    ),
    (
        "bekreft e-postadressen din først (lenken i e-posten fra Myntos) før du tar "
        "imot denne invitasjonen"
    ): (
        "Confirm your email address first (via the link in the email from Myntos) before "
        "accepting this invitation."
    ),
    (
        "bekreft e-postadressen din først (lenken i e-posten fra Myntos) før du slår på "
        "tofaktorautentisering"
    ): (
        "Confirm your email address first (via the link in the email from Myntos) before "
        "enabling two-factor authentication."
    ),
    (
        "selskapet krever tofaktorautentisering (TOTP, passnøkkel eller BankID) "
        "før du kan åpne regnskapet. Sett opp 2FA under «Din konto»."
    ): (
        "This company requires two-factor authentication (TOTP, passkey, or BankID) before "
        "you can open the books. Set up 2FA under 'Your account'."
    ),
    "gi passnøkkelen et navn (for eksempel «MacBook Pro»)": (
        "Give the passkey a name (for example 'MacBook Pro')."
    ),
    "registreringsutfordringen er ugyldig eller utløpt. Prøv igjen.": (
        "The registration challenge is invalid or expired. Please try again."
    ),
    "innloggingsutfordringen er ugyldig eller utløpt. Prøv igjen.": (
        "The sign-in challenge is invalid or expired. Please try again."
    ),
    "registreringsutfordringen er allerede brukt": (
        "The registration challenge has already been used."
    ),
    "innloggingsutfordringen er allerede brukt": "The sign-in challenge has already been used.",
    "denne passnøkkelen er allerede registrert": "This passkey is already registered.",
    "fant ingen slik aktiv passnøkkel på kontoen din": (
        "No active passkey with that ID was found on your account."
    ),
    "ukjent eller tilbakekalt passnøkkel": "Unknown or revoked passkey.",
    "passnøkkelen tilhører ikke denne kontoen": "This passkey does not belong to this account.",
    ("signaturtelleren økte ikke (mulig klonet sikkerhetsnøkkel). Passnøkkelen ble avvist."): (
        "The signature counter did not increase (possible cloned security key). "
        "The passkey was rejected."
    ),
    "client_id, code, redirect_uri og code_verifier kreves for authorization_code": (
        "client_id, code, redirect_uri, and code_verifier are required for authorization_code."
    ),
    "refresh_token mangler": "Missing refresh_token.",
    (
        "nøkler for KI-agenter og API er ikke slått på for dette selskapet. "
        "Slå på API-tilgang under Innstillinger for selskapet → Tilgang først."
    ): (
        "AI agent and API keys are not enabled for this company. Enable API access under "
        "Company settings -> Access first."
    ),
    "autorisasjonskoden er ugyldig, utløpt eller allerede brukt": (
        "The authorization code is invalid, expired, or has already been used."
    ),
    "PKCE code_verifier samsvarer ikke med code_challenge (S256)": (
        "PKCE code_verifier does not match code_challenge (S256)."
    ),
    "støttet sandkassemal er «as_demo»": "Supported sandbox template is 'as_demo'.",
    "fant ikke sandkasseselskapet": "Sandbox company not found.",
    # Receipt OCR (employee portal)
    "Bildet kunne ikke leses. Prøv et annet format.": (
        "The image could not be read. Try another format."
    ),
    "Vi fikk ikke lest filen nå. Skriv det inn selv, eller prøv igjen.": (
        "We could not read the file right now. Enter the details manually, or try again."
    ),
    # Connected AI mailbox errors
    "TLS-sertifikatet til IMAP-tjeneren kunne ikke verifiseres.": (
        "Could not verify the IMAP server's TLS certificate."
    ),
    "Kunne ikke opprette kryptert TLS-forbindelse til IMAP-tjeneren.": (
        "Could not establish an encrypted TLS connection to the IMAP server."
    ),
    "Tidsavbrudd ved tilkobling til IMAP-tjeneren. Kontroller tjenernavn og port.": (
        "Timed out connecting to the IMAP server. Check the hostname and port."
    ),
    "IMAP-tjeneren avviste forespørselen.": "The IMAP server rejected the request.",
    "IMAP-tjeneren avviste innloggingen.": "The IMAP server rejected the login.",
    "Kunne ikke koble til IMAP-tjeneren akkurat nå.": (
        "Could not connect to the IMAP server right now."
    ),
    "Microsoft-tilgangen er utløpt eller ugyldig. Koble til postboksen på nytt.": (
        "Microsoft access has expired or is invalid. Reconnect the mailbox."
    ),
    "Microsoft-tilgangen er utløpt eller tilbakekalt. Koble til postboksen på nytt.": (
        "Microsoft access has expired or was revoked. Reconnect the mailbox."
    ),
    "Microsoft-tilgangen er utløpt og mangler fornyelsestoken. Koble til på nytt.": (
        "Microsoft access has expired and is missing a refresh token. Reconnect the mailbox."
    ),
    "Microsoft mangler lesetilgang (Mail.Read) til denne postboksen.": (
        "Microsoft does not have read access (Mail.Read) to this mailbox."
    ),
    "Klarte ikke å nå Microsoft Graph akkurat nå.": "Could not reach Microsoft Graph right now.",
    "Microsoft Graph returnerte en feil ved oppslag i postboksen.": (
        "Microsoft Graph returned an error while checking the mailbox."
    ),
}

# Pattern-based translations that preserve dynamic values (numbers, emails, scopes, dates).
_PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"^utbetalingsdato \(([^)]+)\) må ligge i lønnsperioden (\d{4}-\d{2})$"),
        r"Payday (\1) must fall within the payroll period \2.",
    ),
    (
        re.compile(
            r"^skattetrekk for (.+?) \((\d+) kr\) kan ikke være lavere enn "
            r"skattekortet \((\d+) kr\) etter skattebetalingsloven § 5-5\. "
            r"Skal det trekkes mindre, må den ansatte endre skattekortet hos Skatteetaten$"
        ),
        (
            r"Tax withheld for \1 (\2 NOK) cannot be lower than the tax card (\3 NOK) under "
            r"the Tax Payment Act § 5-5. To withhold less, the employee must update their tax "
            r"card with Skatteetaten."
        ),
    ),
    (
        re.compile(
            r"^skattetrekk \((\d+) kr\) kan ikke være lavere enn "
            r"skattekortet \((\d+) kr\) etter skattebetalingsloven § 5-5\. "
            r"Skal det trekkes mindre, må den ansatte endre skattekortet hos Skatteetaten$"
        ),
        (
            r"Tax withheld (\1 NOK) cannot be lower than the tax card (\2 NOK) under "
            r"the Tax Payment Act § 5-5. To withhold less, the employee must update their tax "
            r"card with Skatteetaten."
        ),
    ),
    (
        re.compile(
            r"^kan ikke kombinere fastsatt skattetrekk og ekstra skattetrekk i samme "
            r"kjøring for (.+)$"
        ),
        (
            r"Cannot combine a fixed monthly tax withholding amount with extra tax withholding "
            r"in the same run for \1."
        ),
    ),
    (
        re.compile(
            r"^skattesatser og trekktabeller for inntektsåret (\d{4}) er ikke lagt inn "
            r"\(støttede år: ([^)]+)\)\.$"
        ),
        (
            r"Tax rates and withholding tables for income year \1 are not configured "
            r"(supported years: \2)."
        ),
    ),
    (
        re.compile(
            r"^tabellnummer «([^»]+)» støttes ikke\. Bruk en gyldig trekktabell fra Skatteetaten "
            r"\(8000-8400, 9010-9400 i trinn på 10, eller spesialtabell som 6300, 7150 "
            r"eller 7300\)\.$"
        ),
        (
            r"Tax table number '\1' is not supported. Use a valid Skatteetaten withholding table "
            r"(8000-8400 or 9010-9400 in steps of 10, or a special table such as 6300, 7150, "
            r"or 7300)."
        ),
    ),
    (
        re.compile(
            r"^tabellnummer «([^»]+)» finnes ikke i Skatteetatens trekktabeller for (\d{4})\.$"
        ),
        r"Tax table number '\1' does not exist in Skatteetaten's withholding tables for \2.",
    ),
    (
        re.compile(
            r"^arbeidsgiveravgiftssatser for inntektsåret (\d{4}) er ikke lagt inn "
            r"\(støttede år: ([^)]+)\)\.$"
        ),
        (
            r"Employer national insurance (AGA) rates for income year \1 are not configured "
            r"(supported years: \2)."
        ),
    ),
    (
        re.compile(
            r"^grunnbeløp \(1G\) for inntektsåret (\d{4}) er ikke lagt inn "
            r"\(støttede år: ([^)]+)\)\.$"
        ),
        (
            r"National Insurance basic amount (1G) for income year \1 is not configured "
            r"(supported years: \2)."
        ),
    ),
    (
        re.compile(
            r"^grunnbeløp \(1G\) for dato (\d{4}-\d{2}-\d{2}) er ikke lagt inn "
            r"\(støttet periode: ([^)]+)\)\.$"
        ),
        (
            r"National Insurance basic amount (1G) for date \1 is not configured "
            r"(supported period: \2)."
        ),
    ),
    (
        re.compile(
            r"^ugyldig ([^ ]+) for a-melding: kan kun inneholde tegnene a-z, A-Z, 0-9, "
            r"punktum, bindestrek og understrek \(maks 150 tegn\)$"
        ),
        (
            r"Invalid \1 for A-melding: may only contain ASCII letters, digits, period, hyphen, "
            r"and underscore (max 150 characters)."
        ),
    ),
    (
        re.compile(r"^nøkkelen har ikke tilgangen «([^»]+)»\..*$"),
        (
            r"This key does not have the '\1' scope. The user can create a new key with wider "
            r"access under Company settings -> Access in Myntos."
        ),
    ),
    (
        re.compile(r"^integrasjonsnøkkelen kan ikke brukes fra adressen ([^.]+)\..*$"),
        (
            r"This integration key cannot be used from IP address \1. An owner can create a new "
            r"key with the right IP allowlist under Company settings -> Integrations."
        ),
    ),
    (
        re.compile(r"^innlogging med (.+) er ikke satt opp(?: i denne installasjonen)?$"),
        r"Sign-in with \1 is not configured in this deployment.",
    ),
    (
        re.compile(r"^Klarte ikke å hente skattemelding for (\d{4}) fra Skatteetaten: (.+)$"),
        r"Could not fetch tax return for \1 from Skatteetaten: \2",
    ),
    (
        re.compile(
            r"^du kan ha maks (\d+) aktive sandkasseselskaper samtidig\. "
            r"Nullstill eller slett et eksisterende sandkasseselskap først\.$"
        ),
        (
            r"You can have at most \1 active sandbox companies at a time. "
            r"Reset or delete an existing sandbox company first."
        ),
    ),
    (
        re.compile(
            r"^kontoen har allerede maks antall passnøkler \((\d+)\)\. "
            r"Fjern en gammel passnøkkel før du legger til en ny\.$"
        ),
        (
            r"Your account already has the maximum number of passkeys (\1). "
            r"Remove an existing passkey before adding a new one."
        ),
    ),
    (
        re.compile(r"^Passordet må være minst (\d+) tegn.*$"),
        r"The password must be at least \1 characters long.",
    ),
    (
        re.compile(
            r"^det finnes allerede en konto med (?:denne e-postadressen|e-postadressen .*)$"
        ),
        "An account with this email address already exists.",
    ),
    (
        re.compile(r"^Perioden (\d{4}-\d{2}) er låst.*$"),
        r"Period \1 is locked. Unlock the period under Period lock to make changes.",
    ),
    (
        re.compile(r"^Regnskapsåret (\d{4}) er avsluttet.*$"),
        r"Financial year \1 is closed. Reopen the year under Year-end closing to make changes.",
    ),
    (
        re.compile(r"^Mangler tilgang: (.+)$"),
        r"Missing permission: \1.",
    ),
    (
        re.compile(r"^Ugyldig organisasjonsnummer:?\s*(.*)$"),
        r"Invalid Norwegian organisation number (must be 9 digits passing mod-11 check): \1",
    ),
    (
        re.compile(
            r"^mva-beløpet \(([^)]+) kr\) er høyere enn maks mulig mva for kode (\d+) "
            r"\(([^)]+) kr av ([^)]+) kr\)$"
        ),
        (
            r"The VAT amount (\1 NOK) exceeds the maximum possible VAT for code \2 "
            r"(\3 NOK out of \4 NOK)."
        ),
    ),
    (
        re.compile(r"^mva-kode (\d+) har 0 % sats og kan ikke ha mva-beløp større enn 0$"),
        r"VAT code \1 has a 0% rate and cannot have a VAT amount above 0.",
    ),
    (
        re.compile(
            r"^mva-beløp 0,00 passer ikke med mva-kode (\d+)\. "
            r"Velg mva-kode 0 hvis hele beløpet er uten mva$"
        ),
        (
            r"A VAT amount of 0.00 does not match VAT code \1. "
            r"Choose VAT code 0 if the entire amount has no VAT."
        ),
    ),
    (
        re.compile(
            r"^mva-beløp kan ikke overstyres for omvendt avgiftsplikt "
            r"\(kode (\d+) gir alltid ([^)]+) kr\)$"
        ),
        (
            r"VAT amount cannot be overridden for reverse-charge code \1 "
            r"(always calculates \2 NOK)."
        ),
    ),
    (
        re.compile(
            r"^for mva-kode (\d+) er hele beløpet mva, så mva-beløpet må være lik "
            r"totalbeløpet \(([^)]+) kr\)$"
        ),
        (
            r"For VAT code \1 the entire amount is VAT, so the VAT amount must equal "
            r"the total amount (\2 NOK)."
        ),
    ),
    (
        re.compile(
            r"^konto (\d{4}) er deaktivert\. Aktiver den i kontoplanen, eller velg en annen "
            r"betalingsmåte$"
        ),
        (
            r"Account \1 is deactivated. Re-enable it in the chart of accounts, or choose "
            r"another payment method."
        ),
    ),
)

# Comprehensive English message catalog keyed by stable ``code`` from ``myntos.api.errors``.
_BY_CODE_EN: dict[str, str] = {
    # Identity & auth
    "invalid_credentials": "Incorrect email address or password.",
    "account_locked": (
        "Too many failed attempts. Your account is temporarily locked. Try again later or reset "
        "your password."
    ),
    "account_disabled": "This account has been disabled.",
    "not_a_member": "You do not have access to this resource.",
    "permission_denied": "You do not have permission to perform this action.",
    "last_owner": "This company must have at least one owner. Assign another owner first.",
    "email_already_registered": "An account with this email address already exists.",
    "invalid_email": "Enter a valid email address.",
    "invalid_full_name": "Enter your name.",
    "weak_password": "The password does not meet the minimum security requirements.",
    "no_password_set": "This account does not have a password set.",
    "unverified_provider_email": "Your sign-in provider did not confirm this email address.",
    "no_linked_account": "No Myntos account is linked to this sign-in identity yet.",
    "identity_already_linked": "This sign-in method is already linked to an account.",
    "identity_not_found": "Linked sign-in method not found.",
    "last_sign_in_method": "You cannot remove your only remaining sign-in method.",
    "bankid_account": "This account signs in exclusively with BankID.",
    "invalid_provider_signup": (
        "The registration link is invalid or has expired. Please start again."
    ),
    "invalid_invitation": "This invitation is invalid, already used, or has expired.",
    "invitation_not_found": "Invitation not found.",
    "invitation_email_mismatch": (
        "This invitation was sent to a different email address than the one you are signed in with."
    ),
    "session_not_found": "Session not found.",
    "reauthentication_required": (
        "Please confirm your identity (password or recent login) to continue."
    ),
    "reauthentication_failed": "Identity confirmation failed. Check your password and try again.",
    "erasure_blocked": (
        "Your account cannot be deleted while you are the sole owner of active companies."
    ),
    "company_closure_blocked": (
        "The company cannot be closed right now because a background import or operation is "
        "running."
    ),
    "company_name_mismatch": "The entered company name does not match.",
    "reopen_blocked": (
        "These books cannot be reopened because another confirmed set of books holds this "
        "organisation number."
    ),
    "invalid_email_token": "This link is invalid, already used, or has expired.",
    "email_already_verified": "This email address is already verified.",
    "account_mail_rate_limited": (
        "Too many email requests. Please wait a while before trying again."
    ),
    "auth_rate_limited": (
        "Too many requests from this connection. Please wait a while and try again."
    ),
    "invitation_rate_limited": (
        "Too many invitations sent recently. Verify your email address or wait a while "
        "before trying again."
    ),
    "turnstile_verification": (
        "Security verification failed or expired. Please reload the page and try again."
    ),
    "email_delivery_unavailable": "Email delivery is not configured in this deployment.",
    # 2FA & biometric
    "totp_not_available": "Two-factor authentication is not enabled in this deployment.",
    "totp_already_enabled": "Two-factor authentication is already enabled on this account.",
    "totp_not_enabled": "Two-factor authentication is not enabled on this account.",
    "totp_not_pending": "No pending two-factor setup found. Start setup again.",
    "totp_confirmation_failed": (
        "The verification code did not match. Check your authenticator app and try again."
    ),
    "invalid_totp_code": "Invalid two-factor code or recovery code.",
    "invalid_totp_challenge": "The two-factor verification step has expired. Please sign in again.",
    "invalid_biometric_key": "Invalid biometric public key.",
    "biometric_device_limit": (
        "Maximum number of enrolled mobile biometric devices reached. Revoke an old device first."
    ),
    "biometric_device_not_found": "Biometric device not found.",
    "invalid_biometric_device": "Unknown or revoked mobile biometric device.",
    "invalid_biometric_challenge": (
        "The biometric sign-in challenge has expired or was already used."
    ),
    "invalid_biometric_signature": "Biometric signature verification failed.",
    # Idempotency
    "invalid_idempotency_key": (
        "Invalid Idempotency-Key header (must be 1-128 printable ASCII characters)."
    ),
    "idempotency_not_supported": "Idempotency-Key is not supported for this endpoint.",
    "idempotency_conflict": (
        "This Idempotency-Key was already used with a different request payload."
    ),
    "idempotency_in_progress": "A request with this Idempotency-Key is currently being processed.",
    # Agent & integration keys
    "invalid_agent_token": "Invalid or expired API key token.",
    "not_an_access_token": (
        "This endpoint requires a short-lived access token, not a connection or refresh key."
    ),
    "invalid_grant": "The authorization grant is invalid, expired, or has already been used.",
    "agent_access_disabled": "API/agent access is disabled for this company.",
    "not_for_agent_keys": (
        "This action cannot be performed with an API key. Sign in to Myntos in a browser instead."
    ),
    "missing_scope": "This API key does not have the required scope for this action.",
    "agent_key_required": "This endpoint requires an API key.",
    "invalid_agent_scope": "Invalid API key scope.",
    "agent_key_not_found": "API key not found.",
    "agent_rate_limited": "Rate limit exceeded for this API key. Wait a moment and try again.",
    "invalid_integration_key": "Invalid or revoked integration key.",
    "integration_key_wrong_address": "This integration key is not allowed from your IP address.",
    "not_for_integration_keys": "This action is not allowed for an invoicing integration key.",
    "invalid_integration_address": "Invalid IP address or CIDR range in the allowlist.",
    # Feedback
    "invalid_feedback": "Please enter a valid feedback message (minimum length required).",
    "feedback_not_found": "Feedback item not found.",
    "feedback_busy": "Too many feedback submissions this hour. Please try again later.",
    "feedback_inbox_full": "The feedback inbox is temporarily full. Please try again later.",
    # Peppol / EHF
    "peppol_not_available": "Peppol e-invoicing is not configured in this deployment.",
    "transmission_not_found": "EHF transmission not found.",
    "incoming_invoice_not_found": "Incoming EHF invoice not found.",
    "company_not_confirmed": (
        "Confirm company ownership with ID-porten / Altinn before activating this feature."
    ),
    "company_address_missing": (
        "Add the company's street address, postal code, and city under Company settings first."
    ),
    "not_registered": "This company is not registered for e-invoicing (EHF) yet.",
    "receiving_already_claimed": (
        "EHF receiving for this organisation number is already claimed by another set of books."
    ),
    "receiving_conflict": (
        "This organisation number is already registered for EHF receiving at another Peppol access "
        "point."
    ),
    "not_sendable": (
        "This document cannot be sent over Peppol (must be an issued invoice or credit note with a "
        "valid buyer organisation number)."
    ),
    "already_sent": "This invoice has already been sent over Peppol.",
    "recipient_not_on_peppol": (
        "The customer is not registered to receive EHF invoices on the Peppol network."
    ),
    "ehf_monthly_limit": "Monthly EHF sending limit reached for this company.",
    "incoming_invoice_already_booked": "This incoming invoice has already been booked.",
    "incoming_invoice_dismissed": "This incoming invoice has already been dismissed.",
    "incoming_invoice_invalid": "Invalid booking data for this incoming invoice.",
    "access_point_refused": "The Peppol access point rejected the document.",
    "access_point_unavailable": (
        "Could not reach the Peppol access point. Please try again shortly."
    ),
    "send_uncertain": (
        "The Peppol send timed out and delivery status is uncertain. Refresh status before sending "
        "again."
    ),
    # Operator & approvals
    "operator_page_off": "The operator dashboard is disabled in this deployment.",
    "not_the_operator": "Invalid operator key.",
    "server_error_not_found": "Recorded server error not found.",
    "approval_not_found": "Approval request not found.",
    "approval_not_pending": "This approval request is no longer pending.",
    "approval_changed": (
        "This approval request was updated while you were reviewing it. Refresh and try again."
    ),
    "not_your_agent": "Only the user who issued the API key can approve or decline its requests.",
    "approval_too_large": "The request payload is too large to hold for approval.",
    "too_many_pending_approvals": (
        "Too many pending approval requests. Review existing approvals first."
    ),
    "attachments_not_accepted": "This approval request does not accept file attachments.",
    "filing_is_done_on_the_page": (
        "Government filings must be completed directly on the filing page in Myntos."
    ),
    "id_porten_login_required": (
        "A fresh ID-porten login is required before approving this submission."
    ),
    "already_filed": "This return has already been filed.",
    "approval_pending": (
        "This has not been executed yet. It is waiting for approval under Approvals in Myntos. "
        "Do not resend; poll the URL in the Location header for status."
    ),
    # Core ledger & companies
    "company_not_found": "Company not found.",
    "voucher_not_found": "Voucher not found.",
    "attachment_not_found": "Document attachment not found.",
    "reading_not_found": "AI document reading not found.",
    "party_not_found": "Customer or supplier not found.",
    "bank_account_not_found": "Bank account not found.",
    "duplicate_company": "A company with this organisation number already exists on your account.",
    "duplicate_party": "A customer or supplier with these details already exists.",
    "duplicate_bank_account": "This bank account number is already registered on the company.",
    "primary_bank_account_required": (
        "At least one bank account must remain marked as the primary account."
    ),
    "company_already_claimed": (
        "Another Myntos account has already confirmed this organisation number."
    ),
    "company_orgnr_locked": (
        "The organisation number cannot be changed after ownership has been confirmed."
    ),
    "company_orgnr_required": (
        "This feature requires a 9-digit Norwegian organisation number and is not available "
        "for a private individual profile. If you register a business later, add your "
        "organisation number under Settings -> Company."
    ),
    "private_address_required": (
        "A private individual without an organisation number must provide a postal address."
    ),
    "invalid_first_financial_year": ("The first financial year must be between 2000 and 2100."),
    "first_financial_year_change_blocked": (
        "The first financial year cannot be changed in the company's current state."
    ),
    "first_financial_year_closed_year": (
        "Cannot change the first financial year while a financial year is closed. "
        "Reopen closed years under Year-end closing first."
    ),
    "first_financial_year_opening_exists": (
        "Cannot move the first financial year earlier while an opening balance exists. "
        "Withdraw the opening balance under Opening balance (or remove opening balances "
        "under Fixed assets) first."
    ),
    "first_financial_year_entries_exist": (
        "Cannot move the first financial year later because accounting records already exist "
        "in earlier years. Norwegian bookkeeping law forbids hiding or removing years with entries."
    ),
    "not_authorized_for_party": (
        "Altinn reports that you do not have the right to represent this company."
    ),
    "chart_incomplete": "The chart of accounts is missing a required system account.",
    "closed_financial_year": (
        "This financial year is closed. Reopen it under Year-end closing to post changes."
    ),
    "period_locked": (
        "This accounting period is locked. Unlock the period under Period lock to post changes."
    ),
    "period_lock_conflict": "Period lock state conflict. Refresh and try again.",
    "already_reversed": "This voucher has already been reversed.",
    "invalid_orgnr": (
        "Invalid Norwegian organisation number (must be 9 digits passing the mod-11 check)."
    ),
    "invalid_country_code": (
        "Invalid country code. Use a two-letter ISO 3166-1 alpha-2 code "
        "(for example NO, SE, DE, GB, or US)."
    ),
    "invalid_period_month": "Invalid accounting month (must be between 1 and 12).",
    "unlock_reason_required": "A written reason is required to unlock a locked period.",
    "invalid_report_period": "Invalid report date range.",
    "invalid_reconciliation_period": "Invalid reconciliation period.",
    "invalid_tax_booking": "Invalid tax booking data.",
    "invalid_bank_account": ("Invalid bank account number, IBAN, or BIC/SWIFT code."),
    "invalid_amount": "Invalid monetary amount.",
    "unknown_cash_flow_type": "Unknown cash flow category.",
    "unknown_tax_code": "Unknown VAT code.",
    "period_outside_books": "The date is outside the company's open financial years.",
    "tax_rate_not_found": "No VAT rate is configured for this VAT code on the given date.",
    "unsupported_document": (
        "Unsupported file type. Upload a PDF, PNG, JPEG, WebP, GIF, or HEIC file."
    ),
    "document_too_large": "The uploaded file exceeds the maximum allowed size.",
    # Bank & reconciliation
    "bank_statement_not_found": "Bank statement not found.",
    "bank_line_not_found": "Bank statement line not found.",
    "bank_rule_not_found": "Bank rule not found.",
    "invalid_bank_statement": (
        "Could not read the bank statement file. Verify it is a valid camt.053 XML file."
    ),
    "unbalanced_bank_statement": (
        "The bank statement opening balance, transactions, and closing balance do not add up."
    ),
    "unsupported_statement_currency": "Unsupported bank statement currency.",
    "unknown_statement_account": (
        "The bank account in this statement is not registered under Company settings."
    ),
    "bank_match_mismatch": (
        "The selected bank line and voucher/invoice amounts or accounts do not match."
    ),
    "invalid_bank_rule": "Invalid bank rule configuration.",
    "bank_rule_not_matched": "This bank rule does not match the selected bank line.",
    "bank_statement_conflict": "This bank statement has already been imported.",
    "bank_line_already_matched": "This bank statement line is already matched.",
    "voucher_already_matched": "This voucher is already matched to another bank line.",
    # Chart of accounts & dimensions
    "account_not_found": "Account not found in the chart of accounts.",
    "duplicate_account": "An account with this number already exists.",
    "account_in_use": "This account is in use and cannot be deleted.",
    "inactive_account": "This account is deactivated. Activate it in the chart of accounts first.",
    "invalid_account_number": "Invalid account number (must be 4 digits per NS 4102).",
    "invalid_grouping": "Invalid SAF-T / tax return grouping code.",
    "tax_code_not_allowed": "This VAT code cannot be used for this company on the given date.",
    "invalid_vat_period": "Invalid VAT period configuration.",
    "invalid_composite_entry": "Invalid multi-line entry.",
    "segment_not_enabled": "This industry add-on is not enabled for the company.",
    "dimension_not_found": "Department or project dimension not found.",
    "duplicate_dimension": "A dimension with this code already exists.",
    "dimension_in_use": "This dimension is used on posted vouchers and cannot be deleted.",
    "inactive_dimension": "This dimension is deactivated.",
    "invalid_dimension": "Invalid department or project dimension.",
    # Analyse
    "unknown_dataset": "Unknown analysis dataset.",
    "analysis_run_not_found": "Analysis run not found.",
    "analysis_report_not_found": "Analysis report not found.",
    "invalid_analysis_period": "Invalid analysis period.",
    "analyse": "Could not run the requested analysis.",
    # Invoicing, products & quotes
    "invoice_not_found": "Invoice not found.",
    "ehf_not_available": "EHF XML is not available for this document.",
    "invoice_not_draft": (
        "Only draft invoices can be edited or deleted. Issued invoices must be credited."
    ),
    "already_credited": "This invoice has already been credited in full.",
    "not_creditable": "Only issued sales invoices can be credited.",
    "invalid_invoice_date": "Invalid invoice date.",
    "invoice_date_change_not_allowed": (
        "The invoice date cannot be changed for this document in its current state."
    ),
    "not_payable": "Payments can only be recorded against open issued invoices.",
    "payment_exceeds_outstanding": "The payment amount exceeds the remaining unpaid balance.",
    "payment_in_future": "The payment date cannot be in the future.",
    "reminder_not_found": "Payment reminder not found.",
    "reminder_not_allowed": (
        "A payment reminder cannot be issued for this invoice in its current state."
    ),
    "invalid_reminder": "Invalid payment reminder fee, interest, or due date.",
    "invoice_not_writable_off": (
        "This invoice cannot be written off as bad debt in its current state."
    ),
    "invalid_write_off": "Invalid bad-debt write-off data.",
    "invoice_not_compliant": (
        "The invoice does not meet Norwegian bookkeeping requirements (§ 5-1). Review the listed "
        "findings."
    ),
    "invalid_line": "Invalid invoice line item.",
    "invalid_discount": "Invalid discount amount or percentage.",
    "invalid_language": "Unsupported document language. Choose 'nb' (Norwegian) or 'en' (English).",
    "credit_exceeds_invoice": (
        "The credit note amount exceeds the remaining creditable balance on the invoice."
    ),
    "logo_not_found": "No company logo is uploaded.",
    "invalid_logo": "Invalid logo image. Upload a valid PNG, JPEG, or WebP file.",
    "recurring_invoice_not_found": "Recurring invoice template not found.",
    "invalid_recurring_invoice": "Invalid recurring invoice configuration.",
    "not_a_customer": "The selected party is not registered as a customer.",
    "unsupported_currency": "Unsupported currency code.",
    "invalid_exchange_rate": "Invalid exchange rate (must be a positive number).",
    "exchange_rate_unavailable": (
        "Could not fetch the exchange rate from Norges Bank right now. Enter a rate manually or "
        "try again."
    ),
    "not_refundable": "Only issued credit notes with an open balance can be refunded.",
    "refund_exceeds_credit_note": "The refund amount exceeds the remaining credit note balance.",
    "unsupported_sales_tax_code": "This VAT code is not valid for sales invoices.",
    "product_not_found": "Product not found.",
    "duplicate_product": "A product with this product number already exists.",
    "invalid_product": "Invalid product details.",
    "quote_not_found": "Quote or order confirmation not found.",
    "quote_not_editable": "This quote can no longer be edited.",
    "quote_not_deletable": "This quote cannot be deleted in its current state.",
    "quote_already_invoiced": "This quote has already been converted into an invoice.",
    "invalid_quote_transition": "Invalid status transition for this quote.",
    "invalid_quote": "Invalid quote data.",
    # Supplier invoices & approvals
    "supplier_invoice_not_found": "Supplier invoice not found.",
    "not_a_supplier": "The selected party is not registered as a supplier.",
    "invalid_supplier_invoice": "Invalid supplier invoice data.",
    "supplier_invoice_not_payable": (
        "This supplier invoice cannot be marked paid in its current state."
    ),
    "supplier_invoice_already_reversed": "This supplier invoice has already been reversed.",
    "supplier_invoice_has_payments": (
        "This supplier invoice has recorded payments and cannot be reversed directly."
    ),
    "supplier_prepayment_not_found": "Supplier prepayment not found.",
    "supplier_prepayment_application_not_found": "Supplier prepayment application not found.",
    "invalid_supplier_prepayment": "Invalid supplier prepayment data.",
    "prepayment_supplier_mismatch": (
        "The prepayment belongs to a different supplier than the invoice."
    ),
    "prepayment_exceeds_remaining": (
        "The applied amount exceeds the remaining prepayment or invoice balance."
    ),
    "prepayment_already_reversed": "This supplier prepayment has already been reversed.",
    "prepayment_has_applications": (
        "Reverse prepayment applications before reversing the prepayment itself."
    ),
    "prepayment_application_already_reversed": (
        "This prepayment application has already been reversed."
    ),
    "approval_rule_not_found": "Purchase approval rule not found.",
    "approval_request_not_found": "Purchase approval request not found.",
    "invalid_approval": "Invalid purchase approval data.",
    "approval_conflict": "This approval request cannot be changed in its current state.",
    "approval_forbidden": "You are not authorized to approve or reject this request.",
    "already_approved_by_user": (
        "You have already approved step 1. A different person must complete step 2."
    ),
    "approval_required_before_payment": (
        "This invoice requires purchase approval before it can be paid."
    ),
    # VAT, Tax, SAF-T, Year-end
    "filing_not_found": "VAT return filing not found.",
    "adjustment_not_found": "VAT adjustment record not found.",
    "invalid_adjustment": "Invalid VAT adjustment data.",
    "invalid_period": "Invalid VAT period.",
    "unsupported_category": "Unsupported VAT return category.",
    "melding_not_buildable": "The VAT return could not be built from the current ledger entries.",
    "confirmation_required": "Confirm the filing details before submitting.",
    "not_vat_registered": "This company is not VAT-registered for the selected period.",
    "period_not_over": "This VAT period has not ended yet.",
    "filing_not_submittable": "This filing is not in a submittable state.",
    "melding_changed": "The ledger changed after validation. Re-validate before submitting.",
    "nothing_new_to_file": "There are no changes to file compared to the previous submission.",
    "submission_failed": "Skatteetaten or Altinn rejected or could not process the submission.",
    "skattemelding_filing_not_found": "Tax return filing not found.",
    "skattemelding_year_not_supported": (
        "Tax return filing is not supported for the requested year."
    ),
    "skattemelding_confirmation_required": "Confirm the tax return details before submitting.",
    "skattemelding_answer_required": (
        "Answer all required tax return questions before validating or submitting."
    ),
    "skattemelding_not_available": (
        "The prefilled tax return is not available from Skatteetaten yet."
    ),
    "skattemelding_not_ready": (
        "The tax return is not ready for submission. Resolve any blocking findings first."
    ),
    "skattemelding_not_submittable": "This tax return cannot be submitted in its current state.",
    "skattemelding_changed": (
        "The books changed after validation. Re-validate the tax return before submitting."
    ),
    "saft_year_not_found": "No accounting data found for the requested SAF-T year.",
    "unsupported_saft_version": "Unsupported SAF-T version.",
    "saft_import": "Could not read or validate the SAF-T file.",
    "import_not_found": "Import job not found.",
    "imported_document_not_found": "Imported document not found.",
    "import_busy": "Another import is already in progress for this company.",
    "import_not_postable": "This import has blocking issues and cannot be posted yet.",
    "financial_year_not_found": "Financial year not found.",
    "opening_balance_not_allowed": "An opening balance cannot be posted for this financial year.",
    "opening_balance_exists": "An opening balance already exists for this financial year.",
    "no_opening_balance": "No opening balance exists for this financial year.",
    "year_not_reopenable": "This financial year cannot be reopened.",
    "cannot_reverse_here": "This voucher cannot be reversed from here.",
    "winding_up_conflict": "Winding-up date conflict for this company.",
    "invalid_opening_balance": "The opening balance does not balance or contains invalid lines.",
    "year_not_closable": (
        "This financial year cannot be closed yet. Check the closing review findings."
    ),
    "invalid_manual_voucher": "The manual voucher does not balance or contains invalid lines.",
    "invalid_saldobalanse": "Could not parse the trial balance file.",
    "reopening_reason_required": "A written reason is required to reopen a closed financial year.",
    "invalid_winding_up_date": "Invalid winding-up date.",
    "farm_list_conflict": "Conflict in agricultural inventory or private withdrawal records.",
    "farm_list_invalid": "Invalid agricultural inventory or private withdrawal data.",
    "invalid_farm_tax_card": "Invalid agricultural tax card data.",
    # Budgets, assets, accruals, loans, travel
    "budget_not_found": "Budget not found.",
    "invalid_budget": "Invalid budget data.",
    "no_prior_year_data": "No prior-year actuals are available to copy from.",
    "fixed_asset_not_found": "Fixed asset not found.",
    "accounting_event_not_found": "Fixed asset event not found.",
    "invalid_fixed_asset": "Invalid fixed asset data.",
    "invalid_opening_saldo": "Invalid opening balance group value.",
    "depreciation_not_postable": "Depreciation cannot be posted due to blocking findings.",
    "register_year_closed": "This financial year is closed in the fixed asset register.",
    "depreciation_exists": "Depreciation has already been posted for this period.",
    "no_depreciation": "No posted depreciation found to reverse.",
    "later_year_depreciated": (
        "A later year has already been depreciated. Reverse the later year first."
    ),
    "accrual_schedule_not_found": "Accrual schedule not found.",
    "invalid_accrual": "Invalid accrual schedule data.",
    "accrual_nothing_to_post": "No unposted accrual periods are ready to post.",
    "accrual_not_cancellable": "This accrual schedule cannot be cancelled in its current state.",
    "accrual_nothing_to_reverse": "No posted accrual entries found to reverse.",
    "loan_not_found": "Loan not found.",
    "loan_event_not_found": "Loan event not found.",
    "dividend_not_found": "Dividend resolution not found.",
    "dividend_payout_not_found": "Dividend payout not found.",
    "loan_state": "This loan cannot be modified in its current state.",
    "dividend_state": "This dividend resolution cannot be modified in its current state.",
    "invalid_loan_data": "Invalid loan or dividend data.",
    "travel_claim_not_found": "Travel or expense claim not found.",
    "invalid_travel_claim": "Invalid travel or expense claim data.",
    "unsupported_rate_year": (
        "Statutory Norwegian travel per-diem rates are not available for the selected year."
    ),
    "enk_diett_not_allowed": "Per-diem allowance is not deductible for sole proprietorships (ENK).",
    "enk_km_cap_exceeded": (
        "Sole proprietorship (ENK) mileage log exceeds the 6,000 km annual business cap."
    ),
    "claim_not_editable": "This expense claim can no longer be edited.",
    "claim_not_deletable": "This expense claim cannot be deleted in its current state.",
    "claim_not_approvable": "This expense claim cannot be approved in its current state.",
    "claim_not_bookable": "This expense claim cannot be booked in its current state.",
    "claim_not_payable": "This expense claim cannot be marked paid in its current state.",
    "claim_not_reversible": "This expense claim cannot be reversed in its current state.",
    # Brreg, Mottatt, KI
    "unit_not_found": "Organisation number not found in Brønnøysundregistrene (Enhetsregisteret).",
    "unit_deleted": "This organisation has been deleted from Brønnøysundregistrene.",
    "register_unavailable": (
        "Could not reach Brønnøysundregistrene right now. Please try again shortly."
    ),
    "inbox_not_available": "Email invoice intake is not enabled in this deployment.",
    "invalid_webhook_signature": "Invalid webhook signature.",
    "inbound_email_rate_limited": "Inbound email rate limit exceeded.",
    "invalid_inbound_email": "Invalid inbound email message.",
    "invalid_allowed_sender": "Invalid allowed sender address or domain.",
    "mail_document_not_found": "Incoming email document not found.",
    "mail_document_already_booked": "This incoming email document has already been booked.",
    "mail_document_dismissed": "This incoming email document has already been dismissed.",
    "mail_document_invalid": "Invalid booking data for this email document.",
    "ki_plan_not_found": "AI plan not found.",
    "ki_payment_not_found": "AI plan payment not found.",
    "ki_subscription_not_found": "AI subscription not found.",
    "ki_invoice_not_found": "AI subscription invoice not found.",
    "ki_chat_thread_not_found": "AI chat conversation not found.",
    "ki_purchase_not_available": "AI plan purchases are not configured in this deployment.",
    "ki_billing_not_configured": "AI subscription billing is not configured in this deployment.",
    "ki_backend_not_available": (
        "Custom AI backend encryption is not configured in this deployment."
    ),
    "invalid_ki_backend_url": "Invalid custom AI backend URL (must be HTTPS).",
    "invalid_ki_backend_config": "Invalid custom AI backend configuration.",
    "ki_backend_privacy_consent_required": (
        "You must accept privacy and EEA responsibility before enabling a custom AI backend."
    ),
    "ki_terms_acceptance_required": (
        "You must accept the subscription terms before activating an AI plan."
    ),
    "ki_turned_off": "AI is turned off for this company. Enable AI under Company settings first.",
    "ki_payment_provider": (
        "Could not reach the payment provider (Mollie). Please try again shortly."
    ),
    "ki_model_unavailable": "The AI model did not respond right now. Please try again shortly.",
    # Altinn, Aksjonaer, Aarsregnskap
    "system_user_not_available": (
        "Altinn 3 system user integration is not configured in this deployment."
    ),
    "system_user_request_not_found": "Altinn 3 system user request not found.",
    "system_user_not_approved": "The Altinn 3 system user has not been approved in Altinn yet.",
    "invalid_system_user_resource": "Invalid Altinn 3 system user resource.",
    "system_user_remote": "Could not reach Altinn 3 right now. Please try again shortly.",
    "dialog_not_found": "Altinn dialog not found.",
    "invalid_dialog_query": "Invalid Altinn dialog query.",
    "dialogporten_remote": (
        "Could not reach Altinn Dialogporten right now. Please try again shortly."
    ),
    "invalid_krav_period": "Invalid tax claims period.",
    "client_delegations_scope_missing": (
        "Altinn client delegation scope is not available on this login."
    ),
    "share_class_not_found": "Share class not found.",
    "shareholder_not_found": "Shareholder not found.",
    "share_event_not_found": "Share event not found.",
    "aksjonaer_filing_not_found": "Shareholder register return (RF-1086) not found.",
    "aksjonaer_document_not_found": "Shareholder register document not found.",
    "duplicate_share_class": "A share class with this name already exists.",
    "share_class_in_use": "This share class has shareholders or events and cannot be deleted.",
    "shareholder_in_use": "This shareholder has recorded share events and cannot be deleted.",
    "aksjonaer_not_ready": "The shareholder register return (RF-1086) has blocking issues.",
    "aksjonaer_prefill_not_found": "No prefilled RF-1086 data found from Skatteetaten.",
    "invalid_aksjonaer_data": "Invalid shareholder register data.",
    "aksjonaer_confirmation_required": "Confirm the RF-1086 details before submitting.",
    "aksjonaer_submission_not_available": (
        "RF-1086 submission is not configured in this deployment."
    ),
    "aksjonaer_remote": "Could not reach Skatteetaten RF-1086 service right now.",
    "aarsregnskap_filing_not_found": "Annual accounts filing (RR-0002) not found.",
    "aarsregnskap_document_not_found": "Annual accounts document not found.",
    "aarsregnskap_not_ready": (
        "The annual accounts have blocking issues and are not ready for submission."
    ),
    "aarsregnskap_changed": (
        "The books changed after preparing the annual accounts. Regenerate before submitting."
    ),
    "aarsregnskap_not_submittable": (
        "This annual accounts filing cannot be submitted in its current state."
    ),
    "invalid_aarsregnskap_data": "Invalid annual accounts data.",
    "aarsregnskap_confirmation_required": "Confirm the annual accounts before submitting.",
    "aarsregnskap_submission_not_available": (
        "Annual accounts submission is not configured in this deployment."
    ),
    "aarsregnskap_remote": "Could not reach Regnskapsregisteret / Altinn right now.",
    # Timer, Webhooks, Payroll, Oppgjor, Securities, Absence
    "project_not_found": "Project not found.",
    "time_entry_not_found": "Time entry not found.",
    "rebill_expense_not_found": "Rebillable expense not found.",
    "duplicate_project_code": "A project with this code already exists.",
    "project_in_use": "This project has recorded time entries or expenses and cannot be deleted.",
    "project_inactive": "This project is inactive.",
    "entry_already_invoiced": "This time entry has already been invoiced.",
    "expense_already_invoiced": "This expense has already been invoiced.",
    "nothing_to_invoice": "There are no unbilled hours or expenses to invoice.",
    "project_customer_required": "Assign a customer to this project before generating an invoice.",
    "invalid_timer_data": "Invalid time tracking or project data.",
    "webhook_not_found": "Webhook endpoint not found.",
    "webhook_not_available": "Outbound webhooks are not configured in this deployment.",
    "invalid_webhook_url": "Invalid webhook URL (must be a public HTTPS URL).",
    "invalid_webhook_events": "Invalid webhook event selection.",
    "invalid_webhook_data": "Invalid webhook configuration.",
    "employee_not_found": "Employee not found.",
    "employment_not_found": "Employment record not found.",
    "payroll_run_not_found": "Payroll run not found.",
    "payslip_not_found": "Payslip not found.",
    "nav_refund_not_found": "NAV refund claim not found.",
    "amelding_not_found": "A-melding submission not found.",
    "duplicate_employee": "An employee with these details already exists.",
    "payroll_run_state": "This payroll run cannot be modified in its current state.",
    "payroll_run_conflict": "A payroll run conflict occurred for this period.",
    "nav_refund_state": "This NAV refund cannot be modified in its current state.",
    "amelding_not_ready": (
        "The A-melding is not ready for submission. Resolve any blocking findings first."
    ),
    "invalid_payroll_data": "Invalid payroll data.",
    "invalid_amelding_data": "Invalid A-melding data.",
    "skattekort_remote": (
        "Could not fetch electronic tax cards (skattekort) from Skatteetaten right now."
    ),
    "amelding_remote": "Could not reach Skatteetaten A-melding service right now.",
    "payroll_pii_not_available": "Payroll PII encryption key is not configured in this deployment.",
    "skattekort_not_available": (
        "Electronic tax card (skattekort) fetching is not configured in this deployment."
    ),
    "amelding_not_available": "A-melding submission is not configured in this deployment.",
    "oppgjor": "Could not process the payment settlement or Z-report.",
    "invalid_oppgjor": "Invalid settlement or Z-report data.",
    "unsupported_settlement_format": "Unsupported settlement CSV format.",
    "unbalanced_z_report": "The daily cash Z-report does not balance.",
    "owned_security_not_found": "Security holding not found.",
    "formue_valuation_not_found": "Wealth valuation not found.",
    "invalid_owned_security": "Invalid security holding data.",
    "invalid_formue_valuation": "Invalid wealth valuation data.",
    "skattemelding_attachment_not_found": "Tax return attachment not found.",
    "skattemelding_attachment_invalid": "Invalid tax return attachment.",
    "skattemelding_validation_job_not_found": "Tax return validation job not found.",
    "absence_not_found": "Absence record not found.",
    "inntektsmelding_not_found": "NAV income report (Inntektsmelding) draft not found.",
    "absence_overlap": "This absence overlaps with an existing absence record.",
    "absence_state": "This absence record cannot be modified in its current state.",
    "invalid_absence_data": "Invalid absence or leave data.",
    "request_too_large": "The request body exceeds the maximum allowed size.",
    "open_banking_not_configured": (
        "Open Banking / PSD2 credentials are not configured in this deployment."
    ),
    "open_banking_remote": "Could not reach the Open Banking / PSD2 provider right now.",
    "open_banking_not_found": "Open Banking resource not found.",
    "open_banking_plan_required": (
        "Automatic PSD2 bank integration requires a paid subscription plan in production. "
        "Manual camt.053, OCR/camt.054, and pain.001 exports remain free."
    ),
    "open_banking_onboarding_required": (
        "Complete ZTL company onboarding (status Accepted) before continuing."
    ),
    "open_banking_consent_required": (
        "An active (VALID) bank consent is required before accessing accounts or paying."
    ),
    "open_banking_conflict": (
        "This Open Banking resource cannot perform that action in its current state."
    ),
    "invoice_extra_attachment_not_found": "Invoice attachment not found.",
    "invalid_invoice_attachment": "Invalid invoice attachment.",
    "locked_ehf_attachment": (
        "This attachment is embedded in the issued EHF invoice and cannot be deleted."
    ),
    "invalid_number_series": "Invalid invoice number series configuration.",
    "number_series_conflict": (
        "The invoice number series cannot move backwards or reuse an already-issued number."
    ),
    # Passkeys, 2FA policy & email verification
    "email_verification_required": (
        "Confirm your email address first (via the link in the email from Myntos) before "
        "performing this action."
    ),
    "two_factor_required": (
        "This company requires two-factor authentication (TOTP, passkey, or BankID) before "
        "you can open the books. Set up 2FA under 'Your account'."
    ),
    "passkey_not_found": "Active passkey not found on your account.",
    "passkey_challenge": "The passkey challenge is invalid, expired, or has already been used.",
    "invalid_passkey_payload": "Invalid or malformed WebAuthn passkey payload.",
    "passkey_verification": "Passkey verification failed. Please try again.",
    "passkey_limit": (
        "Your account already has the maximum number of active passkeys. "
        "Remove an existing passkey before adding a new one."
    ),
    "duplicate_passkey": "This passkey is already registered.",
    # OAuth 2.1, Remote MCP & developer sandboxes
    "o_auth_client_not_found": "Active OAuth client not found.",
    "invalid_o_auth_request": (
        "Invalid OAuth 2.1 request parameters, redirect URI, or PKCE challenge."
    ),
    "invalid_auth_code": "The authorization code is invalid, expired, or has already been used.",
    "invalid_pkce_verifier": (
        "PKCE S256 code_verifier does not match the authorized code_challenge."
    ),
    "sandbox_not_found": "Sandbox company not found.",
    "sandbox_limit": (
        "You have reached the maximum number of active developer sandbox companies. "
        "Reset or delete an existing sandbox first."
    ),
    "invalid_sandbox_request": "Invalid developer sandbox template or request parameters.",
    # Accounting bureau (Byrå)
    "aml_check_not_found": "AML/KYC assessment not found for this company.",
    "engagement_letter_not_found": "Engagement letter not found for this company.",
    "checklist_not_found": "Quality-control checklist not found for this company.",
    "checklist_item_not_found": "Checklist item not found.",
    "voucher_comment_not_found": "Voucher comment not found for this company.",
    "invalid_byraa_data": "Invalid accounting bureau workspace data.",
    # Status page, cash-flow import & prior-year tax return import
    "status_incident_not_found": "Status incident not found.",
    "invalid_status_incident": "Invalid status incident fields.",
    "invalid_cash_flow_import": (
        "Could not import the cash-flow spreadsheet. Check that the file is not empty, "
        "oversized, or missing required columns."
    ),
    "invalid_skattemelding_import": (
        "Could not import the prior-year tax return or business specification file."
    ),
    # Concrete domain error subclasses across modules
    "active_clock_exists": "An active timer is already running. Stop it before starting a new one.",
    "active_clock_not_found": "No active timer is currently running for this company.",
    "agent_key_stopped": "This API key has been revoked, expired, or stopped.",
    "integration_key_stopped": "This integration key has been stopped or is no longer valid.",
    "connection_key_expired": "This connection key has expired.",
    "connection_key_spent": "This connection key has already been exchanged once.",
    "refresh_token_reused": (
        "This refresh token was already used. The key has been stopped for security."
    ),
    "email_belongs_to_bankid_account": (
        "This email address belongs to an account that signs in exclusively with BankID."
    ),
    "association_member_not_found": "Association member not found.",
    "donor_gift_not_found": "Donor gift record not found.",
    "duplicate_member_number": "A member with this member number already exists.",
    "invalid_forening_data": "Invalid association member, gift, dues, or VAT compensation data.",
    "autopost_disabled": (
        "Automatic posting is disabled for this company and must be enabled first."
    ),
    "autopost_rule_not_found": "Supplier coding rule not found.",
    "invalid_autopost_rule": "Invalid supplier coding rule configuration.",
    "invalid_autopost_settings": "Invalid automatic posting settings.",
    "corporate_card_not_found": "Corporate card not found.",
    "card_transaction_not_found": "Corporate card transaction not found.",
    "card_transaction_state": (
        "This corporate card or transaction cannot perform that action in its current state."
    ),
    "invalid_card_statement": "Could not parse the uploaded corporate card CSV statement.",
    "invalid_corporate_card": "Invalid corporate card configuration or booking payload.",
    "climate_override_not_found": "Climate activity override not found.",
    "invalid_climate_data": "Invalid climate accounting scope, unit, quantity, or CO2e value.",
    "contract_not_found": "Contract not found.",
    "property_lease_not_found": "Property lease not found.",
    "control_checklist_not_found": "Control or HSE checklist not found.",
    "control_checklist_item_not_found": "Control checklist item not found.",
    "invalid_avtaler_data": "Invalid contract, lease, CPI adjustment, or checklist data.",
    "crm_contact_not_found": "CRM contact person not found.",
    "crm_deal_not_found": "CRM deal not found.",
    "crm_activity_not_found": "CRM activity not found.",
    "invalid_crm_data": "Invalid CRM contact, deal, or activity data.",
    "customer_group_not_found": "Customer group not found.",
    "duplicate_customer_group": "A customer group with this name already exists.",
    "invalid_customer_group": "Invalid customer group or bulk invoicing request.",
    "invalid_auto_purring_plan": (
        "The automatic payment reminder plan violates Norwegian statutory reminder rules."
    ),
    "share_link_not_found": "Document share link not found.",
    "share_link_inactive": "This document share link has expired or been revoked.",
    "quote_response_not_allowed": (
        "This link cannot accept a quote decision in its current state."
    ),
    "invalid_portal_request": "Invalid document portal or email request.",
    "document_mail_not_configured": (
        "EEA-compliant document email is not configured in this deployment. Configure "
        "EEA_DOC_MAIL_SMTP_* or EEA_DOC_MAIL_HTTP_* in .env to send invoices, quotes, "
        "reminders, or payslips by email."
    ),
    "customs_declaration_not_found": "Customs declaration not found.",
    "customs_declaration_state": (
        "This customs declaration cannot be posted in its current status."
    ),
    "duplicate_customs_declaration": (
        "A customs declaration with this declaration number already exists."
    ),
    "invalid_customs_declaration": "Invalid customs declaration data or Tolletaten import file.",
    "fixed_asset_scope_not_found": "Fixed asset not found.",
    "invalid_fixed_asset_scope": "Invalid fixed asset industry or municipality scope values.",
    "invalid_fishing_settlement": "Invalid fishery settlement data or deductions.",
    "invalid_line_quantity": "Invalid voucher line quantity or unit.",
    "invalid_liquidation_data": "Invalid company liquidation case data or protocol type.",
    "invalid_migration_data": "Invalid migration file, ZIP archive, or starting invoice number.",
    "invalid_proportional_vat": "Invalid proportional input VAT parameters.",
    "invoice_start_number_conflict": (
        "The requested starting invoice number cannot move backwards past issued invoices."
    ),
    "duplicate_konsern_member": "This company is already a member of the group.",
    "konsern_group_not_found": "Company group not found.",
    "konsern_member_not_found": "Group member company not found.",
    "konsern_elimination_not_found": "Intercompany elimination entry not found.",
    "unauthorized_group_member": (
        "You lack read access to one or more member companies in this group."
    ),
    "invalid_konsern_data": "Invalid company group configuration or elimination data.",
    "duplicate_pay_code": "A custom pay code with this code already exists.",
    "pay_code_not_found": "Custom pay code not found.",
    "employee_benefit_not_found": "Employee benefit record not found.",
    "employee_deduction_not_found": "Employee deduction record not found.",
    "duplicate_warehouse": "A warehouse with this code already exists.",
    "warehouse_not_found": "Warehouse not found.",
    "warehouse_in_use": (
        "This warehouse has recorded stock movements or purchase orders and cannot be deleted."
    ),
    "insufficient_stock": "Insufficient stock in the warehouse for this transfer or issue.",
    "purchase_order_not_found": "Purchase order not found.",
    "purchase_order_state": "This purchase order cannot perform that action in its current status.",
    "invalid_lager_data": "Invalid warehouse, stock, purchase order, or stocktake data.",
    "hr_profile_not_found": "HR employee profile not found.",
    "hr_contract_not_found": "Employment contract not found.",
    "hr_contract_state": (
        "This employment contract cannot perform that action in its current state."
    ),
    "hr_checklist_item_not_found": "HR onboarding or offboarding checklist item not found.",
    "hr_certificate_not_found": "Certificate or training record not found.",
    "hr_equipment_not_found": "Equipment handover record not found.",
    "invalid_hr_data": "Invalid HR profile, contract, checklist, certificate, or equipment data.",
    "farm_year_not_open": "This financial year is closed or does not exist in this company.",
    "count_exists": "An inventory count already exists for this year.",
    "invalid_count": "The inventory count cannot be posted. Review the findings.",
    "no_count": "No inventory count exists for this year.",
    "uttak_exists": "A private withdrawal list already exists for this year.",
    "invalid_uttak": "The private withdrawal list cannot be posted. Review the findings.",
    "no_uttak": "No private withdrawal list exists for this year.",
    "mva": "Could not process the VAT return request.",
    "filed_elsewhere": "This VAT term is marked as filed from another program.",
    "not_filed_elsewhere": (
        "Only a term marked as filed from another program can have that status removed."
    ),
    "filed_lines_would_move": (
        "This change would move VAT entries into or out of a term that has already been filed."
    ),
    "invalid_filing_date": "Invalid filing date for the VAT term.",
    "invalid_naering_setup": "Invalid secondary VAT category configuration.",
    "unknown_naering": "This company does not file a VAT return for that category.",
    "manual_voucher_not_found": "Manual voucher not found.",
    "no_thumbnail": "No thumbnail is available for this document.",
    "milestone_exceeds_contract": (
        "The requested milestone invoice exceeds the remaining fixed-price contract value."
    ),
    "timesheet_period_not_found": "Timesheet period not found.",
    "timesheet_period_locked": (
        "Time entries in an approved or payroll-transferred period cannot be edited or deleted."
    ),
    "timesheet_already_transferred": (
        "This timesheet period or one of its entries has already been transferred to payroll."
    ),
    "timesheet_state": "This timesheet period cannot transition in its current state.",
    "work_shift_not_found": "Work shift not found.",
    "shift_swap_not_found": "Shift swap request not found.",
    "resource_allocation_not_found": "Resource allocation not found.",
    "shift_state": "This shift or swap request cannot perform that action in its current state.",
    "invalid_vaktplan_data": "Invalid work shift, swap request, or capacity allocation data.",
    "ocr_import_not_found": "OCR or camt.054 payment import not found.",
    "ocr_already_settled": "Every matchable payment in this OCR import has already been settled.",
    "invalid_ocr_file": "The uploaded file is not a valid Nets OCR Giro or camt.054 file.",
    "invalid_open_banking_request": (
        "Invalid Open Banking provider, redirect URL, bank, or payment data."
    ),
    "payment_batch_not_found": "Payment batch not found.",
    "payment_batch_state": "This payment batch cannot perform that action in its current status.",
    "invalid_payment_batch": "Invalid payment batch request or non-payable items.",
    "self_approval_forbidden": (
        "Two-person approval requires a different user than the one who created the payment batch."
    ),
    "invalid_pain002": (
        "The uploaded pain.002 status report is invalid or belongs to a different payment batch."
    ),
    "invalid_saft_file": "The uploaded file is not a readable SAF-T Financial XML file.",
    "saft_wrong_company": "This SAF-T file belongs to a different company.",
    "saft_wrong_year": "This SAF-T file covers a year that does not match the opening balance.",
    "saft_not_printout": (
        "This looks like a SAF-T XML file rather than a voucher printout. "
        "Upload it under SAF-T import."
    ),
    "invalid_printout": "The uploaded file is not a recognized voucher printout with attachments.",
    "printout_not_saft": (
        "This looks like a PDF voucher printout rather than a SAF-T file. "
        "Upload it under attachments."
    ),
    "printout_wrong_company": "This voucher printout belongs to a different company.",
    "invalid_voucher_import": "The vouchers in this file cannot be posted yet.",
    # KI & Analyse plugin error codes
    "chart_request": "Invalid chart request parameters.",
    "ki_revisor_not_available": "AI accounting review is not available right now.",
    "ki_chat_document_not_found": "AI chat document not found.",
    "ki_plan_required": "This feature requires an active AI plan.",
    "ki_subscription_required": "An active AI subscription is required for this action.",
    "ki_quota_exhausted": (
        "Your company's weekly AI quota is exhausted. "
        "Upgrade your plan or wait for the weekly reset."
    ),
    "ki_mail_not_available": (
        "Email connections for AI are not available in this deployment (encryption key missing)."
    ),
    "microsoft_mail_not_configured": (
        "Microsoft 365 / Outlook connection is not configured in this deployment yet."
    ),
    "ki_mailbox_not_found": "Connected mailbox not found.",
    "ki_mailbox_limit": "Maximum number of connected mailboxes reached for this company.",
    "ki_mailbox_duplicate": "This mailbox is already connected to this company.",
    "invalid_ki_mailbox_config": "Invalid mailbox connection configuration.",
    "ki_mail_privacy_consent_required": (
        "Confirm that this is a shared company mailbox and that you accept read-only AI access."
    ),
    "ki_mailbox_connection": (
        "Could not connect to the mailbox server. Check host, port, and credentials."
    ),
    "ki_mailbox_o_auth": (
        "Microsoft 365 OAuth sign-in failed or expired. Please try connecting again."
    ),
    "chat_action_not_found": "AI chat action proposal not found in this conversation.",
    "invalid_chat_action": "The proposed AI chat action is not valid.",
    "chat_action_already_executed": "This AI chat action proposal has already been executed.",
    "ki": "Could not complete the AI request.",
    "ki_mail": "Could not complete the AI mailbox request.",
    "internal_error": "Something went wrong on our end.",
}


def translate_error_detail(code: str, detail: str, *, language: Language) -> str:
    """Return an English error ``detail`` when ``language == 'en'``, else ``detail`` unchanged."""
    if language != "en":
        return detail
    stripped = detail.strip()
    if stripped in _EXACT_EN:
        return _EXACT_EN[stripped]
    for pattern, replacement in _PATTERNS_EN:
        if pattern.match(stripped):
            return pattern.sub(replacement, stripped)
    mapped = _BY_CODE_EN.get(code)
    if mapped is not None:
        return mapped
    return detail


def translate_http_detail(detail: object, *, language: Language) -> object:
    """Translate string ``HTTPException.detail`` values when ``language == 'en'``."""
    if language != "en" or not isinstance(detail, str):
        return detail
    stripped = detail.strip()
    if stripped in _EXACT_EN:
        return _EXACT_EN[stripped]
    for pattern, replacement in _PATTERNS_EN:
        if pattern.match(stripped):
            return pattern.sub(replacement, stripped)
    return detail
