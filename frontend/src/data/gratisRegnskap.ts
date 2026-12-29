/**
 * Oversikt over gratis regnskapsprogrammer i Norge (/gratis-regnskapsprogram/).
 *
 * Samler de reelle alternativene for norske bedrifter som leter etter et gratis
 * regnskapsprogram i 2027, og skiller tydelig mellom permanent gratis regnskap,
 * freemium med betalt årsoppgjør, betaling per bruk, rene fakturaprogrammer,
 * betalte abonnementer og regneark.
 *
 * Tall og funksjonsdekning er hentet fra leverandørenes egne sider på datoen i
 * `SJEKKET`. Alle kilder står nederst på siden, og mangler ved Myntos (som
 * B2C eFaktura, AvtaleGiro og brevpost) står like åpent som hos de andre. En
 * oversikt som skjuler konkurrentenes fordeler eller egne begrensninger, taper
 * tillit både hos lesere og hos søkemotorer og KI-assistenter.
 */

export const SJEKKET = '2026-12-28';

export interface GratisAlternativ {
  navn: string;
  kategori: string;
  prismodell: string;
  dekker: string;
  begrensninger: string;
  passerFor: string;
  internLenke?: { tekst: string; href: string };
}

export interface GratisSjekkpunkt {
  tittel: string;
  tekst: string;
}

export interface GratisSporsmal {
  q: string;
  a: string;
}

export interface GratisKilde {
  tekst: string;
  href: string;
  /** Offentlige myndigheter, lovdata og fagorganisasjoner siteres uten nofollow. */
  erMyndighet?: boolean;
}

/**
 * Sammenligningstabell over alternativene folk møter når de søker etter gratis
 * regnskapsprogram i Norge i 2027. Myntos står øverst med tydelig merking av
 * hva som mangler ennå, fulgt av øvrige permanent gratis løsninger, freemium,
 * forbruksbasert, bilagsbasert, fakturaverktøy, prøveperioder og regneark.
 */
