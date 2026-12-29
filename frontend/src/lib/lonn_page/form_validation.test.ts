import { describe, expect, it } from 'vitest';

import { incomeDescriptionLabel } from '../amelding';
import { formatPeriodLabelEn } from '../lonn';
import {
  formatSkattekortFetchStatus,
  isIsoDateString,
  parseMonthInput,
  parseYearInput,
  validateEmployeeCoreFields,
  validateManualSkattekortDraft,
  validateNavRefundDraft,
} from './form_validation';

describe('lonn_page form validation helpers', () => {
  it('validates ISO dates, years, and months strictly', () => {
    expect(isIsoDateString('2026-04-15')).toBe(true);
    expect(isIsoDateString('2026-02-29')).toBe(false);
    expect(isIsoDateString('15.04.2026')).toBe(false);
    expect(isIsoDateString('')).toBe(false);

    expect(parseYearInput('2026')).toBe(2026);
    expect(parseYearInput('')).toBeNull();
    expect(parseYearInput('2019')).toBeNull();
    expect(parseYearInput('2026.5')).toBeNull();

    expect(parseMonthInput('12')).toBe(12);
    expect(parseMonthInput('0')).toBeNull();
    expect(parseMonthInput('13')).toBeNull();
  });

  it('validates employee core fields before submit', () => {
    expect(validateEmployeeCoreFields({ fullName: '  ', fnr: '12345678901', isCreate: true }).ok).toBe(
      false,
    );
    expect(validateEmployeeCoreFields({ fullName: 'Ola', fnr: '12345', isCreate: true }).ok).toBe(
      false,
    );
    const created = validateEmployeeCoreFields({
      fullName: ' Ola Nordmann ',
      fnr: '150585 12345',
      isCreate: true,
    });
    expect(created).toEqual({ ok: true, fullName: 'Ola Nordmann', fnr: '15058512345' });
  });

  it('normalises Norwegian decimals and drops irrelevant fields on manual skattekort', () => {
    const res = validateManualSkattekortDraft({
      skattekortType: 'frikort',
      year: '2026',
      tabellnummer: '8000',
      prosent: '34,5',
      frikortBelop: '100 000,00',
      frikortBrukt: '12 500,50',
    });
    expect(res).toEqual({
      ok: true,
      payload: {
        skattekort_type: 'frikort',
        year: 2026,
        tabellnummer: null,
        prosent: null,
        frikort_belop: '100000.00',
        frikort_brukt: '12500.50',
      },
    });

    const badPct = validateManualSkattekortDraft({
      skattekortType: 'prosentkort',
      year: '2026',
      tabellnummer: '',
      prosent: '120',
      frikortBelop: '',
      frikortBrukt: '',
    });
    expect(badPct.ok).toBe(false);

    expect(
      validateManualSkattekortDraft({
        skattekortType: 'prosentkort',
        year: '2026',
        tabellnummer: '',
        prosent: '-0',
        frikortBelop: '',
        frikortBrukt: '',
      }).ok,
    ).toBe(false);

    expect(
      validateManualSkattekortDraft({
        skattekortType: 'frikort',
        year: '2026',
        tabellnummer: '',
        prosent: '',
        frikortBelop: '100000',
        frikortBrukt: '-0,00',
      }).ok,
    ).toBe(false);

    expect(
      validateManualSkattekortDraft({
        skattekortType: 'unknown_type',
        year: '2026',
        tabellnummer: '',
        prosent: '',
        frikortBelop: '',
        frikortBrukt: '',
      }).ok,
    ).toBe(false);
  });

  it('validates NAV refund dates and Norwegian amounts', () => {
    const ok = validateNavRefundDraft({
      employeeId: '7',
      kind: 'sykepenger',
      periodFrom: '2026-03-01',
      periodTo: '2026-03-31',
      bookedDate: '',
      refundAmount: '25 000,50',
      feriepengerRefundAmount: '3 000,00',
      reference: 'NAV-1',
      note: '',
    });
    expect(ok).toEqual({
      ok: true,
      payload: {
        employee_id: 7,
        kind: 'sykepenger',
        period_from: '2026-03-01',
        period_to: '2026-03-31',
        booked_date: null,
        refund_amount: '25000.50',
        feriepenger_refund_amount: '3000.00',
        reference: 'NAV-1',
        note: null,
      },
    });

    const inverted = validateNavRefundDraft({
      employeeId: '7',
      kind: 'sykepenger',
      periodFrom: '2026-04-01',
      periodTo: '2026-03-31',
      bookedDate: '',
      refundAmount: '1000',
      feriepengerRefundAmount: '0',
      reference: '',
      note: '',
    });
    expect(inverted.ok).toBe(false);

    expect(
      validateNavRefundDraft({
        employeeId: '7',
        kind: 'sykepenger',
        periodFrom: '2026-03-01',
        periodTo: '2026-03-31',
        bookedDate: '',
        refundAmount: '1000',
        feriepengerRefundAmount: '-0',
        reference: '',
        note: '',
      }).ok,
    ).toBe(false);
  });

  it('differentiates zero, partial, missing-card, and singular Skattekort fetch results', () => {
    expect(formatSkattekortFetchStatus({ year: 2026, updated_count: 0, employees: [] }).tone).toBe(
      'err',
    );
    const oneOk = formatSkattekortFetchStatus({
      year: 2026,
      updated_count: 1,
      employees: [{ skattekort_type: 'tabellkort' }],
    });
    expect(oneOk.tone).toBe('ok');
    expect(oneOk.text).toContain('1 ansatt');

    const withMissing = formatSkattekortFetchStatus({
      year: 2026,
      updated_count: 2,
      employees: [{ skattekort_type: 'tabellkort' }, { skattekort_type: 'mangler' }],
    });
    expect(withMissing.tone).toBe('err');
    expect(withMissing.text).toContain('50 %');
  });

  it('maps newly supported A-melding benefit/honorarium codes and English period labels', () => {
    expect(incomeDescriptionLabel('elektroniskKommunikasjon')).toBe(
      'Elektronisk kommunikasjon (EKOM)',
    );
    expect(incomeDescriptionLabel('bil')).toBe('Firmabil');
    expect(incomeDescriptionLabel('styrehonorarOgGodtgjoerelseIVerv')).toBe(
      'Styrehonorar / godtgjørelse i verv',
    );
    expect(formatPeriodLabelEn(2026, 5)).toBe('May 2026');
  });
});
