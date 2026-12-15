/**
 * Client-side Kontohjelp helpers, route-to-help fallback mapping, Norwegian
 * search normalisation, keyboard shortcut guard and safe DOM markdown rendering.
 *
 * Kept lightweight so BaseLayout can import it on every page without pulling
 * the 260+ raw markdown help articles into every bundle. Build-time article
 * indexing lives in `lib/helpindex.ts` (server/frontmatter only), and full
 * article bodies are fetched on demand from the same-origin prerendered
 * `/llms/help/<area>/<topic>.md` files when a user clicks an article.
 */

import type {
  KontohjelpAppliesTo,
  KontohjelpGlossaryTerm,
  KontohjelpScenario,
  KontohjelpTaxDeductible,
} from './api';

export interface HelpArticleMeta {
  slug: string;
  area: string;
  areaLabel: string;
  title: string;
  description: string;
  pages: string[];
  url: string;
}

export interface ParsedHelpArticle {
  title: string;
  description: string;
  pages: string[];
  skill: string | null;
  body: string;
}

export interface RouteHelpFallback {
  route: string;
  pageTitle: string;
  summary: string;
  suggestedQueries: string[];
}

export const HELP_AREA_LABELS: Record<string, string> = {
  'getting-started': 'Kom i gang',
  overview: 'Oversikt og frister',
  payments: 'Betaling og bilag',
  travel: 'Reise og kjørebok',
  vouchers: 'Bilag',
  reports: 'Regnskap og budsjett',
  analysis: 'Analyse og KI-revisor',
  invoices: 'Faktura, tilbud og timer',
  'customers-and-suppliers': 'Kunder og leverandører',
  bank: 'Bankavstemming',
  vat: 'Merverdiavgift (MVA)',
  'opening-balance-and-year-end': 'Årsavslutning og periodisering',
  'tax-return': 'Skattemelding',
  shareholders: 'Aksjonærregister (RF-1086)',
  'annual-accounts': 'Årsregnskap (RR-0002)',
  payroll: 'Lønn og a-melding',
  'chart-of-accounts': 'Kontoplan',
  departments: 'Avdelinger og prosjekter',
  farming: 'Landbruk',
  'saf-t': 'SAF-T og eksport',
  'company-and-access': 'Selskap og tilgang',
  ai: 'KI og integrasjoner',
  'your-account': 'Din konto',
  feedback: 'Tilbakemelding',
};

export const APP_PATH_LABELS: Record<string, string> = {
  '/': 'Oversikt',
  '/kontantstrom/': 'Før under Betaling',
  '/faktura/': 'Gå til Faktura',
  '/tilbud/': 'Gå til Tilbud og ordre',
  '/produkter/': 'Gå til Produktregister',
  '/timer/': 'Gå til Timer og prosjekter',
  '/leverandorfaktura/': 'Før leverandørfaktura',
  '/innkommende/': 'Gå til Mottatt',
  '/bank/': 'Gå til Bankavstemming',
  '/reise/': 'Før under Reise og kjørebok',
  '/lonn/': 'Gå til Lønn',
  '/amelding/': 'Gå til A-melding',
  '/mva/': 'Gå til Mva-melding',
  '/mva-justeringer/': 'Gå til Mva-justeringer',
  '/regnskap/': 'Se i Regnskap',
  '/budsjett/': 'Gå til Budsjett',
  '/analyse/': 'Gå til Analyse',
  '/periodisering/': 'Opprett periodisering',
  '/perioder/': 'Gå til Periodelås',
  '/anlegg/': 'Registrer under Anlegg',
  '/arsavslutning/': 'Gå til Årsavslutning',
  '/skattemelding/': 'Gå til Skattemelding',
  '/verdipapirer/': 'Gå til Verdipapirer og formue',
  '/aksjonaer/': 'Gå til Aksjonærregister',
  '/aarsregnskap/': 'Gå til Årsregnskap',
  '/kontoplan/': 'Åpne Kontoplan',
  '/avdelinger/': 'Gå til Avdelinger',
  '/parter/': 'Gå til Parter',
  '/frister/': 'Se Frister',
  '/meldinger/': 'Se Meldinger og krav',
  '/saft/': 'Gå til SAF-T',
  '/klienter/': 'Gå til Klientoversikt',
  '/webhooks/': 'Gå til Webhooks',
  '/organisasjon/': 'Innstillinger for selskapet',
  '/bilag/': 'Se Bilag',
  '/inngaende-balanse/': 'Gå til Inngående balanse',
  '/manuelt-bilag/': 'Før manuelt bilag',
  '/likviditet/': 'Se Likviditetsprognose',
  '/oppgjor/': 'Gå til Oppgjør og Z-rapport',
  '/laan/': 'Gå til Lån og utbytte',
  '/attestering/': 'Gå til Attestering',
  '/avstemming/': 'Gå til Avstemming',
  '/kontohjelp/': 'Åpne Kontohjelp',
  '/kid-og-ocr/': 'OCR-avtale og KID i banken',
};

