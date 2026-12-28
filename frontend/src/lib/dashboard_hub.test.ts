import { describe, expect, it } from 'vitest';

import type { CashForecast, Company, Frister, Summary } from './api';
import type { OpenBankingOverviewResponse } from './api_bank_payments';
import {
  buildHubActionQueue,
  buildHubBankModel,
  shouldShowDashboardHub,
} from './dashboard_hub_data';

function makeCompany(overrides: Partial<Company> = {}): Company {
  return {
    id: 1,
    organization_id: 1,
    name: 'DIALGA AS',
    orgnr: '938386730',
    organisation_form: 'AS',
    vat_registered: true,
    vat_registered_from: '2025-01-01',
    vat_registered_confirmed: true,
    in_foretaksregisteret: true,
    is_private: false,
    is_test: false,
    verified: true,
    role: 'eier',
    permissions: ['ledger:read', 'ledger:write', 'organization:manage'],
    unbooked_incoming_count: 0,
    ...overrides,
  } as Company;
}

function makeSummary(overrides: Partial<Summary> = {}): Summary {
  return {
    financial_year: 2026,
    total_in: '347500.00',
    total_out: '76951.78',
    net: '270548.22',
    entry_count: 19,
    output_vat: '52000.00',
    input_vat: '3681.00',
    vat_position: '48319.00',
    vat_settled: '0.00',
    cash_position: '74896.06',
    credit_card_balance: '0.00',
    payroll_payable: '0.00',
    books_through: '2026-12-20',
    positions_as_of: null,
    by_type: [],
    ...overrides,
  };
}

function makeForecast(overrides: Partial<CashForecast> = {}): CashForecast {
  return {
    company_id: 1,
    as_of: '2026-12-20',
    horizon_days: 90,
    horizon_end: '2027-03-20',
    include_recurring: true,
    include_payroll: true,
    include_mva: true,
    opening_balance: '74896.06',
    ending_balance: '112400.00',
    lowest_balance: '26577.06',
    lowest_balance_date: '2027-02-10',
    goes_negative: false,
    total_inflows: '95000.00',
    total_outflows: '57496.06',
    net_change: '37503.94',
    overdue_receivables_total: '0.00',
    overdue_payables_total: '0.00',
    cash_accounts: [
      { account_number: '1920', description: 'Bankinnskudd', balance: '72110.27' },
      { account_number: '1950', description: 'Skattetrekkskonto', balance: '2785.79' },
    ],
    weekly_points: [],
    monthly_points: [],
    events: [],
    overdue_items: [],
    warnings: [],
    opening_balance_source: 'gl',
    gl_opening_balance: '74896.06',
    gl_vs_live_bank_diff: '0.00',
    ...overrides,
  };
}

function makePsd2(
  overrides: Partial<OpenBankingOverviewResponse> = {},
): OpenBankingOverviewResponse {
  return {
    company_id: 1,
    configured: true,
    environment: 'production',
    onboarding_status: 'Accepted',
    active_consents_count: 1,
    expiring_consents: [],
    connected_accounts: [
      {
        id: 10,
        company_id: 1,
        consent_id: 5,
        company_bank_account_id: 1,
        company_bank_account: '42146010339',
        provider: 'ztl',
        external_account_id: 'ext-1',
        name: 'Sponset',
        bic: 'DNBANOKK',
        bban: '42146010339',
        iban: null,
        country: 'NO',
        account_type: 'CACC',
        currency: 'NOK',
        owner_name: 'DIALGA AS',
        booked_balance: '72110.27',
        available_balance: '72110.27',
        balance_currency: 'NOK',
        balance_fetched_at: '2026-12-20T10:00:00Z',
        last_synced_at: '2026-12-20T10:00:00Z',
        consent_status: 'aktiv',
      },
      {
        id: 11,
        company_id: 1,
        consent_id: 5,
        company_bank_account_id: 2,
        company_bank_account: '42143341180',
        provider: 'ztl',
        external_account_id: 'ext-2',
        name: 'Firmak',
        bic: 'DNBANOKK',
        bban: '42143341180',
        iban: null,
        country: 'NO',
        account_type: 'CACC',
        currency: 'NOK',
        owner_name: 'DIALGA AS',
        booked_balance: '2785.79',
        available_balance: '2785.79',
        balance_currency: 'NOK',
        balance_fetched_at: '2026-12-20T10:00:00Z',
        last_synced_at: '2026-12-20T10:00:00Z',
        consent_status: 'aktiv',
      },
    ],
    total_booked_nok: '74896.06',
    total_available_nok: '74896.06',
    pending_approvals_count: 0,
    partly_signed_count: 0,
    in_progress_count: 0,
    completed_unbooked_count: 2,
    unmatched_bank_lines_count: 52,
    ...overrides,
  };
}

