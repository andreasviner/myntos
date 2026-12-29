import { afterEach, describe, expect, it, vi } from 'vitest';

import { KI_PLANS } from '../data/kiplaner';
import type { KiBillingInvoice, KiPeriod, KiStatus, KiSubscription, KiWeeklyUsage } from './api';
import {
  addVatOre,
  buyNote,
  deliveryLabel,
  formatOreKr,
  formatSignedOreKr,
  mayBuy,
  mayManageSubscription,
  monthLine,
  nextLine,
  parseOre,
  planChangeQuote,
  purchaseOutcome,
  returnedReference,
} from './kiplan';

function period(overrides: Partial<KiPeriod> = {}): KiPeriod {
  return {
    reference: 'ref',
    plan: 'pluss',
    plan_name: 'KI Pluss',
    status: 'paid',
    remaining_percent: 75,
    used_percent: 25,
    amount: '186.25',
    starts_at: '2026-11-25T10:00:00Z',
    ends_at: '2026-12-25T10:00:00Z',
    test: false,
    ...overrides,
  };
}

function subscription(overrides: Partial<KiSubscription> = {}): KiSubscription {
  return {
    plan: 'pluss',
    plan_name: 'KI Pluss',
    status: 'active',
    quota_label: '5× ukekvote',
    price_excl_vat: '149.00',
    vat_amount: '37.25',
    price_incl_vat: '186.25',
    currency: 'NOK',
    billing_email: 'faktura@bygg.no',
    started_at: '2026-11-25T10:00:00Z',
    current_period_start: '2026-11-25T10:00:00Z',
    current_period_end: '2026-12-25T10:00:00Z',
    cancel_at_period_end: false,
    canceled_at: null,
    ...overrides,
  };
}

function weekly(overrides: Partial<KiWeeklyUsage> = {}): KiWeeklyUsage {
  return {
    week_start: '2026-11-23',
    resets_at: '2026-11-29T23:00:00Z', // 2026-11-30 00:00 Europe/Oslo
    remaining_percent: 80,
    used_percent: 20,
    ...overrides,
  };
}

function status(overrides: Partial<KiStatus> = {}): KiStatus {
  return {
    ki_enabled: true,
    model_available: true,
    plans_on_sale: true,
    can_buy: true,
    subscription_available: false,
    can_manage_subscription: false,
    levels: [],
    subscription: null,
    weekly: null,
    current: null,
    upcoming: [],
    ...overrides,
  };
}

const TODAY = new Date('2026-11-25T12:00:00Z');

describe('coming back from Mollie', () => {
  it('says a month that starts now starts today', () => {
    const outcome = purchaseOutcome(period(), TODAY);
    expect(outcome).toEqual({
      text: 'KI Pluss er betalt, og gjelder fra i dag til 25. desember.',
      tone: 'ok',
      settled: true,
    });
  });

  it('names the day a month bought ahead starts, never «i dag»', () => {
    const ahead = period({ starts_at: '2026-12-25T10:00:00Z', ends_at: '2027-01-25T10:00:00Z' });
    expect(purchaseOutcome(ahead, TODAY).text).toBe(
      'KI Pluss er betalt, og gjelder fra 25. desember til 25. januar.',
    );
  });

  it('says when no money moved', () => {
    expect(purchaseOutcome(period({ test: true }), TODAY).text).toContain('testmodus');
  });

  it('keeps asking while Mollie has not decided', () => {
    expect(purchaseOutcome(period({ status: 'open' })).settled).toBe(false);
  });

  it('says nothing was charged when it did not go through', () => {
    for (const failed of ['failed', 'canceled', 'expired'] as const) {
      const outcome = purchaseOutcome(period({ status: failed }));
      expect(outcome.tone).toBe('error');
      expect(outcome.text).toContain('ingenting er trukket');
    }
  });
});

