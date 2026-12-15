/**
 * Sammenligninger: Myntos side om side med et annet regnskapsprogram.
 *
 * For den som har søkt etter et alternativ til programmet de har, og vil vite
 * hva de bytter til og hva de mister. Sidene står eller faller på at de er
 * riktige, så hver pris er hentet fra programmets egen prisside på datoen i
 * `SJEKKET`, med kilden nederst på siden, og alt Myntos ikke gjør ennå står like
 * tydelig som det Myntos gjør. En sammenligning som bare viser fordelene, leses
 * som reklame av folk og gjengis feil av KI-assistenter.
 *
 * Det Myntos ikke gjør, er det samme som `notYet` på /funksjoner/. Blir noe av
 * det bygget, endres det her også, ellers sier de to sidene forskjellige ting.
 *
 * Konkurrentenes priser endrer seg. Kontroller dem mot kildene og flytt
 * `SJEKKET` når de er sett over; en side med en gammel dato sier selv hvor
 * gammel den er. Bygget fra docs/FEATURES.md, «Price points», og prissidene.
 */

/**
 * ISO-dato for når konkurrentenes priser sist ble kontrollert mot programmenes
 * egne prissider og tilgjengelig dokumentasjon. Alle sju sammenligningene
 * (Fiken, Tripletex, Conta, PowerOffice Go, Visma eAccounting,
 * Gratisregnskap.no og Regnio) ble kontrollert på datoen under.
 */
export const SJEKKET = '2026-12-14';

export interface Kilde {
  tekst: string;
  href: string;
}

/** En rad i pristabellen: hva det gjelder, hva Myntos tar, hva det andre programmet tar. */
export interface Rad {
  hva: string;
  myntos: string;
  dem: string;
}

export interface Sammenligning {
  /** URL-biten: /sammenlign/fiken/ */
  slug: string;
  /** Programmets navn, brukt i løpende tekst. */
  navn: string;
  /** Sidens <title>, uten « | Myntos». */
  tittel: string;
  /** Meta description, høyst 170 tegn (pnpm check:seo). */
  beskrivelse: string;
  ingress: string;
  /** En kort linje på oversiktssiden. */
  kortTekst: string;
  priser: Rad[];
  /** Hva et lite aksjeselskap betaler i året, regnet ut fra radene over. */
  regnestykke: { dem: string; myntos: string };
  /** Det programmet har som Myntos ikke har ennå. */
  demForan: string[];
  /** Det som er annerledes i Myntos, utover det som gjelder alle sammenligningene. */
  myntosAnnerledes: string[];
  /** Når Myntos passer. */
  velgMyntos: string[];
  /** Når det andre programmet passer bedre. */
  velgDem: string[];
  /** Flytteguiden for programmet, under /kom-i-gang/. */
  flytteguide: string;
  kilder: Kilde[];
}

/** Det som skiller Myntos fra alle programmene her, samlet på ett sted. */
export const myntosFelles: string[] = [
  'Regnskapet er gratis for alltid, også lønn med a-melding, timer, prosjekter, reiseregning, skattemelding (AS og ENK), aksjonærregisteroppgave, årsregnskap og alt som kommer senere',
  'Offentlig kildekode: du kan lese hvordan tallene blir til, og drifte Myntos selv',
  'KI-en som leser bilagene, er med uten tillegg, kjører i EØS, lagrer ingenting og kan slås av for hele selskapet',
  'Hele API-et uten tillegg i prisen, også for ChatGPT, Claude eller en modell du kjører selv',
];

/** Lovkildene sidene bygger på, felles for alle sammenligningene. */
export const lovkilder: Kilde[] = [
  {
    tekst: 'Skatteetaten: aksjonærregisteroppgaven sendes fra et sluttbrukersystem fra juni 2026',
    href: 'https://www.skatteetaten.no/en/forms/aksjonarregisteroppgaven',
  },
  {
    tekst: 'Revisorforeningen: e-faktura mellom bedrifter fra 1. januar 2027',
    href: 'https://www.revisorforeningen.no/fag/nyheter/e-faktura-fra-2027-alle-ma-kunne-sende--ikke-alle-er-like-godt-forberedt/',
  },
];