function makeFrister(
  frister: Frister['frister'] = [],
  today = '2026-12-20',
): Frister {
  return {
    company_id: 1,
    today,
    until: '2027-12-20',
    organisation_form: 'AS',
    covers_yearly: true,
    vat_registered: true,
    register_checked_at: null,
    wound_up_on: null,
    skatteetaten_status: 'ikke_hentet',
    skatteetaten_melding: null,
    skatteetaten_systembruker_klar: false,
    frister,
  };
}

describe('buildHubActionQueue', () => {
  it('orders overdue deadlines and warnings ahead of routine inbox and bank items', () => {
    const frister = makeFrister([
      {
        kind: 'mva_melding',
        label: 'Mva-melding 5. termin',
        deadline: '2026-12-10',
        recipient: 'skatteetaten',
        note: null,
        opprinnelig_frist: null,
        flyttet_grunn: null,
        kilde: 'beregnet',
        is_overdue: true,
        done: false,
        done_by: null,
        year: 2026,
        termin: 5,
        naering: null,
        files_from_myntos: true,
      },
    ]);

    const queue = buildHubActionQueue({
      company: makeCompany({ unbooked_incoming_count: 7 }),
      summary: makeSummary(),
      forecast: makeForecast({
        overdue_payables_total: '12450.00',
        overdue_items: [
          {
            event_date: '2026-12-12',
            category: 'leverandorgjeld',
            category_label: 'Leverandørfaktura',
            description: 'Telenor',
            counterparty: 'Telenor',
            reference: '101',
            amount: '-12450.00',
            is_projected: false,
            is_overdue: true,
            source_route: '/leverandorfaktura/',
            source_id: 1,
            currency_note: null,
          },
        ],
      }),
      frister,
      psd2: makePsd2({ pending_approvals_count: 1 }),
    });

    expect(queue.badgeTone).toBe('over');
    expect(queue.items.map((item) => item.id)).toEqual([
      'overdue-frist-mva_melding-2026-12-10',
      'psd2-pending-approval',
      'overdue-payables',
      'unbooked-inbox',
      'psd2-completed-unbooked',
      'psd2-unmatched-lines',
    ]);
    expect(queue.items[0]?.href).toBe('/mva/#2026-5');
    expect(queue.items[3]?.href).toBe('/innkommende/');
    expect(queue.items[4]?.href).toBe('/organisasjon/#bankintegrasjon');
    expect(queue.items[5]?.href).toBe('/bank/');
  });

  it('works cleanly without PSD2 and surfaces filed-unpaid VAT and imminent deadlines', () => {
    const frister = makeFrister([
      {
        kind: 'a_melding',
        label: 'A-melding for desember',
        deadline: '2026-12-23',
        recipient: 'skatteetaten',
        note: null,
        opprinnelig_frist: null,
        flyttet_grunn: null,
        kilde: 'beregnet',
        is_overdue: false,
        done: false,
        done_by: null,
        year: 2026,
        termin: 12,
        naering: null,
        files_from_myntos: true,
      },
    ]);

    const queue = buildHubActionQueue({
      company: makeCompany({ unbooked_incoming_count: 3 }),
      summary: makeSummary({ vat_settled: '15000.00' }),
      forecast: makeForecast({ overdue_receivables_total: '25000.00' }),
      frister,
      psd2: null,
    });

    expect(queue.items.map((item) => item.id)).toEqual([
      'unbooked-inbox',
      'overdue-receivables',
      'vat-settled-unpaid',
      'imminent-frist-a_melding-2026-12-23',
    ]);
    expect(queue.badgeTone).toBe('warn'); // deadline within 3 days
  });

  it('does not count overdue supplier credit notes as overdue customer or supplier bills to pay', () => {
    const queue = buildHubActionQueue({
      company: makeCompany(),
      summary: makeSummary(),
      forecast: makeForecast({
        overdue_receivables_total: '0.00',
        overdue_payables_total: '3200.00',
        overdue_items: [
          {
            event_date: '2026-12-10',
            category: 'leverandorgjeld',
            category_label: 'Leverandørfaktura',
            description: 'Leverandørfaktura LF-1, Leverandør AS',
            counterparty: 'Leverandør AS',
            reference: 'LF-1',
            amount: '-3200.00',
            is_projected: false,
            is_overdue: true,
            source_route: '/leverandorfaktura/',
            source_id: 1,
            currency_note: null,
          },
          {
            event_date: '2026-12-15',
            category: 'leverandorgjeld',
            category_label: 'Leverandørfaktura',
            description: 'Leverandørkreditnota LK-1, Leverandør AS',
            counterparty: 'Leverandør AS',
            reference: 'LK-1',
            amount: '1800.00',
            is_projected: false,
            is_overdue: true,
            source_route: '/leverandorfaktura/',
            source_id: 2,
            currency_note: null,
          },
        ],
      }),
      frister: makeFrister([]),
      psd2: null,
    });

    expect(queue.items.map((item) => item.id)).toEqual(['overdue-payables']);
    expect(queue.items[0]?.label).toBe('1 forfalt leverandørfaktura');
  });

  it('returns calm all-clear state when nothing is pending', () => {
    const queue = buildHubActionQueue({
      company: makeCompany({ unbooked_incoming_count: 0 }),
      summary: makeSummary({ vat_settled: '0.00' }),
      forecast: makeForecast(),
      frister: makeFrister([]),
      psd2: null,
    });

    expect(queue.items).toHaveLength(0);
    expect(queue.badgeTone).toBe('ok');
    expect(queue.badgeText).toBe('Alt er ajour');
    expect(queue.footerLinks.length).toBeGreaterThan(0);
  });
});