export const ROUTE_HELP_FALLBACK: Record<string, RouteHelpFallback> = {
  '/': {
    route: '/',
    pageTitle: 'Oversikt',
    summary:
      'Her ser du årets tall, bankbeholdning, neste frister og snarveier til alle sidene i Myntos.',
    suggestedQueries: ['programvare utland', 'mva-oppgjør', 'hjemmekontor'],
  },
  '/kontantstrom/': {
    route: '/kontantstrom/',
    pageTitle: 'Betaling (kontantstrøm)',
    summary:
      'Før inn- og utbetalinger med bilag. Last opp kvittering eller PDF for forslag, eller søk under for å finne riktig konto og mva-kode.',
    suggestedQueries: ['programvare utland', 'overtidsmat', 'representasjon', 'pc under 30 000'],
  },
  '/faktura/': {
    route: '/faktura/',
    pageTitle: 'Faktura',
    summary:
      'Lag og send salgsfakturaer (PDF og EHF), lag kreditnota, følg innbetalinger, send purring og bokfør tap på fordring.',
    suggestedQueries: ['salgsinntekt', 'tap på fordring', 'purregebyr', 'valuta'],
  },
  '/tilbud/': {
    route: '/tilbud/',
    pageTitle: 'Tilbud og ordre',
    summary: 'Lag tilbud og ordrebekreftelser og gjør dem om til fakturautkast med ett klikk.',
    suggestedQueries: ['salgsinntekt', 'forskudd fra kunde'],
  },
  '/produkter/': {
    route: '/produkter/',
    pageTitle: 'Produktregister',
    summary: 'Lagre faste varer og tjenester med nettopris, mva-kode og salgskonto.',
    suggestedQueries: ['salgsinntekt', 'varekjøp'],
  },
  '/timer/': {
    route: '/timer/',
    pageTitle: 'Timer og prosjekter',
    summary: 'Før timer per prosjekt, legg inn utlegg med påslag og fakturer ufakturerte timer.',
    suggestedQueries: ['salgsinntekt', 'utlegg'],
  },
  '/leverandorfaktura/': {
    route: '/leverandorfaktura/',
    pageTitle: 'Leverandørfakturaer',
    summary: 'Registrer ubetalte leverandørfakturaer på 2400 og hold oversikt over forfall og betaling.',
    suggestedQueries: ['varekjøp', 'husleie', 'programvare utland', 'vareimport'],
  },
  '/innkommende/': {
    route: '/innkommende/',
    pageTitle: 'Mottatt (EHF og e-post)',
    summary: 'Kontroller og bokfør leverandørfakturaer mottatt som e-faktura (EHF) eller på e-post.',
    suggestedQueries: ['varekjøp', 'programvare', 'strøm', 'husleie'],
  },
  '/bank/': {
    route: '/bank/',
    pageTitle: 'Bankavstemming',
    summary: 'Importer camt.053 fra banken, koble linjer til bilag/fakturaer og lag bankregler.',
    suggestedQueries: ['bankgebyr', 'renteinntekt', 'lån og renter', 'mva-oppgjør'],
  },
  '/reise/': {
    route: '/reise/',
    pageTitle: 'Reise, utlegg og kjørebok',
    summary: 'Før reiseregninger med 2026-satser, utlegg mot 2910 og ENK-kjørebok (inntil 6 000 km).',
    suggestedQueries: ['diett', 'kilometergodtgjørelse', 'kjørebok', 'hotell', 'parkering'],
  },
  '/lonn/': {
    route: '/lonn/',
    pageTitle: 'Lønn',
    summary:
      'Kjør fastlønn med skattekort, feriepenger, AGA og OTP. Fra 2026 betales forskuddstrekk direkte til Skatteetaten.',
    suggestedQueries: ['lønn', 'gaver til ansatte', 'overtidsmat', 'yrkesskadeforsikring'],
  },
  '/amelding/': {
    route: '/amelding/',
    pageTitle: 'A-melding',
    summary: 'Send månedlig A02 til Skatteetaten, sjekk betalings-KID i A03 og avstem A07.',
    suggestedQueries: ['lønn', 'diett', 'kilometergodtgjørelse'],
  },
  '/mva/': {
    route: '/mva/',
    pageTitle: 'Mva-melding',
    summary: 'Kontroller mva-grunnlaget for terminen, sjekk avvik og send meldingen via Altinn.',
    suggestedQueries: ['mva-oppgjør', 'programvare utland', 'vareimport', 'annonser utland'],
  },
  '/mva-justeringer/': {
    route: '/mva-justeringer/',
    pageTitle: 'Mva-justeringer',
    summary: 'Før tap på krav, privat uttak og justering av fradrag på kapitalvarer.',
    suggestedQueries: ['tap på fordring', 'salg av driftsmiddel'],
  },
  '/regnskap/': {
    route: '/regnskap/',
    pageTitle: 'Regnskap og rapporter',
    summary: 'Resultatregnskap, balanse, saldobalanse, hovedbok, reskontro og mva-spesifikasjon.',
    suggestedQueries: ['periodisering', 'driftsmiddel', 'salgsinntekt'],
  },
  '/budsjett/': {
    route: '/budsjett/',
    pageTitle: 'Budsjett',
    summary: 'Sett opp års- og månedsbudsjett og følg avvik mot faktiske regnskapstall.',
    suggestedQueries: ['salgsinntekt', 'husleie', 'lønn'],
  },
  '/analyse/': {
    route: '/analyse/',
    pageTitle: 'Analyse og KI-revisor',
    summary: 'Følg utviklingen mot i fjor og bruk KI-revisor til å finne mulige feilføringer.',
    suggestedQueries: ['representasjon', 'programvare utland', 'driftsmiddel'],
  },
  '/periodisering/': {
    route: '/periodisering/',
    pageTitle: 'Periodisering',
    summary: 'Fordel forskuddsbetalte kostnader (1700) og uopptjent inntekt (2970) over måneder.',
    suggestedQueries: ['periodisering', 'forsikring', 'programvare'],
  },
  '/perioder/': {
    route: '/perioder/',
    pageTitle: 'Periodelås og hendelseslogg',
    summary: 'Lås avstemte måneder og se hendelsesloggen for alle endringer i bøkene.',
    suggestedQueries: ['mva-oppgjør', 'periodisering'],
  },
  '/anlegg/': {
    route: '/anlegg/',
    pageTitle: 'Anlegg og avskrivning',
    summary: 'Registrer driftsmidler fra 30 000 kr, beregn saldoavskrivning og før salg/utrangering.',
    suggestedQueries: ['driftsmiddel', 'pc under 30 000', 'salg av driftsmiddel'],
  },
  '/arsavslutning/': {
    route: '/arsavslutning/',
    pageTitle: 'Årsavslutning',
    summary: 'Beregn skatt, disponering og avslutt året slik at skattemelding og årsregnskap kan lages.',
    suggestedQueries: ['forskuddsskatt', 'utbytte', 'privatuttak'],
  },
  '/skattemelding/': {
    route: '/skattemelding/',
    pageTitle: 'Skattemelding',
    summary: 'Bygg næringsspesifikasjon og skattemelding for AS eller ENK og lever via Altinn.',
    suggestedQueries: ['forskuddsskatt', 'hjemmekontor', 'representasjon'],
  },
  '/verdipapirer/': {
    route: '/verdipapirer/',
    pageTitle: 'Verdipapirer og formue',
    summary:
      'Registrer eide aksjer og fond med fritaksmetoden og årlige formuesverdier for fast eiendom og aksjer.',
    suggestedQueries: ['utbytte', 'aksjekapital', 'forskuddsskatt'],
  },
  '/aksjonaer/': {
    route: '/aksjonaer/',
    pageTitle: 'Aksjonærregister (RF-1086)',
    summary: 'Oppdater aksjeeierboken, registrer utbytte og lever RF-1086 innen 31. januar.',
    suggestedQueries: ['utbytte', 'aksjekapital'],
  },
  '/aarsregnskap/': {
    route: '/aarsregnskap/',
    pageTitle: 'Årsregnskap (RR-0002)',
    summary: 'Lag årsregnskap med noter og protokoller og send til Regnskapsregisteret via Altinn 3.',
    suggestedQueries: ['utbytte', 'forskuddsskatt', 'aksjekapital'],
  },
  '/kontoplan/': {
    route: '/kontoplan/',
    pageTitle: 'Kontoplan',
    summary: 'Se og tilpass bedriftens NS 4102-kontoer og postene i næringsspesifikasjonen.',
    suggestedQueries: ['representasjon', 'utbytte', 'driftsmiddel', 'landbruk'],
  },
  '/avdelinger/': {
    route: '/avdelinger/',
    pageTitle: 'Avdelinger og prosjekter',
    summary: 'Følg resultatet per avdeling, prosjekt eller NIBIO-driftsgren.',
    suggestedQueries: ['salgsinntekt', 'landbruk'],
  },
  '/parter/': {
    route: '/parter/',
    pageTitle: 'Kunder og leverandører',
    summary: 'Hold oversikt over kunder og leverandører med organisasjonsnummer og adresse.',
    suggestedQueries: ['salgsinntekt', 'varekjøp'],
  },
  '/frister/': {
    route: '/frister/',
    pageTitle: 'Frister',
    summary: 'Alle lovpålagte frister for mva, a-melding, skatt og årsregnskap, med .ics-kalender.',
    suggestedQueries: ['mva-oppgjør', 'forskuddsskatt', 'lønn'],
  },
  '/meldinger/': {
    route: '/meldinger/',
    pageTitle: 'Meldinger og krav',
    summary: 'Les meldinger fra Altinn Dialogporten og sjekk åpne krav hos Skatteetaten.',
    suggestedQueries: ['mva-oppgjør', 'forskuddsskatt'],
  },
  '/saft/': {
    route: '/saft/',
    pageTitle: 'SAF-T og dataeksport',
    summary: 'Eksporter SAF-T Financial, komplett ZIP-arkiv med bilag og § 7-5-melding.',
    suggestedQueries: ['stiftelseskostnader'],
  },
  '/klienter/': {
    route: '/klienter/',
    pageTitle: 'Klientoversikt',
    summary: 'Samlet oversikt over alle klienter du har tilgang til, med status og Altinn-import.',
    suggestedQueries: ['regnskapsfører'],
  },
  '/webhooks/': {
    route: '/webhooks/',
    pageTitle: 'Utgående webhooks',
    summary: 'Send signerte sanntidsvarsler til egne systemer ved fakturaer, betalinger og bilag.',
    suggestedQueries: ['programvare'],
  },
  '/organisasjon/': {
    route: '/organisasjon/',
    pageTitle: 'Innstillinger for selskapet',
    summary: 'Bankkontonumre, mva-status, e-faktura (EHF), medlemmer, revisor, KI og API-nøkler.',
    suggestedQueries: ['stiftelseskostnader', 'mva-oppgjør'],
  },
  '/bilag/': {
    route: '/bilag/',
    pageTitle: 'Bilag',
    summary: 'Se alle bokførte bilag fra alle journaler og filtrer på konto eller år.',
    suggestedQueries: ['periodisering', 'mva-oppgjør'],
  },
  '/likviditet/': {
    route: '/likviditet/',
    pageTitle: 'Likviditetsprognose',
    summary: 'Forventet kontantstrøm og banksaldo de neste 30 til 180 dagene.',
    suggestedQueries: ['mva-oppgjør', 'forskuddsskatt', 'lønn'],
  },
  '/oppgjor/': {
    route: '/oppgjor/',
    pageTitle: 'Betalingsoppgjør og dagsoppgjør',
    summary: 'Importer Vipps/Stripe/Klarna-oppgjør eller bokfør dagsoppgjør (Z-rapport).',
    suggestedQueries: ['bankgebyr', 'salgsinntekt'],
  },
  '/laan/': {
    route: '/laan/',
    pageTitle: 'Lån og utbytte',
    summary: 'Låneregister med nedbetalingsplan, terminbokføring og utbytte for AS (8920/2800).',
    suggestedQueries: ['lån', 'utbytte', 'bankgebyr'],
  },
  '/attestering/': {
    route: '/attestering/',
    pageTitle: 'Attestering',
    summary: 'Godkjenningsflyt med beløpsgrenser, to-trinns attestering og betalingsblokkering.',
    suggestedQueries: ['varekjøp', 'leverandør'],
  },
  '/avstemming/': {
    route: '/avstemming/',
    pageTitle: 'Avstemming og skatteoppgjør',
    summary: 'Kontroller alle nøkkelkonti, eksporter revisorpakke (ZIP) og bokfør skatteoppgjør.',
    suggestedQueries: ['forskuddsskatt', 'mva-oppgjør', 'bankavstemming'],
  },
  '/inngaende-balanse/': {
    route: '/inngaende-balanse/',
    pageTitle: 'Inngående balanse',
    summary: 'Legg inn startbalansen fra forrige regnskapsår eller importer fra SAF-T.',
    suggestedQueries: ['aksjekapital', 'lån'],
  },
  '/tidligere-program/': {
    route: '/tidligere-program/',
    pageTitle: 'Hent fra tidligere program',
    summary: 'Ta med tidligere år fra Fiken, Tripletex, PowerOffice Go eller Conta via SAF-T.',
    suggestedQueries: ['aksjekapital'],
  },
  '/manuelt-bilag/': {
    route: '/manuelt-bilag/',
    pageTitle: 'Manuelt bilag',
    summary: 'Før frie debet- og kreditposteringer med skriftlig begrunnelse.',
    suggestedQueries: ['hjemmekontor', 'forskuddsskatt', 'utbytte', 'aksjekapital'],
  },
  '/godkjenning/': {
    route: '/godkjenning/',
    pageTitle: 'Godkjenning',
    summary: 'Kontroller og godkjenn eller avvis handlinger forberedt av en tilkoblet KI-agent.',
    suggestedQueries: ['programvare utland', 'salgsinntekt'],
  },
  '/ki/': {
    route: '/ki/',
    pageTitle: 'KI-samtale med regnskapet',
    summary: 'Still spørsmål om regnskapet i vanlig norsk. Kjører i Norge og EU uten modelltrening.',
    suggestedQueries: ['representasjon', 'programvare utland', 'driftsmiddel'],
  },
  '/kontohjelp/': {
    route: '/kontohjelp/',
    pageTitle: 'Kontohjelp og regnskapsordbok',
    summary: 'Søk i vanlige bokføringssituasjoner, NS 4102-kontoplanen, ordboken og hjelpeartiklene.',
    suggestedQueries: ['programvare utland', 'overtidsmat', 'hjemmekontor', 'representasjon'],
  },
  '/kid-og-ocr/': {
    route: '/kid-og-ocr/',
    pageTitle: 'OCR-avtale og KID i banken',
    summary: 'Veiledning for å bestille OCR-avtale i norske banker, velge KID-lengde og skru på KID i Myntos.',
    suggestedQueries: ['bankgebyr', 'salgsinntekt', 'mva-oppgjør'],
  },
};

