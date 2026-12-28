/**
 * English translations for company setup, company settings, company deletion,
 * accountant client overview, accounting bureau controls (AML/KYC/GRFS/2FA),
 * developer settings (custom AI backend, OAuth 2.1, MCP, sandboxes),
 * outbound webhooks, public API portal, operator console, and agent approvals:
 * `/nytt-selskap/`, `/organisasjon/`, `/slett-selskap/`, `/klienter/`,
 * `/byraa/`, `/utvikler/`, `/webhooks/`, `/api/`, `/drift/`, `/godkjenning/`.
 */

import type { PatternRule, TranslationBundle } from '../../types';
import { NB_MONTHS, nbDateToEn, translateScaPrefix } from '../helpers';

const ALTINN_RESOURCE_LABELS_EN: Readonly<Record<string, string>> = {
  'Aksjonærregisteroppgaven (RF-1086)': 'Shareholder register return (RF-1086)',
  'Årsregnskap til Regnskapsregisteret (RR-0002)':
    'Annual accounts to the Register of Company Accounts (RR-0002)',
  'Skattemelding og næringsspesifikasjon': 'Tax return and business income statement',
  'Frister hos Skatteetaten': 'Deadlines at Skatteetaten',
  'Krav og betalinger hos Skatteetaten': 'Claims and payments at Skatteetaten',
  'A-melding avstemmingsinformasjon (A07)': 'A-melding reconciliation report (A07)',
  'Skattekort til arbeidsgiver': 'Tax deduction cards for employers',
  'Betalinger til selvstendig næringsdrivende (RF-1321)':
    'Payments to self-employed contractors (RF-1321)',
  'Deklarasjonsoversikt fra Tolletaten (TVINN)':
    'Customs declaration summary from Norwegian Customs (TVINN)',
  'Inntektsmelding for sykepenger (NAV)': 'Income report for sickness benefit (NAV)',
  'Sykmelding til arbeidsgiver (NAV)': 'Medical certificate to employer (NAV)',
  'Inntektsmelding for foreldrepenger og svangerskapspenger (NAV)':
    'Income report for parental and pregnancy benefit (NAV)',
  'Inntektsmelding for pleie-, opplærings- og omsorgspenger (NAV)':
    'Income report for care, attendance and training allowance (NAV)',
};

function translateAltinnResourceList(raw: string): string {
  return raw
    .split(', ')
    .map((item) => ALTINN_RESOURCE_LABELS_EN[item.trim()] ?? item)
    .join(', ');
}

const REGISTER_FIELDS_EN: Readonly<Record<string, string>> = {
  adresse: 'address',
  postnummer: 'postal code',
  sted: 'city',
  organisasjonsform: 'organisation form',
  'mva-registrering': 'VAT registration',
  'mva-registrert fra': 'VAT registered from',
  Foretaksregisteret: 'Register of Business Enterprises (Foretaksregisteret)',
  næringskode: 'industry code',
  næring: 'industry',
  nettsted: 'website',
  telefon: 'phone',
  'e-post': 'email',
  hovedenhet: 'parent unit',
};

const EDITABLE_FIELD_EN: Readonly<Record<string, string>> = {
  navn: 'name',
  organisasjonsnummer: 'organisation number',
  adresse: 'address',
  merverdiavgift: 'VAT registration',
  'registrert fra': 'VAT registration date',
  foretaksregisteret: 'Foretaksregisteret status',
  'første regnskapsår i myntos': 'first financial year in Myntos',
};

const AML_RISK_EN: Readonly<Record<string, string>> = {
  'Lav risiko': 'Low risk',
  'Middels risiko': 'Medium risk',
  'Høy risiko': 'High risk',
};

const ENGAGEMENT_STATUS_EN: Readonly<Record<string, string>> = {
  Utkast: 'Draft',
  'Sendt til signering': 'Sent for signing',
  Signert: 'Signed',
  Avsluttet: 'Ended',
};

const ENGAGEMENT_SCOPE_EN: Readonly<Record<string, string>> = {
  Bokføring: 'Bookkeeping',
  Mva: 'VAT',
  Lønn: 'Payroll',
  Årsoppgjør: 'Year-end',
  Rådgivning: 'Advisory',
};

const CHECKLIST_KIND_EN: Readonly<Record<string, string>> = {
  'Mva-termin': 'VAT period',
  'Lønn og a-melding': 'Payroll & A-melding',
  Månedsavslutning: 'Month-end close',
  Årsoppgjør: 'Year-end',
  Egendefinert: 'Custom',
};

const WEBHOOK_STATUS_EN: Readonly<Record<string, string>> = {
  Levert: 'Delivered',
  Feilet: 'Failed',
  'I kø': 'Queued',
  'Ingen leveringer': 'No deliveries',
};

const APPROVAL_PAGE_EN: Readonly<Record<string, string>> = {
  'Mva-justeringer': 'VAT adjustments',
  Skattemelding: 'Tax return',
  Aksjonærregisteroppgave: 'Shareholder register (RF-1086)',
  Årsregnskap: 'Annual accounts (RR-0002)',
  'Inngående balanse': 'Opening balance',
  'Manuelt bilag': 'Manual journal entry',
  Periodisering: 'Accruals',
  'Lån og utbytte': 'Loans & dividends',
  'Anlegg og avskrivning': 'Fixed assets & depreciation',
  'Tidligere regnskapsprogram': 'Previous accounting program',
  Årsavslutning: 'Year-end closing',
  'Buskap og lager': 'Livestock & inventory',
  'Private uttak': 'Private withdrawals',
  Kontoplanen: 'Chart of accounts',
  Avdelinger: 'Departments & projects',
  Bokfør: 'Post',
  Betaling: 'Payments',
  Faktura: 'Invoices',
  'Kunder og leverandører': 'Customers & suppliers',
  'Bankkobling (PSD2)': 'Bank connection (PSD2)',
  Betalinger: 'Payments',
  Likviditetsprognose: 'Cash flow forecast',
  Bankavstemming: 'Bank reconciliation',
  MVA: 'VAT',
  Selskapet: 'Company settings',
};

const FEEDBACK_KIND_EN: Readonly<Record<string, string>> = {
  Feil: 'Bug',
  Forbedring: 'Improvement',
  Ønske: 'Request',
};

const JSON_FIELD_EN: Readonly<Record<string, string>> = {
  'Ekstra JSON-parametere': 'Extra JSON parameters',
  'Ekstra HTTP-headere': 'Extra HTTP headers',
  'Hurtigoppsett-JSON': 'Quick-setup JSON',
};

const ALTINN_PARTY_ACCESS_EN: Readonly<Record<string, string>> = {
  'Daglig leder': 'Managing director',
  'Styrets leder': 'Chair of the board',
  Innehaver: 'Sole proprietor',
  Nestleder: 'Deputy chair',
  Styremedlem: 'Board member',
  Varamedlem: 'Deputy board member',
  Regnskapsfører: 'Accountant',
  Revisor: 'Auditor',
  Deltaker: 'Partner',
  Komplementær: 'General partner',
  Forretningsfører: 'Business manager',
  Kontaktperson: 'Contact person',
  'Norsk representant': 'Norwegian representative',
  'Bestyrende reder': 'Managing owner',
  Bostyrer: 'Estate trustee',
  Signatur: 'Signatory',
  Prokura: 'Procuration',
  'Regnskapsfører med signeringsrettighet': 'Accountant with signing rights',
  'Regnskapsfører uten signeringsrettighet': 'Accountant without signing rights',
  'Regnskapsfører lønn': 'Payroll accountant',
  'Ansvarlig revisor': 'Engagement auditor',
  Revisormedarbeider: 'Audit associate',
  Hovedadministrator: 'Main administrator',
  Merverdiavgift: 'VAT',
  'Skatt næring': 'Business tax',
  'Regnskap og økonomi': 'Accounting and finance',
  Lønn: 'Payroll',
  'A-ordning': 'Payroll reporting (a-ordning)',
  'Aksjer og eierforhold': 'Shares and ownership',
  'Krav og utlegg': 'Tax claims and payments',
  Skattegrunnlag: 'Tax basis',
  Særavgifter: 'Excise duties',
  Tilgangsstyrer: 'Access manager',
  Klientadministrator: 'Client administrator',
  Regnskapsmedarbeider: 'Accounting clerk',
  'Lønn og personalmedarbeider': 'Payroll and HR clerk',
  'Begrenset signeringsrettighet': 'Limited signing rights',
  'Utfyller/innsender': 'Form filler/submitter',
  'Altinn-administrator': 'Altinn administrator',
  'API-administrator': 'API administrator',
  Attestering: 'Attestation',
};

const ALTINN_RAW_CODE = /^[a-z0-9][a-z0-9_-]*$/i;

const KI_SURFACE_EN: Readonly<Record<string, string>> = {
  Forside: 'Front page',
  'KI-chat': 'AI chat',
  Hjelp: 'Help',
  Faktura: 'Invoice',
  Bilag: 'Voucher',
  Timelister: 'Timesheets',
  Ansatt: 'Employee',
};

const INCIDENT_IMPACT_EN: Readonly<Record<string, string>> = {
  none: 'None',
  minor: 'Minor',
  major: 'Major',
  maintenance: 'Maintenance',
  'Mindre påvirkning': 'Minor impact',
  'Større avbrudd': 'Major outage',
  Vedlikehold: 'Maintenance',
};

const INCIDENT_COMPONENT_EN: Readonly<Record<string, string>> = {
  generell: 'general',
  database: 'Database',
  storage: 'Document storage',
  dokumentlager: 'Document storage',
  ehf: 'EHF / Peppol',
  altinn: 'Altinn / Skatteetaten',
  api: 'API',
  ki: 'AI',
  auth: 'Sign-in',
  innlogging: 'Sign-in',
};

function translateWebhookError(raw: string): string {
  if (raw === 'Blokkert av sikkerhetssjekk (privat/lokal adresse)') {
    return 'Blocked by security check (private/local address)';
  }
  if (raw === 'Videresending avvist') return 'Redirect rejected';
  const redir = /^Videresending avvist \(HTTP (\d+)\)$/.exec(raw);
  if (redir !== null) return `Redirect rejected (HTTP ${redir[1]})`;
  if (raw === 'Tidsavbrudd mot mottaker') return 'Timed out waiting for receiver';
  if (raw === 'Kunne ikke koble til mottaker') return 'Could not connect to receiver';
  const http = /^Mottaker svarte HTTP (\d+)$/.exec(raw);
  if (http !== null) return `Recipient responded with HTTP ${http[1]}`;
  return raw;
}

const PSD2_KIND_EN: Readonly<Record<string, string>> = {
  'Utland / valuta': 'International / FX',
  Lønnsutbetaling: 'Payroll payment',
  Innenlandsbetaling: 'Domestic payment',
};

const PSD2_STATUS_EN: Readonly<Record<string, string>> = {
  'Klar for godkjenning': 'Ready for approval',
  'Venter på 2. godkjenner': 'Awaiting 2nd approver',
  'Godkjent (BankID)': 'Approved (BankID)',
  'Planlagt i bank': 'Scheduled in bank',
  'Under behandling i bank': 'Processing in bank',
  Betalt: 'Paid',
  Avvist: 'Rejected',
  Kansellert: 'Cancelled',
  'Krever handling': 'Action required',
  'Feilet ved opprettelse': 'Failed on creation',
};