describe('the reference in the link', () => {
  it('is read from ?betaling=', () => {
    expect(returnedReference('?betaling=AbC123_def-456')).toBe('AbC123_def-456');
  });

  it('is ignored when it is not shaped like one of ours', () => {
    expect(returnedReference('?betaling=../../companies')).toBeNull();
    expect(returnedReference('?betaling=kort')).toBeNull();
    expect(returnedReference('')).toBeNull();
  });
});

describe('the month and weekly line', () => {
  it('says there is no plan, and that «Lite» stays unlimited', () => {
    expect(monthLine(status())).toBe(
      'Selskapet har ingen KI-plan nå. «Lite» er alltid med, uten grense.',
    );
  });

  it('shows weekly percentage remaining and Monday reset for an active subscription', () => {
    const line = monthLine(status({ subscription: subscription(), weekly: weekly() }));
    expect(line).toContain('KI Pluss: 80 % igjen denne uken');
    expect(line).toContain('mandag 30. november');
    expect(line).toContain('Neste fakturaperiode starter 25. desember.');
  });

  it('says «Lite» answers until Monday when weekly quota is spent', () => {
    const line = monthLine(
      status({
        subscription: subscription({ cancel_at_period_end: true }),
        weekly: weekly({ remaining_percent: 0, used_percent: 100 }),
      }),
    );
    expect(line).toContain('ukekvoten er brukt opp (0 % igjen)');
    expect(line).toContain('«Lite» svarer til mandag 30. november.');
    expect(line).toContain('Avsluttes 25. desember.');
  });

  it('supports legacy one-off periods', () => {
    expect(monthLine(status({ current: period() }))).toBe(
      'KI Pluss: 75 % igjen, til 25. desember.',
    );
  });

  it('mentions active custom AI backend when no Myntos plan is running', () => {
    expect(
      monthLine(
        status({
          custom_backend: { enabled: true, provider: 'custom', levels: ['medium', 'thinking'] },
        }),
      ),
    ).toBe('Selskapet bruker egen KI-backend for Medium og Smart (uten KI-plan i Myntos).');
  });
});

describe('months paid ahead', () => {
  it('are not mentioned when there are none', () => {
    expect(nextLine(status())).toBeNull();
  });

  it('name the next one and when it starts', () => {
    const next = period({ plan_name: 'KI Start', starts_at: '2026-12-25T10:00:00Z' });
    expect(nextLine(status({ upcoming: [next] }))).toBe(
      'Neste måned er betalt: KI Start, fra 25. desember.',
    );
  });
});

describe('the line under the plans', () => {
  it('tells someone who may not manage plans who can', () => {
    expect(buyNote(status({ can_buy: false }), 'Bygg AS')).toBe(
      'Bare eieren av Bygg AS kan velge eller endre en KI-plan.',
    );
  });

  it('explains agreement confirmation and EHF/email invoicing when subscriptions are available', () => {
    const note = buyNote(
      status({ subscription_available: true, can_manage_subscription: true }),
      'Bygg AS',
    );
    expect(note).toContain('avtaleoversikt');
    expect(note).toContain('EHF');
  });

  it('notes no invoice or EHF when viewing the billing company itself', () => {
    const note = buyNote(
      status({
        subscription_available: true,
        can_manage_subscription: true,
        is_billing_company: true,
      }),
      'Lindeman Technologies AS',
    );
    expect(note).toContain('faktureringsselskapet');
    expect(note).toContain('sendes EHF');
  });

  it('points to company settings when KI is turned off', () => {
    expect(buyNote(status({ ki_enabled: false }), 'Bygg AS')).toContain(
      'Innstillinger for selskapet',
    );
  });
});