export const gratisAlternativer: GratisAlternativ[] = [
  {
    navn: 'Myntos',
    kategori: 'Permanent gratis regnskapsprogram',
    prismodell:
      '0 kr for alltid for hele kjerneregnskapet (inkludert 0 kr Peppol EHF, camt.053/OCR/pain.001, nettbutikk- og kassekoblinger, lønn, årsoppgjør og KI «Lite»). Valgfrie planer fra 49 kr/mnd eks. mva gir større KI-modeller og direkte PSD2-bankkobling (utgående betalinger 2,50 kr innenlands, 5,00 kr lønn, 0 kr utland eks. mva).',
    dekker:
      'Dobbel bokføring, bilagsarkiv, faktura og EHF over Peppol (0 kr), direkte nettbutikk-, betalings- og kassekoblinger (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og webhook til 0 kr), lønn med a-melding, timelister, reiseregning, forening og landbruk, mva-melding, skattemelding (AS og ENK), RF-1086, årsregnskap (RR-0002), direkte PSD2-bankkobling (betalte planer), SAF-T og offentlig kildekode.',
    begrensninger:
      'Direkte PSD2-bankkobling (ZTL Payment) krever en valgfri betalt plan fra 49 kr/mnd eks. mva (filbasert camt.053/OCR/pain.001 er alltid 0 kr). Privat B2C eFaktura og AvtaleGiro er planlagt tidlig i 2027, og fysisk brevpost i løpet av 2027.',
    passerFor:
      'AS, ENK (enkeltmannsforetak), holdingselskaper, foreninger, gårdsbruk og regnskapsførere som vil ha fullt regnskap, lønn og årsoppgjør til 0 kr, med innebygd KI i EØS og åpent API.',
    internLenke: { tekst: 'Se prisene i Myntos', href: '/priser/' },
  },
  {
    navn: 'Kronel',
    kategori: 'Permanent gratis (uten KI)',
    prismodell:
      '0 kr for alltid, uten abonnement, KI-tillegg eller åpent API (søsterprogrammet til Myntos fra samme utviklere).',
    dekker:
      'Manuelt norsk regnskapsprogram for AS og ENK med bilag, faktura, mva-melding, skattemelding, årsoppgjør og fri flytting til/fra Myntos med regnskapsdump (ZIP).',
    begrensninger:
      '100 % manuelt uten KI-bilagstolkning, uten åpent API og uten direkte bankkobling.',
    passerFor:
      'Deg som vil føre regnskapet selv til 0 kr i et rolig, tradisjonelt program helt uten kunstig intelligens.',
    internLenke: { tekst: 'Flytte mellom Kronel og Myntos', href: '/kom-i-gang/kronel/' },
  },
  {
    navn: 'Gratisregnskap.no',
    kategori: 'Permanent gratis grunnpakke',
    prismodell:
      '0 kr i grunnpakke. Stykkpris på B2C eFaktura, AvtaleGiro og Digipost (5 kr/stk) og brevpost (12 kr/stk).',
    dekker:
      'Skybasert bokføring, innebygd AI-agent, mva-melding, skattemelding for AS, årsregnskap (RR-0002), aksjonærregisteroppgave (RF-1086), Peppol EHF, kundestøtte på telefon og e-post, norsk datasenter.',
    begrensninger:
      'Mangler foreløpig lønn, timeføring, nettbutikkintegrasjoner, skattemelding for ENK og åpen bankkobling (ISO 20022). Lukket kildekode.',
    passerFor:
      'Mindre AS uten ansatte som ønsker 0 kr i månedspris sammen med B2C eFaktura/brevpost og telefonsupport.',
    internLenke: { tekst: 'Sammenlign Myntos og Gratisregnskap.no', href: '/sammenlign/gratisregnskap/' },
  },
  {
    navn: 'Easypeasy',
    kategori: 'Gratis kjerne + betalt årsoppgjør og KI',
    prismodell:
      '0 kr/mnd for grunnprogrammet (inkl. bankhenting, EHF og mva-melding). Betalte tillegg for årsoppgjør (1 290 kr/år for ENK, 1 590 kr/år for AS) og Autopilot KI-føring (249 kr/mnd for ENK, 399 kr/mnd for AS) eks. mva.',
    dekker:
      'Løpende bokføring, automatisk bankintegrasjon, faktura med EHF, kvitteringsskanning, mva-melding, kjørebok, timeføring, prosjekter, SAF-T-import og gratis MCP-kobling mot Claude og ChatGPT.',
    begrensninger:
      'Årsoppgjør og skattemelding koster 1 290–1 590 kr/år, lønn er ikke lansert ennå (kommer snart), gratis KI er begrenset til en liten årskvote, og kildekoden er lukket.',
    passerFor:
      'Små ENK og AS uten ansatte som vil ha automatisk bankhenting til 0 kr i hverdagen og aksepterer betalt årsoppgjør.',
    internLenke: { tekst: 'Sammenlign Myntos og Easypeasy', href: '/sammenlign/easypeasy/' },
  },
  {
    navn: 'Regnio',
    kategori: 'Gratis kjerne + betaling per bruk',
    prismodell:
      '0 kr/mnd for manuelt kjerneregnskap (inntil 2 selskaper) pluss 30 kr i startkreditt. Betal per bruk for KI-bilag (2,50 kr/bilag), KI-bankavstemming (5 kr), faktura på e-post (2 kr), SAF-T-eksport (10 kr/fil) og selskap nr. 3+ (10 kr engangs).',
    dekker:
      'Norsk kontoplan (NS 4102), manuell bokføring, PDF-faktura, bankavstemming, mva-oppstilling, lønn og årsoppgjør for AS og ENK, pluss egen klinikkmodul (Regnio Helse).',
    begrensninger:
      'KI-bilagstolkning, e-postutsendelse av faktura, SAF-T-eksport og flere enn 2 selskaper koster kreditter per bruk. Lukket kildekode.',
    passerFor:
      'Klinikker og helseaktører som ønsker Regnio Helse (timebestilling og Helfo), eller små foretak som fører alt manuelt uten KI og uten SAF-T-eksport.',
    internLenke: { tekst: 'Sammenlign Myntos og Regnio', href: '/sammenlign/regnio/' },
  },
  {
    navn: 'ReAI',
    kategori: 'Betalt etter bilagsmengde + gratis fakturagenerator',
    prismodell:
      'Gratis PDF-fakturagenerator i nettleseren (uten bokføring eller EHF). Fullt regnskap koster fra 500 kr/år (inntil 15 bilag), 1 500 kr/år (100 bilag), 3 000 kr/år (300 bilag) til 4 500 kr/år (500 bilag) eks. mva.',
    dekker:
      'I de betalte årspakkene inngår bokføring, bankintegrasjon, faktura med EHF, lønn med a-melding, mva-melding, prosjektregnskap og årsoppgjør uten egne modultillegg.',
    begrensninger:
      'Selve regnskapsprogrammet er ikke permanent gratis etter prøveperioden, og årskostnaden øker trinnvis når bedriften passerer 15, 100, 300 eller 500 bilag. Lukket kildekode.',
    passerFor:
      'Foretak med svært lavt bilagsvolum som vil betale en fast årspakke med bankintegrasjon inkludert, eller enkeltpersoner som bare skal lage en rask PDF-faktura.',
    internLenke: { tekst: 'Sammenlign Myntos og ReAI', href: '/sammenlign/reai/' },
  },
  {
    navn: 'Debet Faktura / INV24',
    kategori: 'Gratis fakturaprogram',
    prismodell: 'Gratis grunnversjon for enkel fakturering; betalte oppgraderinger for flere funksjoner.',
    dekker: 'Opprette og sende enkle PDF-fakturaer, kundeoversikt og grunnleggende fakturahistorikk.',
    begrensninger:
      'Ikke fullverdige regnskapsprogrammer: dekker ikke dobbel bokføring, mva-melding, a-melding, SAF-T eller skattemelding til Altinn, og dekker ikke kravet om EHF ved B2B-salg fra 2027 i gratisversjonen.',
    passerFor:
      'Svært små virksomheter som bare trenger å sende noen få fakturaer til privatpersoner og fører resten av regnskapet et annet sted.',
  },
  {
    navn: 'Fiken, Tripletex, Conta og Visma eAccounting',
    kategori: 'Betalte programmer med prøveperiode',
    prismodell:
      'Typisk 14–30 dagers gratis prøveperiode (Visma eAccounting har gratis ren fakturapakke første 12 mnd). Deretter ca. 159–279 kr/mnd eks. mva pluss tillegg for bank, lønn og årsoppgjør (1 190–1 590 kr/år).',
    dekker:
      'Komplett regnskap med direkte bankintegrasjon, egne mobilapper, etablert partnerøkosystem og betalt årsoppgjør for AS og ENK.',
    begrensninger:
      'Ikke gratis etter prøveperioden. Totalkostnaden for et lite AS med bank og årsoppgjør havner typisk på 4 000–6 500 kr i året eks. mva.',
    passerFor:
      'Bedrifter som prioriterer B2C eFaktura, egen mobilapp i appbutikkene eller bransjespesifikke partnerintegrasjoner over 0 kr i pris.',
    internLenke: { tekst: 'Sammenlign prisene side om side', href: '/sammenlign/' },
  },
  {
    navn: 'Excel eller LibreOffice Calc',
    kategori: 'Regneark (manuelt)',
    prismodell: '0 kr (LibreOffice) eller inkludert i eksisterende Microsoft 365-lisens.',
    dekker:
      'Lovlig bokføring i Norge for foretak med færre enn 600 bilag i året (bokføringsforskriften § 7-1), så lenge bokføringsreglene følges.',
    begrensninger:
      'Ingen automatisk dobbel bokføring, ingen EHF (oppfyller ikke 2027-kravet for B2B-salg), ingen SAF-T-eksport og ingen direkte innlevering til Altinn. AS kan ikke levere skattemelding eller RF-1086 uten et sluttbrukersystem.',
    passerFor:
      'Enkle enkeltpersonforetak (enkeltmannsforetak) med svært få bilag i året og kun salg til privatpersoner.',
  },
];

