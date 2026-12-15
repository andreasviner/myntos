/**
 * Landingssider per selskapsform (/regnskapsprogram/as/, /enk/, /holding/).
 *
 * Alle tre bygges fra samme datakilde slik at lovpålagte krav, frister,
 * prisløfte og begrensninger alltid stemmer med /funksjoner/ og /priser/.
 */

export interface Lovkrav {
  oppgave: string;
  frist: string;
  iMyntos: string;
}

export interface FormSporsmal {
  q: string;
  a: string;
}

export interface SelskapsformSide {
  slug: string;
  kortNavn: string;
  tittel: string;
  beskrivelse: string;
  overskrift: string;
  ingress: string;
  kortTekst: string;
  maskot: 'skatt' | 'bilag' | 'bank';
  inkludert: string[];
  lovkrav: Lovkrav[];
  sparerTekst: string;
  begrensningTekst: string;
  sporsmal: FormSporsmal[];
}

export const selskapsformer: SelskapsformSide[] = [
  {
    slug: 'as',
    kortNavn: 'Aksjeselskap (AS)',
    tittel: 'Gratis regnskapsprogram for aksjeselskap (AS)',
    beskrivelse:
      'Komplett gratis regnskapsprogram for norske AS: dobbel bokføring, EHF, lønn, a-melding, mva, skattemelding, RF-1086 og årsregnskap (RR-0002) til 0 kr.',
    overskrift: 'Gratis regnskapsprogram for aksjeselskap (AS)',
    ingress:
      'Et lite aksjeselskap har mange lovpålagte innleveringer i løpet av året, og hos tradisjonelle leverandører koster abonnement, lønn og årsoppgjør raskt 4 000 til 6 000 kr i året. I Myntos er hele årshjulet for AS inkludert til 0 kr for alltid.',
    kortTekst:
      'Løpende regnskap, faktura med EHF, lønn og a-melding, mva, skattemelding, RF-1086 og årsregnskap (RR-0002) til 0 kr.',
    maskot: 'skatt',
    inkludert: [
      'Dobbel bokføring etter NS 4102 med bilagsarkiv og innebygd KI i Norge og EU («Lite» er 0 kr)',
      'Faktura med KID og 100 % gratis EHF 3.0 over Peppol (sending og mottak)',
      'Lønn etter 2026-regler med skattekort, AGA-soner, feriepenger, OTP, lønnsslipper og a-melding (A02/A03/A07)',
      'Mva-melding kontrollert hos Skatteetaten og levert rett gjennom Altinn',
      'Aksjeeierbok (aksjeloven § 4-5) og innlevering av aksjonærregisteroppgave (RF-1086) over Altinn 3',
      'Skattemelding og næringsspesifikasjon for AS levert via Altinn med ID-porten',
      'Årsregnskap (RR-0002) med noter for små foretak, styre- og generalforsamlingsprotokoll levert til Regnskapsregisteret',
      'Låneregister, utbytteføring, anleggsregister med saldoavskrivning, budsjett, timelister og SAF-T-eksport',
    ],
    lovkrav: [
      {
        oppgave: 'Aksjonærregisteroppgaven (RF-1086)',
        frist: '31. januar',
        iMyntos: 'Bygges fra aksjeeierboken og sendes via Altinn 3 systembruker (0 kr)',
      },
      {
        oppgave: 'A-melding (ved lønn til ansatte/eier)',
        frist: '5. hver måned',
        iMyntos: 'Lønnskjøring, A02-innsending, A03-KID og A07-avstemming (0 kr)',
      },
      {
        oppgave: 'Mva-melding (for mva-registrerte AS)',
        frist: 'Hver 2. måned (10. i påfølgende måned)',
        iMyntos: 'Kontrolleres hos Skatteetaten og sendes med ID-porten (0 kr)',
      },
      {
        oppgave: 'Skattemelding med næringsspesifikasjon',
        frist: '31. mai',
        iMyntos: 'Bygges fra avsluttet regnskapsår, valideres og sendes via Altinn (0 kr)',
      },
      {
        oppgave: 'Årsregnskap (RR-0002) til Brønnøysund',
        frist: '31. juli',
        iMyntos: 'Resultat, balanse, noter og protokoller sendes over Altinn 3 (0 kr)',
      },
    ],
    sparerTekst:
      'Et vanlig lite AS uten ansatte betaler rundt 3 400–5 000 kr i året i abonnement og årsoppgjør hos etablerte leverandører, og mer med lønn og bankkobling. I Myntos er det 0 kr for alltid, også med flere brukere og regnskapsfører.',
    begrensningTekst:
      'Filbasert bankavstemming (camt.053, OCR og pain.001) er alltid 0 kr i Myntos, mens direkte PSD2-bankkobling via ZTL Payment (90 norske banker, automatisk synk og BankID-betalinger) inngår i valgfrie betalte planer fra 49 kr/mnd eks. mva. Trenger du B2C eFaktura, AvtaleGiro eller bransjespesifikke partnerintegrasjoner, er Fiken eller Tripletex fortsatt et naturlig alternativ.',
    sporsmal: [
      {
        q: 'Er det lov å føre regnskapet for et AS i et gratis program?',
        a: 'Ja. Aksjeselskaper må følge bokføringsloven og regnskapsloven og levere skattemelding, RF-1086 og årsregnskap via et sluttbrukersystem, men loven stiller ingen krav om at programvaren må koste penger. Myntos er bygget rundt NS 4102, SAF-T og Skatteetatens API-er.',
      },
      {
        q: 'Koster årsoppgjøret for AS noe ekstra i Myntos?',
        a: 'Nei. Både skattemelding med næringsspesifikasjon, aksjonærregisteroppgave (RF-1086) og årsregnskap (RR-0002) til Regnskapsregisteret koster 0 kr i Myntos.',
      },
      {
        q: 'Kan jeg kjøre lønn til meg selv i eget AS gratis?',
        a: 'Ja. Lønnsmodulen i Myntos har ingen månedspris per ansatt og dekker 2026-regler (direkte innbetaling av forskuddstrekk uten konto 1950), skattekort, arbeidsgiveravgift, feriepenger, OTP, lønnsslipper og a-melding til 0 kr.',
      },
      {
        q: 'Kan regnskapsføreren min jobbe sammen med meg i Myntos?',
        a: 'Ja. Du kan invitere regnskapsfører eller revisor inn på selskapet med egen rolle uten ekstra kostnad, og en regnskapsfører kan ha så mange klienter som ønskelig på samme konto.',
      },
    ],
  },
  {
    slug: 'enk',
    kortNavn: 'Enkeltpersonforetak (ENK)',
    tittel: 'Gratis regnskapsprogram for enkeltpersonforetak (ENK)',
    beskrivelse:
      'Gratis regnskapsprogram for ENK: bilag, faktura med EHF, kjørebok, mva-melding og næringsspesifikasjon til Skatteetaten for 0 kr, uten tidsgrense.',
    overskrift: 'Gratis regnskapsprogram for enkeltpersonforetak (ENK)',
    ingress:
      'Driver du enkeltpersonforetak ved siden av jobb eller på heltid, slipper du både manuelle Excel-ark og dyre årsabonnementer. Myntos gir deg komplett regnskap, faktura, mva-melding og skattemelding med næringsspesifikasjon for ENK til 0 kr for alltid.',
    kortTekst:
      'Bilag med KI-tolkning, faktura med EHF og KID, ENK-kjørebok, mva-melding og næringsspesifikasjon til 0 kr.',
    maskot: 'bilag',
    inkludert: [
      'Enkel registrering av inntekter og utgifter med dobbel bokføring i bakgrunnen',
      'Last opp kvittering eller PDF, så leser innebygd KI i Norge/EU beløp, mva og forslag til konto (0 kr på «Lite»)',
      'Faktura etter bokføringsforskriften § 5-1 med KID, logo og EHF over Peppol',
      'ENK-kjørebok (inntil 6 000 km etter 2026-satser), privatuttak, privat innskudd og hjemmekontor',
      'Automatisk mva-beregning og direkte innsending av mva-melding via Altinn når du passerer 50 000 kr',
      'Næringsspesifikasjon for ENK med beregnet personinntekt og overføring rett til skatteetaten.no (0 kr)',
      'Landbrukstillegg for gårdsbruk (ENK) med NIBIO-kontoer, jordbruksfradrag og tømmerkonto',
      'Full SAF-T-eksport og komplett dokumentarkiv så du eier alle tallene selv',
    ],
    lovkrav: [
      {
        oppgave: 'Løpende bokføring og bilagsoppbevaring',
        frist: 'Ajourført minst hver 4. måned (eller hver mva-termin)',
        iMyntos: 'Bilagsarkiv i EØS med sjekksum og dobbel bokføring (0 kr)',
      },
      {
        oppgave: 'Mva-melding (hvis mva-registrert)',
        frist: 'Annenhver måned (eller årstermin ved under 1 mill. kr)',
        iMyntos: 'Valideres hos Skatteetaten og leveres via ID-porten (0 kr)',
      },
      {
        oppgave: 'Skattemelding med næringsspesifikasjon',
        frist: '31. mai',
        iMyntos: 'Bygges fra regnskapet med personinntekt og overføres til skatteetaten.no (0 kr)',
      },
      {
        oppgave: 'Forskuddsskatt for ENK',
        frist: '15. mars, 15. juni, 15. september, 15. desember',
        iMyntos: 'Frister vises i kalenderen og kan hentes fra Skatteetaten (0 kr)',
      },
    ],
    sparerTekst:
      'Mange ENK-drivere betaler 3 500–4 800 kr i året for regnskapsprogram og næringsspesifikasjon, selv med bare noen titalls bilag. Med Myntos er både regnskapet, fakturering og skattemeldingen 0 kr, uten bilagsgrense og uten prøveperiode.',
    begrensningTekst:
      'Filbasert bankavstemming (camt.053) er 0 kr for alltid, og for et ENK med moderat antall bevegelser tar filopplastingen et minutt i måneden uten bankens API-gebyr. Ønsker du automatisk banksynkronisering og direkte betaling, kan du aktivere PSD2-bankkobling (ZTL Payment) med en valgfri plan fra 49 kr/mnd eks. mva.',
    sporsmal: [
      {
        q: 'Trenger et lite ENK regnskapsprogram, eller holder Excel?',
        a: 'Har du færre enn 600 bilag i året, er Excel eller LibreOffice lovlig etter bokføringsforskriften § 7-1. Likevel velger mange et gratis regnskapsprogram som Myntos fordi du får riktig mva-beregning, gyldige fakturaer med EHF, ferdig næringsspesifikasjon til Skatteetaten og slipper manuelle formelfeil.',
      },
      {
        q: 'Hvordan fungerer skattemelding for ENK i Myntos?',
        a: 'Når regnskapsåret er avsluttet, bygger Myntos næringsspesifikasjonen med beregnet personinntekt og sender næringsdelen inn mot Skatteetaten via din ID-porten. De personlige postene dine på skattemeldingen forblir urørt, og du fullfører og sender selve skattemeldingen på skatteetaten.no, helt gratis.',
      },
      {
        q: 'Kan jeg bruke Myntos før jeg er mva-registrert?',
        a: 'Ja. Når du legger inn organisasjonsnummeret ditt, henter Myntos mva-status fra Enhetsregisteret og setter opp regnskapet uten mva. Når du senere passerer 50 000 kr og blir mva-registrert, slår du på mva fra registreringsdatoen under Innstillinger for selskapet.',
      },
      {
        q: 'Hva om jeg senere gjør om ENK-et til AS?',
        a: 'Du kan opprette det nye AS-et på samme Myntos-konto, bytte mellom ENK og AS fra toppmenyen, og beholde hele arkivet for ENK-et tilgjengelig gratis i fem år slik loven krever.',
      },
    ],
  },
  {
    slug: 'holding',
    kortNavn: 'Holdingselskap',
    tittel: 'Gratis regnskapsprogram for holdingselskap',
    beskrivelse:
      'Gratis regnskapsprogram for holdingselskap i Norge: aksjer under fritaksmetoden, utbytte, RF-1086, skattemelding og årsregnskap (RR-0002) til 0 kr.',
    overskrift: 'Gratis regnskapsprogram for holdingselskap',
    ingress:
      'Et holdingselskap har ofte bare en håndfull bilag i året (aksjekjøp, utbytte, bankgebyr og årsoppgjør), men krever like fullt RF-1086, skattemelding og årsregnskap hvert år. I Myntos fører du hele holdingselskapet og leverer alle lovpålagte oppgaver til 0 kr.',
    kortTekst:
      'Perfekt for holdingselskaper med få bilag: verdipapirer under fritaksmetoden, utbytte, RF-1086, skattemelding og RR-0002 til 0 kr.',
    maskot: 'bank',
    inkludert: [
      'Flere selskaper på samme konto: styr både driftsselskap og holdingselskap fra samme innlogging uten ekstra pris',
      'Verdipapirmodul for eide aksjer, fond og obligasjoner med fritaksmetoden (skatteloven § 2-38) og formuesverdier',
      'Aksjeeierbok og innlevering av aksjonærregisteroppgaven (RF-1086) via Altinn 3 (0 kr)',
      'Utbytteavsetning (8920/2800), utbetaling, konsernbidrag og låneregister med nedbetalingsplan',
      'Skattemelding med næringsspesifikasjon for AS levert direkte via Altinn (0 kr)',
      'Årsregnskap (RR-0002) med noter for små foretak, sammenligningstall og protokoller til Regnskapsregisteret (0 kr)',
      'Konsernmodul for deg som også vil konsolidere flere selskaper i samme gruppe',
      'SAF-T-import fra Fiken, Tripletex, Conta eller PowerOffice Go så historikken blir med over',
    ],
    lovkrav: [
      {
        oppgave: 'Aksjonærregisteroppgaven (RF-1086)',
        frist: '31. januar',
        iMyntos: 'Sendes direkte fra aksjeeierboken via Altinn 3 systembruker (0 kr)',
      },
      {
        oppgave: 'Skattemelding med næringsspesifikasjon',
        frist: '31. mai',
        iMyntos: 'Inkluderer aksjer, fritaksmetoden og formuesverdier, levert via Altinn (0 kr)',
      },
      {
        oppgave: 'Årsregnskap (RR-0002) til Regnskapsregisteret',
        frist: '31. juli',
        iMyntos: 'Bygges fra lukket år med noter og protokoller, levert via Altinn 3 (0 kr)',
      },
    ],
    sparerTekst:
      'For et rent holdingselskap med 10–30 bilag i året utgjør tradisjonelle regnskapsprogrammer ofte den største driftskostnaden i hele selskapet (3 000–5 000 kr i året). I Myntos koster både holdingselskapet og eventuelle datterselskaper 0 kr.',
    begrensningTekst:
      'Har holdingselskapet svært kompliserte skatteforhold, grensekryssende struktur eller revisjonsplikt, bør du fortsatt rådføre deg med regnskapsfører eller revisor. Du kan invitere dem rett inn i Myntos med egen revisorrolle uten ekstra lisenskostnad.',
    sporsmal: [
      {
        q: 'Støtter Myntos fritaksmetoden og aksjer i holdingselskap?',
        a: 'Ja. Under Verdipapirer og formue registrerer du eide aksjer, fond og obligasjoner med kostpris, fritaksmetoden (skatteloven § 2-38), 3 %-regelen for utbytte der den gjelder, og årlige formuesverdier som kobles rett inn i skattemeldingen.',
      },
      {
        q: 'Kan jeg ha både holdingselskapet og driftsselskapet på samme konto?',
        a: 'Ja. Du kan opprette så mange selskaper du vil på samme Myntos-konto og bytte mellom dem fra toppmenyen, helt gratis. Hvert selskap har helt atskilte bøker og egne tilganger.',
      },
      {
        q: 'Hvordan flytter jeg et eksisterende holdingselskap over til Myntos?',
        a: 'Last ned SAF-T-filene for hvert år fra ditt nåværende program (for eksempel Fiken, Tripletex eller Conta) og last dem opp under Hent regnskapet fra et annet program. Kontoer, inngående balanse og bilag blir med over på minutter.',
      },
    ],
  },
];

export const selskapsformEtterSlug = new Map(selskapsformer.map((f) => [f.slug, f]));