/** Compact offline fallback scenarios used when the API cannot be reached. */
export const OFFLINE_SCENARIOS: readonly KontohjelpScenario[] = [
  {
    id: 'programvare-utland',
    title: 'Programvare og skytjenester fra utlandet (SaaS)',
    keywords: ['utland', 'saas', 'programvare', 'openai', 'github', 'aws', 'omvendt avgiftsplikt', 'kode 86'],
    summary:
      'Fjernleverbare tjenester fra utlandet faktureres uten norsk mva. Mva-registrerte bedrifter fører på 6810 med omvendt avgiftsplikt (kode 86 ved fradragsrett, kode 87 uten).',
    recommended_account: '6810',
    recommended_account_name: 'Datakostnad og programvare',
    alternative_accounts: [{ number: '7320', description: 'Reklame og markedsføring', in_company_chart: null }],
    vat_rule: 'Omvendt avgiftsplikt 25 %: kode 86 (med fradragsrett) eller kode 87 (uten).',
    vat_note_for_company: null,
    tax_deductible: 'ja',
    applies_to: 'alle',
    applies_to_company: null,
    in_company_chart: null,
    legal_ref: 'Merverdiavgiftsloven § 3-30 og § 11-3',
    app_path: '/kontantstrom/',
  },
  {
    id: 'representasjon-kundemiddag',
    title: 'Representasjon, kundemiddag og forretningslunsj',
    keywords: ['representasjon', 'kundemiddag', 'restaurant', 'middag', 'bevertning', 'alkohol'],
    summary:
      'Mat og drikke for kunder og forretningsforbindelser er normalt ikke fradragsberettiget og gir aldri mva-fradrag. Før på 7360 med mva-kode 0 og noter deltakere og formål.',
    recommended_account: '7360',
    recommended_account_name: 'Representasjon, ikke fradragsberettiget',
    alternative_accounts: [{ number: '7350', description: 'Representasjon, fradragsberettiget', in_company_chart: null }],
    vat_rule: 'Ingen mva-fradrag (kode 0).',
    vat_note_for_company: null,
    tax_deductible: 'nei',
    applies_to: 'alle',
    applies_to_company: null,
    in_company_chart: null,
    legal_ref: 'Skatteloven § 6-21, mval. § 8-3',
    app_path: '/kontantstrom/',
  },
  {
    id: 'overtidsmat',
    title: 'Overtidsmat til ansatte',
    keywords: ['overtidsmat', 'overtid', 'pizza', 'mat på jobb'],
    summary:
      'Skattefri opptil 200 kr ved sammenhengende fravær minst 10 timer. Føres på 5910 (eller 7790). Ingen mva-fradrag.',
    recommended_account: '5910',
    recommended_account_name: 'Kantinekostnad og overtidsmat',
    alternative_accounts: [{ number: '7790', description: 'Annen driftskostnad', in_company_chart: null }],
    vat_rule: 'Ingen mva-fradrag (kode 0).',
    vat_note_for_company: null,
    tax_deductible: 'ja',
    applies_to: 'alle',
    applies_to_company: null,
    in_company_chart: null,
    legal_ref: 'FSFIN § 5-15-5, mval. § 8-3 bokstav d',
    app_path: '/kontantstrom/',
  },
  {
    id: 'pc-mobil-under-30000',
    title: 'PC, mobil og utstyr under 30 000 kr',
    keywords: ['pc', 'mac', 'laptop', 'mobil', 'utstyr', '30000', '30 000'],
    summary:
      'Utstyr under 30 000 kr (ekskl. fradragsberettiget mva) eller med levetid under 3 år kostnadsføres direkte på 6500 eller 6551.',
    recommended_account: '6500',
    recommended_account_name: 'Verktøy og inventar',
    alternative_accounts: [{ number: '6551', description: 'Datautstyr og PC, ikke aktivert (under 30 000 kr)', in_company_chart: null }],
    vat_rule: '25 % inngående mva (kode 1).',
    vat_note_for_company: null,
    tax_deductible: 'ja',
    applies_to: 'alle',
    applies_to_company: null,
    in_company_chart: null,
    legal_ref: 'Skatteloven § 14-40',
    app_path: '/kontantstrom/',
  },
  {
    id: 'driftsmiddel-over-30000',
    title: 'PC, maskiner og utstyr fra 30 000 kr (aktivering)',
    keywords: ['aktivering', 'driftsmiddel', 'saldogruppe', 'avskrivning', 'over 30000'],
    summary:
      'Kjøp fra 30 000 kr med levetid minst 3 år aktiveres på balansen (1280 for PC saldogruppe a, 1250 for inventar saldogruppe d) og registreres under /anlegg/.',
    recommended_account: '1250',
    recommended_account_name: 'Inventar og utstyr',
    alternative_accounts: [{ number: '1280', description: 'Kontormaskiner o.l. (saldogruppe a)', in_company_chart: null }],
    vat_rule: '25 % inngående mva (kode 1) fradragsføres ved kjøp.',
    vat_note_for_company: null,
    tax_deductible: 'ja',
    applies_to: 'alle',
    applies_to_company: null,
    in_company_chart: null,
    legal_ref: 'Skatteloven § 14-40 og § 14-43',
    app_path: '/anlegg/',
  },
  {
    id: 'telefon-mobil',
    title: 'Telefon og mobilabonnement',
    keywords: ['telefon', 'mobil', 'internett', 'bredbånd', 'ekom'],
    summary:
      'Føres på 6900. Ved privat bruk av bedriftsbetalt mobil/bredbånd gjelder ekom-sjablongen (4 392 kr/år) og mva-fradrag kun på næringsdelen.',
    recommended_account: '6900',
    recommended_account_name: 'Telefon og internett',
    alternative_accounts: [],
    vat_rule: '25 % inngående mva (kode 1) på næringsdelen.',
    vat_note_for_company: null,
    tax_deductible: 'ja',
    applies_to: 'alle',
    applies_to_company: null,
    in_company_chart: null,
    legal_ref: 'FSFIN § 5-12-20, mval. § 8-1 og § 8-2',
    app_path: '/kontantstrom/',
  },
  {
    id: 'bankgebyr-kortgebyr',
    title: 'Bankgebyr, kortgebyr og betalingsformidling',
    keywords: ['bankgebyr', 'gebyr', 'vipps', 'stripe', 'kortgebyr', '7770'],
    summary: 'Månedsgebyr, kortinnløsning og transaksjonsgebyrer føres på 7770 uten mva.',
    recommended_account: '7770',
    recommended_account_name: 'Bank- og kortgebyr',
    alternative_accounts: [],
    vat_rule: 'Ingen merverdiavgift (kode 0).',
    vat_note_for_company: null,
    tax_deductible: 'ja',
    applies_to: 'alle',
    applies_to_company: null,
    in_company_chart: null,
    legal_ref: 'Merverdiavgiftsloven § 3-6',
    app_path: '/kontantstrom/',
  },
  {
    id: 'hjemmekontor-enk',
    title: 'Hjemmekontor i enkeltpersonforetak (ENK)',
    keywords: ['hjemmekontor', 'enk', 'standardfradrag'],
    summary: 'Standardfradrag på 2 250 kr eller faktiske utgifter etter areal for eget kontorrom. Føres på 6300 mot 2060 uten mva.',
    recommended_account: '6300',
    recommended_account_name: 'Leie av lokaler',
    alternative_accounts: [{ number: '2060', description: 'Privatkonto', in_company_chart: null }],
    vat_rule: 'Ingen merverdiavgift (kode 0).',
    vat_note_for_company: null,
    tax_deductible: 'ja',
    applies_to: 'ENK',
    applies_to_company: null,
    in_company_chart: null,
    legal_ref: 'Skatteloven § 6-1, FSFIN § 6-1-3',
    app_path: '/manuelt-bilag/',
  },
  {
    id: 'mva-oppgjor',
    title: 'Mva-oppgjør (betale eller få tilbake mva)',
    keywords: ['mva', 'mva-oppgjør', 'betale mva', 'skatteetaten', '2740'],
    summary: 'Betaling eller utbetaling av levert mva-melding føres mot 2740 Oppgjørskonto merverdiavgift med kode 0.',
    recommended_account: '2740',
    recommended_account_name: 'Oppgjørskonto merverdiavgift',
    alternative_accounts: [],
    vat_rule: 'Ingen merverdiavgift (kode 0).',
    vat_note_for_company: null,
    tax_deductible: 'nei',
    applies_to: 'alle',
    applies_to_company: null,
    in_company_chart: null,
    legal_ref: 'NS 4102 konto 2740',
    app_path: '/mva/',
  },
];