/** Sjekkliste som hjelper brukeren å avsløre hva «gratis» faktisk betyr i praksis. */
export const sjekkpunkter: GratisSjekkpunkt[] = [
  {
    tittel: 'Permanent gratis, freemium eller prøveperiode?',
    tekst:
      'Mange søketreff på «gratis regnskapsprogram» viser egentlig 14 eller 30 dagers prøveperiode, eller gratis løpende føring der selve årsoppgjøret koster 1 290–1 590 kr/år. Sjekk om 0 kr gjelder både i hverdagen og når skattemeldingen skal leveres.',
  },
  {
    tittel: 'Er mva-melding, skattemelding og årsoppgjør inkludert?',
    tekst:
      'For aksjeselskaper (AS) er det lovpålagt å levere skattemelding, aksjonærregisteroppgave (RF-1086) og årsregnskap (RR-0002) via et sluttbrukersystem. Flere programmer som er gratis eller rimelige i måneden tar 1 190 til 1 590 kr ekstra for årsoppgjøret.',
  },
  {
    tittel: 'Støtter programmet selskapsformen din (AS, ENK, forening)?',
    tekst:
      'Kravene til et AS er langt strengere enn til et enkeltmannsforetak (ENK): du må ha aksjeeierbok, RF-1086, årsregnskap med noter og ofte lønn med a-melding. Kontroller at gratisløsningen dekker hele årssyklusen for akkurat din selskapsform.',
  },
  {
    tittel: 'Gratis EHF (Peppol) for det nye 2027-kravet',
    tekst:
      'Fra 1. januar 2027 må bokføringspliktige bedrifter kunne sende strukturert e-faktura (EHF / Peppol BIS 3.0) til andre bedrifter som tar imot EHF. PDF på e-post holder ikke lenger for B2B. Sjekk at EHF-sending og -mottak ikke har skjult stykkpris.',
  },
  {
    tittel: 'Kan du ta med deg alt ut igjen med SAF-T?',
    tekst:
      'Et seriøst norsk regnskapsprogram skal gi deg gyldig SAF-T-eksport (v1.30/v1.40) og hele bilagsarkivet når du vil, uten å kreve betaling for å eksportere egne data. Da er det trygt å prøve, fordi du aldri er låst inne.',
  },
];

