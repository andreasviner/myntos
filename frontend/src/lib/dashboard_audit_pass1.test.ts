/**
 * Regression tests for dashboard permissions, stale-company async races,
 * money precision, chart edge cases, and mascot timer/RAF lifecycle hygiene.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { CashForecast, Company, Frister, MvaRegistrationOverview, Summary } from './api';
import type { OpenBankingOverviewResponse } from './api_bank_payments';
import { dateLong, dateShort, parseDate } from './chart_dates';
import { niceTicks } from './chart_format';
import { layoutBars, px } from './chart_layout';
import { renderChart } from './charts';
import { inntekterPerManed } from './charts.fixtures';
import { describeMvaGoal } from './dashboard_goals';
import { createDashboardHub } from './dashboard_hub';
import { buildHubActionQueue, buildHubBankModel } from './dashboard_hub_data';
import { firstRunActionsFor, isZeroForecast } from './dashboard_onboarding';
import { formatPsd2AccountAmount } from './dashboard_psd2';
import { renderHomeImportInvite, renderHomeSummary } from './home_overview_tables';
import { Actor } from './mynt_actor';
import { ACTS } from './mynt_acts';
import { startOverviewMynt } from './mynt_overview';
import { stage } from './mynt_stage';

function makeCompany(overrides: Partial<Company> = {}): Company {
  return {
    id: 1,
    organization_id: 1,
    name: 'Testbedrift AS',
    orgnr: '912345678',
    organisation_form: 'AS',
    vat_registered: true,
    vat_registered_from: '2025-01-01',
    vat_registered_confirmed: true,
    in_foretaksregisteret: true,
    is_private: false,
    is_test: false,
    verified: true,
    role: 'eier',
    permissions: ['ledger:read', 'ledger:write', 'invoices:write', 'organization:manage'],
    unbooked_incoming_count: 0,
    ...overrides,
  } as Company;
}

function makeSummary(overrides: Partial<Summary> = {}): Summary {
  return {
    financial_year: 2026,
    total_in: '100000.00',
    total_out: '50000.00',
    net: '50000.00',
    entry_count: 5,
    output_vat: '25000.00',
    input_vat: '10000.00',
    vat_position: '15000.00',
    vat_settled: '0.00',
    cash_position: '50000.00',
    credit_card_balance: '0.00',
    payroll_payable: '0.00',
    books_through: '2026-06-01',
    positions_as_of: null,
    by_type: [],
    ...overrides,
  };
}

function makeForecast(overrides: Partial<CashForecast> = {}): CashForecast {
  return {
    company_id: 1,
    as_of: '2026-06-01',
    horizon_days: 90,
    horizon_end: '2026-08-30',
    include_recurring: true,
    include_payroll: true,
    include_mva: true,
    opening_balance: '0.00',
    ending_balance: '0.00',
    lowest_balance: '0.00',
    lowest_balance_date: '2026-06-01',
    goes_negative: false,
    total_inflows: '0.00',
    total_outflows: '0.00',
    net_change: '0.00',
    overdue_receivables_total: '0.00',
    overdue_payables_total: '0.00',
    cash_accounts: [],
    weekly_points: [],
    monthly_points: [],
    events: [],
    overdue_items: [],
    warnings: [],
    opening_balance_source: 'gl',
    gl_opening_balance: '0.00',
    gl_vs_live_bank_diff: '0.00',
    ...overrides,
  };
}

function makeFakeNode(tag = 'div') {
  const listeners = new Map<string, Array<(ev: unknown) => void>>();
  const attrs = new Map<string, string>();
  const node: {
    localName: string;
    tagName: string;
    hidden: boolean;
    disabled: boolean;
    className: string;
    href: string;
    textContent: string;
    value: string;
    selectionEnd: number;
    clientWidth: number;
    isConnected: boolean;
    parentElement: typeof node | null;
    dataset: Record<string, string>;
    style: Record<string, string>;
    children: Array<typeof node>;
    childElementCount: number;
    setAttribute: (k: string, v: string) => void;
    getAttribute: (k: string) => string | null;
    removeAttribute: (k: string) => void;
    append: (...items: unknown[]) => void;
    appendChild: <T>(item: T) => T;
    replaceChildren: (...items: unknown[]) => void;
    replaceWith: (next: unknown) => void;
    addEventListener: (ev: string, fn: (e: unknown) => void) => void;
    removeEventListener: (ev: string, fn: (e: unknown) => void) => void;
    dispatch: (ev: string, payload?: unknown) => void;
    querySelector: (sel: string) => typeof node | null;
    querySelectorAll: (sel: string) => Array<typeof node>;
    getBoundingClientRect: () => { left: number; top: number; width: number; height: number };
    getContext: () => null;
    _listeners: typeof listeners;
    _replaceChildrenCalls: number;
  } = {
    localName: tag.toLowerCase(),
    tagName: tag.toUpperCase(),
    hidden: false,
    disabled: false,
    className: '',
    href: '',
    textContent: '',
    value: '',
    selectionEnd: 0,
    clientWidth: 300,
    isConnected: true,
    parentElement: null,
    dataset: {},
    style: {},
    children: [],
    get childElementCount() {
      return this.children.length;
    },
    setAttribute(k: string, v: string) {
      attrs.set(k, String(v));
      if (k === 'class') this.className = String(v);
    },
    getAttribute(k: string) {
      return attrs.get(k) ?? null;
    },
    removeAttribute(k: string) {
      attrs.delete(k);
    },
    append(...items: unknown[]) {
      for (const item of items) this.appendChild(item);
    },
    appendChild<T>(item: T): T {
      if (item && typeof item === 'object' && 'localName' in item) {
        const child = item as unknown as typeof node;
        child.parentElement = this;
        this.children.push(child);
      }
      return item;
    },
    replaceChildren(...items: unknown[]) {
      this._replaceChildrenCalls += 1;
      this.children.length = 0;
      this.append(...items);
    },
    replaceWith(next: unknown) {
      const parent = this.parentElement;
      if (!parent) return;
      const idx = parent.children.indexOf(this);
      if (idx >= 0 && next && typeof next === 'object' && 'localName' in next) {
        const nextNode = next as typeof node;
        nextNode.parentElement = parent;
        parent.children[idx] = nextNode;
        this.parentElement = null;
      }
    },
    addEventListener(ev: string, fn: (e: unknown) => void) {
      const list = listeners.get(ev) ?? [];
      list.push(fn);
      listeners.set(ev, list);
    },
    removeEventListener(ev: string, fn: (e: unknown) => void) {
      const list = listeners.get(ev);
      if (!list) return;
      const idx = list.indexOf(fn);
      if (idx >= 0) list.splice(idx, 1);
    },
    dispatch(ev: string, payload: unknown = {}) {
      for (const fn of [...(listeners.get(ev) ?? [])]) fn(payload);
    },
    querySelector(sel: string) {
      return this.querySelectorAll(sel)[0] ?? null;
    },
    querySelectorAll(sel: string) {
      const out: Array<typeof node> = [];
      const walk = (n: typeof node): void => {
        for (const c of n.children) {
          if (sel === ':scope > .chart-tooltip') {
            if (n === this && c.className.split(/\s+/).includes('chart-tooltip')) out.push(c);
          } else if (sel.startsWith('[data-mynt="') && sel.endsWith('"]')) {
            const want = sel.slice('[data-mynt="'.length, -2);
            if (c.getAttribute('data-mynt') === want) out.push(c);
          } else if (sel.startsWith('[data-mynt-layer="') && sel.endsWith('"]')) {
            const want = sel.slice('[data-mynt-layer="'.length, -2);
            if (c.getAttribute('data-mynt-layer') === want) out.push(c);
          } else if (sel === '[data-mynt-prop]') {
            if (c.getAttribute('data-mynt-prop') !== null) out.push(c);
          } else if (sel === '[data-mynt-overview]') {
            if (c.getAttribute('data-mynt-overview') !== null) out.push(c);
          } else if (sel === '#ki-home-input') {
            if (c.getAttribute('id') === 'ki-home-input') out.push(c);
          } else if (sel.startsWith('.')) {
            if (c.className.split(/\s+/).includes(sel.slice(1))) out.push(c);
          }
          walk(c);
        }
      };
      walk(this);
      return out;
    },
    getBoundingClientRect() {
      return { left: 0, top: 0, width: 200, height: 200 };
    },
    getContext() {
      return null;
    },
    _listeners: listeners,
    _replaceChildrenCalls: 0,
  };
  return node;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('dashboard_hub_data permissions, sorting, and money edge cases', () => {
  it('hides write footer CTAs for read-only viewer/revisor roles', () => {
    const viewer = makeCompany({
      role: 'leser',
      permissions: ['ledger:read', 'invoices:read', 'organization:read', 'member:read'],
    });
    const queue = buildHubActionQueue({
      company: viewer,
      summary: makeSummary(),
      forecast: makeForecast(),
      frister: null,
      psd2: null,
    });
    expect(queue.footerLinks.map((l) => l.href)).toEqual(['/innkommende/', '/frister/']);

    const privateViewer = makeCompany({
      is_private: true,
      orgnr: null,
      role: 'leser',
      permissions: ['ledger:read', 'invoices:read'],
    });
    const privateQueue = buildHubActionQueue({
      company: privateViewer,
      summary: makeSummary(),
      forecast: makeForecast(),
      frister: null,
      psd2: null,
    });
    expect(privateQueue.footerLinks).toEqual([]);

    const bank = buildHubBankModel({
      company: viewer,
      summary: makeSummary(),
      forecast: makeForecast(),
      frister: null,
      psd2: null,
    });
    expect(bank.showSyncButton).toBe(false);
    expect(bank.footerLinks.map((l) => l.href)).toEqual(['/betalinger/']);
  });

  it('omits live bank connect link for synthetic sandbox orgnr (999xxxxxx)', () => {
    const sandbox = makeCompany({ orgnr: '999123456', is_test: false });
    const bank = buildHubBankModel({
      company: sandbox,
      summary: makeSummary(),
      forecast: makeForecast(),
      frister: null,
      psd2: null,
    });
    expect(bank.footerLinks.map((l) => l.href)).not.toContain('/organisasjon/#bankintegrasjon');
  });

  it('selects the truly soonest imminent deadline even when API returns deadlines unsorted', () => {
    const frister: Frister = {
      company_id: 1,
      today: '2026-06-01',
      until: '2027-06-01',
      organisation_form: 'AS',
      covers_yearly: true,
      vat_registered: true,
      register_checked_at: null,
      wound_up_on: null,
      skatteetaten_status: 'ikke_hentet',
      skatteetaten_melding: null,
      skatteetaten_systembruker_klar: false,
      frister: [
        {
          kind: 'mva_melding',
          label: 'Senere frist',
          deadline: '2026-06-10',
          recipient: 'skatteetaten',
          note: null,
          opprinnelig_frist: null,
          flyttet_grunn: null,
          kilde: 'beregnet',
          is_overdue: false,
          done: false,
          done_by: null,
          year: 2026,
          termin: 2,
          naering: null,
          files_from_myntos: true,
        },
        {
          kind: 'a_melding',
          label: 'Tidligste frist',
          deadline: '2026-06-03',
          recipient: 'skatteetaten',
          note: null,
          opprinnelig_frist: null,
          flyttet_grunn: null,
          kilde: 'beregnet',
          is_overdue: false,
          done: false,
          done_by: null,
          year: 2026,
          termin: 5,
          naering: null,
          files_from_myntos: true,
        },
      ],
    };

    const queue = buildHubActionQueue({
      company: makeCompany(),
      summary: makeSummary(),
      forecast: makeForecast(),
      frister,
      psd2: null,
    });
    expect(queue.items).toHaveLength(1);
    expect(queue.items[0]?.label).toBe('Tidligste frist');
    expect(queue.items[0]?.tone).toBe('warn');
  });

  it('does not subtract a credit-card overpayment from unpaid payroll liabilities', () => {
    const bank = buildHubBankModel({
      company: makeCompany(),
      summary: makeSummary({
        vat_position: '0.00',
        payroll_payable: '10000.00',
        credit_card_balance: '-500.00',
      }),
      forecast: makeForecast(),
      frister: null,
      psd2: null,
    });
    const pending = bank.metrics.find((m) => m.label === 'Ikke betalt ut ennå');
    expect(pending).toBeDefined();
    expect(pending?.value).toContain('10');
    expect(pending?.value).toContain('000,00');
  });
});

describe('dashboard_psd2 safe currency formatting', () => {
  it('never throws RangeError on malformed or non-ISO-4217 currency codes', () => {
    expect(formatPsd2AccountAmount('1250.50', 'NO')).toBe('1250.50 NO');
    expect(formatPsd2AccountAmount('1250.50', 'USDT')).toBe('1250.50 USDT');
    expect(formatPsd2AccountAmount('1250.50', '???')).toBe('1250.50 ???');
    expect(formatPsd2AccountAmount(null, 'EUR')).toBe('–');
  });
});

describe('dashboard_onboarding exact decimal and sandbox checks', () => {
  it('uses exact decimal zero checks instead of float Number() parsing', () => {
    expect(isZeroForecast(makeForecast({ opening_balance: '-0.00', ending_balance: '0' }))).toBe(
      true,
    );
    expect(isZeroForecast(makeForecast({ opening_balance: '' }))).toBe(false);
    expect(isZeroForecast(makeForecast({ total_inflows: '0.01' }))).toBe(false);
  });

  it('treats synthetic 999xxxxxx orgnr as a test company in first-run actions', () => {
    const actions = firstRunActionsFor(makeCompany({ orgnr: '999888777', is_test: false }));
    expect(actions.map((a) => a.href)).toEqual([
      '/faktura/',
      '/kontantstrom/?retning=ut',
      '/regnskap/',
    ]);
  });
});

describe('dashboard_goals finite progress guard', () => {
  it('guards NaN/Infinity progress_percent and accepts "0" as zero claimed VAT', () => {
    const view = describeMvaGoal({
      company_id: 1,
      as_of: '2026-05-15',
      window_start: '2025-05-16',
      window_end: '2026-05-15',
      status: 'registrert',
      show_on_home: false,
      vat_registered: true,
      vat_registered_from: '2026-05-01',
      suggested_registered_from: '2026-05-15',
      threshold_amount: '50000.00',
      charitable_threshold: false,
      goal_hidden: false,
      rolling_12m_turnover: '55000.00',
      excluded_income_12m: '0.00',
      remaining_amount: '0.00',
      progress_percent: Number.NaN,
      crossed_on: null,
      crossing_voucher_id: null,
      crossing_invoice_id: null,
      crossing_invoice_number: null,
      draft_invoices_count: 0,
      draft_invoices_total: '0.00',
      projected_with_drafts: '55000.00',
      draft_would_cross: false,
      etterfakturering_candidates: [],
      completed_etterfakturaer: [],
      retroactive_window_start: '2023-05-15',
      retroactive_window_end: '2026-05-14',
      retroactive_candidates: [
        {
          source_transaction_id: 1,
          voucher_no: '1',
          occurred_on: '2026-04-01',
          description: 'Utstyr',
          account_number: '6540',
          account_description: 'Inventar',
          gross_amount: '12500.00',
          suggested_tax_code: '1',
          suggested_vat_amount: '2500.00',
        },
      ],
      estimated_recoverable_vat: '2500.00',
      retroactive_claims: [],
      total_claimed_vat: '0',
      suggested_melding_merknad: null,
      checklist: [],
      skatteetaten_url: 'https://www.skatteetaten.no/',
    } as MvaRegistrationOverview);
    expect(view.barPercent).toBe(0);
    expect(view.subtitle).toContain('1 kjøp kan inngå i tilbakegående avgiftsoppgjør');
  });
});

describe('dashboard_hub clearOnError race guard', () => {
  it('stays hidden if late PSD2/forecast responses arrive after clearOnError', () => {
    const nodes = new Map<string, ReturnType<typeof makeFakeNode>>();
    for (const id of [
      'overview-hub',
      'psd2-live-status',
      'psd2-sync-btn',
      'hub-actions-badge',
      'hub-actions-empty',
      'hub-actions-empty-title',
      'hub-actions-empty-hint',
      'hub-actions-footer',
      'hub-actions-list',
      'hub-bank-card',
      'hub-bank-heading',
      'hub-bank-summary',
      'hub-bank-link',
      'hub-accounts-list',
      'hub-bank-metrics',
      'hub-bank-footer',
    ]) {
      nodes.set(`#${id}`, makeFakeNode('div'));
    }
    vi.stubGlobal('document', {
      querySelector: (sel: string) => nodes.get(sel) ?? null,
      createElement: (tag: string) => makeFakeNode(tag),
      createElementNS: (_ns: string, tag: string) => makeFakeNode(tag),
    });

    const hub = createDashboardHub();
    hub.reset(makeCompany());
    expect(nodes.get('#overview-hub')?.hidden).toBe(false);

    hub.clearOnError();
    expect(nodes.get('#overview-hub')?.hidden).toBe(true);

    // Late-arriving PSD2 response must not re-reveal the hub over the error state.
    hub.setPsd2({
      company_id: 1,
      configured: true,
      environment: 'production',
      onboarding_status: 'Accepted',
      active_consents_count: 1,
      expiring_consents: [],
      connected_accounts: [
        {
          id: 1,
          company_id: 1,
          consent_id: 1,
          company_bank_account_id: 1,
          company_bank_account: '12345678901',
          provider: 'ztl',
          external_account_id: 'a',
          name: 'Driftskonto',
          bic: null,
          bban: '12345678901',
          iban: null,
          country: 'NO',
          account_type: 'CACC',
          currency: 'NOK',
          owner_name: 'Test',
          booked_balance: '1000.00',
          available_balance: '1000.00',
          balance_currency: 'NOK',
          balance_fetched_at: null,
          last_synced_at: null,
          consent_status: 'aktiv',
        },
      ],
      total_booked_nok: '1000.00',
      total_available_nok: '1000.00',
      pending_approvals_count: 0,
      partly_signed_count: 0,
      in_progress_count: 0,
      completed_unbooked_count: 0,
      unmatched_bank_lines_count: 0,
    } as OpenBankingOverviewResponse);
    expect(nodes.get('#overview-hub')?.hidden).toBe(true);
  });
});

describe('home_overview_tables exact BigInt money & sandbox checks', () => {
  it('treats -0.00 VAT as zero for non-VAT companies and hides import invite for 999xxxxxx sandbox', () => {
    const nodes = new Map<string, ReturnType<typeof makeFakeNode>>();
    for (const id of [
      'stat-in',
      'stat-out',
      'stat-out-note',
      'stat-net',
      'stat-count',
      'ledger-cell-vat',
      'ledger-vat-link',
      'stat-vat',
      'stat-vat-note',
      'books-stop',
      'books-stop-title',
      'books-stop-text',
      'books-stop-import',
      'by-type',
      'by-type-empty',
      'start-import',
      'start-import-title',
      'start-import-text',
      'start-import-link',
      'start-import-dismiss',
    ]) {
      nodes.set(`#${id}`, makeFakeNode('div'));
    }
    vi.stubGlobal('document', {
      querySelector: (sel: string) => nodes.get(sel) ?? null,
      createElement: (tag: string) => makeFakeNode(tag),
      createTextNode: (v: string) => ({ data: v }),
    });
    vi.stubGlobal('window', {
      localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    });

    const nonVat = makeCompany({ vat_registered: false });
    renderHomeSummary(
      makeSummary({ net: '-0.00', vat_position: '-0.00', vat_settled: '-0.00' }),
      nonVat,
    );
    expect(nodes.get('#stat-net')?.className).toBe('stat-value amount-in');
    expect(nodes.get('#stat-vat')?.textContent).toBe('–');
    expect(nodes.get('#stat-vat-note')?.textContent).toBe('Ikke mva-registrert');

    const sandbox = makeCompany({ orgnr: '999000111', is_test: false });
    renderHomeImportInvite([], sandbox, false);
    expect(nodes.get('#start-import')?.hidden).toBe(true);
  });
});

describe('chart safety: invalid calendar dates, extreme ticks, pointermove dedupe, ResizeObserver disconnect', () => {
  it('rejects impossible calendar dates in parseDate/dateShort/dateLong', () => {
    expect(parseDate('2026-02-30')).toBeNull();
    expect(parseDate('2026-04-31')).toBeNull();
    expect(parseDate('2024-02-29')).toEqual({ year: '2024', month: 1, day: 29 });
    expect(dateShort('2026-02-30')).toBe('2026-02-30');
    expect(dateLong('2026-02-30')).toBe('2026-02-30');
  });

  it('never hangs or returns empty ticks on non-finite, overflowed, or subnormal bounds', () => {
    expect(niceTicks(0, Number.POSITIVE_INFINITY)).toEqual([0]);
    expect(niceTicks(Number.NaN, 100)).toEqual([0]);
    expect(niceTicks(-1e308, 1e308)).toEqual([0]);
    expect(niceTicks(0, 1e-323)).toEqual([0]);
    expect(niceTicks(0, 100, 0)).toEqual([0]);
    expect(px(Number.NaN)).toBe('0');
    expect(px(Number.POSITIVE_INFINITY)).toBe('0');
    const bars = layoutBars({
      ...inntekterPerManed,
      view: 'stolper',
      x: null,
      series: [],
      slices: [
        { key: 'a', label: 'A', value: '-1e308', share: '0.5' },
        { key: 'b', label: 'B', value: '1e308', share: '0.5' },
      ],
    });
    expect(Number.isFinite(bars.zeroX)).toBe(true);
  });

  it('dedupes pointermove tooltip updates in the same slot, hides on pointercancel, and disconnects detached ResizeObserver', () => {
    const roState: {
      cb: ((entries: Array<{ contentRect: { width: number } }>) => void) | null;
    } = { cb: null };
    const disconnect = vi.fn();
    class FakeResizeObserver {
      constructor(cb: (entries: Array<{ contentRect: { width: number } }>) => void) {
        roState.cb = cb;
      }
      observe(): void {}
      disconnect(): void {
        disconnect();
      }
    }
    vi.stubGlobal('ResizeObserver', FakeResizeObserver);
    vi.stubGlobal('document', {
      createElement: (tag: string) => makeFakeNode(tag),
      createElementNS: (_ns: string, tag: string) => makeFakeNode(tag),
      createTextNode: (v: string) => ({ data: v }),
    });

    const figure = renderChart(inntekterPerManed) as unknown as ReturnType<typeof makeFakeNode>;
    const plot = figure.querySelector('.chart-plot')!;
    const svg = plot.children.find((c) => c.localName === 'svg')!;
    const tooltip = plot.querySelector(':scope > .chart-tooltip')!;
    const slots = svg.querySelectorAll('.chart-slot');

    expect(tooltip.hidden).toBe(true);
    slots[0]?.dispatch('pointerenter');
    expect(tooltip.hidden).toBe(false);
    const callsAfterEnter = tooltip._replaceChildrenCalls;

    // Repeated pointermove inside the same slot must not rebuild tooltip DOM.
    slots[0]?.dispatch('pointermove');
    slots[0]?.dispatch('pointermove');
    expect(tooltip._replaceChildrenCalls).toBe(callsAfterEnter);

    // Touch cancel hides tooltip cleanly.
    svg.dispatch('pointercancel');
    expect(tooltip.hidden).toBe(true);

    // Detached plot disconnects ResizeObserver on next callback.
    plot.isConnected = false;
    roState.cb?.([{ contentRect: { width: 640 } }]);
    expect(disconnect).toHaveBeenCalledTimes(1);
  });
});

describe('mascot actor, stage, and overview lifecycle', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  it('ignores negative/NaN tick deltas and stays moving while confetti bursts', () => {
    const actor = new Actor({});
    expect(actor.tick(-50)).toBe(true);
    expect(actor.tick(Number.NaN)).toBe(true);
    actor.awakeMs = 0;
    actor.play(ACTS.arsoppgjor);
    expect(actor.tick(16)).toBe(true);
  });

  it('cancels RAF when hidden or off-screen and releases listeners on stop()', () => {
    const rafCallbacks = new Map<number, (now: number) => void>();
    let nextRaf = 1;
    const cancelRaf = vi.fn((id: number) => {
      rafCallbacks.delete(id);
    });
    vi.stubGlobal('requestAnimationFrame', (cb: (now: number) => void) => {
      const id = nextRaf++;
      rafCallbacks.set(id, cb);
      return id;
    });
    vi.stubGlobal('cancelAnimationFrame', cancelRaf);

    const ioState: { cb: ((entries: Array<{ isIntersecting: boolean }>) => void) | null } = {
      cb: null,
    };
    const ioDisconnect = vi.fn();
    vi.stubGlobal(
      'IntersectionObserver',
      class {
        constructor(cb: (entries: Array<{ isIntersecting: boolean }>) => void) {
          ioState.cb = cb;
        }
        observe(): void {}
        disconnect(): void {
          ioDisconnect();
        }
      },
    );

    const docListeners = new Map<string, Set<(ev?: unknown) => void>>();
    const doc = {
      hidden: false,
      addEventListener: (ev: string, fn: (e?: unknown) => void) => {
        const set = docListeners.get(ev) ?? new Set();
        set.add(fn);
        docListeners.set(ev, set);
      },
      removeEventListener: (ev: string, fn: (e?: unknown) => void) => {
        docListeners.get(ev)?.delete(fn);
      },
    };
    vi.stubGlobal('document', doc);

    const svg = makeFakeNode('svg');
    for (const layer of ['behind', 'front']) {
      const g = makeFakeNode('g');
      g.setAttribute('data-mynt-layer', layer);
      svg.appendChild(g);
    }
    for (const part of [
      'shadow',
      'body',
      'eyes',
      'closed',
      'joy',
      'mouth',
      'legLeft',
      'legRight',
      'armLeft',
      'armRight',
      'held',
      'check',
      'flying',
      'trail',
      'waves',
    ]) {
      const el = makeFakeNode('g');
      el.setAttribute('data-mynt', part);
      svg.appendChild(el);
    }
    const area = makeFakeNode('div');
    area.appendChild(svg);

    const onHidden = vi.fn();
    const onVisible = vi.fn();
    const s = stage(
      svg as unknown as SVGSVGElement,
      area as unknown as Element,
      new Actor({}),
      onVisible,
      onHidden,
    );

    s.wake();
    expect(rafCallbacks.size).toBe(1);

    // Tab hidden cancels pending RAF immediately.
    doc.hidden = true;
    for (const fn of docListeners.get('visibilitychange') ?? []) fn();
    expect(cancelRaf).toHaveBeenCalledTimes(1);
    expect(rafCallbacks.size).toBe(0);

    // Returning to tab resumes RAF.
    doc.hidden = false;
    for (const fn of docListeners.get('visibilitychange') ?? []) fn();
    expect(rafCallbacks.size).toBe(1);

    // Scrolling off-screen cancels RAF and triggers onHidden.
    ioState.cb?.([{ isIntersecting: false }]);
    expect(s.onScreen).toBe(false);
    expect(onHidden).toHaveBeenCalledTimes(1);
    expect(rafCallbacks.size).toBe(0);

    // Scrolling back on-screen triggers onVisible and wakes.
    ioState.cb?.([{ isIntersecting: true }]);
    expect(s.onScreen).toBe(true);
    expect(onVisible).toHaveBeenCalledTimes(1);
    expect(rafCallbacks.size).toBe(1);

    s.stop();
    expect(ioDisconnect).toHaveBeenCalledTimes(1);
    expect(docListeners.get('visibilitychange')?.size ?? 0).toBe(0);
  });

  it('pauses overview quiet timer when hidden and never throws paper planes while asleep', () => {
    vi.stubGlobal('requestAnimationFrame', () => 1);
    vi.stubGlobal('cancelAnimationFrame', () => {});
    vi.stubGlobal(
      'IntersectionObserver',
      class {
        observe(): void {}
        disconnect(): void {}
      },
    );
    vi.stubGlobal('localStorage', { getItem: () => '2099-1-1', setItem: () => {} });
    vi.stubGlobal('getComputedStyle', () => ({ paddingLeft: '0', font: '14px sans-serif' }));
    vi.stubGlobal('PointerEvent', class {});

    const docListeners = new Map<string, Set<(ev?: unknown) => void>>();
    const doc = {
      hidden: false,
      activeElement: null,
      createElement: (tag: string) => makeFakeNode(tag),
      addEventListener: (ev: string, fn: (e?: unknown) => void) => {
        const set = docListeners.get(ev) ?? new Set();
        set.add(fn);
        docListeners.set(ev, set);
      },
      removeEventListener: (ev: string, fn: (e?: unknown) => void) => {
        docListeners.get(ev)?.delete(fn);
      },
    };
    vi.stubGlobal('document', doc);
    vi.stubGlobal('window', {
      setTimeout: globalThis.setTimeout.bind(globalThis),
      clearTimeout: globalThis.clearTimeout.bind(globalThis),
    });

    const welcome = makeFakeNode('section');
    const area = makeFakeNode('div');
    const svg = makeFakeNode('svg');
    svg.setAttribute('data-mynt-overview', '');
    for (const layer of ['behind', 'front']) {
      const g = makeFakeNode('g');
      g.setAttribute('data-mynt-layer', layer);
      svg.appendChild(g);
    }
    for (const part of [
      'shadow',
      'body',
      'eyes',
      'closed',
      'joy',
      'mouth',
      'legLeft',
      'legRight',
      'armLeft',
      'armRight',
      'held',
      'check',
      'flying',
      'trail',
      'waves',
    ]) {
      const el = makeFakeNode('g');
      el.setAttribute('data-mynt', part);
      svg.appendChild(el);
    }
    area.appendChild(svg);
    const box = makeFakeNode('textarea');
    box.setAttribute('id', 'ki-home-input');
    welcome.appendChild(area);
    welcome.appendChild(box);

    const setWork = startOverviewMynt(welcome as unknown as HTMLElement);
    expect(vi.getTimerCount()).toBe(1);

    // Hiding the tab clears the quiet timer completely (zero background polling).
    doc.hidden = true;
    for (const fn of docListeners.get('visibilitychange') ?? []) fn();
    expect(vi.getTimerCount()).toBe(0);

    // Returning to tab resumes the single quiet timer.
    doc.hidden = false;
    for (const fn of docListeners.get('visibilitychange') ?? []) fn();
    expect(vi.getTimerCount()).toBe(1);

    // Advance past bored (180s) + sleepy (60s): Mynt falls asleep and leaves zero timers.
    vi.advanceTimersByTime(180_000 + 60_000);
    expect(svg.dataset.asleep).toBe('');
    expect(vi.getTimerCount()).toBe(0);

    // Tab switch while already asleep must NOT re-arm the paper-plane/sleep timer.
    doc.hidden = true;
    for (const fn of docListeners.get('visibilitychange') ?? []) fn();
    doc.hidden = false;
    for (const fn of docListeners.get('visibilitychange') ?? []) fn();
    expect(vi.getTimerCount()).toBe(0);
    expect(svg.dataset.asleep).toBe('');

    // Starting AI work wakes Mynt from sleep cleanly and keeps quiet timer paused while working.
    setWork('working');
    expect(svg.dataset.asleep).toBeUndefined();
    expect(vi.getTimerCount()).toBe(0);

    // Detaching SVG tears down document listeners cleanly on next event.
    svg.isConnected = false;
    for (const fn of [...(docListeners.get('visibilitychange') ?? [])]) fn();
    expect(docListeners.get('visibilitychange')?.size ?? 0).toBe(0);
    expect(docListeners.get('pointermove')?.size ?? 0).toBe(0);
  });
});
