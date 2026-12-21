import { describe, expect, it } from 'vitest';
import type { MvaRegistrationOverview } from './api';
import { describeMvaGoal, shouldShowMvaGoalCard, statusTone } from './dashboard_goals';
import { parseMoneyInput } from './mva_registrering_retro';

function makeOverview(overrides: Partial<MvaRegistrationOverview> = {}): MvaRegistrationOverview {
  return {
    company_id: 1,
    as_of: '2026-05-15',
    window_start: '2025-05-16',
    window_end: '2026-05-15',
    status: 'under_grense',
    show_on_home: true,
    vat_registered: false,
    vat_registered_from: null,
    suggested_registered_from: '2026-05-15',
    threshold_amount: '50000.00',
    charitable_threshold: false,
    goal_hidden: false,
    rolling_12m_turnover: '25000.00',
    excluded_income_12m: '0.00',
    remaining_amount: '25000.00',
    progress_percent: 50,
    crossed_on: null,
    crossing_voucher_id: null,
    crossing_invoice_id: null,
    crossing_invoice_number: null,
    draft_invoices_count: 0,
    draft_invoices_total: '0.00',
    projected_with_drafts: '25000.00',
    draft_would_cross: false,
    etterfakturering_candidates: [],
    completed_etterfakturaer: [],
    retroactive_window_start: '2023-05-15',
    retroactive_window_end: '2026-05-14',
    retroactive_candidates: [],
    estimated_recoverable_vat: '0.00',
    retroactive_claims: [],
    total_claimed_vat: '0.00',
    suggested_melding_merknad: null,
    checklist: [],
    skatteetaten_url: 'https://www.skatteetaten.no/',
    ...overrides,
  };
}

describe('dashboard_goals', () => {
  it('uses warn tone when approaching or passed, and accent otherwise', () => {
    expect(statusTone('under_grense')).toBe('accent');
    expect(statusTone('naermer_seg')).toBe('warn');
    expect(statusTone('passert')).toBe('warn');
    expect(statusTone('registrert')).toBe('accent');
  });

  it('surfaces open draft crossing notice before threshold is crossed', () => {
    const view = describeMvaGoal(
      makeOverview({
        status: 'naermer_seg',
        rolling_12m_turnover: '45000.00',
        remaining_amount: '5000.00',
        progress_percent: 90,
        draft_invoices_count: 1,
        draft_invoices_total: '10000.00',
        projected_with_drafts: '55000.00',
        draft_would_cross: true,
      }),
    );
    expect(view.tone).toBe('warn');
    expect(view.barPercent).toBe(90);
    expect(view.draftNotice).not.toBeNull();
    expect(view.draftNotice).toContain('fakturautkast');
  });

  it('summarises pending etterfakturering and retroactive candidates after registration', () => {
    const view = describeMvaGoal(
      makeOverview({
        status: 'registrert',
        vat_registered: true,
        vat_registered_from: '2026-05-01',
        progress_percent: 100,
        etterfakturering_candidates: [
          {
            document_id: 10,
            document_number: '2026-0005',
            issue_date: '2026-05-01',
            delivery_date: '2026-05-01',
            buyer_name: 'Kunde AS',
            currency_code: 'NOK',
            net_amount: '60000.00',
            already_paid: '60000.00',
            estimated_vat_25: '15000.00',
            is_crossing_invoice: true,
          },
        ],
      }),
    );
    expect(view.badgeText).toBe('Mva-registrert');
    expect(view.subtitle).toContain('1 faktura klar for etterfakturering');
    expect(view.ctaLabel).toContain('Fullfør overgangen');
  });

  it('hides the homescreen goal card whenever the company is already VAT-registered', () => {
    expect(shouldShowMvaGoalCard(makeOverview())).toBe(true);
    expect(
      shouldShowMvaGoalCard(
        makeOverview({
          status: 'registrert',
          vat_registered: true,
          show_on_home: true,
        }),
      ),
    ).toBe(false);
    expect(shouldShowMvaGoalCard(makeOverview({ show_on_home: false }))).toBe(false);
    expect(shouldShowMvaGoalCard(makeOverview({ status: 'ikke_aktuelt' }))).toBe(false);
  });
});

describe('parseMoneyInput', () => {
  it('normalises Norwegian comma and space formatting into fixed decimals', () => {
    expect(parseMoneyInput('2 500,50')).toBe('2500.50');
    expect(parseMoneyInput('125')).toBe('125.00');
    expect(parseMoneyInput('0')).toBeNull();
    expect(parseMoneyInput('-100')).toBeNull();
    expect(parseMoneyInput('abc')).toBeNull();
  });
});

