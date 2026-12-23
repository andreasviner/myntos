/**
 * English translation bundle for status, security, and post-quantum pages:
 * `/status/`, `/sikkerhet/`, and `/kvantesikkerhet/`.
 */

import type { PatternRule, TranslationBundle } from '../../types';
import { PUBLIC_SHARED_EXACT } from "./public_shared";
import kvantesikkerhet from './public_kvantesikkerhet';
import statusSecurity from './public_status_security';

const EXACT: Record<string, string> = {
  ...PUBLIC_SHARED_EXACT,
  ...statusSecurity.exact,
  ...kvantesikkerhet.exact,
  // --- /sikkerhet/ and /status/ dynamic strings ---
  'Kunne ikke nå api.myntos.no akkurat nå for å lese live-flagg.':
    'Could not reach api.myntos.no right now to read live flags.',
  'Ikke aktivert': 'Not enabled',
  'Automatiske målinger lagres hvert 5. minutt': 'Automatic checks are recorded every 5 minutes',
  'Myntos API svarer ikke akkurat nå': 'The Myntos API is not responding right now',
  'Oppdater nå': 'Refresh now',
  'Kjerne-API for bokføring, faktura, lønn og regnskap (Norge)':
    'Core API for bookkeeping, invoicing, payroll, and accounting (Norway)',
  'PostgreSQL i Frankfurt (EØS) med løpende sikkerhetskopi':
    'PostgreSQL in Frankfurt (EEA) with continuous backups',
  'Kryptert arkiv for bilag, vedlegg og arbeidskopier (EØS)':
    'Encrypted archive for receipts, attachments, and working copies (EEA)',
  'Innlogging og økter': 'Sign-in and sessions',
  'E-post, Google, Microsoft, BankID og totrinnsbekreftelse (TOTP)':
    'Email, Google, Microsoft, BankID, and two-factor authentication (TOTP)',
  'Sending og mottak av elektroniske fakturaer gjennom EØS-aksesspunkt':
    'Sending and receiving electronic invoices through an EEA access point',
  'ID-porten, Maskinporten, MVA-melding, a-melding, skattemelding og årsregnskap':
    'ID-porten, Maskinporten, VAT return, A-melding, tax return, and annual accounts',
  'Innebygd KI (EØS)': 'Built-in AI (EEA)',
  'Bilagslesing, fakturautkast og regnskapshjelp i Norge og EØS':
    'Receipt reading, invoice drafting, and accounting assistance in Norway and the EEA',
  'Nettside og portaler': 'Website and portals',
  'Ingen måling ennå': 'No checks yet',
  'Alle systemer fungerer normalt': 'All systems operational',
  'Redusert ytelse på deler av tjenesten': 'Degraded performance on parts of the service',
  'Pågående driftsavbrudd': 'Ongoing service outage',
  'Planlagt vedlikehold pågår': 'Scheduled maintenance in progress',
  'Måling pågår': 'Check in progress',

};

const PATTERNS: readonly PatternRule[] = [
  ...(statusSecurity.patterns ?? []),
  // --- /status/ dynamic patterns ---
  {
    pattern: /^Løst (.+)$/,
    replace: 'Resolved $1',
  },
  {
    pattern: /^(\d+) av (\d+) dager med målinger$/,
    replace: '$1 of $2 days with checks',
  },
  {
    pattern: /^(\d+)\/(\d+) målinger ok$/,
    replace: '$1/$2 checks ok',
  },
  {
    pattern: /^Sjekket (.+?)\. Prøv igjen om et øyeblikk\.$/,
    replace: 'Checked $1. Please try again in a moment.',
  },
  {
    pattern: /^Siste eksterne måling: (.+) \(uavhengig Cloudflare-overvåking\)$/,
    replace: 'Last edge check: $1 (independent Cloudflare monitor)',
  },
  {
    pattern: /^Motpostert av bilag (.+)\. Går i null\.$/,
    replace: 'Reversed by voucher $1. Nets to zero.',
  },
  {
    pattern: /^Rettet\. (\d+) eldre bilag\.$/,
    replace: (_m, n) => `Corrected. ${n} older ${n === '1' ? 'voucher' : 'vouchers'}.`,
  },
  {
    pattern: /^(.+?) Det skjer på serveren; du kan gjøre noe annet imens\.$/,
    replace: (_m, step) =>
      `${step === 'Arbeidet pågår.' ? 'Work in progress.' : step} This runs on the server; you can do something else meanwhile.`,
  },

];

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
