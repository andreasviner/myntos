import { describe, expect, it } from 'vitest';

import type { ClientOverviewRow } from './api';
import {
  clientBankBadges,
  filterClients,
  formatDelegatedAccess,
  formatOpenItems,
  formatPeriodLock,
  newCompanyUrlFor,
  ROLE_LABELS,
  roleLabel,
  sortClients,
  summarizeClients,
} from './klienter';

function makeClient(overrides: Partial<ClientOverviewRow> = {}): ClientOverviewRow {
  return {
    company_id: 1,
    name: 'Eksempel AS',
    orgnr: '999888777',
    organisation_form: 'AS',
    role: 'owner',
    verified: true,
    system_user_approved: false,
    next_deadline: {
      title: 'Mva-melding for 2. termin 2026',
      due_date: '2026-06-10',
      overdue: false,
      kind: 'mva_melding',
    },
    overdue_deadlines_count: 0,
    unbooked_incoming_count: 0,
    open_receivables_count: 0,
    overdue_receivables_count: 0,
    open_payables_count: 0,
    overdue_payables_count: 0,
    last_voucher_date: '2026-05-10',
    locked_through: '2026-04',
    ...overrides,
  };
}

describe('ROLE_LABELS and roleLabel', () => {
  it('renders revisor as Revisor alongside all existing roles', () => {
    expect(ROLE_LABELS.revisor).toBe('Revisor');
    expect(roleLabel('revisor')).toBe('Revisor');
    expect(roleLabel('owner')).toBe('Eier');
    expect(roleLabel('admin')).toBe('Administrator');
    expect(roleLabel('member')).toBe('Medlem');
    expect(roleLabel('viewer')).toBe('Leser');
    expect(roleLabel('tilbud')).toBe('Tilbud og ordre');
  });

  it('falls back to raw string for unknown role codes', () => {
    expect(roleLabel('custom')).toBe('custom');
  });
});

describe('filterClients', () => {
  const portfolio: ClientOverviewRow[] = [
    makeClient({
      company_id: 1,
      name: 'Fjord Bygg AS',
      orgnr: '912345678',
      role: 'owner',
      overdue_deadlines_count: 2,
      unbooked_incoming_count: 0,
    }),
    makeClient({
      company_id: 2,
      name: 'Nordisk Handel ENK',
      orgnr: '987654321',
      organisation_form: 'ENK',
      role: 'revisor',
      overdue_deadlines_count: 0,
      unbooked_incoming_count: 4,
    }),
    makeClient({
      company_id: 3,
      name: 'Sørlandet Drift AS',
      orgnr: '955443322',
      role: 'admin',
      overdue_deadlines_count: 1,
      unbooked_incoming_count: 1,
    }),
  ];

  it('filters by overdue deadlines, unbooked incoming, and revisor access', () => {
    expect(filterClients(portfolio, 'alle', '').map((c) => c.company_id)).toEqual([1, 2, 3]);
    expect(filterClients(portfolio, 'forfalte_frister', '').map((c) => c.company_id)).toEqual([
      1, 3,
    ]);
    expect(filterClients(portfolio, 'ubokforte', '').map((c) => c.company_id)).toEqual([2, 3]);
    expect(filterClients(portfolio, 'revisor', '').map((c) => c.company_id)).toEqual([2]);
  });

  it('matches search on name, spaced orgnr, organisation form, and role label', () => {
    expect(filterClients(portfolio, 'alle', 'fjord').map((c) => c.company_id)).toEqual([1]);
    expect(filterClients(portfolio, 'alle', '987 654 321').map((c) => c.company_id)).toEqual([2]);
    expect(filterClients(portfolio, 'alle', 'enk').map((c) => c.company_id)).toEqual([2]);
    expect(filterClients(portfolio, 'alle', 'revisor').map((c) => c.company_id)).toEqual([2]);
  });

  it('handles private-person profiles with orgnr null cleanly during search and summary', () => {
    const withPrivate: ClientOverviewRow[] = [
      ...portfolio,
      makeClient({
        company_id: 4,
        name: 'Ola Grunneier',
        orgnr: null,
        organisation_form: 'PRIVAT',
        verified: false,
        next_deadline: null,
        overdue_deadlines_count: 0,
      }),
    ];
    expect(filterClients(withPrivate, 'alle', 'grunneier').map((c) => c.company_id)).toEqual([4]);
    expect(filterClients(withPrivate, 'alle', 'privat').map((c) => c.company_id)).toEqual([4]);
    const summary = summarizeClients(withPrivate);
    expect(summary.companyCount).toBe(4);
    expect(summary.unverifiedCompaniesCount).toBe(0);
  });
});

