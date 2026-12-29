/**
 * Shared English dictionary covering BaseLayout chrome, navigation, footer,
 * modals, help drawer, feedback dialog, roles, common forms, accounting
 * vocabulary, status badges, and reusable dynamic patterns.
 */

import type { PatternRule, TranslationBundle } from '../types';
import { NB_MONTH_SHORT, NB_MONTHS } from './helpers';
import { LEDGER_CATALOG_EXACT, LEDGER_CATALOG_PATTERNS } from './ledger_catalog';
import { enPlan } from './pages/public_helpers';

const NB_NON_BUSINESS_REASONS: Record<string, string> = {
  lørdag: 'Saturday',
  søndag: 'Sunday',
  'Første nyttårsdag': "New Year's Day",
  Skjærtorsdag: 'Maundy Thursday',
  Langfredag: 'Good Friday',
  'Første påskedag': 'Easter Sunday',
  'Andre påskedag': 'Easter Monday',
  'Arbeidernes dag': 'Labour Day',
  Grunnlovsdagen: 'Constitution Day',
  'Kristi himmelfartsdag': 'Ascension Day',
  'Første pinsedag': 'Whit Sunday',
  'Andre pinsedag': 'Whit Monday',
  'Første juledag': 'Christmas Day',
  'Andre juledag': 'Boxing Day',
};

const NB_SHORT_DATE_RE =
  /^(\d{1,2})\.\s+(jan\.?|feb\.?|mar\.?|apr\.?|mai|jun\.?|jul\.?|aug\.?|sep\.?|okt\.?|nov\.?|des\.?|januar|februar|mars|april|juni|juli|august|september|oktober|november|desember)(?:\s+(\d{4}))?$/i;

function ownLookup(dict: Readonly<Record<string, string>>, key: string): string | undefined {
  return Object.hasOwn(dict, key) ? dict[key] : undefined;
}

function translateNbDate(raw: string): string {
  const match = NB_SHORT_DATE_RE.exec(raw.trim());
  if (match === null) return raw;
  const monKey = match[2]!.toLowerCase();
  const enMon = ownLookup(NB_MONTHS, monKey) ?? ownLookup(NB_MONTH_SHORT, monKey) ?? match[2]!;
  return match[3] ? `${match[1]} ${enMon} ${match[3]}` : `${match[1]} ${enMon}`;
}

function translateShiftReason(raw: string): string {
  return raw
    .split(' / ')
    .map((part) => {
      const trimmed = part.trim();
      return ownLookup(NB_NON_BUSINESS_REASONS, trimmed) ?? trimmed;
    })
    .join(' / ');
}

const commonExact = (raw: string): string | undefined => {
  const key = raw.trim();
  return ownLookup(EXACT, key) ?? ownLookup(LEDGER_CATALOG_EXACT, key);
};

const PATTERNS: readonly PatternRule[] = [
  {
    pattern: /^Legg til (.+) i favoritter$/,
    replace: (_m, label) => {
      const hit = commonExact(label);
      return `Pin ${hit ?? label} to favorites`;
    },
  },
  {
    pattern: /^Fjern (.+) fra favoritter$/,
    replace: (_m, label) => {
      const hit = commonExact(label);
      return `Remove ${hit ?? label} from favorites`;
    },
  },
  {
    pattern: /^Tilkoblet e-post \((\d+)\)$/,
    replace: 'Connected email ($1)',
  },
  {
    pattern: /^Betalingsmelding \((.+)\)$/,
    replace: 'Payment message ($1)',
  },
  {
    pattern: /^Melding: (.+)$/,
    replace: 'Message: $1',
  },
  // Page title suffix: "<Page> | Myntos" (`commonExact` trims whitespace in O(n))
  {
    pattern: /^(.+)\|\s*Myntos$/,
    replace: (full, title) => {
      const hit = commonExact(title);
      return hit ? `${hit} | Myntos` : full;
    },
  },
  // QuickNav count note
  {
    pattern: /^Viser (\d+) av (\d+)\. Skriv for å filtrere$/,
    replace: 'Showing $1 of $2. Type to filter',
  },
  // Upload progress
  {
    pattern: /^Laster opp dokumentene … (\d+) av (\d+)$/,
    replace: 'Uploading documents … $1 of $2',
  },
  {
    pattern: /^(\d+) FILER$/,
    replace: '$1 FILES',
  },
  // Shared KiInput level hints
  {
    pattern: /^Bruker din egen Løynd-nøkkel for (.+)\.$/,
    replace: 'Using your own Løynd key for $1.',
  },
  {
    pattern: /^Bruker egen KI-backend for (.+)\.$/,
    replace: 'Using custom AI backend for $1.',
  },
  {
    pattern: /^Ukekvoten i (.+) er brukt opp \(0 % igjen\)\. Nullstilles mandag (.+)\.$/,
    replace: (_m, plan, resetDay) =>
      `Weekly quota in ${enPlan(plan)} is used up (0% left). Resets Monday ${translateNbDate(resetDay)}.`,
  },
  {
    pattern: /^(.+): (\d+) % igjen denne uken\.$/,
    replace: (_m, plan, pct) => `${enPlan(plan)}: ${pct}% left this week.`,
  },
  {
    pattern: /^Kvoten i (.+) er brukt opp\. Neste måned starter (.+)\.$/,
    replace: (_m, plan, until) =>
      `Quota in ${enPlan(plan)} is used up. Next month starts ${translateNbDate(until)}.`,
  },
  {
    pattern: /^Kvoten i (.+) er brukt opp til (.+)\.$/,
    replace: (_m, plan, until) =>
      `Quota in ${enPlan(plan)} is used up until ${translateNbDate(until)}.`,
  },
  {
    pattern: /^(.+): (\d+) % igjen, til (.+)\.$/,
    replace: (_m, plan, pct, until) =>
      `${enPlan(plan)}: ${pct}% left, until ${translateNbDate(until)}.`,
  },
  {
    pattern: /^(\d+) filer$/,
    replace: '$1 files',
  },
  // Greeting on dashboard / portals
  {
    pattern: /^Hei,\s*(.+?)!$/,
    replace: 'Hi, $1!',
  },
  {
    pattern: /^Hei,\s*(.+)$/,
    replace: 'Hi, $1',
  },
  // Members / company-scoped headings
  {
    pattern: /^Medlemmer i (.+)$/,
    replace: 'Members of $1',
  },
  {
    pattern: /^Innstillinger for (?!selskapet\b)(.+)$/,
    replace: 'Settings for $1',
  },
  {
    pattern: /^Ført av (.+)$/,
    replace: (_m, author) => `Recorded by ${author === 'ukjent' ? 'unknown' : author}`,
  },
  // Proper-noun identity/service provider labels (e.g. "Logg inn med ID-porten",
  // "Koble til Google"): never match lowercase Norwegian prose or multi-clause sentences.
  {
    pattern: /^Logg inn med ([A-ZÆØÅ0-9][A-Za-zÆØÅæøå0-9.&/-]*(?: [A-ZÆØÅ0-9][A-Za-zÆØÅæøå0-9.&/-]*){0,2})$/,
    replace: 'Sign in with $1',
  },
  {
    pattern: /^Opprett konto med ([A-ZÆØÅ0-9][A-Za-zÆØÅæøå0-9.&/-]*(?: [A-ZÆØÅ0-9][A-Za-zÆØÅæøå0-9.&/-]*){0,2})$/,
    replace: 'Create account with $1',
  },
  {
    pattern: /^Fortsett med ([A-ZÆØÅ0-9][A-Za-zÆØÅæøå0-9.&/-]*(?: [A-ZÆØÅ0-9][A-Za-zÆØÅæøå0-9.&/-]*){0,2})$/,
    replace: 'Continue with $1',
  },
  {
    pattern: /^Koble til ([A-ZÆØÅ0-9][A-Za-zÆØÅæøå0-9.&/-]*(?: [A-ZÆØÅ0-9][A-Za-zÆØÅæøå0-9.&/-]*){0,2})$/,
    replace: 'Connect $1',
  },
  {
    pattern: /^Koble fra ([A-ZÆØÅ0-9][A-Za-zÆØÅæøå0-9.&/-]*(?: [A-ZÆØÅ0-9][A-Za-zÆØÅæøå0-9.&/-]*){0,2})$/,
    replace: 'Disconnect $1',
  },
  // Pagination & counts
  {
    pattern: /^Viser (\d+)–(\d+) av (\d+)$/,
    replace: 'Showing $1–$2 of $3',
  },
  {
    pattern: /^(\d+) av (\d+)$/,
    replace: '$1 of $2',
  },
  {
    pattern: /^Side (\d+) av (\d+)$/,
    replace: 'Page $1 of $2',
  },
  {
    pattern: /^(\d+) hjelpeartikler$/,
    replace: '$1 help articles',
  },
  // KI thinking duration
  {
    pattern: /^Tenkte i (\d+) s$/,
    replace: 'Thought for $1 s',
  },
  {
    pattern: /^Vis alle (\d+) hjelpeartikler$/,
    replace: 'Show all $1 help articles',
  },
  {
    pattern: /^(\d+) dager igjen$/,
    replace: '$1 days left',
  },
  {
    pattern: /^1 dag igjen$/,
    replace: '1 day left',
  },
  {
    pattern: /^Forfalt for (\d+) dager siden$/,
    replace: 'Overdue by $1 days',
  },
  {
    pattern: /^Forfalt for 1 dag siden$/,
    replace: 'Overdue by 1 day',
  },
  {
    pattern: /^(\d+) % igjen$/,
    replace: '$1% remaining',
  },
  {
    pattern: /^Minst (\d+) tegn\.?$/,
    replace: 'At least $1 characters.',
  },
  // Deadline shift explanations (Overview + /frister/):
  // "Flyttet fra 31. jan. 2027 (søndag)" -> "Moved from 31 Jan 2027 (Sunday)"
  {
    pattern: /^Flyttet fra (.+?) \((.+)\)$/,
    replace: (_m, rawDate, reason) =>
      `Moved from ${translateNbDate(rawDate)} (${translateShiftReason(reason)})`,
  },
  {
    pattern:
      /^Opprinnelig (\d{4}-\d{2}-\d{2}|\d{1,2}\.\s+\S+\s+\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})$/,
    replace: (_m, rawDate) => `Original ${translateNbDate(rawDate)}`,
  },
  // Norwegian formatted date inside prose or chips: "14. mar. 2026" -> "14 Mar 2026", "15. juni" -> "15 June"
  {
    pattern: NB_SHORT_DATE_RE,
    replace: (full) => translateNbDate(full),
  },
  // Hours like "7,50 t", "7,5 t", or "40 t" -> "7.50 h", "7.5 h", "40 h"
  {
    pattern: /^([+-]?\d+)(?:,(\d+))? t$/,
    replace: (_m, whole: string, frac?: string) =>
      frac !== undefined ? `${whole}.${frac} h` : `${whole} h`,
  },
  // Theme toggle aria-label
  {
    pattern: /^Bytt til (lyst|mørkt) tema$/,
    replace: (_m, mode) => `Switch to ${mode === 'lyst' ? 'light' : 'dark'} theme`,
  },
  // Help drawer dynamic labels & prompts (`lib/helpdrawer.ts`)
  {
    pattern: /^Kopier kontonummer (\d+) \((.+)\)$/,
    replace: 'Copy account number $1 ($2)',
  },
  {
    pattern: /^Kopier konto (\d+)$/,
    replace: 'Copy account $1',
  },
  {
    pattern: /^(.+) · Egen konto$/,
    replace: '$1 · Custom account',
  },
  {
    pattern: /^Vis alle \((\d+)\)$/,
    replace: 'Show all ($1)',
  },
  {
    pattern: /^Ingen treff for «(.+)»\. Prøv et kortere søkeord eller et kontonummer\.$/,
    replace: 'No matches for "$1". Try a shorter keyword or an account number.',
  },
  {
    pattern: /^KI er slått av for (.+?)\. Spørsmål søker i Kontohjelp og hjelpeartikler\.$/,
    replace: 'AI is turned off for $1. Questions search Account Help and help articles.',
  },
  // Shared Peppol / EHF dynamic messages (`lib/peppol.ts`)
  {
    pattern:
      /^EHF-en kom ikke fram til kunden\.(?: Tilgangspunktet sa: «(.+)»\.)? Du kan sende den på nytt, eller sende PDF-en selv\.$/,
    replace: (_m, msg) =>
      `The EHF invoice did not reach the customer.${msg ? ` The access point said: "${msg}".` : ''} You can resend it, or send the PDF yourself.`,
  },
  {
    pattern:
      /^Når den er utstedt, sendes den som e-faktura \(EHF\) til (.+?) \(([^)]*)\), rett inn i kundens regnskapssystem\. En faktura som er sendt, kan ikke kalles tilbake\.$/,
    replace:
      'Once issued, it is sent as an e-invoice (EHF) to $1 ($2), straight into the customer\'s accounting system. A sent invoice cannot be recalled.',
  },
  {
    pattern:
      /^(.+?) kan ikke ta imot e-faktura \(EHF\), så fakturaen sendes ikke herfra\. Last ned PDF-en når den er utstedt, og send den selv\.$/,
    replace:
      '$1 cannot receive e-invoices (EHF), so the invoice is not sent from here. Download the PDF once issued and send it yourself.',
  },
  // Shared custom AI backend & mail (`lib/kibackend.ts`, `lib/kimail.ts`)
  {
    pattern: /^(.+?) er ikke gyldig JSON\. Sjekk anførselstegn og komma\.$/,
    replace: '$1 is not valid JSON. Check quotation marks and commas.',
  },
  {
    pattern: /^(.+?) må være et JSON-objekt som starter med \{ og slutter med \}\.$/,
    replace: '$1 must be a JSON object starting with { and ending with }.',
  },
  {
    pattern: /^(.+?:\d+ \((?:SSL\/TLS|STARTTLS)\)) · mappe (.+?)(?: · passord (.+))?$/,
    replace: (_m, server, folder, pwd) =>
      `${server} · folder ${folder}${pwd ? ` · password ${pwd}` : ''}`,
  },
  // Shared live PSD2 cash forecast & bank visibility patterns
  {
    pattern:
      /^Bokført saldo i banken \((.+?) kr\) avviker fra hovedbokens banksaldo \((.+?) kr\) med (.+?) kr\. Kontroller uavstemte bevegelser under Bankavstemming\.$/,
    replace:
      'Booked bank balance (NOK $1) differs from general ledger bank balance (NOK $2) by NOK $3. Check unmatched transactions under Bank reconciliation.',
  },
  {
    pattern:
      /^Du har (\d+) ventende PSD2-betaling(?:er)? på til sammen (.+?) kr som venter på godkjenning eller behandling i banken\.$/,
    replace: (_m, n, amt) =>
      `You have ${n} pending PSD2 ${n === '1' ? 'payment' : 'payments'} totalling NOK ${amt} awaiting approval or processing at the bank.`,
  },
  {
    pattern:
      /^Du har (\d+) ventende PSD2-betaling(?:er)? som venter på godkjenning eller behandling i banken\.$/,
    replace: (_m, n) =>
      `You have ${n} pending PSD2 ${n === '1' ? 'payment' : 'payments'} awaiting approval or processing at the bank.`,
  },
  // Shared AI questions (`lib/questions.ts`)
  {
    pattern: /^Spørsmål (\d+) av (\d+)$/,
    replace: 'Question $1 of $2',
  },
  // Shared chart accessibility summaries (`lib/charts.ts`)
  {
    pattern: /^(.+?)\. Størst: (.+?)(?:, og (\d+) til)?\.$/,
    replace: (_m, title, top, more) =>
      `${title}. Largest: ${top}${more ? `, and ${more} more` : ''}.`,
  },
  // Shared KiInput OCR partial-miss notice (`lib/kiinput.ts`)
  {
    pattern:
      /^Teksten fra bildene er lagt inn, men ett bilde hadde ingen lesbar tekst\. Se over før du sender\.$/,
    replace:
      'Text from the images has been inserted, but one image had no readable text. Review before sending.',
  },
  {
    pattern:
      /^Teksten fra bildene er lagt inn, men (\d+) bilder hadde ingen lesbar tekst\. Se over før du sender\.$/,
    replace:
      'Text from the images has been inserted, but $1 images had no readable text. Review before sending.',
  },
  // Fiscal year headings
  {
    pattern: /^Regnskapsår (\d{4})$/,
    replace: 'Financial year $1',
  },
  {
    pattern: /^År (\d{4})$/,
    replace: 'Year $1',
  },
  {
    pattern: /^Termin (\d+) \((\d{4})\)$/,
    replace: 'Period $1 ($2)',
  },
  {
    pattern: /^Termin (\d+)$/,
    replace: 'Period $1',
  },
  {
    pattern: /^Uke (\d+)$/,
    replace: 'Week $1',
  },
  // Shared PSD2 workflow payment dialog (`lib/psd2_pay_flow.ts`)
  {
    pattern: /^Betal (\d+) leverandørfakturaer i banken$/,
    replace: 'Pay $1 supplier invoices via bank',
  },
  {
    pattern: /^Utbetal lønn for (.+) via bank$/,
    replace: 'Pay out payroll for $1 via bank',
  },
  {
    pattern: /^Betal MVA for (.+) i banken$/,
    replace: 'Pay VAT for $1 via bank',
  },
  {
    pattern: /^(.+?) \(([^)]+)\) – Disponibelt: (.+)$/,
    replace: '$1 ($2) – Available: $3',
  },
  {
    pattern: /^Samlet beløp \((.+?)\) overstiger disponibel saldo på valgt konto \((.+?)\)\.$/,
    replace: 'Total amount ($1) exceeds available balance on the selected account ($2).',
  },
  {
    pattern: /^(\d+) fakturaer \(flere valutaer\)$/,
    replace: '$1 invoices (multiple currencies)',
  },
  {
    pattern: /^Nettolønn \((\d+) ansatte\)$/,
    replace: 'Net salary ($1 employees)',
  },
  {
    pattern: /^Lønnsperiode (.+?) · Utbetalingsdato (.+)$/,
    replace: (_m, period, payday) => `Payroll period ${period} · Payday ${translateNbDate(payday)}`,
  },
  {
    pattern: /^Inkluder forskuddstrekk til Skatteetaten \((.+)\)$/,
    replace: 'Include withholding tax to Skatteetaten ($1)',
  },
  {
    pattern: /^Kontonummer \/ IBAN \((.+)\)$/,
    replace: 'Account number / IBAN ($1)',
  },
  {
    pattern: /^Kurs utløper om (\d+) min (\d+) sek$/,
    replace: 'Quote expires in $1 min $2 sec',
  },
  {
    pattern: /^Kurs utløper om (\d+) sek$/,
    replace: 'Quote expires in $1 sec',
  },
  {
    pattern: /^Forfall (.+?) · Ref (.+)$/,
    replace: (_m, due, rest) => {
      const trRest = rest
        .replace(/ · Melding: /g, ' · Message: ')
        .replace(/ · Kurs /g, ' · Rate ')
        .replace(/ · Belastes /g, ' · Charged ')
        .replace(/ · Feil: /g, ' · Error: ');
      return `Due ${translateNbDate(due)} · Ref ${trRest}`;
    },
  },
  {
    pattern: /^Konto (.+?) · KID (.+?)(?: · Frist (.+))?$/,
    replace: (_m, acct, kid, due) =>
      `Account ${acct} · KID ${kid}${due ? ` · Due ${translateNbDate(due)}` : ''}`,
  },
  // Shared PSD2 sync date stamp (/klienter/, /organisasjon/, /betalinger/)
  {
    pattern: /^Sist synket (.+)$/,
    replace: (_m, d) => `Last synced ${translateNbDate(d)}`,
  },
  // Shared PSD2 payment dialog fee estimate, entry gate & inline consent (/innkommende/, /leverandorfaktura/, /lonn/, /mva/, /meldinger/)
  {
    pattern: /^Estimert betalingsgebyr: (.+)\.$/,
    replace: 'Estimated payment fee: $1.',
  },
  {
    pattern:
      /^Er du sikker\? Dette vil koste (.+?) \+ (.+?) i transaksjonsgebyr \(eks\. mva\)\.$/,
    replace: 'Are you sure? This will cost $1 + $2 in transaction fee (excl. VAT).',
  },
  {
    pattern: /^Er du sikker\? Dette vil koste (.+?) \+ 0 kr i transaksjonsgebyr\.$/,
    replace: 'Are you sure? This will cost $1 + NOK 0 in transaction fee.',
  },
  {
    pattern:
      /^Påløpte gebyrer samles opp og faktureres månedlig først når samlet beløp når (.+?) eks\. mva\.$/,
    replace:
      'Accrued fees roll over and are invoiced monthly only once the total reaches $1 excl. VAT.',
  },
  {
    pattern:
      /^Priser \(eks\. mva\): (.+?) per innenlands betaling, (.+?) per innenlands lønnstransaksjon og (.+?) for utenlandsbetaling\. Påløpte gebyrer samles opp og faktureres månedlig først når totalen når (.+) \(påløpt nå: (.+)\)\.$/,
    replace:
      'Pricing (excl. VAT): $1 per domestic payment, $2 per domestic salary transaction, and $3 for international payments. Accrued fees roll over and are invoiced monthly only once the total reaches $4 (accrued so far: $5).',
  },
  {
    pattern:
      /^Jeg har fullmakt og godtar betalingsgebyrer for PSD2-betalinger: (.+) per innenlands betaling, (.+) per innenlands lønnstransaksjon og (.+) for utenlandsbetaling \(eks\. mva\), fakturert månedlig når samlet beløp når (.+)\.$/,
    replace:
      'I am authorised and accept PSD2 payment fees: $1 per domestic payment, $2 per domestic salary transaction, and $3 for international payments (excl. VAT), invoiced monthly once accrued fees reach $4.',
  },
  // --- Shared UI helpers: helpdrawer.ts, kiinput.ts, mottak.ts, bank_payments.ts, psd2_pay_flow.ts ---
  {
    pattern: /^Kopiert (\d+)$/,
    replace: 'Copied $1',
  },
  {
    pattern: /^Kopier (\d+)$/,
    replace: 'Copy $1',
  },
  {
    pattern: /^Leser vedlegget med KI \((.+)\) …$/,
    replace: 'Reading attachment with AI ($1) …',
  },
  {
    pattern: /^Leser bilde (\d+) av (\d+) \((.+)\) …$/,
    replace: 'Reading image $1 of $2 ($3) …',
  },
  {
    // Match uploaded filenames (`kiinput.ts`: `Leser ${picked.name} …`), never arbitrary NB prose.
    pattern: /^Leser (.+\.[A-Za-z0-9]{1,8}) …$/,
    replace: 'Reading $1 …',
  },
  {
    pattern: /^(\d+) ubehandlede fakturaer i Innboks$/,
    replace: '$1 unprocessed invoices in Inbox',
  },
  {
    pattern: /^Bokførte betalingen som bilag (.+)\.$/,
    replace: 'Posted payment as voucher $1.',
  },
  {
    pattern: /^Skatteetaten · MVA (.+)$/,
    replace: 'Skatteetaten · VAT $1',
  },
  {
    pattern: /^Slettes om (\d+) dager$/,
    replace: 'Deleted in $1 days',
  },
];

