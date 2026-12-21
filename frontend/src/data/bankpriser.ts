/**
 * Prisdata for bedriftsbank, regnskapsintegrasjon og KID/OCR-avtale.
 *
 * Alle tall er hentet manuelt fra bankenes egne, offentlige prislister på den
 * datoen som står i `sjekket`. Prislister endres uten forvarsel, så `kilde` peker
 * alltid på siden tallet er hentet fra, slik at leseren kan etterprøve det.
 *
 * Konvensjoner:
 * - `nettbank`    = månedspris for nettbank bedrift med en bruker, uten
 *                   integrasjon mot regnskapssystem.
 * - `nettbankApi` = total månedspris for nettbank bedrift med en bruker *og*
 *                   bankintegrasjon mot regnskapssystem (ikke et påslag).
 * - `oppstart`    = engangsgebyr for å etablere oppsettet i `nettbankApi`.
 * - `ocr`         = priser for norsk OCR-avtale / innbetaling med KID
 *                   (etablering, månedsavgift, pris per KID-innbetaling, ev.
 *                   gebyr for innbetaling uten KID og filgebyr til/fra MPS).
 * - Alle beløp er i NOK. `null` betyr «ikke publisert / ikke bekreftet».
 * - Priser er eks. mva der banken oppgir det.
 */

/** Hvor stor del av den reelle kostnaden som ligger utenfor månedsprisen. */
export type SkjulteGebyrer = 'Ingen' | 'Lav' | 'Middels' | 'Høy';

export interface Pris {
  /** NOK, eller null når banken ikke publiserer tallet. */
  nok: number | null;
  /** Full presisering som vises i bankens detaljvindu (og i tabellen hvis `kortNote` mangler). */
  note?: string;
  /** Kort presisering på en linje i hovedtabellen, slik at radene forblir lette å skanne. */
  kortNote?: string;
}

export interface OcrPris {
  /** Støtter KID/OCR-innbetaling (norsk OCR-avtale via Mastercard Payment Services). */
  stottet: boolean;
  /** Fast månedsavgift for OCR-avtale i NOK (0 = inkludert i pakken, null = ikke støttet / ikke oppgitt). */
  maned: number | null;
  /** Engangsgebyr for etablering av OCR-avtale i NOK. */
  etablering: number | null;
  /** Pris per innkommende betaling med KID i NOK (f.eks. 2.25). */
  perKid: number | null;
  /** Pris per innkommende betaling uten KID på totalinnbetaling/eGiro/Innbetalingsavtale, der oppgitt. */
  perUtenKid?: number | null;
  /** Gebyr per filforsendelse / returfil til eller fra MPS/Nets, der oppgitt. */
  filgebyr?: number | null;
  /** Kort merknad i tabellen (f.eks. pakkekrav eller varslet prisendring). */
  kortNote?: string;
  /** Tilleggsgebyrer og vilkår knyttet til KID/OCR som vises i detaljvinduet. */
  detaljer?: string[];
  /** Egen prisliste-URL for innbetalinger/OCR dersom den skiller seg fra hovedkilden. */
  kilde?: string;
  kildeTekst?: string;
}

export interface Bank {
  id: string;
  navn: string;
  /** Tidligere navn, fusjonsopphav eller bankpartner. */
  tidligere?: string;
  nettbank: Pris;
  nettbankApi: Pris;
  oppstart: Pris;
  ocr: OcrPris;
  skjulteGebyrer: SkjulteGebyrer;
  /** Begrunnelsen for nivået over. Vises i detaljvinduet, så nivået aldri står udokumentert. */
  skjulteGebyrerHvorfor: string;
  /** Støtter KID/OCR-innbetaling. Samsvarer alltid med `ocr.stottet`. */
  kid: boolean;
  /** Norsk bank/filial med norsk kontonummer, eller utenlandsk e-pengeforetak. */
  norskBank: boolean;
  /** Gebyrene som ligger utenfor månedsprisen. */
  detaljer: string[];
  kilde: string;
  kildeTekst: string;
  /** ISO-dato for når tallene sist ble kontrollert mot kilden. */
  sjekket: string;
  /** Settes når tallene ikke kunne bekreftes mot en publisert prisliste. */
  ubekreftet?: string;
}

export const SJEKKET = '2026-12-20';

