/**
 * Landingssider per selskapsform (/regnskapsprogram/as/, /enk/, /holding/,
 * /forening/, /landbruk/).
 *
 * Alle fem bygges fra samme datakilde slik at lovpålagte krav, frister,
 * prisløfte og begrensninger alltid stemmer med /funksjoner/ og /priser/.
 */

/** ISO-dato for når lovkrav, frister og funksjonsdekning sist ble kontrollert. */
export const SJEKKET = '2026-12-17';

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
  maskot: 'skatt' | 'bilag' | 'bank' | 'velkommen' | 'faktura';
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
    tittel: 'Regnskapsprogram og årsoppgjør for AS (0 kr)',
    beskrivelse:
      'Regnskaps- og årsoppgjørsprogram for norske aksjeselskap (AS) til 0 kr: bokføring, EHF, lønn, a-melding, mva, skattemelding, RF-1086 og årsregnskap (RR-0002).',
    overskrift: 'Regnskapsprogram og årsoppgjør for aksjeselskap (AS)',
    ingress:
      'Et lite aksjeselskap har mange lovpålagte innleveringer i løpet av året, og hos tradisjonelle leverandører koster abonnement, lønn og årsoppgjørsprogram raskt 4 000 til 6 000 kr i året. I Myntos er hele årshjulet for AS inkludert til 0 kr for alltid.',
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
      'Låneregister, utbytteføring, anleggsregister med saldoavskrivning, direkte nettbutikk- og kassekoblinger (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og webhook), budsjett, timelister og SAF-T-eksport',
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
      'Filbasert bankavstemming (camt.053, OCR og pain.001) er alltid 0 kr i Myntos, mens direkte PSD2-bankkobling via ZTL Payment (90 norske banker, automatisk synk og BankID-betalinger: 2,50 kr innenlands, 5,00 kr lønn, 0 kr utland eks. mva) inngår i valgfrie betalte planer fra 49 kr/mnd eks. mva. Privat B2C eFaktura og AvtaleGiro er planlagt tidlig i 2027 (fysisk brevpost i løpet av 2027); trenger du dette i dag eller bransjespesifikke partnerintegrasjoner, er Fiken eller Tripletex fortsatt et naturlig alternativ.',
    sporsmal: [
      {
        q: 'Er det lov å føre regnskapet for et AS i et gratis program?',
        a: 'Ja. Aksjeselskaper må følge bokføringsloven og regnskapsloven og levere skattemelding, RF-1086 og årsregnskap via et sluttbrukersystem, men loven stiller ingen krav om at programvaren må koste penger. Myntos er bygget rundt NS 4102, SAF-T og Skatteetatens API-er.',
      },
      {
        q: 'Koster årsoppgjøret for AS noe ekstra i Myntos?',
        a: 'Nei. Både skattemelding med næringsspesifikasjon, aksjonærregisteroppgave (RF-1086) og årsregnskap (RR-0002) til Regnskapsregisteret koster 0 kr i Myntos. Du kan også bruke Myntos gratis som rent årsoppgjørsprogram ved å importere SAF-T fra ditt nåværende system.',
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
    tittel: 'Regnskapsprogram for ENK og enkeltmannsforetak (0 kr)',
    beskrivelse:
      'Komplett regnskapsprogram for enkeltpersonforetak (ENK og enkeltmannsforetak) til 0 kr: bilag, EHF-faktura, kjørebok, kontoplan, mva og skattemelding.',
    overskrift: 'Regnskapsprogram for enkeltpersonforetak (ENK)',
    ingress:
      'Driver du enkeltpersonforetak (ofte kalt enkeltmannsforetak eller ENK) ved siden av jobb eller på heltid, slipper du både manuelle Excel-ark og dyre årsabonnementer. Myntos gir deg komplett regnskap, faktura med EHF, mva-melding og skattemelding med næringsspesifikasjon for ENK til 0 kr for alltid.',
    kortTekst:
      'Bilag med KI-tolkning, faktura med EHF og KID, ENK-kjørebok, mva-melding og næringsspesifikasjon for enkeltmannsforetak til 0 kr.',
    maskot: 'bilag',
    inkludert: [
      'Enkel registrering av inntekter og utgifter på ferdig NS 4102-kontoplan for ENK med dobbel bokføring i bakgrunnen',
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
      'Filbasert bankavstemming (camt.053, OCR og pain.001) er 0 kr for alltid, og for et ENK med moderat antall bevegelser tar filopplastingen et minutt i måneden uten bankens API-gebyr. Ønsker du automatisk banksynkronisering og direkte BankID-betaling, kan du aktivere PSD2-bankkobling (ZTL Payment) med en valgfri betalt plan fra 49 kr/mnd eks. mva (utgående betalinger 2,50 kr innenlands, 5,00 kr lønn, 0 kr utland eks. mva).',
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
        q: 'Er enkeltmannsforetak og enkeltpersonforetak det samme?',
        a: 'Ja. Enkeltpersonforetak (ENK) er den offisielle betegnelsen i Enhetsregisteret og bokføringsloven, mens enkeltmannsforetak er det vanlige dagligordet for samme selskapsform. Myntos dekker hele regnskapet, EHF-fakturering, kjørebok, mva-melding og næringsspesifikasjon for enkeltmannsforetak til 0 kr for alltid.',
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
    tittel: 'Regnskapsprogram for holding- og investeringsselskap (0 kr)',
    beskrivelse:
      'Regnskapsprogram for holdingselskap og investeringsselskap (0 kr): aksjer, fritaksmetoden, utbytte, RF-1086, skattemelding og årsregnskap (RR-0002).',
    overskrift: 'Regnskapsprogram for holding- og investeringsselskap',
    ingress:
      'Et holding- eller investeringsselskap har ofte bare en håndfull bilag i året (aksjekjøp, utbytte, bankgebyr og årsoppgjør), men krever like fullt RF-1086, skattemelding og årsregnskap hvert år. I Myntos fører du hele selskapet og leverer alle lovpålagte oppgaver til 0 kr.',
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
  {
    slug: 'forening',
    kortNavn: 'Forening og lag',
    tittel: 'Regnskapsprogram for forening og idrettslag (0 kr)',
    beskrivelse:
      'Regnskapsprogram for lag, idrettslag og foreninger (0 kr): medlemsregister, samlefakturering av kontingent, gaveinnberetning, momskompensasjon og årsregnskap.',
    overskrift: 'Regnskapsprogram for forening og idrettslag',
    ingress:
      'Frivillige lag, idrettslag, velforeninger og organisasjoner bør bruke medlemskontingenten på aktivitet, ikke dyre programvarelisenser. Myntos gir hele foreningen regnskap, medlemsregister, kontingentfakturering, gaveinnberetning og beregning av momskompensasjon til 0 kr for alltid.',
    kortTekst:
      'Medlemsregister, samlefakturering av kontingent (mva-kode 0), gaveregister (§ 6-50), momskompensasjon og årsmøteregnskap til 0 kr.',
    maskot: 'velkommen',
    inkludert: [
      'Medlemsregister med medlemsnummer, kategorier og samlefakturering av årskontingent med mva-kode 0 (unntatt mva)',
      'Gaveregister med automatisk beregning av gaveinnberetning etter skatteloven § 6-50 (CSV og XML-eksport, med maskerte fødselsnumre)',
      'Kalkulator for momskompensasjon etter forenklet modell rett fra foreningens bokførte kostnader',
      'Faktura med KID og 100 % gratis EHF over Peppol til sponsorer, kommuner og bedrifter',
      'Flere brukere uten tillegg: gi kasserer, styreleder og valgt revisor hver sin rolle',
      'Enkel lønn, styrehonorar og a-melding dersom foreningen har lønnede oppdrag eller ansatte',
      'Resultatregnskap, balanse, bilagsarkiv og budsjett klart til årsmøtet',
      'Full SAF-T-eksport og ZIP-arkiv så neste kasserer tar over uten innlåsing',
    ],
    lovkrav: [
      {
        oppgave: 'Løpende bokføring og bilagsarkiv',
        frist: 'Ajourført gjennom året (oppbevares i 5 år)',
        iMyntos: 'Dobbel bokføring med bilagsarkiv i EØS og lesetilgang for valgt revisor (0 kr)',
      },
      {
        oppgave: 'Gaveinnberetning til Skatteetaten (for godkjente organisasjoner)',
        frist: '20. januar',
        iMyntos: 'Gaveregister med 500 kr minstegrense, 25 000 kr tak og ferdig CSV/XML-eksport (0 kr)',
      },
      {
        oppgave: 'Årsmøteregnskap (resultat og balanse)',
        frist: 'Før ordinært årsmøte (typisk vår)',
        iMyntos: 'Ferdig resultatregnskap, balanse, hovedbok og budsjettsammenligning i PDF/CSV (0 kr)',
      },
      {
        oppgave: 'Søknad om momskompensasjon (Lotteri- og stiftelsestilsynet)',
        frist: '1. september',
        iMyntos: 'Innebygd beregning etter forenklet modell basert på regnskapets driftskostnader (0 kr)',
      },
    ],
    sparerTekst:
      'Mange små lag og foreninger betaler 2 000–4 500 kr i året for regnskaps- og fakturaprogram, i tillegg til betaling per ekstra styremedlem. I Myntos er alt 0 kr for alltid, også med hele styret og valgt revisor inne samtidig.',
    begrensningTekst:
      'Privat B2C eFaktura og AvtaleGiro er planlagt tidlig i 2027 (fysisk brevpost i løpet av 2027); allerede i dag støtter Myntos faktura på e-post med KID, 0 kr EHF til bedrifter og kommuner, og direkte Vipps MobilePay-kobling til 0 kr.',
    sporsmal: [
      {
        q: 'Er Myntos gratis for idrettslag, velforeninger og frivillige organisasjoner?',
        a: 'Ja. Foreningsmodulen med medlemsregister, samlefakturering av kontingent, gaveregister, momskompensasjon og hele regnskapsprogrammet er 0 kr for alltid, uansett antall medlemmer og styrebrukere.',
      },
      {
        q: 'Kan både kasserer, styreleder og valgt revisor logge inn samtidig?',
        a: 'Ja. Du inviterer styremedlemmer og revisor med hver sin rolle (for eksempel eier, medlem eller leser) uten ekstra kostnad. Når en ny kasserer tar over etter årsmøtet, overføres tilgangen uten å miste historikken.',
      },
      {
        q: 'Når må en forening registrere seg for merverdiavgift?',
        a: 'Veldedige og allmennyttige organisasjoner har en forhøyet mva-grense på 140 000 kr i avgiftspliktig omsetning over tolv måneder (mot 50 000 kr for vanlige bedrifter). Rene medlemskontingenter er unntatt mva og føres med mva-kode 0.',
      },
    ],
  },
  {
    slug: 'landbruk',
    kortNavn: 'Landbruk og gårdsbruk',
    tittel: 'Regnskapsprogram for landbruk og gårdsbruk (0 kr)',
    beskrivelse:
      'Regnskapsprogram for bønder og gårdsbruk (0 kr): NIBIO-kontoer, 25 % landbruks-mva på melk og slakt, årlig mva-melding, buskap og SAF-T.',
    overskrift: 'Regnskapsprogram for landbruk og gårdsbruk',
    ingress:
      'Tradisjonelle landbruksprogrammer koster ofte mange tusen kroner i året, og vanlige systemer blander lett mva-satser på meieri- og slakteavregninger. Myntos har et valgfritt landbrukstillegg med NIBIO-kontoer, riktige 25 %-satser og årlig primærnærings-mva til 0 kr.',
    kortTekst:
      'Valgfritt landbrukstillegg på vanlig kontoplan: NIBIO-kontoer, 25 % mva på råmelk/slakt/korn, avregninger, buskap og årlig mva-melding til 0 kr.',
    maskot: 'faktura',
    inkludert: [
      'Valgfritt landbrukstillegg som aktiveres automatisk på næringskode 01 (jordbruk) og 02 (skogbruk), uten å låse kontoplanen',
      'NIBIO-kontoer (Landbrukets kodesystem) på NS 4102-format for melk, slakt, livdyr, korn, skogsvirke (3094) og skogfond (7761/3910)',
      'Riktige landbruks-mva-satser: 25 % på råmelk til meieri, slakt, livdyr, korn og distriktstilskudd (unngår feil 15 %-føring)',
      'Bilagsleser som gjenkjenner avregningsoppgaver fra meieri og slakteri (for eksempel Tine og Fatland) som salg på nettobeløp',
      'Årlig mva-melding for primærnæring og to mva-meldinger med forholdsmessig fradrag kontrollert hos Skatteetaten og levert rett gjennom Altinn (0 kr)',
      'Buskapsoversikt (/buskap/), private uttak (/private-uttak/), jordbrukskonto, tømmerkonto og jordbruksfradrag med ektefellefordeling i ENK-næringsspesifikasjonen',
      'SAF-T-import som også leser kontoer og historikk fra Tripletex landbruk, Fiken og Duett',
      'Inviter landbruksregnskapsfører rett inn i bøkene med egen rolle til 0 kr',
    ],
    lovkrav: [
      {
        oppgave: 'Årlig mva-melding for primærnæring',
        frist: '10. april (påfølgende år)',
        iMyntos: 'Bygges fra hovedboken, kontrolleres hos Skatteetaten og leveres via Altinn (0 kr)',
      },
      {
        oppgave: 'Buskapstelling ved årsslutt',
        frist: '31. desember',
        iMyntos: 'Egen oversikt for dyrehold og beholdning under Buskap i regnskapet (0 kr)',
      },
      {
        oppgave: 'Skattemelding med næringsspesifikasjon (ENK/AS)',
        frist: '31. mai',
        iMyntos: 'Næringsspesifikasjon med buskap, jordbrukskonto, tømmerkonto og jordbruksfradrag, pluss SAF-T-eksport til regnskapsfører (0 kr)',
      },
    ],
    sparerTekst:
      'Gårdsbruk og småbruk betaler ofte 4 000–8 000 kr i året for landbruksprogram og regnskapsmodul. Med Myntos er løpende bokføring, NIBIO-kontoer, avregninger, årlig mva-melding og regnskapsførertilgang 0 kr for alltid.',
    begrensningTekst:
      'Direkte integrasjon mot Landbrukets Dataflyt (avregninger, tilskudd og rapporter til bank/NIBIO), automatisk splitt på flere driftsenheter i samme ENK samt automatisk skysynk til OneDrive/SharePoint er ikke bygget. Mange bønder bruker Myntos til løpende føring, mva-melding, buskap og landbruksskjemaer, og inviterer landbruksregnskapsfører inn for avsluttende kontroll.',
    sporsmal: [
      {
        q: 'Hvorfor har Myntos egne landbrukskategorier for melk og slakt?',
        a: 'Råmelk levert til meieri, slaktedyr og korn skal føres med 25 % mva etter Merverdiavgiftshåndboken, ikke 15 % matmoms. Landbrukstillegget i Myntos bruker NIBIOs kontonumre og riktig 25 %-sats automatisk, og gjenkjenner avregninger som salgsinntekt.',
      },
      {
        q: 'Må jeg bytte hele kontoplanen hvis jeg driver gård ved siden av annen næring?',
        a: 'Nei. Landbruk i Myntos er et valgfritt tillegg som legger til NIBIOs bladkontoer ved siden av standard NS 4102, og NIBIOs avdelinger (10 Finans, 20 Jordbruk, 30 Skogbruk) føres som avdeling på bilagene.',
      },
      {
        q: 'Kan jeg flytte gårdsregnskapet fra Tripletex eller Duett via SAF-T?',
        a: 'Ja. Myntos leser SAF-T-filer fra Tripletex landbruk (inkludert NIBIO-avdeling og driftskreditt på konto 2390) og andre norske programmer, slik at du kan prøve med dine egne tall før du bestemmer deg.',
      },
    ],
  },
];
