import { describe, expect, it } from 'vitest';

import type { RegisterCheckItem } from './api';
import {
  buildForskuddsskattPreviewLines,
  defaultAsOfForYear,
  describeReconciliationSummary,
  formatOptionalKroner,
  parseOptionalAmount,
  reconciliationStatusBadge,
  registerStatusBadge,
  settlementDirectionLabel,
  warningSeverityTone,
} from './avstemming';

function makeRegisterResult(overrides: Partial<RegisterCheckItem> = {}): RegisterCheckItem {
  return {
    party_pk: 1,
    party_name: 'Nordisk Test AS',
    party_type: 'leverandor',
    orgnr: '923609016',
    checked: true,
    register_status: 'ok',
    registered_name: 'NORDISK TEST AS',
    organisation_form: 'AS',
    registered_in_vat_register: true,
    bankrupt: false,
    under_liquidation: false,
    under_forced_liquidation: false,
    deleted_on: null,
    unavailable_message: null,
    warnings: [],
    ...overrides,
  };
}

describe('reconciliationStatusBadge', () => {
  it('maps each status to its Bokmål label and tone', () => {
    expect(reconciliationStatusBadge('avstemt')).toEqual({ label: 'Avstemt', tone: 'ok' });
    expect(reconciliationStatusBadge('avvik')).toEqual({ label: 'Avvik', tone: 'error' });
    expect(reconciliationStatusBadge('mangler_grunnlag')).toEqual({
      label: 'Mangler grunnlag',
      tone: 'warn',
    });
    expect(reconciliationStatusBadge('ikke_relevant')).toEqual({
      label: 'Ikke relevant',
      tone: 'muted',
    });
  });
});

describe('registerStatusBadge', () => {
  it('prioritises bankruptcy and deletion warnings over clean status', () => {
    const konkurs = makeRegisterResult({
      register_status: 'advarsel',
      bankrupt: true,
      warnings: [
        {
          code: 'konkurs',
          severity: 'kritisk',
          title: 'Konkurs',
          message: 'Selskapet er under konkursbehandling i Brønnøysundregistrene.',
        },
      ],
    });
    expect(registerStatusBadge(konkurs)).toEqual({ label: 'Konkurs', tone: 'error' });

    const slettet = makeRegisterResult({
      register_status: 'slettet',
      deleted_on: '2025-05-01',
      warnings: [
        {
          code: 'slettet',
          severity: 'kritisk',
          title: 'Slettet',
          message: 'Slettet i Enhetsregisteret.',
        },
      ],
    });
    expect(registerStatusBadge(slettet)).toEqual({ label: 'Slettet', tone: 'error' });
  });

  it('surfaces non-VAT-registered supplier warning and unavailable fallback', () => {
    const nonVat = makeRegisterResult({
      register_status: 'advarsel',
      registered_in_vat_register: false,
      warnings: [
        {
          code: 'ikke_mva_registrert',
          severity: 'hoy',
          title: 'Ikke mva-registrert',
          message: 'Ikke registrert i Merverdiavgiftsregisteret.',
        },
      ],
    });
    expect(registerStatusBadge(nonVat)).toEqual({ label: 'Ikke mva-reg.', tone: 'warn' });

    const unavailable = makeRegisterResult({
      checked: false,
      register_status: 'utilgjengelig',
      unavailable_message: 'Midlertidig utilgjengelig',
    });
    expect(registerStatusBadge(unavailable)).toEqual({
      label: 'Brreg utilgjengelig',
      tone: 'muted',
    });
  });

  it('returns green OK badge when register check passes cleanly', () => {
    expect(registerStatusBadge(makeRegisterResult())).toEqual({
      label: 'OK i Brreg',
      tone: 'ok',
    });
    expect(warningSeverityTone('kritisk')).toBe('error');
    expect(warningSeverityTone('hoy')).toBe('warn');
    expect(warningSeverityTone('info')).toBe('muted');
  });
});

describe('reconciliation summary and date helpers', () => {
  it('describes discrepancies, missing evidence, and fully balanced runs', () => {
    expect(
      describeReconciliationSummary({
        avstemt_antall: 4,
        avvik_antall: 1,
        mangler_grunnlag_antall: 0,
        ikke_relevant_antall: 1,
      }),
    ).toContain('1 område har avvik');

    expect(
      describeReconciliationSummary({
        avstemt_antall: 4,
        avvik_antall: 0,
        mangler_grunnlag_antall: 2,
        ikke_relevant_antall: 0,
      }),
    ).toContain('2 områder mangler eksternt grunnlag');

    expect(
      describeReconciliationSummary({
        avstemt_antall: 5,
        avvik_antall: 0,
        mangler_grunnlag_antall: 0,
        ikke_relevant_antall: 1,
      }),
    ).toContain('Alle relevante områder er avstemt');
  });

  it('picks today for current year and 31 Dec for past years', () => {
    expect(defaultAsOfForYear(2026, '2026-06-15')).toBe('2026-06-15');
    expect(defaultAsOfForYear(2025, '2026-06-15')).toBe('2025-12-31');
  });

  it('parses optional Norwegian amounts and formats settlement labels', () => {
    expect(parseOptionalAmount('')).toBeNull();
    expect(parseOptionalAmount('12 345,67')).toBe('12345.67');
    expect(parseOptionalAmount('-250,50')).toBe('-250.50');
    expect(parseOptionalAmount('abc')).toBeUndefined();
    expect(formatOptionalKroner(null)).toBe('-');
    expect(settlementDirectionLabel('restskatt')).toBe('Restskatt å betale');
    expect(settlementDirectionLabel('tilgode')).toBe('Skatt til gode');
    expect(settlementDirectionLabel('oppgjort')).toBe('Går i null (oppgjort)');
  });
});

describe('buildForskuddsskattPreviewLines', () => {
  it('uses Dr 2540 / Cr 1920 for AS', () => {
    const preview = buildForskuddsskattPreviewLines({
      organisationForm: 'AS',
      incomeYear: 2026,
      term: 1,
      amount: '25000.00',
    });
    expect(preview.isEnk).toBe(false);
    expect(preview.lines.map((line) => line.account_number)).toEqual(['2540', '1920']);
    expect(preview.lines[0]?.debit).toBe('25000.00');
    expect(preview.lines[1]?.credit).toBe('25000.00');
  });

  it('uses Dr 2060 / Cr 1920 for ENK with private-cost explanation', () => {
    const preview = buildForskuddsskattPreviewLines({
      organisationForm: 'ENK',
      incomeYear: 2026,
      term: 2,
      amount: '15000.00',
    });
    expect(preview.isEnk).toBe(true);
    expect(preview.explanation).toContain('privat kostnad');
    expect(preview.lines.map((line) => line.account_number)).toEqual(['2060', '1920']);
  });
});