const PATTERNS: readonly PatternRule[] = [
  // --- /organisasjon/#oppsett ---
  {
    pattern: /^(\d+) av (\d+) fullført$/,
    replace: '$1 of $2 completed',
  },
  {
    pattern:
      /^Koble selskapets bankkontoer direkte for automatisk kontoutskrift, sanntidssaldo og direkte betalinger med BankID\. Inkludert i abonnementet ditt \((.+)\)\.$/,
    replace:
      'Connect the company bank accounts directly for automatic statements, real-time balances, and direct BankID payments. Included in your subscription ($1).',
  },
  // --- /nytt-selskap/ ---
  {
    pattern: /^Setter opp regnskapet for (.+) …$/,
    replace: 'Setting up the books for $1 …',
  },
  {
    pattern: /^Regnskapet for (.+) er satt opp$/,
    replace: 'The books for $1 are set up',
  },
  {
    pattern: /^Eierskapet ble ikke bekreftet: (.+)$/,
    replace: (_m, detail) =>
      detail === 'vi fikk ikke kontakt med Altinn.'
        ? 'Ownership was not verified: we could not reach Altinn.'
        : `Ownership was not verified: ${detail}`,
  },
  {
    pattern: /^Invitasjonslenke for (.+)$/,
    replace: 'Invitation link for $1',
  },
  {
    pattern: /^(.+) Du kan skrive navnet selv\.$/,
    replace: '$1 You can enter the name yourself.',
  },
  {
    pattern: /^ · (.+) · underenhet av ([\d\s]+)$/,
    replace: ' · $1 · sub-unit of $2',
  },
  {
    pattern: /^ · underenhet av ([\d\s]+)$/,
    replace: ' · sub-unit of $1',
  },
  {
    pattern: /^Satt opp som «(.+)»$/,
    replace: 'Set up as "$1"',
  },
  {
    pattern: /^underenhet av ([\d\s]+)$/,
    replace: 'sub-unit of $1',
  },
  {
    pattern: /^(.+?)(?: \+ (\d+) til)?$/,
    replace: (full, head: string, extra?: string) => {
      const parts = head.split(', ');
      let translatedKnown = false;
      const mapped: string[] = [];
      for (const part of parts) {
        if (Object.hasOwn(ALTINN_PARTY_ACCESS_EN, part)) {
          translatedKnown = true;
          mapped.push(ALTINN_PARTY_ACCESS_EN[part]);
        } else if (ALTINN_RAW_CODE.test(part)) {
          mapped.push(part);
        } else {
          return full;
        }
      }
      if (!translatedKnown && !extra) return full;
      const joined = mapped.join(', ');
      return extra ? `${joined} + ${extra} more` : joined;
    },
  },
  {
    pattern:
      /^(?:(.+?) · )?(ikke mva-registrert|slettet fra Enhetsregisteret [^·]+|registrert konkurs|under avvikling|under tvangsavvikling)(?: · (ikke mva-registrert|slettet fra Enhetsregisteret [^·]+|registrert konkurs|under avvikling|under tvangsavvikling))*$/,
    replace: (full) =>
      full
        .replace(/ikke mva-registrert/g, 'not VAT-registered')
        .replace(/slettet fra Enhetsregisteret ([^·]+)/g, 'deleted from Enhetsregisteret on $1')
        .replace(/registrert konkurs/g, 'registered bankrupt')
        .replace(/under avvikling/g, 'under liquidation')
        .replace(/under tvangsavvikling/g, 'under compulsory liquidation'),
  },

  // --- /organisasjon/ ---
  {
    pattern: /^Fjerne (.+) sin tilgang til dette regnskapet\?$/,
    replace: "Remove $1's access to these books?",
  },
  {
    pattern: /^Fjerne (.+)\? Fakturaer som alt er utstedt beholder nummeret sitt\.$/,
    replace: 'Remove $1? Invoices already issued will keep their account number.',
  },
  {
    pattern:
      /^Endre (navn|organisasjonsnummer|adresse|merverdiavgift|registrert fra|foretaksregisteret|første regnskapsår i myntos)$/,
    replace: (_m, field) => `Edit ${EDITABLE_FIELD_EN[field] ?? field}`,
  },
  {
    pattern: /^(.+) er nå hovedkonto\.$/,
    replace: '$1 is now the primary account.',
  },
  {
    pattern: /^Eierskapet for (.+) er bekreftet i Altinn\.$/,
    replace: 'Ownership of $1 has been verified in Altinn.',
  },
  {
    pattern: /^Eierskapet for (.+) er bekreftet\.$/,
    replace: 'Ownership of $1 has been verified.',
  },
  {
    pattern: /^Eierskapet er bekreftet i Altinn (.+)\.$/,
    replace: 'Ownership verified in Altinn on $1.',
  },
  {
    pattern: /^Hentet (.+)$/,
    replace: 'Fetched $1',
  },
  {
    pattern: /^som (.+)$/,
    replace: 'as $1',
  },
  {
    pattern: /^Oppdatert fra registeret: (.+)\.$/,
    replace: (_m, list) =>
      `Updated from the register: ${list
        .split(', ')
        .map((item) => REGISTER_FIELDS_EN[item] ?? item)
        .join(', ')}.`,
  },
  {
    pattern: /^Sist bekreftet (.+)\.$/,
    replace: 'Last verified $1.',
  },
  {
    pattern: /^Invitasjon til (.+), fra styret i Enhetsregisteret\.$/,
    replace: 'Invitation for $1, from the board listed in Enhetsregisteret.',
  },
  {
    pattern: /^Invitasjonen er sendt til (.+)\.$/,
    replace: 'Invitation sent to $1.',
  },
  {
    pattern: /^Invitasjonen for (.+) er opprettet, men e-posten gikk ikke ut\.$/,
    replace: 'The invitation for $1 was created, but the email could not be sent.',
  },
  {
    pattern: /^Invitasjonen er sendt på nytt til (.+)\.$/,
    replace: 'Invitation resent to $1.',
  },
  {
    pattern: /^Vi fikk ikke sendt e-posten til (.+) på nytt\.$/,
    replace: 'Could not resend the email to $1.',
  },
  {
    pattern: /^Nøkkelen «(.+)» er stoppet\.$/,
    replace: 'The key "$1" has been stopped.',
  },
  {
    pattern: /^(\d+) forespørsler venter på godkjenning$/,
    replace: '$1 requests waiting for approval',
  },
  {
    pattern: /^Jeg har lest dette og vil slå på nøkler for (.+)\.$/,
    replace: 'I have read this and want to enable keys for $1.',
  },
  {
    pattern: /^Nøkler er slått av for (.+)\.$/,
    replace: 'Keys are turned off for $1.',
  },
  {
    pattern:
      /^Integrasjonsnøkkelen «(.+)» er stoppet\. Serveren som brukte den, får ikke sendt flere fakturaer med den\.$/,
    replace:
      'The integration key "$1" has been stopped. The server using it can no longer send invoices with it.',
  },
  {
    pattern: /^Tilkoblingen til Altinn er godkjent\. Myntos kan sende på vegne av selskapet for: (.+)\.$/,
    replace: (_m, list) =>
      `The Altinn connection is approved. Myntos can submit on behalf of the company for: ${translateAltinnResourceList(list)}.`,
  },
  {
    pattern:
      /^Forrige forespørsel om systembruker har status «(.+)» i Altinn\. Opprett en ny forespørsel hvis du vil koble selskapet til Altinn\.$/,
    replace:
      'The previous system user request has status "$1" in Altinn. Create a new request if you want to connect the company to Altinn.',
  },
  {
    pattern:
      /^Standard sikkerhetssperre mot misbruk for EHF er nådd \((.+) av (.+) sendte og mottatte EHF denne måneden\)\. EHF over Peppol er 100 % gratis i Myntos: send en e-post til kontakt@myntos\.no, så fjerner vi sperren kostnadsfritt\. Innkommende fakturaer mottas som vanlig\.$/,
    replace:
      'The default anti-abuse safeguard for EHF has been reached ($1 of $2 sent and received EHFs this month). EHF over Peppol is 100% free in Myntos: email kontakt@myntos.no and we will remove the safeguard free of charge. Incoming invoices are still received as normal.',
  },
  {
    pattern: /^Bruk KI i Myntos for (.+)$/,
    replace: 'Use AI in Myntos for $1',
  },
  {
    pattern: /^(\d+) av (\d+) aktive$/,
    replace: '$1 of $2 active',
  },
  {
    pattern: /^(.+) er koblet til\. Trykk «Test tilkobling» for å bekrefte påloggingen\.$/,
    replace: '$1 is connected. Press "Test connection" to verify sign-in.',
  },
  {
    pattern: /^(.+) er koblet fra\.$/,
    replace: '$1 has been disconnected.',
  },
  {
    pattern:
      /^KI er på for (.+)\. Fjerner du avkrysningen, gjelder det hele programmet for dette selskapet: ingen dokumenter eller bilagsopplysninger sendes til Løynd, KI-chat, lesing av bilag og «Dyp analyse» stopper \(og det som er lest tidligere brukes ikke\), og skjemaene fylles ut av programmets egen lesing av PDF-en\. Innstillingen gjelder bare dette selskapet\. Bytt selskap i toppen av siden for å endre et annet\.$/,
    replace:
      'AI is on for $1. Unchecking this applies to the entire program for this company: no documents or voucher data are sent to Løynd, AI chat, receipt reading, and "Deep analysis" stop (and previously extracted data is not used), and forms are filled using Myntos’s own PDF parsing. This setting applies only to this company. Switch companies at the top of the page to change another.',
  },
  {
    pattern:
      /^KI er av for (.+)\. KI-chat, lesing av bilag og «Dyp analyse» er stoppet, og det som eventuelt ble lest tidligere brukes ikke\. Innstillingen gjelder bare dette selskapet\. Bytt selskap i toppen av siden for å endre et annet\.$/,
    replace:
      'AI is off for $1. AI chat, receipt reading, and "Deep analysis" are stopped, and anything previously extracted is not used. This setting applies only to this company. Switch companies at the top of the page to change another.',
  },
  {
    pattern: /^(Lagret\. )?(.+) deler ingenting med Myntos\.$/,
    replace: (_m, saved, company) => `${saved ? 'Saved. ' : ''}${company} shares nothing with Myntos.`,
  },
  {
    pattern: /^(Lagret\. )?(.+) deler alt med Myntos, også bilagene, slik de er\.$/,
    replace: (_m, saved, company) =>
      `${saved ? 'Saved. ' : ''}${company} shares everything with Myntos, including vouchers as they are.`,
  },
  {
    pattern: /^(Lagret\. )?(.+) deler (bruksstatistikk|anonymiserte rettelser) med Myntos\.$/,
    replace: (_m, saved, company, kind) => {
      const enKind = kind === 'bruksstatistikk' ? 'usage statistics' : 'anonymised corrections';
      return `${saved ? 'Saved. ' : ''}${company} shares ${enKind} with Myntos.`;
    },
  },
  {
    pattern: /^(.+) · (\d+) aksjer$/,
    replace: '$1 · $2 shares',
  },
  // PSD2 live balance summary under /organisasjon/#selskap bank accounts
  {
    pattern: /^Bokført (.+?) · Disponibelt (.+)$/,
    replace: 'Booked $1 · Available $2',
  },
  {
    pattern: /^Bokført (.+)$/,
    replace: 'Booked $1',
  },
  {
    pattern: /^Disponibelt (.+)$/,
    replace: 'Available $1',
  },

  // --- /slett-selskap/ ---
  {
    pattern: /^Regnskapsåret (\d{4})$/,
    replace: 'Financial year $1',
  },
  {
    pattern: /^Last ned SAF-T for (\d{4})$/,
    replace: 'Download SAF-T for $1',
  },
  {
    pattern:
      /^(\d+) andre mister tilgangen med en gang\. Eiere kan bare åpne selskapet igjen\.$/,
    replace: '$1 other people lose access immediately. Owners can only reopen the company.',
  },
  {
    pattern: /^(\d+) nøkler for KI-agenter og programmer slutter å virke for godt\.$/,
    replace: '$1 keys for AI agents and programs will stop working permanently.',
  },
  {
    pattern: /^Org\.nr\. (.+)$/,
    replace: 'Org. no. $1',
  },

  // --- /klienter/ ---
  {
    pattern: /^(\d+) selskaper$/,
    replace: '$1 companies',
  },
  {
    pattern: /^Viser (\d+) av (\d+) selskaper$/,
    replace: 'Showing $1 of $2 companies',
  },
  {
    pattern: /^(\d+) over fristen$/,
    replace: '$1 overdue',
  },
  {
    pattern: /^(\d+) ubokførte$/,
    replace: '$1 unposted',
  },
  {
    pattern: /^Lås: t\.o\.m\. ([a-zæøå]+) (\d{4})$/i,
    replace: (_m, mon, year) => `Lock: through ${NB_MONTHS[mon.toLowerCase()] ?? mon} ${year}`,
  },
  {
    pattern: /^Lås: (\d{4}-\d{2})$/,
    replace: 'Lock: $1',
  },
  {
    pattern:
      /^(\d+ kundefordring(?:er)?(?: \(\d+ forfalt\))?)?(?: · )?(\d+ leverandør(?:er)?(?: \(\d+ forfalt\))?)?$/,
    replace: (full) => {
      if (!full || (!full.includes('kundefordring') && !full.includes('leverandør'))) return full;
      return full
        .replace(/\bkundefordringer\b/g, 'receivables')
        .replace(/\bkundefordring\b/g, 'receivable')
        .replace(/\bleverandører\b/g, 'payables')
        .replace(/\bleverandør\b/g, 'payable')
        .replace(/\((\d+) forfalt\)/g, '($1 overdue)');
    },
  },
  {
    pattern: /^Tilgangspakker: (.+?)(?: · Roller: (.+))?$/,
    replace: (_m, pkgs, roles) =>
      roles ? `Access packages: ${pkgs} · Roles: ${roles}` : `Access packages: ${pkgs}`,
  },
  {
    pattern: /^Roller: (.+)$/,
    replace: 'Roles: $1',
  },
  {
    pattern: /^(\d+) bankkontoer \(PSD2\)$/,
    replace: '$1 bank accounts (PSD2)',
  },
  {
    pattern: /^(\d+) bankkontoer \(direkte tilkobling\)$/,
    replace: '$1 bank accounts (direct connection)',
  },
  {
    pattern: /^(\d+) betalinger venter på BankID$/,
    replace: '$1 payments awaiting BankID',
  },
  {
    pattern: /^Utløper (.+)$/,
    replace: (_m, date) => `Expires ${nbDateToEn(date)}`,
  },

  // --- /byraa/ ---
  {
    pattern: /^Sist vurdert (.+) · Neste kontroll innen (.+)$/,
    replace: 'Last reviewed $1 · Next review due $2',
  },
  {
    pattern: /^(Lav risiko|Middels risiko|Høy risiko) · Kontrollert (.+)$/,
    replace: (_m, risk, date) => `${AML_RISK_EN[risk] ?? risk} · Reviewed ${date}`,
  },
  {
    pattern:
      /^(Legitimasjon OK|Mangler legitimasjon) · (Reelle rettighetshavere OK|Mangler eierkontroll) · (PEP-treff|PEP OK|Ikke PEP-sjekket) · (Sanksjoner OK|Ikke sanksjonssjekket) · Neste frist: (.+)$/,
    replace: (_m, id, owners, pep, sanc, due) => {
      const idEn = id === 'Legitimasjon OK' ? 'ID verified' : 'Missing ID verification';
      const ownEn =
        owners === 'Reelle rettighetshavere OK'
          ? 'Beneficial owners verified'
          : 'Missing beneficial owner check';
      const pepEn =
        pep === 'PEP-treff' ? 'PEP match' : pep === 'PEP OK' ? 'PEP clear' : 'Not PEP-screened';
      const sancEn = sanc === 'Sanksjoner OK' ? 'Sanctions clear' : 'Not sanctions-screened';
      return `${idEn} · ${ownEn} · ${pepEn} · ${sancEn} · Next due: ${due}`;
    },
  },
  {
    pattern: /^(.+) \(([\d\s]+)\) – (Utkast|Sendt til signering|Signert|Avsluttet)$/,
    replace: (_m, firm, orgnr, status) =>
      `${firm} (${orgnr}) – ${ENGAGEMENT_STATUS_EN[status] ?? status}`,
  },
  {
    pattern: /^Ansvarlig: (.+) · Fra (.+) · Omfang: (.+?)(?: · (.+) eks\. mva\.)?$/,
    replace: (_m, accountant, from, scopes, fees) => {
      const enScopes = scopes
        .split(', ')
        .map((s) => ENGAGEMENT_SCOPE_EN[s] ?? s)
        .join(', ');
      const enFees = fees
        ? ` · ${fees.replace(/\/mnd/g, '/mo').replace(/\/time/g, '/hr')} excl. VAT`
        : '';
      return `Responsible: ${accountant} · From ${from} · Scope: ${enScopes}${enFees}`;
    },
  },
  {
    pattern:
      /^(Mva-termin|Lønn og a-melding|Månedsavslutning|Årsoppgjør|Egendefinert) · (.+?)(?: · Frist (.+?))? · (\d+)\/(\d+) fullført$/,
    replace: (_m, kind, period, due, done, total) => {
      const enKind = CHECKLIST_KIND_EN[kind] ?? kind;
      const enPeriod = period.replace(/^Årsoppgjør /, 'Year-end ');
      const enDue = due ? ` · Due ${due}` : '';
      return `${enKind} · ${enPeriod}${enDue} · ${done}/${total} completed`;
    },
  },
  {
    pattern: /^Slett punkt (.+)$/,
    replace: 'Delete item $1',
  },
  {
    pattern: /^Neste frist: (.+)$/,
    replace: 'Next due: $1',
  },
  {
    pattern: /^Årsoppgjør (\d{4})$/,
    replace: 'Year-end $1',
  },
  {
    pattern: /^Bilag (.+) \((.+)\) – (Avklart|Uavklart)$/,
    replace: (_m, no, date, state) =>
      `Voucher ${no} (${nbDateToEn(date)}) – ${state === 'Avklart' ? 'Resolved' : 'Unresolved'}`,
  },
  {
    pattern:
      /^Skrevet av (.+?) (\d{1,2}\.\s+[a-zæøå]+\.?\s+\d{4}|\d{1,2}\s+[A-Za-z]+\s+\d{4}|\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})(?: · Avklart (.+?)(?: av (.+))?)?$/i,
    replace: (_m, author, date, resAt, resBy) => {
      const enAuthor = author === 'Bruker' ? 'User' : author;
      const resolved = resAt
        ? ` · Resolved ${nbDateToEn(resAt)}${resBy ? ` by ${resBy}` : ''}`
        : '';
      return `Written by ${enAuthor} on ${nbDateToEn(date)}${resolved}`;
    },
  },
  {
    pattern:
      /^Etterlevelse: (\d+) av (\d+) medlemmer med krav oppfyller 2FA \(totalt (\d+) medlemmer i selskapet\)\.$/,
    replace: 'Compliance: $1 of $2 required members meet the 2FA requirement ($3 total members in the company).',
  },
  {
    pattern: /^Ingen medlemmer er pålagt 2FA ennå \((\d+) medlemmer i selskapet\)\.$/,
    replace: 'No members are required to use 2FA yet ($1 members in the company).',
  },
  {
    pattern: /^Din konto oppfyller 2FA-kravet via (.+)\.$/,
    replace: (_m, factors) =>
      `Your account meets the 2FA requirement via ${factors
        .replace(/\bTOTP-app\b/g, 'TOTP app')
        .replace(/\bpassnøkkel\b/g, 'passkey')
        .replace(/\bog\b/g, 'and')}.`,
  },

  // --- /utvikler/ ---
  {
    pattern: /^Kaller: (.+)$/,
    replace: 'Calls: $1',
  },
  {
    pattern: /^Lagret nøkkel \((.+)\) – la feltet stå tomt for å beholde den\.$/,
    replace: 'Saved key ($1) – leave blank to keep it.',
  },
  {
    pattern: /^Lagrede headere: (.+)$/,
    replace: 'Saved headers: $1',
  },
  {
    pattern: /^(.+) · svarte som (.+)$/,
    replace: '$1 · responded as $2',
  },
  {
    pattern: /^client_id: (.+) · redirect_uri: (.+) · Opprettet (.+)$/,
    replace: 'client_id: $1 · redirect_uri: $2 · Created $3',
  },
  {
    pattern: /^Kopierte (.+)\.$/,
    replace: 'Copied $1.',
  },
  {
    pattern: /^Klient-ID: (.+)$/,
    replace: 'Client ID: $1',
  },
  {
    pattern: /^OAuth-klienten «(.+)» er tilbakekalt\.$/,
    replace: 'The OAuth client "$1" has been revoked.',
  },
  {
    pattern: /^(.+) \(org\.nr\. ([\d\s]+)\)$/,
    replace: '$1 (org. no. $2)',
  },
  {
    pattern:
      /^Selskap #(\d+) · Mal: (.+) · API-tilgang på · Opprettet (.+?)(?: · Sist nullstilt (.+))?$/,
    replace: (_m, id, tpl, created, reset) =>
      `Company #${id} · Template: ${tpl} · API access on · Created ${created}${reset ? ` · Last reset ${reset}` : ''}`,
  },
  {
    pattern: /^Sandkassen «(.+)» er nullstilt til rene demodata\.$/,
    replace: 'The sandbox "$1" has been reset to clean demo data.',
  },
  {
    pattern: /^Sandkassen «(.+)» er slettet\.$/,
    replace: 'The sandbox "$1" has been deleted.',
  },
  {
    pattern:
      /^(Ekstra JSON-parametere|Ekstra HTTP-headere|Hurtigoppsett-JSON) er ikke gyldig JSON\. Sjekk anførselstegn og komma\.$/,
    replace: (_m, label) => `${JSON_FIELD_EN[label] ?? label} is not valid JSON. Check quotes and commas.`,
  },
  {
    pattern:
      /^(Ekstra JSON-parametere|Ekstra HTTP-headere|Hurtigoppsett-JSON) må være et JSON-objekt som starter med \{ og slutter med \}\.$/,
    replace: (_m, label) =>
      `${JSON_FIELD_EN[label] ?? label} must be a JSON object starting with { and ending with }.`,
  },
  {
    pattern: /^Verdien for headeren «(.+)» må være tekst \(i anførselstegn\)\.$/,
    replace: 'The value for header "$1" must be a string (in quotes).',
  },
  {
    pattern: /^Headerverdien for «(.+)» i JSON må være tekst\.$/,
    replace: 'The header value for "$1" in JSON must be a string.',
  },

  // --- /webhooks/ ---
  {
    pattern: /^Rediger (.+)$/,
    replace: 'Edit $1',
  },
  {
    pattern: /^Siste: (Levert|Feilet|I kø|Ingen leveringer)$/,
    replace: (_m, st) => `Latest: ${WEBHOOK_STATUS_EN[st] ?? st}`,
  },
  {
    pattern: /^Signering: (.+?)…(?: · Rotert (.+))?$/,
    replace: (_m, prefix, rotated) =>
      rotated ? `Signing: ${prefix}… · Rotated ${nbDateToEn(rotated)}` : `Signing: ${prefix}…`,
  },
  {
    pattern: /^Leveringslogg for (.+)$/,
    replace: 'Delivery log for $1',
  },
  {
    pattern: /^Hendelsen ble levert på nytt \(HTTP (\d+)\)\.$/,
    replace: 'The event was redelivered (HTTP $1).',
  },
  {
    pattern: /^Nytt forsøk feilet: (.+)\.$/,
    replace: (_m, err) => `Retry failed: ${translateWebhookError(err)}.`,
  },
  {
    pattern: /^Test-hendelse levert til (.+) \(HTTP (\d+)\)\.$/,
    replace: 'Test event delivered to $1 (HTTP $2).',
  },
  {
    pattern: /^Test-hendelse mot (.+) feilet: (.+)\.$/,
    replace: (_m, name, err) => `Test event to ${name} failed: ${translateWebhookError(err)}.`,
  },
  {
    pattern:
      /^Rotere signeringshemmeligheten for «(.+)»\? Den gamle hemmeligheten slutter å virke umiddelbart\.$/,
    replace: 'Rotate the signing secret for "$1"? The old secret will stop working immediately.',
  },
  {
    pattern: /^Slette webhook-endepunktet «(.+)» og leveringsloggen\?$/,
    replace: 'Delete webhook endpoint "$1" and its delivery log?',
  },
  {
    pattern: /^Ny signeringshemmelighet for (.+)$/,
    replace: 'New signing secret for $1',
  },
  {
    pattern: /^Signeringshemmelighet for (.+)$/,
    replace: 'Signing secret for $1',
  },
  {
    pattern: /^Opprettet endepunktet «(.+)»\.$/,
    replace: 'Created endpoint "$1".',
  },
  {
    pattern: /^Oppdaterte endepunktet «(.+)»\.$/,
    replace: 'Updated endpoint "$1".',
  },
  {
    pattern: /^Videresending avvist \(HTTP (\d+)\)$/,
    replace: 'Redirect rejected (HTTP $1)',
  },
  {
    pattern: /^Mottaker svarte HTTP (\d+)$/,
    replace: 'Recipient responded with HTTP $1',
  },
  {
    pattern: /^Direkte PSD2-banktilgang er slått av for «(.+)»\.$/,
    replace: 'Direct PSD2 bank access has been turned off for "$1".',
  },
  {
    pattern: /^Direkte e-postlesing i Innboks er slått av for «(.+)»\.$/,
    replace: 'Direct Inbox email reading has been turned off for "$1".',
  },

  // --- /api/ ---
  {
    pattern: /^Godkjenningstekst: «(.+)»$/,
    replace: 'Approval text: "$1"',
  },
  {
    pattern: /^(.+) \((path|query), påkrevd\)$/,
    replace: '$1 ($2, required)',
  },
  {
    pattern: /^Nettverksfeil: (.+)$/,
    replace: 'Network error: $1',
  },
  {
    pattern: /^Viser (\d+) av (\d+) endepunkter$/,
    replace: 'Showing $1 of $2 endpoints',
  },
  {
    pattern:
      /^Viser første (\d+) treff\. Skriv flere søkeord eller velg et område for å snevre inn\.$/,
    replace: 'Showing first $1 matches. Enter more keywords or choose an area to narrow results.',
  },
  {
    pattern: /^(\d+) av (\d+) endepunkter$/,
    replace: '$1 of $2 endpoints',
  },
  {
    pattern: /^(\d+) av (\d+) feilkoder$/,
    replace: '$1 of $2 error codes',
  },
  {
    pattern:
      /^Kunne ikke laste live OpenAPI-spesifikasjon fra (.+)\. Åpne JSON-filen direkte for å lese hele kontrakten\.$/,
    replace:
      'Could not load the live OpenAPI specification from $1. Open the JSON file directly to read the full contract.',
  },
  {
    pattern: /^Integrasjonsnøkkel: (.+)$/,
    replace: 'Integration key: $1',
  },

  // --- /drift/ ---
  {
    pattern: /^Status for driftsmelding (\d+)$/,
    replace: 'Status for status notice $1',
  },
  {
    pattern: /^Påvirkning: (.+?) · Komponenter: (.+?) · Startet: (.+)$/,
    replace: (_m, impact, comps, started) => {
      const enImpact = INCIDENT_IMPACT_EN[impact.trim()] ?? impact;
      const enComps = comps
        .split(', ')
        .map((c: string) => INCIDENT_COMPONENT_EN[c.trim().toLowerCase()] ?? c)
        .join(', ');
      return `Impact: ${enImpact} · Components: ${enComps} · Started: ${nbDateToEn(started)}`;
    },
  },
  {
    pattern: /^([\d\s\u00a0]+) siste 7 dager · ([\d\s\u00a0]+) siste 30 dager((?: · .+)?)$/,
    replace: (_m, w7, w30, rest) => {
      const enRest = rest
        ? rest
            .split(' · ')
            .map((seg: string) =>
              seg.replace(
                /^([\d\s\u00a0]+) (Forside|KI-chat|Hjelp|Faktura|Bilag|Timelister|Ansatt)$/,
                (_sm: string, n: string, surf: string) => `${n} ${KI_SURFACE_EN[surf] ?? surf}`,
              ),
            )
            .join(' · ')
        : '';
      return `${w7} last 7 days · ${w30} last 30 days${enRest}`;
    },
  },
  {
    pattern: /^([\d\s\u00a0]+) siste 7 dager$/,
    replace: '$1 in the last 7 days',
  },
  {
    pattern: /^Per (.+)$/,
    replace: (_m, when) => `As of ${nbDateToEn(when)}`,
  },
  {
    pattern: /^([\d\s\u00a0]+) siste 30 dager$/,
    replace: '$1 in the last 30 days',
  },
  {
    pattern: /^Sist (.+)$/,
    replace: (_m, when) => `Last ${nbDateToEn(when)}`,
  },
  {
    pattern: /^Hele sporet \((\d+)\)$/,
    replace: 'Full trace ($1)',
  },
  {
    pattern: /^Vis tidligere tilbakemeldinger \(([\d\s\u00a0]+)\)$/,
    replace: 'Show earlier feedback ($1)',
  },
  {
    pattern: /^Skjul tidligere tilbakemeldinger \(([\d\s\u00a0]+)\)$/,
    replace: 'Hide earlier feedback ($1)',
  },
  {
    pattern: /^\(([\d\s\u00a0]+) · ([\d\s\u00a0]+) ferdig\)$/,
    replace: '($1 · $2 done)',
  },
  {
    pattern: /^Sendes fra (\S+) til (\S+) når du trykker på knappen eller setter status til Ferdig\. Teksten lagres ikke\.$/,
    replace: 'Sent from $1 to $2 when you press the button or set the status to Done. The text is not stored.',
  },
  {
    pattern: /^Sendes fra (\S+) til (\S+)\. Teksten lagres ikke\.$/,
    replace: 'Sent from $1 to $2. The text is not stored.',
  },
  {
    pattern: /^#(\d+) er merket som ferdig, og e-posten er sendt fra (\S+) til (\S+)\.$/,
    replace: '#$1 is marked as done, and the email was sent from $2 to $3.',
  },
  {
    pattern: /^E-posten er sendt fra (\S+) til (\S+)\.$/,
    replace: 'The email was sent from $1 to $2.',
  },
  {
    pattern: /^Sendt (.+)$/,
    replace: (_m, when) => `Sent ${nbDateToEn(when)}`,
  },
  {
    pattern: /^Snitt løsningstid: (.+) \(([\d\s\u00a0]+) løst\)$/,
    replace: (_m, dur, count) =>
      `Average resolution time: ${dur.replace(/\bt\b/g, 'h')} (${count} resolved)`,
  },
  {
    pattern: /^Snitt tid til feilretting: (.+) \(([\d\s\u00a0]+) løst\)$/,
    replace: (_m, dur, count) =>
      `Average bug-fix time: ${dur.replace(/\bt\b/g, 'h')} (${count} resolved)`,
  },
  {
    pattern: /^#(\d+) (Feil|Forbedring|Ønske)$/,
    replace: (_m, num, kind) => `#${num} ${FEEDBACK_KIND_EN[kind] ?? kind}`,
  },
  {
    pattern: /^KI-agent: (.+)$/,
    replace: 'AI agent: $1',
  },
  {
    pattern: /^([\d\s\u00a0]+) ganger$/,
    replace: '$1 times',
  },
  {
    pattern: /^([\d\s\u00a0]+) sagt opp$/,
    replace: '$1 cancelling',
  },
  {
    pattern: /^([\d\s\u00a0]+) betalte? \((\d+) %\)$/,
    replace: '$1 paid ($2%)',
  },
  {
    pattern: /^(.+):(\d+) i (.+)$/,
    replace: '$1:$2 in $3',
  },
  {
    pattern: /^([\d\s\u00a0]+) dyp · ([\d\s\u00a0]+) KI-revisor$/,
    replace: '$1 deep · $2 AI auditor',
  },
  {
    pattern: /^\+([\d\s\u00a0]+) \/ −([\d\s\u00a0]+) siste 30 dager$/,
    replace: '+$1 / −$2 in the last 30 days',
  },
  {
    pattern: /^\+([\d\s\u00a0]+) siste 30 dager$/,
    replace: '+$1 in the last 30 days',
  },
  {
    pattern:
      /^([\d\s\u00a0]+) (bruker|brukere) · ([\d\s\u00a0]+) bekreftet i Altinn · ([\d\s\u00a0]+) ubekreftet$/,
    replace: (_m, total, uWord, confirmed, unconfirmed) =>
      `${total} ${uWord === 'bruker' ? 'user' : 'users'} · ${confirmed} verified in Altinn · ${unconfirmed} unverified`,
  },
  {
    pattern:
      /^([\d\s\u00a0]+) (bruker|brukere) har flere innloggingsmetoder og telles under hver metode\.$/,
    replace: (_m, count, uWord) =>
      `${count} ${uWord === 'bruker' ? 'user has' : 'users have'} multiple sign-in methods and ${uWord === 'bruker' ? 'is' : 'are'} counted under each method.`,
  },
  {
    pattern:
      /^([\d\s\u00a0]+) bekreftet · ([\d\s\u00a0]+) med føringer · ([\d\s\u00a0]+) (bruker|brukere)(?: · ([\d\s\u00a0]+) stengt)?$/,
    replace: (_m, ver, books, users, uWord, closed) =>
      `${ver} verified · ${books} with entries · ${users} ${uWord === 'bruker' ? 'user' : 'users'}${closed ? ` · ${closed} closed` : ''}`,
  },
  {
    pattern:
      /^([\d\s\u00a0]+) siste 30 dager · ([\d\s\u00a0]+) (kreditnota|kreditnotaer) · ([\d\s\u00a0]+) utkast$/,
    replace: (_m, recent, cn, cnWord, drafts) =>
      `${recent} last 30 days · ${cn} ${cnWord === 'kreditnota' ? 'credit note' : 'credit notes'} · ${drafts} drafts`,
  },
  {
    pattern: /^([\d\s\u00a0]+) levert · ([\d\s\u00a0]+) siste 30 dager(.*)$/,
    replace: (_m, deliv, recent, rest) =>
      `${deliv} delivered · ${recent} last 30 days${rest.replace(/ venter/g, ' pending').replace(/ feilet/g, ' failed')}`,
  },
  {
    pattern: /^([\d\s\u00a0]+) (selskap|selskaper) sender · ([\d\s\u00a0]+) mottar i ELMA$/,
    replace: (_m, sending, sWord, receiving) =>
      `${sending} ${sWord === 'selskap' ? 'company' : 'companies'} sending · ${receiving} receiving in ELMA`,
  },
  {
    pattern:
      /^[\d\s\u00a0]+ (?:Merking|Dyp|KI-revisor|Rydding)(?: · [\d\s\u00a0]+ (?:Merking|Dyp|KI-revisor|Rydding))*$/,
    replace: (full) =>
      full
        .replace(/\bMerking\b/g, 'Tagging')
        .replace(/\bDyp\b/g, 'Deep')
        .replace(/\bKI-revisor\b/g, 'AI auditor')
        .replace(/\bRydding\b/g, 'Cleanup'),
  },
  {
    pattern:
      /^[\d\s\u00a0]+ (?:ferdig|feilet|avbrutt|kjører|i kø)(?: · [\d\s\u00a0]+ (?:ferdig|feilet|avbrutt|kjører|i kø))*$/,
    replace: (full) =>
      full
        .replace(/\bferdig\b/g, 'done')
        .replace(/\bfeilet\b/g, 'failed')
        .replace(/\bavbrutt\b/g, 'cancelled')
        .replace(/\bkjører\b/g, 'running')
        .replace(/\bi kø\b/g, 'queued'),
  },
  {
    pattern:
      /^([\d\s\u00a0]+) (aktivt selskap|aktive selskaper)(?: \(([\d\s\u00a0]+) bekreftet\))? per (.+?) · ([\d\s\u00a0]+) (nytt|nye)(?:, ([\d\s\u00a0]+) stengt)? (fra .+? til .+|.+)\.$/,
    replace: (_m, active, aWord, ver, asOf, added, _nWord, closed, span) => {
      const enActive = `${active} ${aWord === 'aktivt selskap' ? 'active company' : 'active companies'}`;
      const enVer = ver ? ` (${ver} verified)` : '';
      const enClosed = closed ? `, ${closed} closed` : '';
      const enSpan = nbDateToEn(span.replace(/^fra /, 'from ').replace(/ til /, ' to '));
      return `${enActive}${enVer} as of ${nbDateToEn(asOf)} · ${added} new${enClosed} ${enSpan}.`;
    },
  },
  {
    pattern:
      /^([\d\s\u00a0]+) (nytt selskap|nye selskaper)(?:, ([\d\s\u00a0]+) stengt)? (fra .+? til .+|.+) \(vist per (dag|uke|måned)\)\.$/,
    replace: (_m, added, sWord, closed, span, bucket) => {
      const enWord = sWord === 'nytt selskap' ? 'new company' : 'new companies';
      const enClosed = closed ? `, ${closed} closed` : '';
      const enSpan = nbDateToEn(span.replace(/^fra /, 'from ').replace(/ til /, ' to '));
      const enBucket = bucket === 'dag' ? 'day' : bucket === 'uke' ? 'week' : 'month';
      return `${added} ${enWord}${enClosed} ${enSpan} (shown per ${enBucket}).`;
    },
  },
  {
    pattern:
      /^(Produksjon|Sandkasse) · (API konfigurert|API ikke konfigurert) · (Webhook konfigurert|Webhook mangler)$/,
    replace: (_m, env, api, hook) => {
      const enEnv = env === 'Produksjon' ? 'Production' : 'Sandbox';
      const enApi = api === 'API konfigurert' ? 'API configured' : 'API not configured';
      const enHook = hook === 'Webhook konfigurert' ? 'Webhook configured' : 'Webhook missing';
      return `${enEnv} · ${enApi} · ${enHook}`;
    },
  },
  {
    pattern: /^([\d\s\u00a0]+) godkjent · ([\d\s\u00a0]+) pågår$/,
    replace: '$1 approved · $2 in progress',
  },
  {
    pattern:
      /^([\d\s\u00a0]+) (samtykke|samtykker)(?: \(([\d\s\u00a0]+) utløper snart\))? · ([\d\s\u00a0]+) (konto|kontoer)$/,
    replace: (_m, cCount, cWord, exp, aCount, aWord) =>
      `${cCount} ${cWord === 'samtykke' ? 'consent' : 'consents'}${exp ? ` (${exp} expiring soon)` : ''} · ${aCount} ${aWord === 'konto' ? 'account' : 'accounts'}`,
  },
  {
    pattern: /^([\d\s\u00a0]+) totalt · ([\d\s\u00a0]+) fullført · ([\d\s\u00a0]+) feilet$/,
    replace: '$1 total · $2 completed · $3 failed',
  },

  // --- /godkjenning/ ---
  {
    pattern: /^«(.+)» ber deg om (.+)$/,
    replace: '"$1" asks you to $2',
  },
  {
    pattern: /^«(.+)» vil (.+)$/,
    replace: '"$1" wants to $2',
  },
  {
    pattern: /^(.+) er din nøkkel · bedt om (.+) · går ut (.+)$/,
    replace: '$1 is your key · requested $2 · expires $3',
  },
  {
    pattern: /^(.+) er (.+) sin nøkkel · bedt om (.+) · går ut (.+)$/,
    replace: '$1 is $2’s key · requested $3 · expires $4',
  },
  {
    pattern: /^Se (.+)$/,
    replace: (_m, page) => `View ${APPROVAL_PAGE_EN[page] ?? page}`,
  },
  {
    pattern: /^Venter på (.+)\.$/,
    replace: 'Waiting for $1.',
  },
  {
    pattern: /^Myntos avviste det: (.+)$/,
    replace: 'Myntos rejected it: $1',
  },
  {
    pattern: /^Utført, men (.+) kom ikke i bilagsarkivet\. Legg det ved selv på Bokfør\.$/,
    replace: 'Done, but $1 did not make it into the voucher archive. Attach it manually under Post.',
  },

  // --- /organisasjon/#bankintegrasjon dynamic patterns ---
  {
    pattern: /^Org\.nr (.+?) \((NO|SE|DK)\)( · .+)?$/,
    replace: (_m, orgnr: string, cc: string, rest?: string) => {
      const trRest = rest
        ? rest
            .split(' · ')
            .map((part) => {
              if (part === 'Kun kontoinformasjon (AIS)') return 'Account information only (AIS)';
              if (part === 'Kun kontoutskrifter og saldo') return 'Bank feeds and balances only';
              if (part.startsWith('Signering: ')) return `Signing: ${part.slice(11)}`;
              if (part.startsWith('Utland: ')) return `International: ${part.slice(8)}`;
              return part;
            })
            .join(' · ')
        : '';
      return `Org. no. ${orgnr} (${cc})${trRest}`;
    },
  },
  {
    pattern: /^(.+?) · (Signert|Venter på signering)$/,
    replace: (_m, name: string, st: string) =>
      `${name} · ${st === 'Signert' ? 'Signed' : 'Awaiting signature'}`,
  },
  {
    pattern: /^(\d+) tilkoblede? bankkonto(?:er)?$/,
    replace: (_m, n: string) =>
      `${n} connected bank ${n === '1' ? 'account' : 'accounts'}`,
  },
  {
    pattern: /^Gyldighet (\d+) dager(?: · (\d+) dager igjen)?(?: · Status: (.+))?$/,
    replace: (_m, days: string, left?: string, st?: string) =>
      `Valid for ${days} days${left ? ` · ${left} days left` : ''}${st ? ` · Status: ${st}` : ''}`,
  },
  {
    pattern: /^(.+?) Skann QR-koden under med bankappen\.$/,
    replace: (_m, prefix: string) =>
      `${translateScaPrefix(prefix)} Scan the QR code below with your bank app.`,
  },
  {
    pattern: /^(.+?) Åpner bankens godkjenningsside …$/,
    replace: (_m, prefix: string) =>
      `${translateScaPrefix(prefix)} Opening the bank approval page …`,
  },
  {
    pattern: /^(.+?) Sender deg til banken for BankID-godkjenning …$/,
    replace: (_m, prefix: string) =>
      `${translateScaPrefix(prefix)} Redirecting you to your bank for BankID approval …`,
  },
  {
    pattern: /^Produkter: (.+?)( · .+)?$/,
    replace: (_m, prods: string, rest?: string) => {
      if (!rest) return `Products: ${prods}`;
      const trRest = rest
        .split(' · ')
        .map((part) => {
          if (part === 'Kurv ikke støttet') return 'Basket not supported';
          const maxB = /^Maks kurv: (\d+)$/.exec(part);
          if (maxB) return `Max basket: ${maxB[1]}`;
          const hist = /^Historikk: (\d+) mnd$/.exec(part);
          if (hist) return `History: ${hist[1]} mos`;
          return part;
        })
        .join(' · ');
      return `Products: ${prods}${trRest}`;
    },
  },
  {
    pattern:
      /^(?:(?:Bokført: |Disponibel: )[^·]+ · )*(?:Koblet til bankkonto [^·]+|Ikke registrert under Selskapet ennå)(?: · Sist synkronisert [^·]+)?$/,
    replace: (full: string) =>
      full
        .split(' · ')
        .map((part) => {
          if (part.startsWith('Bokført: ')) return `Booked: ${part.slice(9)}`;
          if (part.startsWith('Disponibel: ')) return `Available: ${part.slice(12)}`;
          if (part.startsWith('Koblet til bankkonto ')) {
            return `Linked to bank account ${part.slice(21)}`;
          }
          if (part === 'Ikke registrert under Selskapet ennå') {
            return 'Not registered under Company yet';
          }
          if (part.startsWith('Sist synkronisert ')) {
            return `Last synced ${nbDateToEn(part.slice(18))}`;
          }
          return part;
        })
        .join(' · '),
  },
  {
    pattern: /^(.+?) · (\d+) linjer · (.+?) \((.+?)\)$/,
    replace: (_m, ref: string, count: string, amt: string, dt: string) =>
      `${ref} · ${count} ${count === '1' ? 'line' : 'lines'} · ${amt} (${nbDateToEn(dt)})`,
  },
  {
    pattern: /^(.+?) \(([^)]+)\) · (.+?) · Forfall (.+?)( · .+)?$/,
    replace: (_m, name: string, acct: string, amt: string, due: string, rest?: string) =>
      `${name} (${acct}) · ${amt} · Due ${nbDateToEn(due)}${rest ?? ''}`,
  },
  {
    pattern: /^Bindende kurs utløper om (.+)$/,
    replace: 'Binding rate expires in $1',
  },
  {
    pattern: /^Velg betaling til (.+) for godkjenning$/,
    replace: 'Select payment to $1 for approval',
  },
  {
    pattern: /^(Utland \/ valuta|Lønnsutbetaling|Innenlandsbetaling) · (.+?) · (.+)$/,
    replace: (_m, kind: string, name: string, amt: string) =>
      `${PSD2_KIND_EN[kind] ?? kind} · ${name} · ${amt}`,
  },
  {
    pattern: /^Til (.+?) · Forfall (.+?)( · .+)?$/,
    replace: (_m, dest: string, due: string, rest?: string) => {
      const trRest = rest ? rest.replace(/ · Kurv (\S+)/g, ' · Basket $1') : '';
      return `To ${dest} · Due ${nbDateToEn(due)}${trRest}`;
    },
  },
  {
    pattern: /^(Termin \(FWD\)|SPOT) · (.+)$/,
    replace: (_m, kind: string, rest: string) => {
      const enKind = kind === 'Termin (FWD)' ? 'Forward (FWD)' : 'SPOT';
      const enRest = rest
        .replace(/\bKurs: /g, 'Rate: ')
        .replace(/\bBelastning: /g, 'Debit: ');
      return `${enKind} · ${enRest}`;
    },
  },
  {
    pattern: /^Samtykkestatus: (.+?)\.(?: Fant (\d+) konto\(er\)\.)?$/,
    replace: (_m, st: string, count?: string) =>
      `Consent status: ${st}.${count ? ` Found ${count} account(s).` : ''}`,
  },
  {
    pattern: /^Fant (\d+) tilkoblede konto\(er\)\.$/,
    replace: 'Found $1 connected account(s).',
  },
  {
    pattern: /^Status for selskapsgodkjenning: (.+)\.$/,
    replace: 'Company approval status: $1.',
  },
  {
    pattern: /^Sanntidssaldo oppdatert: bokført (.+?), disponibel (.+)\.$/,
    replace: 'Real-time balance updated: booked $1, available $2.',
  },
  {
    pattern:
      /^Synkronisert \((.+?)–(.+?)\): (\d+) nye bevegelser lagt til i Bankavstemming, (\d+) fantes fra før(?:, (\d+) ikke bokført ennå)?\.$/,
    replace: (
      _m,
      fromD: string,
      toD: string,
      added: string,
      known: string,
      skipped?: string,
    ) =>
      `Synced (${fromD}–${toD}): ${added} new transactions added to Bank reconciliation, ${known} already existed${skipped ? `, ${skipped} not yet booked` : ''}.`,
  },
  {
    pattern:
      /^(\d+) betaling\(er\) opprettet og klare for BankID-godkjenning; (\d+) feilet \(se detaljer under\)\.$/,
    replace:
      '$1 payment(s) created and ready for BankID approval; $2 failed (see details below).',
  },
  {
    pattern: /^(\d+) betaling\(er\) opprettet i banken og klare for BankID-godkjenning under\.$/,
    replace: '$1 payment(s) created in the bank and ready for BankID approval below.',
  },
  {
    pattern: /^(.+?) Koble til bank med BankID før du sender betalinger\.$/,
    replace: '$1 Connect your bank with BankID before sending payments.',
  },
  {
    pattern: /^Status fra banken: (.+)\.$/,
    replace: (_m, st: string) => `Status from bank: ${PSD2_STATUS_EN[st] ?? st}.`,
  },
  {
    pattern: /^Kansellering behandlet \((.+?)\)\. Status: (.+)\.$/,
    replace: (_m, reqSt: string, st: string) =>
      `Cancellation processed (${reqSt}). Status: ${PSD2_STATUS_EN[st] ?? st}.`,
  },
  {
    pattern: /^Samtykke opprettet\. Fortsett i nettbanken via (.+)\.$/,
    replace: 'Consent created. Continue in online banking via $1.',
  },
  {
    pattern:
      /^Selskapsformen (.+?) støttes ikke for automatisk bankintegrasjon i Norge\. Støttede selskapsformer: (.+?)\. Du kan fortsatt bruke manuell camt\.053, OCR\/camt\.054 og pain\.001\.$/,
    replace:
      'The legal form $1 is not supported for automatic bank integration in Norway. Supported company types: $2. You can still use manual camt.053, OCR/camt.054, and pain.001.',
  },
  {
    pattern:
      /^Bankintegrasjonen er avsluttet for selskapet\. (\d+) banksamtykke\(r\) ble tilbakekalt\.$/,
    replace: 'Bank integration has been cancelled for this company. $1 bank consent(s) revoked.',
  },
  {
    pattern:
      /^Synkroniserte (\d+) konto\(er\): (\d+) nye bevegelser \((\d+) fantes fra før\)(?:, (\d+) KID-treff mot åpne fakturaer)?(?:, (\d+) hoppet over)?(?:, (\d+) feilet)?\.$/,
    replace: (
      _m,
      synced: string,
      added: string,
      known: string,
      kid?: string,
      skipped?: string,
      failed?: string,
    ) =>
      `Synced ${synced} account(s): ${added} new transactions (${known} already existed)${kid ? `, ${kid} KID matches against open invoices` : ''}${skipped ? `, ${skipped} skipped` : ''}${failed ? `, ${failed} failed` : ''}.`,
  },
  {
    pattern: /^Bankkonto (.+?) ble registrert i selskapet \(hovedbokskonto (.+?)\)\.$/,
    replace: 'Bank account $1 was registered in the company (GL account $2).',
  },
  {
    pattern: /^Bankkonto (.+?) ble koblet til eksisterende konto i selskapet\.$/,
    replace: 'Bank account $1 was linked to an existing account in the company.',
  },
  {
    pattern: /^Betalingsbevis arkivert i dokumentarkivet \((.+?)\)\.$/,
    replace: 'Payment proof archived in the document archive ($1).',
  },
  {
    pattern:
      /^Gebyrer samles opp fra måned til måned og faktureres først når ufakturert beløp når (.+) \(eks\. mva\)\.$/,
    replace:
      'Fees roll over from month to month and are invoiced only once the unbilled total reaches $1 (excl. VAT).',
  },
  {
    pattern: /^Påløpt (.+) av (.+) eks\. mva\.$/,
    replace: 'Accrued $1 of $2 excl. VAT.',
  },
  {
    pattern: /^(\d+) tilkoblede bankkontoer$/,
    replace: '$1 connected bank accounts',
  },
  {
    pattern: /^(\d+) aktive$/,
    replace: '$1 active',
  },
  {
    pattern: /^(\d+) ikke registrert$/,
    replace: '$1 not registered',
  },
  {
    pattern: /^(\d+) kontoer$/,
    replace: '$1 accounts',
  },
  {
    pattern: /^(\d+) til godkjenning$/,
    replace: '$1 awaiting approval',
  },
  {
    pattern: /^(\d+) betalinger$/,
    replace: '$1 payments',
  },
  {
    pattern: /^Påløpt ufakturert: (.+) av (.+) \(eks\. mva\)$/,
    replace: 'Accrued unbilled: $1 of $2 (excl. VAT)',
  },
  {
    pattern: /^(.+) igjen til fakturering$/,
    replace: '$1 remaining until invoicing',
  },
  {
    pattern:
      /^(\d+) innenlands betalinger · (\d+) lønnstransaksjoner · (\d+) utenlandsbetalinger · Tidligere fakturert: (.+) eks\. mva$/,
    replace:
      '$1 domestic payments · $2 salary transactions · $3 international payments · Previously invoiced: $4 excl. VAT',
  },
  {
    pattern: /^Gebyravtale godkjent (.+) \(versjon ([^)]+)\)(.*)\.$/,
    replace: (_m, dt: string, ver: string, rest: string) =>
      `Fee agreement accepted ${nbDateToEn(dt)} (version ${ver})${rest.replace('Faktura-e-post:', 'Billing email:')}.`,
  },
  {
    pattern:
      /^Jeg bekrefter at jeg har fullmakt til å binde selskapet, og godtar at gjennomførte bankbetalinger faktureres med (.+) per innenlands betaling, (.+) per innenlands lønnstransaksjon og (.+) for utenlandsbetaling \(eks\. mva\), samlet månedlig når beløpet når (.+)\.$/,
    replace:
      'I confirm I am authorised to bind the company and agree that completed bank payments are billed at $1 per domestic payment, $2 per domestic salary transaction, and $3 for international payments (excl. VAT), invoiced monthly once accrued fees reach $4.',
  },
  {
    pattern:
      /^Estimert gebyr for kurven: (.+) eks\. mva \((\d+) innenlands à (.+?)(?:, (\d+) utland à (.+?))?\)\.$/,
    replace: (_m, tot: string, dom: string, domP: string, intl?: string, intlP?: string) =>
      `Estimated fee for basket: ${tot} excl. VAT (${dom} domestic at ${domP}${intl ? `, ${intl} international at ${intlP}` : ''}).`,
  },
  {
    pattern:
      /^Estimert gebyr: (.+) eks\. mva \((\d+) innenlands lønn à (.+?)(?:, (\d+) utland à (.+?))?\)\.$/,
    replace: (_m, tot: string, dom: string, domP: string, intl?: string, intlP?: string) =>
      `Estimated fee: ${tot} excl. VAT (${dom} domestic payroll at ${domP}${intl ? `, ${intl} international at ${intlP}` : ''}).`,
  },
  {
    pattern:
      /^Pris: (.+) eks\. mva per gjennomført innenlands betaling \(fakturert månedlig ved (.+?)\)\.$/,
    replace: 'Price: $1 excl. VAT per completed domestic payment (invoiced monthly at $2).',
  },
  {
    pattern:
      /^Pris: (.+) per gjennomført utenlandsbetaling \(kun bankens eventuelle valutakurs\/gebyr gjelder\)\.$/,
    replace:
      'Price: $1 per completed international payment (only any bank FX rate/fees apply).',
  },
  {
    pattern:
      /^Pris: (.+) eks\. mva per gjennomført innenlands lønnstransaksjon og (.+) for utenlandsk lønn\.$/,
    replace:
      'Price: $1 excl. VAT per completed domestic salary transaction and $2 for international payroll.',
  },
  {
    pattern:
      /^Pris per gjennomført betaling i bunten: (.+) innenlands, (.+) utland \(eks\. mva, fakturert månedlig ved (.+?)\)\.$/,
    replace:
      'Price per completed payment in the batch: $1 domestic, $2 international (excl. VAT, invoiced monthly at $3).',
  },
  {
    pattern:
      /^Utgående bankbetalinger faktureres etterskuddsvis per gjennomført transaksjon\. Påløpte gebyrer samles opp fra måned til måned og faktureres månedlig først når samlet beløp når (.+?) \(eks\. mva\)\.$/,
    replace:
      'Outgoing bank payments are billed in arrears per completed transaction. Accrued fees roll over from month to month and are invoiced monthly only once the total reaches $1 (excl. VAT).',
  },
  {
    pattern: /^(.+?) · (Innenlands betaling|Innenlands lønn|Utenlandsbetaling) · (Ufakturert|Fakturert.*)$/,
    replace: (_m, dt: string, kind: string, st: string) => {
      const kindEn =
        kind === 'Innenlands lønn'
          ? 'Domestic payroll'
          : kind === 'Utenlandsbetaling'
            ? 'International payment'
            : 'Domestic payment';
      const stEn = st === 'Ufakturert' ? 'Unbilled' : st.replace(/^Fakturert/, 'Invoiced');
      return `${nbDateToEn(dt)} · ${kindEn} · ${stEn}`;
    },
  },
  {
    pattern: /^Betaling bokført som bilag (.+)\.$/,
    replace: 'Payment posted as voucher $1.',
  },
  {
    pattern: /^Betaling bokført som bilag (.+) og avstemt mot banklinjen\.$/,
    replace: 'Payment posted as voucher $1 and reconciled against the bank line.',
  },

  // --- /kontohjelp/ & route help fallback ---
  {
    pattern: /^Åpne (\/.*)$/,
    replace: 'Open $1',
  },
  // --- /drift/ & /organisasjon/ dynamic script patterns ---
  {
    pattern: /^Tidligere meldinger i samtalen \((\d+)\)$/,
    replace: 'Previous messages in the conversation ($1)',
  },
  {
    pattern: /^(\d+) betaling\(er\) fra bunten sendt til banken og klare for BankID-godkjenning\.$/,
    replace: (_m, n: string) =>
      `${n} ${n === '1' ? 'payment' : 'payments'} from the batch sent to the bank and ready for BankID approval.`,
  },
];