export const OFFLINE_GLOSSARY: readonly KontohjelpGlossaryTerm[] = [
  {
    id: 'debet-og-kredit',
    term: 'Debet og kredit',
    short_definition:
      'De to sidene i dobbel bokføring. Eiendeler og kostnader øker på debet; inntekter, gjeld og egenkapital øker på kredit.',
    example: '1 000 kr husleie betalt fra bank: debet 6300, kredit 1920.',
    related_path: '/manuelt-bilag/',
  },
  {
    id: 'omvendt-avgiftsplikt',
    term: 'Omvendt avgiftsplikt (snudd avregning)',
    short_definition:
      'Kjøperen beregner og rapporterer mva selv ved kjøp av fjernleverbare tjenester fra utlandet (kode 86/87) og ved vareimport (kode 81/83).',
    example: 'En SaaS-faktura fra utlandet på 1 000 kr føres med kode 86 slik at utgående og inngående mva går i null.',
    related_path: '/mva/',
  },
  {
    id: 'periodisering',
    term: 'Periodisering',
    short_definition:
      'Å fordele en kostnad eller inntekt over de månedene den faktisk gjelder, ved hjelp av balansekonto 1700 eller 2970.',
    example: 'En årsforsikring på 12 000 kr fordeles med 1 000 kr per måned på /periodisering/.',
    related_path: '/periodisering/',
  },
];

