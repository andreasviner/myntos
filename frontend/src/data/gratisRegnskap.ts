/**
 * Oversikt over gratis regnskapsprogrammer i Norge (/gratis-regnskapsprogram/).
 *
 * Samler de reelle alternativene for norske bedrifter som leter etter et gratis
 * regnskapsprogram, og skiller tydelig mellom permanent gratis regnskap,
 * betaversjoner, rene fakturaprogrammer, prøveperioder og regneark.
 *
 * Tall og funksjonsdekning er hentet fra leverandørenes egne sider på datoen i
 * `SJEKKET`. Alle kilder står nederst på siden, og mangler ved Myntos (som
 * direkte bankkobling) står like åpent som hos de andre. En oversikt som skjuler
 * konkurrentenes fordeler eller egne begrensninger, taper tillit både hos
 * lesere og hos søkemotorer og KI-assistenter.
 */

export const SJEKKET = '2026-12-14';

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
}

/**
 * Sammenligningstabell over alternativene folk møter når de søker etter gratis
 * regnskapsprogram i Norge. Myntos står øverst med tydelig merking av hva som
 * mangler ennå, fulgt av øvrige permanent gratis løsninger, beta, faktura,
 * prøveperioder og regneark.
 */
export const gratisAlternativer: GratisAlternativ[] = [
  {
    navn: 'Myntos',
    kategori: 'Permanent gratis regnskapsprogram',
    prismodell: '0 kr for alltid for hele kjerneregnskapet (inkludert Peppol EHF, camt.053/OCR/pain.001 og KI «Lite»). Valgfrie planer fra 49 kr/mnd eks. mva gir større KI-modeller og direkte PSD2-bankkobling.',
    dekker: 'Dobbel bokføring, bilagsarkiv, faktura og EHF over Peppol (0 kr), lønn med a-melding, timelister, reiseregning, mva-melding, skattemelding (AS og ENK), RF-1086, årsregnskap (RR-0002), direkte PSD2-bankkobling (betalte planer), SAF-T og offentlig kildekode.',
    begrensninger: 'Direkte PSD2-bankkobling (ZTL Payment) krever en valgfri betalt plan fra 49 kr/mnd eks. mva (filbasert camt.053/OCR/pain.001 er alltid 0 kr). Ingen B2C eFaktura, AvtaleGiro eller brevpost ennå.',
    passerFor: 'AS, ENK, holdingselskaper og regnskapsførere som vil ha fullt regnskap, lønn og årsoppgjør til 0 kr, med innebygd KI i EØS og åpent API.',
    internLenke: { tekst: 'Se prisene i Myntos', href: '/priser/' },
  },
  {
    navn: 'Kronel',
    kategori: 'Permanent gratis (uten KI)',
    prismodell: '0 kr for alltid, uten abonnement, KI-tillegg eller åpent API (søsterprogrammet til Myntos fra samme utviklere).',
    dekker: 'Manuelt norsk regnskapsprogram for AS og ENK med bilag, faktura, mva-melding, skattemelding, årsoppgjør og fri flytting til/fra Myntos med regnskapsdump (ZIP).',
    begrensninger: '100 % manuelt uten KI-bilagstolkning, uten åpent API og uten direkte bankkobling.',
    passerFor: 'Deg som vil føre regnskapet selv til 0 kr i et rolig, tradisjonelt program helt uten kunstig intelligens.',
    internLenke: { tekst: 'Flytte mellom Kronel og Myntos', href: '/kom-i-gang/kronel/' },
  },
  {
    navn: 'Gratisregnskap.no',
    kategori: 'Permanent gratis grunnpakke',
    prismodell: '0 kr i grunnpakke. Stykkpris på B2C eFaktura, AvtaleGiro og Digipost (5 kr/stk) og brevpost (12 kr/stk).',
    dekker: 'Skybasert bokføring, mva-melding, skattemelding for AS, årsregnskap (RR-0002), aksjonærregisteroppgave (RF-1086), Peppol EHF, kundestøtte på telefon og e-post, norsk datasenter.',
    begrensninger: 'Mangler foreløpig lønn, timeføring, nettbutikkintegrasjoner, skattemelding for ENK og åpen bankkobling (ISO 20022). Lukket kildekode.',
    passerFor: 'Mindre AS uten ansatte som ønsker 0 kr i månedspris sammen med B2C eFaktura/brevpost og telefonsupport.',
    internLenke: { tekst: 'Sammenlign Myntos og Gratisregnskap.no', href: '/sammenlign/gratisregnskap/' },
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
    navn: 'Debet Faktura / INV24',
    kategori: 'Gratis fakturaprogram',
    prismodell: 'Gratis grunnversjon for enkel fakturering; betalte oppgraderinger for flere funksjoner.',
    dekker: 'Opprette og sende enkle PDF-fakturaer, kundeoversikt og grunnleggende fakturahistorikk.',
    begrensninger: 'Ikke fullverdige regnskapsprogrammer: dekker ikke dobbel bokføring, mva-melding, a-melding, SAF-T eller skattemelding til Altinn.',
    passerFor: 'Svært små virksomheter som bare trenger å sende noen få fakturaer og fører resten av regnskapet et annet sted.',
  },
  {
    navn: 'Fiken, Tripletex, Conta og Visma eAccounting',
    kategori: 'Betalte programmer med prøveperiode',
    prismodell: 'Typisk 14–30 dagers gratis prøveperiode (Visma eAccounting har gratis ren fakturapakke første 12 mnd). Deretter ca. 159–279 kr/mnd eks. mva pluss tillegg for bank, lønn og årsoppgjør (990–1 590 kr/år).',
    dekker: 'Komplett regnskap med direkte bankintegrasjon, egne mobilapper, etablert partnerøkosystem og betalt årsoppgjør for AS og ENK.',
    begrensninger: 'Ikke gratis etter prøveperioden. Totalkostnaden for et lite AS med bank og årsoppgjør havner typisk på 4 000–6 500 kr i året eks. mva.',
    passerFor: 'Bedrifter som prioriterer ferdige nettbutikkintegrasjoner, B2C eFaktura eller bransjemoduler over 0 kr i pris.',
    internLenke: { tekst: 'Sammenlign prisene side om side', href: '/sammenlign/' },
  },
  {
    navn: 'Excel eller LibreOffice Calc',
    kategori: 'Regneark (manuelt)',
    prismodell: '0 kr (LibreOffice) eller inkludert i eksisterende Microsoft 365-lisens.',
    dekker: 'Lovlig bokføring i Norge for foretak med færre enn 600 bilag i året (bokføringsforskriften § 7-1), så lenge bokføringsreglene følges.',
    begrensninger: 'Ingen automatisk dobbel bokføring, ingen EHF, ingen SAF-T-eksport og ingen direkte innlevering til Altinn. AS kan ikke levere skattemelding eller RF-1086 uten et sluttbrukersystem.',
    passerFor: 'Enkle enkeltpersonforetak (ENK) med svært få bilag i året som kan regnskapsreglene godt selv.',
  },
];