describe('øre arithmetic and plan change quotes (+pris)', () => {
  const [startPlan, plussPlan, proPlan, ekspertPlan] = KI_PLANS;

  it('parses and formats exact integer øre without floating point error', () => {
    expect(parseOre('49.00')).toBe(4900);
    expect(parseOre('61.25')).toBe(6125);
    expect(addVatOre(10000)).toBe(12500);
    expect(addVatOre(35000)).toBe(43750);
    expect(formatOreKr(10000)).toBe('100 kr');
    expect(formatOreKr(43750)).toBe('437,50 kr');
    expect(formatSignedOreKr(25000)).toBe('+250 kr');
    expect(formatSignedOreKr(-10000)).toBe('−100 kr');
  });

  it('quotes a fresh subscription with no delta badge and explicit payment button', () => {
    const quote = planChangeQuote(
      startPlan!,
      status({ subscription_available: true, can_manage_subscription: true }),
    );
    expect(quote.kind).toBe('new');
    expect(quote.cardDeltaBadge).toBeNull();
    expect(quote.buttonLabel).toBe('Velg KI Start');
    expect(quote.dueNowExclOre).toBe(4900);
    expect(quote.dueNowInclOre).toBe(6125);
    expect(quote.confirmButtonLabel).toBe('Bekreft bestilling (61,25 kr/md inkl. mva)');
  });

  it('shows +pris upgrade difference from KI Start to KI Pluss and KI Pro', () => {
    const activeStart = status({
      subscription_available: true,
      can_manage_subscription: true,
      subscription: subscription({
        plan: 'start',
        plan_name: 'KI Start',
        price_excl_vat: '49.00',
        vat_amount: '12.25',
        price_incl_vat: '61.25',
        billed_excl_vat: '49.00',
      }),
    });

    const toPluss = planChangeQuote(plussPlan!, activeStart);
    expect(toPluss.kind).toBe('upgrade');
    expect(toPluss.cardDeltaBadge).toBe('+100 kr / md');
    expect(toPluss.cardDeltaNote).toContain('+100 kr eks. mva (+125 kr med mva) nå');
    expect(toPluss.buttonLabel).toBe('Oppgrader til KI Pluss');
    expect(toPluss.dueNowExclOre).toBe(10000);
    expect(toPluss.dueNowInclOre).toBe(12500);
    expect(toPluss.confirmButtonLabel).toBe('Bekreft oppgradering (+125 kr inkl. mva nå)');

    const toPro = planChangeQuote(proPlan!, activeStart);
    expect(toPro.kind).toBe('upgrade');
    expect(toPro.cardDeltaBadge).toBe('+350 kr / md');
    expect(toPro.cardDeltaNote).toContain('+350 kr eks. mva (+437,50 kr med mva) nå');
    expect(toPro.buttonLabel).toBe('Oppgrader til KI Pro');
    expect(toPro.confirmButtonLabel).toBe('Bekreft oppgradering (+437,50 kr inkl. mva nå)');

    const toEkspert = planChangeQuote(ekspertPlan!, activeStart);
    expect(toEkspert.kind).toBe('upgrade');
    expect(toEkspert.cardDeltaBadge).toBe('+1 950 kr / md');
    expect(toEkspert.dueNowExclOre).toBe(195000);
    expect(toEkspert.dueNowInclOre).toBe(243750);
    expect(toEkspert.buttonLabel).toBe('Oppgrader til KI Ekspert');
  });

  it('shows −pris for downgrades and 0 kr now when already billed higher this period', () => {
    const onPro = status({
      subscription_available: true,
      can_manage_subscription: true,
      subscription: subscription({
        plan: 'pro',
        plan_name: 'KI Pro',
        price_excl_vat: '399.00',
        vat_amount: '99.75',
        price_incl_vat: '498.75',
        billed_excl_vat: '399.00',
      }),
    });

    const toPluss = planChangeQuote(plussPlan!, onPro);
    expect(toPluss.kind).toBe('downgrade');
    expect(toPluss.cardDeltaBadge).toBe('−250 kr / md');
    expect(toPluss.dueNowExclOre).toBe(0);
    expect(toPluss.buttonLabel).toBe('Bytt til KI Pluss');
    expect(toPluss.confirmButtonLabel).toBe('Bekreft bytte til KI Pluss (0 kr nå)');

    // Downgraded to Start after paying 399 kr for Pro -> re-upgrading to Pluss is 0 kr now.
    const downgradedAfterPro = status({
      subscription_available: true,
      can_manage_subscription: true,
      subscription: subscription({
        plan: 'start',
        plan_name: 'KI Start',
        price_excl_vat: '49.00',
        vat_amount: '12.25',
        price_incl_vat: '61.25',
        billed_excl_vat: '399.00',
      }),
    });
    const backToPluss = planChangeQuote(plussPlan!, downgradedAfterPro);
    expect(backToPluss.kind).toBe('upgrade');
    expect(backToPluss.cardDeltaBadge).toBe('+100 kr / md');
    expect(backToPluss.dueNowExclOre).toBe(0);
    expect(backToPluss.buttonLabel).toBe('Bytt til KI Pluss');
    expect(backToPluss.confirmButtonLabel).toBe('Bekreft bytte til KI Pluss (0 kr nå)');
  });

  it('shows +pris difference on cards but 0 kr / no invoice for the billing company itself', () => {
    const selfBillingOnStart = status({
      subscription_available: true,
      can_manage_subscription: true,
      is_billing_company: true,
      subscription: subscription({
        plan: 'start',
        plan_name: 'KI Start',
        price_excl_vat: '49.00',
        vat_amount: '12.25',
        price_incl_vat: '61.25',
        billed_excl_vat: '0.00',
      }),
    });
    const toPluss = planChangeQuote(plussPlan!, selfBillingOnStart);
    expect(toPluss.cardDeltaBadge).toBe('+100 kr / md');
    expect(toPluss.dueNowExclOre).toBe(0);
    expect(toPluss.buttonLabel).toBe('Oppgrader til KI Pluss');
    expect(toPluss.dueNowLine).toContain('ingen faktura');
    expect(toPluss.confirmButtonLabel).toBe('Oppgrader til KI Pluss');
  });
});