/** Normalise a site pathname to `/path/` (or `/`). */
export function normalizeRoutePath(pathname: string): string {
  const clean = pathname.trim().split('?')[0]?.split('#')[0] ?? '';
  if (clean === '' || clean === '/') return '/';
  const withLead = clean.startsWith('/') ? clean : `/${clean}`;
  return withLead.endsWith('/') ? withLead : `${withLead}/`;
}

/** Return the offline route-help metadata for a pathname, falling back to parent or `/`. */
export function fallbackRouteHelp(pathname: string): RouteHelpFallback {
  const norm = normalizeRoutePath(pathname);
  const exact = ROUTE_HELP_FALLBACK[norm];
  if (exact !== undefined) return exact;
  const parts = norm.split('/').filter(Boolean);
  while (parts.length > 0) {
    parts.pop();
    const candidate = parts.length === 0 ? '/' : `/${parts.join('/')}/`;
    const match = ROUTE_HELP_FALLBACK[candidate];
    if (match !== undefined) return match;
  }
  return ROUTE_HELP_FALLBACK['/']!;
}

/** Fold Norwegian characters to ASCII variants so client-side search matches æ/ø/å and ae/oe/aa. */
export function normalizeNorwegianSearch(text: string): string {
  return text
    .toLowerCase()
    .trim()
    .replace(/(\d)\s+(?=\d{3}\b)/g, '$1')
    .replace(/æ/g, 'a')
    .replace(/ø/g, 'o')
    .replace(/å/g, 'a')
    .replace(/ae/g, 'a')
    .replace(/oe/g, 'o')
    .replace(/aa/g, 'a');
}