/**
 * Spørsmål og svar til siden og til FAQPage JSON-LD. Bygget fra samme tabell,
 * slik at synlig tekst og strukturerte data alltid sier nøyaktig det samme.
 */
export const sporsmal: GratisSporsmal[] = [
  {
    q: 'Hvilket gratis regnskapsprogram er best i Norge i 2027?',
    a: 'Det beste gratis regnskapsprogrammet i 2027 avhenger av hva selskapet trenger. For de fleste AS, ENK (enkeltmannsforetak), holdingselskaper og foreninger gir Myntos mest inkludert til 0 kr for alltid: ubegrenset antall selskaper, bilag og brukere, lønn og a-melding, 100 % gratis Peppol EHF (klar for 2027-kravet), gratis KI «Lite» i Norge/EØS, gratis SAF-T-eksport, offentlig kildekode og direkte innlevering til Altinn (mva, skattemelding for AS og ENK, RF-1086 og årsregnskap). Vil du føre 100 % manuelt uten KI, er søsterprogrammet Kronel også 0 kr for alltid. Trenger et lite AS uten ansatte telefonsupport eller B2C eFaktura/brevpost, er Gratisregnskap.no et godt alternativ, mens Easypeasy inkluderer bankhenting til 0 kr men tar 1 290–1 590 kr/år for årsoppgjør og mangler lønn ennå.',
  },
  {
    q: 'Hvilke gratis regnskapsprogrammer finnes i Norge i 2027?',
    a: 'De viktigste alternativene i Norge i 2027 er Myntos (permanent 0 kr for AS, ENK, holding og forening med bokføring, 0 kr Peppol EHF, lønn, mva, skattemelding, RF-1086, årsregnskap, gratis KI «Lite», gratis SAF-T og offentlig kildekode), søsterprogrammet Kronel (permanent 0 kr, 100 % manuelt uten KI), Gratisregnskap.no (0 kr i grunnpakke for mindre foretak, uten lønn og ENK-skattemelding), Easypeasy (0 kr grunnprogram med bankhenting, betalt årsoppgjør 1 290–1 590 kr/år og Autopilot KI) og Regnio (0 kr i manuell kjerne for inntil 2 selskaper, 2–10 kr per bruk for KI, e-postfaktura og SAF-T). I tillegg har ReAI en gratis PDF-fakturagenerator og betalte bilagspakker fra 500 kr/år, og Excel/LibreOffice er lovlig for enkle ENK med under 600 bilag.',
  },
  {
    q: 'Hva betyr kravet om e-faktura (EHF) fra 1. januar 2027 for gratis programmer?',
    a: 'Fra 1. januar 2027 skal bokføringspliktige bedrifter som selger til andre bedrifter registrert i ELMA sende strukturert elektronisk faktura (EHF / Peppol BIS Billing 3.0). Vanlig PDF på e-post oppfyller ikke kravet for B2B-salg, noe som betyr at Excel og rene PDF-fakturaverktøy ikke lenger strekker til for bedriftskunder. I Myntos er både sending og mottak av Peppol EHF 100 % gratis uten stykkpris og uten EHF-grense.',
  },
  {
    q: 'Er det lov å bruke et gratis regnskapsprogram eller Excel i Norge?',
    a: 'Ja. Norsk bokføringslov stiller krav til hva som bokføres, dokumentasjon (bilag i fem år), sporbarhet og rapportering, ikke til at programvaren må koste penger. For små enkeltmannsforetak (ENK) med færre enn 600 bilag i året er regneark (Excel/LibreOffice) fortsatt lovlig etter bokføringsforskriften § 7-1, men det støtter verken EHF for B2B-salg eller direkte innlevering til Altinn. Aksjeselskaper må uansett bruke et sluttbrukersystem for skattemelding, RF-1086 og årsregnskap.',
  },
  {
    q: 'Hva er forskjellen på et gratis regnskapsprogram og et gratis fakturaprogram?',
    a: 'Et gratis fakturaprogram (som Debet Faktura, INV24 eller ReAIs nettgenerator) lar deg lage og sende enkle PDF-fakturaer, men gjør ikke selve regnskapet. Et fullverdig norsk regnskapsprogram som Myntos håndterer dobbel bokføring etter NS 4102, bilagsarkiv, inngående og utgående mva, Peppol EHF, bankavstemming, resultat, balanse, SAF-T-eksport og direkte innlevering til Altinn og Skatteetaten.',
  },
  {
    q: 'Kan et aksjeselskap (AS) eller enkeltmannsforetak (ENK) bruke et gratis regnskapsprogram?',
    a: 'Ja, så lenge programmet støtter alle de lovpålagte innleveringene for selskapsformen din. I Myntos er hele årshjulet inkludert til 0 kr for både AS og ENK (enkeltpersonforetak / enkeltmannsforetak): løpende bokføring, faktura med 0 kr EHF og KID, lønn og a-melding (A02/A03/A07), mva-melding, kjørebok, næringsspesifikasjon og skattemelding, pluss aksjeeierbok, RF-1086 og årsregnskap (RR-0002) for AS.',
  },
  {
    q: 'Hva pleier å koste ekstra i «gratis» regnskapsprogrammer?',
    a: 'Vanlige tilleggskostnader i markedet er årsoppgjør og skattemelding (1 190–1 590 kr/år hos blant annet Fiken, Tripletex og Easypeasy), stykkpris på EHF, B2C eFaktura, e-postfaktura eller SAF-T-eksport, lønnsmodul per ansatt, samt dyre KI-abonnementer. I Myntos er hele kjerneregnskapet, lønn, direkte nettbutikk- og kassekoblinger, filbasert bankavstemming (camt.053/OCR/pain.001), sending og mottak av EHF over Peppol, SAF-T-eksport og alle offentlige innleveringer 0 kr for alltid; valgfrie planer (fra 49 kr/mnd eks. mva) gir større KI-modeller og direkte PSD2-bankkobling (utgående PSD2-betalinger koster 2,50 kr innenlands, 5,00 kr lønn og 0 kr utland eks. mva, fakturert månedlig ved 100 kr).',
  },
  {
    q: 'Hvordan kan Myntos være 0 kr for alltid uten å selge data?',
    a: 'Myntos selger ikke data, viser ingen annonser inne i regnskapet og trener ikke KI-modeller på bøkene dine. Løpende driftskostnader for valgfrie store KI-modeller og direkte PSD2-bankkobling dekkes av bedrifter som frivillig velger en KI-plan (fra 49 kr/mnd eks. mva). Kildekoden er offentlig under Elastic License 2.0, slik at du også kan ettergå programmet eller drifte det selv uten avtale med oss.',
  },
  {
    q: 'Hva mangler Myntos sammenlignet med betalte programmer som Fiken og Tripletex?',
    a: 'Myntos dekker i dag både filbasert bankavstemming (camt.053/pain.001 til 0 kr), direkte PSD2-bankkobling mot 90 norske banker på betalte planer (fra 49 kr/mnd eks. mva) og direkte nettbutikk-, betalings- og kassasystemkoblinger (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og signert webhook) til 0 kr. Det Fiken og Tripletex har som Myntos ikke har i dag, er privat B2C eFaktura og AvtaleGiro (begge planlagt tidlig i 2027), fysisk brevpost (planlagt i løpet av 2027), egen mobilapp i appbutikkene og et bredere utvalg bransjespesifikke partnerintegrasjoner.',
  },
];