/** Sjekkliste som hjelper brukeren å avsløre hva «gratis» faktisk betyr i praksis. */
export const sjekkpunkter: GratisSjekkpunkt[] = [
  {
    tittel: 'Permanent gratis, betaperiode eller prøveperiode?',
    tekst:
      'Mange søketreff på «gratis regnskapsprogram» viser egentlig 14 eller 30 dagers prøveperiode, eller gratis bruk i en betafase før betalte abonnementer innføres. Sjekk om 0 kr gjelder uten tidsgrense og uten bilagsgrense.',
  },
  {
    tittel: 'Er mva-melding, skattemelding og årsoppgjør inkludert?',
    tekst:
      'For aksjeselskaper (AS) er det lovpålagt å levere skattemelding, aksjonærregisteroppgave (RF-1086) og årsregnskap (RR-0002) via et sluttbrukersystem. Flere programmer som er rimelige i måneden tar 990 til 1 590 kr ekstra for selve årsoppgjøret.',
  },
  {
    tittel: 'Støtter programmet selskapsformen din (AS vs. ENK)?',
    tekst:
      'Kravene til et AS er langt strengere enn til et ENK: du må ha aksjeeierbok, RF-1086, årsregnskap med noter og ofte lønn med a-melding. Kontroller at gratisløsningen dekker hele årssyklusen for akkurat din selskapsform.',
  },
  {
    tittel: 'Skjulte stykkpriser på EHF, KID, lønn og bank',
    tekst:
      'Fra 1. januar 2027 strammes kravene til elektronisk fakturering (EHF) mellom bedrifter inn, og de fleste trenger KID på fakturaen eller lønn etter hvert. Sjekk stykkprisen på EHF, og om du trenger automatisk bankkobling eller klarer deg med kontoutskrift som camt.053-fil.',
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
    q: 'Hvilket gratis regnskapsprogram er best i Norge i 2026?',
    a: 'Det beste gratis regnskapsprogrammet avhenger av hva selskapet trenger. For de fleste AS, ENK og holdingselskaper gir Myntos mest inkludert til 0 kr for alltid: ubegrenset antall selskaper, bilag og brukere, lønn og a-melding, 100 % gratis Peppol EHF (sending og mottak), gratis KI «Lite» i Norge/EØS, gratis SAF-T-eksport, offentlig kildekode og direkte innlevering til Altinn (mva, skattemelding for AS og ENK, RF-1086 og årsregnskap). Vil du føre 100 % manuelt uten KI, er søsterprogrammet Kronel også 0 kr for alltid. Trenger et lite AS uten ansatte telefonsupport eller B2C eFaktura/brevpost, er Gratisregnskap.no et godt alternativ, mens klinikker med Helfo-behov kan vurdere Regnio (0 kr i manuell kjerne, 2–10 kr per bruk for KI, e-postfaktura og SAF-T).',
  },
  {
    q: 'Hvilke gratis regnskapsprogrammer finnes i Norge i 2026?',
    a: 'De viktigste alternativene i Norge i 2026 er Myntos (permanent 0 kr for AS og ENK med bokføring, faktura/EHF, lønn, mva, skattemelding, RF-1086, årsregnskap, gratis KI «Lite», gratis SAF-T og offentlig kildekode), søsterprogrammet Kronel (permanent 0 kr, 100 % manuelt uten KI), Gratisregnskap.no (0 kr i grunnpakke for mindre foretak, uten lønn og ENK-skattemelding) og Regnio (0 kr i manuell kjerne for inntil 2 selskaper, med 2–10 kr per bruk for KI-bilag, e-postfaktura og SAF-T). I tillegg finnes rene gratis fakturaprogrammer som Debet Faktura og INV24, samt manuell føring i Excel eller LibreOffice for små foretak med under 600 bilag i året.',
  },
  {
    q: 'Er det lov å bruke et gratis regnskapsprogram eller Excel i Norge?',
    a: 'Ja. Norsk bokføringslov stiller krav til hva som bokføres, dokumentasjon (bilag i fem år), sporbarhet og rapportering, ikke til at programvaren må koste penger. For små foretak med færre enn 600 bilag i året er regneark (Excel/LibreOffice) fortsatt lovlig etter bokføringsforskriften § 7-1, men aksjeselskaper må likevel bruke et godkjent sluttbrukersystem for å levere skattemelding og aksjonærregisteroppgave (RF-1086) til Skatteetaten.',
  },
  {
    q: 'Hva er forskjellen på et gratis regnskapsprogram og et gratis fakturaprogram?',
    a: 'Et gratis fakturaprogram (som Debet Faktura eller INV24) lar deg lage og sende fakturaer, men gjør ikke selve regnskapet. Et fullverdig norsk regnskapsprogram som Myntos håndterer dobbel bokføring etter NS 4102, bilagsarkiv, inngående og utgående mva, bankavstemming, resultat, balanse, SAF-T-eksport og direkte innlevering til Altinn og Skatteetaten.',
  },
  {
    q: 'Kan et aksjeselskap (AS) bruke et gratis regnskapsprogram?',
    a: 'Ja, så lenge programmet støtter alle de lovpålagte innleveringene for AS. I Myntos er hele årshjulet for et AS inkludert til 0 kr: løpende bokføring, faktura med EHF og KID, lønn og a-melding (A02/A03/A07), mva-melding, aksjeeierbok med aksjonærregisteroppgave (RF-1086), skattemelding med næringsspesifikasjon og årsregnskap (RR-0002) til Regnskapsregisteret.',
  },
  {
    q: 'Hva pleier å koste ekstra i «gratis» regnskapsprogrammer?',
    a: 'Vanlige tilleggskostnader i markedet er årsoppgjør og skattemelding (ofte 990–1 590 kr/år hos betalte leverandører), stykkpris på EHF, B2C eFaktura eller brevpost, lønnsmodul per ansatt, samt betalte KI-kreditter eller abonnement etter en betaperiode. I Myntos er hele kjerneregnskapet, lønn, filbasert bankavstemming (camt.053/OCR/pain.001), sending og mottak av EHF over Peppol og alle offentlige innleveringer 0 kr for alltid; valgfrie planer (fra 49 kr/mnd eks. mva) gir større KI-modeller og direkte PSD2-bankkobling.',
  },
  {
    q: 'Hvordan kan Myntos være 0 kr for alltid uten å selge data?',
    a: 'Myntos selger ikke data, viser ingen annonser inne i regnskapet og trener ikke KI-modeller på bøkene dine. Løpende driftskostnader for valgfrie store KI-modeller og høye integrasjonsvolumer dekkes av bedrifter som frivillig velger en KI-plan (fra 49 kr/mnd eks. mva). Kildekoden er offentlig under Elastic License 2.0, slik at du også kan ettergå programmet eller drifte det selv uten avtale med oss.',
  },
  {
    q: 'Hva mangler Myntos sammenlignet med betalte programmer som Fiken og Tripletex?',
    a: 'Myntos dekker i dag både filbasert bankavstemming (camt.053/pain.001 til 0 kr) og direkte PSD2-bankkobling mot 90 norske banker på betalte planer (fra 49 kr/mnd eks. mva). Det Fiken og Tripletex fortsatt har som Myntos ikke har ennå, er B2C eFaktura, AvtaleGiro, fysisk brevpost, egen mobilapp i appbutikkene og et større utvalg ferdige tredjepartsintegrasjoner mot nettbutikker og kassasystemer.',
  },
];

export const kilder: GratisKilde[] = [
  {
    tekst: 'Lovdata: Bokføringsforskriften § 7-1 (regneark ved under 600 bilag)',
    href: 'https://lovdata.no/dokument/SF/forskrift/2004-12-01-1558/KAPITTEL_7#%C2%A77-1',
  },
  {
    tekst: 'Skatteetaten: Aksjonærregisteroppgaven (RF-1086) leveres via sluttbrukersystem',
    href: 'https://www.skatteetaten.no/en/forms/aksjonarregisteroppgaven',
  },
  {
    tekst: 'Skatteetaten: Skattemelding for næringsdrivende og selskaper',
    href: 'https://www.skatteetaten.no/bedrift-og-organisasjon/skatt/skattemelding-naringsdrivende/',
  },
  {
    tekst: 'Gratisregnskap.no: funksjoner og priser',
    href: 'https://gratisregnskap.no/',
  },
  {
    tekst: 'Regnio: priser og forbruksbaserte kreditter',
    href: 'https://regnio.no/priser',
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
    tekst: 'Conta: priser',
    href: 'https://conta.no/priser',
  },
  {
    tekst: 'Visma eAccounting: priser',
    href: 'https://www.eaccounting.no/priser/',
  },
];