export function searchOfflineScenarios(query: string): KontohjelpScenario[] {
  const norm = normalizeNorwegianSearch(query);
  if (norm === '') return [...OFFLINE_SCENARIOS];
  const tokens = norm.split(/[^0-9a-z]+/).filter(Boolean);
  if (tokens.length === 0) return [...OFFLINE_SCENARIOS];

  return OFFLINE_SCENARIOS.filter((scenario) => {
    const blob = normalizeNorwegianSearch(
      [
        scenario.title,
        scenario.recommended_account,
        scenario.recommended_account_name,
        scenario.summary,
        scenario.vat_rule,
        ...scenario.keywords,
        ...scenario.alternative_accounts.map((a) => `${a.number} ${a.description}`),
      ].join(' '),
    );
    return tokens.every((tok) => blob.includes(tok));
  });
}

export function searchHelpArticles(
  articles: readonly HelpArticleMeta[],
  query: string,
): HelpArticleMeta[] {
  const norm = normalizeNorwegianSearch(query);
  if (norm === '') return [...articles];
  const tokens = norm.split(/[^0-9a-z]+/).filter(Boolean);
  if (tokens.length === 0) return [...articles];

  const scored: Array<{ score: number; article: HelpArticleMeta }> = [];
  for (const article of articles) {
    const title = normalizeNorwegianSearch(article.title);
    const desc = normalizeNorwegianSearch(article.description);
    const area = normalizeNorwegianSearch(`${article.areaLabel} ${article.area} ${article.pages.join(' ')}`);
    let score = 0;
    let matched = 0;
    for (const tok of tokens) {
      let best = 0;
      if (title.includes(tok)) best = Math.max(best, 100);
      if (desc.includes(tok)) best = Math.max(best, 60);
      if (area.includes(tok)) best = Math.max(best, 40);
      if (best > 0) {
        matched += 1;
        score += best;
      }
    }
    if (matched === tokens.length) {
      scored.push({ score, article });
    }
  }
  scored.sort((a, b) => b.score - a.score || a.article.title.localeCompare(b.article.title, 'nb'));
  return scored.map((entry) => entry.article);
}

