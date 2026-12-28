/**
 * Katalog over gratis norske regnskapskalkulatorer (/kalkulator/ og
 * /kalkulator/<slug>/).
 *
 * Alle satser er hentet fra 2026-regelverket som også driver selve motoren i
 * Myntos (mva, arbeidsgiveravgift-soner, Skatteetatens 2026-skattesatser og
 * kjøregodtgjørelse). Hver kalkulator har egen URL, egne spørsmål/svar for
 * FAQPage JSON-LD og direkte kobling til de relevante modulene i Myntos.
 */

export const SJEKKET = '2026-12-23';

export type KalkulatorSlug =
  | 'mva'
  | 'arbeidsgiveravgift'
  | 'kjoregodtgjorelse'
  | 'utbytte-vs-lonn'
  | 'enk-eller-as'
  | 'timepris';

export interface KalkulatorFaq {
  q: string;
  a: string;
}

export interface KalkulatorDef {
  slug: KalkulatorSlug;
  navn: string;
  kortTittel: string;
  tittel: string;
  beskrivelse: string;
  ingress: string;
  kortTekst: string;
  merkelapp: string;
  relatertLenke: { tekst: string; href: string };
  sporsmal: KalkulatorFaq[];
}

export const kalkulatorer: readonly KalkulatorDef[] = [
  {
    slug: 'mva',
    navn: 'MVA-kalkulator',
    kortTittel: 'MVA-kalkulator (25 %, 15 %, 12 %)',
    tittel: 'MVA-kalkulator (25 %, 15 %, 12 %): regn ut mva | Myntos',
    beskrivelse:
      'Gratis MVA-kalkulator for Norge (25 %, 15 % og 12 %): legg til eller trekk ut moms på et sekund, og se beløp eks. mva, selve avgiften og totalsum inkl. mva.',
    ingress:
      'Regn raskt ut merverdiavgift begge veier med norske 2026- og 2027-satser: 25 % alminnelig sats, 15 % næringsmidler og 12 % persontransport, overnatting og kultur.',
    kortTekst: 'Legg til eller trekk ut norsk mva (25 %, 15 % eller 12 %) på et sekund.',
    merkelapp: 'MVA',
    relatertLenke: { tekst: 'Les om mva-melding til 0 kr i Myntos', href: '/funksjoner/#mva' },
    sporsmal: [
      {
        q: 'Hvordan trekker jeg ut 25 % mva fra en pris inkl. mva?',
        a: 'Del beløpet inkl. mva på 1,25 for å finne prisen eks. mva (eller gang med 0,8). Differansen mellom beløpet inkl. mva og beløpet eks. mva er merverdiavgiften (tilsvarende 20 % av totalbeløpet inkl. mva).',
      },
      {
        q: 'Hvilke mva-satser gjelder i Norge i 2026 og 2027?',
        a: 'De norske merverdiavgiftssatsene er 25 % (alminnelig sats for de fleste varer og tjenester), 15 % (mat og drikke), 12 % (persontransport, hotellovernatting, kino og museer) og 0 % (fritatt eller unntatt omsetning).',
      },
      {
        q: 'Når må bedriften registreres i Merverdiavgiftsregisteret?',
        a: 'Du skal registrere bedriften i Merverdiavgiftsregisteret når avgiftspliktig omsetning overstiger 50 000 kr i løpet av en 12-månedersperiode (140 000 kr for veldedige og allmennyttige organisasjoner).',
      },
    ],
  },
  {
    slug: 'arbeidsgiveravgift',
    navn: 'Arbeidsgiveravgift- og lønnskostnadskalkulator',
    kortTittel: 'Arbeidsgiveravgift og lønnskostnad (2026–2027)',
    tittel: 'Arbeidsgiveravgift-kalkulator 2026–2027: total lønnskostnad | Myntos',
    beskrivelse:
      'Beregn arbeidsgiveravgift (sone 1–5), feriepenger, OTP og total lønnskostnad for en ansatt i Norge i 2026 og 2027. Gratis kalkulator fra Myntos.',
    ingress:
      'Se hva en ansatt faktisk koster bedriften i 2026 og 2027 når feriepenger, obligatorisk tjenestepensjon (OTP) og arbeidsgiveravgift i din sone (0 % til 14,1 %) regnes med.',
    kortTekst: 'Total årskostnad for en ansatt med feriepenger, OTP og 2026–2027 AGA-soner.',
    merkelapp: 'Lønn og AGA',
    relatertLenke: { tekst: 'Kjør lønn og a-melding gratis i Myntos', href: '/funksjoner/#lonn' },
    sporsmal: [
      {
        q: 'Hva koster en ansatt utover bruttolønnen i Norge?',
        a: 'I sone 1 (14,1 % arbeidsgiveravgift) med 12 % feriepenger og 2 % OTP utgjør lovpålagte tilleggskostnader omtrent 30,1 % på toppen av avtalt bruttolønn, før eventuelle forsikringer, utstyr og kontorplass.',
      },
      {
        q: 'Må man betale arbeidsgiveravgift av feriepenger og OTP?',
        a: 'Ja. I Norge beregnes arbeidsgiveravgift både av lønn, feriepenger (når de utbetales) og arbeidsgivers innbetaling til tjenestepensjon (OTP).',
      },
      {
        q: 'Hvilke AGA-soner gjelder i Norge i 2026 og 2027?',
        a: 'Sone 1 har 14,1 %, sone 1a og 2 har 10,6 %, sone 3 har 6,4 %, sone 4 har 5,1 %, sone 4a (Tromsø og Bodø) har 7,9 %, og sone 5 (Finnmark og Nord-Troms) har 0,0 %.',
      },
    ],
  },
  {
    slug: 'kjoregodtgjorelse',
    navn: 'Kjøregodtgjørelsekalkulator',
    kortTittel: 'Kjøregodtgjørelse-kalkulator (2026–2027)',
    tittel: 'Kjøregodtgjørelse 2026–2027: satser og trekkfri del | Myntos',
    beskrivelse:
      'Regn ut kjøregodtgjørelse for 2026 og 2027 med Skatteetatens trekkfrie sats (3,50 kr/km) og Statens sats (5,30 kr/km i 2026, 5,71 kr/km i 2027), inkludert tillegg.',
    ingress:
      'Beregn hvor mye du kan utbetale eller fradragsføre for yrkeskjøring med privatbil i 2026 og 2027, og se nøyaktig splitt mellom skattefri og trekkpliktig del.',
    kortTekst: 'Skatteetatens sats (3,50 kr/km) vs. Statens sats (5,30 / 5,71 kr/km) og tillegg.',
    merkelapp: 'Reise og bil',
    relatertLenke: { tekst: 'Se reiseregning og ENK kjørebok i Myntos', href: '/regnskapsprogram/enk/' },
    sporsmal: [
      {
        q: 'Hva er satsen for kjøregodtgjørelse i 2026 og 2027?',
        a: 'Skatteetatens trekkfrie sats er 3,50 kr/km i 2026 og 2027 (lik for bensin-, diesel- og elbil). Statens reiseregulativ er 5,30 kr/km i 2026 (1,80 kr/km trekkpliktig) og øker til 5,71 kr/km fra 1. januar 2027 (2,21 kr/km trekkpliktig og AGA-pliktig).',
      },
      {
        q: 'Hvilke tillegg er skattefrie ved kjøregodtgjørelse?',
        a: 'Du kan legge til 1,00 kr/km per passasjer på tjenestereise, 1,00 kr/km ved bruk av tilhenger og 1,00 kr/km ved kjøring på skogs- og anleggsvei.',
      },
      {
        q: 'Hva er grensen for kjørebok i enkeltpersonforetak (ENK)?',
        a: 'I et ENK kan du bruke standardsatsen på 3,50 kr/km så lenge yrkeskjøringen med privatbilen er under 6 000 km i året. Kjører du 6 000 km eller mer, regnes bilen skattemessig som yrkesbil.',
      },
    ],
  },
  {
    slug: 'utbytte-vs-lonn',
    navn: 'Lønn eller utbytte-kalkulator (AS)',
    kortTittel: 'Lønn vs. utbytte-kalkulator for AS (2026–2027)',
    tittel: 'Lønn eller utbytte-kalkulator 2026–2027 for AS | Myntos',
    beskrivelse:
      'Sammenlign skatt og netto utbetalt ved lønn, utbytte (37,84 %) og kombinasjon i aksjeselskap (AS) med norske 2026- og 2027-satser. Gratis fra Myntos.',
    ingress:
      'Driver du eget aksjeselskap (AS)? Sammenlign hva som blir igjen på privatkontoen i 2026 og 2027 når overskuddet tas ut som lønn, som utbytte (22 % selskapsskatt + 37,84 % utbytteskatt) eller som en kombinasjon.',
    kortTekst: 'Sammenlign netto i lomma ved lønn, utbytte eller miks i eget AS (2026–2027).',
    merkelapp: 'AS og skatt',
    relatertLenke: { tekst: 'Gratis regnskapsprogram for AS og holding', href: '/regnskapsprogram/as/' },
    sporsmal: [
      {
        q: 'Hva er samlet skatt på utbytte i 2026 og 2027?',
        a: 'Først betaler aksjeselskapet 22 % selskapsskatt av overskuddet. Deretter beskattes utbyttet (utover skjermingsfradrag) med 37,84 % (22 % ganget med oppjusteringsfaktoren 1,72). Samlet effektiv marginalskatt på utbytte er dermed 51,52 %.',
      },
      {
        q: 'Når lønner det seg med lønn fremfor utbytte i AS?',
        a: 'I de fleste soner gir lønn lavere samlet skatt og fulle trygderettigheter (sykepenger og pensjonsopptjening opp til 7,1 G) inntil marginalskatten på lønn passerer samlet utbytteskatt, typisk rundt innslagspunktet for trinn 3 i trinnskatten (725 050 kr i 2026 og 754 050 kr i 2027).',
      },
      {
        q: 'Tar kalkulatoren hensyn til skjermingsfradrag og pensjon?',
        a: 'Kalkulatoren bruker 2026- og 2027-satser for selskapsskatt, arbeidsgiveravgift, alminnelig inntekt, trygdeavgift, trinnskatt og utbytte uten skjermingsfradrag eller andre private fradrag, for å gi et rent sammenligningsgrunnlag.',
      },
    ],
  },
  {
    slug: 'enk-eller-as',
    navn: 'ENK eller AS-kalkulator',
    kortTittel: 'ENK eller AS-kalkulator (2026–2027)',
    tittel: 'ENK eller AS-kalkulator 2026–2027: sammenlign skatt | Myntos',
    beskrivelse:
      'Sammenlign skatt i enkeltpersonforetak (ENK) mot aksjeselskap (AS) med norske 2026- og 2027-satser. Se netto utbetalt og skatt ved sparing i AS.',
    ingress:
      'Lurer du på om du bør velge ENK eller AS i 2026 eller 2027? Sammenlign samlet skatt når hele overskuddet tas ut privat, og se hvor mye mer du beholder ved å spare overskuddet i et AS (22 % selskapsskatt).',
    kortTekst: 'Sammenlign 2026- og 2027-skatt, netto utbetalt og sparing i selskapet for ENK vs. AS.',
    merkelapp: 'Selskapsform',
    relatertLenke: { tekst: 'Se gratis regnskap for AS, ENK og holding', href: '/regnskapsprogram/' },
    sporsmal: [
      {
        q: 'Hva er skatteforskjellen mellom ENK og AS i 2026 og 2027?',
        a: 'I et ENK beskattes hele næringsoverskuddet personlig hvert år uten minstefradrag og med 10,8 % trygdeavgift i 2026 (10,7 % i 2027), pluss 22 % skatt på alminnelig inntekt og trinnskatt. I et AS får du minstefradrag og 7,6 % trygdeavgift på lønn i 2026 (7,5 % i 2027), men selskapet betaler arbeidsgiveravgift (0–14,1 %). Overskudd som blir stående i AS-et beskattes kun med 22 % selskapsskatt.',
      },
      {
        q: 'Når lønner det seg å bytte fra ENK til AS?',
        a: 'AS blir ofte gunstig når du vil begrense personlig økonomisk risiko, når du tjener mer enn du trenger å ta ut privat (slik at overskudd kan reinvesteres etter kun 22 % selskapsskatt), eller når du ønsker fulle arbeidstakerrettigheter som sykepenger fra dag 17 og dagpenger.',
      },
      {
        q: 'Koster regnskapsprogrammet mer for AS enn for ENK i Myntos?',
        a: 'Nei. I Myntos er både ENK og AS 0 kr for alltid, inkludert lønn, a-melding, aksjeeierbok, RF-1086, skattemelding og årsregnskap (RR-0002).',
      },
    ],
  },
  {
    slug: 'timepris',
    navn: 'Timepriskalkulator for konsulenter og frilansere',
    kortTittel: 'Timepriskalkulator (AS og ENK)',
    tittel: 'Timepriskalkulator 2026–2027: riktig timepris (AS/ENK) | Myntos',
    beskrivelse:
      'Regn ut hvilken timepris du må fakturere i AS eller ENK for å nå ønsket årslønn etter feriepenger, OTP, arbeidsgiveravgift og faste kostnader.',
    ingress:
      'Finn ut hva du faktisk må ta per time eks. og inkl. mva for å dekke ønsket årslønn, driftskostnader, ferie og ikke-fakturerbar tid i AS eller ENK.',
    kortTekst: 'Regn ut nødvendig timepris eks. og inkl. mva fra ønsket årslønn.',
    merkelapp: 'Fakturering',
    relatertLenke: { tekst: 'Send faktura og EHF gratis i Myntos', href: '/funksjoner/#faktura' },
    sporsmal: [
      {
        q: 'Hvor mange fakturerbare timer har en konsulent i året?',
        a: 'Et fullt arbeidsår er rundt 1 700–1 750 timer etter ferie og helligdager, men tid til salg, administrasjon, sykdom og kompetanseheving gjør at mange selvstendige ender på 1 200 til 1 400 fakturerbare timer i året (ca. 28–32 timer i uken over 44 uker).',
      },
      {
        q: 'Hvorfor må timeprisen være høyere enn ønsket årslønn delt på 1 750?',
        a: 'I et AS skal timeprisen også dekke 12 % feriepenger, minst 2 % OTP, arbeidsgiveravgift (opptil 14,1 %), forsikringer, programvare, utstyr og perioder uten oppdrag.',
      },
      {
        q: 'Oppgir man timepris med eller uten mva til bedriftskunder?',
        a: 'Til bedriftskunder (B2B) oppgis timeprisen vanligvis eks. mva, mens priser rettet mot forbrukere (privatpersoner) alltid skal oppgis inkl. 25 % mva.',
      },
    ],
  },
];
