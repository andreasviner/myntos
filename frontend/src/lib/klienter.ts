/**
 * Pure helpers for the multi-client accountant & auditor overview (/klienter/).
 *
 * Kept free of DOM access so filtering, sorting, role labels, period-lock
 * formatting, and Altinn delegation rendering can be verified directly in Vitest.
 */

import type { AltinnDelegatedClient, ClientOverviewRow } from './api';

/** Norwegian Bokmål display names for every Myntos company role. */
export const ROLE_LABELS: Readonly<Record<string, string>> = {
  owner: 'Eier',
  admin: 'Administrator',
  regnskapsforer: 'Regnskapsfører',
  member: 'Medlem',
  viewer: 'Leser',
  revisor: 'Revisor',
  faktura: 'Salg og faktura',
  tilbud: 'Tilbud og ordre',
  ansatt: 'Ansatt (kun timelister & ansattportal)',
};

/** Short role description matching the invitation email and onboarding flow. */
export const ROLE_DESCRIPTIONS: Readonly<Record<string, string>> = {
  ansatt:
    'Ansatt: du kan føre egne timer på timelister.myntos.no og bruke ansatt.myntos.no, uten innsyn i selskapets regnskap eller kollegers lønn',
  tilbud:
    'Tilbud og ordre: du kan lage og sende tilbud og ordrebekreftelser, administrere kunder og se produktregisteret, uten innsyn i regnskap eller faktura',
  faktura:
    'Salg og faktura: du kan lage og sende fakturaer, kreditnotaer, purringer, faste fakturaer, tilbud og ordrebekreftelser, samt administrere kunder og produkter, uten innsyn i regnskapet',
  revisor:
    'Revisor: du kan gjennomgå regnskapet (inkl. lønn og sykefravær), eksportere SAF-T og lese hendelsesloggen, men ikke endre noe',
  viewer: 'Leser: du ser regnskapet, inkludert lønn og sykefravær, men kan ikke endre noe',
  member: 'Medlem: du kan føre bilag og lage fakturaer',
  regnskapsforer:
    'Regnskapsfører: full regnskapstilgang inkludert kontoplan og årsavslutning, uten å styre selskapsinnstillinger eller medlemmer',
  admin: 'Administrator: du kan også styre selskaper og medlemmer',
  owner: 'Eier: du kan alt, også abonnementet',
};

export type ClientFilter = 'alle' | 'forfalte_frister' | 'ubokforte' | 'revisor';
export type ClientSort = 'hast' | 'navn' | 'forfalte' | 'ubokforte' | 'sist_bilag';

export interface ClientPortfolioSummary {
  companyCount: number;
  overdueDeadlinesTotal: number;
  unbookedIncomingTotal: number;
  unverifiedCompaniesCount: number;
}

const MONTH_NAMES = [
  'januar',
  'februar',
  'mars',
  'april',
  'mai',
  'juni',
  'juli',
  'august',
  'september',
  'oktober',
  'november',
  'desember',
];

/** Display label for a role code, falling back to the raw value if unknown. */
export function roleLabel(role: string): string {
  return ROLE_LABELS[role] ?? role;
}

/** Filter client rows by quick-filter pill and free-text query. */
export function filterClients(
  clients: readonly ClientOverviewRow[],
  filter: ClientFilter,
  search: string,
): ClientOverviewRow[] {
  const needle = search.trim().toLowerCase();
  const digitsNeedle = needle.replace(/\s+/g, '');

  return clients.filter((client) => {
    if (filter === 'forfalte_frister' && client.overdue_deadlines_count === 0) return false;
    if (filter === 'ubokforte' && client.unbooked_incoming_count === 0) return false;
    if (filter === 'revisor' && client.role !== 'revisor') return false;

    if (needle === '') return true;
    if (client.name.toLowerCase().includes(needle)) return true;
    if (digitsNeedle !== '' && client.orgnr !== null && client.orgnr.includes(digitsNeedle)) {
      return true;
    }
    if (client.organisation_form !== null && client.organisation_form.toLowerCase().includes(needle)) {
      return true;
    }
    if (roleLabel(client.role).toLowerCase().includes(needle)) return true;
    return false;
  });
}