/** Parse the single-line `---` frontmatter block used by every help article in docs/agents/help/. */
export function parseHelpFrontmatter(raw: string): ParsedHelpArticle {
  const lines = raw.replace(/\r\n/g, '\n').split('\n');
  let title = '';
  let description = '';
  let pages: string[] = [];
  let skill: string | null = null;
  let bodyStart = 0;

  if (lines[0]?.trim() === '---') {
    for (let i = 1; i < lines.length; i += 1) {
      const line = lines[i] ?? '';
      if (line.trim() === '---') {
        bodyStart = i + 1;
        break;
      }
      const colon = line.indexOf(':');
      if (colon > 0 && !line.startsWith(' ') && !line.startsWith('\t')) {
        const key = line.slice(0, colon).trim();
        const value = line.slice(colon + 1).trim();
        if (key === 'title') title = value;
        else if (key === 'description') description = value;
        else if (key === 'pages') pages = value.split(/\s+/).filter(Boolean);
        else if (key === 'skill') skill = value || null;
      }
    }
  }

  return {
    title,
    description,
    pages,
    skill,
    body: lines.slice(bodyStart).join('\n').trim(),
  };
}

/** Label helpers for Bokmål UI badges and links. */
export function taxDeductibleLabel(value: KontohjelpTaxDeductible): string {
  if (value === 'ja') return 'Skattefradrag: Ja';
  if (value === 'delvis') return 'Skattefradrag: Delvis / vilkår';
  return 'Skattefradrag: Nei';
}

export function appliesToLabel(value: KontohjelpAppliesTo): string {
  if (value === 'AS') return 'Gjelder AS';
  if (value === 'ENK') return 'Gjelder ENK';
  return 'AS og ENK';
}

export function appPathLabel(path: string): string {
  const normalized = normalizeRoutePath(path);
  return Object.hasOwn(APP_PATH_LABELS, normalized)
    ? APP_PATH_LABELS[normalized]
    : `Åpne ${path}`;
}

/**
 * Decide whether a keyboard event should open the contextual help drawer.
 *
 * Fires only on bare `?` (or Shift+? on keyboards where `?` is shifted) while
 * focus is outside any form field or editable surface, and no modifier like
 * Ctrl/Alt/Meta is held.
 */
export function shouldHandleHelpShortcut(event: {
  key: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  target: EventTarget | null;
}): boolean {
  if (event.key !== '?' || event.ctrlKey || event.metaKey || event.altKey) return false;
  const target = event.target;
  if (target !== null && typeof target === 'object' && 'tagName' in target) {
    const el = target as { tagName?: string; isContentEditable?: boolean; closest?: (sel: string) => unknown };
    const tag = (el.tagName ?? '').toUpperCase();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return false;
    if (el.isContentEditable === true) return false;
    if (typeof el.closest === 'function' && el.closest('[contenteditable="true"]') !== null) {
      return false;
    }
  }
  return true;
}

/**
 * Resolve a markdown link target to a safe site-relative or http(s) URL.
 * Rejects javascript:, data:, blob:, embedded credentials, control characters,
 * and protocol-relative or backslash-smuggled origins.
 */
export function safeMarkdownHref(href: string): string | null {
  const trimmed = href.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) return null;
  if (trimmed.startsWith('/')) {
    if (trimmed.startsWith('//') || trimmed.startsWith('/\\')) return null;
    try {
      const base = 'https://myntos.invalid';
      const parsed = new URL(trimmed, base);
      if (parsed.origin !== base) return null;
      return parsed.pathname + parsed.search + parsed.hash;
    } catch {
      return null;
    }
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return null;
    if (!parsed.hostname || parsed.username !== '' || parsed.password !== '') return null;
    if (parsed.origin === 'https://myntos.no') {
      return parsed.pathname + parsed.search + parsed.hash;
    }
    return trimmed;
  } catch {
    return null;
  }
}

/** Append inline markdown tokens (bold, code, links) into `parent` without innerHTML. */
function appendInlineMarkdown(parent: HTMLElement, text: string, doc: Document): void {
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\))/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parent.append(doc.createTextNode(text.slice(lastIndex, match.index)));
    }
    const token = match[0];
    if (token.startsWith('**') && token.endsWith('**')) {
      const strong = doc.createElement('strong');
      strong.textContent = token.slice(2, -2);
      parent.append(strong);
    } else if (token.startsWith('`') && token.endsWith('`')) {
      const code = doc.createElement('code');
      code.textContent = token.slice(1, -1);
      parent.append(code);
    } else if (token.startsWith('[')) {
      const closeBracket = token.indexOf('](');
      const label = token.slice(1, closeBracket);
      const rawHref = token.slice(closeBracket + 2, -1);
      const href = safeMarkdownHref(rawHref);
      if (href !== null) {
        const link = doc.createElement('a');
        link.href = href;
        link.textContent = label;
        if (href.startsWith('http://') || href.startsWith('https://')) {
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
        }
        parent.append(link);
      } else {
        parent.append(doc.createTextNode(label));
      }
    }
    lastIndex = pattern.lastIndex;
  }
  if (lastIndex < text.length) {
    parent.append(doc.createTextNode(text.slice(lastIndex)));
  }
}

function splitTableRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((cell) => cell.trim());
}

function isTableSeparator(line: string): boolean {
  const cells = splitTableRow(line);
  return cells.length > 0 && cells.every((cell) => /^:?-{3,}:?$/.test(cell));
}

/**
 * Render help-article markdown safely into DOM nodes (never using `innerHTML`).
 *
 * Handles headings (`#`, `##`, `###`), paragraphs, bullet and numbered lists,
 * pipe tables, bold, inline code and links. Leading `# Title` is rendered as
 * `<h3>` inside a drawer so the host page always keeps exactly one `<h1>`.
 */
