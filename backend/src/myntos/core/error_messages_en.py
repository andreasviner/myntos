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
from collections.abc import Iterable

from myntos.core._error_messages_analyse_en import (
    ANALYSE_BY_CODE_EN,
    ANALYSE_EXACT_EN,
    ANALYSE_PATTERNS_EN,
)
from myntos.core._error_messages_domain_en import (
    DOMAIN_EXTRA_EXACT_EN,
    DOMAIN_EXTRA_PATTERNS_EN,
)
from myntos.core._error_messages_review_en import (
    REVIEW_EXTRA_EXACT_EN,
    REVIEW_EXTRA_PATTERNS_EN,
)
from myntos.core._error_messages_skatt_en import SKATT_EXACT_EN, SKATT_PATTERNS_EN
from myntos.core._error_messages_toll_en import (
    TOLL_BY_CODE_EN,
    TOLL_EXACT_EN,
    TOLL_PATTERNS_EN,
)
from myntos.core._error_messages_waves_en import (
    WAVES_BY_CODE_EN,
    WAVES_EXTRA_EXACT_EN,
    WAVES_EXTRA_PATTERNS_EN,
)
from myntos.core.findings_en import FINDINGS_EXACT_EN, FINDINGS_PATTERNS_EN
from myntos.core.i18n import Language, current_language
from myntos.core.i18n_audit import looks_like_untranslated_norwegian, report_untranslated_text

# Exact-string translations for the most common domain & HTTP messages.
_EXACT_EN: dict[str, str] = {
    "varigheten må være mellom 1 sekund og 24 timer": (
        "Duration must be between 1 second and 24 hours."
    ),
    (
        "skattemeldingsdokumenter for enkeltpersonforetak (ENK) inneholder "
        "fødselsnummer og kan bare lastes ned av et menneske i Myntos."
    ): (
        "Tax return documents for sole proprietorships (ENK) contain national "
        "identity numbers and can only be downloaded by a human in Myntos."
    ),
    (
        "agentnøkler for roller med regnskapstilgang må administreres under "
        "Innstillinger og Tilgang i Myntos, ikke fra ansatt- eller timelisteportalen."
    ): (
        "Agent keys for roles with accounting access must be managed under "
        "Settings and Access in Myntos, not from the employee or timesheet portal."
    ),
    "ZTL Payment krever bankvalg (bic) for å opprette PSD2-samtykke via ZTL V2.": (
        "ZTL Payment requires selecting a bank (bic) to create a PSD2 consent via ZTL V2."
    ),
    "Mottakeradressen er midlertidig sperret etter tidligere permanent retur (bounce).": (
        "The recipient address is temporarily suppressed after a previous permanent bounce."
    ),
    "Filen er for stor (maks 5 MB)": "The file is too large (max 5 MB).",
    "ZIP-filen er for stor (maks 100 MB)": "The ZIP file is too large (max 100 MB).",
    "varighet i minutter må være mellom 1 og 1440": (
        "Duration in minutes must be between 1 and 1440."
    ),
    "timer må være et gyldig tall": "Hours must be a valid number.",
    "timer kan ha høyst to desimaler": "Hours may have at most two decimal places.",
    "antall timer må være større enn 0 og høyst 24 per registrering": (
        "Hours must be greater than 0 and at most 24 per entry."
    ),
    "varighet må fylles ut (for eksempel 1:20 eller 1,5)": (
        "Duration is required (for example 1:20 or 1.5)."
    ),
    "ugyldig varighet. Bruk TT:MM (for eksempel 1:20) eller desimaltimer (for eksempel 1,5)": (
        "Invalid duration. Use HH:MM (for example 1:20) or decimal hours (for example 1.5)."
    ),
    "minutter i varighet (TT:MM) må være mellom 00 og 59": (
        "Minutes in duration (HH:MM) must be between 00 and 59."
    ),
    "varigheten må være større enn 0 og høyst 24 timer (24:00)": (
        "Duration must be greater than 0 and at most 24 hours (24:00)."
    ),
    "beregnet varighet overstiger 24 timer. Korriger sluttidspunkt eller pause": (
        "Calculated duration exceeds 24 hours. Adjust the end time or break."
    ),
    "oppgi bare en varighetsangivelse: enten hours, duration eller duration_minutes": (
        "Provide only one duration input: either hours, duration, or duration_minutes."
    ),
    "oppgi varighet (duration, duration_minutes eller hours) eller både start- og sluttidspunkt": (
        "Provide a duration (duration, duration_minutes, or hours) or both start and end times."
    ),
    "varigheten må være større enn null": "Duration must be greater than zero.",
    "oppgi enten entry_ids eller datointervall (date_from/date_to), ikke begge deler": (
        "Provide either entry_ids or a date range (date_from/date_to), not both."
    ),
    "sluttidspunkt må være etter starttidspunkt": "End time must be after start time.",
    "pause i minutter må være mellom 0 og 1440": "Break in minutes must be between 0 and 1440.",
    "pausen kan ikke være lengre enn eller lik arbeidstiden": (
        "The break cannot be longer than or equal to the worked time."
    ),
    "idempotency_key må være 1-128 synlige ASCII-tegn uten mellomrom (for eksempel en UUID).": (
        "idempotency_key must be 1-128 printable ASCII characters without spaces "
        "(for example a UUID)."
    ),
    (
        "Denne idempotency_key er allerede brukt med et annet innhold. "
        "Bruk en ny nøkkel for en ny registrering."
    ): (
        "This idempotency_key has already been used with different content. "
        "Use a new key for a new entry."
    ),
    "En forespørsel med denne idempotency_key behandles fortsatt. Vent litt og prøv igjen.": (
        "A request with this idempotency_key is still being processed. Wait a moment and try again."
    ),
    "fant ikke tilkoblingen for dette selskapet": "Connection not found for this company.",
    "fant ikke synkronisert oppgjør for dette selskapet": (
        "Synced settlement not found for this company."
    ),
    "et allerede bokført oppgjør kan ikke ignoreres (reverser bilaget i stedet)": (
        "An already booked settlement cannot be ignored (reverse the voucher instead)."
    ),
    "oppgjøret er allerede bokført": "This settlement has already been booked.",
    "status må være «active» eller «paused»": "Status must be 'active' or 'paused'.",
    "Shopify-domenet må være på formen «din-butikk.myshopify.com»": (
        "The Shopify domain must be in the format 'your-store.myshopify.com'."
    ),
    "ugyldig Shopify-butikknavn": "Invalid Shopify store name.",
    "Stripe API-nøkkel må starte med «rk_live_», «rk_test_», «sk_live_» eller «sk_test_»": (
        "Stripe API key must start with 'rk_live_', 'rk_test_', 'sk_live_', or 'sk_test_'."
    ),
    "Stripe avviste API-nøkkelen (sjekk nøkkel og lesetilgang)": (
        "Stripe rejected the API key (check the key and read permissions)."
    ),
    "Shopify avviste API-tokenet (sjekk domene og lesetilgang)": (
        "Shopify rejected the API token (check the domain and read scopes)."
    ),
    "WooCommerce avviste API-nøklene (sjekk Consumer key/secret)": (
        "WooCommerce rejected the API keys (check Consumer key and secret)."
    ),
    "Vipps MobilePay avviste nøklene (kontroller Client ID, Secret, Subscription Key og MSN)": (
        "Vipps MobilePay rejected the credentials "
        "(check Client ID, Secret, Subscription Key, and MSN)."
    ),
    "Klarna avviste API-brukernavn eller passord": (
        "Klarna rejected the API username or password."
    ),
    "Zettle avviste Client ID eller API-nøkkel": "Zettle rejected the Client ID or API key.",
    "SumUp avviste API-nøkkelen": "SumUp rejected the API key.",
    "Uventet feil ved bokføring. Prøv igjen eller bokfør manuelt.": (
        "Unexpected error while booking. Try again or book manually."
    ),
    "openai-apps-challenge er ikke konfigurert": "openai-apps-challenge is not configured",
    "Shopify OAuth-hemmelighet er ikke konfigurert": ("Shopify OAuth secret is not configured."),
    "Shopify callback mangler shop-parameter": "Shopify callback is missing the shop parameter.",
    "Shopify callback mangler HMAC-signatur": "Shopify callback is missing the HMAC signature.",
    "pain.002-filen er for stor": "The pain.002 file is too large.",
    "tollfilen er for stor": "The customs declaration file is too large.",
    (
        "Utbetalingen kom uten transaksjonsdetaljer (gebyrer kan mangle). "
        "Kjør synkronisering for full gebyrsplitt."
    ): (
        "The payout arrived without transaction details (fees may be missing). "
        "Run a sync for a full fee breakdown."
    ),
    (
        "Delvis refusjon på ordre med flere mva-satser mangler linjefordeling. "
        "Bekreft riktig mva-kode før bokføring."
    ): (
        "Partial refund on an order with multiple VAT rates lacks line breakdown. "
        "Confirm the correct VAT code before booking."
    ),
    (
        "Refusjon uten tilhørende salgsgrunnlag mangler mva-sats. "
        "Bekreft riktig mva-kode før bokføring."
    ): (
        "Refund without a matching sales basis has no VAT rate. "
        "Confirm the correct VAT code before booking."
    ),
    "WooCommerce refusjon (ukjent mva-sats)": "WooCommerce refund (unknown VAT rate)",
    "ugyldig Merchant Code (kun bokstaver, tall, bindestrek og understrek, maks 64 tegn)": (
        "Invalid Merchant Code (letters, digits, hyphen, and underscore only, max 64 characters)."
    ),
    "ugyldig dato i feltet «event_date»": "Invalid date in field 'event_date'.",
    "ugyldig valutakode i feltet «currency»": "Invalid currency code in field 'currency'.",
    "OAuth-forespørselen er ugyldig, utløpt eller allerede brukt": (
        "The OAuth request is invalid, expired, or already used."
    ),
    "OAuth-forespørselen ble ikke funnet": "OAuth request not found.",
    "innlogget bruker samsvarer ikke med den som startet OAuth-flyten": (
        "Signed-in user does not match the user who started the OAuth flow."
    ),
    "brukerkontoen er ikke aktiv": "User account is not active.",
    "Leverandøren oppgir ikke mva-fordeling for denne linjen. Bekreft mva-kode før bokføring.": (
        "The provider does not supply a VAT breakdown for this line. "
        "Confirm the VAT code before booking."
    ),
    (
        "Leverandøren oppgir ikke mva-fordeling. Velg mva-kode for salget "
        "(eller sett en standard mva-kode på tilkoblingen) før bokføring."
    ): (
        "The provider does not supply a VAT breakdown. Choose a VAT code for sales "
        "(or set a default VAT code on the connection) before booking."
    ),
    (
        "Linjen har 0 % mva for et mva-registrert selskap. "
        "Velg riktig mva-kode: 5 (fritatt), 6 (utenfor mva-loven) "
        "eller 52 (eksport), eller korriger satsen."
    ): (
        "This line has 0% VAT for a VAT-registered company. "
        "Choose the right VAT code: 5 (exempt), 6 (outside VAT Act), "
        "or 52 (export), or correct the rate."
    ),
    (
        "Linjen har 0 % mva for et mva-registrert selskap. "
        "Velg mva-kode 5 (fritatt), 6 (utenfor mva-loven) eller 52 (eksport) før bokføring."
    ): (
        "This line has 0% VAT for a VAT-registered company. "
        "Choose VAT code 5 (exempt), 6 (outside VAT Act), or 52 (export) before booking."
    ),
    "Oppgjøret inneholder ingen bokførbare beløp (minst to linjer kreves).": (
        "This settlement contains no bookable amounts (at least two lines are required)."
    ),
    "oppgjøret må gjennomgås før det kan bokføres": (
        "This settlement needs review before it can be booked."
    ),
    "tilkoblingen er satt på pause. Aktiver den igjen før du synkroniserer": (
        "This connection is paused. Re-activate it before syncing."
    ),
    "tilkoblingen mangler lagrede tilgangsnøkler. Legg inn nøkler på nytt under Tilkoblinger": (
        "This connection has no stored access keys. Re-enter credentials under Connections."
    ),
    "krypteringsnøkkel for lagring av tredjepartsnøkler er ikke konfigurert i produksjon": (
        "Encryption key for storing third-party credentials is not configured in production."
    ),
    "Stripe avviste OAuth-utvekslingen": "Stripe rejected the OAuth token exchange.",
    "Stripe returnerte ingen access_token": "Stripe did not return an access_token.",
    "Zettle avviste OAuth-utvekslingen": "Zettle rejected the OAuth token exchange.",
    "SumUp avviste OAuth-utvekslingen": "SumUp rejected the OAuth token exchange.",
    "SumUp returnerte ingen access_token": "SumUp did not return an access_token.",
    "e-posten ligger i søppelpost. Flytt den til Innboks før du bokfører den": (
        "This email is in Spam. Move it to Inbox before booking it."
    ),
    "e-posten ligger i søppelpost. Flytt den til Mottatt før du bokfører den": (
        "This email is in Spam. Move it to Received before booking it."
    ),
    "oppgi enten kategori (type_code) eller kontonummer (account_number)": (
        "Provide either a category (type_code) or an account number (account_number)."
    ),
    "oppgi beløp (gross_amount) når du ikke sender linjer (lines)": (
        "Provide an amount (gross_amount) when not sending lines (lines)."
    ),
    "oppgi enten linjer (lines) eller eksplisitt mva-beløp (vat_amount), ikke begge": (
        "Provide either composite lines (lines) or an explicit VAT amount (vat_amount), not both."
    ),
    (
        "eksplisitt mva-beløp (vat_amount) brukes bare ved kontantstrømbokføring, "
        "ikke leverandørfaktura på konto 2400. Bruk linjer (lines) for blandet mva"
    ): (
        "Explicit VAT amount (vat_amount) is only supported for cash-flow bookings, not "
        "supplier invoices on account 2400. Use composite lines (lines) for mixed VAT."
    ),
    "e-posten ligger allerede i søppelpost og slettes automatisk etter 30 dager": (
        "This email is already in Spam and will be deleted automatically after 30 days."
    ),
    "innbetaling på kundefordring må føres via bankkonto eller kontant, ikke kredittkort": (
        "An accounts receivable payment must be posted via bank account or cash, not credit card."
    ),
    (
        "oppgjør mot kundefordringer (1500) eller leverandørgjeld (2400) føres alltid "
        "uten mva (kode 0), fordi mva allerede er ført på fakturaen"
    ): (
        "Settlement against accounts receivable (1500) or accounts payable (2400) is always "
        "posted without VAT (code 0), because VAT was already booked on the invoice."
    ),
    (
        "oppgjør mot kundefordringer (1500) eller leverandørgjeld (2400) føres alltid "
        "uten mva (kode 0)"
    ): (
        "Settlement against accounts receivable (1500) or accounts payable (2400) is always "
        "posted without VAT (code 0)."
    ),
    "innboksen har mottatt for mange e-poster den siste timen. "
    "Prøv igjen senere, slå på midlertidig masseimport, eller last opp bilag direkte": (
        "The inbox has received too many emails in the last hour. "
        "Try again later, enable temporary bulk import, or upload documents directly."
    ),
    "for mange e-poster med vedlegg fra ukjente avsendere den siste timen. "
    "Godkjenn avsenderen, slå på midlertidig masseimport, "
    "eller last opp bilag direkte i Innboks": (
        "Too many emails with attachments from unknown senders in the last hour. "
        "Approve the sender, enable temporary bulk import, or upload documents directly in Inbox."
    ),
    "for mye ukjente vedlegg den siste timen. "
    "Godkjenn avsenderen, slå på midlertidig masseimport, "
    "eller last opp bilag direkte i Innboks": (
        "Too many unknown attachments in the last hour. "
        "Approve the sender, enable temporary bulk import, or upload documents directly in Inbox."
    ),
    "tilkoblingsnøkler kan bare inneholde vanlige ASCII-tegn uten linjeskift": (
        "Connection keys may only contain standard ASCII characters without line breaks."
    ),
    "Salgsstedsnummer (MSN) må bare bestå av sifre": (
        "Merchant Serial Number (MSN) must contain digits only."
    ),
    "Shopify webhook-domenet stemmer ikke med tilkoblingen": (
        "The Shopify webhook domain does not match the connection."
    ),
    "ugyldig utbetalingsdata i Stripe webhook": "Invalid payout data in Stripe webhook.",
    "SumUp returnerte ugyldig OAuth-svar": "SumUp returned an invalid OAuth response.",
    "finner ikke oppgjøret": "Could not find the settlement.",
    "ZIP-filen inneholder for mange XML-filer til å kunne leses av sikkerhetshensyn": (
        "The ZIP file contains too many XML files to read safely."
    ),
    "regnskapsdumpen tilhører et annet organisasjonsnummer enn dette selskapet": (
        "The accounting dump belongs to a different organisation number than this company."
    ),
    "redirect_uri har ugyldig portnummer": "redirect_uri has an invalid port number.",
    "masseimport må vare mellom 1 og 72 timer": ("Bulk import must last between 1 and 72 hours."),
    "denne e-postfakturaen har ingen lagret original .eml-fil": (
        "This email invoice does not have a stored original .eml file."
    ),
    "ugyldig KI-nivå for automatisk analyse. Gyldige valg er free, medium, thinking eller ultra": (
        "Invalid AI level for automatic analysis. "
        "Valid choices are free, medium, thinking, or ultra."
    ),
    "privatperson uten organisasjonsnummer kan ikke registreres i Merverdiavgiftsregisteret": (
        "Private individuals without an organisation number cannot register in "
        "Merverdiavgiftsregisteret."
    ),
    "ugyldig registreringsdato for mva": "Invalid VAT registration date.",
    "ugyldig standard leveringsmåte for faste fakturaer": (
        "Invalid default delivery channel for recurring invoices."
    ),
    "legg inn selskapets svaradresse (e-post) før du aktiverer faste fakturaer": (
        "Enter the company's reply-to email address before enabling recurring invoices."
    ),
    "legg til minst en bankkonto for selskapet før du aktiverer faste fakturaer": (
        "Add at least one bank account for the company before enabling recurring invoices."
    ),
    "velg minst en timeliste å godkjenne": "Select at least one timesheet to approve.",
    (
        "en API-nøkkel kan ikke endre den faste fakturaen mens en godkjenning for automatisk "
        "utsending eller kjøring venter på /godkjenning/"
    ): (
        "An API key cannot modify the recurring invoice while an approval for automatic "
        "sending or execution is pending on /godkjenning/."
    ),
    "for mange token-forespørsler fra denne tilkoblingen. Vent litt og prøv igjen.": (
        "Too many token requests from this connection. Please wait a moment and try again."
    ),
    (
        "fullfør oppsettet for faste fakturaer før du oppretter en fast faktura. "
        "Mangler: bankkonto for selskapet"
    ): (
        "Complete the recurring invoice setup before creating a recurring invoice. "
        "Missing: company bank account."
    ),
    (
        "fullfør oppsettet for faste fakturaer før du oppretter en fast faktura. "
        "Mangler: svaradresse (Svar til)"
    ): (
        "Complete the recurring invoice setup before creating a recurring invoice. "
        "Missing: reply-to email address (Reply-To)."
    ),
    (
        "fullfør oppsettet for faste fakturaer før du oppretter en fast faktura. "
        "Mangler: bekreftelse av standard leveringsmåte og eventuell blindkopi"
    ): (
        "Complete the recurring invoice setup before creating a recurring invoice. "
        "Missing: confirmation of default delivery channel and optional blind copy."
    ),
    (
        "fullfør oppsettet for faste fakturaer før du oppretter en fast faktura. "
        "Mangler: bankkonto for selskapet, svaradresse (Svar til)"
    ): (
        "Complete the recurring invoice setup before creating a recurring invoice. "
        "Missing: company bank account, reply-to email address (Reply-To)."
    ),
    (
        "fullfør oppsettet for faste fakturaer før du oppretter en fast faktura. "
        "Mangler: bankkonto for selskapet, bekreftelse av standard leveringsmåte "
        "og eventuell blindkopi"
    ): (
        "Complete the recurring invoice setup before creating a recurring invoice. "
        "Missing: company bank account, confirmation of default delivery channel "
        "and optional blind copy."
    ),
    (
        "fullfør oppsettet for faste fakturaer før du oppretter en fast faktura. "
        "Mangler: svaradresse (Svar til), bekreftelse av standard leveringsmåte "
        "og eventuell blindkopi"
    ): (
        "Complete the recurring invoice setup before creating a recurring invoice. "
        "Missing: reply-to email address (Reply-To), confirmation of default "
        "delivery channel and optional blind copy."
    ),
    (
        "fullfør oppsettet for faste fakturaer før du oppretter en fast faktura. "
        "Mangler: bankkonto for selskapet, svaradresse (Svar til), bekreftelse av "
        "standard leveringsmåte og eventuell blindkopi"
    ): (
        "Complete the recurring invoice setup before creating a recurring invoice. "
        "Missing: company bank account, reply-to email address (Reply-To), "
        "confirmation of default delivery channel and optional blind copy."
    ),
    "velg gyldig terminlengde: toMaaneder, maaned eller aar": (
        "Choose a valid VAT period length: toMaaneder, maaned, or aar."
    ),
    "kvartalsvis termin gjelder bare omvendt avgiftsplikt for uregistrerte virksomheter": (
        "Quarterly periods apply only to reverse-charge VAT returns for unregistered businesses."
    ),
    "velg meldingstype alminnelig eller primaernaering ved mva-registrering": (
        "Choose alminnelig or primaernaering as the VAT return category when registering."
    ),
    "tilbakegående avgiftsoppgjør gjelder alminnelig eller primærnærings-mva-melding, "
    "ikke omvendt avgiftsplikt": (
        "Retroactive input VAT deduction (§ 8-6) applies to ordinary or primary-sector "
        "VAT returns, not reverse-charge returns."
    ),
    "velg minst ett kjøp å føre tilbakegående avgiftsoppgjør for": (
        "Select at least one purchase for the retroactive input VAT deduction."
    ),
    "samme kjøpsbilag kan ikke tas med to ganger": (
        "The same purchase voucher cannot be included twice."
    ),
    "dette bilaget er allerede med i et tilbakegående avgiftsoppgjør": (
        "This voucher has already been included in a retroactive input VAT deduction."
    ),
    "et reversert bilag kan ikke inngå i oppgjøret": (
        "A reversed voucher cannot be included in the retroactive deduction."
    ),
    "finner ikke det tilbakegående avgiftsoppgjøret": (
        "Retroactive input VAT deduction voucher not found."
    ),
    "fra-linje og til-linje må være to ulike banklinjer på ulike bankkontoer": (
        "The source line and destination line must be two different bank lines on "
        "different accounts."
    ),
    "en av banklinjene i overføringen er allerede avstemt": (
        "One of the bank lines in the transfer is already reconciled."
    ),
    "fra-linjen må være en utbetaling (penger ut av kontoen)": (
        "The source line must be an outgoing movement (money leaving the account)."
    ),
    "til-linjen må være en innbetaling (penger inn på kontoen)": (
        "The destination line must be an incoming movement (money entering the account)."
    ),
    "intern overføring krever to ulike bankkontoer i selskapet": (
        "An internal transfer requires two different bank accounts belonging to the company."
    ),
    "banklinjene har ulike valutaer og kan ikke kobles som direkte intern overføring": (
        "The bank lines have different currencies and cannot be paired as a direct "
        "internal transfer."
    ),
    "beløpene på fra-linjen og til-linjen må være helt like på øret": (
        "The amounts on the outgoing and incoming lines must match to the exact øre."
    ),
    "finner ikke begge bankkontoene på selskapet": (
        "Could not find both bank accounts on this company."
    ),
    "velg minst ett par med overføringer som skal avstemmes": (
        "Select at least one transfer pair to reconcile."
    ),
    "samme banklinje kan ikke være med mer enn en gang i listen over overføringer": (
        "The same bank line cannot appear more than once in the transfer list."
    ),
    "en av banklinjene ble ikke gjenkjent som bankgebyr eller rente. "
    "Før den som vanlig bilag i stedet": (
        "One of the selected lines was not recognized as a bank fee or bank interest. "
        "Post it as a regular voucher instead."
    ),
    "en av banklinjene er allerede avstemt": (
        "One of the selected bank lines is already reconciled."
    ),
    "finner ikke en eller flere av banklinjene": (
        "One or more of the selected bank lines could not be found."
    ),
    "ikke innlogget": "Not signed in.",
    "innlogging med ID-porten er ikke satt opp for dette formålet": (
        "ID-porten sign-in is not configured for this purpose."
    ),
    "du har opprettet for mange forespørsler om Altinn-systembruker den siste timen. "
    "Vent litt og prøv igjen.": (
        "You have created too many Altinn system user requests in the last hour. "
        "Please wait a while and try again."
    ),
    "selskapet har opprettet for mange forespørsler om Altinn-systembruker den siste "
    "timen. Vent litt og prøv igjen.": (
        "This company has created too many Altinn system user requests in the last hour. "
        "Please wait a while and try again."
    ),
    "Forespørselen om systembruker i Altinn gjelder et annet organisasjonsnummer "
    "enn selskapet har nå. Opprett en ny forespørsel.": (
        "The Altinn system user request is for a different organisation number than the "
        "company currently has. Create a new request."
    ),
    "forespørselen kom fra et ukjent opphav": "The request came from an untrusted origin.",
    "fra ansatt- eller timelisteportalen kan du bare invitere med rollen Ansatt. "
    "Inviter andre roller under Innstillinger og Tilgang i Myntos.": (
        "From the employee or timesheets portal you can only invite people with the Employee "
        "role. Invite other roles under Settings and Access in Myntos."
    ),
    "fra ansatt- eller timelisteportalen kan du bare administrere invitasjoner "
    "med rollen Ansatt. Administrer andre roller under Innstillinger og Tilgang i Myntos.": (
        "From the employee or timesheets portal you can only manage invitations with the "
        "Employee role. Manage other roles under Settings and Access in Myntos."
    ),
    "agentnøkler for roller med regnskapstilgang må opprettes under "
    "Innstillinger og Tilgang i Myntos, ikke fra ansatt- eller timelisteportalen.": (
        "Agent keys for roles with accounting access must be created under Settings and Access "
        "in Myntos, not from the employee or timesheets portal."
    ),
    "direkte PSD2-banktilgang for agentnøkler må administreres i Myntos, "
    "ikke fra ansatt- eller timelisteportalen.": (
        "Direct PSD2 bank access for agent keys must be managed in Myntos, not from the "
        "employee or timesheets portal."
    ),
    "direkte lesetilgang til e-post i Innboks for agentnøkler må administreres i Myntos, "
    "ikke fra ansatt- eller timelisteportalen.": (
        "Direct Inbox email read access for agent keys must be managed in Myntos, not from the "
        "employee or timesheets portal."
    ),
    "sikkerhets- og varselinnstillinger må endres i Myntos, "
    "ikke fra ansatt- eller timelisteportalen.": (
        "Security and warning preferences must be changed in Myntos, not from the employee "
        "or timesheets portal."
    ),
    "ukjent innloggingsmetode": "Unknown sign-in method.",
    "denne installasjonen sender ikke e-post": "This deployment does not send email.",
    "finner ikke selskapet": "Company not found.",
    "velg minst en fil å laste opp til Innboks": "Choose at least one file to upload to Inbox.",
    "du kan laste opp høyst 10 filer samtidig til Innboks": (
        "You can upload at most 10 files at once to Inbox."
    ),
    "velg minst ett vedlegg for å føre bilag med vedlegg": (
        "Choose at least one attachment to post a voucher with receipts."
    ),
    "du kan legge ved høyst 10 filer samtidig": "You can attach at most 10 files at once.",
    "banklinjen er en utbetaling, mens en innkommende kreditnota gir penger inn": (
        "The bank line is an outgoing payment, while an incoming credit note represents money in."
    ),
    "banklinjen er en innbetaling, mens en innkommende leverandørfaktura gir penger ut": (
        "The bank line is an incoming payment, while an incoming supplier invoice "
        "represents money out."
    ),
    "ugyldig JSON i dimension_value_ids": "Invalid JSON in dimension_value_ids.",
    "dimension_value_ids må være en liste med heltall": (
        "dimension_value_ids must be a list of integers."
    ),
    "dimension_value_ids må inneholde heltall": "dimension_value_ids must contain integers.",
    "du kan velge høyst ni dimensjonsverdier": "You can select at most nine dimension values.",
    "Fant ikke selskapet.": "Company not found.",
    "Ugyldig enhets-ID (installation_id).": "Invalid device installation ID.",
    "Minst ett gyldig push-token (expo_push_token eller native_push_token) må oppgis.": (
        "At least one valid push token (expo_push_token or native_push_token) is required."
    ),
    "Ugyldig format på Expo push-token.": "Invalid Expo push token format.",
    "Ugyldig format på enhetstoken.": "Invalid native device push token format.",
    "Ugyldig påminnelsestidspunkt. Tillatte verdier er 48, 24, 6 og 0 timer.": (
        "Invalid reminder interval. Allowed values are 48, 24, 6, and 0 hours."
    ),
    "Ugyldig fristpåminnelse valgt.": "Invalid statutory deadline reminder stage selected.",
    "Ugyldig påminnelsessteg for ubetalte fakturaer.": (
        "Invalid unpaid invoice reminder stage selected."
    ),
    "For mange enhetsregistreringer for push-varsler. Vent litt og prøv igjen.": (
        "Too many push device registration requests. Please wait a moment and try again."
    ),
    "fremtidig banktilgang kan bare gis når du godkjenner en PSD2-forespørsel om bankdata": (
        "Ongoing bank access can only be granted when approving a PSD2 bank data request."
    ),
    "fremtidig e-postlesing kan bare gis når du godkjenner en forespørsel om å lese "
    "e-post i Innboks": (
        "Ongoing Inbox email read access can only be granted when approving a request to read "
        "emails in Inbox."
    ),
    "bare den som laget nøkkelen kan gi direkte PSD2-banktilgang": (
        "Only the person who created the API key can enable direct PSD2 bank access."
    ),
    "bare den som laget nøkkelen kan gi direkte lesetilgang til e-post i Innboks": (
        "Only the person who created the API key can enable direct Inbox email reading."
    ),
    "nøkkelen er stoppet eller utløpt, så direkte banktilgang kan ikke slås på": (
        "This API key is stopped or expired, so direct bank access cannot be turned on."
    ),
    "nøkkelen er stoppet eller utløpt, så direkte e-postlesing kan ikke slås på": (
        "This API key is stopped or expired, so direct Inbox email reading cannot be turned on."
    ),
    "kontoen logger allerede inn med BankID": "This account already signs in with BankID.",
    "Noe gikk galt hos oss.": "Something went wrong on our end.",
    "Det er ikke driftsnøkkelen.": "Invalid operator key.",
    "Tilbakemeldingen har ingen registrert e-postadresse.": (
        "This feedback item has no registered email address."
    ),
    "Skriv en melding før du sender e-post.": "Write a message before sending an email.",
    "Meldingen kan være høyst 5000 tegn.": "The message can be at most 5000 characters.",
    "Skriv en gyldig e-postadresse, eller la feltet stå tomt.": (
        "Enter a valid email address, or leave the field blank."
    ),
    "Det har kommet mange tilbakemeldinger den siste timen. Prøv igjen om en time.": (
        "Many feedback submissions have arrived in the last hour. Please try again in an hour."
    ),
    "Vi har mange tilbakemeldinger vi ikke har lest ennå, og tar ikke imot flere før vi "
    "har det. Prøv igjen om noen dager, eller skriv til kontakt@myntos.no.": (
        "We have many unread feedback submissions and cannot accept more until we catch up. "
        "Try again in a few days, or write to kontakt@myntos.no."
    ),
    "Finner ingen tilbakemelding med den referansen. Den kan være trukket tilbake, "
    "eller slettet etter at den var ferdig behandlet.": (
        "No feedback item was found with that reference. It may have been withdrawn, or "
        "deleted after it was closed."
    ),
    "Skjermbildet er tomt. Velg eller lim inn et bilde først.": (
        "The screenshot is empty. Choose or paste an image first."
    ),
    "Skjermbildet kan være høyst 5 MB.": "The screenshot can be at most 5 MB.",
    "Skjermbildet må være i PNG-, JPEG- eller WebP-format.": (
        "The screenshot must be in PNG, JPEG, or WebP format."
    ),
    "Skjermbildet kunne ikke behandles i tide. Prøv et mindre bilde.": (
        "The screenshot could not be processed in time. Try a smaller image."
    ),
    "Kunne ikke lese bildet. Bruk en gyldig PNG-, JPEG- eller WebP-fil.": (
        "Could not read the image. Use a valid PNG, JPEG, or WebP file."
    ),
    "Skjermbildet kunne ikke behandles. Prøv et annet bilde.": (
        "Could not process the screenshot. Try another image."
    ),
    "Skjermbilde kan bare legges til mens tilbakemeldingen fortsatt er ny.": (
        "A screenshot can only be attached while the feedback item is still new."
    ),
    "Tilbakemeldingen har ikke noe vedlagt skjermbilde.": (
        "This feedback item has no attached screenshot."
    ),
    "Finner ikke vedlagt skjermbilde.": "Attached screenshot not found.",
    "fant ikke driftsmeldingen": "Status incident not found.",
    "tittel på driftsmelding må være mellom 1 og 200 tegn": (
        "Incident title must be between 1 and 200 characters."
    ),
    "tekst på driftsmelding må være mellom 1 og 4000 tegn": (
        "Incident body must be between 1 and 4000 characters."
    ),
    "feil e-postadresse eller passord": "Incorrect email address or password.",
    "feil nåværende passord": "Incorrect current password.",
    "ugyldig eller utløpt innloggingskode": "Invalid or expired sign-in code.",
    "vi fikk ikke bekreftet innloggingen med Apple. Prøv igjen.": (
        "We could not verify your Sign in with Apple. Please try again."
    ),
    "innloggingen med Apple er allerede brukt. Prøv igjen.": (
        "This Apple sign-in has already been used. Please try again."
    ),
    "Apple delte ikke e-postadressen din. Prøv igjen og tillat deling av e-post.": (
        "Apple did not share your email address. Try again and allow sharing your email."
    ),
    "finner ikke den valgte ansatte i dette selskapet": (
        "The selected employee was not found in this company."
    ),
    "denne ansattprofilen er allerede koblet til en bruker": (
        "This employee profile is already linked to a user account."
    ),
    "ugyldig portalvalg for invitasjonen": "Invalid portal selection for the invitation.",
    "denne e-postadressen har allerede tilgang til selskapet": (
        "This email address already has access to the company."
    ),
    "invitasjonen er ugyldig eller utløpt": "This invitation is invalid or has expired.",
    "kontoen logger ikke inn med BankID, så det er ingenting å bytte fra": (
        "This account does not sign in with BankID, so there is nothing to switch from."
    ),
    "kontoen har ingen e-postadresse ennå. Legg inn e-postadressen din under «Din konto» først.": (
        "This account does not have an email address yet. "
        "Enter your email address under 'Your account' first."
    ),
    "e-postadressen er allerede bekreftet og kan ikke endres her": (
        "This email address is already verified and cannot be changed here."
    ),
    "bare BankID-kontoer med ubekreftet e-postadresse kan oppdatere adressen her": (
        "Only BankID accounts with an unconfirmed email address can update their address here."
    ),
    "det finnes allerede en konto med denne e-postadressen.": (
        "An account with this email address already exists."
    ),
    "det finnes ingen konto knyttet til denne innloggingen ennå. "
    "Logg inn med e-post og passord hvis du allerede har en konto.": (
        "No account is linked to this sign-in yet. "
        "Sign in with your email and password if you already have an account."
    ),
    "bare en konto i klasse 1 (eiendeler) eller 2 (gjeld, som en driftskreditt) kan være "
    "en bankkonto": (
        "Only an account in class 1 (assets) or class 2 (liabilities, such as a credit facility) "
        "can be marked as a bank account."
    ),
    "privatperson uten organisasjonsnummer skal ikke ha organisasjonsnummer. "
    "La feltet være tomt, eller opprett et vanlig foretak": (
        "A private individual profile must not have an organisation number. "
        "Leave the field blank, or set up a regular company instead."
    ),
    "organisasjonsnummer må være ni siffer": "Organisation number must be 9 digits.",
    "organisasjonsnummeret har feil kontrollsiffer": (
        "The organisation number has an invalid check digit."
    ),
    "oppgi enten organisasjonsnummer (orgnr) eller party_pk": (
        "Provide either an organisation number (orgnr) or party_pk."
    ),
    "et reverseringsbilag kan ikke reverseres på nytt": (
        "A reversal voucher cannot be reversed again."
    ),
    "valutakurs kan ha maksimalt 6 desimaler": "Exchange rate can have at most 6 decimal places.",
    "valutakurs kan ha maksimalt 8 desimaler": "Exchange rate can have at most 8 decimal places.",
    "valutakurs må være 1 for leverandørfakturaer i NOK": (
        "Exchange rate must be 1 for supplier invoices in NOK."
    ),
    "valutakurs kan bare oppgis for utenlandsk valuta": (
        "Exchange rate can only be specified for foreign currencies."
    ),
    "project_id må være et heltall": "project_id must be an integer.",
    "manglende lesetilgang til selskapet": "Missing read access to the company.",
    "logofilen er tom": "The logo file is empty.",
    "firmalogoen kan være maks 2 MB": "The company logo can be at most 2 MB.",
    "ugyldig størrelse på logo": "Invalid logo dimensions.",
    "kunne ikke lese bildestørrelse fra logo": "Could not read image dimensions from the logo.",
    "kunne ikke behandle logobildet i tide": "Could not process the logo image in time.",
    "filen er tom": "The file is empty.",
    "filtypen stemmer ikke med innholdet": "The file type does not match its content.",
    "last opp minst én fil eller skriv en beskrivelse": (
        "Upload at least one file or enter a description."
    ),
    "fikk ikke lest bilaget": "Could not read the document.",
    "filen inneholder binære data og kan ikke leses som tekst": (
        "The file contains binary data and cannot be read as text."
    ),
    "PDF-en er passordbeskyttet og kan ikke leses.": (
        "The PDF is password-protected and cannot be read."
    ),
    "vi tar imot PDF, PNG, JPEG, WebP, GIF, HEIC, TXT, MD, CSV, JSON og XML": (
        "Supported file types are PDF, PNG, JPEG, WebP, GIF, HEIC, TXT, MD, CSV, JSON, and XML."
    ),
    "en annen import av den samme kontoen ble lagret samtidig. Prøv igjen": (
        "Another import for the same bank account was saved at the same time. Please try again."
    ),
    "ingen åpne kundefakturaer matcher KID-betalingene i denne OCR-filen": (
        "No open customer invoices match the KID payments in this OCR file."
    ),
    "dette er en integrasjonsnøkkel, ikke en nøkkel for en agent": (
        "This is an integration key, not an AI agent key."
    ),
    "en integrasjonsnøkkel venter aldri på godkjenning": (
        "An integration key never waits for approval."
    ),
    "nøkkelen er stoppet, så det den ba om kan ikke kjøres": (
        "This key has been stopped, so its pending request cannot be executed."
    ),
    "å lese trenger ingen godkjenning; det gjør hver nøkkel selv": (
        "Read access never needs approval; every key reads directly."
    ),
    "en tilgang kan ikke både brukes fritt og kreve godkjenning på samme nøkkel": (
        "A scope cannot be both unrestricted and require approval on the same key."
    ),
    "å bokføre kan ikke være friere enn å forberede: velg minst like mye for «forberede» "
    "som for «bokføre»": (
        "Posting access cannot be broader than write access: grant at least the same level "
        "for write as for post."
    ),
    "rollen din i selskapet kan ikke gi en nøkkel denne tilgangen. En nøkkel kan aldri gjøre "
    "mer enn den som lager den.": (
        "Your role in this company cannot grant a key this access. A key can never do more "
        "than the person who created it."
    ),
    "selskapet har allerede maksimalt antall aktive API-nøkler (50). "
    "Stopp en gammel nøkkel før du lager en ny.": (
        "This company already has the maximum number of active API keys (50). "
        "Revoke an existing key before creating a new one."
    ),
    "skriv minst en IP-adresse nøkkelen skal brukes fra": (
        "Enter at least one IP address this key may be used from."
    ),
    "selskapet har allerede maksimalt antall aktive integrasjonsnøkler (20). "
    "Stopp en gammel nøkkel før du lager en ny.": (
        "This company already has the maximum number of active integration keys (20). "
        "Revoke an existing key before creating a new one."
    ),
    "brukerkontoen er ikke lenger aktiv": "This user account is no longer active.",
    "vi kunne ikke lese tofaktoroppsettet ditt. Kontakt den som drifter installasjonen.": (
        "We could not read your two-factor setup. Contact the system administrator."
    ),
    "reverseringen må ha en begrunnelse": "Reversing a manual voucher requires a written reason.",
    "Selskapet mangler godkjent Altinn-systembruker med tilgang til "
    "«Skattekort til arbeidsgiver». Opprett eller oppdater systembruker under "
    "Innstillinger for selskapet → Altinn-tilkobling.": (
        "The company lacks an approved Altinn system user with access to employer tax cards. "
        "Create or update the system user under Company settings -> Altinn connection."
    ),
    "denne brukerkontoen er allerede koblet til en annen ansatt i selskapet": (
        "This user account is already linked to another employee in this company."
    ),
    "kunne ikke dekryptere fødselsnummer. Kontroller PAYROLL_PII_ENCRYPTION_KEY.": (
        "Could not decrypt the national ID number. Check PAYROLL_PII_ENCRYPTION_KEY."
    ),
    "Selskapet mangler godkjent Altinn-systembruker med tilgang til «A-melding». "
    "Opprett eller oppdater systembruker under Innstillinger for selskapet → "
    "Altinn-tilkobling.": (
        "The company lacks an approved Altinn system user with access to A-melding. "
        "Create or update the system user under Company settings -> Altinn connection."
    ),
    "a-meldingen mangler forsendelsesId og kan ikke oppdateres fra Skatteetaten": (
        "This A-melding has no submission ID and cannot be refreshed from Skatteetaten."
    ),
    "kan ikke generere A02 JSON uten organisasjonsnummer for opplysningspliktig": (
        "Cannot generate A02 JSON without an organisation number for the reporting entity."
    ),
    "kan ikke generere A02 JSON uten virksomhetsnummer (underenhet)": (
        "Cannot generate A02 JSON without a sub-entity organisation number."
    ),
    "kan ikke generere A02 JSON uten dekryptert fødselsnummer": (
        "Cannot generate A02 JSON without a decrypted national ID number."
    ),
    "Skatteetaten returnerte ingen forsendelseId etter innsending av a-melding.": (
        "Skatteetaten did not return a submission ID after submitting the A-melding."
    ),
    "Selskapet mangler godkjent Altinn-systembruker for «A-melding»": (
        "The company lacks an approved Altinn system user for A-melding."
    ),
    "finner ikke lagret A02 XML for denne a-meldingen": (
        "No stored A02 XML was found for this A-melding."
    ),
    "finner ikke lagret A02 XML i dokumentlageret": (
        "The archived A02 XML could not be found in document storage."
    ),
    "Selskapet mangler godkjent Altinn-systembruker med tilgang til "
    "«A-melding avstemmingsinformasjon (A07)».": (
        "The company lacks an approved Altinn system user with access to A-melding "
        "reconciliation data (A07)."
    ),
    "Selskapet mangler godkjent Altinn-systembruker med tilgang til "
    "«A-melding avstemmingsinformasjon (A07)». Oppdater systembruker under "
    "Innstillinger for selskapet → Altinn-tilkobling, eller last opp en A07-fil.": (
        "The company lacks an approved Altinn system user with access to A-melding "
        "reconciliation data (A07). Update the system user under Company settings -> "
        "Altinn connection, or upload an A07 file."
    ),
    "kunne ikke dekryptere signeringshemmeligheten for webhook-endepunktet. "
    "Roter hemmeligheten eller kontakt den som drifter installasjonen": (
        "Could not decrypt the signing secret for this webhook endpoint. "
        "Rotate the secret or contact the system administrator."
    ),
    "finner ikke webhook-leveringen": "Webhook delivery not found.",
    "En selskapsbundet API-nøkkel kan ikke lese regnskapstall på tvers av "
    "selskaper i konsernet. Logg inn i Myntos for å kjøre konsernkonsolidering.": (
        "A company-scoped API key cannot read accounting figures across group companies. "
        "Sign in to Myntos to run group consolidation."
    ),
    "filen er ikke lagret her lenger": "The file is no longer stored here.",
    "bare den som laget nøkkelen kan trekke tilbake det den ba om": (
        "Only the person who created the API key can withdraw its pending request."
    ),
    "bare den som laget nøkkelen kan legge til i det den ba om": (
        "Only the person who created the API key can attach files to its pending request."
    ),
    "brukerkontoen din er ikke koblet til en ansattprofil i dette selskapet": (
        "Your user account is not linked to an employee profile in this company."
    ),
    "vakten ble nettopp tatt av en annen ansatt": (
        "This shift was just claimed by another employee."
    ),
    "finner ikke feriesaldo for den ansatte": "Holiday balance for this employee was not found.",
    "finner ikke vedlegget på denne e-fakturaen": (
        "The attachment on this incoming e-invoice was not found."
    ),
    "finner ikke aktivitetsmalen": "Activity preset not found.",
    "kunden er ikke medlem av denne kundegruppen": (
        "This customer is not a member of this customer group."
    ),
    "finner ikke tilbudet": "Quote not found.",
    "finner ikke den innkommende e-fakturaen": "Incoming e-invoice not found.",
    "e-fakturaen er allerede behandlet": "This incoming e-invoice has already been processed.",
    "det er allerede sendt aksjonærregisteroppgave for denne aksjeklassen": (
        "A shareholder register return has already been submitted for this share class."
    ),
    "Altinn-systembruker er ikke satt opp i denne installasjonen.": (
        "Altinn 3 system user integration is not configured in this deployment."
    ),
    "Innsendingen har ingen Altinn-instans-ID å hente status for.": (
        "This submission has no Altinn instance ID to check status for."
    ),
    "Klarte ikke å klargjøre årsregnskapet i Altinn. Kontroller feilen og prøv igjen.": (
        "Could not prepare the annual accounts in Altinn. Check the error and try again."
    ),
    "Klarte ikke å sende årsregnskapet til Altinn. Kontroller feilen og prøv igjen.": (
        "Could not submit the annual accounts to Altinn. Check the error and try again."
    ),
    "Signeringen i Altinn feilet. Kontroller rettigheter i Altinn og prøv igjen.": (
        "Signing in Altinn failed. Verify your Altinn permissions and try again."
    ),
    "Klarte ikke å hente status fra Altinn. Prøv igjen senere.": (
        "Could not fetch status from Altinn. Please try again later."
    ),
    "Ingenting ble sendt: Altinn fikk ikke opprettet innsendingen. "
    "Kontroller meldingen på nytt og send igjen.": (
        "Nothing was submitted: Altinn could not create the submission. "
        "Re-validate the return and try again."
    ),
    "Innsendingen stoppet underveis. Ingenting er bekreftet sendt. "
    "Se i innboksen til selskapet på altinn.no før du prøver igjen, "
    "og kontroller meldingen på nytt.": (
        "The submission stopped partway through. Nothing is confirmed sent. "
        "Check the company's inbox on altinn.no before trying again, and re-validate the return."
    ),
    "Ingenting ble sendt: Altinn fikk ikke opprettet innsendingen. "
    "Kontroller skattemeldingen på nytt og send igjen.": (
        "Nothing was submitted: Altinn could not create the submission. "
        "Re-validate the tax return and try again."
    ),
    "Innsendingen stoppet underveis. Ingenting er bekreftet sendt. "
    "Se i innboksen til selskapet på altinn.no før du prøver igjen, "
    "og kontroller skattemeldingen på nytt.": (
        "The submission stopped partway through. Nothing is confirmed sent. "
        "Check the company's inbox on altinn.no before trying again, "
        "and re-validate the tax return."
    ),
    "denne meldingen er ikke sendt, så det finnes ingen kvittering": (
        "This VAT return has not been submitted yet, so there is no receipt."
    ),
    "denne skattemeldingen er ikke sendt, så Skatteetaten har ikke svart på den": (
        "This tax return has not been submitted yet, so Skatteetaten has not replied to it."
    ),
    "et aksjeselskap kan bare levere komplett skattemelding": (
        "A limited company (AS) can only file a complete tax return."
    ),
    "Myntos klarte ikke å lage skattemeldingen fra regnskapet. Det er en feil i Myntos; "
    "meld den gjerne under Meld feil eller ønsker.": (
        "Myntos could not build the tax return from the ledger. This is a bug in Myntos; "
        "please report it under Feedback."
    ),
    "SAF-T-filen ville ikke holdt ved et bokettersyn. Se funnene.": (
        "The SAF-T file would not pass an audit. Review the findings."
    ),
    "innlesingen er i gang og kan ikke forkastes nå": (
        "This import is currently running and cannot be discarded right now."
    ),
    "innlesingen er ført, og står som et spor av hva som ble hentet inn": (
        "This import has already been posted and is kept as an audit trail."
    ),
    "innlesingen er ikke klar til å føres": "This import is not ready to be posted yet.",
    "innlesingen kan ikke føres slik den står": (
        "This import cannot be posted in its current state."
    ),
    "selskapet har allerede 10 aktive eller upostede importer. "
    "Slett eller fullfør en eksisterende import før du laster opp en ny.": (
        "This company already has 10 active or unposted imports. "
        "Discard or complete an existing import before uploading a new one."
    ),
    "startår gjelder bare ved import, ikke sammenligning": (
        "Start year only applies to imports, not comparisons."
    ),
    "filen er en Myntos-dump, ikke en Kronel-dump. "
    "Bruk «Automatisk gjenkjenning» eller velg «Myntos regnskapsdump (ZIP)» "
    "under Eksportformat i stedet": (
        'This file is a Myntos dump, not a Kronel dump. Use "Automatic detection" '
        'or choose "Myntos accounting dump (ZIP)" under Export format instead.'
    ),
    "filen er en Kronel-dump, ikke en Myntos-dump. "
    "Bruk «Automatisk gjenkjenning» eller velg «Kronel regnskapsdump (ZIP)» "
    "under Eksportformat i stedet": (
        'This file is a Kronel dump, not a Myntos dump. Use "Automatic detection" '
        'or choose "Kronel accounting dump (ZIP)" under Export format instead.'
    ),
    "Betalingen stemmer ikke med kjøpet.": "The payment does not match this purchase.",
    "Kunne ikke lese den lagrede nøkkelen for egen KI-backend. "
    "Legg inn nøkkelen på nytt eller kontakt den som drifter installasjonen.": (
        "Could not read the stored key for your custom AI backend. "
        "Re-enter the key or contact the system administrator."
    ),
    "KI-adressen kan ikke inneholde spørrestreng (?) eller anker (#).": (
        "The custom AI backend URL cannot contain a query string (?) or fragment (#)."
    ),
    "Egen KI-backend er ikke tilgjengelig i denne tjenesten.": (
        "Custom AI backends are not available in this service."
    ),
    "dette handlingsforslaget er allerede under utføring": (
        "This AI chat action proposal is already being executed."
    ),
    "ukjent rapporttype": "Unknown report type.",
    "Tilkoblingen ble startet av en annen innlogget konto.": (
        "This connection flow was started by a different signed-in account."
    ),
    "Du har ikke lenger tilgang til dette selskapet.": (
        "You no longer have access to this company."
    ),
    "Bare eiere og administratorer kan koble til e-postbokser.": (
        "Only owners and administrators can connect mailboxes."
    ),
    "Kunne ikke åpne lagrede påloggingsdata for e-postboksen. Koble til e-postboksen på nytt.": (
        "Could not decrypt stored credentials for this mailbox. Reconnect the mailbox."
    ),
    "Lagrede påloggingsdata for e-postboksen har ugyldig format.": (
        "Stored mailbox credentials have an invalid format. Reconnect the mailbox."
    ),
    # Custom Pydantic validator messages (RequestValidationError value_error)
    "nøkkelen må ha et navn": "The key must have a name.",
    "oppgi enten amount eller paid_nok": "Provide either amount or paid_nok.",
    "Skriv en melding eller legg ved en fil.": "Write a message or attach a file.",
    "Ugyldig bildevedlegg (støtter JPEG, PNG, WebP og GIF opptil 4 MB).": (
        "Invalid image attachment (supports JPEG, PNG, WebP, and GIF up to 4 MB)."
    ),
    "Vedlegget må inneholde enten tekst eller et gyldig bilde.": (
        "The attachment must contain either text or a valid image."
    ),
    "kontoen er deaktivert": "This account is disabled.",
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
    "for mange forespørsler fra denne tilkoblingen. Vent litt og prøv igjen.": (
        "Too many requests from this connection. Wait a moment and try again."
    ),
    "for mange innkommende e-postforespørsler fra denne tilkoblingen": (
        "Too many incoming email requests from this connection."
    ),
    "Ugyldig landkode (forventet to bokstaver, for eksempel NO eller SE).": (
        "Invalid country code (expected two letters, for example NO or SE)."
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
    "oppgi et firesifret kontonummer i parameteren nummer, som i NS 4102": (
        "Provide a four-digit account number in the 'nummer' query parameter, as in NS 4102."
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
    "ugyldig automatiseringsmodus; velg manuell, auto_utkast eller auto_send": (
        "Invalid automation mode; choose manuell, auto_utkast, or auto_send."
    ),
    "ugyldig leveringskanal; velg auto, ehf, epost, ehf_og_epost eller ingen": (
        "Invalid delivery channel; choose auto, ehf, epost, ehf_og_epost, or ingen."
    ),
    "oppgi mottakerens e-postadresse når den faste fakturaen skal sendes på e-post": (
        "Enter the recipient email address when the recurring invoice is set to send by email."
    ),
    "mottakerens e-postadresse er ikke en gyldig e-postadresse": (
        "The recipient email address is not a valid email address."
    ),
    "kunne ikke slå opp kundens EHF-mottak i Peppol akkurat nå": (
        "Could not check the customer's EHF reception in Peppol right now."
    ),
    "selskapet må aktivere e-faktura (EHF) før automatisk EHF-sending": (
        "The company must activate e-invoicing (EHF) before automatic EHF delivery."
    ),
    "kunden kan ikke motta EHF over Peppol": "The customer cannot receive EHF over Peppol.",
    "mottakerens e-postadresse mangler på malen": (
        "The recipient email address is missing on the template."
    ),
    "selskapet må aktivere e-faktura (EHF) før automatisk utsending": (
        "The company must activate e-invoicing (EHF) before automatic delivery."
    ),
    "kunden kan ikke motta EHF og malen mangler e-postadresse for automatisk utsending": (
        "The customer cannot receive EHF and the template has no email address for "
        "automatic delivery."
    ),
    (
        "en API-nøkkel kan ikke aktivere eller endre en fast faktura med automatisk utsending "
        "uten godkjenning; bruk PUT …/faste-fakturaer/{recurring_id}/automatisering i stedet"
    ): (
        "An API key cannot enable or modify a recurring invoice with automatic sending without "
        "approval; use PUT .../faste-fakturaer/{recurring_id}/automatisering instead."
    ),
    (
        "en API-nøkkel kan ikke endre en kunde som er knyttet til en aktiv fast faktura med "
        "automatisk utsending eller en ventende godkjenning for utsending; gjør endringen selv "
        "i Myntos"
    ): (
        "An API key cannot modify a customer linked to an active recurring invoice with "
        "automatic sending or a pending send approval; make this change yourself in Myntos."
    ),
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
    "finner ikke naturalytelsen": "Benefit in kind not found.",
    "naturalytelsen må ha en beskrivelse": "The benefit in kind must have a description.",
    "oppgi en gyldig skattepliktig verdi per måned i kroner": (
        "Enter a valid monthly taxable value in NOK."
    ),
    "oppgi en gyldig listepris for firmabil i kroner": (
        "Enter a valid company-car list price in NOK."
    ),
    "listepris for firmabil må være større enn 0 kr": (
        "Company-car list price must be greater than 0 NOK."
    ),
    "ugyldig førstegangsregistreringsår for firmabil": (
        "Invalid first-registration year for the company car."
    ),
    "månedlig skattepliktig EKOM-verdi kan ikke være negativ": (
        "Monthly taxable EKOM value cannot be negative."
    ),
    "månedlig skattepliktig verdi kan ikke være negativ": (
        "Monthly taxable value cannot be negative."
    ),
    "firmabil krever enten listepris eller månedlig skattepliktig verdi": (
        "Company car requires either a list price or a monthly taxable value."
    ),
    ("firmabil fra 2027 krever valg av drivlinje (elbil, ladbar_hybrid, diesel eller bensin)"): (
        "Company car from 2027 requires selecting a drivetrain "
        "(elbil, ladbar_hybrid, diesel, or bensin)."
    ),
    (
        "firmabil fra 2027 krever valg av drivlinje (elbil, ladbar_hybrid, diesel eller bensin) "
        "eller en manuelt oppgitt månedlig skattepliktig verdi"
    ): (
        "Company car from 2027 requires selecting a drivetrain "
        "(elbil, ladbar_hybrid, diesel, or bensin) or entering a manual monthly taxable value."
    ),
    "naturalytelse krever en ikke-negativ månedlig skattepliktig verdi": (
        "Benefit in kind requires a non-negative monthly taxable value."
    ),
    "finner ikke lønnstrekket": "Payroll deduction not found.",
    "kreditor / mottaker av trekket må oppgis": (
        "Creditor / recipient of the deduction must be specified."
    ),
    "oppgi et gyldig månedlig trekkbeløp i kroner": (
        "Enter a valid monthly deduction amount in NOK."
    ),
    "oppgi en gyldig trekkprosent mellom 0 og 100": (
        "Enter a valid deduction percentage between 0 and 100."
    ),
    "oppgi et gyldig samlet gjeldsbeløp i kroner": "Enter a valid total debt amount in NOK.",
    "oppgi et gyldig trukket beløp hittil i kroner": (
        "Enter a valid deducted-so-far amount in NOK."
    ),
    "trekket må ha enten et fast månedsbeløp eller en prosentsats av bruttolønn": (
        "The deduction must have either a fixed monthly amount or a percentage of gross salary."
    ),
    "oppgi enten fast månedsbeløp eller prosentsats av bruttolønn, ikke begge samtidig": (
        "Enter either a fixed monthly amount or a percentage of gross pay, not both."
    ),
    "månedlig trekkbeløp må være større enn 0 kr": (
        "Monthly deduction amount must be greater than 0 NOK."
    ),
    "trekkprosent må være mellom 0 og 100": "Deduction percentage must be between 0 and 100.",
    "samlet gjeldsbeløp må være over 0": ("Total debt amount must be greater than 0."),
    "trukket hittil kan ikke være negativt": ("Deducted so far cannot be negative."),
    "finner ikke lønnsarten": "Pay code not found.",
    "kode for lønnsart må være 1-32 tegn (bokstaver, tall, bindestrek eller understrek)": (
        "Pay code must be 1-32 characters (letters, digits, hyphen, or underscore)."
    ),
    "lønnsarten må ha et navn": "The pay code must have a name.",
    "regnskapskonto må være en 4-sifret NS 4102-konto (1000-8999)": (
        "Ledger account must be a 4-digit NS 4102 account (1000-8999)."
    ),
    "a-meldingsbeskrivelse kan ikke være tom": "A-melding description cannot be empty.",
    (
        "en API-nøkkel kan ikke sette bankkontonummer eller KID for trekkreditor. "
        "Personen må legge inn betalingsdetaljer selv i Myntos."
    ): (
        "An API key cannot set a bank account number or KID for a deduction creditor. "
        "The person must enter payment details themselves in Myntos."
    ),
    (
        "en API-nøkkel kan ikke sette eller endre bankkontonummer eller KID for trekkreditor. "
        "Personen må gjøre dette selv i Myntos."
    ): (
        "An API key cannot set or change a bank account number or KID for a deduction creditor. "
        "The person must do this themselves in Myntos."
    ),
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
    "finner ikke denne innbetalingen på fakturaen": "Payment voucher not found on this invoice.",
    (
        "en kreditnota har ingen innbetalinger å reversere: "
        "reverser eventuelle utbetalinger i stedet"
    ): ("A credit note has no incoming payments to reverse: reverse any outgoing refunds instead."),
    "fakturaen er ikke utstedt ennå og har ingen innbetalinger å reversere": (
        "The invoice has not been issued yet and has no payments to reverse."
    ),
    "neste fakturanummer må være minst 1": "Next invoice number must be at least 1.",
    "neste fakturanummer er for høyt": "Next invoice number is too high.",
    "årstallet må være et firesifret årstall": "The year must be a four-digit year.",
    "forfallsdatoen må ha et firesifret årstall": "The due date must have a four-digit year.",
    "et utkast kan endres direkte i fakturaskjemaet": (
        "A draft invoice can be edited directly in the invoice form."
    ),
    "en kreditnota har ingen forfallsdato": "A credit note does not have a due date.",
    "forfallsdato kan bare endres på en ubetalt eller delvis betalt faktura": (
        "Due date can only be changed on an unpaid or partially paid invoice."
    ),
    "bokføringsdatoen må ligge i inntektsåret som justeres.": (
        "The posting date must be within the income year being adjusted."
    ),
    "notatet kan ikke være lengre enn 500 tegn.": "The note cannot be longer than 500 characters.",
    "finner ikke feriepengejusteringen": "Holiday pay adjustment not found.",
    "feriepengejusteringen er allerede reversert": (
        "This holiday pay adjustment has already been reversed."
    ),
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
    "dato mangler": "Date is missing.",
    "beløp mangler": "Amount is missing.",
    "kategori mangler": "Category is missing.",
    "ugyldig kategori": "Invalid category.",
    "ugyldig mva-kode": "Invalid VAT code.",
    "negativt beløp kan ikke kombineres med retning «Inn»": (
        'A negative amount cannot be combined with direction "In".'
    ),
    (
        "negativt beløp kan ikke kombineres med retning «Inn» "
        "(skriv positivt beløp og velg riktig kategori)"
    ): (
        'A negative amount cannot be combined with direction "In" '
        "(enter a positive amount and pick the right category)."
    ),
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
    "A07-filen er tom.": "The A07 file is empty.",
    "A07-filen er for stor (maks 25 MB).": "The A07 file is too large (max 25 MB).",
    "Ugyldig XML-format i A07-filen.": "Invalid XML format in the A07 file.",
    "PDF-filen er passordbeskyttet og kan ikke leses.": (
        "The PDF file is password-protected and cannot be read."
    ),
    (
        "Klarte ikke å lese PDF-filen. Kontroller at den ikke er skadet, eller last opp "
        "A07 i JSON- eller XML-format fra Altinn."
    ): (
        "Could not read the PDF file. Check that it is not corrupted, or upload A07 in JSON "
        "or XML format from Altinn."
    ),
    (
        "PDF-filen inneholder ingen lesbar tekst (ser ut som et skannet bilde). Last ned "
        "A07-rapporten som JSON eller XML fra Altinn, eller bruk direkte henting fra "
        "Skatteetaten."
    ): (
        "The PDF file contains no readable text (it looks like a scanned image). Download the "
        "A07 report as JSON or XML from Altinn, or fetch it directly from Skatteetaten."
    ),
    (
        "PDF-filen ser ikke ut som en a-melding eller avstemmingsrapport (A07/A03) "
        "fra Skatteetaten eller Altinn."
    ): (
        "The PDF file does not appear to be an A-melding or reconciliation report (A07/A03) "
        "from Skatteetaten or Altinn."
    ),
    (
        "Fant ingen periode eller beløp i a-melding PDF-en. Kontroller at PDF-en er en "
        "oppsummering eller avstemmingsrapport (A07/A03) fra Skatteetaten/Altinn, eller "
        "last opp A07 i JSON- eller XML-format."
    ): (
        "No period or amounts were found in the A-melding PDF. Check that the PDF is a summary "
        "or reconciliation report (A07/A03) from Skatteetaten/Altinn, or upload A07 in JSON "
        "or XML format."
    ),
    (
        "Ukjent filformat. Last opp en a-melding eller A07-avstemmingsrapport i PDF-, JSON- "
        "eller XML-format fra Altinn."
    ): (
        "Unknown file format. Upload an A-melding or A07 reconciliation report in PDF, JSON, "
        "or XML format from Altinn."
    ),
    (
        "terminen har allerede et importert mva-oppgjørsbilag, så det skal ikke bokføres "
        "et nytt oppgjør"
    ): (
        "This VAT period already has an imported VAT settlement voucher, so a new settlement "
        "must not be posted."
    ),
    "kan ikke merke en fremtidig måned som sendt fra et annet program": (
        "Cannot mark a future month as submitted from another program."
    ),
    "innsendingsdato kan ikke være i fremtiden": "Submission date cannot be in the future.",
    "bare en a-melding som er merket som sendt fra et annet program, kan angres": (
        "Only an A-melding marked as submitted from another program can be withdrawn."
    ),
    "beløp på a-melding kan ikke være negative": "A-melding amounts cannot be negative.",
    "Ugyldig JSON-format i A07-filen.": "Invalid JSON format in the A07 file.",
    "A07 JSON-filen må inneholde et JSON-objekt.": "The A07 JSON file must contain a JSON object.",
    "ZTL Payment returnerte en ugyldig bankliste.": "ZTL Payment returned an invalid bank list.",
    "ZTL Payment returnerte et ufullstendig lønnssvar.": (
        "ZTL Payment returned an incomplete payroll response."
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
    "ZTL Payment returnerte et ufullstendig webhook-svar.": (
        "ZTL Payment returned an incomplete webhook response."
    ),
    "ZTL Payment returnerte ikke en gyldig signeringshemmelighet for webhook.": (
        "ZTL Payment did not return a valid webhook signing secret."
    ),
    "Bearer-token for webhook kan ikke være tomt.": "Webhook bearer token cannot be empty.",
    "Oppgi minst en hendelsestype for webhook-abonnementet.": (
        "Specify at least one event type for the webhook subscription."
    ),
    "ZTL Payment returnerte et ufullstendig leveringssvar for webhook.": (
        "ZTL Payment returned an incomplete webhook delivery response."
    ),
    "ZTL Payment returnerte et ufullstendig testsvar for webhook.": (
        "ZTL Payment returned an incomplete webhook test response."
    ),
    "Banksamtykket for denne kontoen er ikke aktivt.": (
        "The bank consent for this account is not active."
    ),
    "Bankkontoen er ikke koblet til en registrert firmakonto under Selskapet.": (
        "The bank account is not linked to a registered company bank account under Company."
    ),
    "Uventet feil ved synkronisering av bankkontoen.": (
        "Unexpected error while syncing the bank account."
    ),
    "Støttede land for ZTL-selskapstyper er NO, SE og DK.": (
        "Supported countries for ZTL company types are NO, SE, and DK."
    ),
    # Securities, broker accounts (1960), and foreign bank accounts
    "OCR/KID-avtale støttes bare for norske bankkontoer": (
        "OCR/KID agreements are only supported for Norwegian bank accounts."
    ),
    "en aksjemegler- eller annen innskuddskonto kan ikke være hovedkonto for faktura": (
        "A brokerage or other deposit account cannot be the primary invoice payment account."
    ),
    "en aksjemegler- eller annen innskuddskonto kan ikke brukes som mottakerkonto på faktura": (
        "A brokerage or other deposit account cannot be used as the recipient account "
        "on an invoice."
    ),
    "en utenlandsk bankkonto må ha gyldig IBAN for å kunne være hovedkonto for faktura": (
        "A foreign bank account must have a valid IBAN to be set as the primary invoice account."
    ),
    "utenlandsk bankkonto må ha et IBAN eller kontonummer": (
        "A foreign bank account must include an IBAN or account number."
    ),
    (
        "kontonummeret for utenlandsk bankkonto må være et gyldig IBAN eller et "
        "kontonummer på minst 3 tegn"
    ): (
        "Foreign bank account number must be a valid IBAN or an account number of at "
        "least 3 characters."
    ),
    (
        "oppgi enten et kontonummer/depotnummer eller et navn på kontoen "
        "(for eksempel «Nordnet Aksje- og fondskonto»)"
    ): (
        "Enter either an account/depot number or an account name "
        "(for example, 'Nordnet Investment Account')."
    ),
    (
        "kontonummer/referanse kan bare inneholde bokstaver, sifre, punktum, bindestrek, "
        "skråstrek og mellomrom (maks 64 tegn)"
    ): (
        "Account number/reference may only contain letters, digits, dots, hyphens, slashes, "
        "and spaces (max 64 characters)."
    ),
    (
        "alle standard underkontoer under 1960 (1960-1989) er i bruk. Opprett en ny "
        "balansekonto i kontoplanen og oppgi kontonummeret manuelt"
    ): (
        "All default sub-accounts under 1960 (1960-1989) are in use. Create a new balance-sheet "
        "account in the chart of accounts and specify its number manually."
    ),
    "remittering (pain.001) krever en norsk bankkonto som avsenderkonto": (
        "ISO 20022 payment batches (pain.001) require a Norwegian bank account "
        "as the debtor account."
    ),
    "egen bank- eller meglerkonto kan bare oppgis når betalingsmåte er bank": (
        "A specific bank or brokerage account can only be provided when the payment method is bank."
    ),
    "verdipapir- og meglerkontobilag reverseres under Verdipapirer og formue, med en begrunnelse": (
        "Securities and brokerage account vouchers must be reversed under Securities & wealth "
        "with a written explanation."
    ),
    (
        "verdipapiret har bokførte bilag i hovedboken og kan ikke slettes "
        "(bokføringsloven § 13). Reverser hendelsene i stedet hvis noe ble ført feil"
    ): (
        "This security has posted vouchers in the general ledger and cannot be deleted "
        "(Bookkeeping Act § 13). Reverse the transactions instead if an entry was booked in error."
    ),
    "finner ikke verdipapirhendelsen": "Security transaction not found.",
    "finner ikke kontooverføringen i verdipapirjournalen": (
        "Account transfer not found in the securities journal."
    ),
    "hendelsen er allerede reversert eller har ikke noe bilag": (
        "This transaction has already been reversed or has no linked voucher."
    ),
    "overføringen er allerede reversert": "This transfer has already been reversed.",
    "kan ikke reversere kjøpet før salg som bruker disse andelene er reversert": (
        "Cannot reverse this purchase until later sales using these shares have been reversed."
    ),
    "kan ikke reversere verdiendringen fordi bokført verdi da blir negativ": (
        "Cannot reverse this valuation adjustment because the resulting book value "
        "would be negative."
    ),
    "ny bokført verdi er lik nåværende bokført verdi: ingen verdiendring å bokføre": (
        "New book value equals current book value; there is no valuation change to post."
    ),
    (
        "finansielle anleggsmidler (13xx) kan ikke oppskrives over historisk kostpris "
        "(regnskapsloven § 5-3). Bruk 1810 for markedsbaserte aksjer vurdert til virkelig verdi"
    ): (
        "Non-current financial assets (13xx) cannot be written up above historical cost "
        "(Accounting Act § 5-3). Use account 1810 for market-based current securities valued "
        "at fair value."
    ),
    "kildeskatt må være lavere enn brutto utbytte": (
        "Withholding tax must be less than the gross dividend."
    ),
    "fra-konto og til-konto må være to ulike kontoer": (
        "Source account and destination account must be two different accounts."
    ),
    "beregningsmetode må være «fifo» eller «snitt»": (
        "Cost basis method must be 'fifo' or 'snitt' (average)."
    ),
    "bokført verdi (kostpris + verdiendring) kan ikke være negativ": (
        "Book value (acquisition cost + valuation adjustment) cannot be negative."
    ),
    (
        "salget har både 0,00 kr i netto salgssum og 0,00 kr i bokført verdi og "
        "gir ingen regnskapsføring"
    ): (
        "The sale has both NOK 0.00 net proceeds and NOK 0.00 book value and produces "
        "no ledger entry."
    ),
    "Støttede land for ZTL er NO, SE og DK.": "Supported countries for ZTL are NO, SE, and DK.",
    (
        "Kun norske bankkontoer med gyldig 11-sifret kontonummer kan registreres "
        "automatisk i selskapet."
    ): (
        "Only Norwegian bank accounts with a valid 11-digit account number can be registered "
        "automatically on the company."
    ),
    "Transaksjons-ID mangler.": "Transaction ID is missing.",
    "Betalingen mangler ekstern betalings-ID hos ZTL og har ikke betalingsbevis.": (
        "The payment has no external payment ID at ZTL and has no payment proof PDF."
    ),
    "Betalingsbevis (PDF) fra ZTL er kun tilgjengelig for utenlandsbetalinger (FX).": (
        "Payment proof PDF from ZTL is only available for cross-border FX payments."
    ),
    "Utenlandsbetaling krever at avsenderkontoen har både BBAN og BIC.": (
        "Cross-border payments require the source account to have both BBAN and BIC."
    ),
    "Utenlandsbetaling uten IBAN krever mottakerens BIC/SWIFT-kode.": (
        "Cross-border payments without an IBAN require the recipient's BIC/SWIFT code."
    ),
    "Forfallsdato kan ikke ligge tilbake i tid. Velg dagens dato eller senere.": (
        "Due date cannot be in the past. Choose today's date or later."
    ),
    "ZTL Payment returnerte ikke en gyldig PDF for betalingsbeviset.": (
        "ZTL Payment did not return a valid PDF file for the payment proof."
    ),
    "Uventet feil fra ZTL Payment ved validering av utenlandsbetaling.": (
        "Unexpected error from ZTL Payment while validating the cross-border payment."
    ),
    "ZTL Payment returnerte et uleselig svar ved mottakerkontroll.": (
        "ZTL Payment returned an unreadable response for Verification of Payee."
    ),
    "ZTL Payment returnerte et ufullstendig svar ved mottakerkontroll.": (
        "ZTL Payment returned an incomplete response for Verification of Payee."
    ),
    "Uventet feil fra ZTL Payment ved mottakerkontroll.": (
        "Unexpected error from ZTL Payment during Verification of Payee."
    ),
    "Internasjonal betaling kan ikke opprettes i helger eller på bankhelligdager.": (
        "International payments cannot be created on weekends or bank holidays."
    ),
    "Avsender- og mottakerkonto kan ikke være samme kontonummer.": (
        "Source and recipient account numbers cannot be identical."
    ),
    "Avsenderland stemmer ikke med BIC-koden for avsenderbanken.": (
        "Source country does not match the BIC code of the sending bank."
    ),
    "En eller flere adressefelter for mottaker er ugyldige eller mangler.": (
        "One or more recipient address fields are invalid or missing."
    ),
    "Mottakers IBAN og BBAN kan ikke være identiske.": (
        "Recipient IBAN and BBAN cannot be identical."
    ),
    "Oppgi enten IBAN eller BBAN for mottakerkontoen.": (
        "Provide either IBAN or BBAN for the recipient account."
    ),
    "Oppgitt IBAN stemmer ikke overens med oppgitt BIC/SWIFT-kode.": (
        "The provided IBAN does not match the provided BIC/SWIFT code."
    ),
    "Mottakerlandet støttes ikke for utenlandsbetaling.": (
        "The destination country is not supported for cross-border payments."
    ),
    "Fant ikke leverandørfakturaen som betalingen peker på.": (
        "The referenced supplier invoice was not found."
    ),
    "Fant ikke mva-meldingen som betalingen peker på.": (
        "The referenced VAT return was not found."
    ),
    "Fant ikke lønnskjøringen som betalingen peker på.": (
        "The referenced payroll run was not found."
    ),
    "Fant ikke PSD2-betalingen for dette selskapet.": (
        "PSD2 payment instruction not found for this company."
    ),
    "PSD2-betalingen er allerede bokført i regnskapet.": (
        "This PSD2 payment has already been posted to the ledger."
    ),
    "Valgt betalingstype må gjelde penger ut for en utgående PSD2-betaling.": (
        "The selected payment type must be an outgoing payment for an outgoing PSD2 transfer."
    ),
    (
        "Utenlandsbetalingen mangler belastet NOK-beløp eller valutakurs fra banken. "
        "Bokfør betalingen fra Bankavstemming når transaksjonen er synkronisert."
    ): (
        "The cross-border payment is missing a debited NOK amount or exchange rate from the "
        "bank. Post the payment from Bank reconciliation once the transaction has synced."
    ),
    (
        "Utenlandsbetalingen mangler belastet NOK-beløp eller valutakurs fra banken. "
        "Registrer betalingen manuelt på leverandørfakturaen."
    ): (
        "The cross-border payment is missing a debited NOK amount or exchange rate from the "
        "bank. Record the payment manually on the supplier invoice."
    ),
    (
        "PSD2-betalingen er ikke koblet til en leverandørfaktura, mva-melding eller "
        "lønnskjøring. Velg en betalingstype (cashflow_type_code) eller bokfør "
        "betalingen fra Bankavstemming."
    ): (
        "This PSD2 payment is not linked to a supplier invoice, VAT return, or payroll run. "
        "Choose a payment type (cashflow_type_code) or post the payment from Bank reconciliation."
    ),
    "Beløpet overstiger tillatt grense for valgt valuta og forfallsdato.": (
        "The amount exceeds the permitted limit for the selected currency and due date."
    ),
    "Ugyldig antall desimaler for valgt mottakervaluta.": (
        "Invalid number of decimal places for the selected recipient currency."
    ),
    "Valgt valuta godtas ikke for oppgitt mottakerland.": (
        "The selected currency is not accepted for the specified recipient country."
    ),
    "Belastningsvaluta og mottakervaluta kan ikke være identiske.": (
        "Funding currency and recipient currency cannot be identical."
    ),
    "Mottakeropplysningene oppfyller ikke landspesifikke krav for valgt mottakerland.": (
        "Recipient details do not meet country-specific requirements for the selected country."
    ),
    "Betalingsmelding eller tilleggsinformasjon er ugyldig.": (
        "Payment message or additional remittance information is invalid."
    ),
    "Velg minst en leverandørfaktura å betale.": ("Select at least one supplier invoice to pay."),
    "Du kan betale maksimalt 500 leverandørfakturaer samtidig.": (
        "You can pay at most 500 supplier invoices at once."
    ),
    "Lønnskjøringen må være bokført før utbetaling kan sendes til banken via PSD2.": (
        "The payroll run must be posted before payout can be sent to the bank via PSD2."
    ),
    "Lønnskjøringen har ingen ansatte med positiv nettolønn til utbetaling.": (
        "This payroll run has no employees with positive net salary to pay out."
    ),
    (
        "Forfallsdato for forskuddstrekk kan ikke ligge tilbake i tid. "
        "Velg dagens dato eller senere."
    ): (
        "The due date for withholding tax (forskuddstrekk) cannot be in the past. "
        "Choose today or a later date."
    ),
    "Fant ikke mva-meldingen for dette selskapet.": "VAT return not found for this company.",
    "Mva-meldingen har ikke mottatt betalingsinformasjon fra Skatteetaten ennå.": (
        "This VAT return has not received payment details from Skatteetaten yet."
    ),
    "Mva-meldingen viser beløp til gode eller null å betale og skal ikke betales via bank.": (
        "This VAT return shows a refund or zero balance due and should not be paid via bank."
    ),
    "Mva-meldingen mangler kontonummer i betalingsinformasjonen fra Skatteetaten.": (
        "The VAT return is missing a bank account number in Skatteetaten's payment details."
    ),
    "Mva-meldingen mangler KID-nummer i betalingsinformasjonen fra Skatteetaten.": (
        "The VAT return is missing a KID reference in Skatteetaten's payment details."
    ),
    "Skattekrav må betales til et norsk 11-sifret kontonummer.": (
        "Tax claims must be paid to a Norwegian 11-digit bank account number."
    ),
    (
        "Ugyldig eller utdatert versjon av gebyrvilkårene. "
        "Last siden på nytt og godta gjeldende priser."
    ): ("Invalid or outdated fee terms version. Reload the page and accept the current pricing."),
    (
        "Dette organisasjonsnummeret er allerede koblet til bankintegrasjon i et annet selskap "
        "i Myntos."
    ): (
        "This organisation number is already connected to bank integration in another company in "
        "Myntos."
    ),
    (
        "Dette organisasjonsnummeret finnes allerede hos bankleverandøren. Bekreft selskapet "
        "med Altinn før du kan koble det til her."
    ): (
        "This organisation number already exists with the bank integration provider. Verify the "
        "company with Altinn before connecting it here."
    ),
    "Nøkkelen har ikke tilgang til kontoutskrifter fra PSD2.": (
        "This API key does not have access to PSD2 bank statements."
    ),
    "Nøkkelen har ikke tilgang til PSD2-kontoer eller samtykker.": (
        "This API key does not have access to PSD2 bank accounts or consents."
    ),
    "Kontoen ble synkronisert nylig og er allerede oppdatert.": (
        "This account was synced recently and is already up to date."
    ),
    "Kontoen dekkes allerede av et nyere aktivt banksamtykke.": (
        "This account is already covered by a newer active bank consent."
    ),
    "filen er en PDF, ikke en CSV-fil. Last ned CSV eller camt.053 (XML) fra nettbanken": (
        "The file is a PDF, not a CSV file. Download CSV or camt.053 (XML) from online banking."
    ),
    (
        "filen er en Excel- eller ZIP-fil, ikke en CSV-fil. Eksporter som CSV (.csv) eller "
        "camt.053 (.xml) fra nettbanken"
    ): (
        "The file is an Excel or ZIP file, not a CSV file. Export as CSV (.csv) or "
        "camt.053 (.xml) from online banking."
    ),
    (
        "filen er en gammel Excel-fil (.xls), ikke en CSV-fil. Lagre som CSV (.csv) eller "
        "last ned camt.053 (.xml)"
    ): (
        "The file is a legacy Excel (.xls) file, not a CSV file. Save as CSV (.csv) or download "
        "camt.053 (.xml)."
    ),
    "filen er et bilde, ikke en CSV-fil": "The file is an image, not a CSV file.",
    "filen ser ut til å være en binærfil, ikke en tekstbasert CSV-fil": (
        "The file appears to be a binary file, not a text-based CSV file."
    ),
    "filen er en XML-fil (camt.053), ikke en CSV-fil. Importer den som camt.053 i stedet": (
        "The file is an XML file (camt.053), not a CSV file. Import it as camt.053 instead."
    ),
    "kunne ikke lese tegnkodingen i CSV-filen. Eksporter som UTF-8 eller Windows-1252": (
        "Could not decode the character encoding of the CSV file. Export as UTF-8 or Windows-1252."
    ),
    "fant færre enn to kolonner i CSV-filen. Sjekk skilletegn (semikolon, komma eller tab)": (
        "Found fewer than two columns in the CSV file. Check the delimiter (semicolon, comma, "
        "or tab)."
    ),
    "filen ser ikke ut som en gyldig CSV-kontoutskrift med kolonneoverskrifter": (
        "The file does not look like a valid CSV bank statement with column headers."
    ),
    "ugyldig skilletegn for CSV: velg semikolon (;), komma (,) eller tabulator": (
        "Invalid CSV delimiter: choose semicolon (;), comma (,), or tab."
    ),
    (
        "fant ingen datokolonne i CSV-filen. Velg bokføringsdato-kolonnen manuelt under "
        "«Tilpass kolonner»"
    ): (
        "No date column was found in the CSV file. Choose the booking date column manually under "
        "'Customise columns'."
    ),
    (
        "fant ingen beløpskolonne (eller Inn/Ut-kolonner) i CSV-filen. Velg kolonnene manuelt "
        "under «Tilpass kolonner»"
    ): (
        "No amount column (or In/Out columns) was found in the CSV file. Choose the columns "
        "manually under 'Customise columns'."
    ),
    "CSV-filen inneholder ingen gyldige transaksjonslinjer": (
        "The CSV file contains no valid transaction rows."
    ),
    "ugyldig JSON i kolonneoppsettet (mapping_json)": (
        "Invalid JSON in column mapping (mapping_json)."
    ),
    "kolonneoppsettet (mapping_json) må være et JSON-objekt": (
        "Column mapping (mapping_json) must be a JSON object."
    ),
    "ugyldige felt i kolonneoppsettet (mapping_json)": (
        "Invalid fields in column mapping (mapping_json)."
    ),
    (
        "valgt bankkonto finnes ikke på dette selskapet. Legg kontoen til under Selskapet først, "
        "eller sjekk at du har valgt riktig selskap"
    ): (
        "The selected bank account does not exist on this company. Add the account under Company "
        "settings first, or verify you selected the right company."
    ),
    "velg hvilken registrert bankkonto CSV-filen gjelder før du importerer": (
        "Choose which registered bank account the CSV file belongs to before importing."
    ),
    (
        "CSV-filen har ingen saldokolonne. Bevegelsene importeres som vanlig, men utgående "
        "banksaldo kontrolleres ikke i Avstemming før du importerer en kontoutskrift med saldo "
        "eller kobler til banken."
    ): (
        "This CSV file has no balance column. Transactions will import normally, but the closing "
        "bank balance will not be checked in Reconciliation until you import a statement with a "
        "balance or connect your bank."
    ),
    (
        "Saldokolonnen i CSV-filen kunne ikke bekreftes rad for rad mot bevegelsene "
        "(for eksempel fordi filen er filtrert eller har flere poster på samme dag i annen "
        "rekkefølge). Bevegelsene importeres som vanlig, men saldoen lagres ikke som bekreftet "
        "sluttbeholdning."
    ): (
        "The balance column in this CSV file could not be verified row by row against the "
        "transactions (for example because the export was filtered or same-day rows were "
        "reordered). Transactions will import normally, but the balance will not be stored as a "
        "verified closing balance."
    ),
    (
        "Noen rader i saldokolonnen manglet gyldig tall, så saldoen lagres ikke som bekreftet "
        "sluttbeholdning."
    ): (
        "Some rows in the balance column lacked a valid number, so the balance will not be stored "
        "as a verified closing balance."
    ),
    (
        "Selskapet har ingen registrert bankkonto ennå. Legg til kontoen under Selskapet før du "
        "importerer CSV-filen."
    ): (
        "This company has no registered bank account yet. Add the account under Company settings "
        "before importing the CSV file."
    ),
    "Denne nøyaktige CSV-filen er importert fra før. Ingenting nytt vil bli lagret.": (
        "This exact CSV file has already been imported. Nothing new will be saved."
    ),
    (
        "De importerte kontoutskriftene mangler bekreftet sluttbeholdning. Importer en "
        "camt.053-fil eller en CSV-fil med saldokolonne, eller koble til banken, for å dokumentere "
        "banksaldoen."
    ): (
        "The imported bank statements lack a verified closing balance. Import a camt.053 file or a "
        "CSV with a balance column, or connect your bank, to document the bank balance."
    ),
    (
        "Last opp camt.053- eller CSV-kontoutskrift fra banken (eller koble til banken) for "
        "å dokumentere banksaldoen."
    ): (
        "Upload a camt.053 or CSV bank statement from your bank (or connect your bank) "
        "to document the bank balance."
    ),
    "Ugyldig e-postadresse for fakturering.": "Invalid billing email address.",
    (
        "Automatisk bankkobling (PSD2) er ikke tilgjengelig i et testforetak. "
        "Du kan fortsatt importere kontoutskrift manuelt (CSV eller camt.053) "
        "for å teste bankavstemming."
    ): (
        "Automatic bank connection (PSD2) is not available in a test company. "
        "You can still import bank statements manually (CSV or camt.053) "
        "to test bank reconciliation."
    ),
    (
        "Automatisk bankkobling (PSD2) er ikke tilgjengelig i et testforetak. "
        "Du kan fortsatt importere kontoutskrifter (CSV eller camt.053) manuelt "
        "for å teste bankavstemming."
    ): (
        "Automatic bank connection (PSD2) is not available in a test company. "
        "You can still import bank statements manually (CSV or camt.053) "
        "to test bank reconciliation."
    ),
    (
        "Automatisk bankkobling (PSD2) krever en betalt plan i produksjon. "
        "På gratisplanen kan du fortsatt importere camt.053-kontoutskrifter, "
        "OCR/camt.054 og eksportere pain.001-betalingsfiler gratis."
    ): (
        "Automatic bank connection (PSD2) requires a paid plan in production. "
        "On the free plan you can still import camt.053 bank statements, "
        "OCR/camt.054 files, and export pain.001 payment files for free."
    ),
    (
        "PSD2-samtykket utløper snart. "
        "Forny samtykket snart for å unngå opphold i banktransaksjonene."
    ): (
        "The PSD2 consent expires soon. "
        "Renew the consent soon to avoid interruptions in bank transactions."
    ),
    "Altinn Dialogporten er ikke tilgjengelig i et testforetak.": (
        "Altinn Dialogporten is not available in a test company."
    ),
    "Oppslag mot Merverdiavgiftsregisteret er ikke tilgjengelig i et testforetak.": (
        "Lookups against the VAT Register are not available in a test company."
    ),
    "Oppslag mot Skatteetatens innsendingsstatus er ikke tilgjengelig i et testforetak.": (
        "Lookups against the Norwegian Tax Administration's submission status are not "
        "available in a test company."
    ),
    ("Bekreft e-postadressen din først (lenken i e-posten) før du bruker KI i et testforetak."): (
        "Confirm your email address first (using the link in the email) "
        "before using AI in a test company."
    ),
    "Automatisk bankkobling (PSD2) krever et aktivt betalt abonnement.": (
        "Automatic PSD2 bank integration requires an active paid subscription."
    ),
    (
        "Automatisk bankkobling (PSD2) krever et aktivt betalt abonnement og er ikke "
        "inkludert i gratis prøveperiode. Oppgrader til et aktivt betalt abonnement "
        "for å koble banken direkte, eller bruk camt.053- og CSV-kontoutskrifter, "
        "OCR/camt.054 og pain.001-betalingsfiler gratis."
    ): (
        "Automatic PSD2 bank integration requires an active paid subscription and is not "
        "included during a free trial. Upgrade to an active paid plan to connect your bank "
        "directly, or continue using camt.053 and CSV bank statements, OCR/camt.054, and "
        "pain.001 payment files for free."
    ),
    (
        "Automatisk bankkobling (PSD2) krever et aktivt betalt abonnement fordi hver "
        "tilkoblet bedrift medfører løpende kostnad hos bankleverandøren. På gratisplanen "
        "kan du fortsatt importere camt.053- og CSV-kontoutskrifter, OCR/camt.054 og "
        "eksportere ISO 20022 pain.001-betalingsfiler helt gratis."
    ): (
        "Automatic PSD2 bank integration requires an active paid subscription because each "
        "connected company incurs an ongoing fee from the banking provider. On the free plan "
        "you can still import camt.053 and CSV bank statements, OCR/camt.054, and export "
        "ISO 20022 pain.001 payment files completely free."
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
    "dokumentet er allerede fjernet fra bilaget": (
        "This document has already been removed from the voucher."
    ),
    "ugyldig sha256-verdi (forventet 64 heksadesimale tegn)": (
        "Invalid sha256 value (expected 64 hexadecimal characters)."
    ),
    "finner ikke dokumentet i dokumentarkivet": "Document not found in the document archive.",
    "tittelen kan ikke være tom": "The title cannot be empty.",
    "innsending av mva-melding er ikke satt opp på denne installasjonen": (
        "VAT return submission is not configured in this deployment."
    ),
    "Skatteetatens kontroll av mva-meldingen svarte ikke. Prøv igjen om litt.": (
        "Skatteetaten's VAT return validation did not respond. Please try again shortly."
    ),
    "bekreft at du har gjennomgått mva-meldingen før kontroll og innsending": (
        "Confirm that you have reviewed the VAT return before validation and submission."
    ),
    (
        "regnskapet for terminen er endret siden beløpet ble vist; "
        "last inn terminen på nytt og kontroller tallene før innsending"
    ): (
        "The ledger for this period has changed since the amount was shown; "
        "reload the period and review the figures before submitting."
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
    "blindkopi-adressen er ikke en gyldig e-postadresse": (
        "The blind copy (BCC) address is not a valid email address."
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
    ("signaturtelleren økte ikke (mulig klonet sikkerhetsnøkkel). Passnøkkelen ble avvist."): (
        "The signature counter did not increase (possible cloned security key). "
        "The passkey was rejected."
    ),
    "tom base64url-verdi i WebAuthn-svar": "Empty base64url value in WebAuthn response.",
    "ugyldig base64url-koding i WebAuthn-svar": "Invalid base64url encoding in WebAuthn response.",
    "WebAuthn-data overstiger tillatt størrelse": "WebAuthn payload exceeds the allowed size.",
    "avkortet CBOR-heltall (1 byte)": "Truncated CBOR integer (1 byte).",
    "avkortet CBOR-heltall (2 byte)": "Truncated CBOR integer (2 bytes).",
    "avkortet CBOR-heltall (4 byte)": "Truncated CBOR integer (4 bytes).",
    "avkortet CBOR-heltall (8 byte)": "Truncated CBOR integer (8 bytes).",
    "ustøttet CBOR-lengdekode": "Unsupported CBOR length encoding.",
    "CBOR-strukturen er for dypt nøstet": "CBOR structure is nested too deeply.",
    "uventet slutt på CBOR-data": "Unexpected end of CBOR data.",
    "avkortet CBOR-bytestreng": "Truncated CBOR byte string.",
    "avkortet CBOR-tekststreng": "Truncated CBOR text string.",
    "ugyldig UTF-8 i CBOR-tekststreng": "Invalid UTF-8 in CBOR text string.",
    "CBOR-liste overstiger tillatt lengde": "CBOR array exceeds the allowed length.",
    "CBOR-kart overstiger tillatt lengde": "CBOR map exceeds the allowed length.",
    "ugyldig nøkkeltype i CBOR-kart": "Invalid key type in CBOR map.",
    "duplisert nøkkel i CBOR-kart": "Duplicate key in CBOR map.",
    "avkortet CBOR-enkelverdi": "Truncated CBOR simple value.",
    "avkortet CBOR float16": "Truncated CBOR float16.",
    "avkortet CBOR float32": "Truncated CBOR float32.",
    "avkortet CBOR float64": "Truncated CBOR float64.",
    "ustøttet CBOR-type": "Unsupported CBOR type.",
    "passnøkkel-algoritmen støttes ikke (støtter ES256/-7 og RS256/-257)": (
        "Unsupported passkey algorithm (supports ES256/-7 and RS256/-257)."
    ),
    "ugyldig COSE EC2/P-256-nøkkel": "Invalid COSE EC2/P-256 key.",
    "mangler x/y-koordinater i COSE EC2-nøkkel": "Missing x/y coordinates in COSE EC2 key.",
    "ugyldig koordinatlengde for P-256-nøkkel": "Invalid coordinate length for P-256 key.",
    "punktet ligger ikke på P-256-kurven": "Point is not on the P-256 curve.",
    "ugyldig COSE RSA-nøkkel": "Invalid COSE RSA key.",
    "ugyldig RSA-eksponent": "Invalid RSA exponent.",
    "RSA-nøkkel må være mellom 2048 og 8192 bit": "RSA key must be between 2048 and 8192 bits.",
    "ugyldige RSA-parametere": "Invalid RSA parameters.",
    "authenticatorData er kortere enn 37 byte": "authenticatorData is shorter than 37 bytes.",
    "authenticatorData mangler registrert nøkkeldata (AT-flagg)": (
        "authenticatorData is missing attested credential data (AT flag)."
    ),
    "avkortet attestedCredentialData i authenticatorData": (
        "Truncated attestedCredentialData in authenticatorData."
    ),
    "ugyldig lengde på credentialId i authenticatorData": (
        "Invalid credentialId length in authenticatorData."
    ),
    "COSE-nøkkel i authenticatorData er ikke et CBOR-kart": (
        "COSE key in authenticatorData is not a CBOR map."
    ),
    "clientDataJSON er ikke gyldig JSON": "clientDataJSON is not valid JSON.",
    "clientDataJSON må være et JSON-objekt": "clientDataJSON must be a JSON object.",
    "ugyldig opphav (origin) i WebAuthn-svar": "Invalid origin in WebAuthn response.",
    "crossOrigin WebAuthn-svar er ikke tillatt": "Cross-origin WebAuthn responses are not allowed.",
    "challenge mangler i clientDataJSON": "Missing challenge in clientDataJSON.",
    "attestationObject mangler gyldig authData": "attestationObject is missing valid authData.",
    "rpIdHash stemmer ikke med forventet domene": "rpIdHash does not match the expected domain.",
    "brukerbekreftelse (UP) mangler i WebAuthn-svar": (
        "User presence (UP) flag is missing in the WebAuthn response."
    ),
    "registrering av passnøkkel krever brukerverifisering (PIN eller biometri)": (
        "Passkey registration requires user verification (PIN or biometrics)."
    ),
    "passnøkkel-innlogging krever brukerverifisering (PIN eller biometri)": (
        "Passkey sign-in requires user verification (PIN or biometrics)."
    ),
    "credentialId samsvarer ikke med authenticatorData": (
        "credentialId does not match authenticatorData."
    ),
    "ugyldig WebAuthn-signatur for passnøkkelen": "Invalid WebAuthn signature for the passkey.",
    (
        "kontoen logger inn med BankID og kan ikke legge til passnøkler. "
        "BankIDs vilkår forbyr å koble andre innloggingsmetoder til en BankID-konto."
    ): (
        "This account signs in with BankID and cannot add passkeys. "
        "BankID terms prohibit linking other sign-in methods to a BankID account."
    ),
    "kontoen logger inn med BankID og kan ikke bruke passnøkler": (
        "This account signs in with BankID and cannot use passkeys."
    ),
    "kontoen logger inn med BankID": "This account signs in with BankID.",
    # Size-limit exact errors (must stay ahead of generic ``^(.+?) er for stort$``).
    "bildet er for stort": "The image is too large.",
    "svaret fra ekstern server er for stort": "The response from the external server is too large.",
    "svaret fra mottakerens SMP er for stort": (
        "The response from the recipient's SMP is too large."
    ),
    "beløpet er for stort": "The amount is too large.",
    "antallet er for stort": "The quantity is too large.",
    "enhetsverdien er for stort": "The unit value is too large.",
    "mengden er for stort": "The quantity is too large.",
    "verdien er for stort": "The value is too large.",
    "sats er for stort": "The rate is too large.",
    "client_id, code, redirect_uri og code_verifier kreves for authorization_code": (
        "client_id, code, redirect_uri, and code_verifier are required for authorization_code."
    ),
    "refresh_token mangler": "Missing refresh_token.",
    "grant_type mangler": "Missing grant_type.",
    "støttede grant_types er authorization_code og refresh_token": (
        "Supported grant_types are authorization_code and refresh_token."
    ),
    'bare response_types=["code"] støttes': 'Only response_types=["code"] is supported.',
    "bare offentlige OAuth 2.1 + PKCE-klienter støttes (token_endpoint_auth_method=none)": (
        "Only public OAuth 2.1 + PKCE clients are supported (token_endpoint_auth_method=none)."
    ),
    "forespørselen må være et gyldig JSON-objekt": "The request must be a valid JSON object.",
    "ugyldig UTF-8 i token-forespørselen": "Invalid UTF-8 in the token request.",
    "token-forespørselen må sendes som form-urlencoded eller JSON": (
        "The token request must be sent as application/x-www-form-urlencoded or JSON."
    ),
    "ugyldige parametere i token-forespørselen": "Invalid parameters in the token request.",
    "ugyldig resource-parameter: peker ikke mot denne MCP-serveren": (
        "Invalid resource parameter: does not match this MCP server."
    ),
    ("for mange OAuth-klientregistreringer fra denne tilkoblingen. Vent litt og prøv igjen."): (
        "Too many OAuth client registrations from this connection. Please wait and try again."
    ),
    "MCP-endepunktet bruker POST med JSON-RPC 2.0 og tilbyr ikke GET-SSE-strøm.": (
        "The MCP endpoint uses POST with JSON-RPC 2.0 and does not offer a GET SSE stream."
    ),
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
    "lånet er avsluttet og kan ikke endres": "The loan is closed and cannot be edited.",
    "kan ikke endre gjeldskonto når lånet har aktive bokførte hendelser": (
        "Cannot change the liability account while the loan has active posted events."
    ),
    ("kan ikke endre hovedstol når utbetalingen er bokført. Reverser utbetalingen først"): (
        "Cannot change principal after drawdown has been posted. Reverse the drawdown first."
    ),
    (
        "kan ikke slette et lån som har aktive bokførte hendelser. "
        "Reverser hendelsene først, eller slett lånet med reversering og begrunnelse"
    ): (
        "Cannot delete a loan with active posted events. "
        "Reverse the events first, or delete the loan with reversal and a written reason."
    ),
    "lånet har ingen aktive bokførte hendelser å reversere. Slett lånet direkte i stedet": (
        "The loan has no active posted events to reverse. Delete the loan directly instead."
    ),
    "første forfallsdato kan ikke være før startdatoen": (
        "First due date cannot be earlier than the start date."
    ),
    "fleksible lån har ingen fast nedbetalingsplan": (
        "Flexible loans do not have a fixed amortisation schedule."
    ),
    "løpetid (måneder) må oppgis for lån med nedbetalingsplan": (
        "Term (months) is required for loans with an amortisation schedule."
    ),
    "første forfallsdato må oppgis for lån med nedbetalingsplan": (
        "First due date is required for loans with an amortisation schedule."
    ),
    "rentekonto må oppgis": "Interest account must be specified.",
    "lånet har opprinnelig hovedstol 0,00 kr. Bruk utvidelse av lån i stedet": (
        "The loan has an initial principal of 0.00 NOK. Use loan expansion instead."
    ),
    "lånet er avsluttet og kan ikke utvides": "The loan is closed and cannot be expanded.",
    "lånet er avsluttet og kan ikke bokføre renter eller gebyr": (
        "The loan is closed and cannot post interest or fees."
    ),
    "summen av renter og gebyr må være større enn null": (
        "The sum of interest and fees must be greater than zero."
    ),
    (
        "påløpt rente mot konto 2960 kan ikke kombineres med gebyr. "
        "Før gebyret som betaling eller lagt til lånet"
    ): (
        "Accrued interest against account 2960 cannot be combined with fees. "
        "Post the fee as a bank payment or added to the loan."
    ),
    (
        "kan ikke reversere utvidelsen eller kapitaliserte renter før avdrag som "
        "dekker beløpet er reversert"
    ): (
        "Cannot reverse the loan expansion or capitalised interest before "
        "repayments covering the amount are reversed."
    ),
    "Returadresse (redirect_url) må oppgis for selskapsgodkjenning.": (
        "A redirect URL (redirect_url) is required for company onboarding."
    ),
    "Støttede land for bankintegrasjon er NO, SE og DK.": (
        "Supported countries for bank integration are NO, SE, and DK."
    ),
    ("Selskapet må først ha fullført selskapsgodkjenning før utenlandsbetalinger kan aktiveres."): (
        "The company must complete company approval before international payments can be enabled."
    ),
    (
        "Selskapet er registrert med kun kontoinformasjon (AIS). "
        "Oppgrader til full bankintegrasjon før utenlandsbetalinger kan aktiveres."
    ): (
        "The company is registered for account information only (AIS). "
        "Upgrade to full bank integration before enabling international payments."
    ),
    (
        "Selskapet bruker «Kun kontoinformasjon (AIS)» (kun lesetilgang). "
        "Aktiver direkte betalinger under Innstillinger → Tilkoblinger → "
        "Bankintegrasjon for å sende direkte bankbetalinger."
    ): (
        "The company uses 'Account information only (AIS)' (read-only). "
        "Enable direct payments under Settings -> Connections -> "
        "Bank integration to send direct bank payments."
    ),
    (
        "Selskapet har allerede full bankintegrasjon (kontoinformasjon og direkte "
        "betalinger). Avslutt bankintegrasjonen først hvis du vil registrere på nytt "
        "med kun kontoinformasjon."
    ): (
        "This company already has full bank integration (account information and direct "
        "payments). Cancel the bank integration first if you want to re-register with "
        "account information only."
    ),
    (
        "Selskapet har allerede en pågående selskapsgodkjenning hos ZTL. "
        "Fullfør den eller avbryt den først."
    ): (
        "This company already has an active company approval at ZTL. Finish it or cancel it first."
    ),
    (
        "Dette organisasjonsnummeret finnes allerede i ZTLs onboarding-register "
        "(for eksempel fra en tidligere påbegynt eller avbrutt selskapsgodkjenning). "
        "Fullfør selskapsgodkjenningen hos ZTL for å koble til banken, eller kontakt "
        "kontakt@myntos.no for hjelp."
    ): (
        "This organisation number already exists in ZTL's onboarding registry "
        "(for example from an earlier started or cancelled company approval). "
        "Complete company approval at ZTL to connect your bank, or contact "
        "kontakt@myntos.no for help."
    ),
    (
        "DNB Bedrift krever din 7-tegns bruker-ID (2 bokstaver og 5 siffer, "
        "f.eks. TB12345 eller TX12345), ikke fødselsnummer. Du finner den i "
        "DNB Nettbank Bedrift under navnet ditt."
    ): (
        "DNB Business requires your 7-character corporate user ID (2 letters and 5 digits, "
        "e.g. TB12345 or TX12345), not your national ID number. You can find it in "
        "DNB Nettbank Bedrift under your name."
    ),
    ("Ugyldig bruker-ID for valgt bank. Kontroller at bruker-ID-en stemmer med bankens format."): (
        "Invalid user ID for the selected bank. Check that the user ID matches the bank's format."
    ),
    (
        "Privatkonto (PRIVATE) støttes ikke for denne selskapsformen eller banken. "
        "Velg «Bedriftskonto (BUSINESS)»."
    ): (
        "Private accounts (PRIVATE) are not supported for this company type or bank. "
        "Choose 'Business account (BUSINESS)'."
    ),
    ("Ugyldig organisasjonsnummer for valgt bank. Kontroller at organisasjonsnummeret stemmer."): (
        "Invalid organisation number for the selected bank. Check that the org. number matches."
    ),
    (
        "Banken fant ingen konto for oppgitt bruker-ID og organisasjonsnummer. "
        "Kontroller bruker-ID i banken og eventuelt valg av bankgren."
    ): (
        "The bank found no account for the given user ID and organisation number. "
        "Check the bank user ID and bank branch selection if applicable."
    ),
    (
        "Bankens innlogging er midlertidig opptatt "
        "(ofte fordi en annen godkjenning allerede pågår). "
        "Vent et øyeblikk og prøv igjen."
    ): (
        "Bank authentication is temporarily unavailable (often because another approval is already "
        "in progress). Wait a moment and try again."
    ),
    (
        "Bankens daglige grense for automatiske oppdateringer uten innlogget bruker "
        "(PSD2, maks 4 per døgn) er nådd. Prøv igjen fra nettleseren din, eller vent til "
        "neste døgn."
    ): (
        "The bank's daily limit for automatic updates without a signed-in user "
        "(PSD2, max 4 per 24 hours) has been reached. Try again from your browser, "
        "or wait until the next day."
    ),
    # Cash-flow spreadsheet import row statuses & validation messages
    "klar for bokføring": "ready to post",
    "mulig duplikat av allerede bokført betaling": (
        "possible duplicate of an already-posted payment"
    ),
    (
        "høy mva: overstiger vanlig sats for beløpet, avgiftsfritt fradrag føres på egen linje. "
        "Sjekk mot fakturaen"
    ): (
        "high VAT: exceeds the standard rate for the amount; the VAT-free deduction is booked "
        "on a separate line. Check against the invoice"
    ),
    "øresavrunding, justeres automatisk uten mva": (
        "rounding difference, adjusted automatically without VAT"
    ),
    "delvis mva, splittes automatisk i to linjer": (
        "partial VAT, split automatically into two lines"
    ),
    "Excel-filen inneholder ingen ark": "The Excel file contains no sheets.",
    "Filen inneholder ingen betalingsrader under kolonneoverskriftene": (
        "The file contains no payment rows below the column headers."
    ),
    (
        "Fant ikke kolonneoverskriftene (Dato, Retning, Kategori, Beløp inkl. mva). "
        "Bruk importmalen uten å endre kolonneoverskriftene i rad 3."
    ): (
        "Could not find the column headers (Date, Direction, Category, Amount incl. VAT). "
        "Use the import template without changing the column headers in row 3."
    ),
    # Open Banking / ZTL FX warnings, timing notes, and failure messages
    (
        "Nettleserens User-Agent mangler. "
        "Denne bankoperasjonen må utføres fra en aktiv brukersesjon."
    ): (
        "The browser User-Agent header is missing. "
        "This bank operation must be performed from an active user session."
    ),
    "Forfallsdato for utenlandsbetaling kan ikke ligge tilbake i tid.": (
        "Due date for a cross-border payment cannot be in the past."
    ),
    (
        "Internasjonal betalingstjeneste er stengt i helgen "
        "(fredag kl. 23:00 til mandag kl. 08:00). Prøv igjen fra mandag kl. 08:00."
    ): (
        "International payments are closed over the weekend "
        "(Friday 23:00 to Monday 08:00 Oslo time). Try again from Monday at 08:00."
    ),
    (
        "Internasjonal betalingstjeneste er stengt i helgen "
        "(fredag kl. 23:00 til mandag kl. 08:00)."
    ): (
        "International payments are closed over the weekend "
        "(Friday 23:00 to Monday 08:00 Oslo time)."
    ),
    "SPOT-betaling som opprettes fredag etter kl. 16:00 blir utført førstkommende mandag.": (
        "SPOT payments created on Friday after 16:00 (Oslo time) are executed on the "
        "following Monday."
    ),
    (
        "Dette er en terminbetaling (FWD) med bindende valutakursavtale. "
        "Kansellering etter godkjenning vil medføre kanselleringsgebyr."
    ): (
        "This is a forward (FWD) payment with a binding foreign-exchange contract. "
        "Cancelling after approval will incur a cancellation fee."
    ),
    (
        "Ved godkjenning av utenlandsbetaling med valutaveksling inngår du en bindende "
        "valutakursavtale. Kansellering kan medføre kanselleringsgebyr."
    ): (
        "By approving a cross-border payment with currency conversion, you enter a binding "
        "foreign-exchange contract. Cancellation may incur a cancellation fee."
    ),
    (
        "Forfallsdato for lønn kan ikke ligge tilbake i tid. "
        "Velg i dag eller en fremtidig virkedag."
    ): ("Payroll due date cannot be in the past. Choose today or a future business day."),
    (
        "Fristen for lønnsutbetaling med utbetaling i dag var kl. 11:00. "
        "Sett forfallsdato til neste virkedag og prøv igjen."
    ): (
        "The cutoff for same-day salary payout was 11:00 (Oslo time). "
        "Set the due date to the next business day and try again."
    ),
    "Lønn godkjent før kl. 11:00 utbetales normalt til ansattkonto ca. kl. 15:30 i dag.": (
        "Payroll approved before 11:00 is normally credited to employee accounts "
        "around 15:30 today."
    ),
    (
        "Lønn opprettet før kl. 23:59 med forfall i morgen krediteres normalt "
        "ansattkonto mellom kl. 09:30 og 10:00."
    ): (
        "Payroll created before 23:59 with due date tomorrow is normally credited to employee "
        "accounts between 09:30 and 10:00."
    ),
    (
        "Norske og utenlandske lønnsutbetalinger må signeres separat "
        "med to egne BankID-godkjenninger."
    ): (
        "Norwegian and international salary payouts must be signed separately "
        "with two BankID approvals."
    ),
    (
        "Lønnsutbetaling og forskuddstrekk til Skatteetaten må godkjennes i to separate "
        "BankID-signeringer."
    ): (
        "Salary payout and withholding tax (forskuddstrekk) to Skatteetaten must be approved "
        "in two separate BankID signings."
    ),
    "Oppgi minst en betalingslinje.": "Provide at least one payment line.",
    "Oppgi enten KID eller betalingsmelding, ikke begge deler samtidig.": (
        "Provide either a KID reference or a payment message, not both."
    ),
    "Organisasjonsnummer kan ikke overstyres i produksjon.": (
        "Organisation number cannot be overridden in production."
    ),
    "Test-organisasjonsnummer må bestå av 8 til 12 sifre.": (
        "Test organisation number must consist of 8 to 12 digits."
    ),
    (
        "Selskapet mangler organisasjonsnummer. "
        "Registrer organisasjonsnummer under Selskapet først."
    ): (
        "The company has no organisation number. "
        "Register an organisation number under Company settings first."
    ),
    "Mottakers kontonummer mangler. Oppgi et gyldig kontonummer eller IBAN.": (
        "Recipient account number is missing. Provide a valid bank account number or IBAN."
    ),
    "Kontonummeret er ugyldig eller støttes ikke av banken.": (
        "The bank account number is invalid or not supported by the bank."
    ),
    "Ugyldig norsk kontonummer (BBAN). Kontroller at alle 11 sifre stemmer.": (
        "Invalid Norwegian bank account number (BBAN). Check that all 11 digits are correct."
    ),
    "Ugyldig IBAN-kontonummer. Kontroller landkode og kontrollsifre.": (
        "Invalid IBAN account number. Check the country code and check digits."
    ),
    "Ugyldig BIC/SWIFT-kode for banken.": "Invalid BIC/SWIFT code for the bank.",
    "Forfallsdato kan ikke ligge tilbake i tid eller være ugyldig.": (
        "Due date cannot be in the past or invalid."
    ),
    "KID-nummeret ble avvist av banken. Kontroller at mottakerkontoen har OCR-avtale.": (
        "The KID reference was rejected by the bank. Check that the recipient account has an "
        "OCR agreement."
    ),
    "KID/OCR-referansen er ugyldig eller mottakerkontoen mangler OCR-avtale.": (
        "The KID/OCR reference is invalid or the recipient account lacks an OCR agreement."
    ),
    "Mottakerkontoen har ikke OCR-avtale for KID. Bruk vanlig melding i stedet.": (
        "The recipient account does not have an OCR agreement for KID. Use a regular payment "
        "message instead."
    ),
    (
        "ugyldig KID-format. Velg «dato_faktura» (dato + fakturanummer), "
        "«aar_faktura» (år + fakturanummer), «faktura» (kun fakturanummer) "
        "eller «unik» (unik KID uten mønster)"
    ): (
        "invalid KID format. Choose 'dato_faktura' (date + invoice number), "
        "'aar_faktura' (year + invoice number), 'faktura' (invoice number only), "
        "or 'unik' (unique KID without pattern)"
    ),
    "ugyldig kontrollsiffermetode for KID. Velg «mod10» eller «mod11»": (
        "invalid KID check-digit scheme. Choose 'mod10' or 'mod11'"
    ),
    "KID-lengde må være et heltall mellom 4 og 25 siffer": (
        "KID length must be a whole number between 4 and 25 digits"
    ),
    (
        "KID-lengde for dato + fakturanummer må være mellom 10 og 25 siffer. "
        "Velg formatet «År + fakturanummer» eller «Kun fakturanummer» for kortere KID"
    ): (
        "KID length for date + invoice number must be between 10 and 25 digits. "
        "Choose 'Year + invoice number' or 'Invoice number only' for a shorter KID"
    ),
    (
        "KID-lengde for år + fakturanummer må være mellom 6 og 25 siffer. "
        "Velg formatet «Kun fakturanummer» for kortere KID"
    ): (
        "KID length for year + invoice number must be between 6 and 25 digits. "
        "Choose 'Invoice number only' for a shorter KID"
    ),
    (
        "KID-lengde for unik KID uten mønster må være mellom 8 og 25 siffer. "
        "Velg formatet «Kun fakturanummer» for kortere KID"
    ): (
        "KID length for unique non-pattern KID must be between 8 and 25 digits. "
        "Choose 'Invoice number only' for a shorter KID"
    ),
    "KID-lengde må være mellom 4 og 25 siffer": ("KID length must be between 4 and 25 digits"),
    "Selskapet er allerede onboardet hos ZTL.": "This company is already onboarded with ZTL.",
    "Selskapet er deaktivert hos ZTL. Kontakt ZTL support for å åpne det igjen.": (
        "This company is disabled at ZTL. Contact ZTL support to re-enable it."
    ),
    (
        "Utenlandsbetalinger er ikke aktivert for dette selskapet hos ZTL ennå. "
        "Start aktivering av utenlandsbetalinger først."
    ): (
        "International payments are not enabled for this company at ZTL yet. "
        "Start international payments activation first."
    ),
    "Banksamtykket har utløpt. Opprett et nytt samtykke med BankID.": (
        "The bank consent has expired. Create a new consent with BankID."
    ),
    "Banksamtykket er tilbakekalt. Opprett et nytt samtykke med BankID.": (
        "The bank consent has been revoked. Create a new consent with BankID."
    ),
    "Banksamtykket er ikke gyldig for denne operasjonen. Forny samtykket med BankID.": (
        "The bank consent is not valid for this operation. Renew the consent with BankID."
    ),
    "Det er ikke tilstrekkelig dekning på kontoen for denne betalingen.": (
        "Insufficient funds in the account for this payment."
    ),
    "Valutamarkedet er stengt i helgen. Prøv igjen fra mandag kl. 08:00.": (
        "The foreign exchange market is closed over the weekend. Try again from Monday at 08:00."
    ),
    "Valutakursen har utløpt. Hent en ny valutakurs før du godkjenner betalingen.": (
        "The exchange rate quote has expired. Refresh the quote before approving the payment."
    ),
    # Direct JSONResponse 422/502 error details
    "asynkron validering feilet hos Skatteetaten": (
        "Asynchronous validation failed at Skatteetaten."
    ),
    # MVA registration / submission & A-melding / A07 / payroll warnings
    (
        "Selskapet er ikke merket som registrert i Merverdiavgiftsregisteret. "
        "Et selskap som ikke er registrert, sender ikke ordinær mva-melding "
        "(velg omvendt avgiftsplikt for kjøp av fjernleverbare tjenester fra utlandet)."
    ): (
        "This company is not marked as registered in the Norwegian VAT Register. "
        "An unregistered company does not submit an ordinary VAT return "
        "(choose reverse charge for remote services purchased from abroad)."
    ),
    "Selskapet er ikke merket som registrert i Merverdiavgiftsregisteret for denne terminen.": (
        "This company is not marked as registered in the Norwegian VAT Register for this period."
    ),
    "Klarte ikke å hente tilgangstoken fra Maskinporten for a-melding.": (
        "Could not obtain an access token from Maskinporten for A-melding."
    ),
    (
        "PDF-importen registrerer bekreftede måneder og sumtall til avstemming. "
        "For å importere ansatte og arbeidsforhold-ID automatisk, bruk "
        "«Hent direkte fra Skatteetaten (A07)» eller last opp A07 som JSON eller XML."
    ): (
        "PDF import records confirmed months and totals for reconciliation. "
        "To import employees and employment IDs automatically, use "
        "'Fetch directly from Skatteetaten (A07)' or upload A07 as JSON or XML."
    ),
    (
        "A07-rapporten inneholder ingen inntektsmottakere. Kontroller at rapporten er "
        "bestilt med inntektsmottakere inkludert."
    ): (
        "The A07 report contains no income recipients. Check that the report was ordered "
        "with income recipients included."
    ),
    (
        "Virksomhetsnummer (underenhet) mangler i lønnsinnstillingene. Det kreves før "
        "a-meldingen kan sendes til Skatteetaten."
    ): (
        "Sub-entity organisation number (virksomhetsnummer) is missing in payroll settings. "
        "It is required before A-melding can be submitted to Skatteetaten."
    ),
    # Sales invoice VAT exemption reasons & date-change warnings
    "Avgiftsfritt salg, jf. merverdiavgiftsloven kapittel 6.": (
        "Zero-rated supply, cf. Norwegian VAT Act Chapter 6."
    ),
    "Omsetningen er unntatt fra merverdiavgiftsloven, jf. lovens kapittel 3.": (
        "Supply exempt from the Norwegian VAT Act, cf. Chapter 3."
    ),
    "Utførsel av varer og tjenester, jf. merverdiavgiftsloven §§ 6-21 og 6-22.": (
        "Export of goods and services, cf. Norwegian VAT Act §§ 6-21 and 6-22."
    ),
    "Selger er ikke registrert i Merverdiavgiftsregisteret.": (
        "Seller is not registered in the Norwegian VAT Register."
    ),
    "Omvendt avgiftsplikt \u2013 Merverdiavgift ikke beregnet": (
        "Reverse charge \u2013 VAT not calculated"
    ),
    # Common manual voucher / opening balance findings
    "det manuelle bilaget kan ikke føres slik det er. Se funnene": (
        "The manual voucher cannot be posted as entered. See the findings."
    ),
    # Tolletaten (Altinn 3 Correspondence API)
    "tolldeklarasjonsfilen gjelder et annet organisasjonsnummer enn dette selskapet": (
        "This customs declaration file belongs to a different organisation number than "
        "this company."
    ),
    "ZIP-filen inneholder ugyldig filsti": "The ZIP archive contains an invalid file path.",
    "ZIP-filen er skadet eller ugyldig": "The ZIP archive is corrupted or invalid.",
    "Passordbeskyttede ZIP-filer støttes ikke": (
        "Password-protected ZIP archives are not supported."
    ),
    "Nøstede ZIP-arkiver støttes ikke": "Nested ZIP archives are not supported.",
    "En fil i ZIP-arkivet er for stor (maks 10 MB)": (
        "A file inside the ZIP archive is too large (max 10 MB)."
    ),
    "ZIP-arkivet er for stort utpakket (maks 20 MB)": (
        "The extracted ZIP archive is too large (max 20 MB)."
    ),
    "ZIP-filen inneholder ingen XML- eller CSV-filer": (
        "The ZIP archive does not contain any XML or CSV files."
    ),
    "ugyldig år for henting av tolldeklarasjoner": (
        "Invalid year for fetching customs declarations."
    ),
    "tidsrommet kan ikke overstige 366 dager per henting": (
        "The date range cannot exceed 366 days per pull."
    ),
    (
        "Altinn avviste tilgangen til Tolletatens deklarasjonsoversikt. "
        "Kontroller at systembrukeren har godkjent ressursen deklarasjonsoversikt-altinn3."
    ): (
        "Altinn refused access to Norwegian Customs' declaration summary. "
        "Verify that the system user has approved the resource deklarasjonsoversikt-altinn3."
    ),
    "Klarte ikke å hente deklarasjonsoversikt fra Altinn og Tolletaten akkurat nå.": (
        "Could not fetch the declaration summary from Altinn and Norwegian Customs right now."
    ),
    (
        "Klarte ikke å hente tilgang fra Maskinporten for Tolletaten. "
        "Kontroller at systembrukeren er aktiv i Altinn."
    ): (
        "Could not obtain Maskinporten access for Norwegian Customs. "
        "Verify that the system user is active in Altinn."
    ),
    "Klarte ikke å veksle token hos Altinn for henting fra Tolletaten.": (
        "Could not exchange the token with Altinn for fetching from Norwegian Customs."
    ),
    "Ugyldig Altinn-referanse (UUID).": "Invalid Altinn reference (UUID).",
    "Ugyldig organisasjonsnummer for Altinn-oppslag.": (
        "Invalid organisation number for Altinn lookup."
    ),
    "Klarte ikke å nå Altinn Correspondence API.": (
        "Could not reach the Altinn Correspondence API."
    ),
    "Uventet svar fra Altinn Correspondence API.": (
        "Unexpected response from the Altinn Correspondence API."
    ),
    "Vedlegget fra Altinn er for stort (maks 10 MB).": (
        "The attachment from Altinn is too large (max 10 MB)."
    ),
    # NAV LPS Inntektsmelding & Sykmelding
    "NAV-integrasjonen (Maskinporten) er ikke konfigurert i denne installasjonen.": (
        "The NAV integration (Maskinporten) is not configured in this deployment."
    ),
    (
        "Selskapet mangler godkjent Altinn-systembruker med tilgang til NAV Inntektsmelding. "
        "Opprett eller oppdater systembruker under Innstillinger for selskapet → Altinn-tilkobling."
    ): (
        "The company lacks an approved Altinn system user with access to NAV Inntektsmelding. "
        "Create or update the system user under Company settings → Altinn connection."
    ),
    "Klarte ikke å hente tilgangstoken fra Maskinporten for NAV.": (
        "Could not obtain a Maskinporten access token for NAV."
    ),
    "finner ikke NAV-forespørselen om inntektsmelding": (
        "NAV income report request (forespørsel) not found."
    ),
    "finner ikke NAV-sykmeldingen": "NAV medical certificate (sykmelding) not found.",
    "ugyldig NAV-tjeneste; velg sykepenger, foreldrepenger eller sif": (
        "Invalid NAV service; choose sykepenger, foreldrepenger, or sif."
    ),
    "velg minst en NAV-tjeneste (sykepenger, foreldrepenger eller sif)": (
        "Select at least one NAV service (sykepenger, foreldrepenger, or sif)."
    ),
    "til-dato kan ikke være før fra-dato": "To date cannot be earlier than from date.",
    "sykmeldingen er allerede importert til fraværslisten": (
        "This medical certificate has already been imported to the absence list."
    ),
    (
        "sykmeldingen er ikke koblet til en ansatt i Myntos ennå; legg til den ansatte "
        "under Lønn først eller oppgi employee_id"
    ): (
        "This medical certificate is not matched to an employee in Myntos yet; add the employee "
        "under Payroll first or supply employee_id."
    ),
    (
        "forespørselen er ikke koblet til en ansatt i Myntos ennå; legg til den ansatte "
        "under Lønn først eller oppgi employee_id"
    ): (
        "This request is not matched to an employee in Myntos yet; add the employee under Payroll "
        "first or supply employee_id."
    ),
    "forespørselen mangler første fraværsdag; opprett utkastet manuelt med startdato": (
        "This request is missing a first absence day; create the draft manually with a start date."
    ),
    "det finnes allerede et inntektsmeldingsutkast for denne NAV-forespørselen": (
        "An income report draft already exists for this NAV request."
    ),
    (
        "utkastet må være koblet til en NAV-forespørsel (nav_forespoersel_id) for å "
        "hente A-inntekt fra NAV"
    ): (
        "The draft must be linked to a NAV request (nav_forespoersel_id) to fetch A-inntekt "
        "figures from NAV."
    ),
    "aarsak_innsending må være «Ny» eller «Endring»": (
        "aarsak_innsending must be «Ny» or «Endring»."
    ),
    (
        "inntektsmeldingen er allerede sendt til NAV; oppgi aarsak_innsending='Endring' "
        "for å sende en endringsmelding"
    ): (
        "This income report has already been sent to NAV; set aarsak_innsending='Endring' to "
        "submit a revised report."
    ),
    "refusjonskrav for omsorgspenger uten NAV-forespørsel krever omsorgspenger_info": (
        "Care benefit refund claims without a NAV request require omsorgspenger_info."
    ),
    (
        "utkastet mangler kobling til en NAV-forespørsel (nav_forespoersel_id); "
        "hent forespørsler fra NAV først"
    ): (
        "The draft is not linked to a NAV request (nav_forespoersel_id); fetch requests from "
        "NAV first."
    ),
    "oppgi telefonnummer for kontaktperson (contact_phone) før innsending til NAV": (
        "Enter a contact phone number (contact_phone) before submitting to NAV."
    ),
    "månedsinntekt må være større enn 0 kr før innsending til NAV": (
        "Monthly income must be greater than 0 NOK before submitting to NAV."
    ),
    "NAV avviste inntektsmeldingen fordi den allerede er sendt inn (duplikat).": (
        "NAV rejected the income report because it has already been submitted (duplicate)."
    ),
    "utkastet er ikke sendt til NAV ennå (mangler nav_innsending_id)": (
        "The draft has not been submitted to NAV yet (missing nav_innsending_id)."
    ),
    "ugyldig UUID for NAV-forespørsels-ID": "Invalid UUID for NAV request ID.",
    "ugyldig NAV-tjeneste for inntektsmelding": "Invalid NAV service for income report.",
    "Uventet svar fra NAV (ugyldig JSON).": "Unexpected response from NAV (invalid JSON).",
    "Uventet svar fra NAV ved henting av A-inntekt.": (
        "Unexpected response from NAV when fetching A-inntekt."
    ),
    (
        "NAV avviste tilgangen. Kontroller at Altinn-systembrukeren har tilgang til "
        "riktig NAV-tjeneste."
    ): (
        "NAV refused access. Verify that the Altinn system user has access to the required "
        "NAV service."
    ),
    "Klarte ikke å nå NAVs tjeneste for sykmeldinger.": (
        "Could not reach NAV's medical certificate service."
    ),
    "Uventet svar fra NAV ved henting av sykmeldinger.": (
        "Unexpected response from NAV when fetching medical certificates."
    ),
    "Sykmeldings-PDF fra NAV overstiger maksgrensen på 10 MB.": (
        "The medical certificate PDF from NAV exceeds the 10 MB limit."
    ),
    "Klarte ikke å hente sykmeldings-PDF fra NAV.": (
        "Could not fetch the medical certificate PDF from NAV."
    ),
    "NAV returnerte ikke en gyldig PDF-fil for sykmeldingen.": (
        "NAV did not return a valid PDF file for the medical certificate."
    ),
    "Klarte ikke å nå NAVs tjeneste for inntektsmeldingsforespørsler (sykepenger).": (
        "Could not reach NAV's sickness benefit income report request service."
    ),
    "Uventet svar fra NAV ved henting av forespørsler (sykepenger).": (
        "Unexpected response from NAV when fetching sickness benefit requests."
    ),
    "Klarte ikke å hente A-inntekt-grunnlag fra NAV (sykepenger).": (
        "Could not fetch A-inntekt figures from NAV (sickness benefit)."
    ),
    "Klarte ikke å sende inntektsmelding til NAV (sykepenger).": (
        "Could not submit the sickness benefit income report to NAV."
    ),
    "NAV returnerte ingen innsendings-ID for inntektsmeldingen.": (
        "NAV did not return a submission ID for the income report."
    ),
    "Klarte ikke å hente status for inntektsmelding fra NAV (sykepenger).": (
        "Could not fetch income report status from NAV (sickness benefit)."
    ),
    "Uventet svar fra NAV ved statussjekk for inntektsmelding.": (
        "Unexpected response from NAV when checking income report status."
    ),
    "Klarte ikke å nå NAVs tjeneste for inntektsmeldingsforespørsler (foreldrepenger).": (
        "Could not reach NAV's parental benefit income report request service."
    ),
    "Uventet svar fra NAV ved henting av forespørsler (foreldrepenger).": (
        "Unexpected response from NAV when fetching parental benefit requests."
    ),
    "Klarte ikke å hente A-inntekt-grunnlag fra NAV (foreldrepenger).": (
        "Could not fetch A-inntekt figures from NAV (parental benefit)."
    ),
    "Klarte ikke å sende inntektsmelding til NAV (foreldrepenger).": (
        "Could not submit the parental benefit income report to NAV."
    ),
    "Uventet svar fra NAV ved innsending av inntektsmelding (foreldrepenger).": (
        "Unexpected response from NAV when submitting the parental benefit income report."
    ),
    "NAV returnerte ingen inntektsmeldings-ID (foreldrepenger).": (
        "NAV did not return an income report ID (parental benefit)."
    ),
    "Klarte ikke å hente status for inntektsmelding fra NAV (foreldrepenger).": (
        "Could not fetch income report status from NAV (parental benefit)."
    ),
    "Uventet svar fra NAV ved statussjekk (foreldrepenger).": (
        "Unexpected response from NAV when checking parental benefit status."
    ),
    "Klarte ikke å nå NAVs tjeneste for inntektsmeldingsforespørsler (sykdom i familien).": (
        "Could not reach NAV's family illness income report request service."
    ),
    "Uventet svar fra NAV ved henting av forespørsler (sykdom i familien).": (
        "Unexpected response from NAV when fetching family illness requests."
    ),
    "Klarte ikke å hente A-inntekt-grunnlag fra NAV (sykdom i familien).": (
        "Could not fetch A-inntekt figures from NAV (family illness)."
    ),
    "Klarte ikke å sende inntektsmelding til NAV (sykdom i familien).": (
        "Could not submit the family illness income report to NAV."
    ),
    "Klarte ikke å sende refusjonskrav for omsorgspenger til NAV.": (
        "Could not submit the care benefit refund claim to NAV."
    ),
    "NAV returnerte ingen inntektsmeldings-ID (sykdom i familien).": (
        "NAV did not return an income report ID (family illness)."
    ),
    "Klarte ikke å hente status for inntektsmelding fra NAV (sykdom i familien).": (
        "Could not fetch income report status from NAV (family illness)."
    ),
    "Uventet svar fra NAV ved statussjekk (sykdom i familien).": (
        "Unexpected response from NAV when checking family illness status."
    ),
    # Aksjonærregisteroppgaven (RF-1086) findings & domain validation errors
    "En utenlandsk aksjonær uten UTL-ID må ha navn og landkode.": (
        "A foreign shareholder without a UTL ID must have both a name and a country code."
    ),
    "Selskapet har ingen aksjeklasse registrert ennå. Legg til aksjeklassen "
    "(vanligvis 01 Ordinære aksjer) eller hent fra fjorårets oppgave.": (
        "No share class is registered yet. Add the share class (usually 01 Ordinary shares) "
        "or import last year's return."
    ),
    "Selskapet har ingen aksjeklasse registrert ennå.": ("No share class is registered yet."),
    "Ingen kontakt-e-post er satt. Oppgi en e-postadresse før innsending slik "
    "at Skatteetaten kan sende kvittering og eventuelle tilbakemeldinger.": (
        "No contact email address is set. Enter an email address before submitting so "
        "Skatteetaten can send receipts and any follow-up messages."
    ),
    "Ved likvidasjon av selskapet må utgående aksjekapital og aksjer være 0.": (
        "When the company is liquidated, closing share capital and share count must be 0."
    ),
    "aksjeklassekode må være en gyldig kode fra Skatteetatens liste (01 til 13)": (
        "Share class code must be a valid code from Skatteetaten's list (01 to 13)."
    ),
    "ISIN kan bare inneholde bokstaver og siffer (maks 35 tegn)": (
        "ISIN may only contain letters and digits (maximum 35 characters)."
    ),
    "ISIN ved fusjon/fisjon må ha formatet NO etterfulgt av 10 siffer "
    "(for eksempel NO0010000001)": (
        "ISIN for mergers/demergers must follow the format NO followed by 10 digits "
        "(for example NO0010000001)."
    ),
    "klokkeslett må ha formatet TT:MM:SS (for eksempel 12:00:00)": (
        "Event time must use the format HH:MM:SS (for example 12:00:00)."
    ),
    "fødselsnummer eller D-nummer må være 11 siffer": (
        "Norwegian national ID (fødselsnummer) or D-number must be 11 digits."
    ),
    "fødselsnummeret har feil kontrollsiffer": (
        "The national ID (fødselsnummer) has an invalid check digit."
    ),
    "utenlandsk aksjonær-ID må ha formen UTL etterfulgt av 9 siffer": (
        "Foreign shareholder ID must be formatted as UTL followed by 9 digits."
    ),
    "inngående aksjer, pålydende og aksjekapital kan ikke være negative": (
        "Opening shares, par value, and share capital cannot be negative."
    ),
    "navnet på aksjeklassen kan ikke være tomt": "The share class name cannot be empty.",
    "inngående antall aksjer kan ikke være negativt": (
        "Opening number of shares cannot be negative."
    ),
    "pålydende kan ikke være negativt": "Par value cannot be negative.",
    "inngående aksjekapital kan ikke være negativ": "Opening share capital cannot be negative.",
    "inngående overkurs kan ikke være negativ": "Opening share premium cannot be negative.",
    "aksjeklassen har registrerte hendelser og kan ikke slettes før disse er fjernet": (
        "This share class has recorded events and cannot be deleted until those events are removed."
    ),
    "aksjonærtype må være «person», «selskap» eller «utenlandsk»": (
        'Shareholder type must be "person", "selskap", or "utenlandsk".'
    ),
    "navn på aksjonæren må fylles ut": "Enter the shareholder's name.",
    "aksjonæren er knyttet til hendelser og kan ikke slettes før hendelsene er fjernet": (
        "This shareholder is linked to recorded events and cannot be deleted until those events "
        "are removed."
    ),
    "ukjent hendelsestype for aksjeeierboken": (
        "Unknown corporate event type for the share register."
    ),
    "rolle på hendelseslinje må være mottaker eller avgiver": (
        "Event line role must be buyer/recipient or seller/transferor."
    ),
    "antall aksjer på en linje kan ikke være negativt": (
        "The number of shares on an event line cannot be negative."
    ),
    "kildeskatt-prosent må være mellom 0 og 100": (
        "Withholding tax percentage must be between 0 and 100."
    ),
    "Selskapet har flere aksjeklasser. Oppgi hvilken aksjeklasse som skal sendes inn.": (
        "This company has multiple share classes. Select which share class to submit."
    ),
    "Oppgi en kontakt-e-post før innsending av aksjonærregisteroppgaven.": (
        "Enter a contact email address before submitting the shareholder register return."
    ),
    "Selskapet har ikke en godkjent Altinn-systembruker for aksjonærregisteroppgaven "
    "ennå. Opprett og godkjenn systembrukeren under Innstillinger for selskapet.": (
        "This company does not yet have an approved Altinn system user for the shareholder "
        "register return. Create and approve the system user under Company settings."
    ),
    "Fant ingen gyldige RF-1086- eller RF-1086-U-skjemaer i de opplastede filene.": (
        "No valid RF-1086 or RF-1086-U forms were found in the uploaded files."
    ),
    # --- Skatteetaten Skattekort & A-melding + Payroll validation ---
    "Skatteetaten Skattekort API er ikke konfigurert på denne installasjonen.": (
        "The Skatteetaten Tax Card (Skattekort) API is not configured in this deployment."
    ),
    "Skatteetaten Skattekort API er ikke konfigurert i denne installasjonen. "
    "Registrer skattekort manuelt på den ansatte.": (
        "The Skatteetaten Tax Card (Skattekort) API is not configured in this deployment. "
        "Register the tax card manually on the employee."
    ),
    "Skatteetaten avviste forespørselen om skattekort (mangler gyldig tilgang). "
    "Kontroller at selskapets Altinn-systembruker har tilgang til "
    "«Skattekort til arbeidsgiver» (tilgangspakke Lønn).": (
        "Skatteetaten refused the tax card request (missing valid access). "
        "Verify that the company's Altinn system user has access to "
        '"Skattekort til arbeidsgiver" (access package Lønn).'
    ),
    "Skatteetaten avviste skattekortbestillingen fordi opplysningene ikke validerte.": (
        "Skatteetaten rejected the tax card order because the request data failed validation."
    ),
    "Skatteetaten klarte ikke å tolke skattekortbestillingen.": (
        "Skatteetaten could not parse the tax card order."
    ),
    "Ugyldig bestillingsreferanse ved henting av skattekort fra Skatteetaten.": (
        "Invalid order reference when fetching tax cards from Skatteetaten."
    ),
    "Skatteetaten krevde arbeidsgiver i skattekortbestillingen.": (
        "Skatteetaten required an employer entry in the tax card order."
    ),
    "Ugyldig organisasjonsnummer for skattekortbestilling.": (
        "Invalid organisation number for the tax card order."
    ),
    "Ingen gyldige 11-sifrede fødselsnumre å bestille skattekort for.": (
        "No valid 11-digit national ID numbers to order tax cards for."
    ),
    "Skatteetaten har ikke åpnet skattekort for valgt inntektsår ennå, "
    "eller inntektsåret er ugyldig.": (
        "Skatteetaten has not opened tax cards for the selected income year yet, "
        "or the income year is invalid."
    ),
    "Skatteetaten avviste forespørselen om skattekort.": (
        "Skatteetaten rejected the tax card request."
    ),
    "Skatteetaten bruker litt tid på å klargjøre skattekortene. Prøv igjen om et øyeblikk.": (
        "Skatteetaten needs a moment to prepare the tax cards. Please try again shortly."
    ),
    "Klarte ikke å nå Skatteetatens tjeneste for skattekort.": (
        "Could not reach Skatteetaten's tax card service."
    ),
    "Klarte ikke å hente bestilte skattekort fra Skatteetaten.": (
        "Could not fetch ordered tax cards from Skatteetaten."
    ),
    "Uventet svar fra Skatteetaten ved bestilling av skattekort.": (
        "Unexpected response from Skatteetaten when ordering tax cards."
    ),
    "Uventet svar fra Skatteetaten ved henting av skattekort.": (
        "Unexpected response from Skatteetaten when fetching tax cards."
    ),
    "Skatteetaten returnerte ingen bestillingsreferanse for skattekortbestillingen.": (
        "Skatteetaten returned no order reference for the tax card order."
    ),
    "Klarte ikke å hente tilgangstoken fra Maskinporten for skattekort.": (
        "Could not obtain a Maskinporten access token for tax cards."
    ),
    "ingen aktive ansatte å hente skattekort for": ("No active employees to fetch tax cards for."),
    "ugyldig inntektsår for skattekort": "Invalid income year for tax card.",
    "ugyldig skattekorttype. Velg tabellkort, prosentkort, frikort, kildeskatt eller mangler.": (
        "Invalid tax card type. Choose tabellkort, prosentkort, frikort, kildeskatt, or mangler."
    ),
    "prosentsats for biinntekt må være mellom 0 og 100": (
        "Secondary income tax percentage must be between 0 and 100."
    ),
    "prosentsats må være mellom 0 og 100": "Tax percentage must be between 0 and 100.",
    "frikortbeløp må være 0 eller større": (
        "Tax exemption card (frikort) limit must be 0 or higher."
    ),
    "brukt frikortbeløp kan ikke være negativt": (
        "Used tax exemption card (frikort) amount cannot be negative."
    ),
    # --- Skatteetaten A-melding / A03 / A07 client & service ---
    "Skatteetaten A-melding API er ikke konfigurert på denne installasjonen.": (
        "The Skatteetaten A-melding API is not configured in this deployment."
    ),
    "Skatteetaten A-melding API er ikke konfigurert i denne installasjonen": (
        "The Skatteetaten A-melding API is not configured in this deployment."
    ),
    "Skatteetaten A-melding API er ikke konfigurert i denne installasjonen. "
    "Du kan laste ned A02 XML og levere manuelt i Altinn.": (
        "The Skatteetaten A-melding API is not configured in this deployment. "
        "You can download the A02 XML and submit it manually in Altinn."
    ),
    "Skatteetaten A-melding API er ikke konfigurert i denne installasjonen. "
    "Du kan fortsatt laste opp en A07-fil (JSON eller XML) fra Altinn.": (
        "The Skatteetaten A-melding API is not configured in this deployment. "
        "You can still upload an A07 file (JSON or XML) from Altinn."
    ),
    "Klarte ikke å nå Skatteetatens tjeneste for a-melding.": (
        "Could not reach Skatteetaten's A-melding service."
    ),
    "Uventet svar fra Skatteetaten ved innsending av a-melding.": (
        "Unexpected response from Skatteetaten when submitting the A-melding."
    ),
    "Uventet svarformat fra Skatteetaten ved innsending av a-melding.": (
        "Unexpected response format from Skatteetaten when submitting the A-melding."
    ),
    "Klarte ikke å hente tilbakemelding (A03) fra Skatteetaten.": (
        "Could not fetch A03 feedback from Skatteetaten."
    ),
    "Uventet svar fra Skatteetaten ved henting av A03-tilbakemelding.": (
        "Unexpected response from Skatteetaten when fetching A03 feedback."
    ),
    "Uventet svarformat for A03-tilbakemelding.": "Unexpected response format for A03 feedback.",
    "Uventet svar fra Skatteetaten ved bestilling av avstemmingsrapport (A07).": (
        "Unexpected response from Skatteetaten when ordering the A07 reconciliation report."
    ),
    "Uventet svarformat ved bestilling av avstemmingsrapport (A07).": (
        "Unexpected response format when ordering the A07 reconciliation report."
    ),
    "Skatteetaten returnerte mangelfull bestillingsstatus for avstemmingsrapport (A07).": (
        "Skatteetaten returned an incomplete order status for the A07 reconciliation report."
    ),
    "For mange samtidige bestillinger av avstemmingsrapport (A07) hos Skatteetaten. "
    "Vent et øyeblikk og prøv igjen.": (
        "Too many concurrent A07 reconciliation report orders at Skatteetaten. "
        "Please wait a moment and try again."
    ),
    "Avstemmingsrapporten (A07) er fortsatt under utarbeidelse hos Skatteetaten. "
    "Prøv igjen om et øyeblikk.": (
        "The A07 reconciliation report is still being prepared by Skatteetaten. "
        "Please try again shortly."
    ),
    "Skatteetaten klarte ikke å generere avstemmingsrapport (A07) for valgt periode.": (
        "Skatteetaten could not generate the A07 reconciliation report for the selected period."
    ),
    "Klarte ikke å hente avstemmingsrapport (A07) fra Skatteetaten.": (
        "Could not fetch the A07 reconciliation report from Skatteetaten."
    ),
    "Uventet svar fra Skatteetaten ved henting av avstemmingsrapport (A07).": (
        "Unexpected response from Skatteetaten when fetching the A07 reconciliation report."
    ),
    "Uventet svarformat for avstemmingsrapport (A07).": (
        "Unexpected response format for the A07 reconciliation report."
    ),
    "Klarte ikke å hente tilgangstoken fra Maskinporten for A03-tilbakemelding.": (
        "Could not obtain a Maskinporten access token for A03 feedback."
    ),
    "Klarte ikke å hente tilgangstoken fra Maskinporten for A07-avstemming.": (
        "Could not obtain a Maskinporten access token for A07 reconciliation."
    ),
    "Klarte ikke å hente tilgangstoken fra Maskinporten for A07-import.": (
        "Could not obtain a Maskinporten access token for A07 import."
    ),
    "finner ikke a-meldingen": "A-melding submission not found.",
    # --- Payroll (lønn) form & domain validations ---
    "oppgi en gyldig fødselsdato (ÅÅÅÅ-MM-DD)": "Enter a valid birth date (YYYY-MM-DD).",
    "oppgi en gyldig fra-dato (ÅÅÅÅ-MM-DD)": "Enter a valid start date (YYYY-MM-DD).",
    "oppgi en gyldig til-dato (ÅÅÅÅ-MM-DD)": "Enter a valid end date (YYYY-MM-DD).",
    "oppgi en gyldig bokføringsdato (ÅÅÅÅ-MM-DD)": "Enter a valid posting date (YYYY-MM-DD).",
    "oppgi en gyldig innsendingsdato (ÅÅÅÅ-MM-DD)": "Enter a valid filing date (YYYY-MM-DD).",
    "oppgi et gyldig antall timer": "Enter a valid number of hours.",
    "oppgi en gyldig timesats i kroner": "Enter a valid hourly rate in NOK.",
    "oppgi et gyldig inntektsår mellom 2020 og 2100": (
        "Enter a valid income year between 2020 and 2100."
    ),
    "oppgi en gyldig måned mellom 1 og 12": "Enter a valid month between 1 and 12.",
    "standard utbetalingsdag må være mellom 1 og 31": (
        "Default payday must be between day 1 and day 31."
    ),
    "oppgi en gyldig feriepengesats (f.eks. 0.1200 for 12 %)": (
        "Enter a valid holiday pay rate (e.g. 0.1200 for 12%)."
    ),
    "oppgi et gyldig frikortbeløp i kroner (0 eller høyere)": (
        "Enter a valid tax exemption card (frikort) amount in NOK (0 or higher)."
    ),
    "oppgi en gyldig arbeidsgiveravgiftssats (f.eks. 0.1410)": (
        "Enter a valid employer NIC (AGA) rate (e.g. 0.1410)."
    ),
    "en API-nøkkel kan ikke sette bankkontonummer for ansatte. "
    "Personen må legge inn kontonummer selv i Myntos.": (
        "An API key cannot set employee bank account numbers. "
        "The user must enter the bank account directly in Myntos."
    ),
    "en API-nøkkel kan ikke sette eller endre bankkontonummer for ansatte. "
    "Personen må gjøre dette selv i Myntos.": (
        "An API key cannot set or change employee bank account numbers. "
        "The user must do this directly in Myntos."
    ),
    "finner ikke den ansatte": "Employee not found.",
    "den ansatte må ha et navn": "The employee must have a name.",
    "det finnes allerede en ansatt med dette fødselsnummeret i selskapet": (
        "An employee with this national ID number already exists in this company."
    ),
    "månedslønn kan ikke være negativ": "Monthly salary cannot be negative.",
    "stillingsprosent må være mellom 0 og 100": "FTE percentage must be between 0 and 100.",
    "antall timer per uke for 100 % stilling må være over 0": (
        "Hours per week for a 100% position must be greater than 0."
    ),
    "finner ikke arbeidsforholdet": "Employment record not found.",
    "arbeidsforhold-ID kan bare inneholde bokstaver (A-Z), tall og tegnene _, . eller -": (
        "Employment ID may only contain letters (A-Z), digits, and _, . or -."
    ),
    "brukeren må være medlem av selskapet før den kan kobles til en ansatt": (
        "The user must be a member of the company before being linked to an employee."
    ),
    "landkode må være to store bokstaver (for eksempel NO)": (
        "Country code must be two uppercase letters (for example NO)."
    ),
    (
        "yrkeskode (STYRK-98) må være 7 siffer (for eksempel 1310101 for daglig leder "
        "med færre enn 10 ansatte)"
    ): (
        "Occupation code (STYRK-98) must be 7 digits (for example 1310101 for managing "
        "director with fewer than 10 employees)."
    ),
    "lønnskjøringen er allerede bokført eller reversert": (
        "This payroll run has already been posted or reversed."
    ),
    "lønnskjøringen har ingen linjer å bokføre": "This payroll run has no lines to post.",
    "en tilknyttet reiseregning har blitt endret etter at lønnsutkastet ble opprettet. "
    "Oppdater utkastet før bokføring.": (
        "A linked travel claim was modified after this payroll draft was created. "
        "Refresh the draft before posting."
    ),
    "utleggstrekk eller fast trekk for en ansatt har endret seg siden utkastet ble opprettet. "
    "Oppdater utkastet før bokføring.": (
        "A garnishment or recurring deduction changed after this payroll draft was created. "
        "Refresh the draft before posting."
    ),
    "reversering av en bokført lønnskjøring krever en skriftlig begrunnelse (minst 5 tegn)": (
        "Reversing a posted payroll run requires a written reason (at least 5 characters)."
    ),
    "bare en bokført lønnskjøring som ikke er reversert kan reverseres": (
        "Only a posted payroll run that has not been reversed can be reversed."
    ),
    "finner ikke lønnsslippen": "Payslip not found.",
    "lønnsslippen genereres når lønnskjøringen er bokført": (
        "The payslip is generated once the payroll run has been posted."
    ),
    "samme reiseregning kan ikke legges til flere ganger i samme lønnskjøring": (
        "The same travel claim cannot be added more than once to the same payroll run."
    ),
    "trekk i nettolønn kan bare brukes når type er «trekk»": (
        'Net pay deduction can only be used when the type is "trekk".'
    ),
    "trekk i nettolønn kan ikke inngå i feriepengegrunnlaget": (
        "Net pay deductions cannot be included in the holiday pay basis."
    ),
    "antall timer på variabel lønnslinje er utenfor gyldig område": (
        "Number of hours on the variable payroll line is out of range."
    ),
    "sats på variabel lønnslinje er utenfor gyldig område": (
        "Rate on the variable payroll line is out of range."
    ),
    "beløp på variabel lønnslinje er utenfor gyldig område": (
        "Amount on the variable payroll line is out of range."
    ),
    "beløp på variabel lønnslinje må være over 0 kr": (
        "Amount on the variable payroll line must be greater than 0 NOK."
    ),
    "timelønn og overtid krever både antall timer og timesats større enn 0": (
        "Hourly wages and overtime require both hours and hourly rate greater than 0."
    ),
    "når timer eller sats oppgis, må både antall timer og timesats være større enn 0": (
        "When hours or rate is provided, both hours and hourly rate must be greater than 0."
    ),
    "finner ikke lønnsarten i dette selskapet": "Pay code not found in this company.",
    "finner ikke reiseregningen i dette selskapet": "Travel claim not found in this company.",
    "valgt prosjekt finnes ikke i dette selskapet": (
        "The selected project does not exist in this company."
    ),
    "kilometerstand ved slutt kan ikke være lavere enn ved start": (
        "Ending odometer reading cannot be lower than starting odometer reading."
    ),
    "sluttidspunkt for kjøreturen kan ikke være før starttidspunkt": (
        "Trip end time cannot be earlier than trip start time."
    ),
    "ugyldig registreringskilde for kjøretur (bruk manual eller gps)": (
        "Invalid trip tracking source (use manual or gps)."
    ),
    "ENK kjørebok inneholder bare kjørelinjer. Før bompenger som eget utlegg.": (
        "Sole proprietorship (ENK) mileage logs contain mileage lines only. "
        "Record tolls as a separate outlay."
    ),
    "ENK kjørebok kan ikke tas med i lønnskjøring": (
        "Sole proprietorship (ENK) mileage logs cannot be included in a payroll run."
    ),
    "reversering av feriepengejustering krever en skriftlig begrunnelse (minst 5 tegn)": (
        "Reversing a holiday pay adjustment requires a written reason (at least 5 characters)."
    ),
    "finner ikke NAV-refusjonskravet": "NAV refund claim not found.",
    "feriepengerefusjon kan ikke være negativ": "Holiday pay refund amount cannot be negative.",
    "AGA-sats må være mellom 0 og 0.30": "Employer NIC (AGA) rate must be between 0 and 0.30.",
    "AGA-refusjon kan ikke være negativ": "Employer NIC (AGA) refund cannot be negative.",
    "bare bokførte NAV-refusjonskrav som ikke er utbetalt eller reversert kan "
    "registreres som utbetalt": (
        "Only booked NAV refund claims that have not been paid or reversed can be marked as paid."
    ),
    "bare bokførte eller utbetalte NAV-refusjoner kan reverseres": (
        "Only booked or paid NAV refund claims can be reversed."
    ),
    "NAV-refusjonskravet har ingen u-reverserte bilag å reversere": (
        "This NAV refund claim has no unreversed vouchers to reverse."
    ),
    # Wave 1 exact translations (MVA, Aksjonærregisteroppgaven, ZTL, Firmakort, Shopify, Security)
    (
        "denne meldingen har allerede en Altinn-instans; kontroller status i Altinn og "
        "kontroller meldingen på nytt hvis den ikke ble sendt"
    ): (
        "This VAT return already has an Altinn instance; check its status in Altinn and "
        "revalidate the return if it was not submitted."
    ),
    # --- Audit pass-2: A-melding ---
    "Selskapets organisasjonsnummer ble endret under innsendingen av a-melding. Prøv igjen.": (
        "The company's organisation number changed during A-melding submission. Try again."
    ),
    "Selskapets organisasjonsnummer ble endret under henting av A07. Prøv igjen.": (
        "The company's organisation number changed while fetching the A07 report. Try again."
    ),
    "Tilbakemeldingen (A03) i Altinn tilhører et annet organisasjonsnummer.": (
        "The feedback report (A03) in Altinn belongs to a different organisation number."
    ),
    (
        "A07-filen inneholder en arbeidsforhold-ID med ugyldige tegn "
        "(kun bokstavene A-Z, tall og _, . eller - er tillatt)."
    ): (
        "The A07 file contains an employment ID with invalid characters "
        "(only letters A-Z, digits, and _, . or - are allowed)."
    ),
    "beløp på a-melding må være et gyldig tall": "A-melding amounts must be valid numbers.",
    # --- Audit pass-2: Avstemming (skatt_booking), Periodisering & Anlegg ---
    "Beløpet må være et gyldig beløp": "The amount must be a valid amount.",
    "Fastsatt skatt må være et gyldig beløp": "Assessed tax must be a valid amount.",
    "Fastsatt skatt er for stort": "Assessed tax is too large.",
    "Fastsatt skatt kan ikke ha brøkdeler av et øre": (
        "Assessed tax cannot have fractions of an øre."
    ),
    "Renter må være et gyldig beløp": "Interest must be a valid amount.",
    "Renter er for stort": "Interest amount is too large.",
    "Renter kan ikke ha brøkdeler av et øre": "Interest cannot have fractions of an øre.",
    "Betalt forskuddsskatt må være et gyldig beløp": "Paid advance tax must be a valid amount.",
    "Betalt forskuddsskatt er for stort": "Paid advance tax is too large.",
    "Betalt forskuddsskatt kan ikke ha brøkdeler av et øre": (
        "Paid advance tax cannot have fractions of an øre."
    ),
    "Tidligere avsatt skatt (2500) må være et gyldig beløp": (
        "Previously accrued tax (2500) must be a valid amount."
    ),
    "Tidligere avsatt skatt (2500) er for stort": ("Previously accrued tax (2500) is too large."),
    "Tidligere avsatt skatt (2500) kan ikke ha brøkdeler av et øre": (
        "Previously accrued tax (2500) cannot have fractions of an øre."
    ),
    "forskuddsskatten kan ikke bokføres med oppgitte beløp": (
        "Advance tax cannot be posted with the specified amount."
    ),
    "kostprisen må være et gyldig beløp": "Cost price must be a valid amount.",
    "kostprisen er for stort": "Cost price is too large.",
    "tilskuddet må være et gyldig beløp": "Grant must be a valid amount.",
    "tilskuddet er for stort": "Grant is too large.",
    "inngående verdi må være et gyldig beløp": "Opening value must be a valid amount.",
    "inngående verdi er for stort": "Opening value is too large.",
    "utrangeringsverdien må være et gyldig beløp": "Residual value must be a valid amount.",
    "utrangeringsverdien er for stort": "Residual value is too large.",
    "salgssummen må være et gyldig beløp": "Sale proceeds must be a valid amount.",
    "salgssummen er for stort": "Sale proceeds is too large.",
    "nedskrivningsbeløpet må være et gyldig beløp": "Write-down amount must be a valid amount.",
    "nedskrivningsbeløpet er for stort": "Write-down amount is too large.",
    (
        "leveringsdatoen kan ikke settes etter allerede bokførte regnskapsmessige "
        "avskrivninger eller nedskrivninger. Reverser hendelsene først"
    ): (
        "The delivery date cannot be set after already posted accounting depreciation or "
        "write-downs. Reverse those events first."
    ),
    (
        "startdato for avskrivning kan ikke settes etter allerede bokførte månedlige "
        "avskrivninger. Reverser hendelsene først"
    ): (
        "The depreciation start date cannot be set after already posted monthly depreciation. "
        "Reverse those events first."
    ),
    (
        "avgangsdatoen kan ikke være i en måned før allerede bokførte månedlige "
        "avskrivninger. Reverser avskrivningene først"
    ): (
        "The disposal date cannot be in a month prior to already posted monthly depreciation. "
        "Reverse the depreciation entries first."
    ),
    "avgangsdatoen kan ikke være før en bokført nedskrivning. Reverser nedskrivningen først": (
        "The disposal date cannot be before a posted write-down. Reverse the write-down first."
    ),
    # --- Audit pass-2: Bank matching, PDF import, rules & pain.001 / pain.002 ---
    "ugyldig saldo i PDF-importen": "Invalid balance in the PDF import.",
    "avstemmingen på banklinjen ble endret samtidig. Prøv igjen": (
        "The bank line reconciliation was modified concurrently. Please try again."
    ),
    "mva-beløpet er for stort": "The VAT amount is too large.",
    "minstebeløp er for stort": "Minimum amount is too large.",
    "maksbeløp er for stort": "Maximum amount is too large.",
    "minstebeløp må være et gyldig tall": "Minimum amount must be a valid number.",
    "maksbeløp må være et gyldig tall": "Maximum amount must be a valid number.",
    "beløpet må være større enn null": "The amount must be greater than zero.",
    "beløpet kan ikke ha mer enn to desimaler (hele øre)": (
        "The amount cannot have more than two decimal places (whole øre)."
    ),
    "beløpet overstiger maksgrensen for betalingsfiler": (
        "The amount exceeds the maximum limit for payment files."
    ),
    "betalingsreferanse (MsgId) mangler for pain.001-fil": (
        "Payment reference (MsgId) is missing for the pain.001 file."
    ),
    "selskapsnavn mangler for pain.001-fil": "Company name is missing for the pain.001 file.",
    "betalingslinjene i en pain.001-fil må ha unike EndToEndId-referanser": (
        "Payment lines in a pain.001 file must have unique EndToEndId references."
    ),
    "betalingsbunten er allerede betalt via PSD2 og kan ikke eksporteres som pain.001": (
        "The payment batch has already been paid via PSD2 and cannot be exported as pain.001."
    ),
    "pain.002-filen inneholder ingen transaksjoner som samsvarer med denne betalingsbunten": (
        "The pain.002 file contains no transactions matching this payment batch."
    ),
    "en leverandørfaktura i betalingsbunten finnes ikke lenger og kan ikke eksporteres": (
        "A supplier invoice in the payment batch no longer exists and cannot be exported."
    ),
    # --- Audit pass-2: Byrå, Konsern, Budsjett & Klima ---
    "klientoversikten må åpnes i Myntos, ikke fra ansatt- eller timelisteportalen.": (
        "The client overview must be opened in Myntos, not from the employee or timesheet portal."
    ),
    "månedspris må være et gyldig tall": "Monthly fee must be a valid number.",
    "timepris må være et gyldig tall": "Hourly rate must be a valid number.",
    "månedspris kan ha maksimalt to desimaler (øre)": (
        "Monthly fee may have at most two decimal places (øre)."
    ),
    "timepris kan ha maksimalt to desimaler (øre)": (
        "Hourly rate may have at most two decimal places (øre)."
    ),
    "månedspris kan ikke være negativ": "Monthly fee cannot be negative.",
    "timepris kan ikke være negativ": "Hourly rate cannot be negative.",
    "månedspris overstiger tillatt maksimumsbeløp": (
        "Monthly fee exceeds the maximum allowed amount."
    ),
    "timepris overstiger tillatt maksimumsbeløp": (
        "Hourly rate exceeds the maximum allowed amount."
    ),
    "finner ikke konsernet": "Company group not found.",
    "finner ikke konsernselskapet": "Group member company not found.",
    "finner ikke elimineringslinjen": "Elimination line not found.",
    (
        "Kan ikke legge til selskapet fordi det skaper en sirkulær eierstruktur "
        "(mor/datter-løkke) i konsernet"
    ): (
        "Cannot add the company because it creates a circular ownership structure "
        "(parent/subsidiary loop) in the group."
    ),
    "Konsernnavn må fylles ut": "Group name is required.",
    "Rolle i konsernet må være 'mor' eller 'datter'": (
        "Group role must be 'mor' (parent) or 'datter' (subsidiary)."
    ),
    "Eierandel må være mellom 0,01 % og 100,00 %": (
        "Ownership percentage must be between 0.01% and 100.00%."
    ),
    "Eierandel for morselskap må være 100,00 %": (
        "Ownership percentage for a parent company must be 100.00%."
    ),
    "Selskapet er allerede lagt til i konsernet": (
        "This company has already been added to the group."
    ),
    "Konsernet har allerede et morselskap": "The group already has a parent company.",
    "Morselskapet kan ikke legges til som datterselskap i eget konsern": (
        "The parent company cannot be added as a subsidiary in its own group."
    ),
    "Regnskapsår må være mellom 2000 og 2100": "Financial year must be between 2000 and 2100.",
    "Kontonummer må oppgis (maks 32 tegn)": "Account number is required (max 32 characters).",
    "Beskrivelse av elimineringen må fylles ut": "Elimination description is required.",
    "Debet og kredit må være endelige beløp innenfor tillatt område": (
        "Debit and credit must be finite amounts within the allowed range."
    ),
    "Debet og kredit kan ikke være negative": "Debit and credit cannot be negative.",
    "Enten debet eller kredit må være større enn null": (
        "Either debit or credit must be greater than zero."
    ),
    "Før enten debet eller kredit på hver elimineringslinje": (
        "Enter either debit or credit on each elimination line."
    ),
    "Konsernet har ingen registrerte selskaper": "The group has no registered companies.",
    "Antall ansatte må være et heltall": "Number of employees must be an integer.",
    "Retning for konsernbidrag må være 'avgitt' eller 'mottatt'": (
        "Group contribution direction must be 'avgitt' (given) or 'mottatt' (received)."
    ),
    "Konsernbidrag beløp må være større enn null": (
        "Group contribution amount must be greater than zero."
    ),
    "Oppgi minst en deltaker for deltakerfastsetting": (
        "Provide at least one partner for partner tax assessment."
    ),
    "Innkjøpt FoU må være et endelig tall innenfor tillatt område": (
        "Purchased R&D must be a finite number within the allowed range."
    ),
    "Andre direkte prosjektkostnader må være et endelig tall innenfor tillatt område": (
        "Other direct project costs must be a finite number within the allowed range."
    ),
    "Annen offentlig støtte må være et endelig tall innenfor tillatt område": (
        "Other public grants must be a finite number within the allowed range."
    ),
    "Interne FoU-timer må være et endelig tall innenfor tillatt område": (
        "Internal R&D hours must be a finite number within the allowed range."
    ),
    "Intern timesats må være et endelig tall innenfor tillatt område": (
        "Internal hourly rate must be a finite number within the allowed range."
    ),
    "Konsernbidrag beløp må være et endelig tall innenfor tillatt område": (
        "Group contribution amount must be a finite number within the allowed range."
    ),
    (
        "Givers skattepliktige inntekt før konsernbidrag må være et endelig tall "
        "innenfor tillatt område"
    ): (
        "Contributor's taxable income before group contribution must be a finite number "
        "within the allowed range."
    ),
    "Netto rentekostnad må være et endelig tall innenfor tillatt område": (
        "Net interest expense must be a finite number within the allowed range."
    ),
    "Netto renter til nærstående må være et endelig tall innenfor tillatt område": (
        "Net interest to related parties must be a finite number within the allowed range."
    ),
    "Skattemessig EBITDA må være et endelig tall innenfor tillatt område": (
        "Tax EBITDA must be a finite number within the allowed range."
    ),
    "Alminnelig inntekt før rentebegrensning må være et endelig tall innenfor tillatt område": (
        "Ordinary income before interest limitation must be a finite number "
        "within the allowed range."
    ),
    "Skattemessige avskrivninger må være et endelig tall innenfor tillatt område": (
        "Tax depreciation must be a finite number within the allowed range."
    ),
    "Egenkapitalandel selskap (%) må være et endelig tall innenfor tillatt område": (
        "Company equity ratio (%) must be a finite number within the allowed range."
    ),
    "Egenkapitalandel konsern (%) må være et endelig tall innenfor tillatt område": (
        "Group equity ratio (%) must be a finite number within the allowed range."
    ),
    "Selskapets skattepliktige resultat må være et endelig tall innenfor tillatt område": (
        "Company taxable result must be a finite number within the allowed range."
    ),
    "Selskapets netto formue må være et endelig tall innenfor tillatt område": (
        "Company net wealth must be a finite number within the allowed range."
    ),
    "Skjermingsrente (%) må være et endelig tall innenfor tillatt område": (
        "Shielding interest rate (%) must be a finite number within the allowed range."
    ),
    "scenarionavn kan ikke inneholde linjeskift eller kontrolltegn": (
        "Scenario name cannot contain line breaks or control characters."
    ),
    "scenarionavn kan ikke inneholde tegnet ':'": (
        "Scenario name cannot contain the ':' character."
    ),
    "arsbelop må være et gyldig tall innenfor tillatt område": (
        "Annual amount must be a valid number within the allowed range."
    ),
    "justering_prosent må være et gyldig tall innenfor tillatt område": (
        "Adjustment percentage must be a valid number within the allowed range."
    ),
    "Scope må være 'scope_1', 'scope_2' eller 'scope_3'": (
        "Scope must be 'scope_1', 'scope_2', or 'scope_3'."
    ),
    "Kategori og beskrivelse må fylles ut": "Category and description are required.",
    "Kategori kan være høyst 80 tegn": "Category can be at most 80 characters.",
    "Beskrivelse kan være høyst 255 tegn": "Description can be at most 255 characters.",
    "Aktivitetsmengde må være et endelig tall innenfor tillatt område": (
        "Activity quantity must be a finite number within the allowed range."
    ),
    "Aktivitetsmengde kan ikke være negativ": "Activity quantity cannot be negative.",
    "CO2e-utslipp (kg) må være et endelig tall innenfor tillatt område": (
        "CO2e emissions (kg) must be a finite number within the allowed range."
    ),
    "CO2e-utslipp (kg) kan ikke være negativt": "CO2e emissions (kg) cannot be negative.",
    "Beregnet CO2e-utslipp overstiger tillatt maksimumsverdi": (
        "Calculated CO2e emissions exceed the maximum allowed value."
    ),
    "finner ikke klimaregistreringen": "Climate entry not found.",
    # --- Audit pass-2: Faktura, Reminders, Tilbud, Lager, Passkeys & Mottak ---
    "valutakursen er for høy": "The exchange rate is too high.",
    "fakturarabatten i kroner er for høy": "The invoice discount amount in NOK is too high.",
    "antallet er for høyt": "The quantity is too high.",
    "prisen er for høy": "The unit price is too high.",
    "linjebeløpet er for høyt": "The line amount is too high.",
    "kreditnotaen gir et omregnet beløp på 0,00 kr i NOK": (
        "The credit note converts to NOK 0.00."
    ),
    "beløpet er for høyt": "The amount is too high.",
    "fakturadatoen må ha et firesifret årstall": "The invoice date must have a four-digit year.",
    "beløpet er ikke et gyldig tall": "The amount is not a valid number.",
    "purregebyr er for høyt": "The reminder fee is too high.",
    "purrings-PDF ble ikke funnet i lagringen": "The reminder PDF was not found in storage.",
    "ugyldig signaturteller i authenticatorData": "Invalid sign counter in authenticatorData.",
    "batchnummer kan ikke starte med reservert prefiks VARETELLING- eller REV-VARETELLING-": (
        "Batch number cannot start with reserved prefix VARETELLING- or REV-VARETELLING-."
    ),
    "beløpet har brøkdeler av et øre": "The amount has fractions of an øre.",
    "maksbeløp på regelen må være større enn 0 og høyst 10 000 000 kr": (
        "Maximum rule amount must be greater than 0 and at most NOK 10,000,000."
    ),
    # --- Audit pass-2: Open Banking / ZTL approvals ---
    (
        "Forskuddstrekk for denne lønnskjøringen er allerede betalt i regnskapet "
        "og kan ikke godkjennes i BankID."
    ): (
        "Tax withholding for this payroll run is already paid in the ledger "
        "and cannot be approved in BankID."
    ),
    (
        "Lønnsutbetalingen for denne lønnskjøringen er allerede betalt i regnskapet "
        "og kan ikke godkjennes i BankID."
    ): (
        "Salary payout for this payroll run is already paid in the ledger "
        "and cannot be approved in BankID."
    ),
    "Banksamtykket for den opprinnelige betalingen mangler.": (
        "The bank consent for the original payment is missing."
    ),
    "Betalingen er allerede under kansellering og kan ikke kanselleres på nytt.": (
        "This payment is already being cancelled and cannot be cancelled again."
    ),
    # --- Audit pass-2: Leverandør, Attestering, Avtaler & Firmakort ---
    "reverseringsdato er utenfor gyldig år": "Reversal date is outside the valid year range.",
    "Årlig avtaleverdi må være et gyldig tall": "Annual contract value must be a valid number.",
    "Årlig avtaleverdi er for høyt": "Annual contract value is too high.",
    "Husleie må være et gyldig tall": "Rent must be a valid number.",
    "Husleie er for høyt": "Rent is too high.",
    "Felleskostnader må være et gyldig tall": "Common costs must be a valid number.",
    "Felleskostnader er for høyt": "Common costs is too high.",
    "Depositum må være et gyldig tall": "Security deposit must be a valid number.",
    "Depositum er for høyt": "Security deposit is too high.",
    "KPI-basisindeks må være et gyldig tall": "CPI base index must be a valid number.",
    "KPI-basisindeks er for høy": "CPI base index is too high.",
    "Ny KPI-indeks må være et gyldig tall": "New CPI index must be a valid number.",
    "Ny KPI-indeks er for høy": "New CPI index is too high.",
    "Beregnet ny husleie er for høy": "Calculated new rent is too high.",
    "leverandørfakturaen finnes ikke lenger": "The supplier invoice no longer exists.",
    (
        "beløpet på leverandørfakturaen har endret seg etter innsending til attestering. "
        "Trekk tilbake og send inn fakturaen på nytt"
    ): (
        "The amount on the supplier invoice has changed since it was submitted for approval. "
        "Withdraw and resubmit the invoice."
    ),
    (
        "beløpet på reiseregningen har endret seg etter innsending til attestering. "
        "Trekk tilbake og send inn kravet på nytt"
    ): (
        "The amount on the travel claim has changed since it was submitted for approval. "
        "Withdraw and resubmit the claim."
    ),
    "nok_amount må være lik transaksjonsbeløpet for korttransaksjoner i NOK": (
        "nok_amount must equal the transaction amount for card transactions in NOK."
    ),
    "valutakurs må være 1 for korttransaksjoner i NOK": (
        "Exchange rate must be 1 for card transactions in NOK."
    ),
    # --- Audit pass-2: Koblinger ---
    "hendelsen har beløp eller antall utenfor tillatt område": (
        "The event has an amount or quantity outside the allowed range."
    ),
    "tilkoblingen ble endret under synkronisering. Prøv igjen": (
        "The connection was modified during synchronisation. Please try again."
    ),
    "ugyldig synkroniseringsdato (må være mellom 1971-01-01 og 9998-12-31)": (
        "Invalid sync date (must be between 1971-01-01 and 9998-12-31)."
    ),
    (
        "Shopify-domene: nettadressen kan ikke inneholde sti-parametere, "
        "omvendt skråstrek eller «..»"
    ): ("Shopify domain: the URL cannot contain path parameters, backslashes, or '..'."),
    (
        "Nettbutikkens adresse: nettadressen kan ikke inneholde sti-parametere, "
        "omvendt skråstrek eller «..»"
    ): ("Store URL: the URL cannot contain path parameters, backslashes, or '..'."),
    "Vipps returnerte en ugyldig oppgjørskonto-ID": (
        "Vipps returned an invalid settlement ledger ID."
    ),
    "Zettle returnerte ugyldig beløp": "Zettle returned an invalid amount.",
    "Zettle returnerte ugyldig antall": "Zettle returned an invalid quantity.",
    # --- Audit pass-2: Fravær, NAV Inntektsmelding & HR ---
    "utkastet ble endret mens A-inntekt ble hentet fra NAV; prøv på nytt": (
        "The draft was modified while fetching A-inntekt from NAV; please try again."
    ),
    "utkastet ble endret eller sendt på nytt mens status ble hentet fra NAV": (
        "The draft was modified or resubmitted while fetching status from NAV."
    ),
    "NAV Inntektsmelding krever et 9-sifret organisasjonsnummer.": (
        "NAV income report requires a 9-digit organisation number."
    ),
    "oppgi både startdato og sluttdato for arbeidsgiverperioden": (
        "Provide both start date and end date for the employer-paid period."
    ),
    "overstyrt månedsinntekt må være et gyldig ikke-negativt beløp": (
        "Overridden monthly income must be a valid non-negative amount."
    ),
    "refusjonsbeløp per måned må være et gyldig ikke-negativt beløp": (
        "Monthly reimbursement amount must be a valid non-negative amount."
    ),
    "bortfalte naturalytelser må være et gyldig ikke-negativt beløp": (
        "Discontinued benefits in kind must be a valid non-negative amount."
    ),
    "feriepengerefusjon må være et gyldig ikke-negativt beløp": (
        "Holiday pay reimbursement must be a valid non-negative amount."
    ),
    "månedslønn må være et gyldig ikke-negativt beløp": (
        "Monthly salary must be a valid non-negative amount."
    ),
    "timesats må være et gyldig ikke-negativt beløp": (
        "Hourly rate must be a valid non-negative amount."
    ),
    "verdi i NOK må være et gyldig ikke-negativt beløp": (
        "Value in NOK must be a valid non-negative amount."
    ),
    "refusjonsbeløpet må være et gyldig beløp i kroner": (
        "The reimbursement amount must be a valid amount in NOK."
    ),
    "midlertidig ansettelse krever en sluttdato (arbeidsmiljøloven § 14-6)": (
        "Temporary employment requires an end date (Working Environment Act § 14-6)."
    ),
    # --- Audit pass-2: Cashflow, Parties, Timer & Reise ---
    "beskrivelsen kan ikke være tom": "The description cannot be empty.",
    "kunne ikke generere et ledig nummer": "Could not generate an available number.",
    "kostnadsbeløp er utenfor gyldig område": "Cost amount is outside the valid range.",
    "påslag (%) er utenfor gyldig område": "Markup (%) is outside the valid range.",
    "timepris er utenfor gyldig område": "Hourly rate is outside the valid range.",
    "prosentandel er utenfor gyldig område": "Percentage is outside the valid range.",
    "beløp (NOK) er utenfor gyldig område": "Amount (NOK) is outside the valid range.",
    "fremdrift (%) er utenfor gyldig område": "Progress (%) is outside the valid range.",
    "standard timepris er utenfor gyldig område": "Default hourly rate is outside the valid range.",
    "timebudsjett er utenfor gyldig område": "Hours budget is outside the valid range.",
    "fastpris er utenfor gyldig område": "Fixed price is outside the valid range.",
    "kostnadsbudsjett (NOK) er utenfor gyldig område": (
        "Cost budget (NOK) is outside the valid range."
    ),
    "intern kostpris per time er utenfor gyldig område": (
        "Internal hourly cost rate is outside the valid range."
    ),
    "normalarbeidstid per uke er utenfor gyldig område": (
        "Normal weekly working hours is outside the valid range."
    ),
    "overtidssats 50 % er utenfor gyldig område": "50% overtime rate is outside the valid range.",
    "overtidssats 100 % er utenfor gyldig område": (
        "100% overtime rate is outside the valid range."
    ),
    "timelønnssats er utenfor gyldig område": "Hourly wage rate is outside the valid range.",
    "inngående fleksitidssaldo er utenfor gyldig område": (
        "Opening flexitime balance is outside the valid range."
    ),
    "kilometer er utenfor gyldig område": "Kilometres is outside the valid range.",
    "beløp i utenlandsk valuta er for stort": "Foreign currency amount is too large.",
    "bruttobeløp for utlegg er for stort": "Gross expense amount is too large.",
    "bompenger er for stort": "Toll charges amount is too large.",
    "valutakurs er for stort": "Exchange rate is too large.",
    "kilometerstand ved start er for stort": "Starting odometer reading is too large.",
    "kilometerstand ved slutt er for stort": "Ending odometer reading is too large.",
    "omregnet beløp i NOK er for stort": "Converted amount in NOK is too large.",
    "beregnet valutakurs er for høy": "Calculated exchange rate is too high.",
    "samlet beløp på kravet er for stort": "Total claim amount is too large.",
    "bompenger må være et gyldig desimaltall": "Toll charges must be a valid decimal number.",
    "bompenger kan ikke være negativt": "Toll charges cannot be negative.",
    (
        "kravet ligger til attestering og kan ikke godkjennes direkte før forespørselen "
        "er behandlet eller trukket tilbake"
    ): (
        "This claim is awaiting approval and cannot be approved directly until the approval "
        "request is processed or withdrawn."
    ),
    (
        "kravet ligger til attestering og kan ikke bokføres før forespørselen er godkjent "
        "eller trukket tilbake"
    ): (
        "This claim is awaiting approval and cannot be posted until the approval request "
        "is approved or withdrawn."
    ),
    (
        "kravet ligger til attestering og kan ikke utbetales før forespørselen er godkjent "
        "eller trukket tilbake"
    ): (
        "This claim is awaiting approval and cannot be paid out until the approval request "
        "is approved or withdrawn."
    ),
    (
        "kravet ligger til attestering og kan ikke endres før forespørselen er trukket "
        "tilbake eller avvist"
    ): (
        "This claim is awaiting approval and cannot be edited until the approval request "
        "is withdrawn or rejected."
    ),
    (
        "kravet ligger til attestering og kan ikke slettes før forespørselen er trukket "
        "tilbake eller avvist"
    ): (
        "This claim is awaiting approval and cannot be deleted until the approval request "
        "is withdrawn or rejected."
    ),
    **DOMAIN_EXTRA_EXACT_EN,
    **REVIEW_EXTRA_EXACT_EN,
    **WAVES_EXTRA_EXACT_EN,
    **ANALYSE_EXACT_EN,
    **SKATT_EXACT_EN,
    **TOLL_EXACT_EN,
    **FINDINGS_EXACT_EN,
}

# Pattern-based translations that preserve dynamic values (numbers, emails, scopes, dates).
_PATTERNS_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    *DOMAIN_EXTRA_PATTERNS_EN,
    *REVIEW_EXTRA_PATTERNS_EN,
    *WAVES_EXTRA_PATTERNS_EN,
    *ANALYSE_PATTERNS_EN,
    *SKATT_PATTERNS_EN,
    *TOLL_PATTERNS_EN,
    *FINDINGS_PATTERNS_EN,
    (
        re.compile(
            r"^e-fakturaen har flere ulike mva-satser \((.+?)\) og kan ikke bokføres med "
            r"én mva-kode \((.+?)\) uten å oppgi linjer \(lines\) eller eksplisitt "
            r"mva-beløp \(vat_amount\)\. Del beløpet på én linje per mva-sats, eller bruk "
            r"mva-kode 0 hvis ingen mva skal fradragsføres$"
        ),
        r"This e-invoice has multiple VAT rates (\1) and cannot be booked with a single VAT code "
        r"(\2) without splitting across lines (lines) or supplying an explicit VAT amount "
        r"(vat_amount). Split the total into one line per VAT rate, or use VAT code 0 if no "
        r"input VAT should be deducted.",
    ),
    (
        re.compile(r"^manglende påkrevd felt «(.+?)»$"),
        r"Missing required field '\1'.",
    ),
    (
        re.compile(r"^ugyldig beløp i feltet «(.+?)»$"),
        r"Invalid amount in field '\1'.",
    ),
    (
        re.compile(r"^ugyldig mva-sats i feltet «(.+?)»$"),
        r"Invalid VAT rate in field '\1'.",
    ),
    (
        re.compile(r"^ugyldig heltall i feltet «(.+?)»$"),
        r"Invalid integer in field '\1'.",
    ),
    (
        re.compile(r"^feltet «(.+?)» kan ikke være negativt$"),
        r"Field '\1' cannot be negative.",
    ),
    (
        re.compile(r"^feltet «(.+?)» må være en liste$"),
        r"Field '\1' must be a list.",
    ),
    (
        re.compile(r"^hver rad i «(.+?)» må være et JSON-objekt$"),
        r"Each row in '\1' must be a JSON object.",
    ),
    (
        re.compile(r"^konto (.+?) brukes av (.+?) selv og kan ikke velges for et bilag$"),
        r"Account \1 is reserved by \2 and cannot be selected for a voucher.",
    ),
    (
        re.compile(
            r"^inntektskonto (.+?) kan ikke brukes på en leverandørfaktura "
            r"på konto 2400\. Velg en kostnads- eller balansekonto$"
        ),
        r"Income account \1 cannot be used on a supplier invoice on account 2400. "
        r"Choose an expense or balance-sheet account.",
    ),
    (
        re.compile(
            r"^inntektskonto (.+?) kan ikke brukes på en innkommende faktura\. "
            r"Velg en kostnads- eller balansekonto$"
        ),
        r"Income account \1 cannot be used on an incoming invoice. "
        r"Choose an expense or balance-sheet account.",
    ),
    (
        re.compile(
            r"^«(.+?)» er en Myntos-dump, ikke en Kronel-dump\. "
            r"Bruk «Automatisk gjenkjenning» eller velg «Myntos regnskapsdump \(ZIP\)» "
            r"under Eksportformat i stedet\.?$"
        ),
        r'"\1" is a Myntos dump, not a Kronel dump. Use "Automatic detection" or '
        r'choose "Myntos accounting dump (ZIP)" under Export format instead.',
    ),
    (
        re.compile(
            r"^«(.+?)» er en Kronel-dump, ikke en Myntos-dump\. "
            r"Bruk «Automatisk gjenkjenning» eller velg «Kronel regnskapsdump \(ZIP\)» "
            r"under Eksportformat i stedet\.?$"
        ),
        r'"\1" is a Kronel dump, not a Myntos dump. Use "Automatic detection" or '
        r'choose "Kronel accounting dump (ZIP)" under Export format instead.',
    ),
    (
        re.compile(
            r"^ugyldig naturalytelsestype «(.+?)»\. Velg ekom, firmabil, forsikring, "
            r"fri_bolig eller annet\.$"
        ),
        r'Invalid benefit type "\1". Choose ekom, firmabil, forsikring, fri_bolig, or annet.',
    ),
    (
        re.compile(
            r"^ugyldig drivlinje for firmabil «(.+?)»\. "
            r"Velg elbil, ladbar_hybrid, diesel eller bensin\.$"
        ),
        r'Invalid company-car drivetrain "\1". Choose elbil, ladbar_hybrid, diesel, or bensin.',
    ),
    (
        re.compile(
            r"^ugyldig trekktype «(.+?)»\. Velg utleggstrekk, bidragstrekk, "
            r"fagforening eller annet_trekk\.$"
        ),
        r'Invalid deduction type "\1". Choose utleggstrekk, bidragstrekk, '
        r"fagforening, or annet_trekk.",
    ),
    (
        re.compile(
            r"^ugyldig kategori «(.+?)»\. Velg lonn, tillegg, styrehonorar, frilanser, "
            r"kaar eller trekk\.$"
        ),
        r'Invalid category "\1". Choose lonn, tillegg, styrehonorar, frilanser, kaar, or trekk.',
    ),
    (
        re.compile(r"^lønnsart med kode «(.+?)» finnes allerede i selskapet$"),
        r'Pay code "\1" already exists in the company.',
    ),
    (
        re.compile(r"^etterfakturering av mva krever utgående mva-kode ([0-9, ]+), ikke (.+)$"),
        r"Supplemental VAT invoicing requires output VAT code \1, not \2.",
    ),
    (
        re.compile(r"^etterfakturering av mva krever gyldig salgs-mva-kode \((.+)\), ikke (.+)$"),
        r"Supplemental VAT invoicing requires a valid sales VAT code (\1), not \2.",
    ),
    (
        re.compile(
            r"^faktura (.+?) ble allerede utstedt med mva-registrering eller beregnet mva, "
            r"og skal ikke etterfaktureres$"
        ),
        r"Invoice \1 was already issued with VAT registration or VAT calculated and should not be "
        r"supplementally VAT-invoiced.",
    ),
    (
        re.compile(
            r"^faktura ((?>(?:(?! er allerede etterfakturert ).)+)) er allerede "
            r"etterfakturert \(faktura ([^)]+)\)$"
        ),
        r"Invoice \1 has already been supplementally VAT-invoiced (invoice \2).",
    ),
    (
        re.compile(r"^faktura ([^()\n]+) er allerede etterfakturert$"),
        r"Invoice \1 has already been supplementally VAT-invoiced.",
    ),
    (
        re.compile(
            r"^selskapet er ikke registrert i Merverdiavgiftsregisteret på (\S+)\. "
            r"Aktiver mva-registrering først$"
        ),
        r"The company is not registered in Merverdiavgiftsregisteret on \1. "
        r"Activate VAT registration first.",
    ),
    (
        re.compile(
            r"^selskapet var ikke mva-registrert (\S+)\. Tilbakegående avgiftsoppgjør må bokføres "
            r"på en dato fra og med registreringsdatoen$"
        ),
        r"The company was not VAT-registered on \1. Retroactive input VAT deductions must be "
        r"posted on or after the VAT registration date.",
    ),
    (
        re.compile(r"^du kan føre maksimalt (\d+) linjer i ett tilbakegående oppgjør$"),
        r"You can post at most \1 lines in a single retroactive input VAT deduction.",
    ),
    (
        re.compile(
            r"^tilbakegående avgiftsoppgjør bruker inngående mva-kode ([0-9, ]+), ikke (.+)$"
        ),
        r"Retroactive input VAT deduction uses input VAT code \1, not \2.",
    ),
    (
        re.compile(r"^konto (\S+) kan ikke brukes som motkonto i tilbakegående avgiftsoppgjør$"),
        r"Account \1 cannot be used as a contra account in a retroactive input VAT deduction.",
    ),
    (
        re.compile(r"^konto (\S+) er ikke en kostnads- eller eiendelskonto$"),
        r"Account \1 is not an expense or asset account.",
    ),
    (
        re.compile(r"^bilag (\S+) er datert (\S+), som ikke er før mva-registreringsdatoen$"),
        r"Voucher \1 is dated \2, which is not before the VAT registration date.",
    ),
    (
        re.compile(r"^bilag (\S+) er eldre enn tre år før mva-registrering \(mval § 8-6\)$"),
        r"Voucher \1 is older than three years before VAT registration (mval § 8-6).",
    ),
    (
        re.compile(r"^mva-beløpet på bilag (\S+) må være lavere enn opprinnelig kjøpsbeløp$"),
        r"The VAT amount on voucher \1 must be lower than the original purchase amount.",
    ),
    (
        re.compile(
            r"^Debet ((?>(?:(?! og kredit ).)+)) og kredit "
            r"((?>(?:(?! går ikke i null ).)+)) går ikke i null \(differanse ([^)]+)\)\.?$"
        ),
        r"Debit \1 and credit \2 do not balance (difference \3).",
    ),
    (
        re.compile(
            r"^Debet (\S+) og kredit (\S+) går ikke i null \(differanse (\S+)\)\. "
            r"Inngående balanse må balansere: eiendeler \(1000-1999, f\.eks\. bank 1920\) "
            r"føres i debet, mens egenkapital \(f\.eks\. 2000/2050\) og gjeld \(2000-2999\) "
            r"føres i kredit\.$"
        ),
        r"Debit \1 and credit \2 do not balance (difference \3). An opening balance must "
        r"balance: assets (1000-1999, e.g. bank 1920) go on debit, while equity "
        r"(e.g. 2000/2050) and liabilities (2000-2999) go on credit.",
    ),
    (
        re.compile(
            r"^Debet (\S+) og kredit (\S+) går ikke i null \(differanse (\S+)\)\. "
            r"En (?:inngående )?balanse som ikke balanserer, er nesten alltid en konto "
            r"som mangler eller står på feil side\.$"
        ),
        r"Debit \1 and credit \2 do not balance (difference \3). An opening balance that "
        r"does not balance almost always has a missing account or an amount on the wrong side.",
    ),
    (
        re.compile(r"^Begrunnelsen kan være høyst (\d+) tegn\.?$"),
        r"The explanation can be at most \1 characters.",
    ),
    (
        re.compile(r"^Et bilag kan ha høyst (\d+) linjer\.?$"),
        r"A voucher can have at most \1 lines.",
    ),
    (
        re.compile(r"^ZTL Payment avviste forespørselen ved (.+?): (.+)$"),
        r"ZTL Payment rejected the request: \2",
    ),
    (
        re.compile(r"^tittelen kan være maks (\d+) tegn$"),
        r"The title can be at most \1 characters.",
    ),
    (
        re.compile(
            r"^konto (\S+) kan ikke brukes som rentekonto; bruk en aktiv finanskostnadskonto "
            r"i 81xx-serien \(for eksempel 8150, 8159 eller 8130\)$"
        ),
        r"Account \1 cannot be used as an interest account; use an active financial expense "
        r"account in the 81xx series (for example 8150, 8159, or 8130).",
    ),
    (
        re.compile(
            r"^kontoplanen har ingen rentekonto (\S+)\. Opprett kontoen under Kontoplan, "
            r"eller bruk en standard rentekonto \(8150, 8159 eller 8130\)$"
        ),
        r"The chart of accounts has no interest account \1. Create the account under Chart of "
        r"accounts, or use a standard interest account (8150, 8159, or 8130).",
    ),
    (
        re.compile(r"^kontoplanen har ingen rentekonto (\S+)$"),
        r"The chart of accounts has no interest account \1.",
    ),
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
        re.compile(
            r"^A-melding for (\d{4}-\d{2}) er allerede sendt og godkjent fra Myntos, og kan ikke "
            r"merkes som sendt fra et annet program\.$"
        ),
        (
            r"A-melding for \1 has already been submitted and accepted from Myntos, and cannot be "
            r"marked as submitted from another program."
        ),
    ),
    (
        re.compile(
            r"^A-melding for (\d{4}-\d{2}) er allerede merket som sendt fra et annet program\.$"
        ),
        r"A-melding for \1 is already marked as submitted from another program.",
    ),
    (
        re.compile(
            r"^A-melding for (\d{4}-\d{2}) er merket som sendt fra et annet program\. Angre "
            r"merkingen først hvis du vil sende en erstatningsmelding fra Myntos\.$"
        ),
        (
            r"A-melding for \1 is marked as submitted from another program. Withdraw the mark "
            r"first if you want to submit a replacement A-melding from Myntos."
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
        re.compile(r"^integrasjonsnøkkelen kan ikke brukes fra adressen (.+?)\. En eier.*$"),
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
        re.compile(
            r"^Klarte ikke å hente skattemelding for (\d{4}) fra Skatteetaten: (.+)$",
            re.DOTALL,
        ),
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
        re.compile(r"^feil WebAuthn-type i clientDataJSON \(forventet ([^)]+)\)$"),
        r"Wrong WebAuthn type in clientDataJSON (expected \1).",
    ),
    (
        re.compile(r"^Passordet må være minst (\d+) tegn.*$", re.IGNORECASE),
        r"The password must be at least \1 characters long.",
    ),
    (
        re.compile(r"^passordet kan ikke være lengre enn (\d+) tegn.*$", re.IGNORECASE),
        r"The password cannot be longer than \1 characters.",
    ),
    (
        re.compile(
            r"^regnskapsåret (\d{4}) er avsluttet, så mva-oppgjør kan ikke bokføres der$",
            re.IGNORECASE,
        ),
        (
            r"Financial year \1 is closed, so VAT settlement vouchers cannot be posted there. "
            r"Leave VAT settlement posting unchecked for closed years."
        ),
    ),
    (
        re.compile(r"^ingen terminer i (\d{4}) er avsluttet ennå$", re.IGNORECASE),
        r"No VAT periods in \1 have ended yet.",
    ),
    (
        re.compile(r"^Mangler tilgang: (.+)$"),
        r"Missing permission: \1.",
    ),
    (
        re.compile(r"^Ugyldig organisasjonsnummer:?[ \t]*(\S.*|)$"),
        r"Invalid Norwegian organisation number (must be 9 digits passing mod-11 check): \1",
    ),
    (
        re.compile(r"^mva-beløpet \(([^)]+) kr\) må være lavere enn totalbeløpet \(([^)]+) kr\)$"),
        r"The VAT amount (\1 NOK) must be lower than the total amount (\2 NOK).",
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
        re.compile(r"^ugyldig dato (.+) \(bruk ÅÅÅÅ-MM-DD eller DD\.MM\.ÅÅÅÅ\)$"),
        r"Invalid date \1 (use YYYY-MM-DD or DD.MM.YYYY).",
    ),
    (
        re.compile(r"^ugyldig beløp (.+) \(må være et tall over 0 med høyst to desimaler\)$"),
        r"Invalid amount \1 (must be greater than 0 with at most two decimals).",
    ),
    (
        re.compile(r"^ugyldig nettobeløp (.+)$"),
        r"Invalid net amount \1.",
    ),
    (
        re.compile(
            r"^ugyldig mva-beløp (.+) "
            r"\(må være et tall på 0 eller mer med høyst to desimaler\)$"
        ),
        r"Invalid VAT amount \1 (must be 0 or higher with at most two decimals).",
    ),
    (
        re.compile(r"^ukjent kategori (.+) \(velg en kategori fra arket «Kategorier»\)$"),
        r'Unknown category \1 (choose a category from the "Categories" sheet).',
    ),
    (
        re.compile(r"^ugyldig mva-kode (.+) \(se arket «MVA-koder»\)$"),
        r'Invalid VAT code \1 (see the "VAT codes" sheet).',
    ),
    (
        re.compile(
            r"^mva-kode (\d+) kan ikke brukes når selskapet ikke er mva-registrert på denne "
            r"datoen \(bruk (?:kode )?0\)$"
        ),
        (
            r"VAT code \1 cannot be used when the company is not VAT-registered on this date "
            r"(use code 0)."
        ),
    ),
    (
        re.compile(
            r"^mva-kode (\d+) gjelder kjøp, ikke salg \(bruk f\.eks\. 3, 31, 33, 6 eller 0\)$"
        ),
        r"VAT code \1 is for purchases, not sales (use e.g. 3, 31, 33, 6, or 0).",
    ),
    (
        re.compile(r"^mva-kode (\d+) gjelder salg, ikke kjøp \(bruk f\.eks\. 1, 11, 13 eller 0\)$"),
        r"VAT code \1 is for sales, not purchases (use e.g. 1, 11, 13, or 0).",
    ),
    (
        re.compile(r"^konto (\d{4}) kan gjelde både Inn og Ut; oppgi retning på raden$"),
        r"Account \1 can apply to both In and Out; specify direction on the row.",
    ),
    (
        re.compile(r"^konto (\d{4}) kan ikke brukes direkte i Inn og ut$"),
        r"Account \1 cannot be used directly in In and out.",
    ),
    (
        re.compile(r"^ugyldig kontonummer (.+)$"),
        r"Invalid account number \1.",
    ),
    (
        re.compile(r"^konto (\d{4}) er reservert av Myntos$"),
        r"Account \1 is reserved by Myntos.",
    ),
    (
        re.compile(r"^konto (\d{4}) finnes ikke eller er deaktivert$"),
        r"Account \1 does not exist or is deactivated.",
    ),
    (
        re.compile(r"^konto (\d{4}) har en annen kontotype enn kategorien «(.+)»$"),
        r'Account \1 has a different account type than category "\2".',
    ),
    (
        re.compile(r"^motpartens navn er lengre enn (\d+) tegn$"),
        r"Counterparty name exceeds \1 characters.",
    ),
    (
        re.compile(r"^ugyldig organisasjonsnummer (.+)$"),
        r"Invalid organisation number \1.",
    ),
    (
        re.compile(
            r"^perioden (\d{4}-\d{2}) er låst\. Lås den opp under Periodelås "
            r"før du bokfører i denne måneden$"
        ),
        r"Period \1 is locked. Unlock it under Period lock before posting in this month.",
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
    (
        re.compile(r"^ny forfallsdato \(([^)]+)\) kan ikke være før fakturadato \(([^)]+)\)$"),
        r"New due date (\1) cannot be earlier than the invoice date (\2).",
    ),
    (
        re.compile(r"^ny forfallsdato \(([^)]+)\) er den samme som dagens forfallsdato$"),
        r"New due date (\1) is the same as the current due date.",
    ),
    (
        re.compile(r"^Feriepengeavsetningen stemmer allerede med valgt sats for (\d{4})\.$"),
        r"Holiday pay accrual already matches the selected rate for \1.",
    ),
    (
        re.compile(
            r"^(.+) har allerede fått utbetalt feriepenger for (\d{4}) i (\d{4}) "
            r"som overstiger ny avsetning\.$"
        ),
        r"\1 has already been paid holiday pay for \2 in \3 exceeding the new accrual.",
    ),
    (
        re.compile(
            r"^hovedstolen \(([^)]+)\) kan ikke være lavere enn "
            r"allerede nedbetalt avdrag \(([^)]+)\)$"
        ),
        r"Principal (\1) cannot be lower than already repaid principal (\2).",
    ),
    (
        re.compile(
            r"^Selskapsformen «([^»]+)» støttes ikke (?:av ZTL )?for automatisk "
            r"(?:bankkobling \(PSD2\)|bankintegrasjon) i Norge\. "
            r"Støttede norske selskapsformer er: (.+)\.$"
        ),
        r"The legal form '\1' is not supported for automatic bank integration "
        r"in Norway. Supported Norwegian company types are: \2.",
    ),
    (
        re.compile(
            r"^Kontonummeret fra banken \(([^)]+)\) er ikke et gyldig norsk "
            r"11-sifret kontonummer: (.+)$"
        ),
        r"The bank account number (\1) is not a valid Norwegian 11-digit account number: \2",
    ),
    (
        re.compile(
            r"^Betalingsbevis \(PDF\) er kun tilgjengelig når utenlandsbetalingen har status "
            r"«InProgress» eller «Completed» \(nåværende status: «([^»]+)»\)\.$"
        ),
        r"Payment proof PDF is only available when the cross-border payment has status "
        r"'InProgress' or 'Completed' (current status: '\1').",
    ),
    (
        re.compile(
            r"^Kun fullførte PSD2-betalinger kan bokføres\. Nåværende status er «([^»]+)»\.$"
        ),
        r"Only completed PSD2 payments can be posted. Current status is '\1'.",
    ),
    (
        re.compile(r"^Leverandørkreditnota (.+) kan ikke betales som utbetaling\.$"),
        r"Supplier credit note \1 cannot be paid as an outgoing transfer.",
    ),
    (
        re.compile(r"^Leverandørfaktura (.+) er reversert og kan ikke betales\.$"),
        r"Supplier invoice \1 is reversed and cannot be paid.",
    ),
    (
        re.compile(r"^Leverandørfaktura (.+) er allerede betalt\.$"),
        r"Supplier invoice \1 is already paid.",
    ),
    (
        re.compile(r"^faktura (.+) har ingen registrerte innbetalinger å reversere$"),
        r"Invoice \1 has no recorded payments to reverse.",
    ),
    (
        re.compile(
            r"^Betalingsbeløpet for leverandørfaktura (.+) må være mellom "
            r"0,01 og gjenstående beløp \(([^)]+)\)\.$"
        ),
        r"The payment amount for supplier invoice \1 must be between 0.01 and the "
        r"remaining amount (\2).",
    ),
    (
        re.compile(r"^Leverandørfaktura (.+) \(([^)]+)\) mangler leverandørens kontonummer\.$"),
        r"Supplier invoice \1 (\2) is missing the supplier's bank account number.",
    ),
    (
        re.compile(r"^Ansatt (.+) mangler registrert bankkontonummer for lønnsutbetaling\.$"),
        r"Employee \1 does not have a registered bank account number for salary payout.",
    ),
    (
        re.compile(
            r"^leverandørfaktura (.+) krever godkjent attestering før betaling "
            r"\(regel «([^»]+)»\)\. Send fakturaen til attestering og få den godkjent først$"
        ),
        r"Supplier invoice \1 requires purchase approval before payment "
        r"(rule '\2'). Submit the invoice for approval first.",
    ),
    (
        re.compile(r"^Skriv litt mer, minst (\d+) tegn, så vi forstår hva det gjelder\.$"),
        r"Write a bit more, at least \1 characters, so we understand what it is about.",
    ),
    (
        re.compile(
            r"^Teksten kan være høyst (\d+) tegn\. Del det opp, eller skriv det viktigste først\.$"
        ),
        (
            r"The text can be at most \1 characters. Split it up, or put the most important "
            r"part first."
        ),
    ),
    (
        re.compile(r"^E-postadressen kan være høyst (\d+) tegn\.$"),
        r"The email address can be at most \1 characters.",
    ),
    (
        re.compile(r"^Siden kan være høyst (\d+) tegn\.$"),
        r"The page can be at most \1 characters.",
    ),
    (
        re.compile(r"^Navnet på agenten kan være høyst (\d+) tegn\.$"),
        r"The agent name can be at most \1 characters.",
    ),
    (
        re.compile(r"^Ingen tilbakemelding har nummer (\d+)\.$"),
        r"No feedback item has number \1.",
    ),
    (
        re.compile(r"^konto (\d{4}) brukes av (.+?) selv og kan ikke deaktiveres$"),
        r"Account \1 is used internally by \2 and cannot be deactivated.",
    ),
    (
        re.compile(r"^konto (\d{4}) er der (.+?) fører betalinger, og regnes alltid med i banken$"),
        r"Account \1 is where \2 posts payments and is always counted as a bank account.",
    ),
    (
        re.compile(r"^konto (\d{4}) brukes av (.+?) selv og kan ikke velges for en betaling$"),
        r"Account \1 is reserved by \2 and cannot be selected for a payment.",
    ),
    (
        re.compile(r"^«([^»]+)» føres alltid på konto (\d{4})$"),
        r"'\1' is always posted to account \2.",
    ),
    (
        re.compile(
            r"^(.+?) er ikke en kunde på konto (\d{4})\. Velg en kunde for å gjøre opp en "
            r"kundefordring$"
        ),
        (
            r"\1 is not a customer on account \2. "
            r"Select a customer to settle an accounts receivable balance."
        ),
    ),
    (
        re.compile(
            r"^(.+?) er ikke en leverandør på konto (\d{4})\. Velg en leverandør for å gjøre opp "
            r"leverandørgjeld$"
        ),
        (
            r"\1 is not a supplier on account \2. "
            r"Select a supplier to settle an accounts payable balance."
        ),
    ),
    (
        re.compile(
            r"^konto (\d{4}) er en (.+?)skonto, og typen du valgte føres på en (.+?)skonto$"
        ),
        r"Account \1 is a \2 account, while the selected entry type must post to a \3 account.",
    ),
    (
        re.compile(r"^en konto i klasse (\d) kan ikke være «([^»]+)»$"),
        r"An account in class \1 cannot have type '\2'.",
    ),
    (
        re.compile(r"^året (-?\d+) er utenfor gyldig område \(2000-2100\)$"),
        r"Year \1 is outside the valid range (2000-2100).",
    ),
    (
        re.compile(r"^måneden må være mellom 1 og 12, ikke (-?\d+)$"),
        r"Month must be between 1 and 12, not \1.",
    ),
    (
        re.compile(
            r"^ingen driftsmidler har månedlig regnskapsmessig avskrivning å føre for "
            r"(\d{4}-\d{2})$"
        ),
        r"No fixed assets have monthly accounting depreciation to post for \1.",
    ),
    (
        re.compile(r"^det er ingen førte avskrivninger for (\d{4}) å rette$"),
        r"There are no posted depreciations for \1 to correct.",
    ),
    (
        re.compile(
            r"^faktura (.+) er allerede delvis kreditert med ([^;]+); oppgi egne linjer "
            r"for å kreditere restbeløpet på (.+)$"
        ),
        (
            r"Invoice \1 has already been partially credited by \2; specify explicit lines "
            r"to credit the remaining balance of \3."
        ),
    ),
    (
        re.compile(r"^faktura (.+) er allerede betalt$"),
        r"Invoice \1 has already been paid.",
    ),
    (
        re.compile(r"^kreditnota (.+) er allerede utbetalt i sin helhet$"),
        r"Credit note \1 has already been refunded in full.",
    ),
    (
        re.compile(
            r"^Fant ikke valutakurs fra Norges Bank for ([A-Z]{3}) per (\d{4}-\d{2}-\d{2})\. "
            r"Oppgi en manuell valutakurs og prøv igjen$"
        ),
        (
            r"No exchange rate was found from Norges Bank for \1 on \2. "
            r"Enter a manual exchange rate and try again."
        ),
    ),
    (
        re.compile(
            r"^konto (\d{4}) \(([^)]+)\) er ikke en balansekonto for bank eller driftskreditt\..*$"
        ),
        (
            r"Account \1 (\2) is not a balance-sheet account for a bank or credit facility. "
            r"Choose an asset or liability account (such as 1920, 1921, 1925, or 2390)."
        ),
    ),
    (
        re.compile(
            r"^faktura (.+) er i ([A-Z]{3}) og kan ikke bokføres automatisk fra en NOK OCR-fil "
            r"uten valutabeløp$"
        ),
        (
            r"Invoice \1 is in \2 and cannot be settled automatically from a NOK OCR file "
            r"without a currency amount."
        ),
    ),
    (
        re.compile(r"^ugyldig linjeindeks i OCR-import: (.+)$"),
        r"Invalid line index in OCR import: \1.",
    ),
    (
        re.compile(r"^en nøkkel kan ha høyst (\d+) adresser eller adresseområder$"),
        r"A key can have at most \1 IP addresses or address ranges.",
    ),
    (
        re.compile(
            r"^«([^»]+)» er for mange adresser for en nøkkel\. Det største området som godtas "
            r"er (/[\d]+):.*$"
        ),
        (
            r"'\1' covers too many addresses for a key. The widest allowed range is \2: "
            r"enter your server's own address or a small subnet around it."
        ),
    ),
    (
        re.compile(
            r"^krav nr\. (\d+) krever godkjent attestering før bokføring eller utbetaling "
            r"\(regel «([^»]+)»\)\. Send kravet til attestering og få det godkjent først$"
        ),
        (
            r"Claim #\1 requires purchase approval before posting or payout "
            r"(rule '\2'). Submit the claim for approval first."
        ),
    ),
    (
        re.compile(
            r"^krav nr\. (\d+) omfattes av attesteringsregel «([^»]+)» og må godkjennes via "
            r"attestering i stedet for direkte godkjenning$"
        ),
        (
            r"Claim #\1 is covered by approval rule '\2' and must be approved through "
            r"the approval workflow rather than directly."
        ),
    ),
    (
        re.compile(r"^arbeidsforhold-ID «([^»]+)» er allerede i bruk i dette selskapet$"),
        r"Employment ID '\1' is already in use in this company.",
    ),
    (
        re.compile(
            r"^reiseregning nr\. (\d+) er allerede koblet til en lønnskjøring og kan ikke "
            r"utbetales to ganger$"
        ),
        r"Expense claim #\1 is already linked to a payroll run and cannot be paid twice.",
    ),
    (
        re.compile(
            r"^reiseregning nr\. (\d+) er allerede utbetalt og kan ikke utbetales på nytt via lønn$"
        ),
        r"Expense claim #\1 has already been paid out and cannot be paid again via payroll.",
    ),
    (
        re.compile(r"^reiseregning nr\. (\d+) er reversert og kan ikke tas med i lønn$"),
        r"Expense claim #\1 has been reversed and cannot be included in payroll.",
    ),
    (
        re.compile(r"^reiseregning nr\. (\d+) må godkjennes før den kan tas med i lønn$"),
        r"Expense claim #\1 must be approved before it can be included in payroll.",
    ),
    (
        re.compile(
            r"^reiseregning nr\. (\d+) er allerede utbetalt eller reversert og kan ikke "
            r"bokføres i lønn$"
        ),
        r"Expense claim #\1 has already been paid out or reversed and cannot be posted in payroll.",
    ),
    (
        re.compile(r"^skattemeldingen for (\d{4}) kan kontrolleres fra (\d{2}\.\d{2}\.\d{4})$"),
        r"The tax return for \1 can be validated starting \2.",
    ),
    (
        re.compile(r"^skattemeldingen for (\d{4}) kan sendes fra (\d{2}\.\d{2}\.\d{4})$"),
        r"The tax return for \1 can be submitted starting \2.",
    ),
    (
        re.compile(r"^ugyldig næringstype «([^»]+)» for (\d{4})$"),
        r"Invalid business type '\1' for \2.",
    ),
    (
        re.compile(
            r"^Skatteetaten har gjort klar skattemeldingen for (\d{4}) som forhåndsfastsetting, "
            r"for et selskap som er oppløst, men regnskapet i Myntos løper til 31\. desember\..*$"
        ),
        (
            r"Skatteetaten has prepared the \1 tax return for advance assessment (dissolved "
            r"company), but the books in Myntos run through 31 December. Wind up the books "
            r"under Year-end closing and validate again."
        ),
    ),
    (
        re.compile(r"^Klarte å logge inn, men fant ikke mappen «([^»]+)»\.$"),
        r"Signed in to the mailbox, but could not find folder '\1'.",
    ),
    (
        re.compile(
            r"^Du må godta prisene for bankbetalinger før du kan sende eller godkjenne "
            r"utgående betalinger via PSD2: ((?>(?:(?! per innenlands ).)+)) per innenlands "
            r"betaling, ((?>(?:(?! per innenlands ).)+)) per innenlands lønnstransaksjon og "
            r"((?>(?:(?! for utenlandsbetaling ).)+)) for utenlandsbetaling \(eks\. mva\), "
            r"fakturert månedlig når samlet beløp når ([^.]+)\.$"
        ),
        r"You must accept the bank payment fee terms before initiating or approving "
        r"outgoing PSD2 payments: \1 per domestic payment, \2 per domestic salary "
        r"transaction, and \3 for international payments (excl. VAT), invoiced monthly "
        r"once accrued fees reach \4.",
    ),
    # Cash-flow spreadsheet import row patterns
    (
        re.compile(r"^bokført som bilag (.+)$"),
        r"posted as voucher \1",
    ),
    (
        re.compile(r"^ugyldig retning (.+) \(bruk Inn eller Ut\)$"),
        r"invalid direction \1 (use In or Out)",
    ),
    (
        re.compile(r"^ugyldig betalingsmåte (.+) \(bruk Bankkonto, Kredittkort eller Kontant\)$"),
        r"invalid payment method \1 (use Bank, Credit card, or Cash)",
    ),
    (
        re.compile(r"^kategorien «([^»]+)» krever tillegget «([^»]+)»$"),
        r'category "\1" requires the "\2" add-on',
    ),
    (
        re.compile(
            r"^selskapet er ikke mva-registrert på denne datoen, så «([^»]+)» kan ikke "
            r"brukes\. Velg «Salg uten mva» i stedet\.$"
        ),
        (
            r'the company is not VAT-registered on this date, so "\1" cannot be used. '
            r'Choose "Sales without VAT" instead.'
        ),
    ),
    (
        re.compile(r"^kontoen for kategorien «([^»]+)» \((\d{4})\) er deaktivert$"),
        r'the account for category "\1" (\2) is deactivated',
    ),
    (
        re.compile(r"^kategorien «([^»]+)» gjelder «Inn», men retningen på raden er «Ut»$"),
        r'category "\1" is for "In", but the row direction is "Out"',
    ),
    (
        re.compile(r"^kategorien «([^»]+)» gjelder «Ut», men retningen på raden er «Inn»$"),
        r'category "\1" is for "Out", but the row direction is "In"',
    ),
    (
        re.compile(
            r"^kategorien «([^»]+)» gjelder «([^»]+)», men retningen på raden er «([^»]+)»$"
        ),
        r'category "\1" is for "\2", but the row direction is "\3"',
    ),
    (
        re.compile(
            r"^selskapet er oppløst, og regnskapet sluttet (\d{2}\.\d{2}\.\d{4}); "
            r"det går ikke an å føre etter det$"
        ),
        (
            r"the company is dissolved, and the books ended on \1; "
            r"entries cannot be posted after that date"
        ),
    ),
    (
        re.compile(
            r"^selskapets første regnskapsår i Myntos er (\d{4}); "
            r"det går ikke an å føre på (\d{4})$"
        ),
        r"the company's first financial year in Myntos is \1; entries cannot be posted in \2",
    ),
    (
        re.compile(
            r"^Filen har (\d+) rader, som er over grensen på (\d+) rader per opplasting\. "
            r"Del filen opp og last inn i flere omganger\.$"
        ),
        (
            r"The file has \1 rows, exceeding the limit of \2 rows per upload. "
            r"Split the file and upload in smaller batches."
        ),
    ),
    (
        re.compile(
            r"^Filen har flere enn (\d+) rader, som er over grensen på (\d+) rader per "
            r"opplasting\. Del filen opp og last inn i flere omganger\.$"
        ),
        (
            r"The file has more than \1 rows, exceeding the limit of \2 rows per upload. "
            r"Split the file and upload in smaller batches."
        ),
    ),
    # Open Banking / ZTL timing, balance, consent health, and account validation patterns
    (
        re.compile(
            r"^Lønn er planlagt for utbetaling (\d{4}-\d{2}-\d{2}) \(normalt kl\. 09:30-10:00\)\.$"
        ),
        r"Payroll is scheduled for payout on \1 (normally 09:30-10:00).",
    ),
    (
        re.compile(
            r"^Betalingsbeløpet \(([^)]+)\) overstiger disponibel saldo på konto \(([^)]+)\)\.$"
        ),
        r"The payment amount (\1) exceeds the available account balance (\2).",
    ),
    (
        re.compile(
            r"^Samlet lønnsutbetaling \(([^)]+)\) overstiger disponibel saldo "
            r"på konto \(([^)]+)\)\.$"
        ),
        r"Total salary payout (\1) exceeds the available account balance (\2).",
    ),
    (
        re.compile(r"^KID-nummeret \(([^)]+)\) feilet MOD10/MOD11-kontroll\.$"),
        r"The KID reference (\1) failed MOD10/MOD11 checksum validation.",
    ),
    (
        re.compile(
            r"^Mottakerkontoen til (.+?) mangler OCR-avtale for KID \(([^)]+)\)\. "
            r"Betalingen er i stedet klargjort med betalingsmelding «(.+?)»\. "
            r"Kontroller før du godkjenner med BankID\.$"
        ),
        r"The recipient account for \1 does not have an OCR agreement for KID (\2). "
        r"The payment was prepared with the payment message '\3' instead. "
        r"Review the details before approving with BankID.",
    ),
    (
        re.compile(r"^Betalingsmeldingen er for lang for valgt bank \(maks (\d+) tegn\)\.$"),
        r"The payment message is too long for the selected bank (max \1 characters).",
    ),
    (
        re.compile(
            r"^Kurven inneholder (\d+) betalinger, men (.+?) støtter maksimalt (\d+) "
            r"betalinger per kurv\. Del betalingene i mindre puljer\.$"
        ),
        (
            r"The basket contains \1 payments, but \2 supports at most \3 payments per basket. "
            r"Split the payments into smaller batches."
        ),
    ),
    (
        re.compile(
            r"^Bankkontoen (.+?) er ikke registrert på dette selskapet ennå\. "
            r"Legg kontoen til under Selskapet \(/organisasjon/#selskap\) "
            r"før du synkroniserer transaksjoner\.$"
        ),
        (
            r"Bank account \1 is not registered on this company yet. "
            r"Add the account under Company settings (/organisasjon/#selskap) "
            r"before syncing transactions."
        ),
    ),
    (
        re.compile(r"^Ugyldig IBAN-kontonummer \(([^)]+)\)\. Kontroller kontrollsifrene\.$"),
        r"Invalid IBAN account number (\1). Check the check digits.",
    ),
    (
        re.compile(
            r"^Ugyldig norsk kontonummer \(([^)]+)\)\. Et norsk kontonummer må ha 11 sifre\.$"
        ),
        (
            r"Invalid Norwegian bank account number (\1). "
            r"A Norwegian bank account must have 11 digits."
        ),
    ),
    (
        re.compile(
            r"^Ugyldig norsk kontonummer \(([^)]+)\): kontrollsifferet \(mod-11\) stemmer ikke\.$"
        ),
        r"Invalid Norwegian bank account number (\1): the mod-11 check digit does not match.",
    ),
    (
        re.compile(r"^Ugyldig kontonummerformat \(([^)]+)\)\.$"),
        r"Invalid bank account number format (\1).",
    ),
    (
        re.compile(
            r"^PSD2-samtykket \((\d+) dager\) har utløpt\. Forny samtykket med BankID "
            r"for å gjenoppta automatisk banksynkronisering\.$"
        ),
        (
            r"The PSD2 consent (\1 days) has expired. Renew the consent with BankID "
            r"to resume automatic bank syncing."
        ),
    ),
    (
        re.compile(
            r"^PSD2-samtykket utløper om (\d+) dager\. Forny samtykket snart for å unngå "
            r"opphold i banktransaksjonene\.$"
        ),
        (
            r"The PSD2 consent expires in \1 days. Renew the consent soon to avoid an "
            r"interruption in bank transactions."
        ),
    ),
    (
        re.compile(r"^(.+?) er konfigurert og klar for PSD2-samtykke\.$"),
        r"\1 is configured and ready for PSD2 consent.",
    ),
    (
        re.compile(r"^(.+?) \(sandbox\) er konfigurert og klar for PSD2-bankkobling\.$"),
        r"\1 (sandbox) is configured and ready for PSD2 bank integration.",
    ),
    (
        re.compile(r"^(.+?) \(produksjon\) er konfigurert og klar for PSD2-bankkobling\.$"),
        r"\1 (production) is configured and ready for PSD2 bank integration.",
    ),
    (
        re.compile(
            r"^(.+?) er ikke aktivert ennå\. Legg inn (.+?) i serverens \.env-fil "
            r"for å slå på automatisk bankkobling \(PSD2\)\. I mellomtiden kan du importere "
            r"camt\.053-kontoutskrifter og OCR/camt\.054-filer manuelt\.$"
        ),
        (
            r"\1 is not enabled yet. Add \2 to the server .env file to enable automatic "
            r"bank integration (PSD2). In the meantime, you can import camt.053 bank "
            r"statements and OCR/camt.054 files manually."
        ),
    ),
    # MVA / Altinn / A07 / Payroll preview warning patterns
    (
        re.compile(r"^opprettelse av instans: (.+)$"),
        r"instance creation failed: \1",
    ),
    (
        re.compile(r"^Meldingen er sendt, men oppgjøret mot 2740 ble ikke ført: (.+)$"),
        r"The return was submitted, but settlement against account 2740 was not posted: \1",
    ),
    (
        re.compile(
            r"^Selskapet var ikke mva-registrert i denne terminen \(registrert fra ([^)]+)\)\. "
            r"Juster «Mva-registrert fra» hvis registreringen gjaldt tidligere\.$"
        ),
        (
            r"This company was not VAT-registered during this period (registered from \1). "
            r"Adjust 'VAT-registered from' if registration applied earlier."
        ),
    ),
    (
        re.compile(
            r"^Selskapet var ikke mva-registrert i denne terminen "
            r"\(registrert til og med ([^)]+)\)\.$"
        ),
        r"This company was not VAT-registered during this period (registered through \1).",
    ),
    (
        re.compile(
            r"^Virksomhetsnummeret «([^»]+)» i A07-rapporten har ugyldig kontrollsiffer "
            r"og ble ikke lagt inn i lønnsinnstillingene\.$"
        ),
        (
            r"Sub-entity number '\1' in the A07 report has an invalid check digit "
            r"and was not saved to payroll settings."
        ),
    ),
    (
        re.compile(
            r"^Hoppet over (\d+) inntektsmottaker\(e\) med ugyldig fødselsnummer eller "
            r"D-nummer i A07-rapporten\.$"
        ),
        (
            r"Skipped \1 income recipient(s) with an invalid Norwegian national ID "
            r"or D-number in the A07 report."
        ),
    ),
    (
        re.compile(
            r"^(.+?) mangler registrert skattekort: det trekkes 50 % skatt "
            r"\(skattebetalingsloven § 5-5\)\.$"
        ),
        r"\1 has no registered tax card: 50% tax is withheld (Tax Payment Act § 5-5).",
    ),
    (
        re.compile(
            r"^Frivillig ekstra skattetrekk for (.+?) ble begrenset til ([^ ]+) kr "
            r"\(totalt forskuddstrekk ([^ ]+) kr\) slik at utbetalt nettolønn ikke blir negativ\.$"
        ),
        (
            r"Voluntary extra tax withholding for \1 was capped at \2 NOK "
            r"(total withholding tax \3 NOK) so net pay does not become negative."
        ),
    ),
    (
        re.compile(
            r"^Satser for naturalytelser \(firmabil/EKOM\) for (\d{4}) er ikke bekreftet ennå; "
            r"foreløpige (\d{4})-satser er brukt\.$"
        ),
        (
            r"Taxable benefit rates (company car/electronic communications) for \1 are not "
            r"confirmed yet; provisional \2 rates were used."
        ),
    ),
    (
        re.compile(
            r"^(.+?) har firmabil \(«(.+?)»\) uten registrert drivlinje: "
            r"tidligere lagret månedlig verdi \(([^ ]+) kr\) er beholdt for (\d{4})\. "
            r"Velg drivlinje \(elbil, ladbar hybrid, diesel eller bensin\) under "
            r"Naturalytelser for riktig (\d{4})-beregning\.$"
        ),
        (
            r'\1 has a company car ("\2") without a registered drivetrain: '
            r"the previously stored monthly value (\3 NOK) was kept for \4. "
            r"Select a drivetrain (electric, plug-in hybrid, diesel, or petrol) under "
            r"Benefits in kind for an accurate \5 calculation."
        ),
    ),
    (
        re.compile(
            r"^Selskapet er oppløst per (\d{2}\.\d{2}\.\d{4}), "
            r"og det kan ikke bokføres etter dette\.$"
        ),
        r"The company was dissolved on \1, and entries cannot be posted after that date.",
    ),
    (
        re.compile(r"^Regnskapsåret (\d{4}) er avsluttet og kan ikke bokføres i\.$"),
        r"Financial year \1 is closed and cannot be posted to.",
    ),
    (
        re.compile(r"^Perioden (\d{4}-\d{2}) er låst\. Velg en åpen bokføringsdato i (\d{4})\.$"),
        r"Period \1 is locked. Choose an open posting date in \2.",
    ),
    (
        re.compile(
            r"^(.+?) har allerede fått utbetalt ([^ ]+) kr i feriepenger for (\d{4}) i (\d{4}), "
            r"som er mer enn ny avsetning \(([^)]+) kr\)\.$"
        ),
        (
            r"\1 has already been paid \2 NOK in holiday pay for \3 in \4, "
            r"which exceeds the new accrual (\5 NOK)."
        ),
    ),
    (
        re.compile(r"^Ingen bokførte lønnskjøringer med feriepengegrunnlag funnet for (\d{4})\.$"),
        r"No posted payroll runs with holiday pay basis found for \1.",
    ),
    # Sales invoice date-change warning & blocking patterns
    (
        re.compile(
            r"^regnskapsåret (\d{4}) er lukket\. Åpne året på nytt under Årsavslutning "
            r"før du kan bokføre en faktura med denne datoen$"
        ),
        (
            r"Financial year \1 is closed. Reopen the year under Year-end closing "
            r"before posting an invoice with this date."
        ),
    ),
    (
        re.compile(
            r"^regnskapsåret (\d{4}) er lukket\. Åpne året under Årsavslutning "
            r"før du kan utstede kreditnota i dag$"
        ),
        (
            r"Financial year \1 is closed. Reopen the year under Year-end closing "
            r"before issuing a credit note today."
        ),
    ),
    (
        re.compile(
            r"^perioden (\d{4}-\d{2}) er låst\. Lås opp perioden under Periodelås "
            r"før du kan bokføre en faktura med denne datoen$"
        ),
        (
            r"Period \1 is locked. Unlock the period under Period lock "
            r"before posting an invoice with this date."
        ),
    ),
    (
        re.compile(
            r"^inneværende periode \((\d{4}-\d{2})\) er låst\. Lås opp perioden under Periodelås "
            r"før kreditnotaen kan bokføres$"
        ),
        (
            r"Current period (\1) is locked. Unlock the period under Period lock "
            r"before the credit note can be posted."
        ),
    ),
    # Common archive / Altinn integration errors
    (
        re.compile(r"^ZIP-filen inneholder for mange filer \(maks (\d+)\)\.?$"),
        r"The ZIP archive contains too many files (max \1).",
    ),
    (
        re.compile(r"^Altinn Correspondence API svarte HTTP (\d+)\.?$"),
        r"Altinn Correspondence API responded with HTTP \1.",
    ),
    (
        re.compile(
            r"^Selskapet mangler godkjent Altinn-systembruker med tilgang til "
            r"«([^»]+)» \(([^)]+)\)\. Opprett eller oppdater systembruker under "
            r"Innstillinger for selskapet → Altinn-tilkobling\.$"
        ),
        r"The company lacks an approved Altinn system user with access to «\1» (\2). "
        r"Create or update the system user under Company settings → Altinn connection.",
    ),
    (
        re.compile(r"^ugyldig status «([^»]+)» for manuell oppdatering av inntektsmelding\.?$"),
        r"Invalid status «\1» for manual update of an income report.",
    ),
    (
        re.compile(r"^Ugyldig UUID for (.+)\.$"),
        r"Invalid UUID for \1.",
    ),
    (
        re.compile(r"^NAV svarte med HTTP (\d+)\.$"),
        r"NAV responded with HTTP \1.",
    ),
    (
        re.compile(r"^skip_rows \((\d+)\) er utenfor antall linjer i filen$"),
        r"skip_rows (\1) is outside the number of lines in the file.",
    ),
    (
        re.compile(r"^kolonnen «([^»]+)» for (.+) finnes ikke i CSV-filen$"),
        r"Column «\1» for \2 does not exist in the CSV file.",
    ),
    (
        re.compile(r"^CSV-filen har flere enn (\d+) rader\. Eksporter en kortere periode$"),
        r"The CSV file has more than \1 rows. Export a shorter period.",
    ),
    (
        re.compile(r"^rad (\d+) i CSV-filen har en ugyldig dato: «([^»]*)»$"),
        r"Row \1 in the CSV file has an invalid date: «\2».",
    ),
    (
        re.compile(r"^rad (\d+) i CSV-filen mangler gyldig beløp: «([^»]*)»$"),
        r"Row \1 in the CSV file is missing a valid amount: «\2».",
    ),
    (
        re.compile(r"^rad (\d+) i CSV-filen har ugyldig beløp inn: «([^»]*)»$"),
        r"Row \1 in the CSV file has an invalid incoming amount: «\2».",
    ),
    (
        re.compile(r"^rad (\d+) i CSV-filen har ugyldig beløp ut: «([^»]*)»$"),
        r"Row \1 in the CSV file has an invalid outgoing amount: «\2».",
    ),
    (
        re.compile(r"^rad (\d+) i CSV-filen har både inn- og ut-beløp på samme linje$"),
        r"Row \1 in the CSV file has both incoming and outgoing amounts on the same line.",
    ),
    (
        re.compile(r"^rad (\d+) i CSV-filen har en ugyldig valutakode: «([^»]*)»$"),
        r"Row \1 in the CSV file has an invalid currency code: «\2».",
    ),
    (
        re.compile(r"^rad (\d+) er i ([A-Z]{3}), som ikke er en støttet kontoutskriftsvaluta$"),
        r"Row \1 is in \2, which is not a supported statement currency.",
    ),
    (
        re.compile(
            r"^CSV-filen inneholder ingen bokførte bevegelser "
            r"\((\d+) reserverte/ubokførte rader ble hoppet over\)$"
        ),
        r"The CSV file contains no booked transactions (\1 reserved/unbooked rows were skipped).",
    ),
    (
        re.compile(
            r"^CSV-filen blander flere valutaer \(([^)]+)\)\. "
            r"Importer hver valuta i en egen kontoutskrift$"
        ),
        r"The CSV file mixes multiple currencies (\1). "
        r"Import each currency in a separate statement.",
    ),
    (
        re.compile(
            r"^(\d+) reserverte eller ubokførte linjer ble utelatt og importeres "
            r"når banken har bokført dem\.$"
        ),
        r"\1 reserved or unbooked lines were skipped and will import once booked by the bank.",
    ),
    (
        re.compile(
            r"^CSV-filen nevner konto ([^,]+), som ikke er registrert på dette selskapet\. "
            r"Sjekk at riktig bankkonto er valgt før du importerer\.$"
        ),
        r"The CSV file references account \1, which is not registered on this company. "
        r"Verify that the right bank account is selected before importing.",
    ),
    (
        re.compile(
            r"^Kontoen har allerede (\d+) bevegelser i perioden "
            r"(\d{2}\.\d{2}\.\d{4})\u2013(\d{2}\.\d{2}\.\d{4})\. "
            r"(\d+) linje\(r\) med samme dato, retning og beløp hoppes over for å "
            r"unngå duplikater\.$"
        ),
        "This account already has \\1 transactions in the period \\2\u2013\\3. "
        "\\4 line(s) with matching date, direction, and amount will be skipped to avoid "
        "duplicates.",
    ),
    (
        re.compile(
            r"^Kontoen har allerede (\d+) bevegelser fra tidligere import eller en tilkoblet "
            r"bank i perioden (\d{2}\.\d{2}\.\d{4})\u2013(\d{2}\.\d{2}\.\d{4})\. "
            r"Kontroller at du ikke importerer duplikater\.$"
        ),
        "This account already has \\1 transactions from an earlier import or a connected bank in "
        "the period \\2\u2013\\3. Check carefully that you are not importing duplicates.",
    ),
    (
        re.compile(
            r"^Leverandøren rapporterte (.+?) % mva, men selskapet er ikke "
            r"mva-registrert på oppgjørsdatoen\. Kontroller mva-oppsettet i "
            r"nettbutikken/kassen og bekreft mva-kode før bokføring\.$"
        ),
        r"The provider reported \1% VAT, but the company is not VAT-registered on "
        r"the settlement date. Check VAT settings in your store/POS and confirm the VAT code "
        r"before booking.",
    ),
    (
        re.compile(
            r"^Ukjent mva-sats \((.+?) %\) fra leverandøren\. Velg norsk mva-kode "
            r"manuelt før bokføring\.$"
        ),
        r"Unknown VAT rate (\1%) from the provider. Select a Norwegian VAT code "
        r"manually before booking.",
    ),
    (
        re.compile(
            r"^Leverandøren foreslo mva-kode (.+?), men selskapet er ikke "
            r"mva-registrert på oppgjørsdatoen\. Bekreft riktig mva-kode før bokføring\.$"
        ),
        r"The provider suggested VAT code \1, but the company is not VAT-registered "
        r"on the settlement date. Confirm the right VAT code before booking.",
    ),
    (
        re.compile(
            r"^Standard mva-kode \((.+?)\) på tilkoblingen stemmer ikke med at "
            r"selskapet ikke er mva-registrert på oppgjørsdatoen\.$"
        ),
        r"The default VAT code (\1) on this connection does not match that the company "
        r"is not VAT-registered on the settlement date.",
    ),
    (
        re.compile(
            r"^Oppgjøret er i ([A-Z]{3}), ikke NOK\. Valutaoppgjør må kontrolleres "
            r"og bokføres manuelt med riktig valutakurs før bokføring\.$"
        ),
        r"The settlement is in \1, not NOK. Foreign-currency settlements must be "
        r"reviewed and booked manually with the right exchange rate.",
    ),
    (
        re.compile(r"^Salgslinje (\d+) mangler bekreftet mva-kode\.$"),
        r"Sales line \1 is missing a confirmed VAT code.",
    ),
    (
        re.compile(
            r"^Bilaget går ikke opp \(debet (-?[0-9.,\u00a0 ]+) kr mot kredit "
            r"(-?[0-9.,\u00a0 ]+) kr, differanse (-?[0-9.,\u00a0 ]+) kr\)\. "
            r"Kontroller oppgjøret hos ([^.]+)\.$"
        ),
        r"The voucher does not balance (debit NOK \1 vs. credit NOK \2, "
        r"difference NOK \3). Check the settlement with \4.",
    ),
    (
        re.compile(r"^Beregnet netto \((.+?)\) avviker fra utbetalingen \((.+?)\)\.$"),
        r"Calculated net (\1) differs from the payout (\2).",
    ),
    (
        re.compile(r"^Beregnet netto \((.+?)\) avviker fra Klarnas utbetalingsbeløp \((.+?)\)\.$"),
        r"Calculated net (\1) differs from Klarna's payout amount (\2).",
    ),
    (
        re.compile(
            r"^Beregnet netto \((.+?)\) avviker fra rapportert Stripe-utbetaling \((.+?)\)\.$"
        ),
        r"Calculated net (\1) differs from the reported Stripe payout (\2).",
    ),
    (
        re.compile(
            r"^Selskapet er oppløst med siste dag (\d{2}\.\d{2}\.\d{4}); "
            r"bokføring etter denne datoen blir avvist\.$"
        ),
        r"The company is dissolved with last day \1; booking after this date is rejected.",
    ),
    (
        re.compile(
            r"^Regnskapsåret (\d{4}) er avsluttet og tar ikke imot nye bilag før det "
            r"eventuelt gjenåpnes under Årsavslutning\.$"
        ),
        r"Financial year \1 is closed and will not accept new vouchers unless reopened "
        r"under Year-end closing.",
    ),
    (
        re.compile(
            r"^Selskapets første regnskapsår i Myntos er (\d{4}); det går ikke an å bokføre "
            r"på (\d{4})\.$"
        ),
        r"The company's first financial year in Myntos is \1; you cannot book entries in \2.",
    ),
    (
        re.compile(
            r"^Måneden (\d{4}-\d{2}) er låst under Periodelås\. Lås den opp før du bokfører\.$"
        ),
        r"Month \1 is locked under Period lock. Unlock it before booking.",
    ),
    (
        re.compile(
            r"^(\d+) kontoutskrift\(er\) uten bekreftet saldo er importert per "
            r"(\d{2}\.\d{2}\.\d{4})\. Hovedbok 1920 viser (.+)\.$"
        ),
        r"\1 bank statement(s) without a verified balance have been imported as of \2. "
        r"Ledger account 1920 shows \3.",
    ),
    (
        re.compile(
            r"^Ingen kontoutskrift med bekreftet saldo er importert per (\d{2}\.\d{2}\.\d{4})\. "
            r"Hovedbok 1920 viser (.+)\.$"
        ),
        r"No bank statement with a verified balance has been imported as of \1. "
        r"Ledger account 1920 shows \2.",
    ),
    # Aksjonærregisteroppgaven (RF-1086) pre-flight findings & domain errors
    (
        re.compile(
            r"^Aksjonærregisteroppgaven \(RF-1086\) gjelder aksjeselskap \(AS/ASA\), "
            r"ikke «ukjent»\.$"
        ),
        "The shareholder register return (RF-1086) applies to limited companies (AS/ASA), "
        'not "unknown".',
    ),
    (
        re.compile(
            r"^Aksjonærregisteroppgaven \(RF-1086\) gjelder aksjeselskap \(AS/ASA\), "
            r"ikke «(.+)»\.$"
        ),
        r"The shareholder register return (RF-1086) applies to limited companies (AS/ASA), "
        r'not "\1".',
    ),
    (
        re.compile(
            r"^Aksjekapitalen i aksjeeierboken \((.+) kr\) avviker fra konto 2000 i regnskapet "
            r"\((.+) kr\) ved utgangen av (\d{4})\. Kontroller at eventuelle kapitalendringer er "
            r"registrert begge steder\.$"
        ),
        r"Share capital in the shareholder register (NOK \1) differs from account 2000 in the "
        r"ledger (NOK \2) at the end of \3. Check that any capital changes are recorded in both "
        r"places.",
    ),
    (
        re.compile(
            r"^Ingen aksjonærer har aksjer i aksjeklasse (\S+) \(Ordinære aksjer\) i (\d{4})\. "
            r"Registrer stiftelse under «Hendelser i året» eller fyll inn inngående aksjer på "
            r"aksjonærene før innsending\.$"
        ),
        r"No shareholders hold shares in share class \1 (Ordinary shares) in \2. Record the "
        r'incorporation under "Corporate events during the year" or enter opening shares on the '
        r"shareholders before submitting.",
    ),
    (
        re.compile(
            r"^Ingen aksjonærer har aksjer i aksjeklasse (\S+) \(([^)]+)\) i (\d{4})\. "
            r"Registrer stiftelse under «Hendelser i året» eller fyll inn inngående aksjer på "
            r"aksjonærene før innsending\.$"
        ),
        r"No shareholders hold shares in share class \1 (\2) in \3. Record the incorporation "
        r'under "Corporate events during the year" or enter opening shares on the shareholders '
        r"before submitting.",
    ),
    (
        re.compile(
            r"^Aksjeklasse (\S+) \(Ordinære aksjer\) har ingen aksjonærer i (\d{4})\. "
            r"Legg til minst en aksjonær under «Aksjeeierbok» før innsending\.$"
        ),
        r"Share class \1 (Ordinary shares) has no shareholders in \2. Add at least one "
        r'shareholder under "Shareholder register" before submitting.',
    ),
    (
        re.compile(
            r"^Aksjeklasse (\S+) \(([^)]+)\) har ingen aksjonærer i (\d{4})\. "
            r"Legg til minst en aksjonær under «Aksjeeierbok» før innsending\.$"
        ),
        r"Share class \1 (\2) has no shareholders in \3. Add at least one shareholder under "
        r'"Shareholder register" before submitting.',
    ),
    (
        re.compile(
            r"^Aksjeklasse (\S+) \(Ordinære aksjer\) har ingen aksjonærer i (\d{4})\. "
            r"Skatteetaten krever minst ett underskjema ved innsending\.$"
        ),
        r"Share class \1 (Ordinary shares) has no shareholders in \2. Skatteetaten requires at "
        r"least one sub-form when submitting.",
    ),
    (
        re.compile(
            r"^Aksjeklasse (\S+) \(([^)]+)\) har ingen aksjonærer i (\d{4})\. "
            r"Skatteetaten krever minst ett underskjema ved innsending\.$"
        ),
        r"Share class \1 (\2) has no shareholders in \3. Skatteetaten requires at least one "
        r"sub-form when submitting.",
    ),
    (
        re.compile(
            r"^Aksjonæren «(.+)» har negativ aksjebeholdning \((-?\d+) ved årets start, "
            r"(-?\d+) ved årets slutt\)\.$"
        ),
        r'Shareholder "\1" has a negative share holding (\2 at start of year, \3 at year-end).',
    ),
    (
        re.compile(
            r"^Aksjeklasse (\S+) har (\d+) aksjer 01\.01\.(\d{4}), men summen på aksjonærene "
            r"er (-?\d+)\.$"
        ),
        r"Share class \1 has \2 shares on 01.01.\3, but the shareholder total is \4.",
    ),
    (
        re.compile(
            r"^Aksjeklasse (\S+) har (\d+) aksjer 31\.12\.(\d{4}), men summen på aksjonærene "
            r"er (-?\d+)\.$"
        ),
        r"Share class \1 has \2 shares on 31.12.\3, but the shareholder total is \4.",
    ),
    (
        re.compile(
            r"^Aksjeklasse (\S+): antall aksjer \((\d+)\) ganger pålydende \(([^)]+)\) gir "
            r"(.+) kr, men aksjekapitalen er (.+) kr\.$"
        ),
        r"Share class \1: number of shares (\2) times par value (\3) equals NOK \4, "
        r"but share capital is NOK \5.",
    ),
    (
        re.compile(
            r"^Aksjonæren «(.+)» mangler fødselsnummer eller D-nummer\. "
            r"Skatteetaten krever 11 siffer for norske personlige aksjonærer\.$"
        ),
        r'Shareholder "\1" is missing a national ID (fødselsnummer) or D-number. '
        r"Skatteetaten requires 11 digits for Norwegian individual shareholders.",
    ),
    (
        re.compile(r"^Aksjonæren «(.+)» har et ugyldig fødselsnummer eller D-nummer\.$"),
        r'Shareholder "\1" has an invalid national ID (fødselsnummer) or D-number.',
    ),
    (
        re.compile(
            r"^Aksjonæren «(.+)» mangler organisasjonsnummer\. "
            r"Skatteetaten krever 9 siffer for norske selskaper\.$"
        ),
        r'Shareholder "\1" is missing an organisation number. '
        r"Skatteetaten requires 9 digits for Norwegian companies.",
    ),
    (
        re.compile(r"^Aksjonæren «(.+)» har et ugyldig organisasjonsnummer\.$"),
        r'Shareholder "\1" has an invalid organisation number.',
    ),
    (
        re.compile(
            r"^Aksjonæren «(.+)» har en ugyldig utenlandsk ID "
            r"\(må være UTL etterfulgt av 9 siffer\)\.$"
        ),
        r'Shareholder "\1" has an invalid foreign ID (must be UTL followed by 9 digits).',
    ),
    (
        re.compile(
            r"^Utenlandsk aksjonær «(.+)» mangler gyldig landkode "
            r"\(to bokstaver, for eksempel SE eller US\)\.$"
        ),
        r'Foreign shareholder "\1" is missing a valid country code '
        r"(two letters, for example SE or US).",
    ),
    (
        re.compile(
            r"^Overdragelsen (\d{4}-\d{2}-\d{2}) har (\d+) aksjer inn og (\d+) aksjer ut\. "
            r"Kjøpt og solgt antall må være likt\.$"
        ),
        r"Transfer on \1 has \2 shares in and \3 shares out. Bought and sold share counts must "
        r"be equal.",
    ),
    (
        re.compile(
            r"^Overdragelsen (\d{4}-\d{2}-\d{2}) har både fødselsnummer og org\.nr\. på "
            r"motparten\. Fyll bare ut ett av feltene\.$"
        ),
        r"Transfer on \1 has both a national ID and an organisation number for the counterparty. "
        r"Fill in only one of these fields.",
    ),
    (
        re.compile(
            r"^Overdragelsen (\d{4}-\d{2}-\d{2}) \(([^)]+)\) krever fødselsnummer på "
            r"avgiver/mottaker\.$"
        ),
        r"Transfer on \1 (\2) requires a national ID for the transferor/recipient.",
    ),
    (
        re.compile(
            r"^Overdragelsen (\d{4}-\d{2}-\d{2}) \(([^)]+)\) krever enten fødselsnummer eller "
            r"org\.nr\. på avgiver/mottaker\.$"
        ),
        r"Transfer on \1 (\2) requires either a national ID or an organisation number for the "
        r"transferor/recipient.",
    ),
    (
        re.compile(r"^Utbyttet (\d{4}-\d{2}-\d{2}) må ha et beløp større enn 0\.$"),
        r"Dividend on \1 must have an amount greater than 0.",
    ),
    (
        re.compile(
            r"^Utbyttet (\d{4}-\d{2}-\d{2}) har samlet beløp (.+) kr, men summen fordelt på "
            r"aksjonærene er (.+) kr\.$"
        ),
        r"Dividend on \1 has a total amount of NOK \2, but the sum allocated across shareholders "
        r"is NOK \3.",
    ),
    (
        re.compile(
            r"^Utbyttet (\d{4}-\d{2}-\d{2}) har utbetalt beløp uten antall aksjer på "
            r"aksjonærlinjen\. Skatteetaten krever antall aksjer som utbyttet gjelder\.$"
        ),
        r"Dividend on \1 has a paid amount without a share count on the shareholder line. "
        r"Skatteetaten requires the number of shares the dividend applies to.",
    ),
    (
        re.compile(
            r"^Utbyttet (\d{4}-\d{2}-\d{2}) mangler kildeskatt i kroner, prosent eller "
            r"landkode\. Enten fylles alle tre ut, eller ingen\.$"
        ),
        r"Dividend on \1 is missing withholding tax in NOK, percentage, or country code. "
        r"Either fill in all three or leave all three blank.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har (\d+) nye aksjer, men (\d+) fordelt på "
            r"aksjonærene\.$"
        ),
        r"Event on \1 has \2 new shares, but \3 are allocated across shareholders.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har (\d+) nyutstedte aksjer, men (\d+) fordelt på "
            r"aksjonærene\.$"
        ),
        r"Event on \1 has \2 newly issued shares, but \3 are allocated across shareholders.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har (\d+) slettede aksjer, men (\d+) fordelt på "
            r"aksjonærene\.$"
        ),
        r"Event on \1 has \2 cancelled shares, but \3 are allocated across shareholders.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) mangler overdragende selskaps pålydende per aksje "
            r"\(påkrevd i post 24 når org\.nr\. er oppgitt\)\.$"
        ),
        r"Event on \1 is missing the transferring company's par value per share "
        r"(required in item 24 when an organisation number is provided).",
    ),
    (
        re.compile(
            r"^Ved trekantfusjon/-fisjon \((\d{4}-\d{2}-\d{2})\) skal aksjeklasse, ISIN, antall "
            r"og pålydende på vederlagsaksjer bare fylles ut for overtakende morselskap, ikke "
            r"begge selskaper\.$"
        ),
        r"For a triangular merger/demerger (\1), share class, ISIN, share count, and par value "
        r"of consideration shares must only be filled in for the acquiring parent company, not "
        r"both companies.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) mangler pålydende per vederlagsaksje i overtakende "
            r"morselskap\.$"
        ),
        r"Event on \1 is missing the par value per consideration share in the acquiring parent "
        r"company.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) mangler pålydende per vederlagsaksje i overtakende "
            r"selskap\.$"
        ),
        r"Event on \1 is missing the par value per consideration share in the acquiring company.",
    ),
    (
        re.compile(
            r"^Utfisjoneringen (\d{4}-\d{2}-\d{2}) må ha en nedsettelse av aksjekapital større "
            r"enn 0\.$"
        ),
        r"Demerger on \1 must have a share capital reduction greater than 0.",
    ),
    (
        re.compile(
            r"^Ved trekantfisjon \((\d{4}-\d{2}-\d{2})\) kan ISIN, aksjeklasse, vederlagsaksjer "
            r"og pålydende bare fylles ut for overtakende morselskap\.$"
        ),
        r"For a triangular demerger (\1), ISIN, share class, consideration shares, and par value "
        r"may only be filled in for the acquiring parent company.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har vederlagsaksjer i morselskapet uten pålydende "
            r"per vederlagsaksje\.$"
        ),
        r"Event on \1 has consideration shares in the parent company without a par value per "
        r"consideration share.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har vederlagsaksjer uten pålydende per "
            r"vederlagsaksje\.$"
        ),
        r"Event on \1 has consideration shares without a par value per consideration share.",
    ),
    (
        re.compile(
            r"^Utfisjoneringen (\d{4}-\d{2}-\d{2}) har nedsettelse (.+) kr, men summen på "
            r"aksjonærlinjene er (.+) kr\.$"
        ),
        r"Demerger on \1 has a reduction of NOK \2, but the sum on the shareholder lines is "
        r"NOK \3.",
    ),
    (
        re.compile(
            r"^Post 30 på aksjonærnivå \((\d{4}-\d{2}-\d{2})\) krever overtakende selskaps "
            r"\(eller morselskaps\) org\.nr\.$"
        ),
        r"Item 30 at the shareholder level (\1) requires the acquiring company's (or parent "
        r"company's) organisation number.",
    ),
    (
        re.compile(
            r"^Aksjeklasseendringen (\d{4}-\d{2}-\d{2}) har (\d+) aksjer, men (\d+) fordelt på "
            r"aksjonærene\.$"
        ),
        r"Share class change on \1 has \2 shares, but \3 are allocated across shareholders.",
    ),
    (
        re.compile(
            r"^Tilbakebetalingen av innbetalt kapital (\d{4}-\d{2}-\d{2}) må ha et beløp større "
            r"enn 0\.$"
        ),
        r"Repayment of paid-in capital on \1 must have an amount greater than 0.",
    ),
    (
        re.compile(
            r"^Tilbakebetalingen (\d{4}-\d{2}-\d{2}) har samlet beløp (.+) kr, men summen på "
            r"aksjonærene er (.+) kr\.$"
        ),
        r"Repayment on \1 has a total amount of NOK \2, but the shareholder total is NOK \3.",
    ),
    # Helper-generated event orgnr / share-class / ISIN findings
    (
        re.compile(r"^Hendelsen (\d{4}-\d{2}-\d{2}) mangler overdragende selskaps org\.nr\.$"),
        r"Event on \1 is missing the transferring company's organisation number.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) mangler overtakende selskaps org\.nr\. "
            r"\(konsernfusjon/-fisjon\)\.$"
        ),
        r"Event on \1 is missing the acquiring company's organisation number "
        r"(group merger/demerger).",
    ),
    (
        re.compile(r"^Hendelsen (\d{4}-\d{2}-\d{2}) mangler overtakende selskaps org\.nr\.$"),
        r"Event on \1 is missing the acquiring company's organisation number.",
    ),
    (
        re.compile(r"^Hendelsen (\d{4}-\d{2}-\d{2}) mangler overtakende morselskaps org\.nr\.$"),
        r"Event on \1 is missing the acquiring parent company's organisation number.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har ugyldig overdragende selskaps org\.nr\. "
            r"\((.+)\)\.$"
        ),
        r"Event on \1 has an invalid transferring company organisation number (\2).",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har ugyldig overtakende selskaps org\.nr\. "
            r"\(konsernfusjon/-fisjon\) \((.+)\)\.$"
        ),
        r"Event on \1 has an invalid acquiring company organisation number for group "
        r"merger/demerger (\2).",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har ugyldig overtakende selskaps org\.nr\. \((.+)\)\.$"
        ),
        r"Event on \1 has an invalid acquiring company organisation number (\2).",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har ugyldig overtakende morselskaps org\.nr\. "
            r"\((.+)\)\.$"
        ),
        r"Event on \1 has an invalid acquiring parent company organisation number (\2).",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har ugyldig aksjeklassekode \((.+)\) for "
            r"overdragende selskap\.$"
        ),
        r"Event on \1 has an invalid share class code (\2) for the transferring company.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har ugyldig aksjeklassekode \((.+)\) for "
            r"overtakende morselskap\.$"
        ),
        r"Event on \1 has an invalid share class code (\2) for the acquiring parent company.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har ugyldig aksjeklassekode \((.+)\) for "
            r"overtakende selskap\.$"
        ),
        r"Event on \1 has an invalid share class code (\2) for the acquiring company.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har ugyldig aksjeklassekode \((.+)\) for "
            r"sammenslåing/deling eller korrigering av aksjeklasse\.$"
        ),
        r"Event on \1 has an invalid share class code (\2) for share class merge, split, or "
        r"correction.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har ugyldig ISIN \((.+)\) for overdragende "
            r"selskap\. Skatteetaten krever formatet NO etterfulgt av 10 siffer\.$"
        ),
        r"Event on \1 has an invalid ISIN (\2) for the transferring company. "
        r"Skatteetaten requires the format NO followed by 10 digits.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har ugyldig ISIN \((.+)\) for overtakende "
            r"morselskap\. Skatteetaten krever formatet NO etterfulgt av 10 siffer\.$"
        ),
        r"Event on \1 has an invalid ISIN (\2) for the acquiring parent company. "
        r"Skatteetaten requires the format NO followed by 10 digits.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har ugyldig ISIN \((.+)\) for overtakende "
            r"selskap\. Skatteetaten krever formatet NO etterfulgt av 10 siffer\.$"
        ),
        r"Event on \1 has an invalid ISIN (\2) for the acquiring company. "
        r"Skatteetaten requires the format NO followed by 10 digits.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) har ugyldig ISIN \((.+)\) for "
            r"sammenslåing/deling eller korrigering av aksjeklasse\. Skatteetaten krever "
            r"formatet NO etterfulgt av 10 siffer\.$"
        ),
        r"Event on \1 has an invalid ISIN (\2) for share class merge, split, or correction. "
        r"Skatteetaten requires the format NO followed by 10 digits.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) mangler aksjeklasse \(01 til 13\) eller ISIN for "
            r"overdragende selskap\.$"
        ),
        r"Event on \1 is missing a share class (01 to 13) or ISIN for the transferring company.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) mangler aksjeklasse \(01 til 13\) eller ISIN for "
            r"overtakende morselskap\.$"
        ),
        r"Event on \1 is missing a share class (01 to 13) or ISIN for the acquiring parent "
        r"company.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) mangler aksjeklasse \(01 til 13\) eller ISIN for "
            r"overtakende selskap\.$"
        ),
        r"Event on \1 is missing a share class (01 to 13) or ISIN for the acquiring company.",
    ),
    (
        re.compile(
            r"^Hendelsen (\d{4}-\d{2}-\d{2}) mangler aksjeklasse \(01 til 13\) eller ISIN for "
            r"sammenslåing/deling eller korrigering av aksjeklasse\.$"
        ),
        r"Event on \1 is missing a share class (01 to 13) or ISIN for share class merge, split, "
        r"or correction.",
    ),
    (
        re.compile(r"^aksjeklasse (\S+) finnes allerede i selskapet$"),
        r"Share class \1 already exists in this company.",
    ),
    (
        re.compile(
            r"^Skatteetaten har ingen tidligere aksjonærregisteroppgave å hente for (\d{4})\. "
            r"For nystiftede selskaper legger du inn aksjeklassen og stiftelsen direkte\.$"
        ),
        r"Skatteetaten has no prior shareholder register return to fetch for \1. "
        r"For newly incorporated companies, enter the share class and incorporation event "
        r"directly.",
    ),
    # --- Skatteetaten Skattekort / A-melding & Payroll dynamic patterns ---
    (
        re.compile(
            r"^Skatteetatens tjeneste for skattekort svarte med midlertidig feil "
            r"\(HTTP (\d+)\)\. Prøv igjen om et øyeblikk\.$"
        ),
        r"Skatteetaten's tax card service returned a temporary error (HTTP \1). "
        r"Please try again shortly.",
    ),
    (
        re.compile(r"^Skatteetaten Skattekort API svarte HTTP (\d+)\.$"),
        r"Skatteetaten Tax Card API returned HTTP \1.",
    ),
    (
        re.compile(r"^Skatteetaten A-melding API svarte HTTP (\d+)\.$"),
        r"Skatteetaten A-melding API returned HTTP \1.",
    ),
    (
        re.compile(r"^Skatteetaten tillater høyst (\d+) fødselsnumre per bestilling\.$"),
        r"Skatteetaten allows at most \1 national ID numbers per tax card order.",
    ),
    (
        re.compile(r"^Uventet bestillingsstatus for avstemmingsrapport \(A07\): (.+?)\.$"),
        r"Unexpected order status for the A07 reconciliation report: \1.",
    ),
    (
        re.compile(r"^konto (\S+) er deaktivert\. Aktiver den i kontoplanen før bokføring$"),
        r"Account \1 is deactivated. Reactivate it in the chart of accounts before posting.",
    ),
    (
        re.compile(r"^kontoplanen mangler konto (\S+)$"),
        r"The chart of accounts is missing account \1.",
    ),
    (
        re.compile(r"^finner ikke bankkonto (\S+) i selskapets kontoplan$"),
        r"Bank account \1 was not found in the company's chart of accounts.",
    ),
    (
        re.compile(
            r"^konto (\S+) er ikke en bank- eller kontantkonto\. Bruk 1920, 1900 eller en "
            r"konto merket som bankkonto i kontoplanen$"
        ),
        r"Account \1 is not a bank or cash account. Use 1920, 1900, or an account marked as a "
        r"bank account in the chart of accounts.",
    ),
    (
        re.compile(r"^ugyldig arbeidsforholdstype «(.+?)»$"),
        r'Invalid employment type "\1".',
    ),
    (
        re.compile(r"^ugyldig lønnstype «(.+?)»$"),
        r'Invalid salary type "\1".',
    ),
    (
        re.compile(r"^ugyldig virksomhetsnummer \(underenhet\): (.+)$"),
        r"Invalid sub-entity organisation number: \1.",
    ),
    (
        re.compile(r"^ugyldig org\.nr\. for OTP-leverandør: (.+)$"),
        r"Invalid organisation number for OTP provider: \1.",
    ),
    (
        re.compile(r"^finner ikke aktiv ansatt med id (\d+) i dette selskapet$"),
        r"Active employee with ID \1 was not found in this company.",
    ),
    (
        re.compile(r"^lønnsart «(.+?)» er deaktivert$"),
        r'Pay code "\1" is deactivated.',
    ),
    (
        re.compile(
            r"^ugyldig variabel lønnstype «(.+?)»\. Velg timelonn, overtid, bonus, provisjon, "
            r"tillegg, trekk, styrehonorar, frilanser eller kaar\.$"
        ),
        r'Invalid variable pay type "\1". Choose timelonn, overtid, bonus, provisjon, tillegg, '
        r"trekk, styrehonorar, frilanser, or kaar.",
    ),
    (
        re.compile(r"^beløp \((.+?) kr\) stemmer ikke med timer \* timesats \((.+?) kr\)$"),
        r"Amount (\1 NOK) does not match hours * hourly rate (\2 NOK).",
    ),
    (
        re.compile(
            r"^reiseregning nr\. (\d+) \((.+?)\) må kobles til en aktiv ansatt "
            r"før den kan tas med i lønnskjøring$"
        ),
        r"Travel claim no. \1 (\2) must be linked to an active employee before it can be "
        r"included in a payroll run.",
    ),
    (
        re.compile(
            r"^selskapet var ikke mva-registrert (\d{4}-\d{2}-\d{2}), så mva-kode (\S+) på "
            r"reiseregning nr\. (\d+) kan ikke gi mva-fradrag ved utbetaling i lønn$"
        ),
        r"The company was not VAT-registered on \1, so VAT code \2 on travel claim no. \3 "
        r"cannot deduct input VAT during payroll payout.",
    ),
    (
        re.compile(r"^selskapet har ingen mva-kode (\S+)$"),
        r"The company does not have VAT code \1.",
    ),
    (
        re.compile(r"^ugyldig inntektsår: (.+)$"),
        r"Invalid income year: \1.",
    ),
    (
        re.compile(
            r"^ugyldig ytelsestype «(.+?)»\. Velg sykepenger, foreldrepenger eller pleiepenger$"
        ),
        r'Invalid benefit type "\1". Choose sykepenger, foreldrepenger, or pleiepenger.',
    ),
    (
        re.compile(r"^reversering av NAV-refusjon krever en begrunnelse på minst (\d+) tegn$"),
        r"Reversing a NAV refund claim requires a written reason of at least \1 characters.",
    ),
    (
        re.compile(r"^begrunnelsen kan være høyst (\d+) tegn$"),
        r"The reason may be at most \1 characters.",
    ),
    (
        re.compile(r"^ugyldig år for a-melding: (.+)$"),
        r"Invalid year for A-melding: \1.",
    ),
    (
        re.compile(r"^ugyldig år for sammenstillingsoppgave: (.+)$"),
        r"Invalid year for annual income statement: \1.",
    ),
    (
        re.compile(r"^ugyldig år for A07-import: (.+)$"),
        r"Invalid year for A07 import: \1.",
    ),
    (
        re.compile(r"^ugyldig år for avstemming: (.+)$"),
        r"Invalid year for reconciliation: \1.",
    ),
    (
        re.compile(r"^ugyldig år for lønnskjøring: (.+)$"),
        r"Invalid year for payroll run: \1.",
    ),
    (
        re.compile(r"^ugyldig måned for a-melding: (.+)$"),
        r"Invalid month for A-melding: \1.",
    ),
    (
        re.compile(r"^ugyldig kilde for ekstern a-melding: (.+)$"),
        r"Invalid source for external A-melding: \1.",
    ),
    (
        re.compile(r"^ugyldig (fra-måned|til-måned) for A07-import: (.+)$"),
        r"Invalid month for A07 import: \2.",
    ),
    (
        re.compile(r"^fra-måned \((\d+)\) kan ikke være etter til-måned \((\d+)\)$"),
        r"Start month (\1) cannot be after end month (\2).",
    ),
    (
        re.compile(
            r"^A07-rapporten gjelder organisasjonsnummer (\S+), ikke dette selskapet \((\S+)\)\.$"
        ),
        r"The A07 report belongs to organisation number \1, not this company (\2).",
    ),
    (
        re.compile(
            r"^Myntos leser høyst (\d+) SAF-T-filer, en for hvert år\. "
            r"Velg et startår under «Flere valg» for å hente inn nyere år\.?$"
        ),
        r'Myntos reads at most \1 SAF-T files, one per year. Choose a start year under "More '
        r'options" to import newer years.',
    ),
    (
        re.compile(
            r"^Myntos leser høyst (\d+) filer, en per år, på en gang\. "
            r"Velg et startår for å hente inn nyere år\.?$"
        ),
        r"Myntos reads at most \1 files, one per year, at once. Choose a start year to import "
        r"newer years.",
    ),
    (
        re.compile(
            r"^[Ii]ngen av SAF-T-filene gjelder fra og med (\d{4}) \(filene gjelder ([^)]+)\)\. "
            r"Velg et tidligere startår, eller la startår stå tomt\.?$"
        ),
        r"None of the SAF-T files cover \1 or later (the files cover \2). Choose an earlier "
        r"start year, or leave the start year blank.",
    ),
    (
        re.compile(
            r"^[Ff]ilene gjelder ([^,]+), og ingen av dem er fra og med (\d{4})\. "
            r"Velg et tidligere startår, eller la startår stå tomt\.?$"
        ),
        r"The files cover \1, and none of them are from \2 onwards. Choose an earlier start "
        r"year, or leave the start year blank.",
    ),
    (
        re.compile(
            r"^[Ss]tartåret \((\d{4})\) kan ikke være etter «Til og med»-datoen \(([^)]+)\)\.?$"
        ),
        r'The start year (\1) cannot be after the "Through date" (\2).',
    ),
    (
        re.compile(
            r"^[Ff]ilene har til sammen mer enn ([\d\s\u00a0]+) bilagslinjer, som er flere enn "
            r"Myntos fører i en import\. Velg et senere startår under «Flere valg» for å hente "
            r"inn færre år om gangen\.?$"
        ),
        r"The files have more than \1 voucher lines in total, which is more than Myntos posts "
        r'in a single import. Choose a later start year under "More options" to import fewer '
        r"years at a time.",
    ),
    (
        re.compile(
            r"^en API-nøkkel kan ikke slå på automatisk utsendelse av e-post for purreplan "
            r"\(regel 5\)\. Personen må slå på e-postutsendelse selv i (.+?)\.?$"
        ),
        r"An API key cannot enable automatic email delivery for a reminder plan (rule 5). "
        r"The person must enable email delivery themselves in \1.",
    ),
    (
        re.compile(
            r"^en API-nøkkel kan ikke endre purreplanen mens automatisk utsendelse av e-post "
            r"er slått på \(regel 5\)\. Personen må gjøre endringen selv i (.+?)\.?$"
        ),
        r"An API key cannot modify the reminder plan while automatic email delivery is "
        r"enabled (rule 5). The person must make the change themselves in \1.",
    ),
    (
        re.compile(r"^Ugyldig .+ for bankoppslag\.?$"),
        r"Invalid identifier for bank lookup.",
    ),
    # --- Wave 1 patterns: Payroll duplicate runs, holiday pay, tax cards, proration, leavers ---
    (
        re.compile(
            r"^det finnes allerede en bokført lønnskjøring for (.+?)\. Bekreft at du vil "
            r"opprette en ekstra kjøring eller korreksjon for samme måned\.$"
        ),
        r"A posted payroll run already exists for \1. Confirm that you want to create an "
        r"extra run or correction for the same month.",
    ),
    (
        re.compile(
            r"^det finnes allerede et utkast til lønnskjøring for (.+?)\. Endre eller slett "
            r"det eksisterende utkastet, eller bekreft at du vil opprette en ekstra kjøring\.$"
        ),
        r"A draft payroll run already exists for \1. Edit or delete the existing draft, "
        r"or confirm that you want to create an extra run.",
    ),
    (
        re.compile(
            r"^det finnes allerede en bokført ordinær lønnskjøring for (.+?) for (.+?)\. "
            r"Bekreft at du vil bokføre fastlønn på nytt i samme måned\.$"
        ),
        r"A posted ordinary payroll run already exists for \1 for \2. Confirm that you want "
        r"to post base salary again in the same month.",
    ),
    (
        re.compile(
            r"^feriepenger for (.+?) er allerede utbetalt i (\d{4}) \(([^)]+) kr\) og kan "
            r"ikke utbetales på nytt\.$"
        ),
        r"Holiday pay for \1 has already been paid out in \2 (\3 NOK) and cannot be paid "
        r"out again.",
    ),
    (
        re.compile(
            r"^feriepenger for (.+?) overstiger gjenstående utestående feriepenger "
            r"\(([^ ]+) kr etter ([^ ]+) kr allerede utbetalt i (\d{4})\)\. Oppdater "
            r"utkastet før bokføring\.$"
        ),
        r"Holiday pay for \1 exceeds the remaining unpaid holiday pay (\2 NOK after "
        r"\3 NOK already paid out in \4). Update the draft before posting.",
    ),
    (
        re.compile(
            r"^Det finnes allerede en bokført lønnskjøring for (.+?)\. Kontroller at "
            r"ordinær lønn ikke kjøres dobbelt før du oppretter en ekstra kjøring eller "
            r"korreksjon\.$"
        ),
        r"A posted payroll run already exists for \1. Verify that ordinary salary is not "
        r"run twice before creating an extra run or correction.",
    ),
    (
        re.compile(
            r"^Det finnes allerede et utkast til lønnskjøring for (.+?)\. Oppdater "
            r"eksisterende utkast i stedet for å opprette et nytt\.$"
        ),
        r"A draft payroll run already exists for \1. Update the existing draft instead "
        r"of creating a new one.",
    ),
    (
        re.compile(
            r"^(.+?) sluttet (\d{4}-\d{2}-\d{2}) og er ikke med i junikjøringen fordi det "
            r"ikke er registrert utestående feriepenger fra (\d{4}) i Myntos\. Kontroller "
            r"om vedkommende har feriepenger til gode som ikke ble utbetalt ved "
            r"sluttoppgjør\.$"
        ),
        r"\1 left on \2 and is excluded from the June settlement because no unpaid holiday "
        r"pay from \3 is recorded in Myntos. Verify whether they still have unpaid holiday "
        r"pay that was not settled on termination.",
    ),
    (
        re.compile(
            r"^(.+?) har avsluttet arbeidsforholdet, men er tatt med i feriepengeoppgjøret "
            r"med utestående feriepenger fra (\d{4}) \(([^)]+) kr\)\.$"
        ),
        r"\1 has ended employment but is included in the holiday pay settlement with "
        r"unpaid holiday pay from \2 (\3 NOK).",
    ),
    (
        re.compile(
            r"^(.+?) mangler skattekort for (\d{4}): fjorårets skattekort \((\d{4})\) "
            r"brukes midlertidig i januar\. Hent eller oppdater skattekort for (\d{4}) "
            r"før februar\.$"
        ),
        r"\1 has no tax card for \2: last year's tax card (\3) is used temporarily in "
        r"January. Fetch or update the tax card for \4 before February.",
    ),
    (
        re.compile(
            r"^(.+?) har kun frikort fra (\d{4}) og mangler skattekort for (\d{4}): "
            r"fjorårets frikort kan ikke gjenbrukes, så det trekkes 50 % skatt "
            r"\(skattebetalingsloven § 5-5\)\. Hent eller oppdater skattekort for (\d{4})\.$"
        ),
        r"\1 only has a tax-exemption card from \2 and has no tax card for \3: last year's "
        r"exemption card cannot be reused, so 50% tax is withheld (Tax Payment Act § 5-5). "
        r"Fetch or update the tax card for \4.",
    ),
    (
        re.compile(
            r"^(.+?) har kildeskattkort fra (\d{4}) og mangler skattekort for (\d{4}): "
            r"det trekkes 50 % skatt \(skattebetalingsloven § 5-5\)\. Hent eller oppdater "
            r"skattekort for (\d{4})\.$"
        ),
        r"\1 has a PAYE (kildeskatt) card from \2 and has no tax card for \3: 50% tax is "
        r"withheld (Tax Payment Act § 5-5). Fetch or update the tax card for \4.",
    ),
    (
        re.compile(
            r"^(.+?) har skattekort for (\d{4}), ikke (\d{4}): det trekkes 50 % skatt "
            r"\(skattebetalingsloven § 5-5\)\. Hent eller oppdater skattekort for (\d{4})\.$"
        ),
        r"\1 has a tax card for \2, not \3: 50% tax is withheld (Tax Payment Act § 5-5). "
        r"Fetch or update the tax card for \4.",
    ),
    (
        re.compile(
            r"^(.+?) var kun ansatt deler av måneden \((\d{4}-\d{2}-\d{2}) til "
            r"(\d{4}-\d{2}-\d{2}), (\d+) av (\d+) kalenderdager\): fastlønnen er beregnet "
            r"forholdsmessig til ([^ ]+) kr \(av ([^ ]+) kr\)\. Overstyr grunnlønnen "
            r"dersom bedriften beregner delmåned etter arbeidsdager\.$"
        ),
        r"\1 was employed for part of the month (\2 to \3, \4 of \5 calendar days): "
        r"base salary has been prorated to \6 NOK (of \7 NOK). Override base salary if "
        r"the company prorates partial months by working days.",
    ),
    (
        re.compile(
            r"^(.+?) startet midt i måneden \((\d{4}-\d{2}-\d{2}), (\d+) av (\d+) "
            r"kalenderdager\): fastlønnen er beregnet forholdsmessig til ([^ ]+) kr "
            r"\(av ([^ ]+) kr\)\. Overstyr grunnlønnen dersom bedriften beregner delmåned "
            r"etter arbeidsdager\.$"
        ),
        r"\1 started mid-month (\2, \3 of \4 calendar days): base salary has been prorated "
        r"to \5 NOK (of \6 NOK). Override base salary if the company prorates partial "
        r"months by working days.",
    ),
    (
        re.compile(
            r"^(.+?) sluttet midt i måneden \((\d{4}-\d{2}-\d{2}), (\d+) av (\d+) "
            r"kalenderdager\): fastlønnen er beregnet forholdsmessig til ([^ ]+) kr "
            r"\(av ([^ ]+) kr\)\. Overstyr grunnlønnen dersom bedriften beregner delmåned "
            r"etter arbeidsdager\.$"
        ),
        r"\1 left mid-month (\2, \3 of \4 calendar days): base salary has been prorated "
        r"to \5 NOK (of \6 NOK). Override base salary if the company prorates partial "
        r"months by working days.",
    ),
    # --- Wave 1 patterns: MVA period lock & Aksjonærregisteroppgaven ---
    (
        re.compile(
            r"^kan ikke endre terminlengde til «([^»]+)» for (\d{4}) fordi det allerede "
            r"finnes sendte eller registrerte mva-meldinger med «([^»]+)» i dette året\. "
            r"Endring av terminlengde gjelder først fra 1\. januar i neste kalenderår uten "
            r"sendte terminer\.?$"
        ),
        r'Cannot change VAT reporting frequency to "\1" for \2 because filed or recorded '
        r'VAT returns using "\3" already exist for this year. Frequency changes take effect '
        r"from 1 January of the next calendar year with no filed returns.",
    ),
    (
        re.compile(
            r"^året (\d{4}) har allerede sendte mva-meldinger med «([^»]+)», så en melding "
            r"med annen terminlengde kan ikke sendes for samme år\.?$"
        ),
        r'Year \1 already has filed VAT returns using "\2", so a return with a different '
        r"reporting frequency cannot be submitted for the same year.",
    ),
    (
        re.compile(
            r"^Inntektsåret (\d{4}) er ikke avsluttet ennå\. Aksjonærregisteroppgaven kan "
            r"sendes fra 1\. januar (\d{4}) \(eller tidligere dersom selskapet er avviklet "
            r"i inntektsåret\)\.$"
        ),
        r"Income year \1 has not ended yet. The Shareholder Register return can be "
        r"submitted from 1 January \2 (or earlier if the company was dissolved during the "
        r"income year).",
    ),
    (
        re.compile(
            r"^Aksjonærregisteroppgaven for aksjeklasse ([^ ]+) og inntektsåret (\d{4}) er "
            r"allerede sendt inn med de samme opplysningene\. Gjør først endringer i "
            r"aksjeeierboken hvis du skal sende en endringsmelding\.$"
        ),
        r"The Shareholder Register return for share class \1 and income year \2 has "
        r"already been submitted with identical details. Update the shareholder ledger "
        r"first before submitting an amended return.",
    ),
    # --- Wave 1 patterns: Leverandør duplicate, Faktura credit/refund, Incoming EHF ---
    (
        re.compile(
            r"^leverandørfaktura ((?>(?:(?! fra ).)+)) fra "
            r"((?>(?:(?! er allerede registrert ).)+)) er allerede registrert "
            r"\(bilag ([^)]+)\)\. Kontroller at den ikke føres dobbelt, eller bekreft "
            r"duplikat for å registrere likevel\.?$"
        ),
        r"Supplier invoice \1 from \2 is already registered (voucher \3). Verify that it "
        r"is not booked twice, or confirm duplicate to register anyway.",
    ),
    (
        re.compile(
            r"^leverandørfaktura ((?>(?:(?! fra ).)+)) fra "
            r"((?>(?:(?! er allerede registrert\.).)+)) er allerede registrert\. Kontroller at "
            r"den ikke føres dobbelt, eller bekreft duplikat for å registrere likevel\.?$"
        ),
        r"Supplier invoice \1 from \2 is already registered. Verify that it is not booked "
        r"twice, or confirm duplicate to register anyway.",
    ),
    (
        re.compile(
            r"^leverandørkreditnota ((?>(?:(?! fra ).)+)) fra "
            r"((?>(?:(?! er allerede registrert ).)+)) er allerede registrert "
            r"\(bilag ([^)]+)\)\. Kontroller at den ikke føres dobbelt, eller bekreft "
            r"duplikat for å registrere likevel\.?$"
        ),
        r"Supplier credit note \1 from \2 is already registered (voucher \3). Verify that "
        r"it is not booked twice, or confirm duplicate to register anyway.",
    ),
    (
        re.compile(
            r"^leverandørkreditnota ((?>(?:(?! fra ).)+)) fra "
            r"((?>(?:(?! er allerede registrert\.).)+)) er allerede registrert\. Kontroller at "
            r"den ikke føres dobbelt, eller bekreft duplikat for å registrere likevel\.?$"
        ),
        r"Supplier credit note \1 from \2 is already registered. Verify that it is not "
        r"booked twice, or confirm duplicate to register anyway.",
    ),
    (
        re.compile(
            r"^faktura (.+?) er tapsført \(bilag ([^)]+)\) og kan ikke krediteres\. "
            r"Reverser tapsføringsbilaget først før du utsteder kreditnota, ellers blir "
            r"kundefordring og mva tilbakeført to ganger \(merverdiavgiftsloven § 4-7\)\.?$"
        ),
        r"Invoice \1 has been written off as bad debt (voucher \2) and cannot be credited. "
        r"Reverse the bad-debt write-off voucher first before issuing a credit note, "
        r"otherwise the receivable and VAT would be reversed twice (Norwegian VAT Act § 4-7).",
    ),
    (
        re.compile(
            r"^faktura (.+?) er tapsført og kan ikke krediteres\. Reverser "
            r"tapsføringsbilaget først før du utsteder kreditnota, ellers blir "
            r"kundefordring og mva tilbakeført to ganger \(merverdiavgiftsloven § 4-7\)\.?$"
        ),
        r"Invoice \1 has been written off as bad debt and cannot be credited. Reverse the "
        r"bad-debt write-off voucher first before issuing a credit note, otherwise the "
        r"receivable and VAT would be reversed twice (Norwegian VAT Act § 4-7).",
    ),
    (
        re.compile(
            r"^faktura ((?>(?:(?! er ikke betalt ).)+)) er ikke betalt av kunden, så "
            r"kreditnota ((?>(?:(?! har intet innbetalt ).)+)) har intet innbetalt beløp "
            r"å utbetale som refusjon\.?$"
        ),
        r"Invoice \1 has not been paid by the customer, so credit note \2 has no paid "
        r"amount to refund.",
    ),
    (
        re.compile(
            r"^kunden har ikke betalt mer enn det som gjenstår på faktura ([^,\n]+), så "
            r"kreditnota ([^\s\n]+) utligner kundefordringen og har intet beløp til utbetaling\.?$"
        ),
        r"The customer has not paid more than the remaining balance on invoice \1, so "
        r"credit note \2 offsets the receivable and has no amount to refund.",
    ),
    (
        re.compile(
            r"^hele det innbetalte beløpet som kan refunderes på kreditnota (.+?), er "
            r"allerede utbetalt\.?$"
        ),
        r"The entire refundable paid amount on credit note \1 has already been paid out.",
    ),
    (
        re.compile(
            r"^kategorien «([^»]+)» kan ikke brukes som kreditnota ved "
            r"kontantstrømbokføring\. Velg en refusjonskategori \(for eksempel "
            r"refusjon_annen_kostnad\) eller bokfør som leverandørkreditnota på konto 2400\.?$"
        ),
        r'Category "\1" cannot be used for a credit note in cash-flow booking. Choose a '
        r"refund category (for example refusjon_annen_kostnad) or book it as a supplier "
        r"credit note on account 2400.",
    ),
    # --- Wave 1 patterns: Oppgjør, ZTL payments/booking, Firmakort FX, Travel ---
    (
        re.compile(
            r"^Oppgjøret ((?>(?:(?! fra ).)+)) fra "
            r"((?>(?:(?! er allerede bokført ).)+)) er allerede bokført "
            r"\(bilag ([^)]+)\)\. Reverser det eksisterende bilaget først dersom du vil "
            r"bokføre oppgjøret på nytt\.$"
        ),
        r"Settlement \1 from \2 is already booked (voucher \3). Reverse the existing "
        r"voucher first if you want to book this settlement again.",
    ),
    (
        re.compile(
            r"^Leverandørfaktura (.+?) er oppgitt flere ganger i samme "
            r"betalingsforespørsel\.$"
        ),
        r"Supplier invoice \1 is listed more than once in the same payment request.",
    ),
    (
        re.compile(
            r"^Leverandørfaktura (.+?) har allerede en aktiv eller fullført bankbetaling "
            r"\(status: ([^)]+)\)\. Avbryt eller bokfør den eksisterende betalingen før "
            r"du oppretter en ny\.$"
        ),
        r"Supplier invoice \1 already has an active or completed bank payment (status: \2). "
        r"Cancel or book the existing payment before creating a new one.",
    ),
    (
        re.compile(r"^Betalingen er allerede bokført fra banklinjen \(bilag ([^)]+)\)\.$"),
        r"This payment is already booked from the bank statement line (voucher \1).",
    ),
    (
        re.compile(
            r"^Mva-betalingen på ([^ ]+) kr er allerede bokført \(bilag ([^,]+), "
            r"(\d{4}-\d{2}-\d{2})\)\. Kontroller Bankavstemming eller bilaget før du "
            r"bokfører på nytt\.$"
        ),
        r"The VAT payment of \1 NOK is already booked (voucher \2, \3). Check Bank "
        r"Reconciliation or the voucher before booking again.",
    ),
    (
        re.compile(
            r"^Forskuddstrekk på ([^ ]+) kr er allerede bokført \(bilag ([^,]+), "
            r"(\d{4}-\d{2}-\d{2})\)\. Kontroller Bankavstemming eller bilaget før du "
            r"bokfører på nytt\.$"
        ),
        r"Withholding tax of \1 NOK is already booked (voucher \2, \3). Check Bank "
        r"Reconciliation or the voucher before booking again.",
    ),
    (
        re.compile(
            r"^Lønnsutbetaling på ([^ ]+) kr er allerede bokført \(bilag ([^,]+), "
            r"(\d{4}-\d{2}-\d{2})\)\. Kontroller Bankavstemming eller bilaget før du "
            r"bokfører på nytt\.$"
        ),
        r"Salary payout of \1 NOK is already booked (voucher \2, \3). Check Bank "
        r"Reconciliation or the voucher before booking again.",
    ),
    (
        re.compile(
            r"^Forskuddstrekk for denne lønnskjøringen er allerede bokført \(blant annet "
            r"bilag ([^,]+), (\d{4}-\d{2}-\d{2})\)\. Kontroller Bankavstemming før du "
            r"bokfører på nytt\.$"
        ),
        r"Withholding tax for this payroll run is already booked (including voucher \1, \2). "
        r"Check Bank Reconciliation before booking again.",
    ),
    (
        re.compile(
            r"^Lønnsutbetaling for denne lønnskjøringen er allerede bokført \(blant annet "
            r"bilag ([^,]+), (\d{4}-\d{2}-\d{2})\)\. Kontroller Bankavstemming før du "
            r"bokfører på nytt\.$"
        ),
        r"Salary payout for this payroll run is already booked (including voucher \1, \2). "
        r"Check Bank Reconciliation before booking again.",
    ),
    (
        re.compile(
            r"^Utenlandsbetaling til (.+?) krever mottakerens fullstendige adresse "
            r"\(([^)]+)\)\. Legg inn leverandørens eller mottakerens adresse før du "
            r"sender betalingen\.$"
        ),
        r"Cross-border payment to \1 requires the recipient's full postal address (\2). "
        r"Enter the supplier's or recipient's address before sending the payment.",
    ),
    (
        re.compile(r"^Omregnet NOK-beløp på linje (\d+) ble 0,00 kr\.$"),
        r"Converted NOK amount on line \1 rounded to 0.00 NOK.",
    ),
    (
        re.compile(
            r"^Kortutskriften inneholder beløp i ([A-Z]{3}) uten NOK-beløp \(linje (\d+)\), "
            r"og valutakurs fra Norges Bank var ikke tilgjengelig for (\d{4}-\d{2}-\d{2})\. "
            r"Last opp en utskrift med NOK-beløp eller oppgi valutakurs for å importere\.$"
        ),
        r"The card statement contains amounts in \1 without a NOK amount (line \2), and the "
        r"Norges Bank exchange rate was unavailable for \3. Upload a statement with NOK "
        r"amounts or provide an exchange rate to import.",
    ),
    (
        re.compile(
            r"^Korttransaksjonen er i ([A-Z]{3}) uten omregnet NOK-beløp og kan ikke "
            r"bokføres 1:1 som norske kroner\. Oppgi belastet NOK-beløp \(nok_amount\) "
            r"eller valutakurs \(exchange_rate\) før bokføring\.$"
        ),
        r"This card transaction is in \1 without a converted NOK amount and cannot be "
        r"booked 1:1 as Norwegian kroner. Provide the billed NOK amount (nok_amount) or "
        r"exchange rate (exchange_rate) before booking.",
    ),
    (
        re.compile(
            r"^Linje (\d+): ([^ ]+) ([A-Z]{3}) omregnet til ([^ ]+) NOK med oppgitt "
            r"valutakurs ([^ ]+)\.$"
        ),
        r"Line \1: \2 \3 converted to \4 NOK using supplied exchange rate \5.",
    ),
    (
        re.compile(
            r"^Linje (\d+): ([^ ]+) ([A-Z]{3}) omregnet til ([^ ]+) NOK med Norges Banks "
            r"midkurs ([^ ]+) \((\d{4}-\d{2}-\d{2})\)\. Kontroller mot faktisk belastet "
            r"NOK-beløp på kortfakturaen\.$"
        ),
        r"Line \1: \2 \3 converted to \4 NOK using Norges Bank's reference rate \5 (\6). "
        r"Verify against the actual NOK amount billed on the card statement.",
    ),
    (
        re.compile(
            r"^kravet har trekkpliktig del på (.+?) kr og kan ikke utbetales direkte "
            r"her uten forskuddstrekk, arbeidsgiveravgift og A-melding\. Koble kravet "
            r"til en lønnskjøring under Lønn for å utbetale det\.?$"
        ),
        r"This claim includes a taxable portion of \1 NOK and cannot be paid out directly "
        r"here without withholding tax, employer NIC, and A-melding reporting. Link the "
        r"claim to a payroll run under Payroll to pay it out.",
    ),
    # --- Audit pass-2: A-melding ---
    (
        re.compile(
            r"^En innsending av a-melding for (\d{4}-\d{2}) pågår allerede\. "
            r"Vent et øyeblikk og oppdater status før du prøver igjen\.?$"
        ),
        r"An A-melding submission for \1 is already in progress. "
        r"Wait a moment and refresh status before trying again.",
    ),
    (
        re.compile(
            r"^ugyldig opplysningspliktig for a-melding: må bestå av nøyaktig (\d+) siffer$"
        ),
        r"Invalid reporting entity organisation number for A-melding: must be exactly \1 digits.",
    ),
    (
        re.compile(r"^ugyldig virksomhet for a-melding: må bestå av nøyaktig (\d+) siffer$"),
        r"Invalid sub-entity organisation number for A-melding: must be exactly \1 digits.",
    ),
    (
        re.compile(r"^ugyldig fødselsnummer for a-melding: må bestå av nøyaktig (\d+) siffer$"),
        r"Invalid national identity number for A-melding: must be exactly \1 digits.",
    ),
    (
        re.compile(r"^ugyldig ([^:\n]+) for a-melding: må bestå av nøyaktig (\d+) siffer$"),
        r"Invalid \1 for A-melding: must be exactly \2 digits.",
    ),
    (
        re.compile(r"^ugyldig månedsintervall for avstemming: (-?\d+) til (-?\d+)$"),
        r"Invalid month range for reconciliation: \1 to \2.",
    ),
    # --- Audit pass-2: Anlegg lowercase line amounts ---
    (
        re.compile(r"^linje (\d+): beløpet må være et gyldig beløp\.?$"),
        r"Line \1: the amount must be a valid amount.",
    ),
    (
        re.compile(r"^linje (\d+): beløpet er for stort\.?$"),
        r"Line \1: the amount is too large.",
    ),
    # --- Audit pass-2: Bank OCR / camt.054 & pain.001 ---
    (
        re.compile(
            r"^Melding (\d+), postering (\d+), transaksjon (\d+) er i ([^,\s]+), "
            r"men OCR/camt\.054 støtter bare norske kroner \(NOK\)$"
        ),
        r"Notification \1, entry \2, transaction \3 is in \4, "
        r"but OCR/camt.054 only supports Norwegian kroner (NOK).",
    ),
    (
        re.compile(
            r"^Melding (\d+), postering (\d+) er i ([^,\s]+), "
            r"men OCR/camt\.054 støtter bare norske kroner \(NOK\)$"
        ),
        r"Notification \1, entry \2 is in \3, "
        r"but OCR/camt.054 only supports Norwegian kroner (NOK).",
    ),
    (
        re.compile(
            r"^((?>(?:(?! er i ).)+)) er i ([^,\s]+), "
            r"men OCR/camt\.054 støtter bare norske kroner \(NOK\)$"
        ),
        r"\1 is in \2, but OCR/camt.054 only supports Norwegian kroner (NOK).",
    ),
    (
        re.compile(
            r"^betalingen er i ([^,\s]+) og kan ikke bokføres automatisk fra en NOK OCR-fil$"
        ),
        r"The payment is in \1 and cannot be booked automatically from a NOK OCR file.",
    ),
    (
        re.compile(r"^mottakers navn mangler på betalingslinje (.+)$"),
        r"Recipient name is missing on payment line \1.",
    ),
    (
        re.compile(
            r"^leverandørfaktura (.+?) er allerede betalt eller reversert og kan ikke "
            r"eksporteres for remittering$"
        ),
        r"Supplier invoice \1 is already paid or reversed and cannot be exported for payment.",
    ),
    (
        re.compile(
            r"^leverandørfaktura (.+?) er allerede betalt eller reversert og kan ikke "
            r"godkjennes for remittering$"
        ),
        r"Supplier invoice \1 is already paid or reversed and cannot be approved for payment.",
    ),
    (
        re.compile(
            r"^betalingsbeløpet for leverandørfaktura ((?>(?:(?! \().)+)) \(([0-9.,]+) kr\) "
            r"overstiger gjenværende utestående \(([0-9.,]+) kr\) og kan ikke eksporteres$"
        ),
        r"The payment amount for supplier invoice \1 (\2 NOK) exceeds the remaining unpaid "
        r"balance (\3 NOK) and cannot be exported.",
    ),
    (
        re.compile(
            r"^betalingsbeløpet for leverandørfaktura ((?>(?:(?! \().)+)) \(([0-9.,]+) kr\) "
            r"overstiger gjenværende utestående \(([0-9.,]+) kr\) og kan ikke godkjennes$"
        ),
        r"The payment amount for supplier invoice \1 (\2 NOK) exceeds the remaining unpaid "
        r"balance (\3 NOK) and cannot be approved.",
    ),
    *(
        (
            re.compile(rf"^{nb_prefix}: {nb_tail}$"),
            rf"{en_prefix}: {en_tail}",
        )
        for nb_prefix, en_prefix in (
            (r"leverandørfaktura (.+?)", r"Supplier invoice \1"),
            (r"betalingslinje (.+?)", r"Payment line \1"),
            (r"(.+?)", r"\1"),
        )
        for nb_tail, en_tail in (
            (r"beløpet må være et gyldig tall", "the amount must be a valid number."),
            (r"beløpet må være større enn null", "the amount must be greater than zero."),
            (
                r"beløpet kan ikke ha mer enn to desimaler \(hele øre\)",
                "the amount cannot have more than two decimal places (whole øre).",
            ),
            (
                r"beløpet overstiger maksgrensen for betalingsfiler",
                "the amount exceeds the maximum limit for payment files.",
            ),
        )
    ),
    # --- Audit pass-2: Konsern, Budsjett & Open Banking ZTL ---
    (
        re.compile(r"^SkatteFUNN-skjemaet støtter høyst (\d+) ansattlinjer$"),
        r"The SkatteFUNN schedule supports at most \1 employee lines.",
    ),
    (
        re.compile(r"^Deltakerfastsetting støtter høyst (\d+) deltakere$"),
        r"Partner tax assessment supports at most \1 partners.",
    ),
    (
        re.compile(r"^Antall ansatte må være mellom 1 og (\d+)$"),
        r"Number of employees must be between 1 and \1.",
    ),
    *(
        (
            re.compile(
                rf"^{re.escape(nb_label)} \(([^)]+)\) må være et endelig tall innenfor "
                r"tillatt område$"
            ),
            rf"{en_label} (\1) must be a finite number within the allowed range.",
        )
        for nb_label, en_label in (
            ("Timer", "Hours"),
            ("Timesats", "Hourly rate"),
            ("Eierandel", "Ownership share"),
            ("Arbeidsgodtgjørelse", "Work remuneration"),
            ("Uttak", "Withdrawals"),
            ("Innskudd", "Capital contribution"),
            ("Skjermingsgrunnlag", "Shielding basis"),
        )
    ),
    (
        re.compile(
            r"^beløp for konto (\S+) måned (\d+) må være et gyldig tall innenfor tillatt område$"
        ),
        r"Amount for account \1 month \2 must be a valid number within the allowed range.",
    ),
    (
        re.compile(
            r"^Utbetalingsbeløpet \(([0-9.,]+) kr\) overstiger gjenstående ubetalt beløp "
            r"\(([0-9.,]+) kr\) på lønnskjøringen og kan ikke godkjennes i BankID\.$"
        ),
        r"The payout amount (\1 NOK) exceeds the remaining unpaid amount (\2 NOK) "
        r"on this payroll run and cannot be approved in BankID.",
    ),
    # --- Audit pass-2: Dates out of range (Faktura, Recurring, Tilbud, Lager) ---
    (
        re.compile(r"^neste fakturadato (\d{4}-\d{2}-\d{2}) er utenfor gyldig område$"),
        r"Next invoice date \1 is outside the valid range.",
    ),
    (
        re.compile(r"^sluttdato (\d{4}-\d{2}-\d{2}) er utenfor gyldig område$"),
        r"End date \1 is outside the valid range.",
    ),
    (
        re.compile(r"^fakturadatoen (\d{4}-\d{2}-\d{2}) er utenfor gyldig område$"),
        r"Invoice date \1 is outside the valid range.",
    ),
    (
        re.compile(r"^datoen (\d{4}-\d{2}-\d{2}) er utenfor gyldig område$"),
        r"Date \1 is outside the valid range.",
    ),
    # --- Audit pass-2: Company closure reopen guard ---
    (
        re.compile(
            r"^det er satt opp et nytt regnskap for (\d+) etter at dette ble slettet\. "
            r"Slett det nye først hvis du vil åpne dette igjen\.?$"
        ),
        r"A newer set of books has been created for \1 after this one was deleted. "
        r"Delete the newer set of books first if you want to reopen this one.",
    ),
    # --- Audit pass-2: Leverandør, Attestering, Avtaler, Firmakort, Doc Mail & Koblinger ---
    (
        re.compile(r"^for mange valutakurser \(maks (\d+)\)$"),
        r"Too many exchange rates (max \1).",
    ),
    (
        re.compile(r"^prioritet kan være høyst (\d+)$"),
        r"Priority can be at most \1.",
    ),
    (
        re.compile(r"^Oppsigelsesfrist kan være høyst (\d+) dager$"),
        r"Notice period can be at most \1 days.",
    ),
    (
        re.compile(r"^CSV-filen har for mange kolonner \(maks (\d+)\)$"),
        r"The CSV file has too many columns (max \1).",
    ),
    (
        re.compile(r"^AutoPASS CSV-filen har for mange kolonner \(maks (\d+)\)$"),
        r"The AutoPASS CSV file has too many columns (max \1).",
    ),
    (
        re.compile(r"^Omregnet NOK-beløp på linje (\d+) er for stort\.$"),
        r"Converted NOK amount on line \1 is too large.",
    ),
    (
        re.compile(r"^samlet størrelse på e-postvedlegg kan ikke overstige (\d+) MB$"),
        r"Total email attachment size cannot exceed \1 MB.",
    ),
    (
        re.compile(
            r"^([^:\n]+): nettadressen kan ikke inneholde sti-parametere, "
            r"omvendt skråstrek eller «\.\.»$"
        ),
        r"\1: the URL cannot contain path parameters, backslashes, or '..'.",
    ),
    # --- Audit pass-2: Fravær, HR & Timer date bounds ---
    (
        re.compile(r"^en enkelt fraværsregistrering kan ikke overstige (\d+) dager$"),
        r"A single absence record cannot exceed \1 days.",
    ),
    (
        re.compile(r"^expiring_within_days må være mellom 0 og (\d+)$"),
        r"expiring_within_days must be between 0 and \1.",
    ),
    *(
        (
            re.compile(rf"^{re.escape(nb_label)} må ligge mellom år (\d{{4}}) og (\d{{4}})\.?$"),
            rf"{en_label} must be between \1 and \2.",
        )
        for nb_label, en_label in (
            ("startdato for arbeidsgiverperioden", "Employer-paid period start date"),
            ("sluttdato for arbeidsgiverperioden", "Employer-paid period end date"),
            ("første fraværsdag", "First day of absence"),
            ("starttidspunkt", "Start time"),
            ("sluttidspunkt", "End time"),
            ("referansedato", "Reference date"),
            ("startdato", "Start date"),
            ("sluttdato", "End date"),
            ("dato", "Date"),
        )
    ),
    # --- Audit pass-2: Dimensions & Kontoplan deletion guards ---
    (
        re.compile(
            r"^(\d+) attesteringsregler er knyttet til verdier i «([^»]+)», så den kan ikke "
            r"slettes\. Endre eller slett attesteringsreglene eller deaktiver dimensjonen i stedet$"
        ),
        r"\1 approval rule(s) are linked to values in '\2', so it cannot be deleted. "
        r"Edit or delete the approval rules or deactivate the dimension instead.",
    ),
    (
        re.compile(
            r"^(\d+) attesteringsregler er knyttet til ((?>(?:(?!, så den kan ikke slettes).)+)), "
            r"så den kan ikke slettes\. Endre eller slett attesteringsreglene eller deaktiver "
            r"verdien i stedet$"
        ),
        r"\1 approval rule(s) are linked to \2, so it cannot be deleted. "
        r"Edit or delete the approval rules or deactivate the value instead.",
    ),
    *(
        (
            re.compile(
                rf"^konto (\S+) kan ikke slettes fordi {re.escape(nb_reason)}\. "
                r"Deaktiver den i stedet, så forsvinner den fra nye føringer\.?$"
            ),
            rf"Account \1 cannot be deleted because {en_reason}. "
            r"Deactivate it instead so it no longer appears for new entries.",
        )
        for nb_reason, en_reason in (
            ("det er ført på den", "vouchers have been posted to it"),
            ("den har en inngående balanse", "it has an opening balance"),
            (
                "en kunde eller leverandør avregnes mot den",
                "a customer or supplier settles against it",
            ),
            (
                "den er valgt for selskapets andre mva-melding",
                "it is selected for the company's second VAT return",
            ),
            (
                "den er koblet til en registrert bankkonto",
                "it is linked to a registered bank account",
            ),
        )
    ),
    # Broad catch-all fallbacks (MUST stay at the end of _PATTERNS_EN after specific variants).
    (
        re.compile(r"^([a-z_][a-z0-9_]*) er for stort$"),
        r"\1 is too large.",
    ),
    (
        re.compile(r"^([^:\n]+) er utenfor gyldig område$"),
        r"\1 is outside the valid range.",
    ),
    (
        re.compile(r"^([^:\n]+) må ligge mellom år (\d{4}) og (\d{4})\.?$"),
        r"\1 must be between \2 and \3.",
    ),
    (
        re.compile(r"^([^:\n]+) må være et gyldig beløp\.?$"),
        r"\1 must be a valid amount.",
    ),
    (
        re.compile(r"^([^:\n]+) overstiger tillatt maksimumsbeløp\.?$"),
        r"\1 exceeds the maximum allowed amount.",
    ),
    (
        re.compile(r"^([^:\n]+) må være et endelig tall innenfor tillatt område\.?$"),
        r"\1 must be a finite number within the allowed range.",
    ),
    (
        re.compile(r"^([^:\n]+) må være et gyldig tall innenfor tillatt område\.?$"),
        r"\1 must be a valid number within the allowed range.",
    ),
    (
        re.compile(r"^Perioden (\d{4}-\d{2}) er låst.*$", re.IGNORECASE),
        r"Period \1 is locked. Unlock the period under Period lock to make changes.",
    ),
    (
        re.compile(r"^Regnskapsåret (\d{4}) er avsluttet.*$", re.IGNORECASE),
        r"Financial year \1 is closed. Reopen the year under Year-end closing to make changes.",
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
    "invalid_invitation": "Invalid invitation.",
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
        "These books cannot be reopened because the statutory retention period has expired or "
        "a newer open set of books exists for this organisation number in the same account."
    ),
    "invalid_email_token": "This link is invalid, already used, or has expired.",
    "email_already_verified": "This email address is already verified.",
    "released_email_missing": (
        "This account does not have an email address yet. "
        "Enter your email address under 'Your account' first."
    ),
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
    "invalid_agent_scope": "Invalid API key configuration or scope.",
    "agent_key_not_found": "API key not found.",
    "agent_rate_limited": "Rate limit exceeded for this API key. Wait a moment and try again.",
    "invalid_integration_key": "Invalid or revoked integration key.",
    "integration_key_wrong_address": "This integration key is not allowed from your IP address.",
    "not_for_integration_keys": "This action is not allowed for an invoicing integration key.",
    "invalid_integration_address": "Invalid IP address or CIDR range in the allowlist.",
    # Feedback
    "invalid_feedback": "Please check your feedback input and try again.",
    "feedback_not_found": "Feedback item not found.",
    "feedback_busy": "Too many feedback submissions this hour. Please try again later.",
    "feedback_inbox_full": "The feedback inbox is temporarily full. Please try again later.",
    # Peppol / EHF
    "peppol_not_available": "Peppol e-invoicing is not configured in this deployment.",
    "transmission_not_found": "EHF transmission not found.",
    "transmission_not_uncertain": (
        "Only uncertain EHF transmissions awaiting clarification can be settled manually."
    ),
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
    "ehf_monthly_limit": (
        "Default anti-abuse safeguard reached for Peppol EHF this month. EHF is 100% free in "
        "Myntos: email kontakt@myntos.no and we will remove the safeguard free of charge."
    ),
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
    "not_your_agent": "Only the user who issued the API key can manage its approval requests.",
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
    "attachment_already_removed": "This document has already been removed from the voucher.",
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
    "test_company_forbidden": (
        "This feature is not available in a test company. Create a real company when you are "
        "ready for real bookkeeping and external submissions."
    ),
    "test_company_limit": (
        "You have reached the maximum number of active test companies. Delete an existing "
        "test company before creating a new one."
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
    "invalid_orgnr": "Invalid organisation number.",
    "invalid_country_code": (
        "Invalid country code. Use a two-letter ISO 3166-1 alpha-2 code "
        "(for example NO, SE, DE, GB, or US)."
    ),
    "invalid_period_month": "Invalid accounting year or month.",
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
    "unsupported_document": "Unsupported or unreadable file.",
    "document_too_large": "The uploaded file exceeds the maximum allowed size.",
    # Bank & reconciliation
    "bank_statement_not_found": "Bank statement not found.",
    "bank_line_not_found": "Bank statement line not found.",
    "bank_rule_not_found": "Bank rule not found.",
    "invalid_bank_statement": "Invalid bank statement or bank account configuration.",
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
    "account_in_use": "This account is in use or reserved and cannot be changed or deleted.",
    "inactive_account": "This account is deactivated. Activate it in the chart of accounts first.",
    "invalid_account_number": "Invalid account number or account type.",
    "invalid_grouping": "Invalid SAF-T / tax return grouping code.",
    "tax_code_not_allowed": "This VAT code cannot be used for this company on the given date.",
    "invalid_vat_period": "Invalid VAT period configuration.",
    "invalid_composite_entry": "Invalid multi-line entry.",
    "segment_not_enabled": "This industry add-on is not enabled for the company.",
    "dimension_not_found": "Department or project dimension not found.",
    "duplicate_dimension": "A dimension with this code or name already exists.",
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
    "payment_not_found": "Payment voucher not found on this invoice.",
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
    "invalid_pdf_style": (
        "Unsupported invoice PDF style. Choose 'standard', 'moderne', 'klassisk', "
        "'minimalistisk', or 'kontrast'."
    ),
    "credit_exceeds_invoice": (
        "The credit note amount exceeds the remaining creditable balance on the invoice."
    ),
    "logo_not_found": "No company logo is uploaded.",
    "invalid_logo": "Invalid logo image.",
    "recurring_invoice_not_found": "Recurring invoice template not found.",
    "invalid_recurring_invoice": "Invalid recurring invoice configuration.",
    "invalid_recurring_setup": (
        "Complete recurring invoice setup before creating recurring invoices."
    ),
    "not_a_customer": "The selected party is not registered as a customer.",
    "unsupported_currency": "Unsupported currency code.",
    "invalid_exchange_rate": "Invalid exchange rate.",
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
    "approval_required_before_payment": ("This item requires purchase approval before proceeding."),
    # VAT, Tax, SAF-T, Year-end
    "filing_not_found": "VAT return filing not found.",
    "adjustment_not_found": "VAT adjustment record not found.",
    "invalid_adjustment": "Invalid VAT adjustment data.",
    "invalid_period": "Invalid VAT period.",
    "unsupported_category": "Unsupported VAT return category.",
    "melding_not_buildable": "The VAT return could not be built or parsed.",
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
    "saft_not_exportable": (
        "The SAF-T file has blocking findings and cannot be exported yet. Review the findings."
    ),
    "import_not_found": "Import job not found.",
    "imported_document_not_found": "Imported document not found.",
    "import_busy": "This import cannot be modified in its current state.",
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
    "invalid_manual_voucher": "Invalid manual voucher request.",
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
    "no_depreciation": "No depreciation found for this period.",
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
    "mail_document_in_spam": (
        "This incoming email is in Spam. Move it to Inbox before booking it."
    ),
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
    "invalid_ki_backend_url": "Invalid custom AI backend URL.",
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
    "system_user_orgnr_mismatch": (
        "The Altinn 3 system user request is for a different organisation number than this "
        "company. Create a new request."
    ),
    "system_user_rate_limited": (
        "Too many Altinn 3 system user requests in the last hour. Please wait a while and "
        "try again."
    ),
    "invalid_system_user_resource": "Invalid Altinn 3 system user resource.",
    "system_user_remote": "Could not reach Altinn 3 right now. Please try again shortly.",
    "dialog_not_found": "Altinn dialog not found.",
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
    "duplicate_share_class": "A share class with this code already exists.",
    "share_class_in_use": "This share class is in use or has been filed and cannot be deleted.",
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
    "invalid_webhook_url": "Invalid webhook URL.",
    "invalid_webhook_events": "Invalid webhook event selection.",
    "invalid_webhook_data": "Invalid webhook configuration.",
    "employee_not_found": "Employee not found.",
    "employment_not_found": "Employment record not found.",
    "payroll_run_not_found": "Payroll run not found.",
    "payslip_not_found": "Payslip not found.",
    "nav_refund_not_found": "NAV refund claim not found.",
    "lonn": "Payroll error.",
    "amelding": "A-melding error.",
    "amelding_not_found": "A-melding submission not found.",
    "duplicate_employee": "An employee with these details already exists.",
    "payroll_run_state": "This payroll run cannot be modified in its current state.",
    "payroll_run_conflict": "A payroll conflict occurred.",
    "nav_refund_state": "This NAV refund cannot be modified in its current state.",
    "amelding_not_ready": (
        "The A-melding is not ready for submission. Resolve any blocking findings first."
    ),
    "amelding_already_closed": (
        "An A-melding for this month is already accepted or marked as submitted "
        "from another program."
    ),
    "amelding_not_filed_elsewhere": (
        "Only an A-melding marked as submitted from another program can be withdrawn."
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
    "security_transaction_not_found": "Security transaction or transfer not found.",
    "security_state": "This security or transaction cannot be modified in its current state.",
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
    "open_banking_ocr_not_supported": (
        "The KID/OCR reference was rejected or the recipient account does not have an OCR "
        "agreement. Send a regular payment message instead."
    ),
    "open_banking_plan_required": (
        "Automatic PSD2 bank integration requires an active paid subscription (excluding free "
        "plans and free trials). Manual camt.053, OCR/camt.054, and pain.001 exports remain free."
    ),
    "open_banking_fee_agreement_required": (
        "You must accept the PSD2 bank payment fee terms before initiating or approving "
        "outgoing PSD2 payments."
    ),
    "open_banking_onboarding_required": (
        "Complete company approval for bank integration (status Accepted) before continuing."
    ),
    "open_banking_consent_required": (
        "An active (VALID) bank consent is required before accessing accounts or paying."
    ),
    "open_banking_conflict": (
        "This Open Banking resource cannot perform that action in its current state."
    ),
    "open_banking_rate_limited": (
        "The bank's daily limit for automatic PSD2 updates without a signed-in user has been "
        "reached. Try again from your browser or wait until the next day."
    ),
    "invalid_push_device": "Invalid push notification device registration or preference.",
    "push_company_not_found": "Company not found for push notification preferences.",
    "push_device_rate_limited": (
        "Too many push device registration requests. Please wait a moment and try again."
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
    "archive_document_not_found": "Document not found in the document archive.",
    "invalid_archive_document": "The document's title or filing is not valid.",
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
    "stocktake_reconciliation_confirmation_required": (
        "Posting this stocktake will adjust general ledger account 1460 beyond the counted "
        "items. Confirm explicitly before reconciling account 1460 to the stock module."
    ),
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
    "invalid_ocr_file": "Could not process the OCR or camt.054 payment file.",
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
    "invalid_saft_file": "Could not read the uploaded accounting import file.",
    "saft_wrong_company": "This SAF-T file belongs to a different company.",
    "saft_wrong_year": (
        "The accounting export file covers an unsupported or mismatched financial year."
    ),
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
    "invalid_account_mapping": "The account mapping is invalid.",
    # KI & Analyse plugin error codes
    "chart_request": "Invalid chart request parameters.",
    "ki_revisor_not_available": "AI accounting review is not available right now.",
    "ki_chat_document_not_found": "AI chat document not found.",
    "ki_plan_required": "This feature requires an active AI plan.",
    "ki_subscription_required": "An active AI subscription is required for this action.",
    "ki_quota_exhausted": (
        "Your company's AI quota is exhausted. Upgrade your plan or wait for the quota to reset."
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
    "ki_mailbox_connection": "Could not connect to or read from the mailbox.",
    "ki_mailbox_o_auth": (
        "Microsoft 365 OAuth sign-in failed or expired. Please try connecting again."
    ),
    "chat_action_not_found": "AI chat action proposal not found in this conversation.",
    "invalid_chat_action": "The proposed AI chat action is not valid.",
    "chat_action_already_executed": "This AI chat action proposal has already been executed.",
    "ki": "Could not complete the AI request.",
    "ki_mail": "Could not complete the AI mailbox request.",
    "customs_altinn_remote": (
        "Could not fetch customs declarations from Altinn and Norwegian Customs right now."
    ),
    "nav_forespoersel_not_found": "NAV income report request not found.",
    "nav_sykmelding_not_found": "NAV medical certificate not found.",
    "nav_inntektsmelding_state": (
        "This income report or NAV request cannot perform that action in its current state."
    ),
    "nav_inntektsmelding_not_available": (
        "NAV integration or required Altinn system user access is not configured."
    ),
    "nav_inntektsmelding_remote": "Could not complete the request to NAV right now.",
    "koblinger": "Could not complete the third-party connector request.",
    "connection_not_found": "Connection not found for this company.",
    "connector_event_not_found": "Synced settlement not found for this company.",
    "unknown_connector_provider": "Unknown third-party connector provider.",
    "invalid_connector_config": "Invalid connector configuration, URL, or accounting mapping.",
    "connector_auth": "The external provider rejected the credentials or signature.",
    "connector_sync": "Could not sync data from the external provider right now.",
    "connector_event_already_booked": "This synced settlement has already been booked.",
    "connector_event_needs_review": (
        "This synced settlement requires VAT or balance confirmation before booking."
    ),
    "connector_o_auth_not_configured": (
        "OAuth sign-in is not configured for this provider in this deployment."
    ),
    "connector_encryption_unavailable": (
        "Encryption key for storing third-party connector credentials is not configured."
    ),
    "connector_limit_reached": "This company has reached the maximum number of connectors.",
    "duplicate_supplier_invoice": (
        "A supplier invoice or credit note with this number from this supplier is already "
        "registered."
    ),
    "duplicate_settlement": (
        "This payment settlement has already been booked for this provider and reference."
    ),
    "approval_target_changed": (
        "The underlying record changed after this request was held for approval. "
        "Reject it and submit a new request."
    ),
    "document_email_rate_limited": (
        "Too many document emails have been sent recently. Wait a moment and try again."
    ),
    "duplicate_bank_rule": "A bank rule with the same matching criteria already exists.",
    "cash_flow_type_not_allowed": "This payment type is not allowed for this company form.",
    "product_has_stock_movements": (
        "This product has stock movements and cannot be deleted. Deactivate it instead."
    ),
    **WAVES_BY_CODE_EN,
    **ANALYSE_BY_CODE_EN,
    **TOLL_BY_CODE_EN,
    "internal_error": "Something went wrong on our end.",
}


# Case- and trailing-period-insensitive secondary lookup so minor capitalization
# or punctuation differences between raised domain strings and _EXACT_EN keys
# never silently fall through to a generic _BY_CODE_EN fallback.
_EXACT_EN_FOLDED: dict[str, str] = {
    k.strip().rstrip(".").casefold(): v for k, v in _EXACT_EN.items()
}


def _lookup_exact(stripped: str) -> str | None:
    hit = _EXACT_EN.get(stripped)
    if hit is not None:
        return hit
    return _EXACT_EN_FOLDED.get(stripped.rstrip(".").casefold())


_NOTHING_POSTED_PREFIX = "Ingenting ble ført:"
_NOTHING_ARCHIVED_PREFIX = "Ingenting ble lagt i bilagsarkivet:"
_DOCS_STOPPED_POSTED_PREFIX = (
    "Regnskapet er ført, men ikke alle dokumentene i eksporten ble tatt vare på."
)
_DOCS_STOPPED_ONLY_PREFIX = "Ikke alle dokumentene i eksporten ble tatt vare på."
_DOCS_STOPPED_SUFFIX = "Det som er tatt vare på, blir ikke lagt inn to ganger"


def _split_filename_wrapper(text: str) -> tuple[str, str] | None:
    """Parse ``«filename»: <inner>`` in linear time (avoids backtracking ReDoS on spaces)."""
    if not text.startswith("«") or "\n" in text:
        return None
    close = text.find("»", 1)
    if close <= 1 or not text.startswith("»:", close):
        return None
    rest = text[close + 2 :]
    if not rest or not rest[0].isspace():
        return None
    inner = rest.strip()
    return (text[1:close], inner) if inner else None


def _split_account_wrapper(text: str) -> tuple[str, str] | None:
    """Parse ``konto <id>: <inner>`` / ``Konto <id>: <inner>`` in linear time."""
    if "\n" in text or not text.startswith(("konto ", "Konto ")):
        return None
    colon = text.find(":", 6)
    if colon <= 6:
        return None
    account_id = text[6:colon]
    if not account_id or any(ch.isspace() for ch in account_id):
        return None
    rest = text[colon + 1 :]
    if not rest or not rest[0].isspace():
        return None
    inner = rest.strip()
    return (account_id, inner) if inner else None


def _unwrap_affix(text: str, prefix: str, suffix: str = "") -> str | None:
    """Extract inner text between literal ``prefix`` and optional ``suffix`` in linear time."""
    if "\n" in text or not text.startswith(prefix):
        return None
    rest = text[len(prefix) :]
    if not rest or not rest[0].isspace():
        return None
    if suffix:
        body = rest[:-1] if rest.endswith(".") else rest
        if not body.endswith(suffix):
            return None
        before_suffix = body[: -len(suffix)]
        if not before_suffix or not before_suffix[-1].isspace():
            return None
        inner = before_suffix.strip()
    else:
        inner = rest.strip()
    return inner or None


_MVA_PERIOD_LABEL_EN: tuple[tuple[str, str], ...] = (
    ('"månedlig"', '"monthly"'),
    ('"annenhver måned (vanlig)"', '"bimonthly (standard)"'),
    ('"kvartalsvis (omvendt avgiftsplikt)"', '"quarterly (reverse charge)"'),
    ('"årlig"', '"annual"'),
    ('"tomånedlig"', '"bimonthly"'),
)
_ADDRESS_FIELD_EN: tuple[tuple[str, str], ...] = (
    ("gateadresse", "street address"),
    ("postnummer", "postal code"),
    ("poststed", "city"),
)
_ACCOUNT_TYPE_PHRASE_EN: tuple[tuple[str, str], ...] = (
    ("a eiendel account", "an asset account"),
    ("a gjeld account", "a liability account"),
    ("a egenkapital account", "an equity account"),
    ("a inntekt account", "an income account"),
    ("a kostnad account", "an expense account"),
)
_MONTH_NAME_EN: tuple[tuple[str, str], ...] = (
    (" januar ", " January "),
    (" februar ", " February "),
    (" mars ", " March "),
    (" april ", " April "),
    (" mai ", " May "),
    (" juni ", " June "),
    (" juli ", " July "),
    (" august ", " August "),
    (" september ", " September "),
    (" oktober ", " October "),
    (" november ", " November "),
    (" desember ", " December "),
)

# Cap colon-tail probes so adversarial strings containing dozens of ``": "``
# delimiters cannot multiply full ``_PATTERNS_EN`` scans per call.
_MAX_COLON_TAIL_PROBES = 4


def _translate_embedded_nb_terms(text: str) -> str:
    """Translate closed-set Norwegian enum/field labels inside matched English templates."""
    if text.startswith(
        (
            "Cross-border payment to ",
            "International payment requires the company's full address ",
        )
    ):
        for nb_field, en_field in _ADDRESS_FIELD_EN:
            text = text.replace(nb_field, en_field)
    elif (
        text.startswith("Account ")
        and " account, while the selected entry type must post to " in text
    ):
        for nb_phrase, en_phrase in _ACCOUNT_TYPE_PHRASE_EN:
            text = text.replace(nb_phrase, en_phrase)
    elif text.startswith("Cannot change VAT reporting frequency to ") or (
        text.startswith("Year ") and " already has filed VAT returns using " in text
    ):
        for nb_label, en_label in _MVA_PERIOD_LABEL_EN:
            text = text.replace(nb_label, en_label)
    elif text.startswith(
        (
            "Rent for ",
            "None of the selected leases are active in ",
            "None of the selected leases have started in ",
        )
    ):
        for nb_month, en_month in _MONTH_NAME_EN:
            if nb_month in text:
                text = text.replace(nb_month, en_month)
                break
    return text


def _translate_colon_tail(text: str, *, _depth: int) -> str:
    """Recursively translate a captured Norwegian error tail after ``": "``."""
    if _depth >= 3 or ": " not in text:
        return text
    start = 0
    probes = 0
    while probes < _MAX_COLON_TAIL_PROBES:
        idx = text.find(": ", start)
        if idx < 0:
            return text
        probes += 1
        tail = text[idx + 2 :]
        if tail:
            # Strip trailing sentence period added by an outer template when probing,
            # preserving a single terminal period if either outer or inner ended with one.
            outer_dot = tail.endswith(".")
            candidate = tail[:-1].strip() if outer_dot else tail.strip()
            translated = _translate_known_en(tail.strip(), _depth=_depth + 1)
            if translated is None and outer_dot and candidate:
                translated = _translate_known_en(candidate, _depth=_depth + 1)
            if translated is not None and translated != tail.strip():
                if outer_dot and not translated.endswith((".", "!", "?")):
                    translated += "."
                return f"{text[: idx + 2]}{translated}"
        start = idx + 2
    return text


def _translate_known_en(stripped: str, *, _depth: int = 0) -> str | None:
    """Translate ``stripped`` via exact lookup, regex patterns, or recursive job wrappers."""
    exact = _lookup_exact(stripped)
    if exact is not None:
        return exact
    for pattern, replacement in _PATTERNS_EN:
        if (match := pattern.fullmatch(stripped)) is not None:
            rendered = _translate_embedded_nb_terms(match.expand(replacement))
            return _translate_colon_tail(rendered, _depth=_depth)
    if _depth >= 3:
        return None
    if wrapped := _split_filename_wrapper(stripped):
        filename, inner = wrapped
        translated = _translate_known_en(inner, _depth=_depth + 1)
        if translated is not None:
            return f"'{filename}': {translated}"
        if not looks_like_untranslated_norwegian(inner):
            return f"'{filename}': {inner}"
        return None
    if acct_wrapped := _split_account_wrapper(stripped):
        account_id, inner = acct_wrapped
        translated = _translate_known_en(inner, _depth=_depth + 1)
        if translated is not None:
            return f"Account {account_id}: {translated}"
        if not looks_like_untranslated_norwegian(inner):
            return f"Account {account_id}: {inner}"
        return None
    for prefix, suffix, en_prefix, en_suffix in (
        (_NOTHING_POSTED_PREFIX, "", "Nothing was posted: ", ""),
        (_NOTHING_ARCHIVED_PREFIX, "", "Nothing was added to the voucher archive: ", ""),
        (
            _DOCS_STOPPED_POSTED_PREFIX,
            _DOCS_STOPPED_SUFFIX,
            "The books are posted, but not all documents in the export were saved. ",
            " Documents already saved will not be added twice.",
        ),
        (
            _DOCS_STOPPED_ONLY_PREFIX,
            _DOCS_STOPPED_SUFFIX,
            "Not all documents in the export were saved. ",
            " Documents already saved will not be added twice.",
        ),
    ):
        if unwrapped := _unwrap_affix(stripped, prefix, suffix):
            translated = _translate_known_en(unwrapped, _depth=_depth + 1)
            if translated is not None:
                return f"{en_prefix}{translated}{en_suffix}"
            if not looks_like_untranslated_norwegian(unwrapped):
                return f"{en_prefix}{unwrapped}{en_suffix}"
            return None
    return None


def translate_error_detail(code: str, detail: str, *, language: Language) -> str:
    """Return an English error ``detail`` when ``language == 'en'``, else ``detail`` unchanged."""
    if language != "en":
        return detail
    stripped = detail.strip()
    translated = _translate_known_en(stripped)
    if translated is not None:
        return translated
    mapped = _BY_CODE_EN.get(code)
    if mapped is not None:
        return mapped
    source = "error_detail" if code else "localize_text"
    report_untranslated_text(stripped, source=source, code=code or None)
    return detail


def localize_text(text: str, *, language: Language | None = None) -> str:
    """Translate a Norwegian status, warning, or finding string when English is active.

    Always passes ``code=""`` so unmatched or already-English text is returned
    verbatim rather than clobbered by a generic ``_BY_CODE_EN`` fallback.
    """
    lang = current_language() if language is None else language
    return translate_error_detail("", text, language=lang)


def localize_list(items: Iterable[str], *, language: Language | None = None) -> list[str]:
    """Translate every string in ``items`` via :func:`localize_text`."""
    lang = current_language() if language is None else language
    if lang != "en":
        return list(items)
    return [localize_text(item, language=lang) for item in items]


def translate_http_detail(detail: object, *, language: Language) -> object:
    """Translate string ``HTTPException.detail`` values when ``language == 'en'``."""
    if language != "en" or not isinstance(detail, str):
        return detail
    stripped = detail.strip()
    translated = _translate_known_en(stripped)
    if translated is not None:
        return translated
    report_untranslated_text(stripped, source="http_detail")
    return detail