describe('action buttons and invoice delivery labels', () => {
  it('gates subscription management cleanly', () => {
    expect(
      mayManageSubscription(
        status({ subscription_available: true, can_manage_subscription: true }),
      ),
    ).toBe(true);
    expect(
      mayManageSubscription(
        status({ subscription_available: true, can_manage_subscription: false }),
      ),
    ).toBe(false);
    expect(mayBuy(status({ ki_enabled: false }))).toBe(false);
  });

  it('formats invoice delivery statuses in bokmål', () => {
    const base: KiBillingInvoice = {
      id: 1,
      plan: 'pluss',
      plan_name: 'KI Pluss',
      period_start: '2026-11-01',
      period_end: '2026-12-01',
      invoice_number: '2026-0001',
      amount_excl_vat: '149.00',
      vat_amount: '37.25',
      amount_incl_vat: '186.25',
      currency: 'NOK',
      issued_on: '2026-11-01',
      due_date: '2026-11-15',
      delivery_method: 'ehf',
      delivery_status: 'delivered',
      delivered_at: '2026-11-01T10:00:00Z',
      has_pdf: true,
    };
    expect(deliveryLabel(base)).toBe('Levert som EHF');
    expect(deliveryLabel({ ...base, delivery_method: 'email', delivery_status: 'sent' })).toBe(
      'Sendt på e-post',
    );
    expect(deliveryLabel({ ...base, delivery_method: 'portal', delivery_status: 'pending' })).toBe(
      'Klar for nedlasting',
    );
    expect(deliveryLabel({ ...base, delivery_status: 'failed' })).toContain('Sending feilet');
  });
});

