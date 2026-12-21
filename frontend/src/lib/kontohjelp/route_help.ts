/** Route-to-help fallback map, area/path labels, and keyboard shortcut guard. */

import type { KontohjelpAppliesTo, KontohjelpTaxDeductible } from '../api';
import type { RouteHelpFallback } from './types';

export const HELP_AREA_LABELS: Record<string, string> = {
  'getting-started': 'Kom i gang',
  overview: 'Oversikt og frister',
  payments: 'Bokfør og bilag',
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
  '/kontantstrom/': 'Før under Bokfør',
  '/faktura/': 'Gå til Faktura',
  '/tilbud/': 'Gå til Tilbud og ordre',
  '/produkter/': 'Gå til Produktregister',
  '/timer/': 'Gå til Timer og prosjekter',
  '/leverandorfaktura/': 'Før leverandørfaktura',
  '/innkommende/': 'Gå til Innboks',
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
    pageTitle: 'Bokfør (kontantstrøm)',
    summary:
      'Før inn- og utbetalinger med bilag. Last opp kvittering eller PDF for forslag, eller søk under for å finne riktig konto og mva-kode.',
    suggestedQueries: ['programvare utland', 'overtidsmat', 'representasjon', 'pc under 30 000'],
  },
  '/faktura/': {
    route: '/faktura/',
    pageTitle: 'Faktura',
    summary:
      'Lag og send salgsfakturaer (PDF og EHF), lag kreditnota, følg innbetalinger, send purring og bokfør tap på fordring.',
    suggestedQueries: ['salgsinntekt', 'eksport', 'tap på fordring', 'valuta'],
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
    suggestedQueries: ['konsulent utland', 'varekjøp', 'programvare utland', 'vareimport'],
  },
  '/innkommende/': {
    route: '/innkommende/',
    pageTitle: 'Innboks (EHF og e-post)',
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
    suggestedQueries: ['mva-oppgjør', 'programvare utland', 'konsulent utland', 'vareimport'],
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
    suggestedQueries: ['programvare utland', 'konsulent utland', 'eksport', 'representasjon'],
  },
  '/kid-og-ocr/': {
    route: '/kid-og-ocr/',
    pageTitle: 'OCR-avtale og KID i banken',
    summary: 'Veiledning for å bestille OCR-avtale i norske banker, velge KID-lengde og skru på KID i Myntos.',
    suggestedQueries: ['bankgebyr', 'salgsinntekt', 'mva-oppgjør'],
  },
};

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
    const el = target as {
      tagName?: string;
      isContentEditable?: boolean;
      closest?: (sel: string) => unknown;
    };
    const tag = (el.tagName ?? '').toUpperCase();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return false;
    if (el.isContentEditable === true) return false;
    if (typeof el.closest === 'function' && el.closest('[contenteditable="true"]') !== null) {
      return false;
    }
  }
  return true;
}
