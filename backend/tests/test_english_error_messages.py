"""English translation parity tests for Wave 1 domain errors, warnings, and error codes."""

from __future__ import annotations

from myntos.core.error_messages_en import _BY_CODE_EN, _translate_known_en
from myntos.core.i18n_audit import looks_like_untranslated_norwegian


def test_wave1_error_and_warning_translations_have_zero_norwegian_leaks() -> None:
    """Every Wave 1 domain error/warning and new error code translates cleanly to English."""
    for code in (
        "duplicate_supplier_invoice",
        "duplicate_settlement",
        "approval_target_changed",
        "document_email_rate_limited",
    ):
        assert code in _BY_CODE_EN, f"Missing _BY_CODE_EN entry for {code}"

    samples = (
        (
            "det finnes allerede en bokført lønnskjøring for 2026-03. Bekreft at du vil "
            "opprette en ekstra kjøring eller korreksjon for samme måned."
        ),
        (
            "det finnes allerede et utkast til lønnskjøring for 2026-03. Endre eller slett "
            "det eksisterende utkastet, eller bekreft at du vil opprette en ekstra kjøring."
        ),
        (
            "det finnes allerede en bokført ordinær lønnskjøring for 2026-03 for Ola Nordmann. "
            "Bekreft at du vil bokføre fastlønn på nytt i samme måned."
        ),
        (
            "feriepenger for Ola Nordmann er allerede utbetalt i 2026 (48000.00 kr) og kan ikke "
            "utbetales på nytt."
        ),
        (
            "feriepenger for Ola Nordmann overstiger gjenstående utestående feriepenger "
            "(12000.00 kr etter 36000.00 kr allerede utbetalt i 2026). Oppdater utkastet "
            "før bokføring."
        ),
        (
            "Det finnes allerede en bokført lønnskjøring for 2026-03. Kontroller at ordinær "
            "lønn ikke kjøres dobbelt før du oppretter en ekstra kjøring eller korreksjon."
        ),
        (
            "Det finnes allerede et utkast til lønnskjøring for 2026-03. Oppdater eksisterende "
            "utkast i stedet for å opprette et nytt."
        ),
        (
            "Ola Nordmann sluttet 2026-02-28 og er ikke med i junikjøringen fordi det ikke er "
            "registrert utestående feriepenger fra 2025 i Myntos. Kontroller om vedkommende har "
            "feriepenger til gode som ikke ble utbetalt ved sluttoppgjør."
        ),
        (
            "Ola Nordmann har avsluttet arbeidsforholdet, men er tatt med i feriepengeoppgjøret "
            "med utestående feriepenger fra 2025 (48000.00 kr)."
        ),
        (
            "Ola Nordmann mangler skattekort for 2026: fjorårets skattekort (2025) brukes "
            "midlertidig i januar. Hent eller oppdater skattekort for 2026 før februar."
        ),
        (
            "Ola Nordmann har kun frikort fra 2025 og mangler skattekort for 2026: fjorårets "
            "frikort kan ikke gjenbrukes, så det trekkes 50 % skatt (skattebetalingsloven § 5-5). "
            "Hent eller oppdater skattekort for 2026."
        ),
        (
            "Ola Nordmann har kildeskattkort fra 2025 og mangler skattekort for 2026: det "
            "trekkes 50 % skatt (skattebetalingsloven § 5-5). Hent eller oppdater skattekort "
            "for 2026."
        ),
        (
            "Ola Nordmann har skattekort for 2025, ikke 2026: det trekkes 50 % skatt "
            "(skattebetalingsloven § 5-5). Hent eller oppdater skattekort for 2026."
        ),
        (
            "Ola Nordmann var kun ansatt deler av måneden (2026-03-05 til 2026-03-20, 16 av 31 "
            "kalenderdager): fastlønnen er beregnet forholdsmessig til 25806.45 kr "
            "(av 50000.00 kr). Overstyr grunnlønnen dersom bedriften beregner delmåned etter "
            "arbeidsdager."
        ),
        (
            "Ola Nordmann startet midt i måneden (2026-03-16, 16 av 31 kalenderdager): "
            "fastlønnen er beregnet forholdsmessig til 25806.45 kr (av 50000.00 kr). "
            "Overstyr grunnlønnen dersom bedriften beregner delmåned etter arbeidsdager."
        ),
        (
            "Ola Nordmann sluttet midt i måneden (2026-03-15, 15 av 31 kalenderdager): "
            "fastlønnen er beregnet forholdsmessig til 24193.55 kr (av 50000.00 kr). "
            "Overstyr grunnlønnen dersom bedriften beregner delmåned etter arbeidsdager."
        ),
        (
            "kan ikke endre terminlengde til «årlig» for 2026 fordi det allerede finnes sendte "
            "eller registrerte mva-meldinger med «annenhver måned (vanlig)» i dette året. "
            "Endring av terminlengde gjelder først fra 1. januar i neste kalenderår uten sendte "
            "terminer"
        ),
        (
            "denne meldingen har allerede en Altinn-instans; kontroller status i Altinn og "
            "kontroller meldingen på nytt hvis den ikke ble sendt"
        ),
        (
            "året 2026 har allerede sendte mva-meldinger med «annenhver måned (vanlig)», så en "
            "melding med annen terminlengde kan ikke sendes for samme år"
        ),
        (
            "Inntektsåret 2026 er ikke avsluttet ennå. Aksjonærregisteroppgaven kan sendes fra "
            "1. januar 2027 (eller tidligere dersom selskapet er avviklet i inntektsåret)."
        ),
        (
            "Det pågår allerede en innsending av aksjonærregisteroppgaven for denne aksjeklassen "
            "og året, eller en tidligere innsending stoppet underveis. Kontroller status i Altinn "
            "før du sender på nytt."
        ),
        (
            "Aksjonærregisteroppgaven for aksjeklasse A og inntektsåret 2026 er allerede sendt "
            "inn med de samme opplysningene. Gjør først endringer i aksjeeierboken hvis du skal "
            "sende en endringsmelding."
        ),
        (
            "leverandørfaktura F-101 fra Lev AS er allerede registrert (bilag KJOP-1). "
            "Kontroller at den ikke føres dobbelt, eller bekreft duplikat for å registrere likevel"
        ),
        (
            "leverandørkreditnota K-101 fra Lev AS er allerede registrert. Kontroller at den "
            "ikke føres dobbelt, eller bekreft duplikat for å registrere likevel"
        ),
        (
            "faktura 1001 er tapsført (bilag BILAG-5) og kan ikke krediteres. Reverser "
            "tapsføringsbilaget først før du utsteder kreditnota, ellers blir kundefordring og "
            "mva tilbakeført to ganger (merverdiavgiftsloven § 4-7)"
        ),
        (
            "faktura 1001 er ikke betalt av kunden, så kreditnota K-1 har intet innbetalt beløp "
            "å utbetale som refusjon"
        ),
        (
            "kunden har ikke betalt mer enn det som gjenstår på faktura 1001, så kreditnota K-1 "
            "utligner kundefordringen og har intet beløp til utbetaling"
        ),
        ("hele det innbetalte beløpet som kan refunderes på kreditnota K-1, er allerede utbetalt"),
        (
            "kategorien «Kontorrekvisita» kan ikke brukes som kreditnota ved "
            "kontantstrømbokføring. Velg en refusjonskategori (for eksempel "
            "refusjon_annen_kostnad) eller bokfør som leverandørkreditnota på konto 2400"
        ),
        (
            "Oppgjøret SET-1 fra Vipps er allerede bokført (bilag BILAG-4). Reverser det "
            "eksisterende bilaget først dersom du vil bokføre oppgjøret på nytt."
        ),
        "Leverandørfaktura F-10 er oppgitt flere ganger i samme betalingsforespørsel.",
        (
            "Leverandørfaktura F-10 har allerede en aktiv eller fullført bankbetaling "
            "(status: pending_signing). Avbryt eller bokfør den eksisterende betalingen før "
            "du oppretter en ny."
        ),
        (
            "Lønnsutbetalingen er delvis avvist av banken og kan ikke bokføres samlet. "
            "Bokfør de faktisk gjennomførte utbetalingene via Bankavstemming."
        ),
        "Betalingen er allerede bokført fra banklinjen (bilag KONTANT-2).",
        (
            "Mva-betalingen på 12500.00 kr er allerede bokført (bilag KONTANT-3, 2026-04-10). "
            "Kontroller Bankavstemming eller bilaget før du bokfører på nytt."
        ),
        (
            "Forskuddstrekk på 15000.00 kr er allerede bokført (bilag KONTANT-4, 2026-05-15). "
            "Kontroller Bankavstemming eller bilaget før du bokfører på nytt."
        ),
        (
            "Lønnsutbetaling på 35000.00 kr er allerede bokført (bilag KONTANT-5, 2026-03-25). "
            "Kontroller Bankavstemming eller bilaget før du bokfører på nytt."
        ),
        (
            "Forskuddstrekk for denne lønnskjøringen er allerede bokført (blant annet bilag "
            "KONTANT-4, 2026-05-15). Kontroller Bankavstemming før du bokfører på nytt."
        ),
        (
            "Lønnsutbetaling for denne lønnskjøringen er allerede bokført (blant annet bilag "
            "KONTANT-5, 2026-03-25). Kontroller Bankavstemming før du bokfører på nytt."
        ),
        (
            "Utenlandsbetaling til Acme GmbH krever mottakerens fullstendige adresse "
            "(gateadresse, postnummer, poststed). Legg inn leverandørens eller mottakerens "
            "adresse før du sender betalingen."
        ),
        "Omregnet NOK-beløp på linje 3 ble 0,00 kr.",
        (
            "Kortutskriften inneholder beløp i EUR uten NOK-beløp (linje 3), og valutakurs "
            "fra Norges Bank var ikke tilgjengelig for 2026-03-10. Last opp en utskrift med "
            "NOK-beløp eller oppgi valutakurs for å importere."
        ),
        (
            "Korttransaksjonen er i EUR uten omregnet NOK-beløp og kan ikke bokføres 1:1 som "
            "norske kroner. Oppgi belastet NOK-beløp (nok_amount) eller valutakurs "
            "(exchange_rate) før bokføring."
        ),
        "oppgi enten nok_amount eller exchange_rate, ikke begge samtidig",
        "omregnet NOK-beløp må være større enn null",
        "Linje 3: 100.00 EUR omregnet til 1150.00 NOK med oppgitt valutakurs 11.5.",
        (
            "Linje 3: 100.00 EUR omregnet til 1150.00 NOK med Norges Banks midkurs 11.5000 "
            "(2026-03-10). Kontroller mot faktisk belastet NOK-beløp på kortfakturaen."
        ),
        "Refusjonen mangler linjefordeling for mva. Kontroller mva-koden før bokføring.",
        "ugyldig JSON i Shopify webhook",
        "ugyldig refusjonsdata i Shopify webhook",
        (
            "kravet har trekkpliktig del på 450,00 kr og kan ikke utbetales direkte her uten "
            "forskuddstrekk, arbeidsgiveravgift og A-melding. Koble kravet til en lønnskjøring "
            "under Lønn for å utbetale det"
        ),
        (
            "grunnlaget for forespørselen er endret etter at den ble sendt til godkjenning. "
            "Avvis denne forespørselen og be agenten sende en ny forespørsel."
        ),
        (
            "invitasjonen er ikke lenger gyldig fordi avsenderen ikke lenger har tilgang til "
            "å invitere"
        ),
        (
            "bekreft e-postadressen din først (lenken i e-posten fra Myntos) før du sender "
            "dokumenter på e-post"
        ),
        "du har sendt for mange dokument-e-poster på kort tid. Vent litt og prøv igjen.",
        (
            "selskapet har sendt for mange dokument-e-poster den siste timen. "
            "Vent litt og prøv igjen."
        ),
        "for mange innloggingsforsøk fra denne tilkoblingen. Vent litt og prøv igjen.",
    )
    for sample in samples:
        translated = _translate_known_en(sample)
        assert translated is not None, f"Untranslated Wave 1 message: {sample}"
        assert not looks_like_untranslated_norwegian(translated), (
            f"Norwegian leak in English translation: {translated!r}"
        )