function compareNames(a: ClientOverviewRow, b: ClientOverviewRow): number {
  return a.name.localeCompare(b.name, 'nb');
}

function deadlineKey(row: ClientOverviewRow): string {
  return row.next_deadline?.due_date ?? '9999-12-31';
}

/** Return a new array sorted according to the selected client sort order. */
export function sortClients(
  clients: readonly ClientOverviewRow[],
  sort: ClientSort,
): ClientOverviewRow[] {
  const copy = [...clients];
  copy.sort((a, b) => {
    if (sort === 'navn') return compareNames(a, b);
    if (sort === 'forfalte') {
      if (b.overdue_deadlines_count !== a.overdue_deadlines_count) {
        return b.overdue_deadlines_count - a.overdue_deadlines_count;
      }
      const overdueInvoicesA = a.overdue_receivables_count + a.overdue_payables_count;
      const overdueInvoicesB = b.overdue_receivables_count + b.overdue_payables_count;
      if (overdueInvoicesB !== overdueInvoicesA) return overdueInvoicesB - overdueInvoicesA;
      return compareNames(a, b);
    }
    if (sort === 'ubokforte') {
      if (b.unbooked_incoming_count !== a.unbooked_incoming_count) {
        return b.unbooked_incoming_count - a.unbooked_incoming_count;
      }
      return compareNames(a, b);
    }
    if (sort === 'sist_bilag') {
      const dateA = a.last_voucher_date ?? '';
      const dateB = b.last_voucher_date ?? '';
      if (dateA !== dateB) return dateB.localeCompare(dateA);
      return compareNames(a, b);
    }
    // Default ('hast'): overdue deadlines first, then earliest upcoming deadline, then name.
    if (b.overdue_deadlines_count !== a.overdue_deadlines_count) {
      return b.overdue_deadlines_count - a.overdue_deadlines_count;
    }
    const dA = deadlineKey(a);
    const dB = deadlineKey(b);
    if (dA !== dB) return dA.localeCompare(dB);
    return compareNames(a, b);
  });
  return copy;
}

/** Recompute headline summary tile figures from a list of client rows. */
export function summarizeClients(clients: readonly ClientOverviewRow[]): ClientPortfolioSummary {
  let overdueDeadlinesTotal = 0;
  let unbookedIncomingTotal = 0;
  let unverifiedCompaniesCount = 0;

  for (const client of clients) {
    overdueDeadlinesTotal += client.overdue_deadlines_count;
    unbookedIncomingTotal += client.unbooked_incoming_count;
    if (client.orgnr !== null && !client.verified) unverifiedCompaniesCount += 1;
  }

  return {
    companyCount: clients.length,
    overdueDeadlinesTotal,
    unbookedIncomingTotal,
    unverifiedCompaniesCount,
  };
}

/** Format a ``YYYY-MM`` period-lock month for display in Bokmål. */
export function formatPeriodLock(lockedThrough: string | null): string {
  if (lockedThrough === null) return 'Ingen';
  const match = /^(\d{4})-(\d{2})$/.exec(lockedThrough);
  if (match === null) return lockedThrough;
  const year = match[1];
  const monthIndex = Number(match[2]) - 1;
  const monthName = MONTH_NAMES[monthIndex];
  if (monthName === undefined) return lockedThrough;
  return `t.o.m. ${monthName} ${year}`;
}