export const sammenligninger: Sammenligning[] = [
  {
    slug: 'fiken',
    navn: 'Fiken',
    tittel: 'Myntos eller Fiken? Pris og funksjoner sammenlignet',
    beskrivelse:
      'Myntos og Fiken side om side: hva det koster i året, hva Fiken har som Myntos ikke har ennå, og hva som er annerledes. Prisene er fra Fikens egen prisside.',
    ingress:
      'Fiken og Myntos er laget for de samme selskapene: små bedrifter som fører regnskapet selv. Her er forskjellene, med prisene fra Fikens egen prisside og det Myntos ikke gjør ennå, så du kan velge med åpne øyne.',
    kortTekst: 'Ett abonnement til 219 kr i måneden, med tillegg for bank, lønn og årsoppgjør.',
    priser: [
      { hva: 'Abonnement', myntos: '0 kr, for alltid', dem: '219 kr/mnd, ingen bindingstid' },
      { hva: 'Prøveperiode', myntos: 'Trengs ikke', dem: '30 dager gratis' },
      { hva: 'Brukere', myntos: 'Så mange du vil, 0 kr', dem: 'Så mange du vil, 0 kr' },
      {
        hva: 'Skattemelding og årsoppgjør for aksjeselskap',
        myntos: '0 kr, med årsregnskap og aksjonærregisteroppgave',
        dem: '1 590 kr/år, med årsregnskap og aksjonærregisteroppgave',
      },
      { hva: 'Skattemelding for enkeltpersonforetak', myntos: '0 kr', dem: '1 290 kr/år' },
      { hva: 'Bank', myntos: 'camt.053/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd', dem: 'Bankkobling, 69 kr/mnd' },
      { hva: 'KID på fakturaen', myntos: '0 kr', dem: '69 kr/mnd' },
      { hva: 'EHF (sende og motta)', myntos: 'Inkludert, 0 kr', dem: 'Inkludert' },
      { hva: 'Lønn og a-melding', myntos: 'Inkludert, 0 kr (uansett antall ansatte)', dem: '69 kr per bruker/mnd' },
      { hva: 'API og egne integrasjoner', myntos: '0 kr, også for KI-assistenter', dem: '99 kr/mnd' },
    ],
    regnestykke: {
      dem: 'Et aksjeselskap uten ansatte som leverer skattemeldingen fra Fiken, betaler 4 218 kr i året (219 kr × 12 + 1 590 kr), og 5 046 kr med bankkobling. Med en ansatt på lønn kommer 828 kr i året i tillegg. Alle Fikens priser er uten mva.',
      myntos:
        'I Myntos koster kjerneregnskapet 0 kr (med camt.053/pain.001, lønn, a-melding, timelister, prosjekter, reiseregninger, HR, skattemelding for AS og ENK, RF-1086 og årsregnskap RR-0002), eller 588 kr/år eks. mva (KI Start, 49 kr/mnd) hvis du ønsker direkte PSD2-bankkobling.',
    },
    demForan: [
      'Direkte bankavtale per bank uten 180-dagers PSD2-samtykke, samt utsendelse av B2C eFaktura',
      'Egen mobilapp for bilag og timeføring (Myntos er en nettapp som virker i mobilnettleseren)',
      'Lengre fartstid i markedet og større utvalg ferdige tredjepartsintegrasjoner',
    ],
    myntosAnnerledes: [
      'Lønn med a-melding, timelister, prosjekter, reiseregninger, HR og KID på faktura er inkludert til 0 kr, uten månedspris per ansatt eller tilleggspakker',
    ],
    velgMyntos: [
      'du driver aksjeselskap eller enkeltpersonforetak og vil ha regnskap, lønn med a-melding, timer, prosjekter og reiseregning til 0 kr',
      'du vil levere skattemelding (AS eller ENK), aksjonærregisteroppgave og årsregnskap uten å betale for det',
      'du vil kunne lese koden som fører regnskapet ditt, eller drifte det selv',
      'du vil bruke hele API-et eller din egen KI-assistent i regnskapet uten et tillegg i prisen',
    ],
    velgDem: [
      'du ønsker ferdige integrasjoner mot nettbutikk/kassasystem eller B2C eFaktura ut av boksen',
      'du foretrekker en egen mobilapp og et etablert økosystem av tredjepartsintegrasjoner',
    ],
    flytteguide: '/kom-i-gang/fiken/',
    kilder: [{ tekst: 'Fiken: priser', href: 'https://fiken.no/priser' }],
  },
  {
    slug: 'tripletex',
    navn: 'Tripletex',
    tittel: 'Myntos eller Tripletex? Pris og funksjoner sammenlignet',
    beskrivelse:
      'Myntos og Tripletex side om side: pakker, bilagsgrense, årsoppgjør og transaksjonspriser, hva Tripletex har som Myntos ikke har ennå, og hva som er annerledes.',
    ingress:
      'Tripletex har pakker med lønn, prosjekt, lager og egne bransjeløsninger. Myntos er laget for den lille bedriften som fører regnskapet selv. Her er forskjellene, med prisene fra Tripletex sine egne sider og det Myntos ikke gjør ennå.',
    kortTekst: 'Pakker fra 199 til 649 kr i måneden, 500 bilag i året, og pris per transaksjon.',
    priser: [
      {
        hva: 'Abonnement',
        myntos: '0 kr, for alltid',
        dem: 'Basis fra 199 kr/mnd, Smart fra 299, Pro fra 479, Komplett fra 649',
      },
      {
        hva: 'Bilag',
        myntos: 'Så mange du vil',
        dem: '500 i året inkludert, deretter fra 210 kr/mnd',
      },
      {
        hva: 'Skattemelding og årsoppgjør for aksjeselskap',
        myntos: '0 kr, med årsregnskap og aksjonærregisteroppgave',
        dem: 'Årsoppgjøret, 990 kr/år, med årsregnskap og aksjonærregisteroppgave',
      },
      {
        hva: 'Skattemelding for enkeltpersonforetak',
        myntos: '0 kr',
        dem: 'Med i årsoppgjøret, 990 kr/år',
      },
      {
        hva: 'Bank',
        myntos: 'camt.053/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd (0 kr per betaling)',
        dem: 'Bankintegrasjon 49 kr/mnd, og 4 kr per betaling fra programmet',
      },
      { hva: 'Innbetaling med KID', myntos: 'KID på fakturaen, 0 kr', dem: '4 kr per innbetaling' },
      { hva: 'EHF (sende og motta)', myntos: 'Inkludert, 0 kr', dem: '5 kr per faktura, sendt eller mottatt' },
      {
        hva: 'Lønn og a-melding',
        myntos: 'Inkludert, 0 kr (uansett antall ansatte)',
        dem: 'En bruker med i Pro og Komplett, ellers 65 kr per bruker/mnd',
      },
      {
        hva: 'Integrasjoner',
        myntos: '0 kr, også for KI-assistenter',
        dem: '129 kr/mnd, med i Pro og Komplett',
      },
    ],
    regnestykke: {
      dem: 'Et aksjeselskap uten ansatte på Basis, med årsoppgjøret, betaler 3 378 kr i året (199 kr × 12 + 990 kr), og 3 966 kr med bankintegrasjon, før transaksjonspriser, lønn (65 kr per bruker/mnd) og bilag utover 500. Alle Tripletex sine priser er uten mva.',
      myntos:
        'I Myntos koster det samme 0 kr, inkludert lønn med a-melding, timer, prosjekter, reiseregninger, lager, attestering, skattemelding for AS og ENK, aksjonærregisteroppgaven (RF-1086) og årsregnskapet (RR-0002) til Regnskapsregisteret.',
    },
    demForan: [
      'Utsendelse av B2C eFaktura, AvtaleGiro og brevpost',
      'Egen mobilapp for timeføring, utlegg og godkjenning',
      'Spesialiserte bransjeløsninger (f.eks. elektro og VVS) og et stort økosystem av ferdige partnerintegrasjoner',
    ],
    myntosAnnerledes: [
      'Ingen grense for antall bilag, ingen pris per transaksjon og ingen tillegg per ansatt på lønn',
      'Lønn med a-melding, timelister, prosjekter, reiseregninger, lager og attestering er med i samme 0 kr-løsning',
    ],
    velgMyntos: [
      'du vil ha regnskap, lønn med a-melding, timer, prosjekter, reiseregning, lager og attestering samlet til 0 kr',
      'du vil levere skattemelding (AS eller ENK), aksjonærregisteroppgave og årsregnskap uten å betale for årsoppgjøret',
      'du vil slippe å følge med på bilagsgrenser, pakkenivåer og transaksjonspriser',
      'du vil kunne lese koden som fører regnskapet ditt, eller drifte det selv',
    ],
    velgDem: [
      'du trenger bransjespesifikke moduler for eksempelvis elektro eller VVS',
      'du er avhengig av ferdige partnerintegrasjoner, B2C eFaktura eller en egen mobilapp fra Tripletex',
    ],
    flytteguide: '/kom-i-gang/tripletex/',
    kilder: [
      { tekst: 'Tripletex: priser', href: 'https://www.tripletex.no/priser/' },
      { tekst: 'Tripletex: transaksjonspriser', href: 'https://www.tripletex.no/transaksjonspriser/' },
      { tekst: 'Tripletex: årsoppgjør', href: 'https://www.tripletex.no/arsoppgjor/' },
    ],
  },
  {
    slug: 'conta',
    navn: 'Conta',
    tittel: 'Myntos eller Conta? Pris og funksjoner sammenlignet',
    beskrivelse:
      'Myntos og Conta side om side: pakkepriser, EHF, lønn, bank og årsoppgjør, hva Conta har som Myntos ikke har ennå, og hva som er annerledes.',
    ingress:
      'Conta er et populært valg for små bedrifter som vil fakturere og føre regnskap selv. Her er forskjellene mellom Conta og Myntos, med prisene fra Contas egne sider og det Myntos ikke gjør ennå.',
    kortTekst: 'Standard til 209 kr/mnd eller Smart til 339 kr/mnd, med tillegg for bank, lønn og årsoppgjør.',
    priser: [
      { hva: 'Abonnement', myntos: '0 kr, for alltid', dem: 'Standard 209 kr/mnd, Smart 339 kr/mnd (ved årlig fakturering)' },
      { hva: 'Bilag', myntos: 'Så mange du vil, 0 kr', dem: 'Ubegrenset inkludert' },
      {
        hva: 'Skattemelding og årsoppgjør for AS',
        myntos: '0 kr, med årsregnskap og aksjonærregisteroppgave',
        dem: '1 499 kr/år (aksjonærregisteroppgave er 0 kr)',
      },
      { hva: 'Skattemelding for ENK', myntos: '0 kr', dem: '1 290 kr/år' },
      { hva: 'Bank', myntos: 'camt.053/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd', dem: 'Bankintegrasjon 79 kr/mnd' },
      { hva: 'EHF (sende og motta)', myntos: 'Inkludert, 0 kr', dem: 'Fra 3,38 kr/stk i Standard; inkludert i Smart' },
      { hva: 'KID på fakturaen', myntos: '0 kr', dem: 'Inkludert i Smart (ikke i Standard)' },
      { hva: 'Lønn og a-melding', myntos: 'Inkludert, 0 kr (uansett antall ansatte)', dem: '49 kr per ansatt/mnd' },
      { hva: 'Timeregistrering', myntos: 'Inkludert, 0 kr', dem: '79 kr per bruker/mnd' },
    ],
    regnestykke: {
      dem: 'Et lite aksjeselskap uten ansatte på Conta Standard med årsoppgjør betaler 4 007 kr i året (209 kr × 12 + 1 499 kr), og 4 955 kr med bankintegrasjon. På Smart-pakken med bank og årsoppgjør blir summen 6 515 kr i året, før lønn og timeregistrering. Priser er eks. mva.',
      myntos:
        'I Myntos koster det samme 0 kr, inkludert EHF, KID, lønn med a-melding, timelister, tilbud, skattemelding for AS og ENK, RF-1086 og årsregnskap (RR-0002).',
    },
    demForan: [
      'Utsendelse av B2C eFaktura og fysisk brevpost',
      'Egen mobilapp og chat-/telefonsupport i Smart-pakken',
      'Lang fartstid i det norske småbedriftsmarkedet og stort økosystem av tjenester',
    ],
    myntosAnnerledes: [
      'Ingen pakkenivåer for å få KID, prosjekter, avdelinger, timelister, tilbud eller ubegrenset antall selskaper på samme konto',
      'Årsoppgjør for både AS og ENK samt lønn og a-melding koster 0 kr',
    ],
    velgMyntos: [
      'du vil ha regnskap, KID, EHF, lønn, timelister og årsoppgjør (AS eller ENK) til 0 kr for alltid',
      'du vil ha offentlig kildekode, åpent API og innebygd KI som kjører i Norge og EU uten modelltrening',
      'du styrer flere selskaper og vil samle dem gratis på samme konto',
    ],
    velgDem: [
      'du sender B2C eFaktura eller fysisk brevpost til privatkunder',
      'du ønsker telefon- og chatsupport og en ferdig mobilapp fra en etablert aktør',
    ],
    flytteguide: '/kom-i-gang/conta/',
    kilder: [
      { tekst: 'Conta: priser', href: 'https://conta.no/priser' },
      { tekst: 'Conta: årsoppgjør', href: 'https://www.conta.no/regnskap/arsoppgjor' },
    ],
  },
  {
    slug: 'poweroffice-go',
    navn: 'PowerOffice Go',
    tittel: 'Myntos eller PowerOffice Go? Pris og funksjoner',
    beskrivelse:
      'Myntos og PowerOffice Go sammenlignet: månedspris, bilagsgebyr, lønn, bank og årsoppgjør, pluss hva PowerOffice Go har som Myntos ikke har ennå.',
    ingress:
      'PowerOffice Go er standardverktøyet hos mange norske regnskapsbyråer og voksende selskaper. Her er forskjellene mot Myntos i prismodell, integrasjoner og årsoppgjør.',
    kortTekst: 'Fra 425 kr/mnd pluss bilagspriser (eller Mikro/Nano-pakker), sterkt byråøkosystem.',
    priser: [
      { hva: 'Grunnpris', myntos: '0 kr, for alltid', dem: 'Ca. 425 kr/mnd + transaksjonspriser (egne Mikro/Nano-pakker for svært små foretak)' },
      { hva: 'Bilag og faktura', myntos: 'Ubegrenset, 0 kr', dem: 'Stykkpris per bilag og faktura i standardplanen' },
      { hva: 'Brukere', myntos: 'Ubegrenset, 0 kr', dem: 'Ubegrenset inkludert' },
      { hva: 'Bank og AutoPay', myntos: 'camt.053/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd', dem: 'Direkte bankkobling og AutoPay inkludert' },
      { hva: 'Lønn og a-melding', myntos: 'Inkludert, 0 kr', dem: 'Tilleggsmodul med fastpris og pris per ansatt/lønnskjøring' },
      {
        hva: 'Årsoppgjør for AS',
        myntos: '0 kr i dag (skattemelding, RF-1086 og RR-0002)',
        dem: 'Innebygd årsoppgjør rulles ut desember 2026 / januar 2027 (RF-1086 for 2026 er 0 kr)',
      },
      { hva: 'API og KI-agenter', myntos: '0 kr, med OpenAPI 3.1 og MCP', dem: 'Stort partnerøkosystem via integrasjoner' },
    ],
    regnestykke: {
      dem: 'Med standardplanen (ca. 425 kr/mnd) betaler et selskap over 5 100 kr i året i fast grunnpris eks. mva, før bilagsgebyrer og lønnsmodul. Mindre foretak på Mikro/Nano-pakker ligger lavere, typisk rundt 1 200–2 500 kr/år med bilagstak.',
      myntos:
        'I Myntos koster regnskapet, lønn, timelister, byråoversikt og alle lovpålagte innleveringer 0 kr uansett antall bilag og brukere.',
    },
    demForan: [
      'Innebygd AutoPay-remittering med direkte bankavtale og bred støtte for storbedrifter',
      'Bransjeledende utbredelse blant norske regnskapsbyråer og svært mange tredjepartsintegrasjoner',
      'Moden mobilapp for bilag, utlegg, timer og attestering',
    ],
    myntosAnnerledes: [
      '0 kr uansett bilagsvolum, uten stykkpris per faktura eller bilag',
      'Innebygd årsoppgjør for både AS og ENK, pluss offentlig kildekode og eget API uten partneravtale',
    ],
    velgMyntos: [
      'du fører regnskapet selv (eller med egen regnskapsfører) og vil slippe faste månedspriser og bilagsgebyrer',
      'du vil levere skattemelding (AS og ENK), RF-1086 og årsregnskap gratis fra samme system',
      'du ønsker innsyn i kildekoden, selvdrift eller tilgang til hele API-et for egne agenter',
    ],
    velgDem: [
      'regnskapsbyrået ditt allerede jobber i PowerOffice Go og forventer samarbeid der',
      'du trenger AutoPay, ferdige kassasystem-/nettbutikkoblinger eller en moden mobilapp i stor skala',
    ],
    flytteguide: '/kom-i-gang/poweroffice-go/',
    kilder: [
      { tekst: 'PowerOffice: priser', href: 'https://poweroffice.no/priser' },
      { tekst: 'PowerOffice: årsoppgjør', href: 'https://poweroffice.no/arsoppgjor' },
    ],
  },
  {
    slug: 'visma-eaccounting',
    navn: 'Visma eAccounting',
    tittel: 'Myntos eller Visma eAccounting? Pris og funksjoner',
    beskrivelse:
      'Myntos og Visma eAccounting side om side: bindingstid, bilagsgrense, bank, EHF og årsoppgjør, og hva hvert program passer best for.',
    ingress:
      'Visma eAccounting (del av Visma/Spiris) er et av de mest utbredte systemene i Norden, med oppstartspakke for faktura og pakker med 12 måneders bindingstid. Her er tallene side om side med Myntos.',
    kortTekst: 'Start 159 kr/mnd (250 bilag/år) eller Smart 279 kr/mnd, med 12 mnd bindingstid og tillegg for bank og årsoppgjør.',
    priser: [
      { hva: 'Abonnement', myntos: '0 kr, ingen bindingstid', dem: 'Start 159 kr/mnd, Smart 279 kr/mnd (12 mnd binding og forhåndsfakturering)' },
      { hva: 'Ren fakturapakke', myntos: 'Fullt regnskap og faktura, 0 kr alltid', dem: '0 kr første 12 mnd, deretter 119 kr/mnd (uten regnskap)' },
      { hva: 'Bilag', myntos: 'Ubegrenset, 0 kr', dem: '250 bilag/år i Start; ubegrenset i Smart' },
      { hva: 'Brukere', myntos: 'Ubegrenset, 0 kr', dem: 'Ekstra bruker 89 kr/mnd' },
      { hva: 'Årsoppgjør (AS eller ENK)', myntos: '0 kr', dem: '109 kr/mnd som tilleggsmodul (1 308 kr/år)' },
      { hva: 'Bank og integrasjoner', myntos: 'camt.053/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd', dem: '129 kr/mnd' },
      { hva: 'EHF (sende og motta)', myntos: 'Inkludert, 0 kr', dem: '4 kr per sendt/mottatt EHF' },
      { hva: 'Tilbud, ordre og lager', myntos: 'Inkludert, 0 kr', dem: 'Tilbud/ordre 119 kr/mnd; lager 149 kr/mnd' },
    ],
    regnestykke: {
      dem: 'Et aksjeselskap på Smart (279 kr/mnd) med bankintegrasjon (129 kr/mnd) og årsoppgjør (109 kr/mnd) betaler 6 204 kr i året eks. mva, før ekstra brukere (89 kr/mnd), lønnsslipper og 4 kr per EHF. På Start med 250 bilag og årsoppgjør blir summen 3 216 kr/år uten bankkobling.',
      myntos:
        'I Myntos koster hele regnskapet med ubegrenset antall brukere og bilag, tilbud, lager, lønn og årsoppgjør 0 kr uten bindingstid.',
    },
    demForan: [
      'Utsendelse av B2C eFaktura, AvtaleGiro og brevpost',
      'Egen mobilapp og bred støtte i Visma/Spiris-økosystemet med mange ferdige partnerintegrasjoner',
      'Etablert kundestøtte og bred kjennskap blant norske regnskapsførere',
    ],
    myntosAnnerledes: [
      'Ingen 12 måneders bindingstid, ingen forhåndsfakturering og ingen ekstra kostnad per bruker',
      'Tilbud, lager, lønn, prosjekter, EHF over Peppol og årsoppgjør er inkludert til 0 kr',
    ],
    velgMyntos: [
      'du vil unngå bindingstid, bilagsgrenser og mange månedlige tilleggsmoduler',
      'du har flere brukere eller selskaper og vil ha alt samlet til 0 kr',
      'du vil ha offentlig kildekode, lagring i EØS og åpent API',
    ],
    velgDem: [
      'du vil ha en ferdig kobling mot Visma-økosystemet eller utsendelse av B2C eFaktura',
      'du foretrekker en tradisjonell nordisk programvareleverandør med egen mobilapp',
    ],
    flytteguide: '/kom-i-gang/annet-program/',
    kilder: [
      { tekst: 'Visma eAccounting: priser', href: 'https://www.eaccounting.no/priser/' },
      { tekst: 'Visma eAccounting: årsoppgjør', href: 'https://www.eaccounting.no/funksjoner/arsoppgjor/' },
    ],
  },
  {
    slug: 'gratisregnskap',
    navn: 'Gratisregnskap.no',
    tittel: 'Myntos eller Gratisregnskap.no? Gratis regnskap',
    beskrivelse:
      'To gratis norske regnskapsprogrammer side om side: Myntos og Gratisregnskap.no sammenlignet på pris, lønn, ENK, AS, EHF, support og kildekode.',
    ingress:
      'Myntos og Gratisregnskap.no er to av svært få norske regnskapsprogrammer som er permanent gratis i grunnpakken. Her er en ærlig sammenligning av styrkene og manglene i begge.',
    kortTekst: 'Permanent gratis grunnpakke med norsk datasenter og telefonsupport, men uten lønn og ENK-skattemelding.',
    priser: [
      { hva: 'Grunnpakke regnskap', myntos: '0 kr, for alltid', dem: '0 kr i grunnpakken' },
      { hva: 'EHF over Peppol', myntos: '0 kr (sending og mottak)', dem: '0 kr (EDI over Peppol)' },
      { hva: 'B2C eFaktura, AvtaleGiro, Digipost', myntos: 'Ikke bygget ennå', dem: '5 kr/stk (brevpost 12 kr/stk)' },
      { hva: 'Mva-melding og AS-årsoppgjør', myntos: '0 kr (mva, skattemelding, RF-1086, RR-0002)', dem: '0 kr (mva, AS-skattemelding, RF-1086, RR-0002)' },
      { hva: 'Skattemelding for ENK', myntos: '0 kr, innebygd', dem: 'Ikke tilgjengelig foreløpig' },
      { hva: 'Lønn, a-melding og timelister', myntos: 'Inkludert, 0 kr', dem: 'Ikke tilgjengelig foreløpig' },
      { hva: 'Bankavstemming', myntos: 'camt.053 og pain.001 (0 kr), pluss direkte PSD2 fra 49 kr/mnd', dem: 'Filbasert bankavstemming (ikke Open Banking)' },
      { hva: 'Kildekode og API', myntos: 'Offentlig kildekode (selvdrift mulig) og åpent REST-API/MCP', dem: 'Lukket kildekode' },
    ],
    regnestykke: {
      dem: 'For et lite AS uten ansatte som bare sender faktura på e-post eller EHF, er Gratisregnskap.no 0 kr i året. Sender du B2C eFaktura, AvtaleGiro, Digipost eller brev, betaler du 5–12 kr per sending.',
      myntos:
        'Myntos er også 0 kr i året for både AS og ENK, og dekker i tillegg lønn med a-melding, timelister, prosjekter, reiseregninger og ENK-skattemelding uten tillegg. Valgfrie KI-planer starter på 49 kr/mnd eks. mva for større KI-modeller.',
    },
    demForan: [
      'Kundestøtte på både telefon og e-post fra norsk leverandør',
      'Støtte for utsendelse av B2C eFaktura, AvtaleGiro, Digipost og fysisk brevpost',
      'Drift i norske datasentre (Myntos lagrer data i EU/EØS med KI i Norge og EU)',
    ],
    myntosAnnerledes: [
      'Komplett lønnssystem med a-melding (A02/A03/A07), timelister, prosjekter, reiseregning og HR inkludert til 0 kr',
      'Skattemelding med næringsspesifikasjon for både ENK og AS til 0 kr',
      'Offentlig kildekode (Elastic License 2.0) med mulighet for selvdrift, samt åpent REST-API og MCP for KI-agenter',
    ],
    velgMyntos: [
      'du driver ENK eller et AS som trenger lønn, a-melding, timelister, prosjekter eller reiseregninger til 0 kr',
      'du vil kunne lese kildekoden, drifte systemet selv eller koble til egne verktøy via åpent API',
      'du vil velge fritt mellom innebygd KI i Myntos eller helt manuell føring i søsterprogrammet Kronel',
    ],
    velgDem: [
      'du driver et lite AS uten ansatte og ønsker telefonsupport fra leverandøren',
      'du sender mange B2C eFakturaer, AvtaleGiro, Digipost eller fysiske brev til privatkunder',
    ],
    flytteguide: '/kom-i-gang/annet-program/',
    kilder: [
      { tekst: 'Gratisregnskap.no: funksjoner og priser', href: 'https://gratisregnskap.no/' },
    ],
  },
  {
    slug: 'regnio',
    navn: 'Regnio',
    tittel: 'Myntos eller Regnio? Gratis regnskap sammenlignet',
    beskrivelse:
      'Myntos og Regnio side om side: priser, KI-kreditter, antall selskaper, EHF, SAF-T-eksport, klinikkmodul og kildekode for AS og ENK.',
    ingress:
      'Både Myntos og Regnio markedsfører seg som gratis norske regnskapsprogrammer for AS og ENK uten månedlig abonnement. Forskjellen ligger i hva som koster stykkpris per bruk, hvordan innleveringer og EHF håndteres, og om kildekoden er offentlig.',
    kortTekst:
      '0 kr i manuell kjerne for inntil 2 selskaper, med 2–10 kr per bruk for KI-bilag, e-postfaktura og SAF-T.',
    priser: [
      { hva: 'Grunnpakke regnskap', myntos: '0 kr, for alltid', dem: '0 kr/mnd for manuelt kjerneregnskap' },
      { hva: 'Antall selskaper inkludert', myntos: 'Ubegrenset, 0 kr', dem: '2 selskaper gratis, deretter 10 kr engangs per ekstra selskap' },
      { hva: 'KI-bilagstolkning', myntos: '0 kr ubegrenset («Lite» i Norge/EØS); valgfrie planer fra 49 kr/mnd', dem: '2,50 kr per bilag (30 kr startkreditt inkludert)' },
      { hva: 'Bankavstemming', myntos: 'camt.053/OCR/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd', dem: 'Manuell gratis; KI-bankavstemming 5 kr per kjøring' },
      { hva: 'Faktura på e-post og EHF', myntos: '0 kr e-post og 0 kr Peppol EHF', dem: 'PDF-nedlasting gratis; e-postutsendelse 2 kr per faktura' },
      { hva: 'SAF-T-eksport (XML)', myntos: '0 kr, ubegrenset', dem: '10 kr per SAF-T-fil' },
      { hva: 'Skatt, mva, RF-1086 og årsregnskap', myntos: '0 kr direkte via Altinn (mva, AS/ENK skattemelding, RF-1086, RR-0002, a-melding)', dem: 'Mva-beregning, Altinn-oppstilling, lønn og årsoppgjør i grunnpakken' },
      { hva: 'Kildekode og API', myntos: 'Offentlig kildekode (ELv2, selvdrift mulig) og åpent REST-API (0 kr)', dem: 'Lukket kildekode; aktivering av AI-agent 10 kr per selskap' },
    ],
    regnestykke: {
      dem: 'For et selskap med 300 bilag, 12 bankavstemminger, 60 sendte e-postfakturaer og 1 SAF-T-eksport i året blir forbrukskostnaden i Regnio rundt 940 kr/år etter at startkreditten på 30 kr er brukt (eller 0 kr hvis alt føres 100 % manuelt uten KI, e-postutsendelse og SAF-T).',
      myntos:
        'I Myntos koster alle 300 bilag med KI «Lite», ubegrenset antall selskaper, filbasert bankavstemming, Peppol EHF, e-postutsendelse, SAF-T-eksport og alle Altinn-innleveringer 0 kr i året.',
    },
    demForan: [
      'Egen bransjemodul for klinikker og helseaktører (Regnio Helse med timebestilling, Helfo-oppgjør, terminaloppgjør og behandlerlønn)',
      'Forbruksbasert betaling uten fast månedsplan hvis du bare trenger sporadiske KI-kjøringer på toppmodeller',
    ],
    myntosAnnerledes: [
      'Innebygd KI «Lite» for bilagstolkning, e-postutsendelse, Peppol EHF, ubegrenset antall selskaper og SAF-T-eksport er 0 kr uten stykkpris',
      'Offentlig kildekode (Elastic License 2.0) som kan ettergås og driftes på egen server, samt fullt åpent REST-API og webhooks uten aktiveringsgebyr',
      'Direkte PSD2-bankkobling mot 90 norske banker med sanntidssaldo og BankID-betalinger på valgfrie planer fra 49 kr/mnd eks. mva',
    ],
    velgMyntos: [
      'du vil ha 0 kr på KI-bilagstolkning, Peppol EHF, SAF-T-eksport og ubegrenset antall selskaper uten mikrotransaksjoner',
      'du vil ha direkte Altinn-innlevering for AS eller ENK kombinert med offentlig kildekode og åpent API',
      'du driver et regnskapsbyrå eller har flere selskaper og vil slippe stykkpriser per bilag og selskap',
    ],
    velgDem: [
      'du driver en helseklinikk (fysioterapeut, kiropraktor, psykolog, tannlege eller fastlege) og trenger innebygd Helfo-oppgjør og pasientbooking',
      'du foretrekker en ren forhåndsbetalt saldo for sporadisk bruk i stedet for en fast månedlig KI-plan',
    ],
    flytteguide: '/kom-i-gang/annet-program/',
    kilder: [
      { tekst: 'Regnio: priser og forbruksbaserte kreditter', href: 'https://regnio.no/priser' },
      { tekst: 'Regnio: funksjoner og Regnio Helse', href: 'https://regnio.no/' },
    ],
  },
];