describe('buildHubBankModel', () => {
  it('hides duplicate available balance when equal to booked, and computes free cash after VAT', () => {
    const model = buildHubBankModel({
      company: makeCompany(),
      summary: makeSummary({ vat_position: '48319.00' }),
      forecast: makeForecast({ gl_vs_live_bank_diff: '0.00' }),
      frister: null,
      psd2: makePsd2(),
    });

    expect(model.mode).toBe('live');
    expect(model.subtitle).toContain('74');
    expect(model.subtitle).not.toContain('Disponibelt');
    expect(model.accounts[0]?.secondaryBalance).toBeNull();
    expect(model.metrics[0]?.value).toBe('Avstemt');
    expect(model.metrics[1]?.label).toBe('Etter anslått mva');
    expect(model.metrics[1]?.value).toContain('26');
    expect(model.metrics[1]?.value).toContain('577,06');
  });

  it('shows secondary available balance and GL diff warning when they diverge', () => {
    const psd2 = makePsd2({
      total_booked_nok: '74896.06',
      total_available_nok: '70000.00',
    });
    psd2.connected_accounts[0]!.available_balance = '67214.21';

    const model = buildHubBankModel({
      company: makeCompany(),
      summary: makeSummary(),
      forecast: makeForecast({ gl_vs_live_bank_diff: '-12500.50', gl_opening_balance: '87396.56' }),
      frister: null,
      psd2,
    });

    expect(model.subtitle).toContain('Disponibelt');
    expect(model.accounts[0]?.secondaryBalance).toContain('Disponibelt');
    expect(model.accounts[1]?.secondaryBalance).toBeNull();
    expect(model.metrics[0]?.tone).toBe('warn');
    expect(model.metrics[0]?.value).toContain('12');
    expect(model.metrics[0]?.value).toContain('500,50');
  });

  it('shows the bank balance of a direct bank connection without PSD2', () => {
    const model = buildHubBankModel({
      company: makeCompany(),
      summary: makeSummary(),
      forecast: makeForecast({
        live_booked_total: '9250.00',
        live_available_total: '9250.00',
        gl_vs_live_bank_diff: '0.00',
        live_bank_accounts: [
          {
            connected_account_id: null,
            name: 'Testbanken',
            account: '15062033158',
            currency: 'NOK',
            booked_balance: '9250.00',
            available_balance: null,
            balance_fetched_at: null,
            last_synced_at: '2026-12-21T08:00:00Z',
            consent_status: null,
            balance_date: '2026-12-21',
          },
        ],
      }),
      frister: null,
      psd2: null,
    });

    expect(model.mode).toBe('live');
    expect(model.accounts.map((row) => row.name)).toEqual(['Testbanken']);
    expect(model.accounts[0]?.primaryBalance).toContain('250,00');
    // The sync button and its setup page belong to PSD2.
    expect(model.showSyncButton).toBe(false);
    expect(model.headerLink?.href).toBe('/organisasjon/#tilkoblinger');
  });

  it('switches cleanly to booked GL accounts when PSD2 is not connected', () => {
    const model = buildHubBankModel({
      company: makeCompany(),
      summary: makeSummary({ cash_position: '74896.06', vat_position: '48319.00' }),
      forecast: makeForecast(),
      frister: null,
      psd2: null,
    });

    expect(model.mode).toBe('booked');
    expect(model.title).toBe('Bank og kasse');
    expect(model.showSyncButton).toBe(false);
    expect(model.accounts).toHaveLength(2);
    expect(model.accounts[0]?.name).toBe('Bankinnskudd');
    expect(model.accounts[0]?.meta).toBe('Konto 1920');
    expect(model.metrics[0]?.label).toBe('Etter anslått mva');
    expect(model.metrics[1]?.label).toBe('Oppdatert til');
    expect(model.footerLinks.map((l) => l.href)).toEqual([
      '/bank/',
      '/betalinger/',
      '/organisasjon/#bankintegrasjon',
    ]);
  });

  it('never computes free cash from stale VAT when books are behind a VAT deadline', () => {
    const model = buildHubBankModel({
      company: makeCompany(),
      summary: makeSummary({ positions_as_of: '2025-12-31', vat_position: '48319.00' }),
      forecast: makeForecast(),
      frister: null,
      psd2: null,
    });

    expect(model.metrics[0]?.value).toBe('–');
    expect(model.metrics[0]?.note).toContain('2025');
  });

  it('omits VAT and corporate PSD2 links for private individuals without orgnr', () => {
    const model = buildHubBankModel({
      company: makeCompany({ is_private: true, orgnr: null, vat_registered: false }),
      summary: makeSummary({ vat_position: '0.00' }),
      forecast: makeForecast(),
      frister: null,
      psd2: null,
    });

    expect(model.mode).toBe('booked');
    expect(model.metrics.some((m) => m.label.includes('mva'))).toBe(false);
    expect(model.footerLinks.map((l) => l.href)).toEqual(['/bank/']);
  });
});

describe('shouldShowDashboardHub', () => {
  it('hides hub during first-run onboarding when company has no inbox or bank activity', () => {
    expect(
      shouldShowDashboardHub({
        firstRunVisible: true,
        company: makeCompany({ unbooked_incoming_count: 0 }),
        psd2: null,
      }),
    ).toBe(false);
  });

  it('shows hub during first-run if inbox items or live bank accounts already exist', () => {
    expect(
      shouldShowDashboardHub({
        firstRunVisible: true,
        company: makeCompany({ unbooked_incoming_count: 2 }),
        psd2: null,
      }),
    ).toBe(true);
    expect(
      shouldShowDashboardHub({
        firstRunVisible: true,
        company: makeCompany({ unbooked_incoming_count: 0 }),
        psd2: makePsd2(),
      }),
    ).toBe(true);
  });
});
