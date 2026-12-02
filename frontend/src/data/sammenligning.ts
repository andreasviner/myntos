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
 * egne prissider. Myntos-kolonnen og gap-listene ble oppdatert 2026-11-30 etter
 * at lønn med a-melding, timelister, prosjekter, reiseregninger, HR, lager,
 * attestering, innbetaling mot faktura, aksjonærregisteroppgave (RF-1086),
 * årsregnskap (RR-0002) og ENK-skattemelding ble bygget; konkurrentenes priser
 * er uendret fra datoen under.
 */
export const SJEKKET = '2026-10-22';

export interface Kilde {
  tekst: string;
  href: string;
}

/** Én rad i pristabellen: hva det gjelder, hva Myntos tar, hva det andre programmet tar. */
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
  /** Én linje på oversiktssiden. */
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
      { hva: 'Bank', myntos: 'Kontoutskrift (camt.053) og betalingsfil (pain.001), 0 kr', dem: 'Bankkobling, 69 kr/mnd' },
      { hva: 'KID på fakturaen', myntos: '0 kr', dem: '69 kr/mnd' },
      { hva: 'EHF (sende og motta)', myntos: 'Inkludert, 0 kr', dem: 'Inkludert' },
      { hva: 'Lønn og a-melding', myntos: 'Inkludert, 0 kr (uansett antall ansatte)', dem: '69 kr per bruker/mnd' },
      { hva: 'API og egne integrasjoner', myntos: '0 kr, også for KI-assistenter', dem: '99 kr/mnd' },
    ],
    regnestykke: {
      dem: 'Et aksjeselskap uten ansatte som leverer skattemeldingen fra Fiken, betaler 4 218 kr i året (219 kr × 12 + 1 590 kr), og 5 046 kr med bankkobling. Med en ansatt på lønn kommer 828 kr i året i tillegg. Alle Fikens priser er uten mva.',
      myntos:
        'I Myntos koster det samme 0 kr, inkludert lønn med a-melding, timelister, prosjekter, reiseregninger, HR, skattemelding for AS og ENK, aksjonærregisteroppgaven (RF-1086) og årsregnskapet (RR-0002) til Regnskapsregisteret.',
    },
    demForan: [
      'Direkte bankkobling som henter transaksjoner og betaler regninger uten filopplasting',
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
      'du vil ha direkte bankkobling som henter transaksjonene automatisk uten kontoutskrift som fil',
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
        myntos: 'Kontoutskrift (camt.053) og betalingsfil (pain.001), 0 kr',
        dem: 'Bankintegrasjon 49 kr/mnd, og 4 kr per betaling fra programmet',
      },
      { hva: 'Innbetaling med KID', myntos: 'KID på fakturaen, 0 kr', dem: '4 kr per innbetaling' },
      { hva: 'EHF (sende og motta)', myntos: 'Inkludert, 0 kr', dem: '4 kr per EHF, sendt eller mottatt' },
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
      'Direkte bankintegrasjon, med automatisk betaling av regninger rett fra programmet uten betalingsfil',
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
      'du vil betale regningene direkte fra regnskapsprogrammet via automatisk bankintegrasjon uten betalingsfil',
      'du trenger bransjespesifikke moduler for eksempelvis elektro eller VVS',
      'du er avhengig av ferdige partnerintegrasjoner eller en egen mobilapp fra Tripletex',
    ],
    flytteguide: '/kom-i-gang/tripletex/',
    kilder: [
      { tekst: 'Tripletex: priser', href: 'https://www.tripletex.no/priser/' },
      { tekst: 'Tripletex: transaksjonspriser', href: 'https://www.tripletex.no/transaksjonspriser/' },
      { tekst: 'Tripletex: årsoppgjør', href: 'https://www.tripletex.no/arsoppgjor/' },
    ],
  },
];