def test_waves_1_2_shared_error_and_warning_translations() -> None:
    """Every Wave 1-2 GAP error, warning, and new error code translates cleanly to English."""
    for code in (
        "invalid_unsubscribe_token",
        "supplier_credit_note_application_not_found",
        "invalid_credit_note_offset",
        "credit_note_offset_supplier_mismatch",
        "credit_note_offset_exceeds_remaining",
        "credit_note_offset_already_reversed",
        "credit_note_has_offset_applications",
    ):
        assert code in _BY_CODE_EN, f"Missing _BY_CODE_EN entry for {code}"

    samples = (
        # GAP-P1: Bank statement PDF
        "filen er større enn 25 MB",
        "filen er ikke en gyldig PDF-fil (mangler %PDF-signatur). Last opp en PDF-kontoutskrift",
        "kontoutskriften er i JPY, som ikke er en støttet kontoutskriftsvaluta",
        "PDF-filen har flere enn 10000 transaksjoner. Importer en kortere periode",
        (
            "Fant ikke årstall i PDF-kontoutskriften og brukte 2026. "
            "Kontroller datoene før du importerer."
        ),
        (
            "PDF-kontoutskriften mangler tydelig inngående eller utgående saldo. Bevegelsene "
            "importeres som vanlig, men saldoen lagres ikke som bekreftet sluttbeholdning."
        ),
        (
            "Saldoen i PDF-kontoutskriften stemmer ikke med summen av transaksjonene. "
            "Kontroller linjene nøye før import; saldoen lagres ikke som bekreftet sluttbeholdning."
        ),
        (
            "Transaksjonene ble tolket med KI-hjelp fordi PDF-formatet ikke kunne leses "
            "fullstendig deterministisk. Kontroller datoer, beløp og fortegn nøye før du "
            "importerer."
        ),
        (
            "Saldoen i PDF-kontoutskriften kunne ikke bekreftes eksakt mot de KI-tolkede "
            "linjene og lagres derfor ikke som bekreftet sluttbeholdning."
        ),
        (
            "PDF-filen er passordbeskyttet og kan ikke leses. Fjern passordbeskyttelsen eller "
            "last ned camt.053 eller CSV fra nettbanken"
        ),
        (
            "kunne ikke lese PDF-filen. Kontroller at filen ikke er skadet, eller last ned "
            "camt.053 eller CSV fra nettbanken"
        ),
        (
            "PDF-filen inneholder ingen lesbar tekst (ser ut som et skannet bilde). Last ned en "
            "digital kontoutskrift som PDF, CSV eller camt.053 fra nettbanken"
        ),
        (
            "fant ingen bokførte transaksjoner i PDF-filen, heller ikke med KI-tolkning. "
            "Last ned camt.053 eller CSV fra nettbanken i stedet"
        ),
        (
            "fant ingen bokførte transaksjoner i PDF-filen. Kontroller at filen er en digital "
            "kontoutskrift, eller last ned camt.053 eller CSV fra nettbanken"
        ),
        "ugyldig JSON i transaksjonslisten (transactions_json)",
        "transaksjonslisten (transactions_json) må være en ikke-tom JSON-liste",
        "ugyldige felt i transaksjonslisten (transactions_json)",
        "velg hvilken registrert bankkonto PDF-filen gjelder før du importerer",
        (
            "Selskapet har ingen registrert bankkonto ennå. Legg til kontoen under Selskapet "
            "før du importerer PDF-filen."
        ),
        (
            "PDF-filen nevner konto 1234.56.78901, som ikke er registrert på dette selskapet. "
            "Sjekk at riktig bankkonto er valgt før du importerer."
        ),
        "Denne nøyaktige PDF-filen er importert fra før. Ingenting nytt vil bli lagret.",
        "PDF-importen blander flere valutaer (EUR, NOK)",
        # GAP-P2: Account profile & email change
        "skriv inn navnet ditt",
        "skriv inn en gyldig e-postadresse",
        "navnet må ha minst 2 tegn",
        "navnet kan være høyst 120 tegn",
        "navnet kan ikke inneholde linjeskift eller kontrolltegn",
        "den nye e-postadressen må være forskjellig fra den nåværende",
        "skriv inn passordet ditt, eller logg inn på nytt, for å endre e-postadressen",
        (
            "logg ut og inn igjen for å endre e-postadressen. "
            "Det må gjøres innen 10 minutter etter innloggingen"
        ),
        # GAP-P3: Deadline emails
        "Ugyldig eller utløpt avmeldingslenke.",
        # GAP-P4: Opening PDF
        "PDF-filen er tom.",
        "PDF-filen er for stor til å være en saldobalanse (maks 15 MB).",
        "Filen er ikke en gyldig PDF-fil.",
        "Klarte ikke å lese PDF-filen. Kontroller at den ikke er skadet.",
        (
            "PDF-filen inneholder ingen lesbar tekst (ser ut som et skannet bilde). "
            "Eksporter saldobalansen som digital PDF, CSV eller Excel (.xlsx)."
        ),
        "PDF-filen har 45 sider; bare de første 40 sidene ble lest.",
        (
            "12 resultatkontoer (klasse 3-8) ble hoppet over fordi inngående balanse bare "
            "omfatter balansekontoer (1000-2999). Kontroller at PDF-en er saldobalansen "
            "etter årsoppgjøret."
        ),
        (
            "PDF-filen inneholder bare resultatkontoer (klasse 3-8) og ingen balansekontoer "
            "(1000-2999). Last opp saldobalansen etter årsoppgjøret eller balansen fra "
            "årsregnskapet."
        ),
        (
            "Balansekontoene fra PDF-filen går ikke i null (debet 1000.00, kredit 900.00, "
            "differanse 100.00). Kontroller linjene før føring."
        ),
        (
            "Linjene ble tolket med KI-støtte fordi tabelloppsettet i PDF-en ikke lot seg "
            "lese helt ut deterministisk. Kontroller alle beløp nøye før føring."
        ),
        (
            "Fant ingen kontoer med saldo i PDF-filen. Kontroller at filen er en saldobalanse "
            "eller et årsregnskap med firesifrede kontonumre."
        ),
        # GAP-P5: Invoice prefix
        (
            "prefiks må bestå av 1 til 8 bokstaver eller tall (A-Z, 0-9), starte med en "
            "bokstav, og kan valgfritt avsluttes med bindestrek (f.eks. «INV-» eller «FAK-»)"
        ),
        "prefikset «TEST-» er forbeholdt testforetak og kan ikke brukes på vanlige fakturaer",
        (
            "kan ikke endre prefiks etter at det allerede er utstedt fakturaer eller "
            "kreditnotaer (bokføringsforskriften § 5-1-3 krever en sammenhengende nummerserie)"
        ),
        # GAP-P10: Direct bank connections
        "Blokkerte ugyldig Folio-adresse",
        "Folio returnerte et ugyldig beløp for transactionAmount.amount",
        "Kontonummer i Folio må bestå av 11 sifre (norsk kontonummer)",
        "Hovedbokskonto for bank må bestå av fire sifre (for eksempel 1920)",
        "Folio avviste API-nøkkelen. Kontroller nøkkelen på app.folio.no/til/api-tilgang.",
        "Folio svarte med HTTP 500 ved henting av kontoer",
        "Folio returnerte ugyldig kontoliste",
        "Folio avviste tilgang til kontotransaksjoner. Kontroller API-nøkkelen.",
        "Folio fant ikke konto 3606.00.00000 (HTTP 404)",
        "Folio svarte med HTTP 500 ved henting av transaksjoner",
        "Folio returnerte ugyldig transaksjonssvar",
        "Folio avviste tilgang til kontosaldo. Kontroller API-nøkkelen.",
        "Folio svarte med HTTP 500 ved henting av kontosaldo",
        "Folio returnerte ugyldig saldosvar",
        "Fant ikke kontonummer 3606.00.00000 i Folio (fant: 3606.00.11111)",
        "Fant ingen kontoer i Folio for denne tilkoblingen",
        "Fant ikke valutakurs fra Norges Bank for EUR per 2026-03-10.",
        (
            "Folio-konto 3606.00.00000 ble hoppet over fordi flere bankkontoer i Myntos deler "
            "hovedbokskonto 1920. Registrer kontonummeret under Selskapet for entydig "
            "kobling."
        ),
        (
            "Folio-konto 3606.00.00000 ble hoppet over fordi den ikke er registrert på "
            "selskapet og ingen entydig bankkonto på hovedbokskonto 1920 ble funnet."
        ),
        (
            "Folio-konto 3606.00.00000 ble hoppet over fordi den ikke er registrert på "
            "selskapet. Legg til kontonummeret under Selskapet eller velg et kontonummer i "
            "tilkoblingen."
        ),
        (
            "Selskapet har ingen registrert bankkonto ennå. Legg til kontonummeret fra Folio "
            "under Selskapet før du synkroniserer."
        ),
        "En annen synkronisering av samme konto ble lagret samtidig. Prøv igjen.",
        # GAP-P11: Broker CSV
        (
            "filen er en Excel- eller ZIP-fil, ikke en CSV-fil. "
            "Eksporter transaksjonshistorikk som CSV fra megleren"
        ),
        "filen er en PDF, ikke en CSV-fil. Eksporter transaksjonshistorikk som CSV",
        "CSV-filen er tom",
        "kunne ikke lese tegnsettet i CSV-filen",
        (
            "fant ingen gjenkjennelig kolonneoverskrift i CSV-filen "
            "(trenger minst dato og transaksjonstype)"
        ),
        (
            "Valutaen er USD, men filen mangler både «Beløp NOK» og «Vekslingskurs». "
            "Oppgi beløpet i NOK før bokføring."
        ),
        (
            "Bankoverføring (innskudd/uttak) hoppes over for å unngå dobbeltføring. "
            "Bokfør overføringer mellom bank (1920) og meglerkonto (1960) som egen "
            "kontooverføring (1920 <-> 1960) eller via bankavstemming."
        ),
        "Makulert transaksjon i meglerfilen (hoppes over).",
        "Utenlandsk kildeskatt uten tilhørende utbytte på samme dato. Før manuelt.",
        "Frittstående kurtasjelinje uten entydig handel på samme dato.",
        "Rente/gebyr på meglerkonto hoppes over. Før mot meglerkonto (1960) via kontantstrøm.",
        (
            "Innskudd og uttak i filen ble hoppet over automatisk. Bokfør overføringer mellom "
            "bank (1920) og meglerkonto (1960) som egen kontooverføring for å unngå dobbeltføring."
        ),
        "Transaksjonstypen «SPLITT» støttes ikke i automatisk verdipapirimport og hoppes over.",
        "Mangler gyldig handels- eller bokføringsdato.",
        "Mangler både verdipapirnavn og ISIN.",
        "Mangler gyldig antall andeler for kjøp/salg.",
        "Mangler gyldig kjøpesum i NOK.",
        "Mangler gyldig brutto utbytte i NOK.",
        "Kildeskatt er større enn eller lik brutto utbytte.",
        "CSV-filen har mer enn 10000 rader. Del eksporten opp i mindre perioder",
        (
            "Verdipapiret finnes ikke i registeret ennå. "
            "Kontroller type, konto og fritaksmetoden før opprettelse."
        ),
        (
            "Nytt verdipapir: kontroller verdipapirtype, balansekonto (1350/1810) "
            "og fritaksmetoden (skatteloven § 2-38) før bokføring."
        ),
        (
            "3 verdipapir finnes ikke i registeret fra før. Kontroller foreslått type, "
            "konto og fritaksmetoden før du importerer."
        ),
        "ingen transaksjoner valgt for import",
        (
            "rad 2: verdipapiret «Equinor ASA» finnes ikke i registeret. Velg et eksisterende "
            "verdipapir eller sett create_missing_securities til true"
        ),
        "rad 2: verdipapiret mangler navn og kan ikke opprettes",
        "rad 2: ukjent hendelsestype «splitt» (bruk kjop, salg eller utbytte)",
        "rad 2: antall andeler må være større enn null for kjøp og salg",
        "rad 2: bruttobeløp må være større enn null",
        "rad 2: kildeskatt må være lavere enn brutto utbytte",
        # GAP-P13: Supplier credit-note offset
        "begrunnelse for reversering må være minst 5 tegn",
        "begrunnelse kan være høyst 4000 tegn",
        "finner ikke kreditnotaavregningen",
        "finner ikke leverandørkreditnotaen",
        "finner ikke leverandørfakturaen",
        "bilaget er ikke en leverandørkreditnota. Velg en leverandørkreditnota for avregning",
        (
            "en leverandørkreditnota kan bare avregnes mot en leverandørfaktura, "
            "ikke mot en annen kreditnota"
        ),
        (
            "leverandørkreditnota KN-1 tilhører Lev A, men faktura F-1 tilhører Lev B. "
            "Kreditnota kan bare avregnes mot fakturaer fra samme leverandør"
        ),
        (
            "leverandørkreditnota KN-1 (EUR) og leverandørfaktura F-1 (NOK) har ulike valutaer "
            "og kan ikke avregnes direkte mot hverandre"
        ),
        "leverandørkreditnotaen er reversert og kan ikke avregnes",
        "leverandørkreditnotaen er allerede gjort opp i sin helhet",
        "leverandørfakturaen er reversert og kan ikke avregnes",
        "leverandørfakturaen er allerede gjort opp i sin helhet",
        "beløpet (500,00 kr) overstiger gjenstående beløp på leverandørkreditnota KN-1 (300,00 kr)",
        (
            "beløpet (500,00 kr) er høyere enn det som står igjen på leverandørfaktura F-1 "
            "(300,00 kr)"
        ),
        "denne kreditnotaavregningen er allerede reversert",
        (
            "leverandørkreditnotaen er avregnet mot en eller flere leverandørfakturaer. "
            "Reverser avregningene først før kreditnotaen kan reverseres"
        ),
        (
            "leverandørfakturaen er avregnet mot en eller flere leverandørkreditnotaer. "
            "Reverser avregningene først før fakturaen kan reverseres"
        ),
        # GAP-P15: MVA external prior turnover
        "ekstern omsetning må være et gyldig beløp",
        "ekstern omsetning kan ikke være negativ",
        "ekstern omsetning kan ha høyst to desimaler",
        "ekstern omsetning overstiger maksimalt tillatt beløp",
        "oppgi dato (per dato) for ekstern omsetning",
        "dato for ekstern omsetning kan ikke være frem i tid",
        "ugyldig dato for ekstern omsetning",
        "merknad for ekstern omsetning kan være høyst 255 tegn",
    )
    for sample in samples:
        translated = _translate_known_en(sample)
        assert translated is not None, f"Untranslated Wave 1-2 message: {sample}"
        assert not looks_like_untranslated_norwegian(translated), (
            f"Norwegian leak in English translation: {translated!r}"
        )