/** Summarise open customer receivables and supplier payables for one table cell. */
export function formatOpenItems(row: Pick<
  ClientOverviewRow,
  | 'open_receivables_count'
  | 'overdue_receivables_count'
  | 'open_payables_count'
  | 'overdue_payables_count'
>): string {
  const parts: string[] = [];
  if (row.open_receivables_count > 0) {
    const label = row.open_receivables_count === 1 ? 'kundefordring' : 'kundefordringer';
    const suffix =
      row.overdue_receivables_count > 0 ? ` (${row.overdue_receivables_count} forfalt)` : '';
    parts.push(`${row.open_receivables_count} ${label}${suffix}`);
  }
  if (row.open_payables_count > 0) {
    const label = row.open_payables_count === 1 ? 'leverandør' : 'leverandører';
    const suffix =
      row.overdue_payables_count > 0 ? ` (${row.overdue_payables_count} forfalt)` : '';
    parts.push(`${row.open_payables_count} ${label}${suffix}`);
  }
  return parts.length === 0 ? 'Ingen åpne' : parts.join(' · ');
}

function cleanPackageLabel(raw: string): string {
  return raw.replace(/^urn:altinn:accesspackage:/i, '').trim();
}

/** Format Altinn 3 access packages and roles delegated for one Altinn client. */
export function formatDelegatedAccess(
  client: Pick<AltinnDelegatedClient, 'access_packages' | 'roles'>,
): string {
  const parts: string[] = [];
  if (client.access_packages.length > 0) {
    parts.push(`Tilgangspakker: ${client.access_packages.map(cleanPackageLabel).join(', ')}`);
  }
  if (client.roles.length > 0) {
    parts.push(`Roller: ${client.roles.join(', ')}`);
  }
  return parts.join(' · ');
}

export interface ClientBankBadge {
  label: string;
  tone: 'ok' | 'varsel' | 'fare';
  title?: string;
}

/** Build calm, compact bank connection badges for one client row on /klienter/. */
export function clientBankBadges(
  row: Pick<
    ClientOverviewRow,
    | 'psd2_connected_accounts'
    | 'psd2_consent_status'
    | 'psd2_consent_expires_at'
    | 'psd2_pending_payments_count'
    | 'direct_bank_accounts'
  >,
): ClientBankBadge[] {
  const badges: ClientBankBadge[] = [];
  const connected = row.psd2_connected_accounts ?? 0;
  const consentStatus = row.psd2_consent_status ?? null;
  const pendingPayments = row.psd2_pending_payments_count ?? 0;
  const direct = row.direct_bank_accounts ?? 0;

  if (connected > 0) {
    badges.push({
      label: connected === 1 ? '1 bankkonto (PSD2)' : `${connected} bankkontoer (PSD2)`,
      tone: 'ok',
    });
  }
  if (direct > 0) {
    badges.push({
      label:
        direct === 1
          ? '1 bankkonto (direkte tilkobling)'
          : `${direct} bankkontoer (direkte tilkobling)`,
      tone: 'ok',
    });
  }
  if (consentStatus === 'utlopt') {
    badges.push({
      label: 'Banksamtykke utløpt',
      tone: 'fare',
    });
  } else if (consentStatus === 'utlop_snart') {
    badges.push({
      label: 'Banksamtykke utløper snart',
      tone: 'varsel',
    });
  } else if (consentStatus === 'venter' && connected === 0) {
    badges.push({
      label: 'Banksamtykke venter',
      tone: 'varsel',
    });
  }
  if (pendingPayments > 0) {
    badges.push({
      label:
        pendingPayments === 1
          ? '1 betaling venter på BankID'
          : `${pendingPayments} betalinger venter på BankID`,
      tone: 'varsel',
    });
  }
  return badges;
}

/** Build the onboarding URL that pre-fills a client's orgnr (and optional name). */
export function newCompanyUrlFor(orgnr: string, name?: string | null): string {
  const digits = orgnr.replace(/[^0-9]+/g, '');
  const params = new URLSearchParams();
  if (digits !== '') params.set('orgnr', digits);
  const cleanName = name?.trim() ?? '';
  if (cleanName !== '') params.set('navn', cleanName);
  const query = params.toString();
  return query === '' ? '/nytt-selskap/' : `/nytt-selskap/?${query}`;
}
