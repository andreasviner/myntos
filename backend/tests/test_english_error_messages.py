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
            "det finnes allerede en bokført lønnskjøring for 2026-03. Bekreft med "
            "allow_duplicate=true hvis du vil opprette en ekstra kjøring eller korreksjon "
            "for samme måned."
        ),
        (
            "det finnes allerede et utkast til lønnskjøring for 2026-03. Endre eller slett "
            "det eksisterende utkastet, eller bekreft med allow_duplicate=true for en ekstra "
            "kjøring."
        ),
        (
            "det finnes allerede en bokført ordinær lønnskjøring for 2026-03 for Ola Nordmann. "
            "Bekreft med allow_duplicate=true hvis du vil bokføre fastlønn på nytt i samme måned."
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
            "lønn ikke kjøres dobbelt, og bekreft med allow_duplicate=true hvis dette er en "
            "ekstra kjøring eller korreksjon."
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