const EXACT: Record<string, string> = {
  // --- Skip link & header navigation ---
  'Hopp til innhold': 'Skip to content',
  'Åpne menyen': 'Open menu',
  Hovedmeny: 'Main menu',
  Funksjoner: 'Features',
  'Kom i gang': 'Get started',
  Priser: 'Pricing',
  'Logg inn': 'Sign in',
  'Opprett konto': 'Create account',
  'Bytt tema': 'Toggle theme',
  'Bytt til lyst tema': 'Switch to light theme',
  'Bytt til mørkt tema': 'Switch to dark theme',
  'Hurtigsøk etter side (Ctrl+K)': 'Quick search pages (Ctrl+K)',
  'Hopp til side (Ctrl+K / ⌘K)': 'Jump to page (Ctrl+K / ⌘K)',
  'Hjelp for denne siden': 'Help for this page',
  'Hjelp for denne siden og Kontohjelp (snarvei: ?)': 'Help for this page and Account Help (shortcut: ?)',
  Hjelp: 'Help',
  'Bytt selskap': 'Switch company',
  Sandkasse: 'Sandbox',
  'Ikke bekreftet': 'Unverified',
  'Ingen har bekreftet i Altinn at de kan opptre for dette selskapet ennå.':
    'No one has verified via Altinn that they may represent this company yet.',
  Selskaper: 'Companies',
  Klientoversikt: 'Client overview',
  'Legg til selskap': 'Add company',
  'Henter …': 'Loading …',
  'Ikke nå': 'Not now',
  'Selskap og konto': 'Company & account',
  'Innstillinger for selskapet': 'Company settings',
  Utviklerinnstillinger: 'Developer settings',
  'Utgående webhooks': 'Outbound webhooks',
  'KI-planer': 'AI plans',
  'Om KI i Myntos': 'About AI in Myntos',
  'Kontohjelp og ordbok': 'Account help & glossary',
  'Offentlig forside': 'Public front page',
  'Din konto': 'Your account',
  'Logg ut': 'Sign out',

  // --- Signed-out dropdown menus ---
  'Kontantstrøm og bilag': 'Cash flow & receipts',
  'Kvitteringer og bokføring': 'Receipts & bookkeeping',
  'Faktura og EHF': 'Invoicing & EHF',
  '§ 5-1, KID og e-faktura': '§ 5-1, KID & e-invoicing',
  Merverdiavgift: 'Value-added tax (VAT)',
  'Lønn, timer og HR': 'Payroll, time & HR',
  'Skattekort, a-melding og ferie': 'Tax cards, A-melding & leave',
  'Mva, skatt og årsoppgjør': 'VAT, tax & year-end',
  'Mva, AS/ENK, RF-1086 og RR-0002': 'VAT, AS/ENK, RF-1086 & RR-0002',
  'Bank og SAF-T': 'Bank & SAF-T',
  'PSD2, avstemming og eksport': 'PSD2, reconciliation & export',
  'Analyse og KI-revisor': 'Analysis & AI auditor',
  'Tall over tid og kontroll': 'Trends & anomaly checks',
  'KI i Myntos': 'AI in Myntos',
  'Personvern i EØS og fire nivåer': 'EEA privacy & four levels',
  'API og kildekode': 'API & source code',
  'OpenAPI 3.1 og KI-agenter': 'OpenAPI 3.1 & AI agents',
  'Se alle funksjoner →': 'See all features →',
  'Sammenlign regnskapsprogrammer →': 'Compare accounting programs →',
  'Gratis regnskapsprogrammer': 'Free accounting programs',
  'Beste gratis regnskapsprogram': 'Best free accounting software',
  'Lønn og ansatte': 'Payroll & employees',
  '31. desember': '31 December',
  'For AS, ENK og holding': 'For AS, ENK & holding',
  Regnskapsordbok: 'Accounting glossary',
  Regnskapskalkulatorer: 'Accounting calculators',
  'Debet og kredit': 'Debit and credit',
  'Omvendt avgiftsplikt (snudd avregning)': 'Reverse-charge VAT',
  Periodelås: 'Period lock',
  'Flytt regnskapet hit': 'Move your books here',
  'Sjekkliste for byttet': 'Switching checklist',
  'NS 4102 og mva-regler': 'NS 4102 & VAT rules',
  Flytteguider: 'Migration guides',
  'Flytte fra Fiken': 'Switch from Fiken',
  'Flytte fra Tripletex': 'Switch from Tripletex',
  'Flytte fra PowerOffice Go': 'Switch from PowerOffice Go',
  'Flytte fra Conta': 'Switch from Conta',
  'Flytte fra Visma eAccounting': 'Switch from Visma eAccounting',
  'Sammenlign programmene': 'Compare programs',

  // --- Signed-in top nav & «Mer» groups ---
  Oversikt: 'Overview',
  Betaling: 'Payments',
  Faktura: 'Invoices',
  Innboks: 'Inbox',
  Mottatt: 'Received',
  Analyse: 'Analysis',
  KI: 'AI',
  Godkjenning: 'Approvals',
  Mer: 'More',
  'Hopp til side … (mva, lønn, bank)': 'Jump to page … (VAT, payroll, bank)',
  'Filtrer sider i menyen': 'Filter pages in menu',
  'Ingen sider passer med søket.': 'No pages match your search.',
  'Bank og betaling': 'Bank & payments',
  Bankavstemming: 'Bank reconciliation',
  'Betalinger og remittering': 'Payments & remittances',
  Firmakort: 'Corporate cards',
  'Automatisk bokføring': 'Automatic posting',
  Attestering: 'Purchase approvals',
  Oppgjør: 'Settlements',
  'Oppgjør og Z-rapport': 'Settlements & Z-reports',
  'Salg, lager og timer': 'Sales, inventory & time',
  'Salg og faktura': 'Sales & invoicing',
  Regnskapsfører: 'External accountant',
  'Tilbake til faktura →': 'Back to invoices →',
  Massefakturering: 'Mass invoicing',
  'Tilbud og ordre': 'Quotes & orders',
  'Til tilbud og ordre': 'Go to quotes & orders',
  'Tilbake til tilbud og ordre →': 'Back to quotes & orders →',
  Produkter: 'Products',
  'Utsendelse og purreplan': 'Dispatch & reminders',
  'CRM og salgspipeline': 'CRM & sales pipeline',
  'Kunder og leverandører': 'Customers & suppliers',
  Produktregister: 'Products',
  'Lager og innkjøp': 'Inventory & purchasing',
  'Timer og prosjekter': 'Time & projects',
  'Reise og kjørebok': 'Travel & mileage log',
  'Regnskap og kontroll': 'Accounting & control',
  Bilag: 'Vouchers',
  'Regnskapet år for år': 'Financial reports',
  'Manuelt bilag': 'Manual journal entry',
  Avstemming: 'Reconciliation',
  Periodisering: 'Accruals',
  'Anlegg og avskrivning': 'Fixed assets & depreciation',
  Kontoplan: 'Chart of accounts',
  Avdelinger: 'Departments & projects',
  'Periodelås og hendelseslogg': 'Period lock & event log',
  'Byråkontroll og AML': 'Bureau controls & AML',
  'Mva, skatt og år': 'VAT, tax & year-end',
  'Mva-melding': 'VAT return',
  'Toll, spesial-mva og fiskeri': 'Customs, special VAT & fisheries',
  Frister: 'Deadlines',
  'Meldinger og krav': 'Messages & tax claims',
  Skattemelding: 'Tax return',
  Aksjonærregisteroppgave: 'Shareholder register (RF-1086)',
  Årsregnskap: 'Annual accounts (RR-0002)',
  'Lønn, HR og plan': 'Payroll, HR & planning',
  Lønn: 'Payroll',
  'A-melding': 'A-melding',
  'Vaktplan og kapasitet': 'Shifts & capacity',
  'Ferie og fravær': 'Leave & absence',
  'HR og personal': 'HR & personnel',
  Budsjett: 'Budget',
  Likviditetsprognose: 'Cash flow forecast',
  'Lån og utbytte': 'Loans & dividends',
  'Verdipapirer og formue': 'Securities & wealth',
  'Konsern, bransje og bytte': 'Group, industry & migration',
  'Konsern og avansert skatt': 'Consolidation & advanced tax',
  'Avtaler, utleie og HMS': 'Contracts, leases & HSE',
  'Forening og stiftelse': 'Associations & nonprofits',
  'Klimaregnskap (ESG)': 'Climate accounting (ESG)',
  'Avvikling og SAF-T-årsoppgjør': 'Liquidation & SAF-T year-end',
  'Hent fra annet program': 'Import from another program',
  'Uttak og justering (mva)': 'VAT withdrawals & adjustments',
  'Buskap og lager (landbruk)': 'Livestock & inventory (farming)',
  'Private uttak (landbruk)': 'Private withdrawals (farming)',
  Hovedsider: 'Main pages',
  Oppsett: 'Setup',

  // --- Company-switched banner ---
  'Du byttet selskap i en annen fane. Denne siden viser fortsatt':
    'You switched companies in another tab. This page still shows',
  'Last siden på nytt': 'Reload page',

  // --- Connection-unavailable banner ---
  'Fikk ikke kontakt med serveren akkurat nå. Du er ikke logget ut.':
    'Could not reach the server right now. You have not been signed out.',
  'Prøv igjen om et øyeblikk.': 'Please try again in a moment.',
  'Prøv igjen': 'Try again',

  // --- Footer ---
  'Regnskap for norske regler, med kildekoden i åpent lende.':
    'Accounting built for Norwegian rules, with public source code.',
  Produkt: 'Product',
  'API og utviklere': 'API & developers',
  Ressurser: 'Resources',
  Driftsstatus: 'System status',
  'Sikkerhet og kryptering': 'Security & encryption',
  Kvantesikkerhet: 'Post-quantum security',
  'Bankpriser for bedrift': 'Business bank pricing',
  'Offentlig kildekode': 'Public source code',
  'Selvhosting av Myntos': 'Self-hosting Myntos',
  'LLM-dokumentasjon': 'LLM documentation',
  'LLM-dokumentasjon og KI-støtte': 'LLM documentation and AI support',
  'Les om LLM-dokumentasjon og KI-støtte': 'Read about LLM documentation and AI support',
  'Meld feil eller ønsker': 'Report a bug or request',
  'Vurder Myntos på Trustpilot ↗': 'Rate Myntos on Trustpilot ↗',
  Juridisk: 'Legal',
  Bruksvilkår: 'Terms of use',
  Personvern: 'Privacy policy',
  Databehandleravtale: 'Data processing agreement',
  Datadeling: 'Data sharing',
  Ansvarsfraskrivelse: 'Disclaimer',
  'Myntos er en tjeneste fra Lindeman Technologies AS (org.nr. 938 193 045). © 2026–2027.':
    'Myntos is a service by Lindeman Technologies AS (org. no. 938 193 045). © 2026–2027.',
  'Kildekoden er offentlig': 'The source code is publicly available',
  'About Myntos (in English)': 'About Myntos',

  // --- Help drawer ---
  Sidehjelp: 'Page help',
  'Lukk sidehjelp': 'Close page help',
  Lukk: 'Close',
  'Søk konto, regel eller hjelpeartikkel': 'Search account, rule, or help article',
  'Søk konto, regel eller hjelpeartikkel …': 'Search account, rule, or help article …',
  'Spør meg om hva som helst': 'Ask me anything',
  'Myntos KI': 'Myntos AI',
  'Full KI-chat →': 'Full AI chat →',
  Tøm: 'Clear',
  'Still et spørsmål om regnskap eller denne siden': 'Ask a question about accounting or this page',
  'Spør om konto, mva, frister eller denne siden …': 'Ask about accounts, VAT, deadlines, or this page …',
  Spør: 'Ask',
  Hjelpeartikler: 'Help articles',
  '← Tilbake til sidehjelp': '← Back to page help',
  'Kontohjelp og ordbok →': 'Account help & glossary →',
  'Gi tilbakemelding': 'Send feedback',
  'Snarvei:': 'Shortcut:',

  // --- QuickNav dialog ---
  'Hopp til side': 'Jump to page',
  'Hopp til side … (f.eks. mva, bank, lønn, skattemelding)':
    'Jump to page … (e.g. VAT, bank, payroll, tax return)',
  'Ingen sider funnet.': 'No pages found.',
  velg: 'select',
  åpne: 'open',
  lukk: 'close',

  // --- Feedback modal & FAB ---
  Tilbakemelding: 'Feedback',
  'Hva kan vi gjøre bedre?': 'What can we improve?',
  'Lukk tilbakemelding': 'Close feedback',
  'Hva gjelder det?': 'What is this about?',
  Feil: 'Bug',
  'Noe virker ikke': 'Something is broken',
  Forbedring: 'Improvement',
  'Kunne vært bedre': 'Could be better',
  Ønske: 'Request',
  'Noe du savner': 'Something you miss',
  'Hva skjedde, eller hva ønsker du deg?': 'What happened, or what would you like?',
  'Fortell kort hva du opplevde, savner eller ville hatt annerledes …':
    'Briefly describe what you experienced, miss, or would like changed …',
  'Ikke skriv navn, beløp eller annet fra regnskapet. Minst 10 tegn.':
    'Do not include names, amounts, or other bookkeeping data. At least 10 characters.',
  'E-post for svar (valgfritt)': 'Email for reply (optional)',
  'navn@eksempel.no': 'name@example.com',
  'La stå tomt for å sende helt anonymt.': 'Leave blank to submit completely anonymously.',
  'Side (valgfritt)': 'Page (optional)',
  'Fylles ut automatisk fra siden du er på.': 'Automatically filled from the current page.',
  'Send tilbakemelding': 'Send feedback',
  'Åpne tilbakemeldingssiden →': 'Open feedback page →',
  'Takk! Tilbakemeldingen er sendt.': 'Thank you! Your feedback has been sent.',
  'Ta vare på lenken under hvis du vil se svaret vårt eller trekke tilbakemeldingen tilbake. Vi vet ikke hvem du er, så vi kan ikke finne den igjen for deg.':
    'Save the link below if you want to check our reply or withdraw your feedback. We do not know who you are, so we cannot retrieve it for you.',
  'Vi har lagret e-postadressen din slik at vi kan svare deg direkte. Med lenken under kan du også følge status eller slette tilbakemeldingen når som helst.':
    'We saved your email address so we can reply directly. You can also use the link below to follow status or delete your feedback at any time.',
  'Kopier lenken': 'Copy link',
  'Send en til': 'Send another',
  'Skriv litt mer, minst 10 tegn, så vi forstår hva det gjelder.':
    'Write a bit more, at least 10 characters, so we understand what it is about.',
  'Vi fikk ikke sendt tilbakemeldingen. Prøv en gang til.':
    'Could not send your feedback. Please try again.',
  'Lenken er kopiert.': 'Link copied.',
  'Legg ved skjermbilde (valgfritt)': 'Attach screenshot (optional)',
  'Skjul sensitive regnskapstall før du sender. EXIF-metadata fjernes automatisk, bildet sendes aldri på e-post, og det slettes sammen med tilbakemeldingen.':
    'Hide sensitive accounting figures before sending. EXIF metadata is stripped automatically, the image is never emailed, and it is deleted together with the feedback.',
  'Velg bilde': 'Choose image',
  'eller lim inn med Ctrl+V / ⌘V (PNG, JPEG, WebP, maks 5 MB)':
    'or paste with Ctrl+V / ⌘V (PNG, JPEG, WebP, max 5 MB)',
  'Forhåndsvisning av skjermbilde med mulighet for å sladde områder':
    'Screenshot preview with drag-to-redact overlay',
  'Dra over bildet for å sladde navn, beløp eller kontonummer før du sender.':
    'Drag over the image to redact names, amounts, or account numbers before sending.',
  'Angre sladd': 'Undo redaction',
  'Fjern bilde': 'Remove image',

  // --- Shared short words / buttons ---
  og: 'and',
  personvern: 'privacy',
  Avvis: 'Reject',
  Godta: 'Accept',

  // --- Shared components (KiLevelPicker, VerifyEmailNotice, ClaimedDialog, UltraBadge) ---
  Gratis: 'Free',
  Lite: 'Lite',
  Medium: 'Medium',
  Smart: 'Smart',
  Ultra: 'Ultra',
  'Velg KI-nivå': 'Select AI level',
  'Bekreft e-postadressen din': 'Confirm your email address',
  'Endre e-postadresse': 'Change email address',
  'Er du sikker på at du vil fortsette?': 'Are you sure you want to continue?',
  'Selskapet er allerede registrert': 'Company is already registered',
  'er allerede registrert og bekreftet i et annet regnskap i Myntos. Er du sikker på at du vil fortsette?':
    'is already registered and verified in another set of books in Myntos. Are you sure you want to continue?',
  'Da blir også dette regnskapet bekreftet, og begge kan sende mva-meldingen og skattemeldingen for selskapet. Vil du heller føre i det som finnes, ber du en administrator der om tilgang.':
    'These books will also be marked as verified, and both sets of books will be able to submit VAT and tax returns for the company. If you would rather work in the existing books, ask an administrator there for access.',
  Ja: 'Yes',
  Nei: 'No',

  // --- Shared EHF (e-invoice) setup strings ---
  'Aktiver sending og mottak av e-faktura': 'Activate sending and receiving of e-invoices',
  'Aktiver kun sending av e-faktura': 'Activate sending of e-invoices only',
  'Bekreft med ID-porten og aktiver e-faktura': 'Verify with ID-porten and activate e-invoicing',
  'Bekreft med ID-porten og slå på mottak': 'Verify with ID-porten and enable receiving',
  'Aktiver også mottak av leverandørfakturaer som e-faktura (EHF)':
    'Also enable receiving supplier invoices as e-invoices (EHF)',
  'Oppdater selskapsadresse': 'Update company address',
  'Aktiverer e-faktura …': 'Activating e-invoicing …',
  'Bekrefter selskapet i Altinn og aktiverer e-faktura …':
    'Verifying the company in Altinn and activating e-invoicing …',
  'Organisasjonsnummeret er allerede registrert for mottak av e-faktura i et annet regnskapsprogram. Slå av mottak der først for å flytte leverandørfakturaene til Myntos. Sending kan aktiveres med en gang.':
    'This organisation number is already registered to receive e-invoices in another accounting program. Turn off receiving there first to move supplier invoices to Myntos. Sending can be activated right away.',
  'E-faktura (EHF) er aktivert for både sending og mottak. Leverandørfakturaer kommer nå rett inn under Innboks.':
    'E-invoicing (EHF) is activated for both sending and receiving. Supplier invoices will now arrive straight in Inbox.',
  'Eierskapet er bekreftet i Altinn, og e-faktura (EHF) er aktivert for både sending og mottak. Leverandørfakturaer kommer nå rett inn under Innboks.':
    'Ownership is verified in Altinn, and e-invoicing (EHF) is activated for both sending and receiving. Supplier invoices will now arrive straight in Inbox.',
  'Sending av e-faktura (EHF) er aktivert. Mottak kunne ikke slås på ennå fordi organisasjonsnummeret allerede mottar e-faktura i et annet regnskapsprogram. Slå av mottak der først, og slå det på under Innstillinger for selskapet → Tilkoblinger → E-faktura.':
    'Sending of e-invoices (EHF) is activated. Receiving could not be turned on yet because this organisation number already receives e-invoices in another accounting program. Turn off receiving there first, then enable it under Company settings → Connections → E-invoicing.',
  'Eierskapet er bekreftet i Altinn, og sending av e-faktura (EHF) er aktivert. Mottak kunne ikke slås på ennå fordi organisasjonsnummeret allerede mottar e-faktura i et annet regnskapsprogram. Slå av mottak der først, og slå det på under Innstillinger for selskapet → Tilkoblinger → E-faktura.':
    'Ownership is verified in Altinn, and sending of e-invoices (EHF) is activated. Receiving could not be turned on yet because this organisation number already receives e-invoices in another accounting program. Turn off receiving there first, then enable it under Company settings → Connections → E-invoicing.',
  'Sending av e-faktura (EHF) er aktivert. Fakturaer til bedrifter som kan ta imot e-faktura, sendes nå automatisk som EHF når de utstedes.':
    'Sending of e-invoices (EHF) is activated. Invoices to businesses that can receive e-invoices are now sent automatically as EHF when issued.',
  'Eierskapet er bekreftet i Altinn, og sending av e-faktura (EHF) er aktivert. Fakturaer til bedrifter som kan ta imot e-faktura, sendes nå automatisk som EHF når de utstedes.':
    'Ownership is verified in Altinn, and sending of e-invoices (EHF) is activated. Invoices to businesses that can receive e-invoices are now sent automatically as EHF when issued.',
  'Eierskapet ble ikke bekreftet. Du kan prøve igjen eller bekrefte under «Innstillinger for selskapet».':
    'Ownership was not verified. You can try again or verify later under "Company settings".',
  'Eierskapet ble ikke bekreftet. Du kan gjøre det nå eller senere under «Innstillinger for selskapet».':
    'Ownership was not verified. You can do it now or later under "Company settings".',
  'Innlogging med ID-porten er ikke slått på i denne installasjonen av Myntos.':
    'ID-porten sign-in is not enabled in this Myntos installation.',

  // --- Common buttons, actions & form labels ---
  Lagre: 'Save',
  'Lagre endringer': 'Save changes',
  'Lagrer …': 'Saving …',
  Lagret: 'Saved',
  'Lagret.': 'Saved.',
  Avbryt: 'Cancel',
  Tilbake: 'Back',
  Neste: 'Next',
  Fortsett: 'Continue',
  Bekreft: 'Confirm',
  'Bekreft sletting': 'Confirm deletion',
  Send: 'Send',
  'Sender …': 'Sending …',
  Sendt: 'Sent',
  Slett: 'Delete',
  'Sletter …': 'Deleting …',
  Fjern: 'Remove',
  Rediger: 'Edit',
  Endre: 'Change',
  Legg: 'Add',
  'Legg til': 'Add',
  Opprett: 'Create',
  'Oppretter …': 'Creating …',
  Last: 'Load',
  'Laster …': 'Loading …',
  'Last opp': 'Upload',
  'Last ned': 'Download',
  'Last ned PDF': 'Download PDF',
  'Last ned CSV': 'Download CSV',
  'Last ned Excel': 'Download Excel',
  'Last ned XML': 'Download XML',
  'Last ned ZIP': 'Download ZIP',
  Eksporter: 'Export',
  Importer: 'Import',
  Oppdater: 'Refresh',
  'Oppdaterer …': 'Refreshing …',
  Søk: 'Search',
  Filtrer: 'Filter',
  Nullstill: 'Reset',
  Kopier: 'Copy',
  Kopiert: 'Copied',
  'Kopiert!': 'Copied!',
  Vis: 'Show',
  'Vis detaljer': 'Show details',
  Skjul: 'Hide',
  Åpne: 'Open',
  Aktiver: 'Enable',
  Deaktiver: 'Disable',
  'Slå på': 'Turn on',
  'Slå av': 'Turn off',
  Godkjenn: 'Approve',
  Avslå: 'Reject',
  Bokfør: 'Post',
  'Bokfører …': 'Posting …',
  Bokført: 'Posted',
  Reverser: 'Reverse',
  'Reverserer …': 'Reversing …',
  Krediter: 'Credit',
  Utsted: 'Issue',
  Utstedt: 'Issued',
  Kontroller: 'Validate',
  'Kontrollerer …': 'Validating …',
  Forhåndsvis: 'Preview',
  Skriv: 'Write',
  'Skriv ut': 'Print',
  Start: 'Start',
  Stopp: 'Stop',
  Pause: 'Pause',
  Gjenoppta: 'Resume',
  Fullfør: 'Complete',

  // --- Common statuses & badges ---
  Alle: 'All',
  Aktiv: 'Active',
  Aktive: 'Active',
  Inaktiv: 'Inactive',
  Utkast: 'Draft',
  Venter: 'Pending',
  Godkjent: 'Approved',
  Avslått: 'Rejected',
  Betalt: 'Paid',
  Ubetalt: 'Unpaid',
  Forfalt: 'Overdue',
  Levert: 'Submitted',
  'Ikke levert': 'Not submitted',
  Åpen: 'Open',
  Lukket: 'Closed',
  Låst: 'Locked',
  Avsluttet: 'Closed',
  Reversert: 'Reversed',
  Kreditert: 'Credited',
  Fullført: 'Completed',
  Pågår: 'In progress',
  Feilet: 'Failed',
  Avbrutt: 'Cancelled',
  Ukjent: 'Unknown',
  ukjent: 'unknown',
  Valgfri: 'Optional',
  Valgfritt: 'Optional',
  Påkrevd: 'Required',
  På: 'On',
  Av: 'Off',

  // --- Roles ---
  Eier: 'Owner',
  eier: 'owner',
  Administrator: 'Administrator',
  administrator: 'administrator',
  Medlem: 'Member',
  medlem: 'member',
  Leser: 'Viewer',
  leser: 'viewer',
  Revisor: 'Auditor',
  revisor: 'auditor',
  Ansatt: 'Employee',
  ansatt: 'employee',

  // --- Common form fields & table headers ---
  Navn: 'Name',
  'Fullt navn': 'Full name',
  'E-post': 'Email',
  'E-postadresse': 'Email address',
  Passord: 'Password',
  'Passordet ditt': 'Your password',
  Telefon: 'Phone',
  Adresse: 'Address',
  Gateadresse: 'Street address',
  Postnummer: 'Postal code',
  Poststed: 'City',
  Land: 'Country',
  Organisasjonsnummer: 'Organisation number',
  Orgnr: 'Org. no.',
  'Org.nr.': 'Org. no.',
  Selskap: 'Company',
  Kontonummer: 'Bank account number',
  Konto: 'Account',
  Kontoer: 'Accounts',
  Dato: 'Date',
  'Fra dato': 'From date',
  'Til dato': 'To date',
  Forfallsdato: 'Due date',
  Fakturadato: 'Invoice date',
  Fakturanummer: 'Invoice number',
  Bilagsnummer: 'Voucher number',
  Bilagsdato: 'Voucher date',
  Periode: 'Period',
  År: 'Year',
  Måned: 'Month',
  Uke: 'Week',
  Dag: 'Day',
  Timer: 'Hours',
  Beskrivelse: 'Description',
  Tekst: 'Text',
  Kommentar: 'Comment',
  Notat: 'Note',
  Merknad: 'Note',
  Begrunnelse: 'Reason',
  Kategori: 'Category',
  Type: 'Type',
  Status: 'Status',
  Rolle: 'Role',
  Antall: 'Quantity',
  Enhet: 'Unit',
  Pris: 'Price',
  Enhetspris: 'Unit price',
  Rabatt: 'Discount',
  Valuta: 'Currency',
  Valutakurs: 'Exchange rate',
  Beløp: 'Amount',
  'Beløp inkl. mva': 'Amount incl. VAT',
  'MVA-beløp (kr)': 'VAT amount (NOK)',
  'Kode 14 (ren mva · 25 %): hele beløpet du skriver inn føres som 100 % fradragsberettiget inngående mva (konto 2710). Brukes bare på selve innførselsmva-linjen fra tollpass eller speditør.':
    'Code 14 (VAT only · 25%): the entire amount you enter is posted as 100% deductible input VAT (account 2710). Use only for the import VAT line from customs or a freight forwarder.',
  'Kode 15 (ren mva · 15 %): hele beløpet du skriver inn føres som 100 % fradragsberettiget inngående mva (konto 2710). Brukes bare på selve innførselsmva-linjen fra tollpass eller speditør (matvarer).':
    'Code 15 (VAT only · 15%): the entire amount you enter is posted as 100% deductible input VAT (account 2710). Use only for the import VAT line from customs or a freight forwarder (food).',
  'Beløp eks. mva': 'Amount excl. VAT',
  Mva: 'VAT',
  'Mva-kode': 'VAT code',
  'Mva-sats': 'VAT rate',
  Sats: 'Rate',
  Grunnlag: 'Basis',
  Sum: 'Total',
  Totalt: 'Total',
  Saldo: 'Balance',
  Debet: 'Debit',
  Kredit: 'Credit',
  Kunde: 'Customer',
  Kunder: 'Customers',
  Kontaktpersoner: 'Contacts',
  Leverandør: 'Supplier',
  Leverandører: 'Suppliers',
  // Choosing a supplier, or adding one in place (QuickSupplierPanel)
  'Velg leverandør': 'Select supplier',
  'Ingen leverandører ennå': 'No suppliers yet',
  'Ny leverandør': 'New supplier',
  'Opprett leverandør': 'Create supplier',
  Leverandørnavn: 'Supplier name',
  'Organisasjonsnummer (valgfritt)': 'Organisation number (optional)',
  '9 siffer': '9 digits',
  'Hent fra Brreg': 'Look up in Brreg',
  'Treff i Enhetsregisteret': 'Matches in Brønnøysundregistrene',
  'Adresse og land (valgfritt)': 'Address and country (optional)',
  'Lagre leverandør': 'Save supplier',
  Motpart: 'Counterparty',
  Prosjekt: 'Project',
  Avdeling: 'Department',
  Driftsgren: 'Branch',
  Referanse: 'Reference',
  'Deres referanse': 'Your reference',
  Ordrenummer: 'Order number',
  Vedlegg: 'Attachments',
  Dokument: 'Document',
  Dokumenter: 'Documents',
  Fil: 'File',
  Filer: 'Files',
  Handlinger: 'Actions',
  Handling: 'Action',
  Opprettet: 'Created',
  Oppdatert: 'Updated',
  Språk: 'Language',
  'Norsk (bokmål)': 'Norwegian (Bokmål)',
  'Engelsk (English)': 'English',

  // --- Common accounting terms ---
  Inntekter: 'Revenue',
  Inntekt: 'Revenue',
  Kostnader: 'Expenses',
  Kostnad: 'Expense',
  Resultat: 'Net income',
  Driftsresultat: 'Operating profit',
  Årsresultat: 'Net profit for the year',
  Eiendeler: 'Assets',
  Gjeld: 'Liabilities',
  Egenkapital: 'Equity',
  Balanse: 'Balance sheet',
  Resultatregnskap: 'Income statement',
  Saldobalanse: 'Trial balance',
  Hovedbok: 'General ledger',
  Kundereskontro: 'Accounts receivable',
  Leverandørreskontro: 'Accounts payable',
  'Inngående mva': 'Input VAT',
  'Utgående mva': 'Output VAT',
  'Å betale': 'Amount payable',
  'Til gode': 'Amount refundable',
  Forskuddstrekk: 'Withholding tax',
  Feriepenger: 'Holiday pay',
  Bruttolønn: 'Gross salary',
  Nettolønn: 'Net pay',
  Lønnsslipp: 'Payslip',
  Lønnsslipper: 'Payslips',
  Skattekort: 'Tax card',
  Kreditnota: 'Credit note',
  Purring: 'Payment reminder',
  Betalingspåminnelse: 'Payment reminder',
  Inkassovarsel: 'Debt collection notice',
  Kontantstrøm: 'Cash flow',
  Inn: 'In',
  Ut: 'Out',
  Innbetaling: 'Incoming payment',
  Utbetaling: 'Outgoing payment',
  Sist: 'Last',
  'Ingen treff.': 'No results found.',
  'Noe gikk galt. Prøv igjen.': 'Something went wrong. Please try again.',
  'Noe gikk galt hos oss. Prøv igjen om litt.': 'Something went wrong on our end. Please try again shortly.',
  'Fikk ikke kontakt med serveren.': 'Could not reach the server.',

  // --- Shared strings across multiple pages & components ---
  '(valgfritt)': '(optional)',
  '9 sifre': '9 digits',
  'Adresse (valgfritt)': 'Address (optional)',
  'Alle kategorier': 'All categories',
  'Alle statuser': 'All statuses',
  'Alt, også bilag': 'Everything, including vouchers',
  'Altinn-tilkobling': 'Altinn connection',
  'Anonymiserte rettelser': 'Anonymised corrections',
  'Avbryt redigering': 'Cancel editing',
  Avsender: 'Sender',
  Avskrivning: 'Depreciation',
  Avstemt: 'Reconciled',
  Avtaletype: 'Agreement type',
  Balansedato: 'Balance sheet date',
  Bankkonto: 'Bank account',
  'Begrunnelse (valgfritt)': 'Reason (optional)',
  'Beløp (NOK)': 'Amount (NOK)',
  'Beløp eks. mva (kr)': 'Amount excl. VAT (NOK)',
  'Beskrivelse (valgfritt)': 'Description (optional)',
  Betalingsdato: 'Payment date',
  'Betalt beløp (kr)': 'Amount paid (NOK)',
  'Betalt via': 'Paid via',
  'Bilags-ID': 'Voucher ID',
  'Bilagstekst (valgfritt)': 'Voucher description (optional)',
  'Bokfør bilag': 'Post voucher',
  'Bokført verdi': 'Book value',
  Bruksstatistikk: 'Usage statistics',
  Brutto: 'Gross',
  'Buskap og lager': 'Livestock and inventory',
  'Daglig leder': 'Managing director',
  Differanse: 'Difference',
  Dimensjon: 'Dimension',
  'Du har lesetilgang': 'You have read-only access',
  'Dyp analyse': 'Deep analysis',
  'E-post (valgfritt)': 'Email (optional)',
  'Egen KI-backend': 'Custom AI backend',
  'Egendefinert (OpenAI-kompatibel)': 'Custom (OpenAI-compatible)',
  Eierandel: 'Ownership share',
  Emne: 'Subject',
  'En større modell i Norge/EU. Krever KI-plan.': 'A larger model in Norway/EU. Requires an AI plan.',
  Endring: 'Change',
  'F.eks. Kari Nordmann': 'E.g. Kari Nordmann',
  Fakturaer: 'Invoices',
  Fase: 'Stage',
  'Faste fakturaer': 'Recurring invoices',
  'Filtrer etter status': 'Filter by status',
  'Flytte fra et annet program': 'Migrate from another program',
  Forfall: 'Due date',
  'Forhåndsvis bilag': 'Preview voucher',
  Forhåndsvisning: 'Preview',
  Formuesverdi: 'Wealth tax value',
  Formål: 'Purpose',
  Fra: 'From',
  Frist: 'Deadline',
  'Frist (valgfritt)': 'Deadline (optional)',
  'Fødselsnummer / D-nummer (11 siffer)': 'National ID / D-number (11 digits)',
  Gebyr: 'Fee',
  'Gjennomgå før føring': 'Review before posting',
  'Lite-modellnavn': 'Lite model name',
  'Hele året': 'Full year',
  'Hent regnskapet': 'Import the books',
  'Hent regnskapet fra et annet program': 'Import your books from another program',
  Historikk: 'History',
  'Hopp over': 'Skip',
  'Hopp til seksjon': 'Jump to section',
  'Hva deles på hvert nivå?': 'What is shared at each level?',
  Ingen: 'None',
  'Ingen ansatt valgt': 'No employee selected',
  'Ingen frister Myntos kjenner til det neste året.': 'No upcoming deadlines known to Myntos in the next year.',
  'Ingen regnskap ennå': 'No companies yet',
  Ingenting: 'Nothing',
  'Inn og ut': 'In and out',
  Inngående: 'Incoming',
  Inntektsår: 'Income year',
  Integrasjoner: 'Integrations',
  'Inviter en KI': 'Invite an AI',
  'KI-innstillinger': 'AI settings',
  'Koble til e-post': 'Connect email',
  'Tilkoblet e-post': 'Connected email',
  'KI-nivå': 'AI level',
  'KI-revisor': 'AI auditor',
  'KID (valgfritt)': 'KID reference (optional)',
  Kilde: 'Source',
  Klient: 'Client',
  'Klient:': 'Client:',
  'Internt notat': 'Internal note',
  Kode: 'Code',
  'Kopier lenke': 'Copy link',
  Kostnadskonto: 'Expense account',
  Kostpris: 'Cost price',
  'Lagre innstillinger': 'Save settings',
  'Lagre oppsett': 'Save setup',
  'Lagre skattekort': 'Save tax card',
  'Lagre utkast': 'Save draft',
  Landbruk: 'Agriculture',
  'Last ned alt (ZIP)': 'Download all (ZIP)',
  'Legg til konto': 'Add account',
  'Legg til linje': 'Add line',
  'Legg ved bilde': 'Attach image',
  'Legg ved fil': 'Attach file',
  'Legg ved fil (PDF, bilde eller tekst), eller lim inn / slipp i feltet':
    'Attach file (PDF, image, or text), or paste / drop in the box',
  Leverandørfaktura: 'Supplier invoice',
  Linjer: 'Lines',
  'Lukk bekreftelse': 'Close confirmation',
  'Lukk vindu': 'Close dialog',
  'Lukket toppmodell i EU. Krever KI Pro eller KI Ekspert.': 'Closed-weights flagship model in the EU. Requires AI Pro or AI Expert.',
  'Lønn og a-melding': 'Payroll and A-melding',
  MVA: 'VAT',
  Mai: 'May',
  Melding: 'Message',
  Mengde: 'Quantity',
  'Merknad (valgfritt)': 'Note (optional)',
  'Merverdiavgift (MVA)': 'Value-added tax (VAT)',
  Metode: 'Method',
  'Mva-beløp': 'VAT amount',
  Netto: 'Net',
  'Notat (valgfritt)': 'Note (optional)',
  'Notater (valgfritt)': 'Notes (optional)',
  'Nr.': 'No.',
  Ny: 'New',
  Nye: 'New',
  Oppgave: 'Return',
  Oppgjørsdato: 'Settlement date',
  Ordning: 'Scheme',
  Part: 'Party',
  'Per dato': 'As of date',
  Planlagt: 'Planned',
  Post: 'Entry',
  Prioritet: 'Priority',
  'Private uttak': 'Private withdrawals',
  Prosjektnavn: 'Project name',
  'Registrer betaling': 'Record payment',
  'Registrer utgift': 'Record expense',
  Regnskapsår: 'Financial year',
  'Resonnerende modell i Norge/EU. Tregere. Krever KI-plan.': 'Reasoning model in Norway/EU. Slower. Requires an AI plan.',
  'Resultat før skatt': 'Profit before tax',
  Retning: 'Direction',
  Saldogruppe: 'Depreciation group',
  Salgskonto: 'Revenue account',
  Sammendrag: 'Summary',
  Sammenligning: 'Comparison',
  Selskapet: 'The company',
  Skatt: 'Tax',
  'Skjul skjema': 'Hide form',
  Spørsmål: 'Questions',
  Startdato: 'Start date',
  Sted: 'Location',
  'Sum bilag': 'Total vouchers',
  'Sum egenkapital': 'Total equity',
  'Sum eiendeler': 'Total assets',
  'Sum eks. mva': 'Total excl. VAT',
  Termin: 'VAT period',
  'Test tilkobling': 'Test connection',
  Tidspunkt: 'Timestamp',
  'Til faktura': 'To invoice',
  'Til forsiden': 'To home page',
  'Tilbake til skjemaet': 'Back to the form',
  Tilgang: 'Access',
  Tittel: 'Title',
  'Totalt krav': 'Total claim',
  'Trekk den tilbake': 'Revoke it',
  Utbytte: 'Dividend',
  Utgående: 'Outgoing',
  'Valgfri bilagstekst': 'Optional voucher description',
  Varelinjer: 'Line items',
  Verdi: 'Value',
  Vilkår: 'Terms',
  'Vis deaktiverte': 'Show disabled',
  bruksvilkårene: 'terms of use',
  eller: 'or',
  'f.eks. 0301': 'e.g. 0301',
  'først.': 'first.',
  kontoplanen: 'the chart of accounts',
  mot: 'against',
  personvernerklæringen: 'privacy policy',
  på: 'on',
  Avansert: 'Advanced',
  Ferdig: 'Done',
  'Fyll inn detaljer manuelt': 'Enter details manually',
  'Fyll ut med KI': 'Fill in with AI',
  'Åpen modell i Norge. Alltid med.': 'Open-weights model in Norway. Always included.',
  'Året etter': 'Next year',
  'Året før': 'Previous year',
  'Årsregnskap (RR-0002)': 'Annual accounts (RR-0002)',

  // --- Shared OIDC / callback error strings ---
  'Innloggingen ble avbrutt.': 'Sign-in was cancelled.',
  'Innloggingen kunne ikke starte. Det er en feil hos oss, ikke hos deg. Vi har fått beskjed.':
    'Sign-in could not be started. This is a problem on our end, not yours. We have been notified.',
  'Innloggingen ga ikke høyt nok sikkerhetsnivå. Logg inn med BankID, Buypass eller Commfides i stedet for MinID.':
    'The sign-in did not reach a high enough security level. Sign in with BankID, Buypass, or Commfides instead of MinID.',
  'Innloggingen tok for lang tid. Prøv en gang til.': 'Sign-in took too long. Please try again.',
  'Innloggingen ble startet i en annen nettleser, eller du har startet en ny innlogging siden. Prøv en gang til herfra.':
    'Sign-in was started in another browser, or you started a newer sign-in since. Please try again from here.',
  'Vi fikk ikke bekreftet kontoen din hos leverandøren. Prøv en gang til.':
    'We could not verify your account with the provider. Please try again.',
  'Det finnes allerede en Myntos-konto med denne e-postadressen, og leverandøren har ikke bekreftet at adressen er din. Logg inn på vanlig måte i stedet.':
    'A Myntos account already exists with this email address, and the provider has not verified that the address is yours. Sign in with your usual method instead.',
  'Det finnes allerede en Myntos-konto med denne e-postadressen. Prøv å logge inn på nytt.':
    'A Myntos account already exists with this email address. Please try signing in again.',
  'Kontoen er deaktivert.': 'This account is disabled.',
  'Ingen Myntos-konto er koblet til denne BankID-en ennå. Har du konto, logg inn som vanlig og bytt til BankID under «Din konto». Ellers kan du opprette en konto med BankID.':
    'No Myntos account is linked to this BankID yet. If you already have an account, sign in normally and switch to BankID under "Your account". Otherwise, create a new account with BankID.',
  'Denne innloggingen er allerede koblet til en annen Myntos-konto, eller kontoen har en av samme slag fra før.':
    'This sign-in is already linked to another Myntos account, or your account already has one of the same kind.',
  'Koblingen ble startet fra en annen innlogging enn den du har nå. Start den på nytt fra «Din konto».':
    'Linking was started from a different session than the one you are currently signed in to. Start again from "Your account".',
  'ID-porten-innloggingen ble startet fra en annen Myntos-innlogging enn den du har nå, så vi tok den ikke i bruk. Start den på nytt herfra.':
    'The ID-porten sign-in was started from a different Myntos session than your current one, so we did not use it. Please start again from here.',
  'Kontoen logger inn med BankID, og bare med BankID. Passord, Google og Microsoft kan ikke brukes på den.':
    'This account signs in with BankID, and only with BankID. Password, Google, and Microsoft cannot be used with it.',
  'Kontoen med denne e-postadressen logger inn med BankID. Logg inn med BankID i stedet.':
    'The account with this email address signs in with BankID. Sign in with BankID instead.',
  'Bytte til BankID må startes fra «Din konto», der du bekrefter det med passordet ditt.':
    'Switching to BankID must be started from "Your account", where you confirm with your password.',
  'Innloggingen feilet. Prøv en gang til.': 'Sign-in failed. Please try again.',
  'Innloggingen med ID-porten feilet. Prøv igjen.': 'ID-porten sign-in failed. Please try again.',
  'Koblingen feilet. Prøv en gang til.': 'Linking failed. Please try again.',
  'Registreringen feilet. Prøv en gang til.': 'Registration failed. Please try again.',
  'Språk i Myntos': 'Language in Myntos',
  'Velg hvilket språk Myntos skal bruke i grensesnittet, e-poster, feilmeldinger og KI-chat. Valget lagres på kontoen din og følger deg på tvers av enheter og portaler.':
    'Choose which language Myntos uses for the interface, emails, error messages, and AI chat. Your choice is saved to your account and follows you across devices and portals.',

  // --- Shared KI mascot loader & collapsible thinking dropdown ---
  'Leser regnskapet …': 'Reading the accounts …',
  'Leser norsk lovverk …': 'Reading Norwegian laws …',
  'Leser relevante norske lover, satser og grenser …':
    'Reading relevant Norwegian laws, rates, and thresholds …',
  'Setter sammen og genererer PDF-dokumentet …':
    'Composing and generating the PDF document …',
  'Tenker …': 'Thinking …',
  Tankeprosess: 'Thought process',
  'Henter resultatregnskap, balanse, fakturaer, frister og relevante bilag …':
    'Fetching income statement, balance sheet, invoices, deadlines, and relevant vouchers …',
  'Leste regnskapet.': 'Read the accounts.',
  'Leste regnskapet og norsk lovverk.': 'Read the accounts and Norwegian laws.',
  'Leste regnskapet. Vurderer svaret …': 'Read the accounts. Working out the answer …',
  'Vurderer spørsmålet …': 'Working out the answer …',
  'Leste regnskapet og svarte direkte.': 'Read the accounts and answered directly.',
  'Svarte direkte uten egen tankeprosess.': 'Answered directly without a separate thought trace.',
  'Åpner KI-chat …': 'Opening AI chat …',
  'Fikk ikke åpnet samtalen i KI-chat. Prøv igjen.':
    'Could not open the conversation in AI chat. Please try again.',

  // --- Shared Kronel sister-program links & banners ---
  Kronel: 'Kronel',
  'Kronel.no': 'Kronel.no',
  'Kronel.no ↗': 'Kronel.no ↗',
  'Kronel.no (uten KI) ↗': 'Kronel.no (no AI) ↗',
  'Se Kronel.no ↗': 'Visit Kronel.no ↗',
  'Flytte fra Kronel': 'Move from Kronel',
  '. Søsterprogram uten KI:': '. Sister program without AI:',
  'Søsterprogrammet vårt,': 'Our sister program,',
  'Tips om søsterprogrammet Kronel': 'About our sister program Kronel',
  'Vil du ha regnskap helt uten KI?': 'Want accounting completely without AI?',
  'Prøv søsterprogrammet vårt, Kronel.no (100 % gratis og manuelt)':
    'Try our sister program, Kronel.no (100% free and manual)',
  'Regnskapsregisterets forsinkelsesgebyr starter 1. august også når 31. juli faller på helg.':
    "Regnskapsregisteret's late fee starts on 1 August even when 31 July falls on a weekend.",
  'Vil du heller ha et regnskapsprogram helt uten KI?':
    'Would you rather use an accounting program completely without AI?',
  Kontonavn: 'Account name',
  'Norge (NO)': 'Norway (NO)',
  Privatperson: 'Private individual',
  'Privatperson (uten org.nr.)': 'Private individual (no org. no.)',
  'Privatperson uten org.nr.': 'Private individual without org. no.',
  'Sett opp selskap': 'Set up company',

  // --- Shared KiInput hints & links ---
  'Medium, Smart og Ultra krever en KI-plan.': 'Medium, Smart, and Ultra require an AI plan.',
  'Se KI-planene': 'See AI plans',
  'Om KI-nivåene': 'About AI levels',
  'Bytt plan': 'Change plan',
  'Velg en ny plan': 'Choose a new plan',

  // --- Shared tab, heading, action, and placeholder labels ---
  Innstillinger: 'Settings',
  Ansatte: 'Employees',
  Avtale: 'Contract',
  Dokumentarkiv: 'Document archive',
  'Kunde eller leverandør': 'Customer or supplier',
  'Legg til ansatt': 'Add employee',
  'Kari Nordmann': 'Jane Doe',
  Norge: 'Norway',
  EØS: 'EEA',
  'Myntos: norsk regnskapsprogram med offentlig kildekode':
    'Myntos: Norwegian accounting program with public source code',

  // --- Shared PDF logo layout picker (/faktura/ and /organisasjon/) ---
  'Utforming på PDF-toppen': 'PDF header layout',
  'Plassering av firmalogo og selskapsnavn på nye fakturaer, tilbud, pakksedler og purringer.':
    'Placement of company logo and name on new invoices, quotes, packing slips, and payment reminders.',
  'Ved siden av navn': 'Beside name',
  'Logo og navn på samme linje.': 'Logo and name on the same line.',
  'Over navn': 'Above name',
  'Logo øverst med navnet under.': 'Logo on top with name below.',
  'Kun logo øverst': 'Logo only at top',
  'Bare logo øverst, navn i bunntekst.': 'Logo only at top, name in footer.',
  'Ingen logo': 'No logo',
  'Kun selskapsnavnet på PDF-ene.': 'Company name only on PDFs.',

  // --- Shared runtime strings across lib/*.ts ---
  'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.':
    'We blocked a request for a different company than the one you are viewing. Please reload the page.',
  'Fikk ikke lest svaret fra serveren.': 'Could not read the response from the server.',
  'Lesingen ble avbrutt før forslaget var ferdig.':
    'Reading was interrupted before the suggestion finished.',
  'Svaret ble avbrutt før det ble ferdig. Prøv igjen.':
    'The response was interrupted before it finished. Please try again.',
  'Ingen selskaper ennå.': 'No companies yet.',
  'Send svar': 'Send answer',
  'ukjent tjener': 'unknown server',
  'Microsoft Graph (kun lesetilgang · Mail.Read)': 'Microsoft Graph (read-only · Mail.Read)',
  'Godkjenn først': 'Approve first',
  'Faktura til Bygg AS for 10 timer rådgivning levert 14. oktober, 1 500 kroner timen. Deres ref: Ola Nordmann':
    'Invoice Bygg AS for 10 hours of advisory delivered 14 October, NOK 1,500 per hour. Their ref: Ola Nordmann',
  'Kunne ikke koble til e-postboksen. Prøv igjen fra denne siden.':
    'Could not connect the mailbox. Please try again from this page.',
  'I din kontoplan': 'In your chart of accounts',
  'Ikke opprettet i kontoplanen': 'Not added to your chart of accounts',
  'Vis færre': 'Show fewer',
  'Kunne ikke laste artikkelen akkurat nå.': 'Could not load the article right now.',
  'Kontoer (NS 4102)': 'Accounts (NS 4102)',
  'Søker …': 'Searching …',
  'Fikk ikke lastet svarvisningen akkurat nå. Prøv igjen.':
    'Could not load the answer view right now. Please try again.',
  'Ingen tall å vise for perioden.': 'No figures to show for this period.',
  'Ingen bilag i perioden.': 'No vouchers in this period.',
  'Vis tallene': 'Show numbers',
  Salg: 'Sales',
  Kjøp: 'Purchases',
  Østerrike: 'Austria',
  Lør: 'Sat',
  Søn: 'Sun',
  Laster: 'Loading',
  'Myntos-maskoten holder et godkjent bilag': 'The Myntos mascot holding an approved voucher',
  'Myntos-maskoten sender en EHF-faktura': 'The Myntos mascot sending an EHF invoice',
  'Myntos-maskoten holder en kalkulator': 'The Myntos mascot holding a calculator',
  'Myntos-maskoten sjekker detaljer med forstørrelsesglass':
    'The Myntos mascot checking details with a magnifying glass',
  'Myntos-maskoten bærer en SAF-T-flytteeske': 'The Myntos mascot carrying a SAF-T moving box',
  'Myntos-maskoten nyter en kaffepause': 'The Myntos mascot enjoying a coffee break',
  'Myntos-maskoten tenker på et svar': 'The Myntos mascot thinking of an answer',
  'Myntos-maskoten er klar for første bilag': 'The Myntos mascot ready for the first voucher',
  'Myntos-maskoten feirer at oppgaven er levert': 'The Myntos mascot celebrating a completed filing',
  'Myntos-maskoten lurer på hvor siden ble av': 'The Myntos mascot wondering where the page went',
  'Myntos-maskoten holder et personvernskjold': 'The Myntos mascot holding a privacy shield',

  // --- Shared PSD2 workflow payment modal (`lib/psd2_pay_flow.ts`) ---
  'Betal leverandørfaktura i banken': 'Pay supplier invoice via bank',
  'Kontroller beløp og konto før betalingen opprettes for BankID-godkjenning.':
    'Review the amount and account before creating the payment for BankID approval.',
  'Nettolønn sendes som bankutbetaling. Eventuelt forskuddstrekk sendes som egen betaling til Skatteetaten.':
    'Net salaries are sent as a bank payroll payout. Any withholding tax is sent as a separate payment to Skatteetaten.',
  'Betaling opprettes med kontonummer og KID fra Skatteetaten.':
    'Payment is created using the account number and KID from Skatteetaten.',
  'Betal krav fra Skatteetaten i banken': 'Pay Skatteetaten claim via bank',
  'Kontroller kontonummer, KID og forfallsdato før du godkjenner med BankID.':
    'Review the account number, KID, and due date before approving with BankID.',
  'Totalt å betale': 'Total to pay',
  'Totalt å utbetale': 'Total to pay out',
  'Forskuddstrekk til Skatteetaten': 'Withholding tax to Skatteetaten',
  'Konto 7694.05.24802 · Forfall neste virkedag': 'Account 7694.05.24802 · Due next business day',
  'Følgende fakturaer mangler registrert kontonummer. Oppgi kontonummer eller IBAN (og eventuelt BIC for utland):':
    'The following invoices are missing a registered bank account. Enter an account number or IBAN (and optional BIC for cross-border):',
  '11 sifre': '11 digits',
  'BIC / SWIFT (valgfritt)': 'BIC / SWIFT (optional)',
  'F.eks. DEUTDEFF': 'E.g. DEUTDEFF',
  'Fra bankkonto': 'From bank account',
  'Felles forfallsdato (valgfritt)': 'Shared due date (optional)',
  'BankID-metode': 'BankID method',
  'BankID i nettleser': 'BankID in browser',
  'QR-kode i mobilbank': 'QR code in mobile bank',
  'KID for forskuddstrekk (valgfritt)': 'KID for withholding tax (optional)',
  'Hentes fra skatteetaten.no ved behov': 'Fetch from skatteetaten.no if needed',
  'Forfallsdato for forskuddstrekk settes automatisk til neste norske virkedag etter lønnsutbetaling.':
    'The due date for withholding tax is automatically set to the next Norwegian business day after salary payout.',
  'Opprett betaling i banken': 'Create payment in bank',
  'Oppretter betaling…': 'Creating payment…',
  'Valutakursen har utløpt': 'The exchange rate quote has expired',
  'Jeg bekrefter at jeg inngår en bindende valutakursavtale med banken (kansellering kan medføre kursgebyr).':
    'I confirm that I am entering a binding FX quote agreement with the bank (cancellation may incur a fee).',
  'Bekreft den bindende valutakursavtalen før du godkjenner med BankID.':
    'Confirm the binding FX quote agreement before approving with BankID.',
  'Starter BankID…': 'Starting BankID…',
  'Skann QR-koden med bankappen for å godkjenne betalingen.':
    'Scan the QR code with your banking app to approve the payment.',
  'QR-kode for BankID-godkjenning': 'QR code for BankID approval',
  'Sender deg videre til BankID-godkjenning. Hvis siden ikke åpner seg automatisk, bruk knappen under.':
    'Redirecting you to BankID approval. If the page does not open automatically, use the button below.',
  'Åpne BankID-godkjenning': 'Open BankID approval',
  'Betalingen er sendt til banken for godkjenning. Følg status under Bankintegrasjon.':
    'The payment has been sent to the bank for approval. Track its status under Bank integration.',
  'Start BankID på nytt': 'Restart BankID',
  'Følg status og bokfør under Bankintegrasjon': 'Track status and post under Bank integration',
  'Godkjenn lønn med BankID': 'Approve payroll with BankID',
  'Godkjenn forskuddstrekk / utland med BankID': 'Approve withholding tax / cross-border with BankID',
  'Godkjenn øvrige betalinger med BankID': 'Approve other payments with BankID',
  'Godkjenn med BankID': 'Approve with BankID',
  'Velg en aktiv tilkoblet bankkonto først.': 'Select an active connected bank account first.',
  'Fyll inn manglende kontonummer eller IBAN før du oppretter betalingen.':
    'Fill in the missing account number or IBAN before creating the payment.',
  'Fyll inn betalingsmelding for hver faktura før du prøver igjen.':
    'Enter a payment message for each invoice before trying again.',
  'Mottakerkontoen godtok ikke KID. Du kan sende betalingen med vanlig betalingsmelding i stedet:':
    'The recipient account rejected KID. You can send the payment with a regular payment message instead:',
  'Opprett med betalingsmelding i stedet': 'Create with payment message instead',

  // --- Shared live PSD2 cash visibility strings across /, /likviditet/, /avstemming/, /organisasjon/, /drift/ ---
  'Bankkobling (PSD2)': 'Bank connection (PSD2)',
  'Ikke synkronisert ennå': 'Not synced yet',
  Disponibelt: 'Available',
  'Synkroniser bank': 'Sync bank',
  'Synkroniserer …': 'Syncing …',
  'Ingen saldo i NOK fra en tilkoblet bank er tilgjengelig ennå. Prognosen starter fra bokført saldo i hovedboken.':
    'No NOK balance from a connected bank is available yet. The forecast starts from the posted general ledger balance.',

  // --- External AI data-training warning (shared across /organisasjon/, /godkjenning/, /oauth-godkjenn/) ---
  'Viktig om personvern for eksterne KI-modeller':
    'Important privacy notice for external AI models',
  'De fleste KI-selskaper lagrer og trener på data du deler med dem, noe som kan gjøre opplysningene til offentlig kunnskap.':
    'Most AI companies save and train on data you share with them, which can make that information public knowledge.',
  'Våre egne innebygde KI-modeller lagrer eller trener aldri på dataene dine, men vi kan ikke love det samme for eksterne modeller du inviterer selv. Bruk skjer på eget ansvar.':
    'Our own built-in AI models never save or train on your data, but we cannot promise the same for external models you invite yourself. Use at your own risk.',
  'Greit, avbryt': 'Okay, cancel',
  'Fortsett og ikke vis igjen': "Continue and don't show again",

  // --- Shared PSD2 payment fee consent notices & entry gate (psd2_pay_flow.ts across /innkommende/, /leverandorfaktura/, /lonn/, /mva/, /meldinger/) ---
  'Betaling via Myntos krever gebyravtale': 'Paying via Myntos requires a fee agreement',
  'Å betale direkte gjennom Myntos koster et transaksjonsgebyr per gjennomført betaling. Du må først godta':
    'Paying directly through Myntos carries a transaction fee per completed payment. You must first accept',
  'gebyravtalen for bankbetalinger': 'the bank payment fee agreement',
  'før du kan betale direkte fra Myntos.': 'before you can pay directly from Myntos.',
  'Innenlands betaling (eks. mva)': 'Domestic payment (excl. VAT)',
  'Innenlands lønn per ansatt (eks. mva)': 'Domestic payroll per employee (excl. VAT)',
  Utenlandsbetaling: 'International payment',
  'Bare selskapets eier kan godta gebyravtalen under Innstillinger -> Tilkoblinger -> Bankintegrasjon.':
    'Only a company owner can accept the fee agreement under Settings -> Connections -> Bank integration.',
  'Gå til gebyravtale': 'Go to fee agreement',
  'Bekreft betaling via Myntos': 'Confirm payment via Myntos',
  'Ikke vis denne igjen': "Don't show this again",
  'Selskapets eier må godta prisene for bankbetalinger under Innstillinger -> Tilkoblinger -> Bankintegrasjon før utgående PSD2-betalinger kan opprettes.':
    'A company owner must accept the bank payment fee terms under Settings -> Connections -> Bank integration before outgoing PSD2 payments can be created.',
  'Selskapets eier må godta betalingsgebyrene før utgående betalinger kan opprettes.':
    'A company owner must accept the payment fee terms before outgoing payments can be created.',
  'Du må godta prisene for bankbetalinger før du kan opprette betalingen.':
    'You must accept the bank payment fee terms before creating the payment.',

  // --- Shared setup badge & bank integration navigation ---
  Bankintegrasjon: 'Bank integration',
  'Bankintegrasjon →': 'Bank integration →',
  'Administrer bankintegrasjon': 'Manage bank integration',
  'Se betalte planer →': 'View paid plans →',
  '90 dager': '90 days',
  'Brukes i stedet for melding': 'Used instead of message',
  'Melding (hvis uten KID)': 'Message (if without KID)',
  'Mottakers navn': 'Recipient name',
  'Oppdater status': 'Refresh status',
  'Synkroniser alle kontoer': 'Sync all accounts',
  Betalinger: 'Payments',
  'Oppsett for selskapet': 'Company setup',
  'Se planer': 'View plans',
  'Sett opp bankintegrasjon →': 'Set up bank integration →',
  'Sjekk betalinger hos Skatteetaten': 'Check payments with Skatteetaten',
  'Alle år': 'All years',

  // --- Shared public/portal-only navigation & signed-in CTAs ---
  'Ansattportal ↗': 'Employee portal ↗',
  'Til Timelister ↗': 'To Timesheets ↗',
  'Gå til oversikten': 'Go to overview',
  'Til oversikten': 'To overview',
  'Vis flere': 'Show more',
  'Fjern alle': 'Deselect all',

  // --- Shared src/lib/*.ts helpers & multi-bundle dynamic script strings ---
  'Laster hjelpeartikkel …': 'Loading help article …',
  Hjelpeartikkel: 'Help article',
  'Hvilken konto?': 'Which account?',
  'Rollen din kan søke i Kontohjelp og hjelpeartikler, men ikke starte KI-chat.':
    'Your role can search Account help and help articles, but cannot start an AI chat.',
  'Svarer …': 'Answering …',
  'Ukekvoten i KI-planen er brukt opp.': 'The weekly quota in your AI plan has been used up.',
  'Krever KI Pro eller KI Ekspert.': 'Requires AI Pro or AI Expert.',
  'Vi fant ingen tekst i bildene. Skriv det inn selv.':
    'We found no text in the images. Enter it manually.',
  'Vi fant ingen tekst i bildet. Skriv det inn selv.':
    'We found no text in the image. Enter it manually.',
  'Teksten fra bildene er lagt inn, men ble for lang og er kuttet. Se over den før du sender.':
    'The text from the images has been inserted, but was too long and has been truncated. Review it before sending.',
  'Teksten fra bildet er lagt inn, men ble for lang og er kuttet. Se over den før du sender.':
    'The text from the image has been inserted, but was too long and has been truncated. Review it before sending.',
  'Teksten fra bildene er lagt inn. Se over den før du sender.':
    'The text from the images has been inserted. Review it before sending.',
  'Teksten fra bildet er lagt inn. Se over den før du sender.':
    'The text from the image has been inserted. Review it before sending.',
  'Vi fikk ikke lest bildet.': 'Could not read the image.',
  Prosent: 'Percent',
  Andel: 'Share',
  'Ingen bilag': 'No vouchers',
  '1 ubehandlet faktura i Innboks': '1 unprocessed invoice in Inbox',
  Søppelpost: 'Spam',
  'Slettes automatisk etter 30 dager': 'Deleted automatically after 30 days',
  'Slettes innen 1 dag': 'Deleted within 1 day',
  'Når du godkjenner, godkjennes avsenderen for fremtidige e-poster til Innboks (også e-post uten PDF-vedlegg). Ingen innloggingstilgang til regnskapet gis.':
    'When you approve, this sender is approved for future emails to Inbox (including emails without a PDF attachment). No login access to the ledger is granted.',
  'Denne sikkerhetsendringen krever alltid din godkjenning før den utføres.':
    'This security change always requires your approval before it runs.',
  'Ikke lest ennå': 'Not read yet',
  'Blir ikke gjort': 'Will not do',
  'Krever handling': 'Action required',
  '1 tilkoblet bankkonto': '1 connected bank account',
  'BankID QR-kode for godkjenning': 'BankID QR code for approval',
  'QR-kode for tofaktorautentisering': 'QR code for two-factor authentication',
  'Avvist av bank': 'Rejected by bank',
  Avvist: 'Rejected',
  'Klar for godkjenning': 'Ready for approval',
  'Venter på 2. godkjenner': 'Awaiting 2nd approver',
  'Godkjent (BankID)': 'Approved (BankID)',
  'Planlagt i bank': 'Scheduled in bank',
  'Under behandling i bank': 'Processing in bank',
  'Feilet ved opprettelse': 'Failed on creation',
  'Delvis signert: venter på BankID-signering fra en 2. godkjenner (to-personers kontroll).':
    'Partially signed: awaiting BankID signing from a 2nd approver (dual control).',
  'Banken krever bekreftelse på SMS før betalingen fullføres.':
    'The bank requires SMS confirmation before the payment is completed.',
  'Ikke tilstrekkelig dekning på konto. Banken prøver igjen før eventuell avvisning.':
    'Insufficient funds in account. The bank will retry before declining.',
  'Kansellert av bruker eller i nettbank.': 'Cancelled by user or in online banking.',
  'Valutakurs utløpt før godkjenning.': 'Exchange rate expired before approval.',
  'Treff på faktura': 'Matched to invoice',
  'Utgående / retur': 'Outgoing / return',
  'Lønn og skattetrekk': 'Payroll and withholding tax',
  'Skatt og MVA': 'Tax and VAT',
  'Manuell betaling': 'Manual payment',
  'Venter på signering': 'Awaiting signing',
  'Du må godta prisene for bankbetalinger i «Priser og gebyravtale for bankbetalinger» før du kan sende utgående betalinger.':
    'You must accept the bank payment pricing under "Pricing and fee agreement for bank payments" before sending outgoing payments.',
  'Kryss av for at du inngår en bindende valutakursavtale (med kanselleringsgebyr ved avbrudd) før godkjenning.':
    'Tick the box to confirm that you are entering a binding FX rate agreement (with a cancellation fee if aborted) before approving.',
  'BankID-steget ble avbrutt eller avvist. Eventuelle ugodkjente betalinger eller påbegynte steg ligger fortsatt klare her i Myntos.':
    'The BankID step was cancelled or declined. Any unapproved payments or started steps remain ready here in Myntos.',
  'Ugyldig videresendingslenke fra serveren.': 'Invalid redirect URL from the server.',
  '(fradrag)': '(deductible)',
  Annet: 'Other',
  ingen: 'none',
  '(ingen)': '(none)',
  'Før betaling': 'Record payment',
  'OCR-avtale og KID i banken': 'OCR agreement and KID with your bank',
  'KID-innstillinger': 'KID settings',
  'Slik setter du opp OCR/KID i banken': 'How to set up OCR/KID with your bank',
  Innbetalinger: 'Incoming payments',

  // --- Shared across /organisasjon/#tilpasning, /faktura/, /massefakturering/, /kontoplan/, and docs ---
  'Innstillinger for selskapet → Tilgang': 'Company settings → Access',
  'Innstillinger for selskapet → Tilkoblinger': 'Company settings → Connections',
  'Innstillinger for selskapet → Tilpasning': 'Company settings → Customisation',
  'Innstillinger for selskapet → Tilpasning → KI i Myntos':
    'Company settings → Customisation → AI in Myntos',
  'Innstillinger for selskapet → Tilkoblinger → E-faktura':
    'Company settings → Connections → E-invoicing',
  'Innstillinger for selskapet → Tilkoblinger → Tilkoblet e-post for KI':
    'Company settings → Connections → Connected email for AI',
  Fakturanummerering: 'Invoice numbering',
  'Format, sifferlengde og neste løpenummer for faktura og kreditnota.':
    'Format, digit count, and next sequence number for invoices and credit notes.',
  'KID og OCR på faktura': 'KID and OCR on invoices',
  'OCR-avtale, KID-stil, lengde (4–25 siffer) og kontrollsiffer per bankkonto.':
    'OCR agreement, KID style, length (4–25 digits), and check digit per bank account.',
  'OCR av': 'OCR off',
  'Stil på faktura og plassering av firmalogo på PDF-toppen.':
    'Invoice style and company logo placement on the PDF header.',
  'Stil på faktura-PDF': 'Invoice PDF style',
  'Standard utseende for nye fakturaer. Enkeltfakturaer kan overstyres under Avansert.':
    'Default style for new invoices. Individual invoices can be overridden under Advanced.',
  'Firmalogo på PDF-toppen': 'Company logo on PDF header',
  'Utseende på e-post': 'Email style',
  'Stil på utgående e-poster og plassering av firmalogo i e-posttoppen.':
    'Style for outgoing emails and company logo placement in the email header.',
  'Stil på faktura-e-post': 'Invoice email style',
  'Standard utseende for utgående faktura-, tilbuds- og purrings-e-poster.':
    'Default look for outgoing invoice, quote, and reminder emails.',
  'Firmalogo i e-post': 'Company logo in emails',
  'Plassering av firmalogo og selskapsnavn øverst i utgående e-poster.':
    'Placement of the company logo and name at the top of outgoing emails.',
  'Bare logo øverst, navn i signaturen.': 'Logo only at top, name in signature.',
  'Logo øverst til høyre': 'Logo top right',
  'Tekst som uten logo, med logoen øverst til høyre.':
    'Same text as no logo, with the logo in the top right.',
  'Kun selskapsnavnet i e-postene.': 'Company name only in emails.',
  'Nordisk grønntone, toppstripe og grønn oppsummeringsboks.':
    'Nordic green accent, top bar, and tinted summary box.',
  'Seriffskrift, varm papirbakgrunn og doble skillelinjer.':
    'Serif typography, warm paper background, and double rules.',
  'Rammeløst hvitt oppsett med lette skillelinjer.':
    'Frameless white layout with light hairline dividers.',
  'Mørk marineblå e-posttopp, tydelig oppsummering og knapp.':
    'Deep navy email header, crisp summary, and action button.',
  'Endre logo': 'Edit logo',
  'Velg format for faktura- og kreditnotanummer. Allerede utstedte dokumenter endres ikke, og løpenummeret kan bare flyttes fremover (bokføringsforskriften § 5-1-3).':
    'Choose the format for invoice and credit note numbers. Already-issued documents are not changed, and the sequence number can only move forward (Bookkeeping Regulations § 5-1-3).',
  'Neste fakturanummer': 'Next invoice number',
  'Forventet KID i dag': 'Expected KID today',
  Nummerformat: 'Number format',
  'Årstall og løpenummer': 'Year and sequence number',
  'Nullstilles ved hvert årsskifte med årstall først.':
    'Resets each calendar year with the year first.',
  'Fortløpende nummer': 'Continuous sequence',
  'Løper videre uten å nullstilles ved årsskifte.':
    'Continues without resetting at the start of a new year.',
  'Antall sifre': 'Number of digits',
  Skilletegn: 'Separator',
  'Bindestrek (2026-0001)': 'Hyphen (2026-0001)',
  'Ingen skilletegn (20260001)': 'No separator (20260001)',
  'Neste løpenummer': 'Next sequence number',
  'Lagre fakturanummerering': 'Save invoice numbering',
  'Utseende på faktura-PDF': 'Invoice PDF style',
  'Vis eksempel': 'Show example',
  'Ren og nøytral, slik Myntos er satt opp fra start.':
    'Clean and neutral, as Myntos looks by default.',
  Moderne: 'Modern',
  'Nordisk grønntone, lys tabelltopp og betalingsboks.':
    'Nordic green accent, tinted table header, and payment box.',
  Klassisk: 'Classic',
  'Seriffskrift (Times) og doble regnskapslinjer.':
    'Serif typography (Times) and double accounting rules.',
  Minimalistisk: 'Minimalist',
  'Luftig oppsett med lette linjer og dempede ledetekster.':
    'Airy layout with light hairlines and muted labels.',
  Kontrast: 'Contrast',
  'Mørk marineblå tabelltopp, tydelige rader og markert sum.':
    'Deep navy table header, tinted rows, and bold total bar.',
  'Automatisk purreplan': 'Automatic reminder schedule',
  'Planen følger norske frister i inkassoforskriften §§ 1-2 og 1-3 og inkassoloven § 9: purregebyr tidligst 14 dager etter forfall og minst 14 dager mellom formell purring og inkassovarsel.':
    'The schedule follows Norwegian statutory deadlines under Debt Collection Regulation §§ 1-2 and 1-3 and Debt Collection Act § 9: reminder fees no earlier than 14 days after the due date, and at least 14 days between a formal reminder and a debt collection notice.',
  'Aktiver planlagt purreløp': 'Enable scheduled reminders',
  'Betalingspåminnelse (dager etter forfall)': 'Payment reminder (days after due date)',
  'Formell purring med gebyr (minst 14 dager)': 'Formal reminder with fee (at least 14 days)',
  'Inkassovarsel (minst 14 dager etter purring)':
    'Debt collection notice (at least 14 days after reminder)',
  'Beregn lovbestemt forsinkelsesrente automatisk':
    'Calculate statutory late payment interest automatically',
  'Send varsler på e-post via EØS-post når aktivert':
    'Send notices by email via EEA email when enabled',
  'Lagre purreplan': 'Save reminder schedule',
  'Ved årsslutt:': 'At year-end:',
  'Slå på landbruk': 'Enable agriculture',
  'Slå av landbruk': 'Disable agriculture',
  'La næringskoden avgjøre': 'Let industry code decide',
  Forrige: 'Previous',
  'Egen opplasting': 'Direct upload',
  Opplastet: 'Uploaded',
  'Mål: Bli mva-registrert': 'Goal: Become VAT-registered',
  'Se mva-veiviser →': 'Open VAT wizard →',
  'Skjul mål': 'Hide goal',
  'Mva-registrering': 'VAT registration',
  Til: 'To',
  '0 valgt': '0 selected',
  'f.eks. post@firma.no': 'e.g. post@company.com',
  'Legg til kontonummer under Selskapet': 'Add bank account number under The company',
  'Handel med utlandet: utenlandske leverandører og kunder':
    'Cross-border trade: foreign suppliers and customers',
  'Bokfør leverandørfaktura i utenlandsk valuta':
    'Book a foreign-currency supplier invoice',
  'Fakturer i utenlandsk valuta': 'Invoice in a foreign currency',
  'Lag faktura på engelsk': 'Issue an invoice in English',
  'Konsulenttjenester og frilansere fra utlandet':
    'Consultants and freelancers from abroad',
  'Salg og fakturering til kunder i utlandet (eksport)':
    'Sales and invoicing to foreign customers (export)',
  'konsulent utland': 'foreign consultant',
  eksport: 'export',
  'KI-analyse': 'AI analysis',
  'Fra banken': 'From bank',
  Testforetak: 'Test company',
  'Testforetak for øving og testing (fakturaer uten fakturanummer, ingen innsending til Altinn).':
    'Test company for practice and testing (invoices without statutory numbers, no Altinn submissions).',
  'Fakturaer får ikke fakturanummer, og innsending til Altinn, Skatteetaten, EHF, bank og e-post er deaktivert.':
    'Invoices do not receive statutory invoice numbers, and submissions to Altinn, Skatteetaten, EHF, bank, and email are disabled.',
  'Opprett ekte selskap': 'Create real company',
  'Slett testforetak': 'Delete test company',
  'Prøv med et testforetak': 'Try with a test company',
  'Opprett testforetak': 'Create test company',
  Testnummer: 'Test number',
  Tilkoblinger: 'Connections',
  'Bankintegrasjon (PSD2)': 'Bank integration (PSD2)',
  'Nettbutikk, betaling og kassasystem': 'Webshop, payment, and POS',
  'Faktura 1042': 'Invoice 1042',
  Mottaker: 'Recipient',
  'Send som EHF': 'Send as EHF',
  'Bekreft og bokfør': 'Confirm and post',
  'Bekreft bokføring': 'Confirm posting',
  'Tilbake til kompakt visning': 'Back to compact view',
  'Alle detaljer': 'All details',
  'Fylt ut med KI': 'Filled in with AI',
  'Myntos KI leste bilaget': 'Myntos AI read the document',
  'Forhåndsvisning av utkast': 'Draft preview',
  'Forhåndsvisning av bilag': 'Document preview',
  Fakturalinjer: 'Invoice lines',
  'Ny faktura': 'New invoice',
  'Del opp i flere linjer': 'Split into multiple lines',
  'Delvis avvist': 'Partially rejected',
  'Nettleseren kan ikke vise PDF direkte inne i vinduet. Bruk «Last ned PDF» over for å åpne utkastet.':
    'Your browser cannot display PDFs directly inside this window. Use "Download PDF" above to open the draft.',
  Favoritter: 'Favorites',
  'Fest i hurtigmenyen': 'Pin to quick bar',
  'Flere spesialverktøy': 'More specialty tools',
  'Prosjekt (valgfritt)': 'Project (optional)',
  ', og hver e-post har avmelding med ett klikk.': ', and every email includes one-click unsubscribe.',
  '1–8 bokstaver eller tall, valgfritt bindestrek til slutt (f.eks. INV- eller FAK-).':
    '1–8 letters or digits, optional trailing hyphen (e.g. INV- or FAK-).',
  '6 timer før': '6 hours before',
  '7 dager før': '7 days before',
  'Forhåndsvisning av PDF': 'PDF preview',
  'Fristpåminnelser på e-post': 'Deadline email reminders',
  'Få påminnelser før lovpålagte frister for selskaper du har tilgang til. Sendes bare for oppgaver som ikke er levert ennå, via EØS-tjenesten':
    'Receive reminders ahead of statutory deadlines for companies you have access to. Sent only for filings not yet submitted, via the EEA service',
  'INV-': 'INV-',
  'Inngående saldo': 'Opening balance',
  'Kvelden før': 'The evening before',
  'Når oppgaven kan leveres': 'When the filing opens',
  'Når vil du bli påminnet?': 'When would you like to be reminded?',
  'Prefiks (valgfritt)': 'Prefix (optional)',
  'Send fristpåminnelser på e-post': 'Send deadline reminders by email',
  'Utgående saldo': 'Closing balance',
  'Utsending av fristpåminnelser på e-post er ikke satt opp på denne installasjonen ennå. Valgene dine lagres likevel til tjenesten blir aktivert.':
    'Deadline email delivery is not configured on this installation yet. Your preferences are still saved until the service is enabled.',
  // Shared labels deduplicated across multiple route bundles
  "KI-chat": "AI chat",
  Fakturautkast: "Invoice draft",
  "Utfører …": "Executing …",
  Kontaktperson: "Contact person",
  "Ingen valgt": "None selected",
  "FIFO (først inn, først ut)": "FIFO (first in, first out)",
  Kansellert: "Cancelled",
  Kanseller: "Cancel",
  Justering: "Adjustment",
  "Kunne ikke laste ned PDF.": "Could not download PDF.",
  "Kunne ikke oppdatere status.": "Could not update status.",
  Kvalitetskontroll: "Quality control",
  "Ikke relevant": "Not applicable",
  Januar: "January",
  Februar: "February",
  Mars: "March",
  Juni: "June",
  Juli: "July",
  Oktober: "October",
  Desember: "December",
  Regnskap: "Accounting",
  "Importer produkter": "Import products",
  "Standard partstype": "Default party type",
  "Gjenstår": "Remaining",
  "Guide til selvhosting": "Self-hosting guide",
  Likviditet: "Cash flow",
  Automatisk: "Automatic",
  "Motpart (valgfritt)": "Counterparty (optional)",
  "Før bilaget": "Post voucher",
  "Vi fikk ikke ført bilaget.": "Could not post the voucher.",
  "Vi fikk ikke hentet selskapet.": "Could not load the company.",
  "leverandør": "supplier",
  "Beløp (kr)": "Amount (NOK)",
  "Importerer …": "Importing …",
  April: "April",
  August: "August",
  September: "September",
  November: "November",
  Deaktivert: "Disabled",
  "Bokføringsdato": "Posting date",
  Bilagstekst: "Voucher description",
  "Bekreft reversering": "Confirm reversal",
  "Begrunnelsen må være minst 10 tegn.": "The reason must be at least 10 characters.",
  "Begrunnelse for reversering": "Reason for reversal",
  "11 - Inngående mva 15 % (næringsmidler)": "11 - Input VAT 15% (foodstuffs)",
  "Bekreft utbetaling": "Confirm payout",
  Betalingskonto: "Payment account",
  Utbetalt: "Paid out",
  "Slett utkast": "Delete draft",
  Rad: "Row",
  "Ikke utfylt": "Not filled in",
  "MVA-kode": "VAT code",
  Refusjon: "Refund",
  Kontant: "Cash",
  "1900 Kontanter": "1900 Cash",
  "Ble ikke lagret.": "Could not be saved.",
  Brukt: "Used",
  "Ingen kontoer": "No accounts",
  Konkurs: "Bankrupt",
  Slettet: "Deleted",
  "Under avvikling": "Under liquidation",
  Reversering: "Reversal",
  "Laster opp …": "Uploading …",
  "Måneder": "Months",
  "Utkast opprettet": "Draft created",
  Klar: "Ready",
  "Beregnes automatisk": "Calculated automatically",
  "Før lønnsutbetaling": "Record salary payout",
  "Åpne Innboks →": "Open Inbox →",
  Signert: "Signed",
  Besvart: "Answered",
  "Ikke registrert": "Not registered",
  Aktivitet: "Activity",
  "Ikke koblet": "Not linked",
};

export const EN_COMMON: TranslationBundle = {
  exact: { ...LEDGER_CATALOG_EXACT, ...EXACT },
  patterns: [...PATTERNS, ...LEDGER_CATALOG_PATTERNS],
};