const EXACT: Record<string, string> = {
  // ============================================================================
  // /api/: Public API portal & OpenAPI 3.1 explorer
  // ============================================================================
  'Myntos API: åpent regnskaps-API, OpenAPI 3.1 og webhooks':
    'Myntos API: open accounting API, OpenAPI 3.1, and webhooks',
  'Utviklere & KI-agenter': 'Developers & AI agents',
  'Hele regnskapsprogrammet som et åpent API': 'The entire accounting program as an open API',
  'Nettsiden på myntos.no er bare den første klienten til API-et. Ingenting er gjemt bak private endepunkter, dyre integrasjonstillegg eller manuell partnergodkjenning. Bygg din egen nettbutikk-synk, egne rapporter, en helt ny klient eller koble på din egen KI-agent med full frihet og norske bokføringsregler i ryggen.':
    'The website at myntos.no is only the first client of the API. Nothing is hidden behind private endpoints, expensive integration add-ons, or manual partner approval. Build your own webshop sync, custom reports, a brand-new client, or connect your own AI agent with full freedom backed by Norwegian bookkeeping rules.',
  'Utforsk endepunkter': 'Explore endpoints',
  'Hurtigstart på 5 min': '5-minute quickstart',
  'Nøkkeltall for API-et': 'API key metrics',
  endepunkter: 'endpoints',
  'API-tilgang': 'API access',
  '& webhooks': 'and webhooks',
  Frihet: 'Freedom',
  Hurtigstart: 'Quickstart',
  Autentisering: 'Authentication',
  Pålitelighet: 'Reliability',
  Endepunktutforsker: 'Endpoint explorer',
  Feilkoder: 'Error codes',
  'SDK & KI': 'SDK & AI',
  'Hvorfor utviklere velger Myntos': 'Why developers choose Myntos',
  'Bygget for frihet, uten å gi slipp på bokføringsloven':
    'Built for freedom without compromising the Bookkeeping Act',
  '100 % paritet med nettsiden': '100% parity with the web app',
  'Bilag, faktura, EHF over Peppol, nettbutikk- og kassekoblinger, lønn, bank, MVA, årsregnskap og SAF-T går gjennom det samme offentlige':
    'Vouchers, invoices, EHF over Peppol, webshop and POS connectors, payroll, bank, VAT, annual accounts, and SAF-T all go through the same public',
  '-API-et.': ' API.',
  '0 kr og ingen søknadsprosess': 'NOK 0 and no application process',
  'Ingen månedsavgift eller partnerkø. Slå på nøkler i selskapet og send ditt første kall på under to minutter.':
    'No monthly fee or partner queue. Enable keys in your company and send your first request in under two minutes.',
  'Frie manuelle bilag og batch': 'Free manual journal entries and batching',
  'Før balanserte debet/kredit-bilag mot hele NS 4102, enkeltvis eller atomisk i batch på opptil 50 bilag via':
    'Post balanced debit/credit vouchers across the full NS 4102 chart, individually or atomically in batches of up to 50 vouchers via',
  'Velg mellom kontroll og full fart': 'Choose between full control and full speed',
  Krev: 'Require',
  ') per handling, la nøkkelen føre selv, eller bruk IP-låst servernøkkel (':
    ') per action, let the key post directly, or use an IP-locked server key (',
  ') for automatisk EHF-fakturering.': ') for automated EHF invoicing.',
  'Klar for KI-agenter og egen modell': 'Ready for AI agents and your own model',
  'Over 65 ferdige skills i': 'Over 65 ready-made skills in',
  'lærer Claude, ChatGPT og lokale modeller hele API-et. Egen KI-motor settes opp under':
    'teach Claude, ChatGPT, and local models the entire API. Configure your own AI engine under',
  'Hele koden for MVA-regler, validering og feilkoder er offentlig under Elastic License 2.0, med forklaringer rett i koden.':
    'All code for VAT rules, validation, and error codes is source-available under the Elastic License 2.0, with explanations right in the code.',
  'Model Context Protocol · OAuth 2.1': 'Model Context Protocol · OAuth 2.1',
  'OAuth 2.1 · MCP': 'OAuth 2.1 · MCP',
  'Koble til ChatGPT, Claude, Gemini og Cursor med MCP':
    'Connect ChatGPT, Claude, Gemini, and Cursor with MCP',
  'Myntos har en innebygd Streamable HTTP Remote MCP-server på':
    'Myntos includes a built-in Streamable HTTP Remote MCP server at',
  'med automatisk OAuth 2.1 + PKCE-innlogging og innebygde kort for ubetalte fakturaer, kjøp og mva. Tilgang er slått av som standard til du selv kobler den på, og koster 0 kr.':
    'with automatic OAuth 2.1 + PKCE sign-in and inline cards for unpaid invoices, purchases, and VAT. Access is off by default until you connect it, and costs NOK 0.',
  '1. Koble til automatisk med OAuth 2.1 (anbefalt)':
    '1. Connect automatically with OAuth 2.1 (recommended)',
  'Du trenger ikke kopiere eller fornye nøkler selv. Klienten oppdager OAuth-oppsettet automatisk og åpner Myntos i nettleseren så du kan velge selskap og rettigheter.':
    'You do not need to copy or refresh keys manually. The client discovers the OAuth setup automatically and opens Myntos in your browser so you can choose a company and permissions.',
  'Lim inn lenken som ny MCP-kobling (Connector) i ChatGPT, Claude, Gemini, Claude Code eller Cursor.':
    'Paste the link as a new MCP connector in ChatGPT, Claude, Gemini, Claude Code, or Cursor.',
  'Logg inn på Myntos når samtykkesiden åpnes, og velg det ene selskapet tilkoblingen skal gjelde for.':
    'Sign in to Myntos when the consent screen opens, and pick the single company the connection applies to.',
  'Spør om ubetalte fakturaer, leverandørfakturaer, mva, frister eller nøkkeltall rett i samtalen.':
    'Ask about unpaid invoices, supplier bills, VAT, deadlines, or key figures right in the conversation.',
  'JSON-oppsett for Cursor og Claude Code (OAuth 2.1)':
    'JSON setup for Cursor and Claude Code (OAuth 2.1)',
  'Kopier JSON': 'Copy JSON',
  '2. Hva MCP kan gjøre, manuell nøkkel og bruk uten MCP':
    '2. What MCP can do, manual keys, and connecting without MCP',
  'MCP-serveren har 14 selskapsbundne regnskapsverktøy (blant annet oversikt, bilag, resultat og balanse, fakturaer, kjøp, mva, frister, prosjekter, fakturautkast og bilagsopplasting til Innboks) samt 8 egne verktøy for ansatte og timelister.':
    'The MCP server provides 14 company-scoped accounting tools (including overview, vouchers, P&L and balance sheet, invoices, purchases, VAT, deadlines, projects, invoice drafts, and inbox receipt upload) plus 8 self-scoped tools for employees and timesheets.',
  'Trygge grenser:': 'Safe guardrails:',
  'Låst til ett selskap per tilkobling. Bokføring og innsending til Skatteetaten skjer aldri uten din godkjenning.':
    'Pinned to one company per connection. Ledger posting and filings to Skatteetaten never happen without your approval.',
  'Manuell Bearer-nøkkel:': 'Manual Bearer token:',
  'For MCP-klienter uten OAuth 2.1 kan du generere en nøkkel direkte under':
    'For MCP clients without OAuth 2.1, you can generate a key directly under',
  'og kopiere ferdig utfylt JSON.': 'and copy a prefilled JSON config.',
  'Koble til uten MCP:': 'Connect without MCP:',
  'Alle agenter og skript uten MCP-støtte kan bruke hele REST-API-et med en engangsnøkkel fra':
    'Any agent or script without MCP support can use the full REST API with a one-time key from',
  'Opprett gratis konto': 'Create free account',
  'Logg inn til MCP-oppsett': 'Sign in to MCP setup',
  'Åpne MCP-oppsett i Utviklerinnstillinger': 'Open MCP setup in Developer settings',
  'Inviter en KI uten MCP': 'Invite an AI without MCP',
  'Hurtigstart på 5 minutter': '5-minute quickstart',
  'Lag en nøkkel under': 'Create a key under',
  'Innstillinger for selskapet → Tilgang → Inviter en KI':
    'Company settings → Access → Invite an AI',
  '(eller en servernøkkel under': '(or a server key under',
  'for ren fakturering). Basen i produksjon er': 'for invoicing only). The production base URL is',
  'Velg programmeringsspråk for hurtigstart': 'Select programming language for quickstart',
  'Servernøkkel (faktura)': 'Server key (invoicing)',
  '1. Bytt engangsnøkkel · 2. Sjekk tilgang · 3. Opprett faktura trygt med Idempotency-Key':
    '1. Exchange one-time key · 2. Check access · 3. Create an invoice safely with Idempotency-Key',
  'TypeScript med innebygd fetch, automatisk fornyelse og Decimal-strenger':
    'TypeScript with built-in fetch, automatic refresh, and Decimal strings',
  'Python med httpx og atomisk batch-bokføring': 'Python with httpx and atomic batch posting',
  'Statisk, IP-låst servernøkkel (myntos_ik_…) for automatisk fakturering og EHF':
    'Static, IP-locked server key (myntos_ik_…) for automated invoicing and EHF',
  'Sikkerhet og tilgang': 'Security and access',
  'To nøkkeltyper, tydelige grenser': 'Two key types, clear boundaries',
  Nøkkeltype: 'Key type',
  Prefiks: 'Prefix',
  'Hva den når': 'What it can reach',
  'Levetid og sikkerhet': 'Lifetime and security',
  'API- / agentnøkkel': 'API / agent key',
  'Hele regnskapet (': 'The entire set of books (',
  'alle nøkkelåpne endepunkter': 'all key-accessible endpoints',
  '), avgrenset til ett selskap, brukerens rolle og valgte scopes:':
    '), scoped to one company, the user’s role, and selected scopes:',
  'Engangs tilkoblingsnøkkel (24 t), 15 min': 'One-time connection key (24 h), 15 min',
  ', roterende': ', rotating',
  'med gjenbruksdeteksjon. Støtter': 'with reuse detection. Supports',
  'Server-integrasjonsnøkkel': 'Server integration key',
  'Endepunkter merket': 'Endpoints marked',
  '(kunder, utkast, utstedelse, PDF, EHF-oppslag og direkte Peppol-utsending).':
    '(customers, drafts, issuing, PDF, EHF lookup, and direct Peppol sending).',
  'Statisk Bearer-hemmelighet bundet til 1–10 IPv4/IPv6-adresser eller CIDR-områder. Utløper ikke og sender fakturaer uten godkjenningskø.':
    'Static Bearer secret bound to 1–10 IPv4/IPv6 addresses or CIDR ranges. Never expires and sends invoices without an approval queue.',
  Nettleserøkt: 'Browser session',
  'Alt, inkludert tilgangsstyring, kontonummer, webhooks og egen KI-backend.':
    'Everything, including access management, bank account numbers, webhooks, and custom AI backends.',
  'HttpOnly + Secure-cookie med CSRF-opphavssjekk. Kan også sendes som Bearer.':
    'HttpOnly + Secure cookie with CSRF origin checks. Can also be sent as a Bearer token.',
  'Slik virker': 'How this works:',
  'Når en API-nøkkel bare har lov til å': 'When an API key is only allowed to',
  spørre: 'ask',
  '(eller kaller et': '(or calls an',
  '-endepunkt som leverer til Skatteetaten), lagres forespørselen og API-et svarer':
    ' endpoint that submits to Skatteetaten), the request is stored and the API returns',
  med: 'with',
  'og en': 'and a',
  '-header. Send med': ' header. Include',
  'så personen ser hvorfor. Når personen klikker «Godkjenn» på':
    'so the user sees why. When the user clicks "Approve" on',
  ', kjøres den nøyaktige forespørselen automatisk.':
    ', the exact request is executed automatically.',
  'Hva en API-nøkkel aldri kan gjøre': 'What an API key can never do',
  'Uansett scopes kan ingen nøkkel flytte penger, endre selskapets bankkontonummer, styre medlemmer/nøkler, godkjenne egne forespørsler, konfigurere webhooks/KI-backend eller slette selskapet. Slike endepunkter svarer':
    'Regardless of scopes, no key can move money, change the company’s bank account number, manage members or keys, approve its own requests, configure webhooks or custom AI backends, or delete the company. Such endpoints respond with',
  Konvensjoner: 'Conventions',
  'Bygget for trygg og forutsigbar utvikling': 'Built for safe and predictable development',
  'Trygge retries med': 'Safe retries with',
  '(1–128 ASCII-tegn, f.eks. UUIDv4) på enhver autentisert':
    '(1–128 ASCII characters, e.g. UUIDv4) on any authenticated',
  '. Gjentatte kall innen 24 timer spiller tilbake samme 2xx-svar med':
    '. Repeated requests within 24 hours replay the same 2xx response with',
  'uten å dobbeltbokføre. Ulikt innhold med samme nøkkel gir':
    'without double posting. Different payload content with the same key returns',
  'Synlige rate-limits og sporing': 'Visible rate limits and tracing',
  'Hvert svar bærer': 'Every response carries',
  '(ekkoer din egen': '(echoing your own',
  'hvis du sender den). Nøkkelkall inkluderer alltid':
    'if you send one). Key requests always include',
  '(standard 120/min),': '(default 120/min),',
  ', pluss': ', plus',
  'ved 429.': 'on 429.',
  'Eksakte beløp og stabil': 'Exact amounts and stable',
  'Alle pengebeløp sendes og mottas som desimalstrenger (':
    'All monetary amounts are sent and received as decimal strings (',
  '), aldri flyttall. Feil følger alltid': '), never floating-point numbers. Errors always follow',
  '; sjekk på': '; check',
  '. Innenfor': '. Within',
  'er alle endringer additive; brytende endringer betyr':
    'all changes are additive; breaking changes mean',
  'med varsling i god tid.': 'with advance notice.',
  'Hendelsesdrevet integrasjon': 'Event-driven integration',
  'Signerte HTTPS-webhooks i sanntid': 'Signed HTTPS webhooks in real time',
  'Slipp polling. Konfigurer mottaker-URL-er under':
    'Skip polling. Configure destination URLs under',
  '(eller les hendelseskatalogen maskinelt på':
    '(or read the event catalog programmatically at',
  '). Nyttelasten inneholder bare ikke-sensitive hendelsesdata: hent hele ressursen med API-nøkkelen etterpå.':
    '). Payloads contain only non-sensitive event metadata: fetch the full resource afterwards using your API key.',
  'Tilgjengelige hendelser': 'Available events',
  ': Salgsfaktura utstedt og bokført': ': Sales invoice issued and posted',
  ': Innbetaling registrert på salgsfaktura': ': Payment recorded on sales invoice',
  ': Kreditnota utstedt': ': Credit note issued',
  ': Faktura sendt som EHF over Peppol': ': Invoice sent as EHF over Peppol',
  ': Nytt bilag bokført (': ': New voucher posted (',
  ': Leverandørfaktura ført på 2400': ': Supplier invoice posted to account 2400',
  ': Leverandørfaktura betalt': ': Supplier invoice paid',
  ': Ny EHF eller e-postfaktura i Innboks': ': New EHF or email invoice in Inbox',
  ': Regnskapsmåned låst eller låst opp': ': Accounting month locked or unlocked',
  ': Nye banktransaksjoner hentet via PSD2': ': New bank transactions fetched via PSD2',
  ': PSD2-betaling eller lønn endret status': ': PSD2 payment or payroll changed status',
  ': PSD2-banksamtykke utløper snart eller har utløpt':
    ': PSD2 bank consent expiring soon or expired',
  Verifiser: 'Verify',
  'Live OpenAPI 3.1-referanse': 'Live OpenAPI 3.1 reference',
  'Interaktiv endepunktutforsker': 'Interactive endpoint explorer',
  'Søk i hele API-et, inspiser parametere og JSON-skjemaer, kopier ferdig kode i cURL, TypeScript eller Python, eller test kall direkte fra nettleseren.':
    'Search the entire API, inspect parameters and JSON schemas, copy ready-to-run code in cURL, TypeScript, or Python, or test requests directly from the browser.',
  'Søk i endepunkter': 'Search endpoints',
  'Søk etter sti, metode, beskrivelse eller operationId (f.eks. faktura, bilag, mva) …':
    'Search by path, method, description, or operationId (e.g. faktura, bilag, mva) …',
  Område: 'Area',
  'Alle områder': 'All areas',
  Tilgangstype: 'Access type',
  'Alle tilgangstyper': 'All access types',
  'API-nøkkel (read/write/post)': 'API key (read/write/post)',
  'Åpen uten nøkkel': 'Public (no key required)',
  'Kun innlogget bruker': 'Signed-in user only',
  'Filtrer på HTTP-metode': 'Filter by HTTP method',
  'Filtrer på tag': 'Filter by tag',
  'Henter OpenAPI 3.1-spesifikasjonen …': 'Loading OpenAPI 3.1 specification …',
  Endepunkter: 'Endpoints',
  'Velg et endepunkt i listen til venstre for å se skjema, kodeeksempler og tester.':
    'Select an endpoint from the list on the left to view schemas, code snippets, and live testing.',
  'Maskinlesbare feil': 'Machine-readable errors',
  Feilkodekatalog: 'Error code catalog',
  'Hvert avslag fra API-et returnerer': 'Every rejection from the API returns',
  '. Programmet ditt bør alltid sjekke på': '. Your program should always check',
  'er norsk tekst for mennesker. Katalogen hentes direkte fra':
    'is human-readable Norwegian text. The catalog is loaded directly from',
  'Søk i feilkoder': 'Search error codes',
  'Filtrer på kode eller HTTP-status (f.eks. 409, idempotency, period_locked) …':
    'Filter by code or HTTP status (e.g. 409, idempotency, period_locked) …',
  'Verktøy og økosystem': 'Tools and ecosystem',
  'Generer ferdige klienter på sekunder': 'Generate ready-made clients in seconds',
  'TypeScript & Python fra OpenAPI 3.1': 'TypeScript & Python from OpenAPI 3.1',
  'Fordi alle': 'Because all',
  'endepunkter har korte, unike': 'endpoints have short, unique',
  '-navn, tydelige': ' names, clear',
  'og standard': 'and standard',
  '-skjemaer, fungerer OpenAPI-generatorer rett ut av boksen:':
    ' schemas, OpenAPI generators work right out of the box:',
  'Koble på KI-agenter eller din egen KI-motor': 'Connect AI agents or your own AI engine',
  'Gi din egen KI-assistent (Claude, ChatGPT, Codex eller lokal modell) lenken':
    'Give your own AI assistant (Claude, ChatGPT, Codex, or a local model) the link',
  'sammen med en engangsnøkkel (': 'along with a one-time key (',
  '), så leser den selv hvordan den kobler seg til og hvilke ferdigheter som finnes.':
    '), and it will discover how to connect and which skills are available on its own.',
  'Selvhosting av KI-modell': 'Self-hosting an AI model',
  'Åpne llms.txt': 'Open llms.txt',
  // Dynamic JS strings on /api/
  'Alle tags': 'All tags',
  Parametere: 'Parameters',
  Eksempelkode: 'Code example',
  'Kopier kode': 'Copy code',
  Svarkoder: 'Response codes',
  'Prøv kallet mot API-et': 'Try this request against the API',
  'Bearer-token (kun i minnet, lagres ikke)': 'Bearer token (in memory only, never saved)',
  'myntos_at_… eller myntos_ik_…': 'myntos_at_… or myntos_ik_…',
  'JSON-kropp': 'JSON body',
  '(tomt svar)': '(empty response)',
  'Kunne ikke nå API-et.': 'Could not reach the API.',
  'Feilkodekatalogen hentes live fra GET /api/v1/meta/errors.':
    'The error code catalog is loaded live from GET /api/v1/meta/errors.',
  'Nøkkel: read': 'Key: read',
  'Nøkkel: write': 'Key: write',
  'Nøkkel: write (forhåndsvisning)': 'Key: write (preview)',
  'Nøkkel: post': 'Key: post',
  'Nøkkel: post (krever godkjenning)': 'Key: post (requires approval)',

  // ============================================================================
  // /byraa/: Accounting practice controls, AML/KYC, GRFS, checklists & 2FA
  // ============================================================================
  'Byrå, hvitvasking og kvalitetskontroll | Myntos':
    'Practice controls, AML & quality control | Myntos',
  'Byrå og kvalitetskontroll': 'Practice & quality control',
  'Byrå, hvitvasking og kvalitetskontroll': 'Practice controls, AML & quality control',
  'Dokumenter kundetiltak etter hvitvaskingsloven, generer GRFS-oppdragsavtale som A4-PDF, følg opp kvalitetskontroll-sjekklister, kommenter bokførte bilag og styr 2FA-policy.':
    'Document customer due diligence under the Anti-Money Laundering Act, generate GRFS engagement letters as A4 PDFs, track quality control checklists, comment on posted vouchers, and manage 2FA policy.',
  'Henter byrådata …': 'Loading practice data …',
  'Arbeidsområder for byrå': 'Practice workspaces',
  'Hvitvasking (AML)': 'Anti-money laundering (AML)',
  'Oppdragsavtaler (GRFS)': 'Engagement letters (GRFS)',
  Kvalitetskontroll: 'Quality control',
  'Bilagskommentarer og 2FA': 'Voucher comments & 2FA',
  'Hvitvaskingskontroll (AML / KYC)': 'AML / KYC review',
  'Ikke gjennomført': 'Not completed',
  'Kundetiltak og risikovurdering etter hvitvaskingsloven §§ 9–18. Registrer identitetskontroll, reelle rettighetshavere, PEP- og sanksjonskontroll og neste gjennomgang.':
    'Customer due diligence and risk assessment under the Anti-Money Laundering Act §§ 9–18. Record ID verification, beneficial owners, PEP and sanctions screening, and the next review date.',
  Risikonivå: 'Risk level',
  'Lav risiko (kontroll hvert 3. år)': 'Low risk (review every 3 years)',
  'Middels risiko (kontroll hvert 2. år)': 'Medium risk (review every 2 years)',
  'Høy risiko (årlig forsterket kontroll)': 'High risk (annual enhanced review)',
  'Neste planlagte gjennomgang (valgfritt)': 'Next scheduled review (optional)',
  'La feltet stå tomt for automatisk frist etter valgt risikonivå.':
    'Leave blank to calculate the due date automatically from the selected risk level.',
  'Identitetskontroll og legitimasjon er bekreftet':
    'Identity check and ID documentation verified',
  'Reelle rettighetshavere er identifisert og bekreftet':
    'Beneficial owners identified and verified',
  'PEP-kontroll (politisk eksponert person) er gjennomført':
    'PEP screening (politically exposed person) completed',
  'PEP-treff registrert (utløser forsterkede kundetiltak)':
    'PEP match recorded (triggers enhanced due diligence)',
  'Sanksjonslistekontroll er gjennomført': 'Sanctions list screening completed',
  'Formål med kundeforholdet': 'Purpose of the client relationship',
  'F.eks. løpende bokføring, mva, lønn og årsoppgjør for norsk driftsselskap':
    'E.g. ongoing bookkeeping, VAT, payroll, and year-end for a Norwegian operating company',
  'Reelle rettighetshavere (eierandel og kontroll)':
    'Beneficial owners (ownership share and control)',
  'Risikovurdering og begrunnelse': 'Risk assessment and rationale',
  'Lagre hvitvaskingskontroll': 'Save AML review',
  'Registrerte kontroller': 'Recorded reviews',
  'Oppdragsavtale (GRFS)': 'Engagement letter (GRFS)',
  'Opprett en GRFS-kompatibel oppdragsavtale for klienten, registrer signering og last ned ferdig A4-PDF.':
    'Create a GRFS-compliant engagement letter for the client, record signing, and download a ready-to-print A4 PDF.',
  Regnskapsforetak: 'Accounting firm',
  'F.eks. Nordisk Regnskap AS': 'E.g. Nordic Accounting AS',
  'Org.nr. regnskapsforetak (9 siffer)': 'Accounting firm org. no. (9 digits)',
  'Oppdragsansvarlig regnskapsfører': 'Engagement lead accountant',
  'Signatar hos klient': 'Client signatory',
  'Daglig leder eller styreleder': 'Managing director or chair of the board',
  'Oppdragets omfang': 'Scope of engagement',
  'Løpende bokføring og avstemming': 'Ongoing bookkeeping and reconciliation',
  'Mva-oppgjør og mva-melding': 'VAT settlement and VAT returns',
  'Lønnskjøring og a-melding': 'Payroll runs and A-melding',
  'Årsoppgjør (skattemelding og årsregnskap)': 'Year-end (tax return and annual accounts)',
  'Økonomisk rådgivning': 'Financial advisory',
  'Fast månedspris eks. mva. (kr)': 'Fixed monthly fee excl. VAT (NOK)',
  'F.eks. 4500,00': 'E.g. 4500.00',
  'Timepris tilleggsarbeid eks. mva. (kr)': 'Hourly rate for additional work excl. VAT (NOK)',
  'F.eks. 1350,00': 'E.g. 1350.00',
  'Gjelder fra': 'Effective from',
  'Sendt til signering': 'Sent for signing',
  Signert: 'Signed',
  'Særlige vilkår og merknader (valgfritt)': 'Special terms and notes (optional)',
  'F.eks. frist for bilagslevering den 10. hver måned':
    'E.g. voucher submission deadline on the 10th of each month',
  'Opprett oppdragsavtale': 'Create engagement letter',
  'Lagrede oppdragsavtaler': 'Saved engagement letters',
  'Ingen oppdragsavtaler er registrert for dette selskapet ennå.':
    'No engagement letters have been recorded for this company yet.',
  'Kvalitetskontroll og sjekklister': 'Quality control & checklists',
  'Start en GRFS-sjekkliste fra norske startmaler (mva, lønn, månedsavslutning eller årsoppgjør) eller lag din egen, og huk av hvert kontrollpunkt.':
    'Start a GRFS checklist from Norwegian starter templates (VAT, payroll, month-end close, or year-end) or create your own, and check off each control item.',
  'Hurtigstart fra mal:': 'Quick-start from template:',
  '+ Mva-kontroll': '+ VAT review',
  '+ Lønnskontroll': '+ Payroll review',
  '+ Månedsavslutning': '+ Month-end close',
  '+ Årsoppgjør (GRFS)': '+ Year-end (GRFS)',
  'Type sjekkliste': 'Checklist type',
  'Månedsavslutning (startmal)': 'Month-end close (starter template)',
  'Mva-termin (startmal)': 'VAT period (starter template)',
  'Lønn og a-melding (startmal)': 'Payroll & A-melding (starter template)',
  'Årsoppgjør GRFS (startmal)': 'Year-end GRFS (starter template)',
  Egendefinert: 'Custom',
  'F.eks. 2026-T1, 2026-06 eller Årsoppgjør 2026': 'E.g. 2026-T1, 2026-06, or Year-end 2026',
  'Tittel (valgfritt ved bruk av startmal)': 'Title (optional when using a starter template)',
  'Fylles ut automatisk fra malen hvis tom': 'Filled automatically from the template if left blank',
  'Opprett sjekkliste': 'Create checklist',
  'Ingen sjekklister ennå': 'No checklists yet',
  'Ingen sjekklister er opprettet for dette selskapet ennå. Bruk hurtigstart-knappene over for å starte en kvalitetskontroll på sekunder.':
    'No checklists have been created for this company yet. Use the quick-start buttons above to launch a quality review in seconds.',
  Bilagskommentarer: 'Voucher comments',
  'Legg inn kontrollnotater eller spørsmål knyttet til et bokført bilag uten å endre hovedboken. Marker kommentarer som avklart når dokumentasjonen er på plass.':
    'Add review notes or questions tied to a posted voucher without altering the general ledger. Mark comments as resolved once documentation is in place.',
  'Vis bare uavklarte': 'Show unresolved only',
  'Velg bokført bilag': 'Select posted voucher',
  'Kommentar eller spørsmål til klient': 'Comment or question for the client',
  'F.eks. Mangler spesifisert kvittering for mva-fradrag':
    'E.g. Missing itemised receipt for VAT deduction',
  'Legg til bilagskommentar': 'Add voucher comment',
  'Ingen bilagskommentarer funnet for utvalget.': 'No voucher comments found for this filter.',
  'Pålagt tofaktorautentisering (2FA-policy)': 'Required two-factor authentication (2FA policy)',
  'Krev at medlemmer med tilgang til selskapets regnskap har aktivert TOTP-kode, passnøkkel (WebAuthn) eller BankID på kontoen sin.':
    'Require members with access to the company’s books to have a TOTP authenticator, passkey (WebAuthn), or BankID enabled on their account.',
  'Krev 2FA for regnskapsfører, revisor, administrator og eier':
    'Require 2FA for accountants, auditors, administrators, and owners',
  'Krev 2FA for alle medlemmer i selskapet': 'Require 2FA for all members in the company',
  'Lagre 2FA-policy': 'Save 2FA policy',
  'Administrer egne passnøkler og 2FA': 'Manage your own passkeys and 2FA',
  // Dynamic JS strings on /byraa/
  Ufullstendig: 'Incomplete',
  'Utløpt – krever ny kontroll': 'Expired – requires new review',
  'Forhøyet risiko / PEP': 'Elevated risk / PEP',
  'Godkjent og oppdatert': 'Approved and up to date',
  'Lav risiko': 'Low risk',
  'Middels risiko': 'Medium risk',
  'Høy risiko': 'High risk',
  'Mva-termin': 'VAT period',
  Månedsavslutning: 'Month-end close',
  Årsoppgjør: 'Year-end',
  'Ingen tidligere kontroll registrert.': 'No previous review recorded.',
  'Hvitvaskingskontrollen er slettet.': 'The AML review has been deleted.',
  'Kunne ikke slette kontrollen.': 'Could not delete the review.',
  'Hvitvaskingskontrollen er lagret.': 'The AML review has been saved.',
  'Kunne ikke lagre hvitvaskingskontrollen.': 'Could not save the AML review.',
  'Last ned PDF (A4)': 'Download PDF (A4)',
  'Lager PDF …': 'Generating PDF …',
  'Kunne ikke laste ned PDF.': 'Could not download PDF.',
  'Marker som signert': 'Mark as signed',
  'Oppdragsavtalen er markert som signert.': 'The engagement letter has been marked as signed.',
  'Kunne ikke oppdatere status.': 'Could not update status.',
  'Oppdragsavtalen er slettet.': 'The engagement letter has been deleted.',
  'Kunne ikke slette oppdragsavtalen.': 'Could not delete the engagement letter.',
  'Oppdragsavtalen er opprettet og klar for PDF-nedlasting.':
    'The engagement letter has been created and is ready for PDF download.',
  'Kunne ikke opprette oppdragsavtalen.': 'Could not create the engagement letter.',
  'Oppgi beløp i kroner med opptil to desimaler (for eksempel 4500,00).':
    'Enter an amount in NOK with up to two decimals (for example 4500.00).',
  'Legg til nytt kontrollpunkt …': 'Add new control item …',
  'Kunne ikke legge til punktet.': 'Could not add the item.',
  'Kunne ikke oppdatere sjekklistepunkt.': 'Could not update checklist item.',
  'Kunne ikke slette punktet.': 'Could not delete the item.',
  'Slett sjekkliste': 'Delete checklist',
  'Sjekklisten er slettet.': 'The checklist has been deleted.',
  'Kunne ikke slette sjekklisten.': 'Could not delete the checklist.',
  'Ny kvalitetskontroll-sjekkliste er opprettet fra mal.':
    'A new quality control checklist has been created from the template.',
  'Sjekklisten er opprettet.': 'The checklist has been created.',
  'Kunne ikke opprette sjekklisten.': 'Could not create the checklist.',
  'Ingen bokførte bilag ennå': 'No posted vouchers yet',
  Gjenåpne: 'Reopen',
  'Marker som avklart': 'Mark as resolved',
  'Kunne ikke oppdatere kommentaren.': 'Could not update the comment.',
  'Kunne ikke slette kommentaren.': 'Could not delete the comment.',
  'Kunne ikke laste bilagskommentarer.': 'Could not load voucher comments.',
  'Velg et bokført bilag først.': 'Select a posted voucher first.',
  'Skriv en kommentar før du lagrer.': 'Write a comment before saving.',
  'Bilagskommentaren er lagret.': 'The voucher comment has been saved.',
  'Kunne ikke lagre bilagskommentaren.': 'Could not save the voucher comment.',
  'Pålagt for alle': 'Required for everyone',
  'Pålagt for regnskapsførere og ledere': 'Required for accountants & managers',
  'Din konto mangler 2FA. Sett opp TOTP eller en passnøkkel under Din konto.':
    'Your account does not have 2FA enabled. Set up TOTP or a passkey under Your account.',
  'Din konto har ikke slått på 2FA ennå.': 'Your account does not have 2FA turned on yet.',
  '2FA-policy for selskapet er oppdatert.': 'Company 2FA policy has been updated.',
  'Kunne ikke lagre 2FA-policy.': 'Could not save 2FA policy.',
  'Kunne ikke hente byrådata for selskapet.': 'Could not load practice data for this company.',
  'Mangler eierkontroll': 'Missing beneficial owner check',
  'Mangler legitimasjon': 'Missing ID verification',
  passnøkkel: 'passkey',

  // ============================================================================
  // /drift/: Operator console
  // ============================================================================
  'Drift | Myntos': 'Operations | Myntos',
  Drift: 'Operations',
  'Statistikk, feil og tilbakemeldinger': 'Statistics, errors, and feedback',
  'For den som drifter Myntos. Siden åpnes med driftsnøkkelen, ikke med en vanlig innlogging.':
    'For the person operating Myntos. This page unlocks with the operator key, not a regular sign-in.',
  'Åpne med driftsnøkkelen': 'Unlock with the operator key',
  Driftsnøkkel: 'Operator key',
  'Nøkkelen lages på maskinen med': 'The key is generated on the server with',
  ', og bare sjekksummen av den står i': ', and only its checksum is stored in',
  '. Den huskes til du lukker fanen eller trykker «Lås».':
    '. It is remembered until you close the tab or click "Lock".',
  Lås: 'Lock',
  Statistikk: 'Statistics',
  'Samlede tall for hele installasjonen. Ingen selskapsnavn, organisasjonsnumre eller personer.':
    'Aggregate figures for the entire installation. No company names, organisation numbers, or individuals.',
  'Fakturaer utstedt': 'Invoices issued',
  'EHF sendt': 'EHFs sent',
  'EHF mottatt': 'EHFs received',
  'Selskaper over tid': 'Companies over time',
  Visning: 'View',
  'Hele perioden': 'All time',
  'Siste 90 dager': 'Last 90 days',
  'Siste 30 dager': 'Last 30 days',
  'Regnskap og innleveringer': 'Bookkeeping and filings',
  Innloggingsmetoder: 'Sign-in methods',
  'Aktive brukere etter innloggingsmetode. Bekreftet i Altinn betyr medlemskap i minst ett aktivt selskap bekreftet i Altinn.':
    'Active users by sign-in method. Verified in Altinn means membership in at least one active company verified in Altinn.',
  'Bekreftet i Altinn': 'Verified in Altinn',
  'Andel bekreftet': 'Verified share',
  'Totalt (unike brukere)': 'Total (unique users)',
  'Ingen brukere ennå': 'No users yet',
  Vindu: 'Window',
  Kjøringer: 'Runs',
  'Feil på serveren': 'Server errors',
  'Feil i drift': 'Runtime errors',
  'Alle kilder': 'All sources',
  Server: 'Server',
  Nettleser: 'Browser',
  'Nettleser (myntos.no)': 'Browser (myntos.no)',
  'Nettleser (timelister)': 'Browser (timelister)',
  'Nettleser (ansatt)': 'Browser (ansatt)',
  'Ukjent side': 'Unknown page',
  Løste: 'Resolved',
  'Lagret uten data: typen, koden som feilet og ruten som mal, aldri meldingen, verdiene, adressen eller hvem det gjaldt. Hele linjen står i journalen på maskinen, og kommandoen under hver feil finner den.':
    'Stored without data: the exception type, the failing code, and the route template, never the message, values, address, or who was affected. The full line is in the server journal, and the command under each error locates it.',
  'Lagret uten data: typen, koden som feilet og ruten eller siden som mal, aldri meldingen, verdiene, adressen eller hvem det gjaldt. For serverfeil står hele linjen i journalen på maskinen, og kommandoen under hver feil finner den.':
    'Stored without data: the exception type, the failing code, and the route or page template, never the message, values, address, or who was affected. For server errors, the full line is in the server journal and the command under each error locates it.',
  'Ingen feil her.': 'No errors here.',
  Tilbakemeldinger: 'Feedback',
  'Ikke lest ennå': 'Unread',
  Lest: 'Read',
  'Blir ikke gjort': 'Declined',
  'Avsenderen ser statusen med referansen sin. Tilbakemeldinger publiseres aldri offentlig. Har avsenderen lagt igjen e-postadressen sin, kan du sende en takk herfra. Sletting gjøres på maskinen, for eksempel':
    'The sender sees the status using their reference. Feedback is never published publicly. If the sender left their email address, you can send a thank-you from here. Deleting is done on the server, for example',
  'Ingen tilbakemeldinger her.': 'No feedback here.',
  'Alle tilbakemeldinger er merket som ferdig.': 'All feedback items are marked as done.',
  'Spørsmål til KI': 'AI questions',
  Flate: 'Surface',
  'Alle flater': 'All surfaces',
  Forside: 'Front page',
  'KI-chat': 'AI chat',
  Faktura: 'Invoice',
  Bilag: 'Voucher',
  Timelister: 'Timesheets',
  'Søk i spørsmål …': 'Search questions …',
  'Anonyme og maskerte spørsmål fra alle KI-flater i Myntos, uten kobling til selskap eller bruker. Navn, e-post, orgnr, kontonummer, telefonnummer og beløp fjernes før lagring, og spørsmålene slettes automatisk etter 30 dager.':
    'Anonymous, redacted questions from every AI surface in Myntos, with no link to any company or user. Names, emails, organisation numbers, account numbers, phone numbers, and amounts are removed before storage, and questions are deleted automatically after 30 days.',
  'Anonyme og maskerte spørsmål, svar fra KI, brukte skills og tidligere meldinger i samme samtale fra alle KI-flater i Myntos, uten kobling til selskap, bruker eller tråd-ID. Navn, e-post, orgnr, kontonummer, telefonnummer og beløp fjernes før lagring, og loggen slettes automatisk etter 30 dager.':
    'Anonymous, redacted questions, AI answers, skills used, and earlier messages in the same conversation across all AI surfaces in Myntos, with no link to any company, user, or thread ID. Names, emails, organisation numbers, account numbers, phone numbers, and amounts are removed before storage, and the log is deleted automatically after 30 days.',
  'Ingen KI-spørsmål her ennå.': 'No AI questions here yet.',
  'Fikk ikke hentet KI-spørsmålene.': 'Could not load AI questions.',
  Direktesvar: 'Inline answer',
  Navigering: 'Navigation',
  Fakturafyll: 'Invoice prefill',
  Tilbudsfyll: 'Quote prefill',
  'Manuelt bilag': 'Manual voucher',
  Besvart: 'Answered',
  Diagram: 'Chart',
  Handlingsforslag: 'Action proposal',
  Fakturautkast: 'Invoice draft',
  Bilagsforklaring: 'Voucher note',
  Oppfølging: 'Follow-up',
  'Uten KI': 'Without AI',
  Maskert: 'Redacted',
  // Dynamic JS strings on /drift/
  'Nøkkelen stemmer ikke med sjekksummen i .env.': 'The key does not match the checksum in .env.',
  'Åpner …': 'Unlocking …',
  'Fikk ikke hentet statistikken.': 'Could not load statistics.',
  'Fikk ikke hentet feilene.': 'Could not load server errors.',
  'Fikk ikke hentet tilbakemeldingene.': 'Could not load feedback.',
  'Fikk ikke endret statusen.': 'Could not update status.',
  Rute: 'Route',
  'I bakgrunnen, ikke en forespørsel': 'In the background, not a request',
  Logget: 'Logged',
  Der: 'Location',
  'Utløst av': 'Caused by',
  Først: 'First seen',
  'Kopiert.': 'Copied.',
  'Merk som løst': 'Mark as resolved',
  'Åpne igjen': 'Reopen',
  Side: 'Page',
  Kontakt: 'Contact',
  Svar: 'Reply',
  'Kopier e-post': 'Copy email',
  'E-postadressen er kopiert.': 'Email address copied.',
  'Klarte ikke å kopiere e-postadressen.': 'Could not copy the email address.',
  'E-post til avsenderen': 'Email to the sender',
  'Melding til avsenderen': 'Message to the sender',
  'Skriv en kort melding …': 'Write a short message …',
  'Fyll inn takkemelding': 'Fill in a thank-you',
  'Send og merk som ferdig': 'Send and mark as done',
  'Send e-post': 'Send email',
  'Skriv en melding før du sender e-post.': 'Write a message before sending an email.',
  'Fikk ikke sendt e-posten.': 'Could not send the email.',
  // Why a thank-you did not go, as the API words it (`error` in the answer).
  'E-post er ikke satt opp på serveren.': 'Email is not set up on the server.',
  'En e-post til denne adressen ble nettopp sendt. Vent litt før du prøver igjen.':
    'An email was just sent to this address. Wait a moment before trying again.',
  'E-postadressen har tidligere blitt avvist av mottakerens e-postserver.':
    "This email address was previously rejected by the recipient's mail server.",
  'E-postadressen ser ikke ut til å kunne motta e-post.':
    'This email address does not appear to be able to receive email.',
  'For mange e-poster ble sendt på kort tid. Vent litt og prøv igjen.':
    'Too many emails were sent in a short time. Wait a moment and try again.',
  'Kunne ikke sende e-posten akkurat nå. Prøv igjen eller kopier e-postadressen.':
    'Could not send the email right now. Try again or copy the email address.',
  'Lim inn driftsnøkkelen.': 'Paste the operator key.',
  'Dette er sjekksummen fra .env. Siden trenger selve nøkkelen, den som begynner med myntos_op_.':
    'This is the checksum from .env. The page needs the actual key, the one starting with myntos_op_.',
  'En driftsnøkkel begynner med myntos_op_.': 'An operator key starts with myntos_op_.',
  Løst: 'Resolved',
  Person: 'Person',
  'KI-agent': 'AI agent',
  'Logget uten unntak': 'Logged without exception',
  '1 gang': '1 time',
  'Ingen betalte': 'None paid',
  'Ingen feil': 'No errors',
  'Ingen selskaper ennå': 'No companies yet',
  'Ingen endring siste 30 dager': 'No change in the last 30 days',
  'Førte bilag': 'Posted vouchers',
  'Arkiverte vedlegg': 'Archived attachments',
  'Mva-meldinger levert': 'VAT returns submitted',
  'Skattemeldinger levert': 'Tax returns submitted',
  Aksjonærregisteroppgaver: 'Shareholder register filings',
  'Årsregnskap levert': 'Annual accounts submitted',
  'Siste 24 timer': 'Last 24 hours',
  'Siste 7 dager': 'Last 7 days',
  'Tokens rapportert (totalt)': 'Tokens reported (total)',
  'Tokens belastet KI-plan': 'Tokens billed to AI plan',
  'Lagrede rapporter': 'Saved reports',
  'Utelatte avsnitt i dype rapporter': 'Omitted sections in deep reports',
  'Feil etter feilkode': 'Errors by error code',
  'Aktive selskaper': 'Active companies',
  'Nye selskaper': 'New companies',
  'Nye selskaper per dag': 'New companies per day',
  'Nye selskaper per uke': 'New companies per week',
  'Nye selskaper per måned': 'New companies per month',

  // ============================================================================
  // /godkjenning/: AI agent & integration approvals
  // ============================================================================
  'Se over og godkjenn forslag fra KI-agenter eller integrasjoner før noe bokføres. Rettigheter styres under':
    'Review and approve requests from AI agents or integrations before anything is posted. Permissions are managed under',
  'Innstillinger → Tilgang': 'Settings → Access',
  'Henter godkjenninger …': 'Loading approvals …',
  'Venter på deg': 'Waiting for you',
  'Ingenting venter på godkjenning. Når en agent med «Spør meg først» ber om noe, står det her.':
    'Nothing is waiting for approval. When an agent set to "Ask me first" requests an action, it appears here.',
  Avgjort: 'Decided',
  // Dynamic JS strings on /godkjenning/
  'Det som blir sendt': 'What will be sent',
  'Filen er ikke lagret her lenger.': 'This file is no longer stored here.',
  Gjelder: 'Applies to',
  'Agentens forklaring:': 'Agent’s explanation:',
  'Utfører …': 'Executing …',
  'Det ble ikke utført.': 'It was not executed.',
  'Hvorfor? (valgfritt, agenten får lese det)': 'Why? (optional, the agent can read this)',
  'Avvis forespørselen': 'Decline request',
  'Den ble ikke avvist.': 'It could not be declined.',
  'Vi fikk ikke hentet forespørslene.': 'Could not load approval requests.',
  'din nøkkel': 'your key',
  'Kjøres nå': 'Running now',
  Utført: 'Done',
  'Utført.': 'Done.',
  'Avvist av Myntos': 'Rejected by Myntos',
  Avvist: 'Declined',
  'Trukket tilbake av agenten': 'Withdrawn by the agent',
  'Gikk ut uten svar': 'Expired without reply',
  'Nøkkelen er stoppet': 'Key stopped',
  'Gå til skattemeldingen': 'Go to tax return',
  'Gå til MVA-siden': 'Go to VAT page',
  'Når du godkjenner, sendes dette til Skatteetaten med din egen ID-porten-innlogging, som om du trykket på knappen selv.':
    'When you approve, this is submitted to Skatteetaten using your own ID-porten sign-in, just as if you clicked the button yourself.',
  'Når du godkjenner, sendes dette ut av Myntos, og det kan ikke hentes tilbake.':
    'When you approve, this is sent out of Myntos and cannot be recalled.',
  'Når du godkjenner, får nøkkelen tilgang til bankopplysninger fra PSD2 (Open Banking) for denne forespørselen.':
    'When you approve, the key gets access to PSD2 (Open Banking) bank details for this request.',
  'PSD2-bankopplysninger': 'PSD2 bank details',
  'Godkjenn og tillat fremover': 'Approve and allow for the future',
  'Er du sikker på at du vil gi direkte banktilgang?':
    'Are you sure you want to grant direct bank access?',
  'Nøkkel:': 'Key:',
  'Dette vil gi KI-agenten direkte tilgang til bankhistorikken og PSD2-bankopplysningene dine inntil du slår det av selv. Agenten kan da hente bankdetaljer automatisk uten ny godkjenning.':
    'This will give the AI agent direct access to your banking history and PSD2 bank details until you turn it off yourself. The agent will be able to fetch bank details automatically without new approval.',
  'Du kan når som helst slå av banktilgangen igjen under Innstillinger → Tilgang.':
    'You can turn off bank access again at any time under Settings → Access.',
  'Ja, gi direkte banktilgang': 'Yes, grant direct bank access',
  'Administrer tilgang': 'Manage access',
  'Utført. Direkte PSD2-banktilgang er nå slått på for nøkkelen inntil du slår den av under Innstillinger → Tilgang.':
    'Done. Direct PSD2 bank access is now enabled for this key until you turn it off under Settings → Access.',
  'Utført. Direkte lesetilgang til e-post i Innboks er nå slått på for nøkkelen inntil du slår den av under Innstillinger → Tilgang.':
    'Done. Direct Inbox email read access is now enabled for this key until you turn it off under Settings → Access.',
  'E-postmottak (Innboks)': 'Email inbox (Inbox)',
  'Når du godkjenner, får nøkkelen lese e-poster, vedlegg og søppelpost i Innboks for denne forespørselen. E-post fra eksterne avsendere kan inneholde upålitelig tekst.':
    'When you approve, the key can read emails, attachments, and spam in Inbox for this request. Emails from external senders may contain untrusted text.',
  'Se Bankkobling (PSD2)': 'View Bank connection (PSD2)',
  'Se Betalinger': 'View Payments',
  'Se Likviditetsprognose': 'View Cash flow forecast',
  'Dette kan ikke angres når det er gjort, bare rettes med en ny postering.':
    'Once done, this cannot be undone, only corrected with a new journal entry.',
  'Myntos avviste det.': 'Myntos rejected it.',
  'Den ble startet, men vi vet ikke om den ble fullført. Sjekk regnskapet før du ber om den igjen.':
    'It was started, but we do not know whether it completed. Check the books before requesting it again.',

  // ============================================================================
  // /klienter/: Accountant & auditor client overview
  // ============================================================================
  'Regnskapsfører og revisor': 'Accountant and auditor',
  'Samlet oversikt over alle selskaper du har tilgang til i Myntos, med neste frist, ubokførte mottatte bilag, åpne poster og periodelås.':
    'Combined overview of all companies you have access to in Myntos, including next deadline, unposted incoming documents, open items, and period locks.',
  'Henter klientoversikten …': 'Loading client overview …',
  Oppsummering: 'Summary',
  'Antall selskaper': 'Companies',
  'Forfalte frister': 'Overdue deadlines',
  'Ubokførte mottatte bilag': 'Unposted incoming documents',
  'Ikke-verifiserte selskaper': 'Unverified companies',
  'Søk og filtrering': 'Search and filtering',
  'Søk etter selskap eller organisasjonsnummer': 'Search by company or organisation number',
  'Søk på navn, orgnr, selskapsform eller rolle …':
    'Search by name, org. no., company type, or role …',
  Sortering: 'Sort by',
  'Haster mest': 'Most urgent',
  'Navn (A til Å)': 'Name (A to Z)',
  'Flest forfalte frister': 'Most overdue deadlines',
  'Flest ubokførte bilag': 'Most unposted documents',
  'Nyeste bilag': 'Latest voucher',
  Hurtigfiltre: 'Quick filters',
  'Ubokførte bilag': 'Unposted documents',
  'Revisor-tilgang': 'Auditor access',
  'Selskaper du har tilgang til': 'Companies you have access to',
  'Neste frist': 'Next deadline',
  'Åpne poster': 'Open items',
  'Siste bilag og lås': 'Latest voucher & lock',
  'Ingen selskaper matcher filteret.': 'No companies match this filter.',
  'Du har ingen selskaper i Myntos ennå.': 'You do not have any companies in Myntos yet.',
  'Sett opp første selskap': 'Set up your first company',
  'Hent klienter fra Altinn': 'Import clients from Altinn',
  'Hent klienter som er delegert til deg i Altinn 3 (klientdelegering), og opprett manglende selskaper i Myntos med ferdig utfylt organisasjonsnummer.':
    'Fetch clients delegated to you in Altinn 3 (client delegation), and create missing companies in Myntos with their organisation number pre-filled.',
  'Logg inn med ID-porten på nytt': 'Sign in with ID-porten again',
  'Innlogging med ID-porten er ikke slått på i denne Myntos-installasjonen, så klientlisten fra Altinn kan ikke hentes her.':
    'ID-porten sign-in is not enabled in this Myntos installation, so the client list from Altinn cannot be fetched here.',
  'Klient i Altinn': 'Client in Altinn',
  'Delegert tilgang': 'Delegated access',
  'Status i Myntos': 'Status in Myntos',
  'Altinn returnerte ingen delegerte klientorganisasjoner for innloggingen din.':
    'Altinn returned no delegated client organisations for your sign-in.',
  // Dynamic JS strings on /klienter/
  'Fant ikke selskapet på kontoen din. Last siden på nytt.':
    'Could not find the company on your account. Please reload the page.',
  '0 selskaper': '0 companies',
  '1 selskap': '1 company',
  'Systembruker klar': 'System user ready',
  'Ingen kommende frister': 'No upcoming deadlines',
  'Over fristen': 'Overdue',
  Byrå: 'Practice',
  'Delegert klient': 'Delegated client',
  'Allerede i Myntos': 'Already in Myntos',
  'Ikke i Myntos ennå': 'Not in Myntos yet',
  'Opprett i Myntos': 'Create in Myntos',
  'Be eier sette opp selskapet': 'Ask an owner to set up the company',
  'Henter delegerte klienter fra Altinn …': 'Fetching delegated clients from Altinn …',
  'ID-porten-innloggingen er utløpt eller mangler. Logg inn med ID-porten for å hente klienter.':
    'Your ID-porten session has expired or is missing. Sign in with ID-porten to fetch clients.',
  'Klarte ikke å hente klienter fra Altinn akkurat nå.':
    'Could not fetch clients from Altinn right now.',
  'Klarte ikke å hente klientoversikten. Prøv igjen om litt.':
    'Could not load the client overview. Please try again shortly.',
  'Ingen åpne': 'None open',
  'Ansatt (kun timelister & ansattportal)': 'Employee (timesheets & employee portal only)',
  'Lås: Ingen': 'Lock: None',
  // /klienter/#api-nokler: Collapsed multi-client API keys management
  'API-nøkler på tvers av klienter': 'API keys across clients',
  'For regnskapskontorer og utviklere: se OAuth- og API-nøkler samlet, eller opprett og stopp selskapsbundne nøkler for flere klienter samtidig. Hver nøkkel gjelder fortsatt bare ett selskap av sikkerhetshensyn.':
    'For accounting firms and developers: view OAuth and API keys together, or create and stop company-scoped keys across multiple clients at once. Each key remains locked to one company for security.',
  'Administrer API-nøkler': 'Manage API keys',
  'Bygger du en egen app med innlogging? Bruk helst':
    'Building your own app with sign-in? Preferably use',
  '(en klient, en token-tabell per': '(one client, one token table per',
  '). Her ser du både OAuth-nøkler og manuelle nøkler samlet, og kan opprette engangsnøkler for skript og integrasjoner i ett steg.':
    '). Here you can view both OAuth keys and manual keys together, and create one-time connection keys for scripts and integrations in one step.',
  'Se API-dokumentasjonen': 'View API documentation',
  'Kontoen din logger inn med BankID og kan ikke opprette nye API-nøkler ennå. Du kan fortsatt se oversikten over selskaper og eventuelle nøkler her.':
    'Your account signs in with BankID and cannot create new API keys yet. You can still inspect your companies and any existing keys here.',
  'Henter API-nøkler …': 'Loading API keys …',
  'Søk etter selskap, org.nr. eller nøkkelnavn': 'Search by company, org. no., or key name',
  'Søk på selskap, org.nr. eller nøkkel …': 'Search by company, org. no., or key …',
  'Opprett nøkler for valgte': 'Create keys for selected',
  'Filter for API-nøkler': 'API key filter',
  'Aktive nøkler': 'Active keys',
  'Nøkler av': 'Keys off',
  'Stopp samlet etter navn:': 'Stop all by key name:',
  'Bekreft stopp': 'Confirm stop',
  'Velg alle synlige valgbare selskaper': 'Select all visible eligible companies',
  'Selskap og API-tilgang': 'Company and API access',
  Nøkler: 'Keys',
  'Opprett API-nøkler for valgte klienter': 'Create API keys for selected clients',
  'Hver nøkkel gjelder bare sitt ene selskap, og kan lese regnskapet og utføre det du velger under, med din tilgang i selskapet.':
    'Each key applies strictly to its single company and can read the books and perform what you allow below, within your role in that company.',
  'Hvis nøkkelen brukes av en ekstern KI-modell (som ChatGPT eller Claude), bestemmer modellen selv hvor data sendes. Valget og personvernansvaret ligger hos selskapet.':
    'If a key is used by an external AI model (such as ChatGPT or Claude), that model decides where data is sent. That choice and privacy responsibility rest with the company.',
  'Alt som sendes ut av Myntos (som mva-melding og skattemelding) venter alltid på godkjenning, og ingen nøkkel kan flytte penger, endre kontonummer eller styre tilgang.':
    'Anything sent outside Myntos (such as VAT and tax filings) always waits for approval, and no key can move money, change bank account numbers, or manage access.',
  'Jeg har lest dette og vil slå på API-nøkler for de valgte selskapene.':
    'I have read this and want to enable API keys for the selected companies.',
  'Navn på nøklene': 'Name for the keys',
  'F.eks. Byrå-API eller Regnskapskontor-synk': 'e.g. Bureau API or Accounting sync',
  'Samme navn brukes på hver selskapsbundne nøkkel slik at du lett kjenner den igjen og kan stoppe den samlet senere. Navnet vises ved bilag nøkkelen fører.':
    'The same name is given to each company-scoped key so you can recognize it easily and stop all of them together later. The name is recorded on vouchers posted with the key.',
  'Hva skal nøklene få gjøre?': 'What should the keys be allowed to do?',
  'Ser regnskapet og antall i Innboks. PSD2-bankdetaljer og e-postinnhold i Innboks krever egen godkjenning per selskap.':
    'Reads the books and Inbox counts. PSD2 bank details and Inbox email contents require separate per-company approval.',
  'Venter alltid på din godkjenning med ID-porten i det enkelte selskapet.':
    'Always waits for your approval with ID-porten inside each individual company.',
  'Opprett nøkler': 'Create keys',
  'Nøklene vises bare denne ene gangen.': 'The keys are shown only this once.',
  'Hver nøkkel er låst til sitt selskap, virker en gang og må byttes inn mot tilgangs- og fornyelsestoken innen 24 timer. Slett eventuelle nedlastede JSON-filer etter at nøklene er byttet inn.':
    'Each key is locked to its single company, works once, and must be exchanged for access and refresh tokens within 24 hours. Delete any downloaded JSON files after exchanging the keys.',
  'Last ned JSON': 'Download JSON',
  'Slik bytter du inn hver tilkoblingsnøkkel i skriptet ditt':
    'How to exchange each connection key in your script',
  'OAuth 2.1': 'OAuth 2.1',
  'Manage API keys across multiple clients': 'Manage API keys across multiple clients',

  // ============================================================================
  // /nytt-selskap/: New company setup wizard
  // ============================================================================
  'Sett opp regnskapet | Myntos': 'Set up your books | Myntos',
  'Nytt selskap': 'New company',
  'Sett opp regnskapet': 'Set up your books',
  'Vi henter det vi kan fra Enhetsregisteret og Altinn, så du slipper å skrive inn det som allerede står registrert.':
    'We fetch what we can from Brønnøysundregistrene (Enhetsregisteret) and Altinn so you do not have to retype what is already registered.',
  Regnskapet: 'Books',
  'Henter oppsett …': 'Loading setup …',
  'Selskapene dine i Altinn': 'Your companies in Altinn',
  'Logg inn med ID-porten, så henter vi selskapene du har rettigheter for. Da slipper du å skrive inn organisasjonsnummeret, og du kan ikke skrive det feil.':
    'Sign in with ID-porten and we will fetch the companies you are authorised to act for. That way you do not have to type the organisation number and cannot mistype it.',
  'Hent selskapene mine': 'Fetch my companies',
  'Skriv inn organisasjonsnummeret': 'Enter the organisation number',
  'Vi henter navnet fra Enhetsregisteret.': 'We look up the name from Enhetsregisteret.',
  'Navn på selskapet': 'Company name',
  'Nordmann Consulting AS': 'Example Consulting AS',
  'Navnet som står registrert. Det er dette som må stå på fakturaene.':
    'The registered legal name. This is what must appear on your invoices.',
  'Selskapet er slettet fra Enhetsregisteret. Du kan likevel sette opp regnskapet for å levere den siste skattemeldingen: før året, avslutt regnskapet på selskapets siste dag under Årsavslutning, og send skattemeldingen som forhåndsfastsetting.':
    'This company has been struck off Enhetsregisteret. You can still set up the books to submit the final tax return: record the year, close the books on the company’s final day under Year-end closing, and submit the tax return as an advance assessment (forhåndsfastsetting).',
  'Litt om regnskapet': 'About the books',
  'Første regnskapsår i Myntos': 'First financial year in Myntos',
  'Velg første år du skal føre i Myntos (for eksempel i fjor hvis fjoråret ikke er avsluttet). Kan endres senere under Innstillinger for selskapet → Selskapet.':
    'Choose the first year you will keep books in Myntos (for example, last year if last year’s accounts are not closed yet). Can be adjusted later under Company settings → Company.',
  'Kontonummer (valgfritt)': 'Bank account number (optional)',
  'Kontoen fakturaene skal betales til. Kan fylles ut senere, men en faktura kan ikke utstedes før den er på plass. Flere kontoer legges inn under Innstillinger for selskapet → Selskapet.':
    'The bank account invoices should be paid into. Can be added later, but no invoice can be issued until one is set. Additional accounts can be added under Company settings → Company.',
  'E-faktura (EHF)': 'E-invoicing (EHF)',
  'Fra 1. januar 2027 skal fakturaer til andre bedrifter sendes som e-faktura (EHF). Med mottak slått på kommer også leverandørfakturaer rett inn under Innboks i Myntos.':
    'From 1 January 2027, invoices to other businesses must be sent as e-invoices (EHF). With receiving turned on, supplier invoices also arrive straight in Inbox in Myntos.',
  'Aktiver e-faktura (EHF) for selskapet': 'Activate e-invoicing (EHF) for the company',
  'Ta også imot leverandørfakturaer som e-faktura (EHF) i Myntos':
    'Also receive supplier invoices as e-invoices (EHF) in Myntos',
  'Du kan aktivere e-faktura senere under Innstillinger for selskapet → Tilkoblinger → E-faktura.':
    'You can activate e-invoicing later under Company settings → Connections → E-invoicing.',
  'Selskapet bekreftes i Altinn og e-faktura aktiveres med en gang. Du kan slå av mottak når som helst under Innstillinger for selskapet → Tilkoblinger → E-faktura.':
    'The company will be verified in Altinn and e-invoicing activated right away. You can turn off receiving at any time under Company settings → Connections → E-invoicing.',
  'Du bekrefter eierskapet med ID-porten i neste steg, så aktiveres e-faktura automatisk.':
    'You will verify ownership with ID-porten in the next step, and e-invoicing will be activated automatically.',
  'Bekreft selskapet og aktiver e-faktura (EHF)': 'Verify the company and activate e-invoicing (EHF)',
  'Slå på mottak av e-faktura (EHF)': 'Turn on receiving e-invoices (EHF)',
  'Sending av e-faktura er allerede aktivert. Når mottak er slått av i det forrige regnskapsprogrammet, trykker du her for å motta leverandørfakturaer rett i Myntos.':
    'E-invoice sending is already active. Once receiving is switched off in your previous accounting program, press here to receive supplier invoices directly in Myntos.',
  'Bekreft eierskapet med ID-porten, så aktiverer vi e-faktura (EHF) i samme steg. Fra 1. januar 2027 skal fakturaer til andre bedrifter sendes som e-faktura, og med mottak på kommer leverandørfakturaer rett inn under Innboks.':
    'Verify ownership with ID-porten and we will activate e-invoicing (EHF) in the same step. From 1 January 2027, invoices to other businesses must be sent as e-invoices, and with receiving on, supplier invoices arrive straight in Inbox.',
  'Selskapet er bekreftet i Altinn. Trykk under for å aktivere e-faktura (EHF) nå.':
    'The company is verified in Altinn. Press below to activate e-invoicing (EHF) now.',
  'Eierskapet er bekreftet i Altinn. Aktiverer e-faktura …':
    'Ownership is verified in Altinn. Activating e-invoicing …',
  'Kontoplanen, mva-kodene og regnskapsåret er på plass. Du kan begynne å føre med en gang.':
    'The chart of accounts, VAT codes, and financial year are in place. You can start bookkeeping right away.',
  'Eierskapet er ikke bekreftet. Det kan gjøres her eller senere under «Innstillinger for selskapet».':
    'Ownership has not been verified. You can do it here or later under "Company settings".',
  'E-faktura ble ikke aktivert automatisk. Du kan prøve igjen under.':
    'E-invoicing could not be activated automatically. You can try again below.',
  'E-faktura ble ikke aktivert automatisk. Prøv igjen under.':
    'E-invoicing could not be activated automatically. Please try again below.',
  'Vi fikk ikke aktivert e-faktura akkurat nå. Prøv igjen.':
    'Could not activate e-invoicing right now. Please try again.',
  'Vi fikk ikke fullført oppsettet for e-faktura. Prøv igjen.':
    'Could not complete e-invoicing setup. Please try again.',
  'Setter opp regnskapet …': 'Setting up your books …',
  'Kontoplanen, mva-kodene og regnskapsåret legges inn. Det tar noen sekunder.':
    'Setting up the chart of accounts, VAT codes, and financial year. This takes a few seconds.',
  'Regnskapet er satt opp': 'Your books are ready',
  'Hva vil du gjøre nå?': 'What would you like to do next?',
  'Åpne oversikten': 'Open overview',
  'Inviter kollega eller regnskapsfører (valgfritt)':
    'Invite a colleague or accountant (optional)',
  'Vi sender en e-post med en lenke inn i regnskapet. Invitasjonen gjelder bare adressen du skriver inn, så en videresendt lenke er ikke en billett inn.':
    'We send an email with a link into the books. The invitation only applies to the address you enter, so forwarding the link does not grant access.',
  'Tilbud og ordre: kan lage og sende tilbud og ordrebekreftelser, kunder og produkter (intet innsyn i regnskap eller faktura)':
    'Quotes & orders: can create and send quotes and order confirmations, customers, and products (no access to accounting or invoicing)',
  'Salg og faktura: kan lage og sende fakturaer, kreditnotaer, purringer, faste fakturaer, tilbud, kunder og produkter (intet innsyn i regnskapet)':
    'Sales & invoicing: can create and send invoices, credit notes, reminders, recurring invoices, quotes, customers, and products (no access to the rest of the books)',
  'Regnskapsfører: full regnskapstilgang inkl. kontoplan og årsavslutning (kan ikke styre selskap eller medlemmer)':
    'External accountant: full bookkeeping access incl. chart of accounts and year-end closing (cannot manage company settings or members)',
  'Revisor: kan gjennomgå regnskapet (inkl. lønn og sykefravær), eksportere SAF-T og lese hendelsesloggen, men ikke endre noe':
    'Auditor: can review the books (incl. payroll and sick leave), export SAF-T, and read the event log, but cannot make changes',
  'Leser: ser regnskapet, inkludert lønn og sykefravær, kan ikke endre noe':
    'Viewer: can view the books, including payroll and sick leave, cannot make changes',
  'Medlem: kan føre bilag og lage fakturaer': 'Member: can post vouchers and create invoices',
  'Administrator: kan også styre selskaper og medlemmer':
    'Administrator: can also manage companies and members',
  'Eier: kan alt, også abonnementet': 'Owner: full access, including the subscription',
  'Send invitasjon': 'Send invitation',
  'Åpne regnskapet': 'Open the books',
  // Dynamic JS strings on /nytt-selskap/
  'Slår opp i Enhetsregisteret …': 'Looking up in Enhetsregisteret …',
  'Vi fikk ikke slått opp nummeret. Du kan skrive navnet selv.':
    'Could not look up the number. You can enter the name yourself.',
  Slettet: 'Deleted',
  'Allerede satt opp': 'Already set up',
  'Allerede tilgang': 'Already have access',
  'Sett opp eget': 'Set up own books',
  'Registrert av en annen': 'Registered by someone else',
  'Henter selskapene fra Altinn …': 'Fetching companies from Altinn …',
  'Altinn har ingen selskaper registrert på deg. Du kan skrive inn nummeret selv.':
    'Altinn has no companies registered to you. You can enter the number yourself.',
  'Innloggingen i ID-porten har gått ut. Logg inn på nytt.':
    'Your ID-porten session has expired. Please sign in again.',
  'Vi fikk ikke hentet selskapene fra Altinn. Du kan skrive inn nummeret selv.':
    'Could not fetch your companies from Altinn. You can enter the number yourself.',
  'Selskapene du har rettigheter for i Altinn. Velg ett, så fyller vi ut resten.':
    'Companies you have rights for in Altinn. Pick one and we will fill in the rest.',
  'Eller skriv inn organisasjonsnummeret selv': 'Or enter the organisation number yourself',
  'Et organisasjonsnummer er ni siffer.': 'An organisation number has nine digits.',
  'Eierskapet er ikke bekreftet. Det kan gjøres senere under «Innstillinger for selskapet».':
    'Ownership has not been verified. You can do this later under "Company settings".',
  'Eierskapet er bekreftet i Altinn.': 'Ownership has been verified in Altinn.',
  'Vi fikk ikke satt opp regnskapet.': 'Could not set up the books.',
  'E-post sendt. Kommer den ikke fram, send lenken selv:':
    'Email sent. If it does not arrive, send the link yourself:',
  'Vi fikk ikke sendt e-posten. Send lenken selv:':
    'We could not send the email. Send the link yourself:',
  'Invitasjonen ble ikke opprettet.': 'The invitation could not be created.',
  'Du kan ikke sette opp nye regnskap på denne kontoen. Er du invitert inn i et selskap, er det bare det selskapet du har tilgang til.':
    'You cannot set up new books on this account. If you were invited to a company, you only have access to that company.',

  // ============================================================================
  // /organisasjon/: Company settings, members, keys, Altinn, EHF, AI, sharing
  // ============================================================================
  'Selskapet | Myntos': 'Company settings | Myntos',
  'Selskapet ditt er ikke bekreftet hos oss': 'Your company is not yet verified with us',
  'Logg inn med ID-porten for å bekrefte rollen din i selskapet. Innloggingen sjekker bare hvilke selskaper du kan opptre for i Altinn. Regnskapet virker som før i mellomtiden.':
    'Sign in with ID-porten to verify your role in the company. This login only checks which companies you can represent in Altinn. The books continue to work normally in the meantime.',
  'Bekreft selskapet': 'Verify company',
  'Henter selskapsinnstillinger …': 'Loading company settings …',
  'Seksjoner for selskapet': 'Company settings sections',
  'E-faktura': 'E-invoicing',
  'Kontoene og hvilken post i næringsspesifikasjonen hver av dem havner i, står i':
    'The accounts and which line of the business income statement (næringsspesifikasjonen) each maps to are listed in',
  'Bekreft eierskap i Altinn': 'Verify ownership in Altinn',
  'Bekreft via Altinn-systembruker →': 'Verify via Altinn system user →',
  Medlemmer: 'Members',
  'Inviter en kollega': 'Invite a colleague',
  'Vi sender en e-post med lenken hit. Invitasjonen gjelder bare denne adressen, og en videresendt lenke er ikke en billett inn.':
    'We send an email with the link here. The invitation only applies to this address, and forwarding the link does not grant access.',
  'Ansatt: kun timelister og ansattportal (intet innsyn i regnskap eller regnskaps-KI)':
    'Employee: timesheets and employee portal only (no access to accounting or accounting AI)',
  'Tilbud og ordre: kun lage og sende tilbud og ordrebekreftelser, kunder og produkter (intet innsyn i regnskap eller faktura)':
    'Quotes & orders: only create and send quotes and order confirmations, customers, and products (no access to accounting or invoicing)',
  'Salg og faktura: lage og sende fakturaer, kreditnotaer, purringer, faste fakturaer, tilbud, kunder og produkter (intet innsyn i regnskapet)':
    'Sales & invoicing: create and send invoices, credit notes, reminders, recurring invoices, quotes, customers, and products (no access to the rest of the books)',
  'Leser: ser regnskapet, inkludert lønn og sykefravær, kan ikke føre':
    'Viewer: views the books, including payroll and sick leave, cannot post entries',
  'Revisor: kan lese regnskapet (inkl. lønn og sykefravær), eksportere SAF-T og se hendelsesloggen':
    'Auditor: can read the books (incl. payroll and sick leave), export SAF-T, and view the event log',
  'Medlem: kan føre bilag': 'Member: can post vouchers',
  'Eier: kan alt, inkludert abonnement': 'Owner: full access, including subscription',
  'Startportal i invitasjonslenken': 'Landing portal in invitation link',
  'timelister.myntos.no (Timelister)': 'timelister.myntos.no (Timesheets)',
  'ansatt.myntos.no (Ansattportal)': 'ansatt.myntos.no (Employee portal)',
  'Vi fikk ikke sendt e-posten.': 'We could not send the email.',
  'Kopier lenken og send den selv. Den vises bare denne ene gangen, for vi lagrer bare et hash av den.':
    'Copy the link and send it yourself. It is only shown this once because we only store a hash of it.',
  'Vi kan ikke se om e-posten kommer fram. Kommer den ikke, kopierer du lenken og sender den selv. Den vises bare denne ene gangen, for vi lagrer bare et hash av den.':
    'We cannot see whether the email arrives. If it does not, copy the link and send it yourself. It is only shown this once because we only store a hash of it.',
  Firmalogo: 'Company logo',
  'Vises øverst til venstre på fakturaer, tilbud og purringer, og i selskapsvelgeren.':
    'Shown at the top left on invoices, quotes, and payment reminders, and in the company selector.',
  'I selskapsvelgeren': 'In the company selector',
  'Gjeldende firmalogo': 'Current company logo',
  'Ingen firmalogo er lastet opp ennå.': 'No company logo uploaded yet.',
  'Slipp nytt bilde for å bytte': 'Drop a new image to replace',
  'Slipp firmalogo her, eller klikk for å velge bilde':
    'Drop company logo here, or click to choose an image',
  'PNG, JPEG eller WebP · maks 2 MB': 'PNG, JPEG, or WebP · max 2 MB',
  'Last opp firmalogo': 'Upload company logo',
  'Bytt logo': 'Replace logo',
  'Vises i selskapsvelgeren, klientoversikten og på utgående dokumenter.':
    'Shown in the company selector, client overview, and outgoing documents.',
  'Vises i selskapsvelgeren, klientoversikten og øverst på fakturaer, tilbud, pakksedler og purringer.':
    'Shown in the company selector, client overview, and at the top of invoices, quotes, packing slips, and payment reminders.',
  'Standard utseende for nye fakturaer. Enkeltfakturaer kan overstyres under Avansert.':
    'Default look for new invoices. Individual invoices can be overridden under Advanced.',
  'Laster opp …': 'Uploading …',
  'Fjern logo': 'Remove logo',
  'Firmalogoen er lastet opp og vises på nye fakturaer og i selskapsvelgeren.':
    'The company logo has been uploaded and will appear on new invoices and in the company selector.',
  'Firmalogoen kan være maks 2 MB.': 'The company logo may be at most 2 MB.',
  'Firmalogoen er fjernet.': 'The company logo has been removed.',
  'Kunne ikke laste opp logoen.': 'Could not upload the logo.',
  'Kunne ikke fjerne logoen.': 'Could not remove the logo.',
  'Ventende invitasjoner': 'Pending invitations',
  Hvem: 'Who',
  'Sendt av': 'Sent by',
  Utløper: 'Expires',
  'KI-agenter og API-nøkler': 'AI agents & API keys',
  'Ingen nøkler ennå. Trykk «Inviter en KI» for å lage en.':
    'No keys yet. Click "Invite an AI" to create one.',
  Nøkkel: 'Key',
  'Får gjøre': 'Permissions',
  'Laget av': 'Created by',
  'Sist brukt': 'Last used',
  'Nøklene er for selskapets egne verktøy. Myntos sin egen KI, den som leser bilagene, er noe annet:':
    'These keys are for the company’s own tools. Myntos’s built-in AI, which reads your vouchers, is separate:',
  'Les mer om KI i Myntos': 'Read more about AI in Myntos',
  'Slå av nøkler for selskapet': 'Disable keys for this company',
  'Alle nøklene stopper med en gang, også kollegenes, og de kan ikke slås på igjen. Det de venter på godkjenning for, blir aldri utført. Agentene må få nye nøkler hvis dere slår det på senere.':
    'All keys stop immediately, including colleagues’ keys, and cannot be re-enabled. Any pending approval requests will never be executed. Agents will need new keys if you enable this again later.',
  'Inviter en KI eller et program': 'Invite an AI or a program',
  'Med en nøkkel kan din egen KI-assistent, for eksempel ChatGPT, Claude eller en modell du kjører selv, lese og føre i regnskapet for deg. Den samme nøkkelen lar et program eller et skript du eller en utvikler har laget, koble seg til Myntos.':
    'With a key, your own AI assistant, such as ChatGPT, Claude, or a self-hosted model, can read and record entries in your books. The same key lets a program or script written by you or a developer connect to Myntos.',
  'Nøkler er slått av for dette selskapet.': 'Keys are disabled for this company.',
  'Før du slår det på:': 'Before you turn this on:',
  'Agenten kan lese hele regnskapet, også opplysninger om kunder, leverandører og ansatte.':
    'The agent can read the entire set of books, including information about customers, suppliers, and employees.',
  'Modellen bak agenten bestemmer hvor opplysningene havner. En modell du kjører selv, holder dem hos deg. ChatGPT og Claude sender dem til OpenAI og Anthropic, gjerne utenfor EØS. Myntos sjekker ikke hvilken modell som brukes, så valget og ansvaret er selskapets.':
    'The model behind the agent determines where data goes. A model you run yourself keeps data with you. ChatGPT and Claude send data to OpenAI and Anthropic, often outside the EEA. Myntos does not verify which model is used, so the choice and responsibility rest with the company.',
  'Du velger for hver nøkkel hva den får gjøre selv, og hva den må spørre deg om først. Det den spør om, godkjenner eller avviser du under Godkjenning.':
    'For each key, you choose what it may do on its own and what it must ask you about first. Anything it asks about is approved or declined under Approvals.',
  'Alt en nøkkel vil sende ut av Myntos, som mva-meldingen og skattemeldingen til Skatteetaten, venter på at du godkjenner det, hver gang, og går med din egen ID-porten-innlogging. Ingen nøkkel kan flytte penger, endre kontonummer eller bestemme hvem som har tilgang, uansett hva den får lov til.':
    'Anything a key wants to send out of Myntos, such as VAT returns and tax returns to Skatteetaten, always waits for your approval and goes through your own ID-porten sign-in. No key can move money, change bank account numbers, or control access, regardless of its permissions.',
  'Myntos sin egen KI, den som leser bilagene, er noe annet:':
    'Myntos’s built-in AI, which reads your vouchers, is separate:',
  'Jeg har lest dette og vil slå på nøkler.': 'I have read this and want to enable keys.',
  'Slå på nøkler': 'Enable keys',
  'Nøkler for KI-agenter og API er slått av for dette selskapet. Bare en eier eller administrator kan slå dem på. Spør en av dem.':
    'Keys for AI agents and the API are disabled for this company. Only an owner or administrator can enable them. Ask one of them.',
  'Navn på nøkkelen': 'Key name',
  'Det du vil kjenne den igjen på, for eksempel «Claude på jobb-PC» eller «Fakturaskript». Navnet står ved hvert bilag den fører.':
    'A name you will recognise, such as "Claude on work laptop" or "Invoice script". This name appears on every voucher it posts.',
  'Hva skal den få gjøre?': 'What should it be allowed to do?',
  Lese: 'Read',
  'Ser hele regnskapet. Det gjør hver nøkkel.': 'Views the entire set of books. Every key can do this.',
  'Ser regnskapet. Bankdetaljer fra PSD2 krever egen godkjenning.':
    'Views the books. Bank details from PSD2 require separate approval.',
  'Ser regnskapet og antall i Innboks. Bankdetaljer (PSD2) og innholdet i e-post i Innboks krever egen godkjenning.':
    'Views the books and Inbox counts. Bank details (PSD2) and email contents in Inbox require separate approval.',
  'Bankdata fra PSD2': 'Bank data from PSD2',
  'Forespørsler om bankdetaljer fra PSD2 sendes til Godkjenning først.':
    'Requests for bank details from PSD2 are sent to Approvals first.',
  'Direkte PSD2-banktilgang': 'Direct PSD2 bank access',
  'Slå av banktilgang': 'Turn off bank access',
  'Kunne ikke slå av banktilgangen for nøkkelen.':
    'Could not turn off bank access for this key.',
  'Leser e-post i Innboks': 'Reads Inbox emails',
  'Slå av e-postlesing': 'Turn off email reading',
  'Kunne ikke slå av e-postlesing for nøkkelen.':
    'Could not turn off email reading for this key.',
  Alltid: 'Always',
  Forberede: 'Prepare',
  'Utkast til fakturaer, kunder og leverandører, koble banklinjer, kontoplanen. Kan endres eller slettes igjen.':
    'Invoice drafts, customers and suppliers, matching bank lines, chart of accounts. Can be edited or deleted afterwards.',
  Selv: 'Directly',
  'Spør meg først': 'Ask me first',
  Bokføre: 'Post',
  'Føre bilag, utstede fakturaer og kreditnotaer, importere kontoutskrifter, avslutte året. Kan ikke angres, bare rettes med en ny postering.':
    'Post vouchers, issue invoices and credit notes, import bank statements, close the year. Cannot be undone, only corrected with a new entry.',
  'Sende til Skatteetaten': 'Submit to Skatteetaten',
  'Kontrollen og innsendingen av mva-meldingen og skattemeldingen. En nøkkel som får bokføre kan be om det, og det venter alltid på at du godkjenner det med din egen ID-porten-innlogging.':
    'Validation and submission of VAT returns and tax returns. A key with posting rights can request this, and it always waits for your approval using your own ID-porten sign-in.',
  'Aldri selv': 'Never directly',
  'Rollen din lar deg bare lese regnskapet, så nøkkelen kan bare lese.':
    'Your role only allows reading the books, so the key will be read-only.',
  'Lag nøkkelen': 'Create key',
  'Kopier teksten og lim den inn i samtalen med agenten, eller gi den til programmet.':
    'Copy the text and paste it into your conversation with the agent, or pass it to your program.',
  'Nøkkelen vises bare nå. Den virker en gang: agenten bytter den ut med en gang, og etter det kan ingen bruke kopien. Den må brukes innen et døgn.':
    'This key is only shown now. It works once: the agent exchanges it immediately, after which no one can reuse the copy. It must be used within 24 hours.',
  Integrasjonsnøkler: 'Integration keys',
  'Lag integrasjonsnøkkel': 'Create integration key',
  'En integrasjonsnøkkel lar en server selskapet bruker, for eksempel en nettbutikk eller et abonnementssystem, lage, utstede og sende fakturaer i Myntos på egen hånd. Den sender fakturaene som EHF uten å spørre deg, og virker bare fra IP-adressene du skriver inn. Den kan ikke lage kreditnotaer, føre andre bilag, flytte penger eller bestemme hvem som har tilgang. Bare eiere kan lage og se integrasjonsnøkler.':
    'An integration key lets a server used by the company, such as a webshop or subscription system, create, issue, and send invoices in Myntos automatically. It sends invoices as EHF without asking you, and only works from the IP addresses you specify. It cannot create credit notes, post other vouchers, move money, or manage access. Only owners can create and view integration keys.',
  'Selskapets ID i Myntos, som serveren også trenger:':
    'The company’s ID in Myntos, which your server also needs:',
  'Ingen integrasjonsnøkler ennå. Trykk «Lag integrasjonsnøkkel» for å lage en.':
    'No integration keys yet. Click "Create integration key" to create one.',
  'IP-adresser': 'IP addresses',
  Laget: 'Created',
  'Det du kjenner serveren igjen på, for eksempel «Nettbutikken». Navnet står ved hvert bilag den fører.':
    'A name you recognise the server by, such as "Webshop". This name appears on every voucher it posts.',
  'Adressene serveren kaller Myntos fra, en per linje, høyst 10. Et område skrives som 203.0.113.0/24. Nøkkelen virker ikke fra noen annen adresse.':
    'The IP addresses your server calls Myntos from, one per line, up to 10. A range is written as 203.0.113.0/24. The key will not work from any other address.',
  'Fakturering: lage, utstede og sende fakturaer': 'Invoicing: create, issue, and send invoices',
  'Fakturaene den lager, sendes som EHF uten at noen godkjenner dem først. Det er forskjellen fra en nøkkel for en KI, der alt som skal ut av Myntos venter på deg.':
    'Invoices it creates are sent as EHF without anyone approving them first. That is the difference from an AI key, where anything leaving Myntos waits for your approval.',
  'Lim den inn i innstillingene til serveren som skal bruke den. Lim den aldri inn i en KI-assistent: den sender fakturaer uten å spørre deg.':
    'Paste it into the settings of the server that will use it. Never paste it into an AI assistant: it sends invoices without asking you.',
  'Nøkkelen vises bare nå. Vi lagrer den ikke, så den kan ikke vises igjen.':
    'This key is only shown now. We do not store it, so it cannot be displayed again.',
  'Gi serveren også selskapets ID i Myntos:': 'Also provide the company’s Myntos ID to your server:',
  'Altinn-tilkobling (systembruker)': 'Altinn connection (system user)',
  'Bare eiere og administratorer kan opprette eller oppdatere systembruker i Altinn.':
    'Only owners and administrators can create or update a system user in Altinn.',
  'Opprett systembruker i Altinn': 'Create system user in Altinn',
  'Godkjenn i Altinn ↗': 'Approve in Altinn ↗',
  'Sjekk status i Altinn': 'Check status in Altinn',
  'Til aksjonærregisteroppgaven →': 'Go to shareholder register (RF-1086) →',
  'Til årsregnskapet →': 'Go to annual accounts (RR-0002) →',
  'Avansert: velg hvilke tjenester som skal inkluderes':
    'Advanced: choose which services to include',
  'Avansert: endre tilganger for systembruker': 'Advanced: change system user permissions',
  'Som standard ber systembrukeren om tilgang til alle anbefalte tjenester for dette ene selskapet. Vil du begrense tilgangen, velg tjenestene under før du oppretter forespørselen.':
    'By default, the system user requests access to all recommended services for this one company. If you want to limit access, choose the services below before creating the request.',
  'Kun aksjonærregisteroppgaven (RF-1086)': 'Only the shareholder register return (RF-1086)',
  'Alle anbefalte': 'All recommended',
  'Velg minst en tjeneste før du oppretter forespørsel.':
    'Select at least one service before creating a request.',
  'Opprett ny forespørsel med valgte tjenester': 'Create new request with selected services',
  ...ALTINN_RESOURCE_LABELS_EN,
  'Bare eiere og administratorer kan registrere selskapet for e-faktura eller endre mottak.':
    'Only owners and administrators can register the company for e-invoicing or change receiving settings.',
  'Bekreft eierskapet': 'Verify ownership',
  'Registrer for e-faktura': 'Register for e-invoicing',
  'Mottak av e-faktura': 'Receiving e-invoices',
  'Åpne Innboks →': 'Open Inbox →',
  'Jeg vet at dette registrerer organisasjonsnummeret for mottak av e-faktura i Myntos, og at mottak i et annet regnskapsprogram må være slått av først.':
    'I understand that this registers the organisation number to receive e-invoices in Myntos, and that receiving in any other accounting program must be turned off first.',
  'Slå på mottak av e-faktura': 'Enable e-invoice receiving',
  'Slå av mottak av e-faktura': 'Disable e-invoice receiving',
  'Fra Enhetsregisteret': 'From Enhetsregisteret (Brønnøysundregistrene)',
  'Hent på nytt': 'Refresh from register',
  Roller: 'Roles',
  'Slik de står registrert i dag. En rad per person: den som både er daglig leder og sitter i styret står en gang, med begge rollene. Underenheter har ingen egne roller, så da er det hovedenhetens som vises.':
    'As registered today. One row per person: someone who is both managing director and a board member appears once with both roles. Sub-units have no roles of their own, so the parent entity’s roles are shown.',
  'Merknaden sier om personen kan åpne regnskapet. Den gir ingen tilgang og tar ingen bort. Den sammenligner navn, og sier hvor sikkert det er.':
    'The note indicates whether the person can access the books. It neither grants nor revokes access. It matches names and indicates how certain the match is.',
  'Ingenting hentet fra registeret ennå.': 'Nothing fetched from the register yet.',
  'Alt registeret har om selskapet': 'Everything the register holds about the company',
  'KI er på. Fjerner du avkrysningen, gjelder det hele programmet for dette selskapet: ingen dokumenter eller bilagsopplysninger sendes til noen KI-modell, KI-chat, lesing av bilag og «Dyp analyse» stopper (og det som er lest tidligere brukes ikke), og skjemaene fylles ut av programmets egen lesing av PDF-en.':
    'AI is on. Unchecking this applies to the entire program for this company: no documents or voucher data are sent to any AI model, AI chat, receipt reading, and "Deep analysis" stop (and previously extracted data is not used), and forms are filled using Myntos’s own PDF parsing.',
  'Bruk KI i Myntos': 'Use AI in Myntos',
  'Bare eiere og administratorer kan slå KI av eller på for selskapet.':
    'Only owners and administrators can turn AI on or off for this company.',
  'Tilkoblet e-post for KI': 'Connected email for AI',
  'Koble til selskapets delte e-postboks (for eksempel': 'Connect the company’s shared email mailbox (for example',
  ') via Microsoft 365 / Outlook eller kryptert IMAP, slik at Myntos KI kan søke i e-poster direkte når du spør i KI-chat. Myntos ber bare om lesetilgang, synkroniserer aldri hele innboksen til databasen, og endrer eller sletter aldri e-post.':
    ') via Microsoft 365 / Outlook or encrypted IMAP so Myntos AI can search emails live when you ask in AI chat. Myntos requests read-only access, never syncs your inbox to the database, and never modifies or deletes emails.',
  'Koble bare til en delt selskapse-postboks, ikke en privat innboks: svar i selskapets KI-chat kan leses av andre medlemmer i samme selskap.':
    'Only connect a shared company mailbox, not a private inbox: replies in company AI chat can be read by other members of the same company.',
  'Bare eiere og administratorer kan se eller endre tilkoblede e-postbokser for selskapet.':
    'Only owners and administrators can view or change connected mailboxes for this company.',
  'E-posttilkobling for KI er ikke slått på i denne installasjonen (krypteringsnøkkel mangler).':
    'Email connections for AI are not enabled on this installation (encryption key missing).',
  'Ingen e-postbokser er koblet til ennå.': 'No mailboxes connected yet.',
  'Jeg bekrefter at dette er en delt selskapse-postboks (ikke en privat innboks), og godtar at Myntos KI kan søke i den med lesetilgang når brukere i selskapet spør.':
    'I confirm that this is a shared company mailbox (not a private inbox), and accept that Myntos AI may search it with read-only access when company members ask.',
  'Anbefalt for bedrifter med Microsoft 365 eller Outlook. Bruker OAuth 2.0 med bare lesetilgang (':
    'Recommended for businesses on Microsoft 365 or Outlook. Uses OAuth 2.0 with read-only access (',
  'Visningsnavn (valgfritt)': 'Display label (optional)',
  'For eksempel Faktura-innboks': 'For example Invoice inbox',
  'Koble til Microsoft 365 / Outlook': 'Connect Microsoft 365 / Outlook',
  'Microsoft 365 / Outlook-tilkobling er ikke satt opp i denne installasjonen ennå. Bruk IMAP under i mellomtiden.':
    'Microsoft 365 / Outlook connection is not configured on this installation yet. Use IMAP below in the meantime.',
  'Koble til via IMAP (Domeneshop, one.com, PRO ISP, Gmail / iCloud app-passord m.fl.)':
    'Connect via IMAP (Domeneshop, one.com, PRO ISP, Gmail / iCloud app password, etc.)',
  Leverandør: 'Provider',
  'IMAP-tjener': 'IMAP server',
  'Kryptering og port': 'Encryption and port',
  'SSL/TLS (port 993)': 'SSL/TLS (port 993)',
  'STARTTLS (port 143)': 'STARTTLS (port 143)',
  'Brukernavn (valgfritt, standard e-postadressen)': 'Username (optional, defaults to email address)',
  'La stå tomt for å bruke e-postadressen': 'Leave empty to use the email address',
  'Passord eller app-passord': 'Password or app password',
  'For eksempel Postboks faktura': 'For example Invoices mailbox',
  Mappe: 'Folder',
  'Koble til via IMAP': 'Connect via IMAP',
  'Tester …': 'Testing …',
  'Koble fra': 'Disconnect',
  'Postboksen er satt på pause.': 'The mailbox has been paused.',
  'Postboksen er aktivert for Myntos KI.': 'The mailbox is active for Myntos AI.',
  'Kryss av for bekreftelsen over før du kobler til en e-postboks.':
    'Tick the confirmation box above before connecting a mailbox.',
  'Sender videre til Microsoft …': 'Redirecting to Microsoft …',
  'Microsoft 365 / Outlook-postboksen er koblet til med lesetilgang for Myntos KI.':
    'The Microsoft 365 / Outlook mailbox is connected with read-only access for Myntos AI.',
  'Microsoft-tilkoblingen ble avbrutt før den ble fullført.':
    'The Microsoft connection was cancelled before completing.',
  'Microsoft avviste tilkoblingen. Kontroller at kontoen har tilgang til e-post.':
    'Microsoft rejected the connection. Check that the account has access to email.',
  'Logg inn i Myntos igjen og start Microsoft-tilkoblingen på nytt.':
    'Sign in to Myntos again and restart the Microsoft connection.',
  'Svaret fra Microsoft var ufullstendig. Prøv å koble til på nytt.':
    'The response from Microsoft was incomplete. Try connecting again.',
  'Tilkoblingen ble åpnet i en annen nettleser eller økt. Start på nytt fra denne siden.':
    'The connection was opened in a different browser or session. Start again from this page.',
  'Tilkoblingslenken utløp eller var allerede brukt. Start på nytt.':
    'The connection link expired or was already used. Start again.',
  'Selskapet har allerede nådd grensen for antall tilkoblede e-postbokser.':
    'This company has already reached the maximum number of connected mailboxes.',
  'Klarte ikke å fullføre tilkoblingen mot Microsoft 365 / Outlook. Prøv igjen.':
    'Could not complete the Microsoft 365 / Outlook connection. Please try again.',
  'Del data for å forbedre Myntos': 'Share data to improve Myntos',
  'Hva selskapet deler': 'What the company shares',
  'Takk :)': 'Thanks :)',
  'Bilagene deles slik de er, ikke anonymisert.': 'Vouchers are shared as they are, not anonymised.',
  'De har ofte opplysninger om andre enn deg: kunder, leverandører og ansatte. Velg dette bare hvis selskapet kan stå inne for å dele dem med oss.':
    'They often contain information about other people: customers, suppliers, and employees. Choose this only if the company can stand behind sharing them with us.',
  'Jeg forstår at bilagene deles slik de er, og vil dele dem.':
    'I understand that vouchers are shared as they are, and want to share them.',
  'Bare eiere og administratorer kan endre hva selskapet deler.':
    'Only owners and administrators can change what the company shares.',
  'Slett selskapet': 'Delete company',
  'Er selskapet avviklet, eller fører dere regnskapet et annet sted nå, kan du slette det fra Myntos. Last ned SAF-T-filene først: de er selskapets egen kopi av regnskapet.':
    'If the company has been wound up, or you now keep the books elsewhere, you can delete it from Myntos. Download the SAF-T files first: they are the company’s own copy of the books.',
  'Er noe ført i regnskapet, låses det i stedet for å slettes med en gang. Bokføringsloven krever at det oppbevares i fem år etter regnskapsåret, så ingen kan arbeide i det, men du kan åpne det igjen til det slettes for godt. Alle andre mister tilgangen med en gang.':
    'If anything has been posted in the books, the company is locked instead of deleted immediately. The Bookkeeping Act (bokføringsloven) requires retention for five years after the financial year, so no one can work in it, but you can reopen it until permanent deletion. Everyone else loses access immediately.',
  'Slett selskapet …': 'Delete company …',
  'Du fører ingen regnskap ennå. Å sette opp ett tar et minutt: vi henter selskapet fra Altinn eller Enhetsregisteret, så du slipper å skrive inn det som allerede står registrert.':
    'You do not have any books yet. Setting one up takes a minute: we fetch your company from Altinn or Enhetsregisteret so you do not have to type what is already registered.',
  // Dynamic JS strings on /organisasjon/
  'Ansatt (kun timelister)': 'Employee (timesheets only)',
  'KI Start': 'AI Start',
  'KI Starter': 'AI Starter',
  'KI Pluss': 'AI Plus',
  'KI Medium': 'AI Medium',
  'KI Smart': 'AI Smart',
  'Ble ikke lagret.': 'Could not be saved.',
  'Slik navnet står i Enhetsregisteret.': 'As the name is listed in Enhetsregisteret.',
  Bekreftet: 'Verified',
  Ubekreftet: 'Unverified',
  'Organisasjonsnummeret må være ni siffer.': 'The organisation number must be nine digits.',
  'Ikke oppgitt': 'Not provided',
  'Hentes fra Enhetsregisteret. Står på fakturaen fordi bokføringsforskriften § 5-1-2 krever hovedkontorets adresse fra selskaper i Foretaksregisteret.':
    'Fetched from Enhetsregisteret. Shown on invoices because the Bookkeeping Regulation (bokføringsforskriften) § 5-1-2 requires the head-office address for companies in Foretaksregisteret.',
  'E-post (svaradresse)': 'Email (reply-to address)',
  'Brukes som svaradresse (Reply-To) når Myntos sender fakturaer og tilbud på e-post, slik at svar fra kundene kommer rett til dere.':
    'Used as the Reply-To address when Myntos sends invoices and quotes by email, so customer replies go straight to you.',
  Registrert: 'Registered',
  'Ikke registrert': 'Not registered',
  'Registrert i Merverdiavgiftsregisteret': 'Registered in the VAT Register',
  'Uten dette kan fakturaene ikke vise merverdiavgift. Å kreve inn mva uten å være registrert er å kreve inn en avgift på statens vegne uten å ha rett til det, og pengene skyldes likevel.':
    'Without this, invoices cannot charge VAT. Charging VAT without being registered means collecting a tax on behalf of the state without the right to do so, and the amount is still owed.',
  'Registrert fra': 'Registered from',
  'Fra regnskapets start': 'From the start of the books',
  'ÅÅÅÅ-MM-DD': 'YYYY-MM-DD',
  'Datoen registreringen i Merverdiavgiftsregisteret gjelder fra. Kjøp før den gir ikke fradrag. La feltet stå tomt hvis selskapet var registrert da regnskapet startet.':
    'The date your VAT Register registration takes effect. Purchases before this date do not qualify for input VAT deduction. Leave blank if the company was already registered when the books started.',
  Foretaksregisteret: 'Register of Business Enterprises',
  'Registrert i Foretaksregisteret': 'Registered in Foretaksregisteret',
  'Da skal ordet «Foretaksregisteret» og hovedkontorets adresse stå på hvert salgsdokument. Alle AS, ASA og NUF er registrert der.':
    'The word "Foretaksregisteret" and the head-office address must then appear on every sales document. All AS, ASA, and NUF entities are registered there.',
  'Første år du fører regnskap i Myntos (ikke stiftelsesåret). Kan endres fritt når regnskapet er tomt. Med føringer kan året flyttes tidligere når ingen år er avsluttet og eventuell inngående balanse er trukket tilbake, og fremover bare forbi tomme år. Standard mva-satser gjelder fra 2022.':
    'The first year you keep books in Myntos (not the founding year). Can be changed freely while the books are empty. With existing entries, it can move earlier once no years are closed and any opening balance has been withdrawn, and forward only past empty years. Standard VAT rates apply from 2022.',
  'Første regnskapsår må være et årstall mellom 2000 og 2100.':
    'The first financial year must be a year between 2000 and 2100.',
  'Gå til Anlegg': 'Go to Fixed assets',
  Abonnement: 'Subscription',
  'Din rolle': 'Your role',
  Organisasjonsform: 'Organisation form',
  Næring: 'Industry',
  Nettsted: 'Website',
  'Underenhet av': 'Sub-unit of',
  'Navn, for eksempel Drift': 'Name, e.g. Operations',
  'Navn på kontoen': 'Account name',
  'Navn på kontoen (valgfritt)': 'Account name (optional)',
  'IBAN (valgfritt)': 'IBAN (optional)',
  'BIC/SWIFT (valgfritt)': 'BIC/SWIFT (optional)',
  'F.eks. NO93 8601 1117 947': 'E.g. NO93 8601 1117 947',
  'F.eks. DNBANOKK': 'E.g. DNBANOKK',
  'Elleve siffer. Kontrollsifferet kontrolleres når du lagrer. Navnet er valgfritt og står ikke på fakturaen. Det er der for å skille kontoene fra hverandre.':
    'Eleven digits. The check digit is validated when you save. The name is optional and does not appear on invoices; it only helps tell your accounts apart.',
  'Elleve siffer. Kontrollsifferet kontrolleres når du lagrer. Navnet er valgfritt og står ikke på fakturaen. IBAN og BIC/SWIFT er valgfritt, men kreves ved fakturering i utenlandsk valuta og vises på faktura og PDF.':
    'Eleven digits. The check digit is validated when you save. The name is optional and does not appear on invoices. IBAN and BIC/SWIFT are optional, but required for foreign-currency invoicing and shown on invoices and PDFs.',
  'Elleve siffer. Kontrollsifferet kontrolleres når du lagrer. Navnet er valgfritt og står ikke på fakturaen. IBAN og BIC/SWIFT er valgfritt, men kreves ved fakturering i utenlandsk valuta og vises på faktura og PDF. Slå bare på OCR-avtale (KID) hvis banken har aktivert dette på kontoen; uten avtale avviser kundens bank betalinger med KID.':
    'Eleven digits. The check digit is validated when you save. The name is optional and does not appear on invoices. IBAN and BIC/SWIFT are optional, but required for foreign-currency invoicing and shown on invoices and PDFs. Only enable OCR agreement (KID) if your bank has activated it on this account; without an agreement, the buyer bank rejects KID payments.',
  'Kontoen har OCR-avtale (KID) i banken': 'This account has an OCR agreement (KID) with the bank',
  'OCR-avtale (KID)': 'OCR agreement (KID)',
  'Kontoen er lagt til.': 'Bank account added.',
  'Skriv inn et kontonummer (11 siffer).': 'Enter a bank account number (11 digits).',
  Hovedkonto: 'Primary account',
  'Gjør til hovedkonto': 'Make primary account',
  'Kontoen er fjernet.': 'Bank account removed.',
  'Endre kontonummeret': 'Edit bank account number',
  'Ingen konto lagt inn. Ingen faktura kan utstedes uten.':
    'No bank account added. No invoice can be issued without one.',
  'Legg inn kontonummer': 'Add bank account number',
  'Be en administrator for dette regnskapet om å legge inn en.':
    'Ask an administrator for these books to add one.',
  'Ingen har bekreftet i Altinn at de kan opptre for dette selskapet. Be en administrator for dette regnskapet om å gjøre det. Regnskapet virker som før i mellomtiden.':
    'No one has verified via Altinn that they may represent this company. Ask an administrator for these books to do so. The books continue to work normally in the meantime.',
  'Denne installasjonen har ikke satt opp innlogging med ID-porten, så eierskapet kan ikke bekreftes herfra ennå. Regnskapet virker som før.':
    'This installation does not have ID-porten sign-in configured, so ownership cannot be verified here yet. The books continue to work normally.',
  'Innlogging med ID-porten er ikke satt opp i denne installasjonen.':
    'ID-porten sign-in is not configured in this installation.',
  'Innlogging med ID-porten er ikke satt opp her.': 'ID-porten sign-in is not configured here.',
  'Et øyeblikk …': 'One moment …',
  'Vi fikk ikke bekreftet rollen din.': 'Could not verify your role.',
  'Vi fikk ikke bekreftet eierskapet.': 'Could not verify ownership.',
  'Spør Altinn om rollen din …': 'Checking your role with Altinn …',
  'Spør Altinn om rettighetene dine …': 'Checking your rights with Altinn …',
  'Ingen har vist gjennom Altinn at de kan opptre for dette selskapet ennå. Regnskapet virker som før. Bekreftelsen avgjør hvem selskapet hører til, ikke om det kan føres, men den bør på plass før første innsending.':
    'No one has proved via Altinn that they may represent this company yet. The books work as normal. Verification establishes who owns the company, not whether you can keep books, but should be completed before your first filing.',
  'Ingen har vist gjennom Altinn at de kan opptre for dette selskapet ennå. Regnskapet virker som før. Bekreftelsen avgjør hvem selskapet hører til, ikke om det kan føres, men den bør på plass før første innsending. Be en administrator for dette regnskapet om å gjøre det.':
    'No one has proved via Altinn that they may represent this company yet. The books work as normal. Verification establishes who owns the company, not whether you can keep books, but should be completed before your first filing. Ask an administrator for these books to do this.',
  'Ingen har vist gjennom Altinn at de kan opptre for dette selskapet ennå. Regnskapet virker som før. Bekreftelsen avgjør hvem selskapet hører til, ikke om det kan føres, men den bør på plass før første innsending. Denne installasjonen har ikke satt opp innlogging med ID-porten, så bekreftelse er ikke mulig her.':
    'No one has proved via Altinn that they may represent this company yet. The books work as normal. Verification establishes who owns the company, not whether you can keep books, but should be completed before your first filing. This installation does not have ID-porten sign-in configured, so verification is not possible here.',
  'Navn i registeret': 'Registered name',
  Forretningsadresse: 'Business address',
  Kommune: 'Municipality',
  Postadresse: 'Postal address',
  Næringskode: 'Industry code',
  Binæring: 'Secondary industry',
  Sektor: 'Sector',
  Mobil: 'Mobile',
  Stiftet: 'Founded',
  'Registrert i Enhetsregisteret': 'Registered in Enhetsregisteret',
  'Registrert i Merverdiavgiftsregisteret fra': 'Registered in the VAT Register from',
  'Siste innsendte årsregnskap': 'Latest filed annual accounts',
  Målform: 'Language form',
  'Tidligere navn': 'Former names',
  'Vedtektsfestet formål': 'Statutory purpose',
  Aktivitet: 'Activity',
  'Slettet fra Enhetsregisteret': 'Deleted from Enhetsregisteret',
  Konkurs: 'Bankrupt',
  'Under avvikling': 'Under liquidation',
  'Under tvangsavvikling': 'Under compulsory liquidation',
  'Har tilgang': 'Has access',
  'Har trolig tilgang': 'Likely has access',
  Invitert: 'Invited',
  'Ingen tilgang': 'No access',
  Inviter: 'Invite',
  'Navnet stemmer med en ID-porten-innlogging, altså med Folkeregisteret, samme kilde som registeret selv bruker.':
    'The name matches an ID-porten sign-in, i.e., the National Population Register (Folkeregisteret), the same source the register uses.',
  'Navnet stemmer med navnet på en Myntos-konto, men ingen har vist gjennom ID-porten at det er samme person.':
    'The name matches a Myntos account name, but no one has verified via ID-porten that it is the same person.',
  'Invitasjonen er sendt, men ikke tatt imot ennå.':
    'The invitation has been sent, but not yet accepted.',
  'Ingen med tilgang til regnskapet går under dette navnet.':
    'No one with access to the books goes by this name.',
  'Et selskap, ikke en person med innlogging her.':
    'A company, not an individual signing in here.',
  'Alt stemmer med registeret.': 'Everything matches the register.',
  'Henter fra Enhetsregisteret …': 'Fetching from Enhetsregisteret …',
  'Vi fikk ikke kontakt med Enhetsregisteret.': 'Could not reach Enhetsregisteret.',
  '(deg)': '(you)',
  'Rollen kunne ikke endres.': 'The role could not be changed.',
  'Gi fra deg tilgangen': 'Leave company',
  'Har logget inn med ID-porten.': 'Has signed in with ID-porten.',
  'Ikke koblet': 'Not linked',
  'Koble til ID-porten': 'Link ID-porten',
  'Da vet vi hvem du er i styret.': 'So we know who you are on the board.',
  'Medlemmet kunne ikke fjernes.': 'The member could not be removed.',
  'Send på nytt': 'Resend',
  'Trekk tilbake': 'Revoke',
  'Invitasjonen kunne ikke sendes på nytt.': 'The invitation could not be resent.',
  'Invitasjonen kunne ikke trekkes tilbake.': 'The invitation could not be revoked.',
  Aldri: 'Never',
  Deg: 'You',
  'Nøkkelen ble ikke stoppet.': 'The key could not be stopped.',
  '1 forespørsel venter på godkjenning': '1 request waiting for approval',
  'Nøkler er slått på. Nå kan du lage en.': 'Keys are enabled. You can now create one.',
  'Nøkler ble ikke slått på.': 'Keys could not be enabled.',
  'Gi nøkkelen et navn, så du kjenner den igjen i listen.':
    'Give the key a name so you can recognise it in the list.',
  'Nøkkelen ble ikke laget.': 'The key could not be created.',
  'Kopiert. Lim det inn i samtalen med agenten.':
    'Copied. Paste it into your conversation with the agent.',
  'Nøkler er slått av, og alle nøklene er stoppet.':
    'Keys are turned off, and all keys have been stopped.',
  'Nøkler ble ikke slått av.': 'Keys could not be turned off.',
  'Vi fikk ikke hentet nøklene.': 'Could not load keys.',
  'Vi fikk ikke hentet integrasjonsnøklene.': 'Could not load integration keys.',
  'Vi fikk ikke hentet selskapene.': 'Could not load companies.',
  'Vi fikk ikke hentet medlemmene.': 'Could not load members.',
  'Bare lese': 'Read only',
  'Bokfører selv, forbereder selv': 'Posts directly, prepares directly',
  'Forbereder selv': 'Prepares directly',
  'Forbereder selv, bokfører etter godkjenning': 'Prepares directly, posts with approval',
  'Forbereder etter godkjenning': 'Prepares with approval',
  'Forbereder etter godkjenning, bokfører etter godkjenning':
    'Prepares with approval, posts with approval',
  'Bokfører selv': 'Posts directly',
  'Bokfører etter godkjenning': 'Posts with approval',
  'Venter på agenten': 'Waiting for agent',
  'I bruk': 'In use',
  Utløpt: 'Expired',
  Stoppet: 'Stopped',
  'Stoppet her': 'Stopped here',
  'Stoppet av agenten': 'Stopped by the agent',
  'Stoppet av serveren': 'Stopped by the server',
  'Stoppet: brukt fra to steder': 'Stopped: used from two places',
  'Stoppet: prøvde for mye': 'Stopped: too many attempts',
  'Stoppet: ble avvist for mange ganger': 'Stopped: rejected too many times',
  'Stoppet: nøkler ble slått av': 'Stopped: keys were disabled',
  'Stoppet: personen har ikke tilgang lenger': 'Stopped: user no longer has access',
  'Stoppet: personen er ikke lenger eier': 'Stopped: user is no longer an owner',
  'Stoppet: passordet ble tilbakestilt': 'Stopped: password was reset',
  'Stoppet: e-postadressen ble bekreftet av eieren': 'Stopped: email address was reclaimed by owner',
  'Stoppet: kontoen bruker BankID': 'Stopped: account uses BankID',
  'Stoppet: kontoen er slettet': 'Stopped: account was deleted',
  'Stoppet: selskapet ble slettet': 'Stopped: company was deleted',
  'Skriv minst en IP-adresse serveren kaller Myntos fra. Uten den virker nøkkelen ikke.':
    'Enter at least one IP address your server calls Myntos from. Without it, the key will not work.',
  'Kopiert. Lim den inn i innstillingene til serveren, og ingen andre steder.':
    'Copied. Paste it into your server’s settings and nowhere else.',
  'Venter på godkjenning': 'Waiting for approval',
  'Sjekker status i Altinn …': 'Checking status in Altinn …',
  'Klarte ikke å hente status fra Altinn. Prøv igjen.':
    'Could not fetch status from Altinn. Please try again.',
  'Forespørsel opprettet i Altinn. Åpne «Godkjenn i Altinn» for å fullføre, og trykk deretter «Sjekk status i Altinn».':
    'Request created in Altinn. Open "Approve in Altinn" to finish, then click "Check status in Altinn".',
  'Klarte ikke å opprette systembruker i Altinn. Prøv igjen.':
    'Could not create a system user in Altinn. Please try again.',
  'Altinn-systembruker er ikke satt opp i denne installasjonen ennå. Kontakt drift eller sjekk Maskinporten- og Altinn-oppsettet.':
    'Altinn system users are not configured in this installation yet. Contact operations or check the Maskinporten and Altinn setup.',
  'Det finnes en ventende forespørsel om systembruker i Altinn. Åpne lenken under for å godkjenne Myntos i Altinn, og trykk deretter «Sjekk status i Altinn».':
    'There is a pending system user request in Altinn. Open the link below to approve Myntos in Altinn, then click "Check status in Altinn".',
  'For å sende aksjonærregisteroppgaven (RF-1086) og andre oppgaver direkte fra Myntos trenger selskapet en godkjent systembruker i Altinn. Godkjenningen i Altinn bekrefter samtidig selskapet i Myntos, uten separat ID-porten-samtykke.':
    'To submit the shareholder register return (RF-1086) and other filings directly from Myntos, the company needs an approved system user in Altinn. Approving it in Altinn also verifies the company in Myntos, without a separate ID-porten consent.',
  'For å sende aksjonærregisteroppgaven (RF-1086) og andre oppgaver direkte fra Myntos trenger selskapet en godkjent systembruker i Altinn. Du oppretter forespørselen her og godkjenner den en gang i Altinn.':
    'To submit the shareholder register return (RF-1086) and other filings directly from Myntos, the company needs an approved system user in Altinn. Create the request here and approve it once in Altinn.',
  'Systembrukeren er godkjent i Altinn. Selskapet kan nå sende oppgaver direkte fra Myntos.':
    'The system user is approved in Altinn. The company can now submit filings directly from Myntos.',
  'Status er oppdatert fra Altinn, men forespørselen ble ikke godkjent.':
    'Status updated from Altinn, but the request was not approved.',
  'Ikke oppdatert i Altinn ennå. Trykk «Sjekk status i Altinn» når du har godkjent, eller åpne lenken på nytt.':
    'Not updated in Altinn yet. Click "Check status in Altinn" once you have approved it, or reopen the link.',
  'Ikke godkjent i Altinn ennå. Åpne «Godkjenn i Altinn» for å fullføre godkjenningen.':
    'Not approved in Altinn yet. Open "Approve in Altinn" to complete approval.',
  'Status er oppdatert, men forespørselen er ikke godkjent i Altinn ennå.':
    'Status updated, but the request has not been approved in Altinn yet.',
  'Sending og mottak på': 'Sending & receiving on',
  'Kun sending': 'Sending only',
  'Ikke aktivert': 'Not enabled',
  'Selskapet er registrert for sending av e-faktura.':
    'The company is registered for sending e-invoices.',
  'Fikk ikke registrert selskapet. Prøv igjen.': 'Could not register the company. Please try again.',
  'Mottak av e-faktura er slått på.': 'E-invoice receiving is turned on.',
  'Mottak av e-faktura er slått av, og organisasjonsnummeret er frigitt for andre programmer.':
    'E-invoice receiving is turned off, and the organisation number has been released for other programs.',
  'Fikk ikke oppdatert mottak av e-faktura. Prøv igjen.':
    'Could not update e-invoice receiving. Please try again.',
  'Slå av mottak av e-faktura? Nye leverandørfakturaer sendt som e-faktura vil ikke lenger komme inn i Myntos.':
    'Disable e-invoice receiving? New supplier invoices sent as e-invoices will no longer arrive in Myntos.',
  'Selskapet er registrert for sending. Fakturaer til bedrifter som kan ta imot e-faktura, sendes som EHF når de utstedes på Faktura-siden.':
    'The company is registered for sending. Invoices to businesses that accept e-invoices are sent as EHF when issued on the Invoices page.',
  'For å sende eller motta e-faktura (EHF) må selskapet først bekreftes med ID-porten, så bare de som kan handle for selskapet kan sende og motta fakturaer i dets navn.':
    'To send or receive e-invoices (EHF), the company must first be verified via ID-porten so only authorised representatives can send and receive invoices in its name.',
  'Selskapet er ikke registrert for e-faktura ennå. Registrer det for å sende fakturaer som e-faktura (EHF). Selve registreringen er bare for å sende, så e-fakturaer du mottar i dag, kommer fram som før.':
    'The company is not registered for e-invoicing yet. Register it to send invoices as EHF. Registration itself is for sending only, so e-invoices you receive today continue arriving as before.',
  'Mottak av e-faktura er slått på. Leverandørfakturaer sendt til selskapets organisasjonsnummer kommer inn under Innboks av seg selv, som regel med en gang og ellers innen et kvarter.':
    'E-invoice receiving is on. Supplier invoices sent to the company’s organisation number arrive automatically under Inbox, usually immediately or within 15 minutes.',
  'Mottak av e-faktura er slått av. Når du slår det på, rutes leverandørfakturaer til organisasjonsnummeret ditt rett inn i Myntos. Hvis selskapet allerede mottar e-faktura i et annet regnskapsprogram, må mottak slås av der først.':
    'E-invoice receiving is off. When turned on, supplier invoices sent to your organisation number are routed directly into Myntos. If the company already receives e-invoices in another accounting program, turn receiving off there first.',
  'KI er av. Bilag sendes ikke til Løynd, KI-chat og bilagslesing er slått av, og skjemaene fylles ut av vår egen lesing.':
    'AI is off. Vouchers are not sent to Løynd, AI chat and receipt reading are turned off, and forms are filled using our own parsing.',
  'Bare eiere og administratorer kan slå KI av eller på.':
    'Only owners and administrators can turn AI on or off.',
  'Fikk ikke lagret. Prøv igjen.': 'Could not save. Please try again.',
  'Myntos bruker ingenting fra selskapet til å gjøre Myntos bedre. Dette er standard.':
    'Myntos uses nothing from the company to improve Myntos. This is the default.',
  'Hvilke sider og funksjoner som brukes, og hva som går tregt eller feiler i nettleseren. Ingenting fra regnskapet.':
    'Which pages and features are used, and what is slow or fails in the browser. Nothing from the books.',
  'Bruksstatistikk, og hvordan forslagene fra Myntos ble rettet, uten navn, beløp eller dokumenter.':
    'Usage statistics and how Myntos suggestions were corrected, without names, amounts, or documents.',
  'Bilagene og alt som er ført om dem, slik de er. Dette er ikke anonymisert, og det kan inneholde personopplysninger om kunder, leverandører og ansatte.':
    'Vouchers and everything recorded about them, as they are. This is not anonymised and may contain personal data about customers, suppliers, and employees.',

  // ============================================================================
  // /slett-selskap/: Delete company & 5-year statutory retention
  // ============================================================================
  'Slett selskapet | Myntos': 'Delete company | Myntos',
  'Henter selskapsopplysninger …': 'Loading company details …',
  'Bare en eier av selskapet kan slette det. Snakk med en av eierne; du finner dem under «Medlemmer» på':
    'Only a company owner can delete it. Talk to one of the owners; you can find them under "Members" on',
  'selskapets side': 'the company page',
  '1. Last ned regnskapet først': '1. Download the books first',
  'Selskapet må selv kunne legge fram regnskapet og bilagene i fem år etter hvert regnskapsår, også når virksomheten er avviklet. Last ned hele regnskapet som en samlet ZIP-fil med alle SAF-T-filer, bilag, utstedte fakturaer, kontoutskrifter og arkiverte innleveringer:':
    'The company itself must be able to produce its accounts and vouchers for five years after each financial year, even after closing down. Download the complete books as a single ZIP archive containing all SAF-T files, vouchers, issued invoices, bank statements, and archived filings:',
  'Vil du heller kontrollere og laste ned SAF-T-filen for hvert år enkeltvis, kan du åpne hvert regnskapsår her:':
    'If you prefer to validate and download the SAF-T file for each year individually, open each financial year here:',
  'Alt blir uansett liggende låst i Myntos til oppbevaringstiden er ute, og du kan åpne selskapet igjen frem til da.':
    'Everything remains locked in Myntos until the retention period expires, and you can reopen the company until then.',
  'Dette skjer': 'What happens next',
  'Selskapet forsvinner fra Myntos for alle. Ingen kan føre, lese eller sende noe fra det.':
    'The company disappears from Myntos for everyone. No one can post, read, or submit anything from it.',
  'Bilag, føringer, fakturaer og mva-meldinger oppbevares låst til':
    'Vouchers, entries, invoices, and VAT returns are kept locked until',
  ', slik bokføringsloven § 13 krever, og slettes for godt dagen etter.':
    ', as required by the Bookkeeping Act (bokføringsloven) § 13, and permanently deleted the following day.',
  'Til da kan du åpne selskapet igjen under «Slettede selskaper» på':
    'Until then, you can reopen the company under "Deleted companies" on',
  'Konto-siden': 'the Account page',
  '. Det kommer tilbake akkurat som det var, men uten kollegaene og KI-nøklene.':
    '. It returns exactly as it was, except without colleagues and AI keys.',
  'Er eierskapet bekreftet i Altinn, frigjøres det, slik at den som driver selskapet videre kan bekrefte det i sitt eget regnskap.':
    'If ownership was verified in Altinn, it is released so whoever continues operating the company can verify it in their own books.',
  'Ingenting er ført i regnskapet, så det er ingenting å oppbevare. Selskapet slettes med en gang og kan ikke hentes tilbake.':
    'Nothing has been posted in the books, so there is nothing to retain. The company is deleted immediately and cannot be recovered.',
  'Det er mer enn ti minutter siden du logget inn. Logg inn på nytt for å bekrefte at det er deg.':
    'More than ten minutes have passed since you signed in. Sign in again to confirm it is you.',
  'Logg inn på nytt': 'Sign in again',
  'Jeg har lastet ned eksporten eller SAF-T-filene selskapet trenger.':
    'I have downloaded the export or SAF-T files the company needs.',
  Skriv: 'Type',
  'for å bekrefte': 'to confirm',
  'Selskapet er slettet': 'Company deleted',
  'er borte fra Myntos. Regnskapet oppbevares låst til':
    'has been removed from Myntos. The books are kept locked until',
  'og slettes for godt dagen etter. Til da kan du åpne det igjen under «Slettede selskaper» på Konto-siden.':
    'and permanently deleted the following day. Until then, you can reopen it under "Deleted companies" on the Account page.',
  'er slettet. Det var ingenting ført i regnskapet, så ingenting er tatt vare på.':
    'has been deleted. Nothing had been posted in the books, so nothing was retained.',
  'Til Konto-siden': 'Go to Account page',
  // Dynamic JS strings on /slett-selskap/
  'En annen person mister tilgangen med en gang. Eiere kan bare åpne selskapet igjen.':
    'One other person loses access immediately. Owners can only reopen the company.',
  'En nøkkel for en KI-agent eller et program slutter å virke for godt.':
    'One key for an AI agent or program will stop working permanently.',
  'Ingen kan arbeide i regnskapet etterpå, og det slettes for godt når oppbevaringstiden er ute.':
    'No one can work in the books afterwards, and they are permanently deleted when the retention period ends.',
  'Selskapet kan ikke hentes tilbake.': 'The company cannot be recovered.',
  'Vi fikk ikke slettet selskapet.': 'Could not delete the company.',
  'Vi fikk ikke hentet hva som skjer med selskapet.': 'Could not load company deletion details.',

  // ============================================================================
  // /utvikler/: Developer settings, custom AI backend, OAuth 2.1, MCP, sandboxes
  // ============================================================================
  'Hjelp til selvhosting': 'Self-hosting guide',
  'Her kan du koble til din egen KI-modell som motor for Myntos, eller hoppe rett til webhooks, integrasjonsnøkler og API-tilgang for selskapet.':
    'Here you can connect your own AI model as the engine for Myntos, or jump straight to webhooks, integration keys, and API access for the company.',
  'Styr egen KI-backend, koble til ChatGPT, Claude eller Gemini med MCP, eller hopp rett til webhooks, integrasjonsnøkler og API-tilgang for selskapet.':
    'Manage your custom AI backend, connect ChatGPT, Claude, or Gemini with MCP, or jump straight to webhooks, integration keys, and API access for the company.',
  'Skjul oppsett': 'Hide setup',
  'Åpne MCP-oppsett': 'Open MCP setup',
  '· Fungerer rett i ChatGPT, Claude, Gemini og Cursor med OAuth 2.1, eller med manuell Bearer-nøkkel.':
    '· Works directly in ChatGPT, Claude, Gemini, and Cursor with OAuth 2.1, or with a manual Bearer token.',
  'Administrer OAuth-klienter': 'Manage OAuth clients',
  'Du har ikke registrert noen manuelle OAuth 2.1-klienter ennå. ChatGPT, Claude, Gemini og Cursor kobles til automatisk.':
    'You have not registered any manual OAuth 2.1 clients yet. ChatGPT, Claude, Gemini, and Cursor connect automatically.',
  'Skjul sandkasser': 'Hide sandboxes',
  'Administrer sandkasser': 'Manage sandboxes',
  'Du har ingen aktive sandkasseselskaper ennå. Opprett et isolert testselskap med demodata på ett klikk.':
    'You have no active sandbox companies yet. Create an isolated test company with demo data in one click.',
  'Koble ChatGPT, Claude, Gemini, Claude Code eller Cursor direkte til dette selskapet. Hvert kall er låst til ett selskap og følger alle godkjenningsregler.':
    'Connect ChatGPT, Claude, Gemini, Claude Code, or Cursor directly to this company. Every call is pinned to one company and respects all approval rules.',
  'Inviter en KI uten MCP →': 'Invite an AI without MCP →',
  'API- og MCP-tilgang er slått av for dette selskapet.':
    'API and MCP access is turned off for this company.',
  'Be en eier eller administrator slå den på under':
    'Ask an owner or administrator to enable it under',
  'Slå på tilgangen her for å bruke MCP eller generere nøkler (selskapet velger selv ekstern KI-modell og har personvernansvaret).':
    'Enable access here to use MCP or generate keys (the company chooses its external AI model and carries privacy responsibility).',
  'Jeg forstår at ekstern KI selv bestemmer hvor data sendes, og vil slå på API- og MCP-tilgang.':
    'I understand that the external AI decides where data is sent, and want to enable API and MCP access.',
  'Slå på API- og MCP-tilgang': 'Enable API and MCP access',
  'Velg metode for MCP-tilkobling': 'Select MCP connection method',
  'OAuth 2.1 (anbefalt)': 'OAuth 2.1 (recommended)',
  'Manuell nøkkel (Bearer)': 'Manual key (Bearer)',
  'MCP-serveradresse': 'MCP server address',
  'Lim inn lenken i ChatGPT, Claude, Gemini, Claude Code eller Cursor.':
    'Paste the link into ChatGPT, Claude, Gemini, Claude Code, or Cursor.',
  'Logg inn på Myntos og velg hvilket selskap tilkoblingen skal gjelde for.':
    'Sign in to Myntos and choose which company the connection applies to.',
  'Klienten fornyer nøkler automatisk i bakgrunnen uten manuell nøkkel.':
    'The client refreshes tokens automatically in the background without a manual key.',
  'JSON-oppsett for Cursor / Claude Code (OAuth)':
    'JSON setup for Cursor / Claude Code (OAuth)',
  'Lag nøkkel for MCP-klient': 'Create key for MCP client',
  'For verktøy som krever en fast': 'For tools that require a static',
  '-header i JSON. Nøkkelen fylles rett inn i oppsettet til høyre.':
    ' header in JSON. The key is prefilled directly into the config on the right.',
  'Navn på nøkkel': 'Key name',
  'F.eks. Cursor MCP eller Claude Desktop': 'E.g. Cursor MCP or Claude Desktop',
  'Hva nøkkelen får gjøre': 'What the key is allowed to do',
  'Bare lese (anbefalt for rask start)': 'Read only (recommended for quick start)',
  'Lese og forberede utkast (spør meg først)': 'Read and prepare drafts (ask me first)',
  'Lese og forberede utkast selv': 'Read and prepare drafts directly',
  'Rollen din i selskapet tillater ikke å opprette API-nøkler.':
    'Your role in this company does not allow creating API keys.',
  'Lag nøkkel og fyll inn': 'Generate key and prefill',
  'Forny (+15 min)': 'Refresh (+15 min)',
  'Tøm nøkkel': 'Clear key',
  'Nøkkel fylt inn · 15 min': 'Key prefilled · 15 min',
  'Tilgangsnøkkelen vises bare mens fanen er åpen. Bruk fanen OAuth 2.1 for fast tilkobling uten utløp.':
    'The access token is only shown while this tab is open. Use the OAuth 2.1 tab for a permanent connection without expiry.',
  'JSON-oppsett (Bearer-nøkkel)': 'JSON setup (Bearer token)',
  'Kopier kun nøkkel': 'Copy key only',
  'Tilgjengelige MCP-verktøy (14 regnskapsverktøy + 8 ansattverktøy)':
    'Available MCP tools (14 accounting tools + 8 employee tools)',
  'Regnskap:': 'Accounting:',
  'Ansatt og timer:': 'Employee and time:',
  'Bruker du en agent eller et skript uten MCP?': 'Using an agent or script without MCP?',
  'Inviter en KI (REST API og engangsnøkkel) →': 'Invite an AI (REST API and one-time key) →',
  'ChatGPT, Claude, Gemini og Cursor kobles vanligvis til automatisk med OAuth 2.1. Registrer en egen offentlig OAuth-klient manuelt hvis du bygger din egen app.':
    'ChatGPT, Claude, Gemini, and Cursor usually connect automatically with OAuth 2.1. Register your own public OAuth client manually if you are building your own app.',
  'Lagre klient': 'Save client',
  'Endepunkter og RFC 8414-metadata': 'Endpoints and RFC 8414 metadata',
  'Metadata:': 'Metadata:',
  '· Godkjenning:': '· Consent:',
  '· Token:': '· Token:',
  Sandkasseselskaper: 'Sandbox companies',
  'Opprett et isolert testselskap (999-serien) ferdig fylt med kontoplan, kunder, leverandør, 5 bilag og 2 fakturautkast for testing av API, OAuth og MCP.':
    'Create an isolated test company (999 series) pre-populated with chart of accounts, customers, supplier, 5 vouchers, and 2 invoice drafts for testing the API, OAuth, and MCP.',
  'Navn (valgfritt, f.eks. Min sandkasse AS)':
    'Name (optional, e.g. My Sandbox AS)',
  'Opprett sandkasse': 'Create sandbox',
  'Koble til ChatGPT, Claude, et eget skript eller en agent uten MCP ved hjelp av en engangsnøkkel mot hele det offentlige REST-API-et.':
    'Connect ChatGPT, Claude, a custom script, or an agent without MCP using a one-time key against the full public REST API.',
  'Inviter en KI (Tilgang)': 'Invite an AI (Access)',
  'Interaktiv API-utforsker, MCP-veiledning, hurtigstart med kodeeksempler, feilkodekatalog, guide til egen KI-modell og OpenAPI 3.1.':
    'Interactive API explorer, MCP guide, quickstart with code examples, error code catalog, guide to your own AI model, and OpenAPI 3.1.',
  'Henter utviklerinnstillinger …': 'Loading developer settings …',
  'Bruk din egen Løynd-nøkkel, Løynd on-prem eller en selvhostet KI-modell til «Medium» og «Smart» i Myntos – uten å trenge en KI-plan i Myntos.':
    'Use your own Løynd key, Løynd on-prem, or a self-hosted AI model for "Medium" and "Smart" in Myntos, without needing an AI plan in Myntos.',
  'Trenger du hjelp?': 'Need help?',
  'Krever administrator- eller eierrolle.': 'Requires administrator or owner role.',
  'Bare en Administrator eller Eier i selskapet kan se eller endre oppsettet for egen KI-backend.':
    'Only an Administrator or Owner of the company can view or edit the custom AI backend setup.',
  'Krypteringsnøkkel mangler på serveren.': 'Encryption key is missing on the server.',
  'Denne installasjonen av Myntos har ikke satt opp kryptering for API-nøkler ennå, så nøkler kan ikke lagres her. Kontakt den som drifter installasjonen.':
    'This Myntos installation has not configured API key encryption yet, so keys cannot be stored here. Contact the installation operator.',
  'KI er slått av for dette selskapet. Du kan fortsatt lagre og teste oppsettet her, men modellene brukes ikke før KI slås på under':
    'AI is turned off for this company. You can still save and test the configuration here, but the models will not be used until AI is enabled under',
  'Innstillinger for selskapet → KI i Myntos': 'Company settings → AI in Myntos',
  'Selskapet bruker innebygd Løynd i Norge. Du kan koble til din egen Løynd-nøkkel eller en selvhostet OpenAI-kompatibel server når du ønsker det.':
    'The company uses built-in Løynd in Norway. You can connect your own Løynd key or a self-hosted OpenAI-compatible server whenever you like.',
  'Konfigurer egen KI-backend': 'Configure custom AI backend',
  'Velg type KI-backend': 'Select AI backend type',
  'Enklest i Norge og EØS. Lim inn din egen Løynd API-nøkkel eller pek på din egen Løynd on-prem-server.':
    'Easiest in Norway and the EEA. Paste your own Løynd API key or point to your own Løynd on-prem server.',
  'Ollama, vLLM, llama.cpp eller en annen OpenAI-kompatibel HTTPS-adresse.':
    'Ollama, vLLM, llama.cpp, or another OpenAI-compatible HTTPS endpoint.',
  'Løynd bruker adressen': 'Løynd uses the URL',
  'og modellene': 'and the models',
  'som standard. Hent nøkkel på': 'by default. Get a key at',
  ', eller les om egen server hos': ', or read about hosting your own server at',
  'Adresse (URL)': 'Address (URL)',
  'Offentlig HTTPS-adresse. Du kan skrive bare domenet eller ta med':
    'Public HTTPS URL. You can enter just the domain or include',
  'API-nøkkel': 'API key',
  'sk-... eller loynd_sk_...': 'sk-... or loynd_sk_...',
  'Fjern lagret nøkkel': 'Remove saved key',
  'Sendes som': 'Sent as',
  '. Lagres kryptert og vises aldri igjen.': '. Stored encrypted and never shown again.',
  'Medium-modell': 'Medium model',
  'Raskere modell for bilagslesing, fakturaforslag, KI-chat og analyser.':
    'Faster model for voucher reading, invoice drafts, AI chat, and analysis.',
  Modellnavn: 'Model name',
  'f.eks. medium eller qwen2.5:14b': 'e.g. medium or qwen2.5:14b',
  'Egen URL for Medium (valgfritt)': 'Custom URL for Medium (optional)',
  'Bruker hovedadressen hvis tom': 'Uses the main URL if blank',
  'Egen API-nøkkel for Medium (valgfritt)': 'Custom API key for Medium (optional)',
  'Bruker hovednøkkelen hvis tom': 'Uses the main key if blank',
  'Smart-modell': 'Smart model',
  'Større eller tenkende modell for vanskelige bilag, «Dyp analyse» og «KI-revisor».':
    'Larger or reasoning model for complex vouchers, "Deep analysis", and "AI auditor".',
  'f.eks. high eller qwen3:32b': 'e.g. high or qwen3:32b',
  'Egen URL for Smart (valgfritt)': 'Custom URL for Smart (optional)',
  'Egen API-nøkkel for Smart (valgfritt)': 'Custom API key for Smart (optional)',
  'Bruk egne adresser eller nøkler for Medium og Smart':
    'Use separate URLs or keys for Medium and Smart',
  'Avanserte innstillinger (JSON, Lite-modell og tidsgrense)':
    'Advanced settings (JSON, Lite model, and timeout)',
  'Overstyr «Lite»-nivået (valgfritt)': 'Override the "Lite" tier (optional)',
  'La stå tom for å beholde Myntos sin innebygde «Lite»-modell hos Løynd i Norge. Fyller du inn et modellnavn her, sendes også «Lite» og bakgrunnsmerking på «Analyse» til din egen server, inkludert bilder dersom modellen støtter vision.':
    'Leave blank to keep Myntos’s built-in "Lite" model hosted on Løynd in Norway. If you enter a model name here, "Lite" and background tagging on "Analysis" are also routed to your own server, including images if the model supports vision.',
  'La stå tom for innebygd Løynd': 'Leave blank for built-in Løynd',
  'Egen URL for Lite (valgfritt)': 'Custom URL for Lite (optional)',
  'Egen API-nøkkel for Lite (valgfritt)': 'Custom API key for Lite (optional)',
  'Ekstra JSON-parametere og headere': 'Extra JSON parameters and headers',
  'Ekstra JSON i forespørselen (': 'Extra JSON in the request (',
  'Slås sammen med JSON-kroppen til': 'Merged into the JSON body sent to',
  '. Sett en nøkkel til': '. Set a key to',
  'for å fjerne standardverdien (for eksempel': 'to remove the default value (for example',
  'Ekstra HTTP-headere som JSON (krypteres)': 'Extra HTTP headers as JSON (encrypted)',
  'Fjern lagrede headere': 'Remove saved headers',
  'Nyttig for Cloudflare Access, egne proxy-tokens eller ekstra autentisering. Verdiene vises aldri igjen etter lagring.':
    'Useful for Cloudflare Access, custom proxy tokens, or extra authentication. Values are never displayed again after saving.',
  'Tidsgrense i sekunder (valgfritt, 10–600)': 'Timeout in seconds (optional, 10–600)',
  'Standard (120 s for Medium, 300 s for Smart)': 'Default (120 s for Medium, 300 s for Smart)',
  'Hurtigoppsett med JSON': 'Quick setup with JSON',
  'Har du fått et ferdig JSON-oppsett fra Løynd on-prem, en kollega eller':
    'Received a ready-made JSON config from Løynd on-prem, a colleague, or',
  'selvhosting-guiden': 'the self-hosting guide',
  '? Lim det inn her for å fylle ut feltene over med et trykk.':
    '? Paste it here to populate the fields above in one click.',
  'Bruk JSON i skjemaet': 'Apply JSON to form',
  'Kopier oppsett som JSON (uten nøkler)': 'Copy config as JSON (without keys)',
  'Bruk denne KI-backenden for selskapet': 'Use this AI backend for the company',
  'Når egen KI-backend er på, sender Myntos bilagstekster, bilder (for modeller med vision-støtte), spørsmål og regnskapssammendrag for de konfigurerte nivåene direkte til adressen du oppgir. Tekstmodeller faller automatisk tilbake til innebygd Løynd-OCR i Norge (med mindre «Lite» også er overstyrt).':
    'When a custom AI backend is enabled, Myntos sends voucher text, images (for vision-capable models), prompts, and accounting summaries for the configured tiers directly to the endpoint you specify. Text-only models automatically fall back to built-in Løynd OCR in Norway (unless "Lite" is also overridden).',
  'Jeg forstår at regnskapsopplysninger og bilagstekster sendes til endepunktet jeg legger inn, og at selskapet selv har ansvaret for personvern og hvor serveren kjører (innenfor eller utenfor EØS).':
    'I understand that accounting data and voucher text are sent to the endpoint I enter, and that the company is responsible for privacy compliance and where the server is hosted (inside or outside the EEA).',
  'Tilbakestill til innebygd Løynd': 'Reset to built-in Løynd',
  'Trenger du hjelp med selvhosting?': 'Need help with self-hosting?',
  'Resultat fra tilkoblingstest': 'Connection test results',
  'OAuth 2.1 + PKCE-klienter': 'OAuth 2.1 + PKCE clients',
  'Claude, Claude Code, Cursor og andre MCP-klienter kobler seg vanligvis til automatisk med OAuth 2.1 når du legger inn':
    'Claude, Claude Code, Cursor, and other MCP clients usually connect automatically with OAuth 2.1 when you enter',
  'ChatGPT, Claude, Gemini, Claude Code, Cursor og andre MCP-klienter kobler seg vanligvis til automatisk med OAuth 2.1 når du legger inn':
    'ChatGPT, Claude, Gemini, Claude Code, Cursor, and other MCP clients usually connect automatically with OAuth 2.1 when you enter',
  '. Her kan du også registrere egne offentlige OAuth 2.1-klienter manuelt. Hver tilkobling får en selskapsbundet Myntos-tilgangsnøkkel som følger alle godkjenningsporter og sikkerhetsregler.':
    '. You can also register your own public OAuth 2.1 clients manually here. Each connection receives a company-scoped Myntos access token that respects all approval gates and security rules.',
  'Kopier metadata-URL': 'Copy metadata URL',
  'RFC 8414 metadata:': 'RFC 8414 discovery metadata:',
  '· Godkjenningsside:': '· Consent page:',
  '· Token-endepunkt:': '· Token endpoint:',
  'Navn på OAuth-klient': 'OAuth client name',
  'F.eks. Claude Desktop MCP eller Min Regnskapsapp': 'E.g. Claude Desktop MCP or My Accounting App',
  'Tillatte tilbakekoblingsadresser (redirect_uri, en per linje)':
    'Allowed redirect URIs (redirect_uri, one per line)',
  Krever: 'Requires',
  'eller lokal loopback (': 'or local loopback (',
  ') uten': ') without a',
  '-fragment.': ' fragment.',
  'Registrer OAuth-klient': 'Register OAuth client',
  'Du har ikke registrert noen OAuth 2.1-klienter ennå.':
    'You have not registered any OAuth 2.1 clients yet.',
  'Ekstern MCP-server (': 'Remote MCP server (',
  'Legg inn endepunktet under direkte i Claude, Claude Code eller Cursor for automatisk OAuth 2.1-innlogging, eller bruk en':
    'Enter the endpoint below directly in Claude, Claude Code, or Cursor for automatic OAuth 2.1 sign-in, or use a',
  'Legg inn endepunktet under direkte i ChatGPT, Claude, Gemini, Claude Code eller Cursor for automatisk OAuth 2.1-innlogging og innebygde kort for ubetalte fakturaer, kjøp og mva, eller bruk en':
    'Enter the endpoint below directly in ChatGPT, Claude, Gemini, Claude Code, or Cursor for automatic OAuth 2.1 sign-in and inline cards for unpaid invoices, purchases, and VAT, or use a',
  'Koble til ChatGPT, Claude eller Gemini med MCP':
    'Connect ChatGPT, Claude, or Gemini with MCP',
  'Lim inn MCP-adressen i ChatGPT, Claude, Gemini eller Cursor for automatisk OAuth 2.1-innlogging. Ingen nøkkel havner i samtalen, og alt følger dine rettigheter og godkjenninger.':
    'Paste the MCP address into ChatGPT, Claude, Gemini, or Cursor for automatic OAuth 2.1 sign-in. No key enters your chat, and everything follows your permissions and approvals.',
  'Kopier MCP-lenke': 'Copy MCP link',
  'MCP-oppsett': 'MCP setup',
  'Åpne i ChatGPT ↗': 'Open in ChatGPT ↗',
  'Bruker du ChatGPT, Claude, Gemini eller Cursor?':
    'Using ChatGPT, Claude, Gemini, or Cursor?',
  'Bruk MCP-adressen': 'Use the MCP address',
  'for automatisk OAuth 2.1-innlogging, eller lag en engangsnøkkel under for andre agenter og skript.':
    'for automatic OAuth 2.1 sign-in, or create a one-time key below for other agents and scripts.',
  'MCP-lenken er kopiert. Lim den inn i ChatGPT, Claude, Gemini eller Cursor.':
    'MCP link copied. Paste it into ChatGPT, Claude, Gemini, or Cursor.',
  'Kopier manuelt:': 'Copy manually:',
  '-nøkkel fra': ' token from',
  '. Hvert kall er strengt låst til nøkkelens ene selskap og omgår aldri godkjenningskøen.':
    '. Every call is strictly scoped to the key’s single company and never bypasses the approval queue.',
  'Kopier MCP-oppsett': 'Copy MCP config',
  'Endepunkt:': 'Endpoint:',
  '· Verktøy:': '· Tools:',
  'Sandkasseselskaper for utvikling': 'Sandbox companies for development',
  Demodata: 'Demo data',
  'Opprett et eget isolert sandkasseselskap (syntetisk org.nr. i 999-serien) ferdig fylt med kontoplan, kunder, leverandør, produkter, 5 bilag og 2 fakturautkast. Perfekt for å teste API, OAuth 2.1 og MCP uten å røre ekte regnskap.':
    'Create an isolated sandbox company (synthetic org. no. in the 999 series) pre-populated with a chart of accounts, customers, supplier, products, 5 vouchers, and 2 invoice drafts. Ideal for testing the API, OAuth 2.1, and MCP without touching real books.',
  'Navn på nytt sandkasseselskap (valgfritt)': 'Name for new sandbox company (optional)',
  'F.eks. Min API-sandkasse AS': 'E.g. My API Sandbox AS',
  'Opprett sandkasseselskap': 'Create sandbox company',
  'Du har ingen aktive sandkasseselskaper ennå.': 'You do not have any active sandbox companies yet.',
  'Andre utvikler- og integrasjonsverktøy': 'Other developer and integration tools',
  'Få signerte HTTPS-varsler til dine egne systemer når fakturaer utstedes, betales, bilag bokføres eller periodelåser endres.':
    'Receive signed HTTPS notifications in your own systems when invoices are issued or paid, vouchers are posted, or period locks change.',
  'Åpne Utgående webhooks': 'Open Outbound webhooks',
  'IP-låste servernøkler for nettbutikk eller fagsystem som skal utstede og sende fakturaer automatisk som EHF.':
    'IP-locked server keys for a webshop or business system that needs to issue and send invoices automatically as EHF.',
  'Åpne Integrasjoner': 'Open Integrations',
  'Gi ChatGPT, Claude, et eget skript eller din egen agent tilgang til å lese og føre i regnskapet via det offentlige API-et.':
    'Give ChatGPT, Claude, a custom script, or your own agent access to read and post in your books through the public API.',
  'Åpne Tilgang': 'Open Access',
  'API-portal, selvhosting og OpenAPI': 'API portal, self-hosting, and OpenAPI',
  'Interaktiv API-utforsker, hurtigstart med kodeeksempler, feilkodekatalog, guide til egen KI-modell og OpenAPI 3.1-spesifikasjonen.':
    'Interactive API explorer, quickstart with code examples, error code catalog, guide to self-hosting your own AI model, and the OpenAPI 3.1 specification.',
  'API-portal og utforsker': 'API portal & explorer',
  'Guide til selvhosting': 'Self-hosting guide',
  // Dynamic JS strings on /utvikler/
  'sk-... (valgfritt hvis serveren ikke krever nøkkel)':
    'sk-... (optional if the server does not require a key)',
  'Offentlig HTTPS-adresse. Du kan skrive bare domenet eller ta med /v1.':
    'Public HTTPS URL. You can enter just the domain or include /v1.',
  'Av (bruker innebygd Løynd)': 'Off (using built-in Løynd)',
  'Aktiv · Egen Løynd-nøkkel': 'Active · Custom Løynd key',
  'Aktiv · Egen KI-backend': 'Active · Custom AI backend',
  'Tidsgrense må være et heltall mellom 10 og 600 sekunder.':
    'Timeout must be a whole number between 10 and 600 seconds.',
  'Feltene er fylt ut fra JSON. Se over, test tilkoblingen og trykk «Lagre oppsett».':
    'Fields have been populated from JSON. Review, test the connection, and click "Save setup".',
  'Oppsettet er kopiert som JSON (uten hemmelige nøkler).':
    'Configuration copied as JSON (without secret keys).',
  'JSON-oppsettet er lagt i tekstfeltet over – kopier det derfra.':
    'The JSON configuration has been placed in the text box above. Copy it from there.',
  'Oppsettet er lagret og aktivert for selskapet.':
    'Configuration saved and enabled for this company.',
  'Oppsettet er lagret (egen KI-backend er slått av).':
    'Configuration saved (custom AI backend is turned off).',
  'Kunne ikke lagre oppsettet nå.': 'Could not save the configuration right now.',
  'Tester tilkobling …': 'Testing connection …',
  'Alle konfigurerte modeller svarte som forventet.':
    'All configured models responded as expected.',
  'Minst en modell feilet i testen. Se detaljene under.':
    'At least one model failed the test. See details below.',
  'Kunne ikke teste tilkoblingen nå.': 'Could not test the connection right now.',
  'Egen KI-backend er fjernet. Selskapet bruker nå innebygd Løynd igjen.':
    'Custom AI backend removed. The company now uses built-in Løynd again.',
  'Kunne ikke tilbakestille oppsettet nå.': 'Could not reset the configuration right now.',
  'Kopier client_id': 'Copy client_id',
  Tilbakekall: 'Revoke',
  'Kunne ikke tilbakekalle klienten.': 'Could not revoke the client.',
  'Åpne i Myntos': 'Open in Myntos',
  'Nullstill demodata': 'Reset demo data',
  'Nullstiller …': 'Resetting …',
  'Kunne ikke nullstille sandkassen.': 'Could not reset the sandbox.',
  'Kunne ikke slette sandkassen.': 'Could not delete the sandbox.',
  'Kopierte RFC 8414 metadata-URL.': 'Copied RFC 8414 metadata URL.',
  'MCP-konfigurasjon er kopiert til utklippstavlen.': 'MCP configuration copied to clipboard.',
  'Kopier JSON-oppsettet fra kodefeltet under.': 'Copy the JSON configuration from the code block below.',
  'Oppgi både navn og minst en gyldig redirect_uri.':
    'Enter both a name and at least one valid redirect_uri.',
  'Registrerer …': 'Registering …',
  'Ny OAuth 2.1-klient er registrert.': 'New OAuth 2.1 client registered.',
  'Kunne ikke registrere OAuth-klienten.': 'Could not register the OAuth client.',
  'Oppretter sandkasse …': 'Creating sandbox …',
  'Nytt sandkasseselskap med demodata er opprettet og klart for API/MCP-testing.':
    'A new sandbox company with demo data has been created and is ready for API/MCP testing.',
  'Kunne ikke opprette sandkasseselskap.': 'Could not create sandbox company.',
  'Kunne ikke laste utviklerinnstillingene.': 'Could not load developer settings.',
  'Fant ingen kjente felter i JSON-en. Bruk for eksempel base_url, medium_model og smart_model.':
    'No recognised fields found in JSON. Use e.g. base_url, medium_model, and smart_model.',

  // ============================================================================
  // /webhooks/: Outbound webhooks
  // ============================================================================
  'API-dokumentasjon': 'API documentation',
  'Motta signerte HTTPS-varsler til dine egne systemer når viktige hendelser skjer i regnskapet.':
    'Receive signed HTTPS notifications in your own systems when important events happen in the books.',
  'Henter webhooks …': 'Loading webhooks …',
  'Krever administrator- eller eierrolle': 'Requires administrator or owner role',
  'Du trenger rollen Administrator eller Eier i selskapet for å se eller konfigurere utgående webhooks.':
    'You need the Administrator or Owner role in this company to view or configure outbound webhooks.',
  'Sikkerhet og personvern': 'Security and privacy',
  'Hendelsene inneholder bare hendelses-ID, hendelsestype, selskaps-ID, tidspunkt og ressurs-ID, aldri personopplysninger, kundenavn, bilagstekster eller vedlegg. Selskapet velger selv mottakeradressen (som kan ligge utenfor EØS), og kun offentlige HTTPS-adresser godtas.':
    'Events contain only event ID, event type, company ID, timestamp, and resource ID, never personal data, customer names, voucher descriptions, or attachments. The company chooses the destination URL (which may be outside the EEA), and only public HTTPS addresses are accepted.',
  'Ny signeringshemmelighet': 'New signing secret',
  'Kopier hemmelighet': 'Copy secret',
  'Skjul hemmelighet': 'Hide secret',
  'Lagre denne hemmeligheten i mottakersystemet nå. Den vises bare denne gangen og kan ikke hentes frem senere. Trenger du en ny, kan du rotere hemmeligheten på endepunktet.':
    'Save this secret in your receiving system now. It is only shown this once and cannot be retrieved later. If you need a new one, you can rotate the secret on the endpoint.',
  som: 'as',
  'beregnet med HMAC-SHA256 over strengen': 'computed with HMAC-SHA256 over the string',
  '. Headerne': '. The headers',
  'oppgir hendelsestype og unik leverings-ID.': 'specify the event type and unique delivery ID.',
  'Nytt webhook-endepunkt': 'New webhook endpoint',
  'F.eks. Økonomi-integrasjon eller Slack-varsler':
    'E.g. Finance integration or Slack alerts',
  'Mottaker-URL (HTTPS)': 'Destination URL (HTTPS)',
  'Kun offentlige HTTPS-adresser tillates. Lokale og private nettverksadresser avvises.':
    'Only public HTTPS URLs are allowed. Local and private network addresses are rejected.',
  Hendelser: 'Events',
  'Aktivt endepunkt': 'Active endpoint',
  'Lagre endepunkt': 'Save endpoint',
  'Registrerte endepunkter': 'Registered endpoints',
  'Ingen webhook-endepunkter registrert ennå. Opprett et i skjemaet til venstre.':
    'No webhook endpoints registered yet. Create one using the form on the left.',
  Leveringslogg: 'Delivery log',
  Hendelse: 'Event',
  Forsøk: 'Attempts',
  Nyttelast: 'Payload',
  'Ingen leveringer registrert for dette endepunktet ennå. Trykk «Send test-hendelse» for å teste mottakeren.':
    'No deliveries recorded for this endpoint yet. Click "Send test event" to test the receiver.',
  // Dynamic JS strings on /webhooks/
  'Oppdater endepunkt': 'Update endpoint',
  Pauset: 'Paused',
  'Send test-hendelse': 'Send test event',
  'Roter hemmelighet': 'Rotate secret',
  Paus: 'Pause',
  'Vis JSON': 'View JSON',
  'Kunne ikke sende hendelsen på nytt.': 'Could not redeliver the event.',
  'Kunne ikke hente leveringsloggen.': 'Could not load the delivery log.',
  'Kunne ikke sende test-hendelse.': 'Could not send test event.',
  'Kunne ikke rotere hemmeligheten.': 'Could not rotate the secret.',
  'Kunne ikke oppdatere endepunktet.': 'Could not update the endpoint.',
  'Kunne ikke slette endepunktet.': 'Could not delete the endpoint.',
  'Kunne ikke opprette endepunktet.': 'Could not create the endpoint.',
  'Kunne ikke hente webhooks.': 'Could not load webhooks.',
  'Signeringshemmeligheten er kopiert til utklippstavlen.':
    'The signing secret has been copied to the clipboard.',
  'Kunne ikke kopiere automatisk. Merk teksten og kopier manuelt.':
    'Could not copy automatically. Select the text and copy it manually.',
  'Velg minst en hendelse som endepunktet skal motta.':
    'Select at least one event for the endpoint to receive.',
  'Faktura utstedt': 'Invoice issued',
  'Når en salgsfaktura blir utstedt og bokført.': 'When a sales invoice is issued and posted.',
  'Faktura betalt': 'Invoice paid',
  'Når en innbetaling registreres på en faktura.': 'When a payment is recorded on an invoice.',
  'Faktura kreditert': 'Invoice credited',
  'Når en hel eller delvis kreditnota utstedes.': 'When a full or partial credit note is issued.',
  'Faktura sendt (EHF)': 'Invoice sent (EHF)',
  'Når en faktura sendes elektronisk over Peppol.':
    'When an invoice is sent electronically over Peppol.',
  'Bilag bokført': 'Voucher posted',
  'Når et nytt bilag føres (betaling, sammensatt eller manuelt bilag).':
    'When a new voucher is posted (payment, split, or manual journal entry).',
  'Leverandørfaktura bokført': 'Supplier invoice posted',
  'Når en leverandørfaktura eller kreditnota føres på 2400.':
    'When a supplier invoice or credit note is posted to account 2400.',
  'Leverandørfaktura betalt': 'Supplier invoice paid',
  'Når en betaling registreres mot en leverandørfaktura.':
    'When a payment is recorded against a supplier invoice.',
  'Innkommende bilag mottatt': 'Incoming document received',
  'Når en EHF-faktura eller e-postfaktura lander i Innboks.':
    'When an EHF or email invoice arrives in Inbox.',
  'Periodelås endret': 'Period lock changed',
  'Når en regnskapsmåned låses eller låses opp.':
    'When an accounting month is locked or unlocked.',
  'Banktransaksjoner synkronisert': 'Bank transactions synced',
  'Når nye bokførte transaksjoner hentes fra tilkoblet bankkonto (PSD2).':
    'When new booked transactions are fetched from a connected bank account (PSD2).',
  'Bankbetaling oppdatert': 'Bank payment updated',
  'Når en PSD2-betaling eller lønnsutbetaling endrer status i banken.':
    'When a PSD2 payment or payroll payout changes status at the bank.',
  'Banksamtykke utløper': 'Bank consent expiring',
  'Når et PSD2-banksamtykke nærmer seg utløp eller er utløpt.':
    'When a PSD2 bank consent is expiring soon or has expired.',
  'Test-hendelse': 'Test event',
  'I kø': 'Queued',
  'Ingen leveringer': 'No deliveries',
  'Blokkert av sikkerhetssjekk (privat/lokal adresse)':
    'Blocked by security check (private/local address)',
  'Videresending avvist': 'Redirect rejected',
  'Tidsavbrudd mot mottaker': 'Timed out waiting for receiver',
  'Kunne ikke koble til mottaker': 'Could not connect to receiver',
  'Skriv inn en HTTPS-adresse for mottakeren.': 'Enter an HTTPS URL for the receiver.',
  'Adressen er ikke en gyldig URL (må begynne med https://).':
    'This address is not a valid URL (must start with https://).',
  'Webhook-adressen må bruke https:// (kryptert tilkobling).':
    'The webhook URL must use https:// (encrypted connection).',
  'Adressen kan ikke inneholde brukernavn eller passord.':
    'The URL cannot contain a username or password.',
  'Bruk et offentlig domenenavn (ikke localhost eller interne adresser).':
    'Use a public domain name (not localhost or internal addresses).',

  // /organisasjon/#ki: Compact Kronel banner above AI-off switch
  ', er 100 % gratis, manuelt og laget helt uten kunstig intelligens. Ta ut en regnskapsdump og flytt rett over når du vil.':
    ', is 100% free, manual, and built completely without artificial intelligence. Export an accounting dump and move straight over whenever you like.',
  'Ta ut regnskapsdump': 'Export accounting dump',

  // /nytt-selskap/ & /organisasjon/: Private individual without orgnr
  'Type regnskap': 'Accounting type',
  'Selskap eller privatperson': 'Company or individual',
  'Sett opp for et selskap med organisasjonsnummer, eller som privatperson uten firma for å sende faktura.':
    'Set up for a company with an organisation number, or as a private individual without a company to send invoices.',
  'Du fører ingen regnskap ennå. Å sette opp ett tar et minutt, både for selskaper med organisasjonsnummer og for privatpersoner uten firma som skal sende faktura.':
    'You have no books yet. Setting one up takes a minute, both for companies with an organisation number and for private individuals without a company who need to send invoices.',
  'Har du ikke firma eller organisasjonsnummer?': 'No company or organisation number?',
  'Sett opp som privatperson uten org.nr.': 'Set up as a private individual without org. no.',
  'Lag første faktura': 'Create first invoice',
  'Selskap (med org.nr.)': 'Company (with org. no.)',
  'Privatperson uten organisasjonsnummer': 'Private individual without an organisation number',
  'For deg som fakturerer grunnleie, festeavgift, privat utleie eller enkeltstående oppdrag uten enkeltpersonforetak eller selskap. Fakturaene viser navnet og adressen din i stedet for organisasjonsnummer, og personnummer trengs ikke. MVA, EHF og offentlige innleveringer er slått av, og du kan legge til organisasjonsnummer senere hvis du registrerer foretak.':
    'For invoicing ground leases, private rent, or occasional assignments without a sole proprietorship or company. Your invoices show your name and address instead of an organisation number, and no national ID number is needed. VAT, EHF, and government filings are turned off, and you can add an organisation number later if you register a business.',
  'Ola Nordmann': 'Alex Smith',
  'Navnet som skal stå som selger på fakturaene.':
    'The name that will appear as seller on your invoices.',
  'Navnet som står som selger på fakturaene.': 'The name that appears as seller on your invoices.',
  'Storgata 12': '12 Main Street',
  'Postadressen din, som vises på fakturaene.': 'Your postal address, shown on your invoices.',
  'Fyll inn navn og gateadresse for å fortsette.': 'Enter your name and street address to continue.',
  'Legg inn et 9-sifret organisasjonsnummer hvis du har registrert ENK eller AS og vil oppgradere fra privatprofil.':
    'Enter a 9-digit organisation number if you have registered a sole proprietorship or company and want to upgrade from a private profile.',
  'Ikke tilgjengelig uten org.nr.': 'Not available without an org. no.',
  'Privatperson uten organisasjonsnummer står ikke oppført i Enhetsregisteret.':
    'Private individuals without an organisation number are not listed in Enhetsregisteret.',
  'Endre opplysninger': 'Edit details',
  'Kontoplanen og regnskapsåret er på plass. Du kan opprette fakturaer uten mva med en gang.':
    'The chart of accounts and financial year are ready. You can create invoices without VAT right away.',

  // /drift/: Public status incidents management
  Driftsmeldinger: 'Status incidents',
  'Åpne /status/': 'Open /status/',
  '/status/': '/status/',
  Innlogging: 'Sign-in',
  'Check system status and uptime': 'Check system status and uptime',
  'Review security and encryption': 'Review security and encryption',
  'Publiser og oppdater offentlige driftsmeldinger eller planlagt vedlikehold som vises på':
    'Publish and update public status notices or scheduled maintenance displayed on',
  'F.eks. Planlagt databasevedlikehold': 'E.g. Planned database maintenance',
  Undersøker: 'Investigating',
  Identifisert: 'Identified',
  Overvåker: 'Monitoring',
  Påvirkning: 'Impact',
  'Mindre påvirkning': 'Minor impact',
  'Større avbrudd': 'Major outage',
  Vedlikehold: 'Maintenance',
  'Berørte komponenter': 'Affected components',
  Database: 'Database',
  Dokumentlager: 'Document storage',
  'EHF / Peppol': 'EHF / Peppol',
  'Altinn / Skatteetaten': 'Altinn / Skatteetaten',
  Meldingstekst: 'Message body',
  'Kort og konkret forklaring til kundene …': 'Short, clear update for customers …',
  'Publiser driftsmelding': 'Publish status notice',
  'Ingen driftsmeldinger publisert.': 'No status notices published.',
  'F.eks. Kari Nordmann eier 100 % av aksjene direkte (bekreftet mot aksjeeierbok).':
    'E.g. Alex Smith owns 100% of shares directly (verified against shareholder register).',
  'Vurdering av bransje, kontantandel, utenlandske transaksjoner og eventuelle avvik.':
    'Assessment of industry, cash share, cross-border transactions, and any anomalies.',
  '{ "temperature": 0.1, "reasoning_effort": "medium" }':
    '{ "temperature": 0.1, "reasoning_effort": "medium" }',
  '{ "CF-Access-Client-Id": "...", "CF-Access-Client-Secret": "..." }':
    '{ "CF-Access-Client-Id": "...", "CF-Access-Client-Secret": "..." }',
  '{ "provider": "custom", "base_url": "https://ki.mittselskap.no", "medium_model": "qwen2.5:14b", "smart_model": "qwen3:32b" }':
    '{ "provider": "custom", "base_url": "https://ai.mycompany.no", "medium_model": "qwen2.5:14b", "smart_model": "qwen3:32b" }',
  'https://ki.mittselskap.no': 'https://ai.mycompany.no',

  // --- Additional dynamic strings across /byraa/, /drift/, /nytt-selskap/, /organisasjon/ ---
  Bruker: 'User',
  Bokføring: 'Bookkeeping',
  Rådgivning: 'Advisory',
  'Ikke PEP-sjekket': 'Not PEP-screened',
  'Ikke sanksjonssjekket': 'Not sanctions-screened',
  'Legitimasjon OK': 'ID verified',
  'Reelle rettighetshavere OK': 'Beneficial owners verified',
  'PEP-treff': 'PEP match',
  'PEP OK': 'PEP clear',
  'Sanksjoner OK': 'Sanctions clear',
  'Ugyldig redirect_uri. Bare https:// eller lokal loopback-adresse (localhost/127.0.0.1) uten fragment er tillatt.':
    'Invalid redirect_uri. Only https:// or a local loopback address (localhost/127.0.0.1) without a fragment is allowed.',
  'Ugyldig OAuth redirect_uri.': 'Invalid OAuth redirect_uri.',
  'Svar fra KI': 'AI answer',
  'Oppdatert.': 'Updated.',
  'Fikk ikke hentet driftsmeldingene.': 'Could not load status notices.',
  'Kunne ikke oppdatere driftsmeldingen.': 'Could not update the status notice.',
  'Slette denne driftsmeldingen fra /status/?': 'Delete this status notice from /status/?',
  'Kunne ikke slette driftsmeldingen.': 'Could not delete the status notice.',
  'Fyll inn både tittel og meldingstekst.': 'Enter both a title and a message body.',
  'Publiserer driftsmelding …': 'Publishing status notice …',
  'Driftsmeldingen er publisert på /status/.': 'The status notice has been published on /status/.',
  'Kunne ikke publisere driftsmeldingen.': 'Could not publish the status notice.',
  'Modell jobber': 'Model working',
  'Modell starter': 'Model starting',
  'Modell stoppet': 'Model stopped',
  'Ingen modell jobber': 'No model working',
  'Aktiver e-faktura (EHF)': 'Activate e-invoicing (EHF)',
  'ikke mva-registrert': 'not VAT-registered',
  'registrert konkurs': 'registered bankrupt',
  'under avvikling': 'under liquidation',
  'under tvangsavvikling': 'under compulsory liquidation',
  'Gi fra deg tilgangen til dette regnskapet? Du kommer ikke inn i det igjen uten en ny invitasjon.':
    'Give up your access to these books? You will not be able to enter them again without a new invitation.',
  'Fikk ikke hentet tilkoblede e-postbokser.': 'Could not load connected mailboxes.',
  'Navn kan ikke være tomt.': 'Name cannot be empty.',
  'Fyll inn e-postadresse, IMAP-tjener og passord før du kobler til.':
    'Enter email address, IMAP server, and password before connecting.',

  // --- Route help fallback & Kontohjelp drawer helpers (lib/kontohjelp.ts) ---
  'Her ser du årets tall, bankbeholdning, neste frister og snarveier til alle sidene i Myntos.':
    "Here you see this year's figures, bank balance, upcoming deadlines, and shortcuts to every page in Myntos.",
  'Bokfør (kontantstrøm)': 'Post (cash flow)',
  'Før inn- og utbetalinger med bilag. Last opp kvittering eller PDF for forslag, eller søk under for å finne riktig konto og mva-kode.':
    'Record incoming and outgoing payments with receipts. Upload a receipt or PDF for suggestions, or search below to find the right account and VAT code.',
  'Lag og send salgsfakturaer (PDF og EHF), lag kreditnota, følg innbetalinger, send purring og bokfør tap på fordring.':
    'Create and send sales invoices (PDF and EHF), issue credit notes, track payments, send reminders, and write off bad debts.',
  'Lag tilbud og ordrebekreftelser og gjør dem om til fakturautkast med ett klikk.':
    'Create quotes and order confirmations and convert them into invoice drafts in one click.',
  'Lagre faste varer og tjenester med nettopris, mva-kode og salgskonto.':
    'Save recurring goods and services with net price, VAT code, and revenue account.',
  'Før timer per prosjekt, legg inn utlegg med påslag og fakturer ufakturerte timer.':
    'Log hours per project, add expenses with markup, and invoice unbilled time.',
  'Registrer ubetalte leverandørfakturaer på 2400 og hold oversikt over forfall og betaling.':
    'Record unpaid supplier invoices on account 2400 and track due dates and payments.',
  'Innboks (EHF og e-post)': 'Inbox (EHF and email)',
  'Kontroller og bokfør leverandørfakturaer mottatt som e-faktura (EHF) eller på e-post.':
    'Review and post supplier invoices received as e-invoices (EHF) or by email.',
  'Importer camt.053 fra banken, koble linjer til bilag/fakturaer og lag bankregler.':
    'Import camt.053 bank statements, match lines to vouchers or invoices, and create bank rules.',
  'Før reiseregninger med 2026-satser, utlegg mot 2910 og ENK-kjørebok (inntil 6 000 km).':
    'Record travel expense claims with 2026 rates, outlays against 2910, and ENK mileage logs (up to 6,000 km).',
  'Kjør fastlønn med skattekort, feriepenger, AGA og OTP. Fra 2026 betales forskuddstrekk direkte til Skatteetaten.':
    "Run fixed payroll with tax cards, holiday pay, employer's NIC (AGA), and OTP. From 2026, withholding tax is paid directly to Skatteetaten.",
  'Send månedlig A02 til Skatteetaten, sjekk betalings-KID i A03 og avstem A07.':
    'Submit monthly A02 returns to Skatteetaten, check payment KID in A03, and reconcile A07.',
  'Kontroller mva-grunnlaget for terminen, sjekk avvik og send meldingen via Altinn.':
    'Review the VAT basis for the period, check discrepancies, and submit the return via Altinn.',
  'Før tap på krav, privat uttak og justering av fradrag på kapitalvarer.':
    'Post bad-debt VAT relief, private withdrawals, and capital goods VAT adjustments.',
  'Regnskap og rapporter': 'Accounting and reports',
  'Resultatregnskap, balanse, saldobalanse, hovedbok, reskontro og mva-spesifikasjon.':
    'Income statement, balance sheet, trial balance, general ledger, sub-ledgers, and VAT specification.',
  'Sett opp års- og månedsbudsjett og følg avvik mot faktiske regnskapstall.':
    'Set up annual and monthly budgets and track variances against actual figures.',
  'Følg utviklingen mot i fjor og bruk KI-revisor til å finne mulige feilføringer.':
    'Compare performance against last year and use the AI auditor to catch potential mispostings.',
  'Fordel forskuddsbetalte kostnader (1700) og uopptjent inntekt (2970) over måneder.':
    'Spread prepaid expenses (1700) and deferred revenue (2970) evenly across months.',
  'Lås avstemte måneder og se hendelsesloggen for alle endringer i bøkene.':
    'Lock reconciled months and inspect the event log for all changes in the books.',
  'Registrer driftsmidler fra 30 000 kr, beregn saldoavskrivning og før salg/utrangering.':
    'Register fixed assets from NOK 30,000, calculate declining-balance depreciation, and post disposals or write-offs.',
  'Beregn skatt, disponering og avslutt året slik at skattemelding og årsregnskap kan lages.':
    'Calculate tax, allocate profit or loss, and close the year so the tax return and annual accounts can be prepared.',
  'Bygg næringsspesifikasjon og skattemelding for AS eller ENK og lever via Altinn.':
    'Build the business specification and tax return for AS or ENK and submit via Altinn.',
  'Registrer eide aksjer og fond med fritaksmetoden og årlige formuesverdier for fast eiendom og aksjer.':
    'Record owned shares and funds under the participation exemption method, plus annual wealth values for real estate and shares.',
  'Oppdater aksjeeierboken, registrer utbytte og lever RF-1086 innen 31. januar.':
    'Update the shareholder register, record dividends, and submit RF-1086 by 31 January.',
  'Lag årsregnskap med noter og protokoller og send til Regnskapsregisteret via Altinn 3.':
    'Prepare annual accounts with notes and minutes and submit to Regnskapsregisteret via Altinn 3.',
  'Følg resultatet per avdeling, prosjekt eller NIBIO-driftsgren.':
    'Track profit and loss by department, project, or NIBIO farm enterprise.',
  'Hold oversikt over kunder og leverandører med organisasjonsnummer og adresse.':
    'Keep track of customers and suppliers with organisation numbers and addresses.',
  'Alle lovpålagte frister for mva, a-melding, skatt og årsregnskap, med .ics-kalender.':
    'All statutory deadlines for VAT, A-melding, tax, and annual accounts, with an .ics calendar feed.',
  'Les meldinger fra Altinn Dialogporten og sjekk åpne krav hos Skatteetaten.':
    'Read messages from Altinn Dialogporten and check open claims with Skatteetaten.',
  'SAF-T og dataeksport': 'SAF-T and data export',
  'Eksporter SAF-T Financial, komplett ZIP-arkiv med bilag og § 7-5-melding.':
    'Export SAF-T Financial, a complete ZIP archive with attachments, and a § 7-5 notice.',
  'Samlet oversikt over alle klienter du har tilgang til, med status og Altinn-import.':
    'Combined overview of all clients you have access to, with status and Altinn import.',
  'Send signerte sanntidsvarsler til egne systemer ved fakturaer, betalinger og bilag.':
    'Send signed real-time notifications to your own systems for invoices, payments, and vouchers.',
  'Bankkontonumre, mva-status, e-faktura (EHF), medlemmer, revisor, KI og API-nøkler.':
    'Bank account numbers, VAT status, e-invoicing (EHF), members, auditor, AI, and API keys.',
  'Forventet kontantstrøm og banksaldo de neste 30 til 180 dagene.':
    'Projected cash flow and bank balance for the next 30 to 180 days.',
  'Importer Vipps/Stripe/Klarna-oppgjør eller bokfør dagsoppgjør (Z-rapport).':
    'Import Vipps, Stripe, or Klarna settlements, or post daily cash Z-reports.',
  'Låneregister med nedbetalingsplan, terminbokføring og utbytte for AS (8920/2800).':
    'Loan register with repayment schedule, instalment posting, and dividends for AS (8920/2800).',
  'Godkjenningsflyt med beløpsgrenser, to-trinns attestering og betalingsblokkering.':
    'Approval workflow with amount thresholds, two-step authorisation, and payment blocking.',
  'Avstemming og skatteoppgjør': 'Reconciliation and tax settlement',
  'Kontroller alle nøkkelkonti, eksporter revisorpakke (ZIP) og bokfør skatteoppgjør.':
    'Check all key accounts, export an auditor package (ZIP), and post the tax settlement.',
  'Legg inn startbalansen fra forrige regnskapsår eller importer fra SAF-T.':
    'Enter opening balances from the previous financial year or import them from SAF-T.',
  'Hent fra tidligere program': 'Import from previous program',
  'Ta med tidligere år fra Fiken, Tripletex, PowerOffice Go eller Conta via SAF-T.':
    'Bring over previous years from Fiken, Tripletex, PowerOffice Go, or Conta via SAF-T.',
  'Før frie debet- og kreditposteringer med skriftlig begrunnelse.':
    'Post free-form debit and credit entries with a written explanation.',
  'Kontroller og godkjenn eller avvis handlinger forberedt av en tilkoblet KI-agent.':
    'Review and approve or decline actions prepared by a connected AI agent.',
  'KI-samtale med regnskapet': 'AI chat with your books',
  'Still spørsmål om regnskapet i vanlig norsk. Kjører i Norge og EU uten modelltrening.':
    'Ask questions about your books in plain language. Runs in Norway and the EU with no model training.',
  'mva-oppgjør': 'VAT settlement',
  'pc under 30 000': 'PC under NOK 30,000',
  'tap på fordring': 'bad debt write-off',
  'forskudd fra kunde': 'customer prepayment',
  'lån og renter': 'loans and interest',
  kilometergodtgjørelse: 'mileage allowance',
  'gaver til ansatte': 'employee gifts',
  'salg av driftsmiddel': 'sale of fixed asset',
  'mat på jobb': 'meals at work',
  'over 30000': 'over NOK 30,000',
  'betale mva': 'pay VAT',

  // --- PSD2 status indicators on /klienter/, /organisasjon/, and /drift/ ---
  '1 bankkonto (PSD2)': '1 bank account (PSD2)',
  '1 bankkonto (direkte tilkobling)': '1 bank account (direct connection)',
  'Banksamtykke utløpt': 'Bank consent expired',
  'Banksamtykke utløper snart': 'Bank consent expiring soon',
  'Banksamtykke venter': 'Bank consent pending',
  '1 betaling venter på BankID': '1 payment awaiting BankID',
  'Bankkobling (PSD2) · utløpt': 'Bank connection (PSD2) · expired',
  'Bankkobling (PSD2) · utløper snart': 'Bank connection (PSD2) · expiring soon',
  'Bedrifter godkjent (onboarding)': 'Companies approved (onboarding)',
  'Aktive samtykker og kontoer': 'Active consents and accounts',
  'Betalinger (siste 30 dager)': 'Payments (last 30 days)',
  'Ventende betalinger nå': 'Pending payments now',
  'Innkommende ZTL-webhooks (siste 24 t)': 'Inbound ZTL webhooks (last 24 h)',

  // --- /organisasjon/#oppsett guided setup checklist ---
  'Fremdrift i oppsett for selskapet': 'Company setup progress',
  'Bare eiere og administratorer kan fullføre oppsettet for selskapet. Listen under viser hva som er på plass og hva som gjenstår.':
    'Only owners and administrators can complete company setup. The list below shows what is in place and what remains.',
  'Alt grunnleggende oppsett er på plass for dette selskapet.':
    'All core setup is complete for this company.',
  'Hoppet over': 'Skipped',
  'Vis i varsel igjen': 'Show in badge again',
  'Vi fikk ikke hentet oppsettsstatus for selskapet.':
    'Could not load the setup status for the company.',
  'Legg til bankkonto': 'Add bank account',
  'Registrer minst ett kontonummer for selskapet slik at du kan sende fakturaer og avstemme bankbevegelser.':
    'Register at least one bank account number for the company so you can issue invoices and reconcile bank transactions.',
  'Administrer kontoer': 'Manage accounts',
  'Legg til kontonummer': 'Add account number',
  'Gateadresse, postnummer og poststed må stå på alle fakturaer og brukes ved registrering for e-faktura.':
    'Street address, postal code, and city must appear on all invoices and are used when registering for e-invoicing.',
  'Se adresse': 'View address',
  'Legg til adresse': 'Add address',
  'Legg til firmalogo': 'Add company logo',
  'Last opp logoen til selskapet så den vises på fakturaer, tilbud og i selskapsvelgeren.':
    'Upload the company logo so it appears on invoices, quotes, and in the company switcher.',
  'Administrer firmalogo': 'Manage company logo',
  'Krever betalt plan': 'Requires paid plan',
  'Ikke inkludert i gratis prøveperiode.': 'Not included in the free trial.',
  'Les mer her': 'Read more here',
  'Koble selskapets bankkontoer direkte for automatisk kontoutskrift, sanntidssaldo og direkte betalinger med BankID. Dette koster oss et fast månedsgebyr per tilkoblet selskap, men du kan alltid laste opp kontoutskrifter manuelt (camt.053) gratis.':
    'Connect the company bank accounts directly for automatic statements, real-time balances, and direct BankID payments. This costs us a fixed monthly fee per connected company, but you can always upload bank statements manually (camt.053) for free.',
  'Bekreft selskapet i Altinn': 'Verify the company in Altinn',
  'Vis gjennom ID-porten eller Altinn at du kan opptre for selskapet. Kreves for å aktivere e-faktura (EHF).':
    'Prove via ID-porten or Altinn that you may act for the company. Required to enable e-invoicing (EHF).',
  'Registrer selskapet på Peppol for å sende og eventuelt motta e-faktura (EHF) direkte i Myntos.':
    'Register the company on Peppol to send and optionally receive e-invoices (EHF) directly in Myntos.',
  'Aktiv for sending av EHF. Mottak kan slås på når du vil.':
    'Active for sending EHF. Receiving can be turned on whenever you like.',
  'Administrer e-faktura': 'Manage e-invoicing',
  'Aktiver e-faktura': 'Enable e-invoicing',
  'Koble til Altinn (systembruker)': 'Connect to Altinn (system user)',
  'Gi Myntos tilgang i Altinn for elektronisk skattekort, frister, meldinger fra Skatteetaten, a-melding, RF-1086 og årsregnskap.':
    'Grant Myntos access in Altinn for electronic tax cards, deadlines, Skatteetaten notices, A-melding, RF-1086, and annual accounts.',
  'Forespørselen venter på godkjenning i Altinn.':
    'The request is waiting for approval in Altinn.',
  'Administrer Altinn': 'Manage Altinn',
  'Fullfør i Altinn': 'Complete in Altinn',
  'Koble til Altinn': 'Connect to Altinn',
  'Koble selskapets bankkontoer direkte for automatisk kontoutskrift, sanntidssaldo og direkte betalinger med BankID.':
    'Connect the company bank accounts directly for automatic statements, real-time balances, and direct BankID payments.',
  'Banksamtykket utløper snart og bør fornyes med BankID.':
    'The bank consent is expiring soon and should be renewed with BankID.',
  'Banksamtykket venter på godkjenning med BankID.':
    'The bank consent is waiting for BankID approval.',
  'Banksamtykket er utløpt og må fornyes med BankID.':
    'The bank consent has expired and must be renewed with BankID.',
  'Selskapsgodkjenningen er ferdig. Opprett banksamtykke med BankID for å koble til kontoene.':
    'Company approval is complete. Create a bank consent with BankID to connect your accounts.',
  'Selskapsgodkjenningen er påbegynt. Fullfør signeringen for å koble til banken.':
    'Company approval has been started. Finish signing to connect your bank.',
  'Fullfør bankintegrasjon': 'Finish bank integration',
  'Forny bankintegrasjon': 'Renew bank integration',
  'Koble til bank': 'Connect bank',
  'Sett opp bankintegrasjon': 'Set up bank integration',

  // --- /organisasjon/#tilkoblinger & #bankintegrasjon ---
  'Koble selskapets bankkontoer til Myntos for sanntidssaldo og automatisk kontoutskriftssynk. Godkjennes direkte med BankID i banken.':
    'Connect your company bank accounts to Myntos for real-time balances and automatic statement sync. Approved directly with BankID at your bank.',
  'Vil du også sende betalinger direkte fra Myntos? Det aktiverer du i neste steg etter at banken er koblet til.':
    'Want to send payments directly from Myntos too? You can enable that in the next step after connecting your bank.',
  'Selskapsgodkjenning hos ZTL er allerede påbegynt for dette organisasjonsnummeret. Fullfør oppsettet hos ZTL for å koble til selskapets bankkontoer og betalinger.':
    'Company approval at ZTL has already been started for this organisation number. Complete setup at ZTL to connect your company bank accounts and payments.',
  'Når selskapsgodkjenningen er fullført, kobler du til bankkontoen med BankID her i Myntos. Trenger du hjelp, kontakt kontakt@myntos.no.':
    'Once company approval is complete, connect your bank account with BankID right here in Myntos. Need help? Contact kontakt@myntos.no.',
  'Koble selskapets bankkontoer direkte til Myntos for sanntidssaldo, automatisk transaksjonssynkronisering til bankavstemming og direkte betalinger med BankID.':
    'Connect the company bank accounts directly to Myntos for real-time balances, automatic transaction sync into bank reconciliation, and direct payments with BankID.',
  'Bare eiere og administratorer kan sette opp eller endre bankintegrasjon for selskapet.':
    'Only owners and administrators can set up or change bank integration for this company.',
  'Kun kontoutskrifter og saldo': 'Bank feeds and balances only',
  'Start oppsett hos ZTL ↗': 'Start setup at ZTL ↗',
  'Fortsett oppsett hos ZTL ↗': 'Continue setup at ZTL ↗',
  'Åpne signering hos ZTL ↗': 'Open signing at ZTL ↗',
  'Selskapsgodkjenningen hos ZTL er startet. Fullfør kundekontroll og BankID-signering, og oppdater status.':
    'Company approval at ZTL has started. Complete KYC and BankID signing, then refresh status.',
  'Vil du også betale fra Myntos?': 'Want to pay directly from Myntos too?',
  'Aktiver direkte betaling av faktura, lønn og MVA. Eksisterende bankkoblinger og kontoer beholdes. Krever engangs kundekontroll hos vår betalingspartner ZTL (åpnes eksternt).':
    'Enable direct payment of invoices, payroll, and VAT. Existing bank connections and accounts are kept. Requires one-time KYC approval at our payment partner ZTL (opens externally).',
  'Direkte betalinger (pågår)': 'Direct payments (in progress)',
  'Fullfør kundekontroll og BankID-signering hos ZTL. Kontoutskrifter og saldo fungerer som normalt i mellomtiden.':
    'Complete KYC and BankID signing at ZTL. Bank feeds and balances continue working normally in the meantime.',
  'Full bankintegrasjon': 'Full bank integration',
  'Kontoutskrifter og saldo er aktivert. Koble til bankkontoen med BankID under.':
    'Bank feeds and balances are enabled. Connect your bank account with BankID below.',
  'Kontoutskrifter og saldo er klart. Trykk «Koble til bank» for å koble til selskapets bankkonto med BankID.':
    'Bank feeds and balances are ready. Click "Connect bank" to link your company bank account with BankID.',
  'Full bankintegrasjon er klar. Trykk «Koble til bank» for å koble til selskapets bankkonto med BankID.':
    'Full bank integration is ready. Click "Connect bank" to link your company bank account with BankID.',
  'Bankintegrasjonen er aktiv med sanntidssaldo og automatisk kontoutskriftssynk.':
    'Bank integration is active with real-time balances and automatic statement sync.',
  'Selskapet er koblet til med kun kontoutskrifter og saldo. Start oppsett hos vår betalingspartner ZTL for å betale faktura, lønn og MVA direkte fra Myntos.':
    'The company is connected for bank feeds and balances only. Start setup at our payment partner ZTL to pay invoices, payroll, and VAT directly from Myntos.',
  'Selskapsgodkjenning startet. Åpner ZTL i ny fane …':
    'Company approval started. Opening ZTL in a new tab …',
  'Selskapsgodkjenning startet. Sender deg videre til ZTL …':
    'Company approval started. Redirecting you to ZTL …',
  'Aktivering av utenlandsbetalinger er startet. Sender deg videre til ZTL …':
    'Enablement of international payments has started. Redirecting you to ZTL …',
  'Åpne signering ↗': 'Open signing ↗',
  'Koble til bank med BankID': 'Connect bank with BankID',
  'Samtykket er personlig, gjelder per bank og organisasjonsnummer, og varer normalt i 180 dager. Når samtykket er gyldig, hentes autoriserte kontoer automatisk.':
    'Consent is personal, applies per bank and organisation number, and normally lasts 180 days. Once valid, authorised accounts are fetched automatically.',
  Bankland: 'Bank country',
  'Danmark (DK)': 'Denmark (DK)',
  'Sverige (SE)': 'Sweden (SE)',
  'Henter støttede banker …': 'Loading supported banks …',
  Bankgren: 'Bank branch',
  'Bruker-ID i banken': 'Bank user ID',
  'Hvor finner jeg denne?': 'Where do I find this?',
  'F.eks. fødselsnummer eller bankens bruker-ID':
    'E.g. national ID number or bank user ID',
  'Fødselsnummer (11 siffer)': 'National ID number (11 digits)',
  '11 siffer uten mellomrom': '11 digits without spaces',
  'Slik kobler du til privatkonto i DNB (ENK)':
    'How to connect a personal account in DNB (ENK)',
  'For privatkonto brukt i enkeltpersonforetak (ENK) bruker du ditt 11-sifrede fødselsnummer uten mellomrom.':
    'For a personal account used in a sole proprietorship (ENK), enter your 11-digit national ID number without spaces.',
  'Skriv inn ditt 11-sifrede fødselsnummer uten mellomrom.':
    'Enter your 11-digit national ID number without spaces.',
  'Har du bedriftskonto i DNB Bedrift, velg «Bedriftskonto (BUSINESS)» og bruk din 7-tegns bruker-ID (f.eks. TB12345).':
    'If you have a DNB Business account, choose "Business account (BUSINESS)" and use your 7-character user ID (e.g. TB12345).',
  'Bruker-ID i DNB Bedrift': 'DNB Business user ID',
  'F.eks. TB12345 eller TX12345': 'E.g. TB12345 or TX12345',
  'Slik finner du bruker-ID i DNB Bedrift': 'How to find your DNB Business user ID',
  'DNB Bedrift bruker en 7-tegns bruker-ID (2 bokstaver og 5 siffer, f.eks. TB12345 eller TX12345), ikke fødselsnummer.':
    'DNB Business uses a 7-character user ID (2 letters and 5 digits, e.g. TB12345 or TX12345), not your national ID number.',
  'Logg inn på dnb.no med BankID og gå til Nettbank Bedrift.':
    'Sign in to dnb.no with BankID and open Nettbank Bedrift.',
  'Din bruker-ID (2 bokstaver og 5 siffer) står under navnet ditt på forsiden eller i brukermenyen.':
    'Your user ID (2 letters and 5 digits) appears under your name on the start page or in the user menu.',
  'Skriv den inn over (små eller store bokstaver går fint) og trykk «Start bankkobling».':
    'Enter it above (uppercase or lowercase both work) and click "Start bank connection".',
  'Bruker-ID i Danske Bank District': 'Danske Bank District user ID',
  'F.eks. 222222 eller 2A2222': 'E.g. 222222 or 2A2222',
  'Slik finner du bruker-ID i Danske Bank District':
    'How to find your Danske Bank District user ID',
  'Danske Bank District bruker en egen 6-tegns bruker-ID (vanligvis 6 siffer, eller 5 siffer og 1 bokstav).':
    'Danske Bank District uses a dedicated 6-character user ID (typically 6 digits, or 5 digits and 1 letter).',
  'Logg inn i Danske Bank District og gå til Brukeradministrasjon, eller sjekk velkomstbrevet for District og e-SafeID.':
    'Sign in to Danske Bank District and open User administration, or check your welcome letter for District and e-SafeID.',
  'Skriv inn bruker-ID-en i feltet over og fullfør godkjenningen med BankID.':
    'Enter the user ID in the field above and complete approval with BankID.',
  'Bruker-ID i Danske Bank (eBanking)': 'Danske Bank user ID (eBanking)',
  'Fødselsnummer (11 siffer) eller bruker-ID': 'National ID (11 digits) or user ID',
  'Slik finner du bruker-ID i Danske Bank': 'How to find your Danske Bank user ID',
  'For Danske Bank Business eBanking bruker du normalt ditt 11-sifrede fødselsnummer (uten mellomrom) eller bruker-ID fra eBanking.':
    'For Danske Bank Business eBanking, normally enter your 11-digit national ID number (without spaces) or your eBanking user ID.',
  'Prøv først med ditt 11-sifrede fødselsnummer uten mellomrom.':
    'Try your 11-digit national ID number without spaces first.',
  'Bruker selskapet Danske Bank District i stedet, bytt «Bankgren» til District og bruk din 6-tegns District bruker-ID.':
    'If the company uses Danske Bank District instead, switch "Bank branch" to District and use your 6-character District user ID.',
  'Fødselsnummer eller Nordea bruker-ID': 'National ID or Nordea user ID',
  '11 siffer (fødselsnummer)': '11 digits (national ID)',
  'Slik finner du bruker-ID i Nordea': 'How to find your Nordea user ID',
  'I Nordea Business bruker du normalt ditt 11-sifrede fødselsnummer uten mellomrom. Større avtaler i Nordea Corporate Netbank kan bruke egen bruker-ID.':
    'In Nordea Business, normally enter your 11-digit national ID number without spaces. Larger agreements in Nordea Corporate Netbank may use a dedicated user ID.',
  'For vanlig Nordea Business: skriv inn ditt 11-sifrede fødselsnummer uten mellomrom.':
    'For standard Nordea Business: enter your 11-digit national ID number without spaces.',
  'For Nordea Corporate Netbank: logg inn i Corporate Netbank og hent din bruker-ID fra brukerprofilen.':
    'For Nordea Corporate Netbank: sign in to Corporate Netbank and copy your user ID from your user profile.',
  'Slik kobler du til med fødselsnummer': 'How to connect with your national ID number',
  'De fleste norske banker (blant annet SpareBank 1, Eika, Handelsbanken, BN Bank og lokalbanker) bruker ditt 11-sifrede fødselsnummer ved PSD2-samtykke.':
    'Most Norwegian banks (including SpareBank 1, Eika, Handelsbanken, BN Bank, and local savings banks) use your 11-digit national ID number for PSD2 consent.',
  'Personen må ha kontotilgang i bedriftsnettbanken, og banken må ha åpnet kontoen for Open Banking (PSD2).':
    'The person must have account access in corporate online banking, and the bank must have Open Banking (PSD2) enabled on the agreement.',
  'Godkjenn samtykket med BankID når bankens side åpnes.':
    'Approve the consent with BankID when your bank page opens.',
  'Bruker-ID eller personnummer i banken': 'Bank user ID or personal ID number',
  'Slik finner du bruker-ID i banken': 'How to find your bank user ID',
  'Oppgi bruker-ID-en, e-postadressen eller personnummeret du bruker for å logge inn på bedriftens konto i valgt bank.':
    'Enter the user ID, email address, or personal ID number you use to sign in to the company account at the selected bank.',
  'Sjekk innloggings-ID eller brukerprofil i nettbanken for valgt bank.':
    'Check your login ID or user profile in online banking for the selected bank.',
  'Skriv inn bruker-ID-en over uten mellomrom og fullfør godkjenningen i banken.':
    'Enter the user ID above without spaces and complete approval at your bank.',
  'DNB Bedrift krever din 7-tegns bruker-ID (2 bokstaver og 5 siffer, f.eks. TB12345 eller TX12345), ikke fødselsnummer.':
    'DNB Business requires your 7-character corporate user ID (2 letters and 5 digits, e.g. TB12345 or TX12345), not your national ID number.',
  Kontotype: 'Account type',
  'Bedriftskonto (BUSINESS)': 'Business account (BUSINESS)',
  'Privatkonto for ENK (PRIVATE)': 'Personal account for sole proprietor (PRIVATE)',
  'Knytt til registrert bankkonto (valgfritt)': 'Link to registered bank account (optional)',
  'Alle registrerte kontoer': 'All registered accounts',
  Gyldighetstid: 'Validity period',
  '180 dager (anbefalt PSD2 RTS)': '180 days (recommended PSD2 RTS)',
  'Start bankkobling': 'Start bank connection',
  'Skann QR-koden med bankappen for å fullføre godkjenning:':
    'Scan the QR code with your banking app to complete approval:',
  'Avansert: samtykker, kontoer, gebyravtale og direkte betalinger':
    'Advanced: consents, accounts, fee agreement, and direct payments',
  Tilkoblingsmodus: 'Connection mode',
  'Kun kontoinformasjon (AIS)': 'Account information only (AIS)',
  'Henter kun sanntidssaldo og automatiske kontoutskrifter til bankavstemming, uten direkte bankbetalinger. Standard er av (full bankintegrasjon med både kontoutskrifter og direkte BankID-betalinger).':
    'Fetches only real-time balances and automatic bank statements for bank reconciliation, without direct bank payments. Off by default (full bank integration with both statements and direct BankID payments).',
  'Aktiver kun kontoinformasjon (AIS)': 'Enable account information only (AIS)',
  'Oppgrader til full bankintegrasjon': 'Upgrade to full bank integration',
  'Full bankintegrasjon (kontoinformasjon og direkte betalinger) er aktiv for dette selskapet.':
    'Full bank integration (account information and direct payments) is active for this company.',
  'Oppgradering starter selskapsgodkjenning med BankID for å slå på direkte bankbetalinger.':
    'Upgrading starts company approval with BankID to enable direct bank payments.',
  'Selskapet bruker kun kontoinformasjon (AIS). Fjern avkrysningen over hvis du vil oppgradere til full bankintegrasjon med direkte betalinger.':
    'The company uses account information only (AIS). Uncheck the box above if you want to upgrade to full bank integration with direct payments.',
  'Med kun kontoinformasjon (AIS) aktiveres selskapet med en gang uten egen betalingsavtale.':
    'With account information only (AIS), the company is activated immediately without a separate payment agreement.',
  'Kun kontoinformasjon (AIS) er aktivert. Koble til banken med BankID under.':
    'Account information only (AIS) is enabled. Connect your bank with BankID below.',
  'Banksamtykker (BankID)': 'Bank consents (BankID)',
  'Forny samtykker og styr automatisk kontoutskriftssynk.':
    'Renew consents and control automatic bank statement sync.',
  'Ingen aktive': 'None active',
  '1 aktivt': '1 active',
  'Nytt banksamtykke': 'New bank consent',
  'Ingen aktive bankkoblinger ennå. I mellomtiden kan du importere':
    'No active bank connections yet. In the meantime you can import',
  'camt.053-kontoutskrifter': 'camt.053 bank statements',
  'og OCR/camt.054-filer manuelt.': 'and OCR/camt.054 files manually.',
  'Tilkoblede bankkontoer og transaksjonssynk': 'Connected bank accounts and transaction sync',
  'Registrer kontoer i selskapet og hent bokførte bevegelser.':
    'Register accounts in the company and fetch booked transactions.',
  'Ingen kontoer': 'No accounts',
  '1 konto': '1 account',
  '1 ikke registrert': '1 not registered',
  'Hent sanntidssaldo (bokført og disponibel) og synkroniser bokførte bevegelser rett inn i':
    'Fetch real-time balances (booked and available) and sync booked transactions straight into',
  'uten duplikater.': 'without duplicates.',
  'Hent kontoer fra bank': 'Fetch accounts from bank',
  'Synkroniser fra dato (valgfritt)': 'Sync from date (optional)',
  'Synkroniser til dato (valgfritt)': 'Sync to date (optional)',
  'Ingen tilkoblede kontoer funnet ennå. Fullfør banksamtykke over og trykk «Oppdater status» på samtykket for å hente kontoene.':
    'No connected accounts found yet. Complete bank consent above and click "Refresh status" on the consent to fetch accounts.',
  'Priser og gebyravtale for bankbetalinger': 'Pricing and fee agreement for bank payments',
  'Priser per betaling, påløpte gebyrer og godkjenning av vilkår.':
    'Per-payment prices, accrued fees, and terms acceptance.',
  'Priser per gjennomført betaling': 'Prices per completed payment',
  'Avbrutte, avviste eller ufullførte betalinger koster 0 kr.':
    'Cancelled, rejected, or unexecuted payments cost NOK 0.',
  'Fakturering og påløpt beløp': 'Invoicing and accrued amount',
  'Gebyrer samles opp fra måned til måned og faktureres først når ufakturert beløp når 100,00 kr (eks. mva).':
    'Fees roll over from month to month and are invoiced only once the unbilled total reaches NOK 100.00 (excl. VAT).',
  'Godkjenn gebyravtale': 'Accept fee agreement',
  'Aktiv gebyravtale': 'Active fee agreement',
  Gebyravtale: 'Fee agreement',
  'Utgående bankbetalinger faktureres etterskuddsvis per gjennomført transaksjon. Påløpte gebyrer samles opp fra måned til måned og faktureres månedlig først når samlet beløp når 100,00 kr (eks. mva).':
    'Outgoing bank payments are billed in arrears per completed transaction. Accrued fees roll over from month to month and are invoiced monthly only once the total reaches NOK 100.00 (excl. VAT).',
  'Ikke godkjent': 'Not accepted',
  'Valgfritt i sandbox': 'Optional in sandbox',
  'Må godtas på nytt': 'Needs re-acceptance',
  'Innenlands betaling': 'Domestic payment',
  'eks. mva per gjennomført betaling': 'excl. VAT per completed payment',
  'Innenlands lønn': 'Domestic payroll',
  'eks. mva per lønnstransaksjon': 'excl. VAT per salary transaction',
  'per gjennomført betaling': 'per completed payment',
  'Påløpt ufakturert: 0,00 kr av 100,00 kr (eks. mva)':
    'Accrued unbilled: NOK 0.00 of NOK 100.00 (excl. VAT)',
  'Påløpte betalingsgebyrer mot månedlig faktureringsterskel':
    'Accrued payment fees toward monthly invoicing threshold',
  'Faktura-e-post (valgfritt)': 'Billing email (optional)',
  'Standard e-post fra selskapet eller abonnementet':
    'Default email from the company or subscription',
  'Jeg bekrefter at jeg har fullmakt til å binde selskapet, og godtar at gjennomførte bankbetalinger faktureres med 2,50 kr per innenlands betaling, 5,00 kr per innenlands lønnstransaksjon og 0 kr for utenlandsbetaling (eks. mva), samlet månedlig når beløpet når 100 kr.':
    'I confirm I am authorised to bind the company and agree that completed bank payments are billed at NOK 2.50 per domestic payment, NOK 5.00 per domestic salary transaction, and NOK 0 for international payments (excl. VAT), invoiced monthly once accrued fees reach NOK 100.',
  'Godta betalingsgebyrer': 'Accept payment fees',
  'Trekk tilbake gebyravtale': 'Revoke fee agreement',
  'Hvis du trekker tilbake gebyravtalen, blokkeres nye utgående bankbetalinger til en eier godtar vilkårene på nytt. Allerede påløpte gebyrer påvirkes ikke.':
    'Revoking the fee agreement blocks new outgoing bank payments until an owner accepts the terms again. Already accrued fees are unaffected.',
  'Bekreft tilbaketrekking': 'Confirm revocation',
  'Siste registrerte transaksjonsgebyrer': 'Recent recorded transaction fees',
  'Direkte bankbetaling': 'Direct bank payment',
  'Opprett manuelle betalinger og godkjenn ventende betalinger med BankID.':
    'Create manual payments and approve pending payments with BankID.',
  'Ingen ventende': 'None pending',
  'Kun lesetilgang': 'Read-only',
  '1 betaling': '1 payment',
  'Opprett ny betaling': 'Create new payment',
  'Selskapet bruker kun kontoinformasjon (AIS). Fjern avkrysningen for «Kun kontoinformasjon (AIS)» og oppgrader til full bankintegrasjon for å sende direkte bankbetalinger.':
    'The company uses account information only (AIS). Uncheck "Account information only (AIS)" and upgrade to full bank integration to send direct bank payments.',
  'Opprett innenlandsbetalinger, betalingskurver, utenlandsbetalinger med valutakurs eller lønnsutbetalinger direkte mot banken. Opprettelse og BankID-godkjenning er to separate steg, slik at avbrutt signering eller to-personers godkjenning alltid kan gjenopptas her.':
    'Create domestic payments, payment baskets, cross-border FX payments, or payroll directly with your bank. Creation and BankID approval are separate steps so interrupted signing or four-eyes approval can always be resumed here.',
  'Godta gebyravtalen i «Priser og gebyravtale for bankbetalinger» over før du sender utgående betalinger.':
    'Accept the fee agreement under "Pricing and fee agreement for bank payments" above before sending outgoing payments.',
  'Betal fra tilkoblet bankkonto': 'Pay from connected bank account',
  'Ingen aktiv konto ennå': 'No active account yet',
  'Betalingstype for bankbetaling': 'Bank payment type',
  'Innenlands / kurv': 'Domestic / basket',
  'Utland / valuta': 'International / FX',
  Lønnsutbetaling: 'Payroll payment',
  'Send godkjent bunt': 'Send approved batch',
  'F.eks. Leverandør AS': 'E.g. Supplier Ltd',
  'Kontonummer (11 sifre eller IBAN)': 'Account number (11 digits or IBAN)',
  'Legg til i kurv': 'Add to basket',
  'Opprett betaling i bank': 'Create payment in bank',
  'Internasjonal betalingstjeneste er stengt fredag kl. 23:00 til mandag kl. 08:00. SPOT-betalinger etter fredag kl. 16:00 utføres mandag. Ved valutaveksling inngås bindende valutakursavtale med tidsbegrenset kurs og kanselleringsgebyr ved avbrudd.':
    'International payments are closed from Friday 23:00 to Monday 08:00. SPOT payments after Friday 16:00 execute on Monday. Currency conversion enters a binding FX contract with a time-limited quote and cancellation fee on break.',
  'F.eks. Example GmbH': 'E.g. Example GmbH',
  'Mottakerland (ISO-2)': 'Recipient country (ISO-2)',
  'Tyskland (DE)': 'Germany (DE)',
  'Storbritannia (GB)': 'United Kingdom (GB)',
  'USA (US)': 'United States (US)',
  'IBAN eller kontonummer': 'IBAN or account number',
  DE89370400440532013000: 'DE89370400440532013000',
  'BIC/SWIFT': 'BIC/SWIFT',
  COBADEFFXXX: 'COBADEFFXXX',
  'Beløp i mottakervaluta': 'Amount in recipient currency',
  'Forfallsdato (SPOT eller termin FWD)': 'Due date (SPOT or forward FWD)',
  'Melding til mottaker': 'Message to recipient',
  'Invoice 2026-88': 'Invoice 2026-88',
  'Mottakers gateadresse': 'Recipient street address',
  Hauptstrasse: 'Hauptstrasse',
  'Postnummer og by': 'Postal code and city',
  '10115 Berlin': '10115 Berlin',
  'Hent kurs og opprett utenlandsbetaling': 'Get FX quote & create international payment',
  'Lønn med utbetaling i dag må opprettes før kl. 11:00 (krediteres ca. kl. 15:30). Lønn opprettet før kl. 23:59 med forfall i morgen krediteres normalt kl. 09:30–10:00. Norske og utenlandske lønnsutbetalinger splittes automatisk i to separate BankID-signeringer.':
    'Same-day payroll must be created before 11:00 (credited around 15:30). Payroll created before 23:59 for tomorrow is normally credited between 09:30 and 10:00. Norwegian and international salaries are split automatically into two separate BankID approvals.',
  Utbetalingsdato: 'Payout date',
  'Ansatt navn': 'Employee name',
  'Kontonummer / IBAN': 'Account number / IBAN',
  'Opprett lønnsutbetaling': 'Create payroll payment',
  'Velg godkjent betalingsbunt': 'Select approved payment batch',
  'Ingen godkjente betalingsbunter': 'No approved payment batches',
  'Send betalingsbunt til bank': 'Send payment batch to bank',
  'Opprettede bankbetalinger': 'Created bank payments',
  'Jeg bekrefter at jeg inngår en bindende valutakursavtale og er kjent med at kansellering kan medføre kanselleringsgebyr.':
    'I confirm that I am entering a binding FX rate agreement and understand that cancellation may incur a cancellation fee.',
  'Godkjenn valgte i bank (BankID)': 'Approve selected in bank (BankID)',
  'Ingen direkte bankbetalinger opprettet ennå.': 'No direct bank payments created yet.',
  'Selskapsgodkjenning og avslutning': 'Company approval and cancellation',
  'Status hos betalingspartner, utenlandsbetalinger og avslutning.':
    'Status with payment partner, international payments, and cancellation.',
  'Ikke startet': 'Not started',
  'Sandbox-testvalg (kun i testmiljø)': 'Sandbox test options (test environment only)',
  'Bruk reserverte testnumre for forutsigbart utfall (111111111 = Accepted, 222222222 = ManualHandling, 333333333 = Rejected) eller et gyldig Tenor-organisasjonsnummer.':
    'Use reserved test numbers for a deterministic outcome (111111111 = Accepted, 222222222 = ManualHandling, 333333333 = Rejected) or a valid Tenor organisation number.',
  'Test-land': 'Test country',
  'Overstyr organisasjonsnummer i sandbox (valgfritt)':
    'Override organisation number in sandbox (optional)',
  'F.eks. 111111111 eller Tenor-orgnr': 'E.g. 111111111 or Tenor org. no.',
  'Oppdater godkjenningsstatus': 'Refresh approval status',
  'Avbryt godkjenning': 'Cancel approval',
  'Aktiver utenlandsbetalinger': 'Enable international payments',
  'Avslutt bankintegrasjon': 'Cancel bank integration',
  'Avslutning stopper bankintegrasjonen for dette selskapet og tilbakekaller alle aktive banksamtykker lokalt. Du kan starte på nytt senere ved behov.':
    'Cancelling stops bank integration for this company and revokes all active bank consents locally. You can start again later if needed.',
  'Bekreft avslutning': 'Confirm cancellation',
  // Dynamic runtime strings from org_bank_integration.ts
  Sandbox: 'Sandbox',
  Tilkoblet: 'Connected',
  'Utløper snart': 'Expiring soon',
  'Klar for bankkobling': 'Ready to connect',
  'Venter på BankID': 'Waiting for BankID',
  Tilbakekalt: 'Revoked',
  'Manuell gjennomgang': 'Manual review',
  'Til manuell gjennomgang': 'Pending manual review',
  'Avvist / avbrutt': 'Rejected / cancelled',
  'Klar for godkjenning': 'Ready for approval',
  'Klar for BankID-godkjenning': 'Ready for BankID approval',
  'Venter på 2. godkjenner': 'Awaiting 2nd approver',
  'Godkjent (BankID)': 'Approved (BankID)',
  'Planlagt i bank': 'Scheduled in bank',
  'Under behandling i bank': 'Processing in bank',
  'Under behandling': 'Processing',
  'Feilet ved opprettelse': 'Failed on creation',
  Kansellert: 'Cancelled',
  Innenlandsbetaling: 'Domestic payment',
  'Manglende dekning på konto': 'Insufficient funds on account',
  'Kansellert av bruker eller i nettbank': 'Cancelled by user or in online banking',
  'Valutakurs utløpt før godkjenning': 'FX quote expired before approval',
  'Avvist av banken': 'Rejected by the bank',
  'Valutakursavtale bekreftet': 'FX rate agreement confirmed',
  'Bankintegrasjonen er aktiv, men et banksamtykke utløper snart og bør fornyes med BankID.':
    'Bank integration is active, but a bank consent is expiring soon and should be renewed with BankID.',
  'Bankintegrasjonen er aktiv med sanntidssaldo og automatisk kontoutskriftssynk (kun kontoinformasjon).':
    'Bank integration is active with real-time balances and automatic statement sync (account information only).',
  'Bankintegrasjonen er aktiv med sanntidssaldo, automatisk kontoutskriftssynk og direkte BankID-betalinger.':
    'Bank integration is active with real-time balances, automatic statement sync, and direct BankID payments.',
  'Selskapet er godkjent for bankintegrasjon. Trykk «Bankintegrasjon» for å koble til selskapets bankkonto med BankID.':
    'The company is approved for bank integration. Click "Bank integration" to connect the company bank account with BankID.',
  'Selskapsgodkjenningen er startet. Fullfør signeringen med BankID og oppdater status for å koble til banken.':
    'Company approval has been started. Complete signing with BankID and refresh status to connect your bank.',
  'Automatisk bankintegrasjon krever et aktivt betalt abonnement. På gratisplanen og i prøveperiode kan du fortsatt bruke camt.053, OCR/camt.054 og pain.001 helt gratis.':
    'Automatic bank integration requires an active paid subscription. On the free plan and during a free trial you can still use camt.053, OCR/camt.054, and pain.001 completely free.',
  'Ingen banker lastet ennå': 'No banks loaded yet',
  'Signer avtale': 'Sign agreement',
  'Ingen aktive tilkoblede kontoer ennå': 'No active connected accounts yet',
  'Registrer i selskapet': 'Register in company',
  'Oppdater saldo': 'Refresh balance',
  'Synkroniser til bankavstemming': 'Sync to bank reconciliation',
  'Ingen godkjente betalingsbunter klare': 'No approved payment batches ready',
  'Valutakurs utløpt – oppdater valutakurs før godkjenning':
    'FX quote expired – refresh FX quote before approval',
  'Klar for neste månedlige faktura': 'Ready for next monthly invoice',
  'Aktiver et betalt abonnement under Planer før du kan godta gebyravtalen for bankbetalinger.':
    'Activate a paid subscription under Plans before accepting the bank payment fee agreement.',
  'Bare selskapets eier (faktureringstilgang) kan godta eller tilbakekalle gebyravtalen for bankbetalinger.':
    'Only a company owner (billing permission) can accept or revoke the bank payment fee agreement.',
  'Advarsel: beløpet overstiger disponibel saldo på konto.':
    'Warning: the amount exceeds the available account balance.',
  'Bokfør betaling': 'Post payment',
  'Oppdater valutakurs': 'Refresh FX quote',
  '2. godkjenning i bank (BankID)': '2nd approval in bank (BankID)',
  'Godkjenn i bank (BankID)': 'Approve in bank (BankID)',
  'Last ned betalingsbevis (PDF)': 'Download payment proof (PDF)',
  'Laster ned PDF …': 'Downloading PDF …',
  'Betalingsbevis (PDF) lastet ned.': 'Payment proof (PDF) downloaded.',
  'Fikk ikke lastet ned betalingsbeviset (PDF).': 'Could not download the payment proof (PDF).',
  'Arkiver i dokumentarkiv': 'Archive in document archive',
  'Arkiverer …': 'Archiving …',
  'Fikk ikke arkivert betalingsbeviset i dokumentarkivet.':
    'Could not archive the payment proof in the document archive.',
  'Avbryt betaling': 'Cancel payment',
  'Automatisk synk': 'Auto-sync',
  'Henter bokførte transaksjoner automatisk to ganger i døgnet (kl. 00:15 og 12:15).':
    'Fetches booked transactions automatically twice a day (00:15 and 12:15 Oslo time).',
  'Fullfør BankID i banken': 'Complete BankID in bank',
  'Selskapet er allerede godkjent for bankintegrasjon.':
    'The company is already approved for bank integration.',
  'Selskapsgodkjenning startet. Åpner signering i ny fane …':
    'Company approval started. Opening signing in a new tab …',
  'Selskapsgodkjenning oppdatert.': 'Company approval updated.',
  'Fikk ikke startet selskapsgodkjenning.': 'Could not start company approval.',
  'Ingen selskapsgodkjenning registrert ennå.': 'No company approval registered yet.',
  'Fikk ikke oppdatert status for bankintegrasjon.': 'Could not refresh bank integration status.',
  'Selskapsgodkjenningen er avbrutt. Du kan starte på nytt ved behov.':
    'Company approval has been cancelled. You can start again if needed.',
  'Fikk ikke avbrutt selskapsgodkjenningen.': 'Could not cancel company approval.',
  'Aktivering av utenlandsbetalinger er startet.':
    'Enablement of international payments has started.',
  'Fikk ikke startet aktivering av utenlandsbetalinger.':
    'Could not start international payments enablement.',
  'Avslutter …': 'Cancelling …',
  'Bankintegrasjonen er avsluttet for selskapet.':
    'Bank integration has been cancelled for this company.',
  'Fikk ikke avsluttet bankintegrasjonen.': 'Could not cancel bank integration.',
  'Velg bank og fyll inn bruker-ID i banken før du starter samtykke.':
    'Choose a bank and enter your bank user ID before starting consent.',
  'Starter samtykke …': 'Starting consent …',
  'Fikk ikke startet bankkobling.': 'Could not start bank connection.',
  'Fikk ikke oppdatert samtykkestatus.': 'Could not refresh consent status.',
  'Banksamtykket er tilbakekalt.': 'The bank consent has been revoked.',
  'Fikk ikke tilbakekalt samtykket.': 'Could not revoke the consent.',
  'Automatisk synkronisering er skrudd på.': 'Automatic syncing is turned on.',
  'Automatisk synkronisering er satt på pause.': 'Automatic syncing is paused.',
  'Fikk ikke oppdatert innstillingen for automatisk synkronisering.':
    'Could not update the automatic syncing setting.',
  'Synkroniserer alle …': 'Syncing all …',
  'Ingen aktive tilkoblede bankkontoer var klare for synkronisering.':
    'No active connected bank accounts were ready to sync.',
  'Fikk ikke synkronisert alle bankkontoene.': 'Could not sync all bank accounts.',
  'Fikk ikke registrert bankkontoen i selskapet.':
    'Could not register the bank account in the company.',
  'Fikk ikke hentet bankkontoer fra banken.': 'Could not fetch bank accounts from the bank.',
  'Fikk ikke hentet kontosaldo.': 'Could not fetch account balance.',
  'Fikk ikke synkronisert transaksjoner fra banken.':
    'Could not sync transactions from the bank.',
  'Kryss av for å bekrefte prisene før du godtar gebyravtalen.':
    'Tick the box to confirm the pricing before accepting the fee agreement.',
  'Gebyravtale for bankbetalinger er lagret. Du kan nå sende og godkjenne bankbetalinger.':
    'Bank payment fee agreement saved. You can now initiate and approve bank payments.',
  'Fikk ikke lagret gebyravtalen.': 'Could not save the fee agreement.',
  'Gebyravtalen er trukket tilbake. Nye utgående bankbetalinger krever nytt samtykke.':
    'The fee agreement has been revoked. New outgoing bank payments require renewed consent.',
  'Fikk ikke trukket tilbake gebyravtalen.': 'Could not revoke the fee agreement.',
  'Fyll inn mottaker, kontonummer og beløp før du legger til i kurven.':
    'Fill in recipient, account number, and amount before adding to the basket.',
  'Fyll inn mottaker, IBAN/konto og beløp før du legger til i kurven.':
    'Fill in recipient, IBAN/account, and amount before adding to the basket.',
  'Legg inn minst en betaling.': 'Add at least one payment.',
  'Fikk ikke opprettet betalingen i banken.': 'Could not create the payment in the bank.',
  'Fyll inn navn, kontonummer og beløp for den ansatte.':
    'Fill in name, account number, and amount for the employee.',
  'Legg til minst en ansatt før du oppretter lønnsutbetaling.':
    'Add at least one employee before creating a payroll payout.',
  'Fikk ikke opprettet lønnsutbetaling.': 'Could not create payroll payout.',
  'Velg en godkjent betalingsbunt først.': 'Select an approved payment batch first.',
  'Fikk ikke sendt betalingsbunten til banken.': 'Could not send the payment batch to the bank.',
  'Fikk ikke startet BankID-godkjenning.': 'Could not start BankID approval.',
  'Velg minst en betaling i listen over først.': 'Select at least one payment in the list above first.',
  'Fikk ikke hentet betalingsstatus fra banken.': 'Could not fetch payment status from the bank.',
  'Ny valutakurs hentet. Godkjenn før nedtellingen utløper.':
    'New FX quote fetched. Approve before the countdown expires.',
  'Fikk ikke hentet ny valutakurs.': 'Could not fetch a new FX quote.',
  'Fikk ikke kansellert betalingen.': 'Could not cancel the payment.',
  'Fikk ikke bokført betalingen.': 'Could not post the payment.',
  'Tilbake fra banken – status er oppdatert.': 'Back from the bank – status updated.',
  'Alle hendelser': 'All events',

  // --- /drift/ & /organisasjon/ dynamic script labels ---
  'Tidligere melding i samtalen (1)': 'Previous message in the conversation (1)',
  'API ikke konfigurert': 'API not configured',
  'Webhook mangler': 'Webhook missing',
  kjører: 'running',
  'i kø': 'queued',
  'Klarte ikke å teste tilkoblingen.': 'Could not test the connection.',
  'Klarte ikke å oppdatere postboksen.': 'Could not refresh the mailbox.',
  'Klarte ikke å koble fra postboksen.': 'Could not disconnect the mailbox.',
  'Klarte ikke å starte Microsoft-tilkoblingen.': 'Could not start the Microsoft connection.',
  'Klarte ikke å lagre IMAP-tilkoblingen.': 'Could not save the IMAP connection.',
  'Lønnsutbetaling opprettet og klar for BankID-godkjenning under.':
    'Payroll payout created and ready for BankID approval below.',
  'Banksamtykke opprettet.': 'Bank consent created.',
  'QR-kode oppdatert.': 'QR code updated.',
  'Godkjenning startet.': 'Approval started.',
  'Banken krever BankID for å bekrefte kanselleringen.':
    'The bank requires BankID to confirm the cancellation.',

  // --- /organisasjon/ Tilpasning tab & settings search ---
  Tilpasning: 'Customisation',
  'Søk i innstillinger …': 'Search settings …',
  'Søk i innstillinger': 'Search settings',
  'Tøm søk': 'Clear search',
  'Treff i innstillinger': 'Matching settings',
  'Ingen innstillinger passer søket.': 'No settings match your search.',
  'Vises øverst på fakturaer, kreditnotaer, tilbud, pakksedler og purringer, og i selskapsvelgeren.':
    'Shown at the top of invoices, credit notes, quotes, packing slips, and reminders, and in the company selector.',
  'Utseende på dokumenter': 'Document appearance',
  'Firmalogo og PDF-topp': 'Company logo and PDF header',
  'Logo på faktura, tilbud, pakkseddel, purring og i selskapsvelgeren.':
    'Logo on invoices, quotes, packing slips, reminders, and in the company selector.',
  'Standard stil for nye fakturaer, med live eksempelfaktura.':
    'Default style for new invoices, with a live sample invoice.',
  'Fakturering og betaling': 'Invoicing and payment',
  'Dager for betalingspåminnelse, formell purring, inkassovarsel og forsinkelsesrente.':
    'Days for payment reminder, formal reminder, debt collection notice, and default interest.',
  'Funksjoner og tillegg': 'Features and add-ons',
  'Innebygd bilagslesing, KI-chat og dyp analyse for dette selskapet.':
    'Built-in receipt reading, AI chat, and deep analysis for this company.',
  'Inviter en KI →': 'Invite an AI →',
  'Tilkoblet e-post for KI →': 'Connected email for AI →',
  'NIBIO-kontoplan, melke- og slakteoppgjør og gårdens årsoppgjør.':
    'NIBIO farm chart of accounts, milk and slaughter settlements, and farm year-end tools.',
  'Velg KID-stil, fast eller variabel lengde (4 til 25 siffer) og kontrollsiffer per bankkonto slik at automatiske KID-numre stemmer med OCR-avtalen i banken.':
    'Choose KID style, fixed or variable length (4 to 25 digits), and check digit per bank account so generated KID numbers match your bank OCR agreement.',
  'Forfalte fakturaer og inkasso →': 'Overdue invoices and debt collection →',
  'Vil du koble til en delt selskapse-postboks slik at Myntos KI kan søke i den?':
    'Want to connect a shared company mailbox so Myntos AI can search it?',
  'Gå til Tilkoblinger → Tilkoblet e-post for KI':
    'Go to Connections → Connected email for AI',
  'Med landbruk får selskapet kontoene fra landbrukets standard kontoplan (NIBIO), egne typer i registeret for melkeoppgjør, slakteoppgjør, produksjonstilskudd, kraftfôr og trekk med riktig mva, og støtte for gårdens årsoppgjør.':
    'With agriculture enabled, the company gets accounts from the standard agricultural chart of accounts (NIBIO), dedicated register types for milk settlements, slaughter settlements, production grants, concentrate feed, and deductions with the right VAT, and farm year-end support.',

  // --- /drift/ KI question triage & pagination ---
  'Vis KI-spørsmål': 'Show AI questions',
  'Klassifiser ubehandlede': 'Classify unprocessed',
  'Anonyme og maskerte spørsmål, svar fra KI, brukte skills og tidligere meldinger i samme samtale fra alle KI-flater i Myntos, uten kobling til selskap, bruker eller tråd-ID. Navn, e-post, orgnr, kontonummer, telefonnummer og beløp fjernes før lagring, og loggen (inkludert statusmerking) slettes automatisk etter 30 dager.':
    'Anonymous and redacted questions, AI answers, skills used, and prior messages in the same conversation across all Myntos AI surfaces, without any link to company, user, or thread ID. Names, emails, org numbers, account numbers, phone numbers, and amounts are stripped before storage, and the log (including triage status) is automatically purged after 30 days.',
  'Filtrer KI-spørsmål etter status': 'Filter AI questions by status',
  '0 · Ubehandlet': '0 · Unprocessed',
  '1 · OK': '1 · OK',
  '2 · Teknisk feil': '2 · Technical error',
  '3 · Mangler funksjon': '3 · Missing feature',
  '4 · Kunnskapshull': '4 · Knowledge gap',
  '5 · Spam / test': '5 · Spam / test',
  '6 · UX-friksjon': '6 · UX friction',
  '7 · Trenger vurdering': '7 · Needs review',
  '8 · Modell for svak': '8 · Model too weak',
  'Behandlet (+20)': 'Handled (+20)',
  '22 · Teknisk feil (behandlet)': '22 · Technical error (done)',
  '23 · Mangler funksjon (behandlet)': '23 · Missing feature (done)',
  '24 · Kunnskapshull (behandlet)': '24 · Knowledge gap (done)',
  '26 · UX-friksjon (behandlet)': '26 · UX friction (done)',
  '27 · Trenger vurdering (behandlet)': '27 · Needs review (done)',
  '28 · Modell for svak (behandlet)': '28 · Model too weak (done)',
  'Ingen KI-spørsmål i denne visningen.': 'No AI questions in this view.',
  'Get a camt.053 or CSV file from the bank': 'Get a camt.053 or CSV file from the bank',
  'Avansert oppsett': 'Advanced setup',
  'Valgfrie funksjoner du kan fullføre før du tar dem i bruk, som faste fakturaer og senere KID-oppsett.':
    'Optional features you can complete before using them, such as recurring invoices and future KID setup.',
};

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