export function renderMarkdownToFragment(markdown: string, doc: Document = document): DocumentFragment {
  const fragment = doc.createDocumentFragment();
  const lines = markdown.replace(/\r\n/g, '\n').split('\n');
  let i = 0;

  while (i < lines.length) {
    const rawLine = lines[i] ?? '';
    const line = rawLine.trim();

    if (line === '') {
      i += 1;
      continue;
    }

    // Headings (# -> h3, ## -> h4, ### -> h5 so drawer never adds an h1/h2)
    const heading = /^(#{1,4})\s+(.+)$/.exec(line);
    if (heading !== null) {
      const level = heading[1]?.length ?? 2;
      const tag = level === 1 ? 'h3' : level === 2 ? 'h4' : 'h5';
      const el = doc.createElement(tag);
      el.className = `hjelp-md-h${level}`;
      appendInlineMarkdown(el, heading[2] ?? '', doc);
      fragment.append(el);
      i += 1;
      continue;
    }

    // Pipe table
    if (line.startsWith('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1] ?? '')) {
      const wrap = doc.createElement('div');
      wrap.className = 'hjelp-md-table-wrap';
      const table = doc.createElement('table');
      table.className = 'hjelp-md-table';
      const thead = doc.createElement('thead');
      const headRow = doc.createElement('tr');
      for (const cell of splitTableRow(line)) {
        const th = doc.createElement('th');
        appendInlineMarkdown(th, cell, doc);
        headRow.append(th);
      }
      thead.append(headRow);
      table.append(thead);

      const tbody = doc.createElement('tbody');
      i += 2;
      while (i < lines.length && (lines[i] ?? '').trim().startsWith('|')) {
        const tr = doc.createElement('tr');
        for (const cell of splitTableRow(lines[i] ?? '')) {
          const td = doc.createElement('td');
          appendInlineMarkdown(td, cell, doc);
          tr.append(td);
        }
        tbody.append(tr);
        i += 1;
      }
      table.append(tbody);
      wrap.append(table);
      fragment.append(wrap);
      continue;
    }

    // Unordered list
    if (/^[-*]\s+/.test(line)) {
      const ul = doc.createElement('ul');
      ul.className = 'hjelp-md-list';
      while (i < lines.length && /^[-*]\s+/.test((lines[i] ?? '').trim())) {
        const li = doc.createElement('li');
        appendInlineMarkdown(li, (lines[i] ?? '').trim().replace(/^[-*]\s+/, ''), doc);
        ul.append(li);
        i += 1;
      }
      fragment.append(ul);
      continue;
    }

    // Ordered list
    if (/^\d+\.\s+/.test(line)) {
      const ol = doc.createElement('ol');
      ol.className = 'hjelp-md-list';
      while (i < lines.length && /^\d+\.\s+/.test((lines[i] ?? '').trim())) {
        const li = doc.createElement('li');
        let itemText = (lines[i] ?? '').trim().replace(/^\d+\.\s+/, '');
        i += 1;
        // Join indented continuation lines belonging to this list item.
        while (
          i < lines.length &&
          /^\s{2,}\S/.test(lines[i] ?? '') &&
          !/^\s*[-*]\s+/.test(lines[i] ?? '') &&
          !/^\s*\d+\.\s+/.test(lines[i] ?? '')
        ) {
          itemText += ` ${(lines[i] ?? '').trim()}`;
          i += 1;
        }
        appendInlineMarkdown(li, itemText, doc);
        ol.append(li);
      }
      fragment.append(ol);
      continue;
    }

    // Paragraph (join consecutive non-special lines)
    const paraLines: string[] = [line];
    i += 1;
    while (i < lines.length) {
      const next = (lines[i] ?? '').trim();
      if (
        next === '' ||
        next.startsWith('#') ||
        next.startsWith('|') ||
        /^[-*]\s+/.test(next) ||
        /^\d+\.\s+/.test(next)
      ) {
        break;
      }
      paraLines.push(next);
      i += 1;
    }
    const p = doc.createElement('p');
    appendInlineMarkdown(p, paraLines.join(' '), doc);
    fragment.append(p);
  }

  return fragment;
}

export interface HelpArticleButtonItem {
  url: string;
  title: string;
}

/**
 * Combine curated Norwegian route articles (from the backend catalogue) with
 * the build-time embedded articles for the current page, deduplicated by URL
 * so curated Bokmål titles always appear first in the help drawer.
 */
export function mergeDrawerHelpArticles(
  curated: readonly { title: string; path: string }[],
  embedded: readonly HelpArticleMeta[],
): HelpArticleButtonItem[] {
  const seen = new Set<string>();
  const merged: HelpArticleButtonItem[] = [];
  for (const item of curated) {
    const url = item.path.trim();
    const title = item.title.trim();
    if (url === '' || title === '' || seen.has(url)) continue;
    seen.add(url);
    merged.push({ url, title });
  }
  for (const article of embedded) {
    if (seen.has(article.url)) continue;
    seen.add(article.url);
    merged.push({ url: article.url, title: article.title });
  }
  return merged;
}

/**
 * Strip agent-routing clauses («Use when someone asks …») from help-article
 * frontmatter descriptions and trim cleanly to a scannable card snippet so the
 * in-app help drawer stays concise instead of showing raw AI routing prompts.
 */
export function formatArticleSummary(description: string, maxLength = 135): string {
  const cleaned = description
    .replace(/\s+(?:Use|Read|Consult)\s+when\b[\s\S]*$/i, '')
    .replace(/\s+/g, ' ')
    .trim();
  if (cleaned.length <= maxLength) return cleaned;
  const slice = cleaned.slice(0, maxLength - 1);
  const boundary = slice.lastIndexOf(' ');
  const cut = boundary > maxLength * 0.55 ? slice.slice(0, boundary) : slice;
  return `${cut.replace(/[,;:\-–]+$/, '')} …`;
}