describe('sortClients', () => {
  const a = makeClient({
    company_id: 1,
    name: 'Beta AS',
    overdue_deadlines_count: 0,
    unbooked_incoming_count: 5,
    last_voucher_date: '2026-05-01',
    next_deadline: { title: 'Skattemelding', due_date: '2026-05-31', overdue: false, kind: 'skattemelding' },
  });
  const b = makeClient({
    company_id: 2,
    name: 'Alfa AS',
    overdue_deadlines_count: 2,
    unbooked_incoming_count: 1,
    last_voucher_date: '2026-05-20',
    next_deadline: { title: 'Mva-melding', due_date: '2026-04-10', overdue: true, kind: 'mva_melding' },
  });
  const c = makeClient({
    company_id: 3,
    name: 'Gamma AS',
    overdue_deadlines_count: 0,
    unbooked_incoming_count: 0,
    last_voucher_date: null,
    next_deadline: null,
  });

  it('orders by urgency, name, unbooked count, and latest voucher date', () => {
    expect(sortClients([c, a, b], 'hast').map((r) => r.company_id)).toEqual([2, 1, 3]);
    expect(sortClients([c, a, b], 'navn').map((r) => r.company_id)).toEqual([2, 1, 3]);
    expect(sortClients([c, a, b], 'ubokforte').map((r) => r.company_id)).toEqual([1, 2, 3]);
    expect(sortClients([c, a, b], 'sist_bilag').map((r) => r.company_id)).toEqual([2, 1, 3]);
  });
});

describe('summarizeClients and formatting helpers', () => {
  it('computes portfolio summary counts accurately', () => {
    const summary = summarizeClients([
      makeClient({ verified: false, overdue_deadlines_count: 2, unbooked_incoming_count: 3 }),
      makeClient({ verified: true, overdue_deadlines_count: 1, unbooked_incoming_count: 4 }),
    ]);
    expect(summary).toEqual({
      companyCount: 2,
      overdueDeadlinesTotal: 3,
      unbookedIncomingTotal: 7,
      unverifiedCompaniesCount: 1,
    });
  });

  it('formats period locks, open items, delegated access, and onboarding URLs', () => {
    expect(formatPeriodLock('2026-04')).toBe('t.o.m. april 2026');
    expect(formatPeriodLock(null)).toBe('Ingen');

    expect(
      formatOpenItems({
        open_receivables_count: 0,
        overdue_receivables_count: 0,
        open_payables_count: 0,
        overdue_payables_count: 0,
      }),
    ).toBe('Ingen åpne');
    expect(
      formatOpenItems({
        open_receivables_count: 2,
        overdue_receivables_count: 1,
        open_payables_count: 1,
        overdue_payables_count: 0,
      }),
    ).toBe('2 kundefordringer (1 forfalt) · 1 leverandør');

    expect(
      formatDelegatedAccess({
        access_packages: ['urn:altinn:accesspackage:regnskapsforer-med-signeringsrettighet'],
        roles: ['REGN'],
      }),
    ).toBe('Tilgangspakker: regnskapsforer-med-signeringsrettighet · Roller: REGN');

    expect(newCompanyUrlFor('999 888 777', 'Klient AS')).toBe(
      '/nytt-selskap/?orgnr=999888777&navn=Klient+AS',
    );
  });

  it('builds calm PSD2 badges for connected accounts, consent warnings, and pending BankID payments', () => {
    expect(clientBankBadges({})).toEqual([]);
    expect(
      clientBankBadges({
        psd2_connected_accounts: 2,
        psd2_consent_status: 'utlop_snart',
        psd2_consent_expires_at: '2026-12-20T00:00:00+00:00',
        psd2_pending_payments_count: 1,
      }),
    ).toEqual([
      { label: '2 bankkontoer (PSD2)', tone: 'ok' },
      { label: 'Banksamtykke utløper snart', tone: 'varsel' },
      { label: '1 betaling venter på BankID', tone: 'varsel' },
    ]);
    expect(
      clientBankBadges({
        psd2_connected_accounts: 1,
        psd2_consent_status: 'utlopt',
        psd2_pending_payments_count: 3,
      }),
    ).toEqual([
      { label: '1 bankkonto (PSD2)', tone: 'ok' },
      { label: 'Banksamtykke utløpt', tone: 'fare' },
      { label: '3 betalinger venter på BankID', tone: 'varsel' },
    ]);
  });

  it('counts accounts from a direct bank connection beside PSD2', () => {
    expect(clientBankBadges({ direct_bank_accounts: 1 })).toEqual([
      { label: '1 bankkonto (direkte tilkobling)', tone: 'ok' },
    ]);
    expect(clientBankBadges({ psd2_connected_accounts: 1, direct_bank_accounts: 2 })).toEqual([
      { label: '1 bankkonto (PSD2)', tone: 'ok' },
      { label: '2 bankkontoer (direkte tilkobling)', tone: 'ok' },
    ]);
  });
});
