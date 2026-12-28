/**
 * English translation bundle for `/ordbok/*` (accounting glossary).
 */

import type { PatternRule, TranslationBundle } from '../../types';
import { PUBLIC_SHARED_EXACT } from "./public_shared";
import { GLOSSARY_SHARED_EXACT, GLOSSARY_TERM_TITLES_EN } from './glossary_shared';
import ordbokUtdypning from './public_ordbok_utdypning';

const EXACT: Record<string, string> = {
  ...PUBLIC_SHARED_EXACT,
  ...GLOSSARY_SHARED_EXACT,
  ...ordbokUtdypning.exact,
  // ===========================================================================
  // /ordbok/*: Accounting glossary UI chrome
  // ===========================================================================
  'Regnskapsordbok: 41 norske regnskapsbegreper | Myntos':
    'Accounting glossary: 41 Norwegian accounting terms | Myntos',
  'Norsk regnskapsordbok': 'Norwegian accounting glossary',
  'Korte forklaringer og konkrete bokføringseksempler på de viktigste begrepene i norsk regnskap, mva, lønn og årsoppgjør. Trenger du også hjelp med å finne riktig konto i NS 4102, finner du søket under':
    'Clear explanations and practical bookkeeping examples for the key concepts in Norwegian accounting, VAT, payroll, and year-end. If you also need help finding the right NS 4102 account, use the lookup in',
  Kontohjelp: 'Account Help',
  'Hopp til tema': 'Jump to topic',
  'Grunnbegreper og bokføring': 'Core concepts and bookkeeping',
  'Debet, kredit, bilag, balanse, resultatregnskap, kontoplan og avskrivning.':
    'Debit, credit, vouchers, balance sheet, income statement, chart of accounts, and depreciation.',
  'Mva-grense, inngående og utgående mva, omvendt avgiftsplikt og mva-melding.':
    'VAT threshold, input and output VAT, reverse-charge VAT, and VAT returns.',
  'Faktura, reskontro og bank': 'Invoicing, sub-ledgers, and banking',
  'EHF, kreditnota, kundefordringer, leverandørgjeld og bankavstemming.':
    'EHF, credit notes, accounts receivable, accounts payable, and bank reconciliation.',
  'Årsoppgjør, skatt og SAF-T': 'Year-end, tax, and SAF-T',
  'Årsavslutning, skattemelding, næringsspesifikasjon, årsregnskap, RF-1086 og SAF-T.':
    'Year-end closing, tax returns, business specification, annual accounts, RF-1086, and SAF-T.',
  'Lønn og arbeidsgiver': 'Payroll and employer obligations',
  'A-melding, arbeidsgiveravgift, forskuddstrekk, feriepenger og OTP.':
    'A-melding, employer NIC, withholding tax, holiday pay, and mandatory pension (OTP).',
  'Les forklaring og eksempel →': 'Read explanation and example →',
  'Før regnskapet gratis i Myntos': 'Keep your books free in Myntos',
  'Hele regnskapsprogrammet for AS og ENK er 0 kr for alltid, med Kontohjelp og innebygd KI i Norge og EU.':
    'The full accounting program for AS and ENK is NOK 0 forever, with Account Help and built-in AI in Norway and the EU.',
  'Praktisk eksempel': 'Practical example',
  'Slik fungerer det i Myntos': 'How it works in Myntos',
  'Myntos er et gratis norsk regnskapsprogram (0 kr for alltid) for AS og ENK, bygget rundt norske bokføringsregler, NS 4102 og direkte innlevering til Altinn og Skatteetaten.':
    'Myntos is a free Norwegian accounting program (NOK 0 forever) for AS and ENK, built around Norwegian bookkeeping law, NS 4102, and direct filing to Altinn and Skatteetaten.',
  'Se funksjonen i Myntos': 'See the feature in Myntos',
  'Søk i Kontohjelp': 'Search Account Help',
  'Relaterte regnskapsbegreper': 'Related accounting terms',
  'Alle begreper i ordboken →': 'All glossary terms →',
  'Prøv Myntos gratis': 'Try Myntos for free',
  '0 kr for alltid for både AS og ENK, uten kort og uten bindingstid.':
    'NOK 0 forever for both AS and ENK, no card and no lock-in.',

};

const PATTERNS: readonly PatternRule[] = [
  ...(ordbokUtdypning.patterns ?? []),
  {
    pattern: /^(.+): enkelt forklart med eksempel \| Myntos$/,
    replace: (_m, term: string) =>
      `${GLOSSARY_TERM_TITLES_EN[term] ?? term}: explained with example | Myntos`,
  },
  {
    pattern: /^(.+): forklaring og eksempel \| Myntos$/,
    replace: (_m, term: string) =>
      `${GLOSSARY_TERM_TITLES_EN[term] ?? term}: guide & example | Myntos`,
  },
  {
    pattern: /^(.+) – (?:regnskaps)?ordbok \| Myntos$/,
    replace: (_m, term: string) => `${GLOSSARY_TERM_TITLES_EN[term] ?? term} – glossary | Myntos`,
  },
  {
    pattern: /^(.+) \| Myntos$/,
    replace: (_m, term: string) => `${GLOSSARY_TERM_TITLES_EN[term] ?? term} | Myntos`,
  },
];

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