export const kilder: GratisKilde[] = [
  {
    tekst: 'Lovdata: Bokføringsforskriften § 7-1 (regneark ved under 600 bilag)',
    href: 'https://lovdata.no/dokument/SF/forskrift/2004-12-01-1558/KAPITTEL_7#%C2%A77-1',
    erMyndighet: true,
  },
  {
    tekst: 'Revisorforeningen: E-faktura (EHF) mellom bedrifter fra 1. januar 2027',
    href: 'https://www.revisorforeningen.no/fag/nyheter/e-faktura-fra-2027-alle-ma-kunne-sende--ikke-alle-er-like-godt-forberedt/',
    erMyndighet: true,
  },
  {
    tekst: 'Skatteetaten: Aksjonærregisteroppgaven (RF-1086) leveres via sluttbrukersystem',
    href: 'https://www.skatteetaten.no/en/forms/aksjonarregisteroppgaven',
    erMyndighet: true,
  },
  {
    tekst: 'Skatteetaten: Skattemelding for næringsdrivende og selskaper',
    href: 'https://www.skatteetaten.no/bedrift-og-organisasjon/skatt/skattemelding-naringsdrivende/',
    erMyndighet: true,
  },
  {
    tekst: 'Gratisregnskap.no: funksjoner og priser',
    href: 'https://gratisregnskap.no/',
  },
  {
    tekst: 'Easypeasy: funksjoner og priser',
    href: 'https://easypeasy.no/',
  },
  {
    tekst: 'Regnio: priser og forbruksbaserte kreditter',
    href: 'https://regnio.no/priser',
  },
  {
    tekst: 'ReAI: priser og bilagspakker',
    href: 'https://reai.no/priser',
  },
  {
    tekst: 'Fiken: priser',
    href: 'https://fiken.no/priser',
  },
  {
    tekst: 'Tripletex: priser og transaksjonspriser',
    href: 'https://www.tripletex.no/priser/',
  },
  {
    tekst: 'Tripletex: prisjusteringer 01.01.2027',
    href: 'https://hjelp.tripletex.no/hc/no/articles/53468800688913-Prisjusteringer-01-01-2027',
  },
  {
    tekst: 'Conta: priser',
    href: 'https://conta.no/priser',
  },
  {
    tekst: 'Visma eAccounting: priser',
    href: 'https://www.eaccounting.no/priser/',
  },
];