export const banker: Bank[] = [
  {
    id: 'bn-bank',
    navn: 'BN Bank',
    nettbank: {
      nok: 29,
      kortNote: 'Enkel (0 kr lag/forening)',
      note: 'pakken Enkel; 0 kr for lag og foreninger',
    },
    nettbankApi: {
      nok: 89,
      kortNote: 'Standard, inkl. integrasjon',
      note: 'pakken Standard, integrasjon og ubegrenset antall brukere inkludert',
    },
    oppstart: {
      nok: 500,
      kortNote: 'etablering av nettbank',
      note: 'etablering av nettbank bedrift',
    },
    ocr: {
      stottet: true,
      maned: 85,
      etablering: 500,
      perKid: 2,
      filgebyr: 5,
      detaljer: [
        'OCR-avtale og Innbetaling Total har samme grunnsats: 500 kr etablering, 85 kr/mnd og 2,00 kr per transaksjon',
        'Returfil: 5 kr per fil',
        'Endring av avtale: 200 kr. KID-bytte: 1 500 kr',
        'Liste 701 A+B: 75 kr + porto',
      ],
    },
    skjulteGebyrer: 'Middels',
    skjulteGebyrerHvorfor:
      'Lav pakkepris med ubegrenset antall brukere, men hver vanlig betaling koster 3 kr i Enkel og Standard. Halv transaksjonspris krever pakken Komplett til 249 kr/mnd. Manuelle tjenester ligger på 500–5 000 kr.',
    kid: true,
    norskBank: true,
    detaljer: [
      'Betaling (med/uten melding, KID, lønn): 3 kr i Enkel/Standard, 1,50 kr i Komplett',
      'Pakken Komplett: 249 kr/mnd',
      'Betaling til utlandet: 50 kr',
      'Bedriftskort: 300 kr i årsgebyr + 2,50 kr per transaksjon',
      'Kontobekreftelse: 500 kr. Manuelle tjenester: 500–5 000 kr',
    ],
    kilde: 'https://www.bnbank.no/bedrift/priser/',
    kildeTekst: 'bnbank.no/bedrift/priser',
    sjekket: SJEKKET,
  },
  {
    id: 'dnb',
    navn: 'DNB',
    nettbank: {
      nok: 0,
      kortNote: '69 kr/mnd med Banktjenester',
      note: 'selve abonnementet for første bruker er 0 kr, men uten pakken Banktjenester (69 kr/mnd) betaler du stykkpris per betaling og årsavgift på kort',
    },
    nettbankApi: {
      nok: 150,
      kortNote: 'integrert med økonomisystem',
      note: 'bedriftsnettbank integrert med økonomisystem, første bruker',
    },
    oppstart: {
      nok: 0,
      kortNote: 'med BankID',
      note: '0 kr med norsk personlig BankID (kodebrikke uten BankID: 200 kr)',
    },
    ocr: {
      stottet: true,
      maned: 90,
      etablering: 300,
      perKid: 2.25,
      perUtenKid: 2.5,
      filgebyr: 0,
      kortNote: 'uten KID: 2,50 kr på DIP',
      detaljer: [
        'Faktura med KID og DNB Innbetalingsavtale (DIP) har begge 300 kr etablering, 90 kr/mnd og 2,25 kr per innbetaling med KID',
        'Pass på gebyrfellen på Innbetalingsavtale/DIP: innbetalinger uten KID koster 2,50 kr per stykk',
        'Tillegg for OCR-fil levert i bedriftsnettbanken: 0 kr',
        'Endring av avtale: 30 kr. Bestilling av OCR-transaksjonsliste: 100 kr',
      ],
      kilde: 'https://www.dnb.no/bedrift/dagligbank/betaling/prisliste',
      kildeTekst: 'dnb.no/bedrift/dagligbank/betaling/prisliste',
    },
    skjulteGebyrer: 'Middels',
    skjulteGebyrerHvorfor:
      'Abonnementet er 0 kr, men det er ikke det samme som gratis bank: uten pakken Banktjenester til 69 kr/mnd betaler du stykkpris per betaling og årsavgift på bedriftskortet. På Innbetalingsavtale (DIP) koster også innbetalinger uten KID 2,50 kr per stykk.',
    kid: true,
    norskBank: true,
    detaljer: [
      'Banktjenester (pakke for nye ENK og AS): 69 kr/mnd, dekker tre brukere, 30 utbetalinger og 30 lønnsutbetalinger per mnd, samt årsavgift på Visa Business',
      'Bank og regnskap i ett: 149 kr/mnd (69 kr Banktjenester + 80 kr DNB Regnskap Mini, valgfritt)',
      'Ekstra bruker utover første bruker: 45 kr/mnd',
      'Kodebrikke uten BankID: 200 kr per bruker',
      'Kontoinformasjon fra utenlandsk bank: 50 kr/konto/mnd',
      'Fullmaktsavtale eller ekstra juridisk enhet: 100 kr per selskap/mnd',
      'Elektronisk utbetaling: 1,75 kr med KID, 3 kr med strukturert melding, 6 kr med vanlig melding',
    ],
    kilde: 'https://www.dnb.no/bedrift/dagligbank/prisliste',
    kildeTekst: 'dnb.no/bedrift/priser',
    sjekket: SJEKKET,
  },
  {
    id: 'folio',
    navn: 'Folio',
    tidligere: 'norsk kontonummer via Sparebanken Norge',
    nettbank: {
      nok: 159,
      kortNote: 'Standard (Mini 89 kr ENK/holding)',
      note: 'Standard for alle ENK og AS (159 kr/mnd); Mini koster 89 kr/mnd for ENK og holdingselskaper, men støtter ikke KID/OCR',
    },
    nettbankApi: {
      nok: 159,
      kortNote: 'direkteintegrasjon inkludert',
      note: 'Standard (159 kr/mnd) inkluderer direkteintegrasjon mot Fiken og Tripletex; Avansert (359 kr/mnd) kreves for filintegrasjoner',
    },
    oppstart: {
      nok: 0,
      kortNote: 'åpne konto og integrasjon',
      note: '0 kr for å åpne konto, bestille kort og slå på regnskapsintegrasjon',
    },
    ocr: {
      stottet: true,
      maned: 0,
      etablering: 0,
      perKid: 2.25,
      kortNote: 'krever Standard/Avansert',
      detaljer: [
        '0 kr i etablering og 0 kr ekstra i månedspris for KID/OCR-avtale',
        '2,25 kr per mottatt innbetaling med KID',
        'Kun tilgjengelig i pakkene Standard (159 kr/mnd) og Avansert (359 kr/mnd), ikke i Mini (89 kr/mnd)',
        'Støtter kun utvalgte faktura- og regnskapssystemer som Folio har integrasjon mot',
      ],
    },
    skjulteGebyrer: 'Lav',
    skjulteGebyrerHvorfor:
      'Tydelig fast månedspris uten oppstartsgebyr eller fast OCR-avgift, og inntil 1 000 gebyrfrie utbetalinger i året. Ekstrakostnader gjelder kollegakort ved bruk (89 kr/mnd), KID-innbetalinger (2,25 kr/stk) og oppgradering til Avansert (359 kr/mnd) for filintegrasjoner.',
    kid: true,
    norskBank: true,
    detaljer: [
      'Mini-pakke for kun ENK og holdingselskaper: 89 kr/mnd (uten KID/OCR og uten kollegakort)',
      'Avansert-pakke: 359 kr/mnd, kreves for filintegrasjoner (f.eks. RGB, 2 kr per utbetaling)',
      'Ett Visa Business-kort inkludert; ekstra kollegakort koster 89 kr/mnd kun i måneder kortet brukes',
      'Inntil 1 000 gebyrfrie utbetalinger fra nettbanken per år, deretter 2 kr per overføring',
      'Utland: 5,50 kr i EUR/SEK, 75 kr i øvrige valutaer, 2 % valutapåslag på kort',
    ],
    kilde: 'https://folio.no/priser',
    kildeTekst: 'folio.no/priser',
    sjekket: SJEKKET,
  },
  {
    id: 'sparebank1-nord-norge',
    navn: 'SpareBank 1 Nord-Norge',
    nettbank: {
      nok: 130,
      kortNote: 'basis (nytt AS gratis 12 mnd)',
      note: 'basis månedsavgift; nystartet AS får gratis nettbank i 12 måneder',
    },
    nettbankApi: {
      nok: 175,
      kortNote: 'med regnskapsintegrasjon',
      note: 'månedsavgift med regnskapsintegrasjon',
    },
    oppstart: {
      nok: 750,
      kortNote: 'bestilling/endring m/integrasjon',
      note: 'bestilling/endring av nettbank med regnskapsintegrasjon',
    },
    ocr: {
      stottet: true,
      maned: 95,
      etablering: 500,
      perKid: 2.25,
      perUtenKid: 2.5,
      filgebyr: 5,
      detaljer: [
        'Faktura med KID (OCR): 500 kr etablering, 95 kr/mnd og 2,25 kr per girotransaksjon',
        'Cremul og Innbetaling Total: 95 kr/mnd, 2,25 kr med KID og 2,50 kr uten KID',
        'Filforsendelse til/fra MPS: 5 kr per fil',
        'Endring av avtale: 150 kr. Giro-liste: 100 kr. Bytte av KID: 1 600 kr',
      ],
    },
    skjulteGebyrer: 'Lav',
    skjulteGebyrerHvorfor:
      'Blant de laveste publiserte månedsprisene for integrasjon (og lavest blant SpareBank 1-bankene), uten kompliserte pakkestrukturer. Nystartede AS får nettbank gratis i 12 måneder, men etablering med integrasjon koster 750 kr.',
    kid: true,
    norskBank: true,
    detaljer: [
      'Ekstra bruker utover 1 stk: 40 kr/mnd',
      'Ekstra selskap i konsernnettbank: 90 kr/mnd',
      'Avtale tilknyttet regnskapskontor: 130 kr/mnd',
      'Lag og foreninger: 15 kr/mnd (ekstra bruker 0 kr)',
      'Utbetaling: 1,50 kr med KID, 5,50 kr med melding, 1,75 kr lønn. SFTP direkteavtale: 5 000 kr etablering',
    ],
    kilde: 'https://www.sparebank1.no/nb/nord-norge/bedrift/kundeservice/bestill/prisliste.html',
    kildeTekst: 'sparebank1.no/nord-norge',
    sjekket: SJEKKET,
  },
  {
    id: 'nordea',
    navn: 'Nordea',
    nettbank: {
      nok: 164,
      kortNote: '99 selskap + 40 bruker + 25 konto',
      note: 'Corporate Netbank: 99 kr per selskap + 40 kr per bruker + 25 kr per konto (Nordea Basis pakke: 159 kr/mnd)',
    },
    nettbankApi: {
      nok: 264,
      kortNote: '+ 100 kr Corporate Access Lite',
      note: 'Corporate Netbank + 100 kr Corporate Access Lite (inntil 3 konti); Nordea Business filtjenester: 300 kr/mnd + 1 200 kr etablering',
    },
    oppstart: {
      nok: 320,
      kortNote: 'etablering per bedrift',
      note: 'etablering av Corporate Netbank per bedrift (Nordea Business filtjenester: 1 200 kr)',
    },
    ocr: {
      stottet: true,
      maned: 90,
      etablering: 600,
      perKid: 2.5,
      perUtenKid: 2.75,
      detaljer: [
        'OCR: 600 kr etablering per bedrift, 90 kr/mnd i abonnement og 2,50 kr per KID (returinformasjon)',
        'CREMUL: 600 kr etablering, 80 kr/mnd, 2,50 kr med KID og 2,75 kr uten KID',
        'Transaksjonsliste 701 A+B: 100 kr + porto per stk',
        'Manuelt registrert KID: 100 kr per stk',
      ],
      kilde: 'https://www.nordea.no/bedrift/priser/prisliste-innbetalingstjenester.html',
      kildeTekst: 'nordea.no/bedrift/priser/innbetalingstjenester',
    },
    skjulteGebyrer: 'Høy',
    skjulteGebyrerHvorfor:
      'Ingen enkelt månedspris finnes i Corporate Netbank: prisen stables av abonnement per selskap, per bruker og per konto. Hver ny konto og ansatt øker den faste kostnaden, og Corporate Access Account Reporting koster 2 500 kr å etablere.',
    kid: true,
    norskBank: true,
    detaljer: [
      'Corporate Netbank: 99 kr/selskap + 40 kr/bruker + 25 kr/konto per mnd',
      'Nordea Business: 99 kr/selskap + 40 kr/bruker (inntil 3 konti inkl., deretter 15 kr/konto); filtjenester +300 kr/mnd og 1 200 kr etablering',
      'Nordea Basis (liten bedrift): 159 kr/mnd inkl. Nordea Business, 1 bruker, 3 konti og Bankkort Bedrift',
      'Corporate Access Lite (inntil 3 konti): 100 kr/mnd',
      'Corporate Access Account Reporting: 2 500 kr etablering + 75 kr/konto/mnd',
    ],
    kilde: 'https://www.nordea.no/bedrift/priser/Prisliste-kanaler.html',
    kildeTekst: 'nordea.no/bedrift/priser/kanaler',
    sjekket: SJEKKET,
  },
  {
    id: 'cultura',
    navn: 'Cultura Bank',
    nettbank: {
      nok: 75,
      kortNote: 'AS m.fl. (25 kr forening)',
      note: '75 kr for AS, ANS/DA og stiftelser; 25 kr for FLI eller næringskode som starter med 94',
    },
    nettbankApi: {
      nok: 275,
      kortNote: '75 kr + 200 kr bankintegrasjon',
      note: '75 kr nettbank + 200 kr direkte bankintegrasjon',
    },
    oppstart: {
      nok: 1500,
      kortNote: 'bankintegrasjon (nettbank 0 kr)',
      note: 'etablering av direkte bankintegrasjon (etablering av nettbank er 0 kr)',
    },
    ocr: {
      stottet: true,
      maned: 80,
      etablering: 500,
      perKid: 1,
      perUtenKid: 2,
      filgebyr: 2,
      kortNote: 'laveste pris per KID',
      detaljer: [
        'OCR-giro, Egiro og Innbetaling total: 500 kr etablering og 80 kr/mnd per avtale',
        'Transaksjonspris med KID: 1,00 kr (lavest i oversikten)',
        'Transaksjonspris uten KID / med melding: 2,00 kr',
        'Filforsendelse til/fra MPS: 2 kr per fil. Endring av avtale: 150 kr. OCR-giro liste: 80 kr',
      ],
    },
    skjulteGebyrer: 'Lav',
    skjulteGebyrerHvorfor:
      'Kort og oversiktlig prisliste med to brukere inkludert, ingen etableringsgebyr på nettbank og laveste OCR-pris per KID-innbetaling (1,00 kr). Hovedkostnaden utenfor månedsprisen er engangsgebyret på 1 500 kr for direkte bankintegrasjon.',
    kid: true,
    norskBank: true,
    detaljer: [
      'Etablering nettbank: 0 kr (to brukere inkludert)',
      'Ekstra bruker: 50 kr i opprettelse, 0 kr/mnd',
      'Utbetaling med KID: 2 kr. Uten KID: 3 kr (4 kr via direkte bankintegrasjon). Lønn: 2 kr',
      'Mobilbank: 50 kr etablering, 0 kr/mnd',
      'SEPA-betaling til utlandet: 2 kr (øvrige utenlandsbetalinger: 60 kr)',
    ],
    kilde: 'https://www.cultura.no/bedrift/prisliste-bedrift/prisliste/',
    kildeTekst: 'cultura.no/bedrift/prisliste',
    sjekket: SJEKKET,
  },
  {
    id: 'sparebank1-smn',
    navn: 'SpareBank 1 SMN',
    nettbank: {
      nok: 0,
      kortNote: 'en bruker inkludert',
      note: 'nettbank bedrift uten integrasjon, en bruker inkludert',
    },
    nettbankApi: {
      nok: 300,
      kortNote: 'integrasjon mot økonomisystem',
      note: 'integrasjon mot bedriftens økonomisystem',
    },
    oppstart: {
      nok: 0,
      kortNote: 'nettbank og integrasjon',
      note: '0 kr for både etablering av nettbank og integrasjon mot økonomisystem',
    },
    ocr: {
      stottet: true,
      maned: 95,
      etablering: 500,
      perKid: 2,
      filgebyr: 5,
      detaljer: [
        'Ny OCR-avtale: 500 kr etablering, 95 kr/mnd per avtale og 2,00 kr per OCR-transaksjon (også feil KID og underspesifikasjon)',
        'Innhenting av returdata / filforsendelse til eller fra Nets: 5 kr',
        'Manuelt registrert KID: 5,40 kr. Endring på OCR-avtale: 500 kr',
        'OCR giro liste 701 A+B sammendrag: 70 kr + porto',
      ],
    },
    skjulteGebyrer: 'Lav',
    skjulteGebyrerHvorfor:
      'Gratis nettbank, gratis bankavstemmingsfil og 0 kr i etablering for både nettbank og integrasjon. Integrasjonsprisen er ett enkelt tall, og påslagene er primært ekstra brukere og ordinære transaksjonsgebyrer.',
    kid: true,
    norskBank: true,
    detaljer: [
      'Ekstra bruker i nettbank bedrift: 50 kr/mnd',
      'Tilknytning annen nettbank: 90 kr/mnd per bedrift (0 kr etablering)',
      'Bankavstemmingsfil: 0 kr. Betaling med KID: 1,50 kr. Lønn: 1,75 kr. Med melding: 4,50 kr',
      'Lag og foreninger: 0 kr Basis, 170 kr/mnd Integrert (ekstra bruker 0 kr)',
      'Kontoholdsgebyr 500 kr/år gjelder kun inaktive konti uten transaksjoner siste år og saldo under 10 000 kr',
    ],
    kilde: 'https://www.sparebank1.no/nb/smn/bedrift/kundeservice/bestill/prisliste.html',
    kildeTekst: 'sparebank1.no/smn',
    sjekket: SJEKKET,
  },
  {
    id: 'sparebank1-ostlandet',
    navn: 'SpareBank 1 Østlandet',
    nettbank: {
      nok: 120,
      kortNote: 'uten filoverføring',
      note: 'nettbank bedrift uten filoverføring (0 kr for lag og foreninger)',
    },
    nettbankApi: {
      nok: 300,
      kortNote: 'med filoverføring',
      note: 'hovedavtale med filoverføring mot økonomisystem (0 kr for lag og foreninger)',
    },
    oppstart: {
      nok: 500,
      kortNote: 'tilkobling av økonomisystem',
      note: 'etableringspris for tilkobling av økonomisystem',
    },
    ocr: {
      stottet: true,
      maned: 95,
      etablering: 500,
      perKid: 2,
      perUtenKid: 3,
      filgebyr: 5,
      detaljer: [
        'OCR: 500 kr registrering/endring, 95 kr/mnd per konto og 2,00 kr per OCR-transaksjon',
        'eGiro Innbetaling pluss: 500 kr etablering, 95 kr/mnd, 2,00 kr med KID og 3,00 kr uten KID',
        'Filforsendelse til og fra Nets: 5 kr per fil',
      ],
    },
    skjulteGebyrer: 'Middels',
    skjulteGebyrerHvorfor:
      'Integrasjon koster 2,5× nettbankprisen og krever oppsettet «med filoverføring» samt 500 kr i tilkoblingsgebyr. Tilleggsavtaler (85 kr/mnd) og ekstra brukere (40 kr/mnd) prises hver for seg.',
    kid: true,
    norskBank: true,
    detaljer: [
      'Ekstra bruker utover en administrator: 40 kr/mnd',
      'Tilleggsavtale: 85 kr/mnd (0 kr etablering)',
      'Utbetaling: 1,75 kr med KID, 3 kr med strukturert melding, 5,50 kr med melding, 2 kr lønn',
      'Lag og foreninger: 0 kr for nettbank og hovedavtale med filoverføring',
      'Oppsett av ny økonomisystemleverandør med SFTP: 5 000 kr',
    ],
    kilde: 'https://www.sparebank1.no/nb/ostlandet/bedrift/kundeservice/bestill/prisliste.html',
    kildeTekst: 'sparebank1.no/ostlandet',
    sjekket: SJEKKET,
  },
  {
    id: 'sparebank1-sor-norge',
    navn: 'SpareBank 1 Sør-Norge',
    tidligere: 'tidl. SpareBank 1 SR-Bank',
    nettbank: {
      nok: 95,
      kortNote: 'Basis (0 kr for ENK)',
      note: 'Basis månedsavgift; 0 kr for enkeltpersonforetak',
    },
    nettbankApi: {
      nok: 300,
      kortNote: 'Integrert',
      note: 'Nettbank Bedrift Integrert',
    },
    oppstart: {
      nok: 500,
      kortNote: 'Integrert (Basis 0 kr)',
      note: 'etablering av Integrert (Basis koster 0 kr i etablering)',
    },
    ocr: {
      stottet: true,
      maned: 95,
      etablering: 500,
      perKid: 2.25,
      perUtenKid: 2.5,
      filgebyr: 5,
      detaljer: [
        'Innbetalingstjenester (OCR, Cremul og Innbetaling Total): 500 kr etablering/endring og 95 kr/mnd per tjeneste',
        'Innbetaling med KID: 2,25 kr. Innbetaling uten KID: 2,50 kr',
        'Filforsendelse per fil: 5 kr. OCR kvitteringsliste: 100 kr',
        'Bytte av KID-referanse eller test mot MPS: 2 000 kr',
      ],
    },
    skjulteGebyrer: 'Middels',
    skjulteGebyrerHvorfor:
      'Tydelige trinn, men Integrert koster over tre ganger Basis, hver ekstra bruker koster 50 kr/mnd, bankavstemming koster 2,50 kr per fil og SFTP-mottak koster 5 000 kr å etablere.',
    kid: true,
    norskBank: true,
    detaljer: [
      'Ekstra bruker: 50 kr/mnd',
      'Klient-/datteravtale knyttet til regnskapskontor: 60 kr/mnd',
      'Bankavstemming per fil: 2,50 kr. SFTP-mottak: 5 000 kr etablering',
      'Utbetaling: 1,75 kr med KID, 1,95 kr lønn, 5,50 kr med melding/strukturert info',
    ],
    kilde: 'https://www.sparebank1.no/nb/sor-norge/bedrift/kundeservice/bestill/prisliste.html',
    kildeTekst: 'sparebank1.no/sor-norge',
    sjekket: SJEKKET,
  },
  {
    id: 'landkreditt',
    navn: 'Landkreditt Bank',
    nettbank: {
      nok: 200,
      kortNote: '100 kr landbruk/forening',
      note: 'en bruker inkludert; 100 kr for lag/foreninger og landbrukskunder',
    },
    nettbankApi: {
      nok: 300,
      kortNote: 'med filutveksling',
      note: 'nettbank med filutveksling (200 kr for lag/foreninger og landbrukskunder)',
    },
    oppstart: {
      nok: 1500,
      kortNote: 'med filutveksling (uten: 0 kr)',
      note: 'etablering eller overgang til nettbank med filutveksling (uten filutveksling: 0 kr)',
    },
    ocr: {
      stottet: true,
      maned: 90,
      etablering: 500,
      perKid: 2.25,
      perUtenKid: 2.5,
      filgebyr: 5,
      kortNote: '150 kr via ERP; test 1 000–1 600 kr',
      detaljer: [
        'OCR-avtale (via Nets): 90 kr/mnd og 2,25 kr per transaksjon med KID',
        'Registrering/endring av avtale: 500 kr (150 kr når avtalen registreres av ERP-leverandør)',
        'Testgebyr ved etablering: 1 000 kr (test uten giro) eller 1 600 kr ved etablering/endring',
        'Innbetaling Total / Egiro: 90 kr/mnd, 2,25 kr med KID og 2,50 kr uten KID/med melding',
        'Filforsendelse fra MPS: 5 kr. Transaksjonsliste per konto: 100 kr',
      ],
    },
    skjulteGebyrer: 'Middels',
    skjulteGebyrerHvorfor:
      'Høyeste nettbankpris blant de rene sparebankene, og filutveksling koster 1 500 kr å etablere pluss 5 kr per fil. CREMUL via Evry koster 2 000 kr i etablering og 350 kr/mnd, og OCR-testing kan gi betydelige engangsgebyrer.',
    kid: true,
    norskBank: true,
    detaljer: [
      'Ekstra bruker: 40 kr/mnd + 50 kr i innmeldingsavgift',
      'Fil inn og ut av Nettbank Bedrift (OCR, Egiro, remittering m.m.): 5 kr per fil',
      'CREMUL via Evry: 2 000 kr etablering + 350 kr/mnd',
      'Overgang fra uten til med filutveksling: 1 500 kr',
      'Utbetaling med KID: 2,25 kr',
    ],
    kilde: 'https://www.landkreditt.no/vare-priser/bank--og-betalingstjenester-for-bedrift/',
    kildeTekst: 'landkreditt.no/vare-priser/bedrift',
    sjekket: SJEKKET,
  },
  {
    id: 'sparebanken-norge',
    navn: 'Sparebanken Norge',
    tidligere: 'tidl. Sparebanken Vest og Sparebanken Sør',
    nettbank: {
      nok: 95,
      kortNote: 'basis kundeforhold (nettbank 0 kr)',
      note: 'basis kundeforhold 95 kr/mnd; selve standard nettbank bedrift med en bruker er 0 kr',
    },
    nettbankApi: {
      nok: 350,
      kortNote: 'inkl. basis kundeforhold',
      note: 'tillegg for regnskapsintegrasjon/filtjenester 350 kr/mnd (inkluderer eventuell pris for basis kundeforhold)',
    },
    oppstart: {
      nok: 0,
      kortNote: 'SFTP ISO20022: 10 000 kr',
      note: '0 kr for standard nettbank/integrasjon; egen SFTP-tilgang for ISO20022-filer koster 10 000 kr',
    },
    ocr: {
      stottet: true,
      maned: 95,
      etablering: 550,
      perKid: 2.25,
      perUtenKid: 2.5,
      filgebyr: 5,
      detaljer: [
        'OCR: 550 kr etablering, 95 kr/mnd og 2,25 kr per innbetaling med KID',
        'eGiro innbetaling og Innbetaling total: 550 kr etablering, 95 kr/mnd, 2,25 kr med KID og 2,50 kr uten KID',
        'Filforsendelse til og fra MPS: 5 kr per konto og fil',
        'Endring av avtale: 300 kr. Transaksjonslister fra MPS eller banken: 100 kr per liste',
      ],
    },
    skjulteGebyrer: 'Middels',
    skjulteGebyrerHvorfor:
      'Standard nettbank står til 0 kr, men forutsetter obligatorisk «basis kundeforhold» til 95 kr/mnd. Utbetaling med melding koster 5,50 kr, og både datteravtaler, ekstra brukere og OCR-filforsendelser kommer i tillegg.',
    kid: true,
    norskBank: true,
    detaljer: [
      'Basis kundeforhold (obligatorisk for vanlige bedrifter): 95 kr/mnd (inkludert i 350 kr-prisen for regnskapsintegrasjon)',
      'Ekstra bruker i standard nettbank: 50 kr/mnd',
      'Datteravtale: 100 kr/mnd uten integrasjon, 150 kr/mnd med regnskapsintegrasjon',
      'Utbetaling: 1,75 kr med KID, 2 kr lønn, 5,50 kr med melding eller strukturert info',
      'Egen SFTP-tilgang for ISO20022-betalingsfiler: 10 000 kr etablering. Bedriftskort: 300 kr/år + 2,50 kr per varekjøp',
    ],
    kilde: 'https://www.sparebankennorge.no/bedrift/prisliste-bedrift',
    kildeTekst: 'sparebankennorge.no/bedrift',
    sjekket: SJEKKET,
  },
  {
    id: 'handelsbanken',
    navn: 'Handelsbanken',
    nettbank: {
      nok: 250,
      kortNote: 'Nettbedrift, en bruker inkl.',
      note: 'Nettbedrift (inkl. Insight), en bruker inkludert',
    },
    nettbankApi: {
      nok: 500,
      kortNote: 'Nettbedrift + filtjenester',
      note: 'Nettbedrift (250 kr) + filtjenester (250 kr), faktureres samlet',
    },
    oppstart: {
      nok: 1500,
      kortNote: 'filtjenester (Nettbedrift 0 kr)',
      note: 'etableringspris for filtjenester (Nettbedrift uten filtjenester: 0 kr)',
    },
    ocr: {
      stottet: true,
      maned: 110,
      etablering: 800,
      perKid: 2.25,
      perUtenKid: 2.75,
      filgebyr: 6,
      kortNote: '120 kr/mnd og 850 kr fra 2027',
      detaljer: [
        'OCR Giro: 800 kr etablering (850 kr fra 1. jan. 2027), 110 kr/mnd (120 kr fra 2027) og 2,25 kr per innbetaling med KID',
        'Egiro / Innbetaling total: 800 kr etablering (850 kr fra 2027), 120 kr/mnd (130 kr fra 2027), 2,25 kr med KID og 2,75 kr uten KID',
        'Filforsendelser per oppdrag: 6 kr. Endring eller sletting av avtale: 550 kr (600 kr fra 2027)',
        'Manuelt registrert KID og transaksjonsliste A+B: 120 kr (130 kr fra 2027)',
        'Test av ny avtale/endring: 2 200 kr per påbegynt time (2 300 kr fra 2027)',
      ],
      kilde: 'https://www.handelsbanken.no/no/bedrift/prislister/prisliste-innbetalinger',
      kildeTekst: 'handelsbanken.no/bedrift/prisliste-innbetalinger',
    },
    skjulteGebyrer: 'Middels',
    skjulteGebyrerHvorfor:
      'Filtjenester dobler månedsprisen til 500 kr og koster 1 500 kr i etablering. OCR-prisene er også blant de høyeste, med varslet prisøkning fra 1. januar 2027 og høye gebyrer for endring og testing.',
    kid: true,
    norskBank: true,
    detaljer: [
      'Ekstra bruker utover 1: 40 kr/mnd',
      'Tilleggsavtale: 100 kr/mnd',
      'Kontoinformasjon fra utenlandsk bank: 150 kr/konto/mnd',
      'Host-to-host filkommunikasjon (SFTP): 5 000 kr/år (endres til 400 kr/mnd fra 1. jan. 2027)',
    ],
    kilde: 'https://www.handelsbanken.no/no/bedrift/prislister/prisliste-nettbedrift',
    kildeTekst: 'handelsbanken.no/bedrift',
    sjekket: SJEKKET,
  },
  {
    id: 'danske-bank',
    navn: 'Danske Bank',
    nettbank: {
      nok: 250,
      kortNote: 'District, per landmodul',
      note: 'District: kontoopplysninger og onlinetjenester, per landmodul',
    },
    nettbankApi: {
      nok: 550,
      kortNote: 'District med filoverføring',
      note: 'District med filoverføring, per landmodul',
    },
    oppstart: {
      nok: 5000,
      kortNote: '1 000 District + 4 000 API',
      note: '1 000 kr District + 4 000 kr API-integrasjon (eller 3 000 kr totalt for District med filoverføring)',
    },
    ocr: {
      stottet: true,
      maned: 130,
      etablering: 1645,
      perKid: 2.75,
      perUtenKid: 3,
      filgebyr: 6,
      kortNote: 'dyrest på OCR i oversikten',
      detaljer: [
        'OCR (prisliste 29. sep. 2026): 1 645 kr etablering/endring, 130 kr/mnd og 2,75 kr per KID (returinformasjon)',
        'eGiro (Cremul) / Innbetaling total: 1 645 kr etablering, 130 kr/mnd (hvis OCR ikke brukes), 2,75 kr med KID og 3,00 kr uten KID',
        'Filforsendelse: 6 kr per oppdrag. Sletting av avtale: 440 kr',
        'Test OCR: 1 860 kr. Transaksjonsliste: 130 kr per liste. Manuelt registrert KID: 105 kr',
      ],
    },
    skjulteGebyrer: 'Høy',
    skjulteGebyrerHvorfor:
      'Dyreste oppstart og dyreste OCR-avtale i oversikten: 4 000 kr i engangsgebyr for API-integrasjon, 1 645 kr bare for å etablere OCR og 2,75 kr per KID-innbetaling. District prises per landmodul, og rapportmoduler kommer i tillegg.',
    kid: true,
    norskBank: true,
    detaljer: [
      'API-integrasjon, engangsgebyr for etablering: 4 000 kr (eks. mva)',
      'Etablering District med filoverføring: 3 000 kr',
      'Ekstra foretak på samme avtale: 1 000 kr etablering + 100 kr/mnd',
      'Statistikk og rapporter: 110 kr/mnd (bedrift) / 330 kr/mnd (konsern)',
      'Cash Flow Forecast: 790 kr/mnd (inkl. 2 brukere) + 250 kr per ekstra bruker (eks. mva)',
    ],
    kilde: 'https://danskebank.no/bedrift/kundeservice/priser-og-vilkaar',
    kildeTekst: 'danskebank.no/bedrift/priser',
    sjekket: SJEKKET,
  },
  {
    id: 'lunar',
    navn: 'Lunar Business',
    tidligere: 'dansk e-pengeforetak, ikke norsk bank',
    nettbank: {
      nok: 69,
      kortNote: 'Solo, for enkeltpersonforetak',
      note: 'Solo-pakke for enkeltpersonforetak (ENK)',
    },
    nettbankApi: {
      nok: null,
      kortNote: 'ingen integrasjon, kun CSV',
      note: 'ingen bankintegrasjon mot norske regnskapssystemer, bare manuell CSV-eksport',
    },
    oppstart: {
      nok: 0,
      kortNote: 'gratis registrering',
      note: '0 kr i registrering og etablering',
    },
    ocr: {
      stottet: false,
      maned: null,
      etablering: null,
      perKid: null,
      kortNote: 'ingen norsk OCR-avtale',
      detaljer: [
        'Lunar er en dansk utfordrerbank og er ikke tilkoblet norsk Nets/MPS OCR-avtale',
        'Du kan ikke sende ut fakturaer med norsk KID som avstemmes automatisk i banken',
        'Kunder må betale med fakturanummer i meldingsfeltet, og hver innbetaling må avstemmes manuelt',
      ],
    },
    skjulteGebyrer: 'Lav',
    skjulteGebyrerHvorfor:
      'Selve prisen er lav og flat uten oppstartsgebyr, men det finnes verken regnskapsintegrasjon eller OCR/KID-avtale å kjøpe. Den reelle kostnaden er manuelt arbeid med avstemming og CSV-eksport.',
    kid: false,
    norskBank: false,
    detaljer: [
      'Ingen KID/OCR-innbetaling og ingen norsk OCR-avtale',
      'Ingen bankintegrasjon mot norske regnskapssystemer; kontoutskrift eksporteres som CSV',
      'Inkluderer Visa-kort og 3 % innskuddsrente inntil 1 mill. kr',
    ],
    kilde: 'https://www.lunar.app/no/bedrift/priser',
    kildeTekst: 'lunar.app/no/bedrift/priser',
    sjekket: SJEKKET,
  },
];

/** Rangeringsvekt for sortering, i samme rekkefølge som skalaen leses. */
export const gebyrRangering: Record<SkjulteGebyrer, number> = {
  Ingen: 0,
  Lav: 1,
  Middels: 2,
  Høy: 3,
};

export function formaterKr(pris: Pris): string {
  if (pris.nok === null) return 'Ikke oppgitt';
  if (pris.nok === 0) return '0 kr';
  return `${pris.nok.toLocaleString('nb-NO')} kr`;
}

export function formaterBelop(nok: number | null): string {
  if (nok === null) return 'Ikke oppgitt';
  if (nok === 0) return '0 kr';
  const harOre = !Number.isInteger(nok);
  const formatted = nok.toLocaleString('nb-NO', {
    minimumFractionDigits: harOre ? 2 : 0,
    maximumFractionDigits: 2,
  });
  return `${formatted} kr`;
}

export function formaterOre(nok: number | null): string {
  if (nok === null) return 'Ikke oppgitt';
  if (nok === 0) return '0 kr';
  const formatted = nok.toLocaleString('nb-NO', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${formatted} kr`;
}