describe('yearly billing quotes (1 month free)', () => {
  const [startPlan, plussPlan, proPlan] = KI_PLANS;

  it('quotes 11x monthly price for new yearly subscriptions', () => {
    const noSub = status({
      subscription_available: true,
      can_manage_subscription: true,
      subscription: null,
    });
    const yearlyStart = planChangeQuote(startPlan!, noSub, 'yearly', TODAY);
    expect(yearlyStart.kind).toBe('new');
    expect(yearlyStart.dueNowExclOre).toBe(53900);
    expect(yearlyStart.dueNowInclOre).toBe(67375);
    expect(yearlyStart.monthlyLine).toContain('539 kr / år');
    expect(yearlyStart.confirmButtonLabel).toContain('673,75 kr/år');
  });

  it('credits unused monthly days when switching active monthly to yearly', () => {
    const onMonthlyPluss = status({
      subscription_available: true,
      can_manage_subscription: true,
      subscription: subscription({
        plan: 'pluss',
        plan_name: 'KI Pluss',
        billing_interval: 'monthly',
        current_period_interval: 'monthly',
        price_excl_vat: '149.00',
        billed_excl_vat: '149.00',
        current_period_start: '2026-11-25T10:00:00Z',
        current_period_end: '2026-12-25T10:00:00Z',
      }),
    });
    // Day 0 of month -> full 149 kr credited -> 1639 - 149 = 1490 kr due now.
    const toYearly = planChangeQuote(plussPlan!, onMonthlyPluss, 'yearly', TODAY);
    expect(toYearly.kind).toBe('interval');
    expect(toYearly.dueNowExclOre).toBe(149000);
    expect(toYearly.cardDeltaBadge).toBe('1 mnd gratis');
  });

  it('prorates mid-year upgrades and keeps paid year intact when switching yearly to monthly', () => {
    const onYearlyStart = status({
      subscription_available: true,
      can_manage_subscription: true,
      subscription: subscription({
        plan: 'start',
        plan_name: 'KI Start',
        billing_interval: 'yearly',
        current_period_interval: 'yearly',
        price_excl_vat: '539.00',
        vat_amount: '134.75',
        price_incl_vat: '673.75',
        billed_excl_vat: '539.00',
        current_period_start: '2026-06-01T10:00:00Z',
        current_period_end: '2027-06-01T10:00:00Z',
      }),
    });
    const midpoint = new Date('2026-12-01T10:00:00Z');
    const upgradeToPro = planChangeQuote(proPlan!, onYearlyStart, 'yearly', midpoint);
    expect(upgradeToPro.kind).toBe('upgrade');
    // (4389 - 539) * 182 / 365 = 1919.73 kr
    expect(upgradeToPro.dueNowExclOre).toBe(191973);

    const switchToMonthly = planChangeQuote(startPlan!, onYearlyStart, 'monthly', midpoint);
    expect(switchToMonthly.kind).toBe('interval');
    expect(switchToMonthly.dueNowExclOre).toBe(0);
    expect(switchToMonthly.monthlyLine).toContain('49 kr / md');
  });

  describe('English mode formatting (no mixed NOK/kr or Norwegian plan names)', () => {
    afterEach(() => {
      vi.unstubAllGlobals();
    });

    function enableEnglish(): void {
      vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    }

    it('formats new yearly quotes with NOK and English plan names', () => {
      enableEnglish();
      const noSub = status({
        subscription_available: true,
        can_manage_subscription: true,
        subscription: null,
      });
      const yearlyStart = planChangeQuote(startPlan!, noSub, 'yearly', TODAY);
      expect(yearlyStart.dialogTitle).toBe('Confirm AI Start (yearly)');
      expect(yearlyStart.monthlyLine).toBe(
        'NOK 539 / yr excl. VAT (NOK 673.75 incl. VAT, 1 month free)',
      );
      expect(yearlyStart.confirmButtonLabel).toBe(
        'Confirm yearly order (NOK 673.75/yr incl. VAT)',
      );
      expect(yearlyStart.monthlyLine).not.toContain(' kr');
      expect(yearlyStart.confirmButtonLabel).not.toContain(' kr');

      const ekspertPlan = KI_PLANS[3]!;
      const yearlyEkspert = planChangeQuote(ekspertPlan, noSub, 'yearly', TODAY);
      expect(yearlyEkspert.dialogTitle).toBe('Confirm AI Expert (yearly)');
      expect(yearlyEkspert.monthlyLine).toBe(
        'NOK 21,989 / yr excl. VAT (NOK 27,486.25 incl. VAT, 1 month free)',
      );
      expect(yearlyEkspert.confirmButtonLabel).toBe(
        'Confirm yearly order (NOK 27,486.25/yr incl. VAT)',
      );
    });

    it('formats monthly-to-yearly switch quotes with NOK credits and English plan names', () => {
      enableEnglish();
      const onMonthlyPluss = status({
        subscription_available: true,
        can_manage_subscription: true,
        subscription: subscription({
          plan: 'pluss',
          plan_name: 'KI Pluss',
          billing_interval: 'monthly',
          current_period_interval: 'monthly',
          price_excl_vat: '149.00',
          billed_excl_vat: '149.00',
          current_period_start: '2026-11-25T10:00:00Z',
          current_period_end: '2026-12-25T10:00:00Z',
        }),
      });
      const toYearlySame = planChangeQuote(plussPlan!, onMonthlyPluss, 'yearly', TODAY);
      expect(toYearlySame.buttonLabel).toBe('Switch to AI Plus (yearly)');
      expect(toYearlySame.dialogTitle).toBe('Switch to yearly billing (AI Plus)');
      expect(toYearlySame.cardDeltaNote).toBe(
        'NOK 1,490 excl. VAT now (minus NOK 149 unused month credit)',
      );
      expect(toYearlySame.dueNowLine).toBe(
        'NOK 1,490 excl. VAT (NOK 1,862.50 incl. VAT) after NOK 149 unused-month credit',
      );
      expect(toYearlySame.monthlyLine).toBe(
        'NOK 1,639 / yr excl. VAT (NOK 2,048.75 incl. VAT, 1 month free)',
      );
      expect(toYearlySame.confirmButtonLabel).toBe(
        'Confirm yearly plan (NOK 1,862.50 incl. VAT now)',
      );

      // Zero unused credit (end of period) + tier upgrade to AI Pro.
      const endOfMonth = new Date('2026-12-25T10:00:00Z');
      const toYearlyPro = planChangeQuote(proPlan!, onMonthlyPluss, 'yearly', endOfMonth);
      expect(toYearlyPro.buttonLabel).toBe('Upgrade to AI Pro (yearly)');
      expect(toYearlyPro.dialogTitle).toBe('Upgrade to AI Pro (yearly)');
      expect(toYearlyPro.cardDeltaNote).toBe(
        'NOK 4,389 excl. VAT (NOK 5,486.25 incl. VAT) for 12 mo',
      );
      expect(toYearlyPro.confirmButtonLabel).toBe(
        'Confirm yearly plan (NOK 5,486.25 incl. VAT now)',
      );
    });

    it('formats yearly-to-monthly renewal toggle and mid-year upgrade with NOK in English', () => {
      enableEnglish();
      const onYearlyStart = status({
        subscription_available: true,
        can_manage_subscription: true,
        subscription: subscription({
          plan: 'start',
          plan_name: 'KI Start',
          billing_interval: 'yearly',
          current_period_interval: 'yearly',
          price_excl_vat: '539.00',
          vat_amount: '134.75',
          price_incl_vat: '673.75',
          billed_excl_vat: '539.00',
          current_period_start: '2026-06-01T10:00:00Z',
          current_period_end: '2027-06-01T10:00:00Z',
        }),
      });
      const midpoint = new Date('2026-12-01T10:00:00Z');

      const switchToMonthly = planChangeQuote(startPlan!, onYearlyStart, 'monthly', midpoint);
      expect(switchToMonthly.dialogTitle).toBe('Switch to monthly (AI Start)');

      const upgradeToPro = planChangeQuote(proPlan!, onYearlyStart, 'yearly', midpoint);
      expect(upgradeToPro.dueNowLine).toBe(
        '+NOK 1,919.73 excl. VAT (+NOK 2,399.66 incl. VAT) pro-rata for the rest of the year',
      );
      expect(upgradeToPro.dueNowLine).not.toContain(' kr');
    });
  });
});
