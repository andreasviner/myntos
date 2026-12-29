import { describe, expect, it } from 'vitest';

import {
  parseProjectFormData,
  parseRebillExpenseFormData,
  parseTimeEntryFormData,
} from './forms';

function formDataOf(entries: Record<string, string>): FormData {
  const fd = new FormData();
  for (const [k, v] of Object.entries(entries)) {
    fd.set(k, v);
  }
  return fd;
}

describe('timer_page/forms parsers', () => {
  it('parses valid time entry in HH:MM or decimal format and rejects invalid inputs', () => {
    const okHhmm = parseTimeEntryFormData(
      formDataOf({
        project_id: '4',
        worked_on: '2026-05-12',
        hours: '1:20',
        hourly_rate: '1 250,50',
        activity: 'Rådgivning',
        description: 'Kundemøte',
      }),
      true,
    );
    expect(okHhmm).toEqual({
      ok: true,
      payload: {
        project_id: 4,
        worked_on: '2026-05-12',
        duration_minutes: 80,
        hourly_rate: '1250.50',
        billable: true,
        activity: 'Rådgivning',
        description: 'Kundemøte',
      },
    });

    expect(
      parseTimeEntryFormData(
        formDataOf({ project_id: '', worked_on: '2026-05-12', hours: '2', activity: 'Test' }),
        true,
      ).ok,
    ).toBe(false);
    expect(
      parseTimeEntryFormData(
        formDataOf({
          project_id: '4',
          worked_on: '2026-05-12',
          hours: '2',
          hourly_rate: '-100',
          activity: 'Test',
        }),
        true,
      ).ok,
    ).toBe(false);
    expect(
      parseTimeEntryFormData(
        formDataOf({ project_id: '4', worked_on: '', hours: '2', activity: 'Test' }),
        true,
      ).ok,
    ).toBe(false);
  });

  it('validates project budgets, progress bounds, and fixed price amounts', () => {
    const created = parseProjectFormData(
      formDataOf({
        code: 'P-10',
        name: 'Migrering',
        default_hourly_rate: '1 400,00',
        default_tax_code: '3',
        budget_hours: '40,5',
        budget_amount_nok: '60 000',
        billing_type: 'fastpris',
        fixed_price_amount: '75 000,00',
        progress_percent: '25',
      }),
      { active: true, isEdit: false, defaultTaxCode: '3' },
    );
    expect(created).toEqual({
      ok: true,
      payload: {
        code: 'P-10',
        name: 'Migrering',
        party_id: null,
        dimension_value_id: null,
        default_hourly_rate: '1400.00',
        default_tax_code: '3',
        budget_hours: '40.5',
        billing_type: 'fastpris',
        fixed_price_amount: '75000.00',
        budget_amount_nok: '60000',
        parent_project_id: null,
        progress_percent: '25',
      },
    });

    expect(
      parseProjectFormData(
        formDataOf({ name: 'X', default_hourly_rate: '100', progress_percent: '105' }),
        { active: true, isEdit: false, defaultTaxCode: '3' },
      ).ok,
    ).toBe(false);
    expect(
      parseProjectFormData(
        formDataOf({ name: 'X', default_hourly_rate: '100', budget_hours: '0' }),
        { active: true, isEdit: false, defaultTaxCode: '3' },
      ).ok,
    ).toBe(false);
    expect(
      parseProjectFormData(
        formDataOf({ name: 'X', default_hourly_rate: '100', progress_percent: '50 kr' }),
        { active: true, isEdit: false, defaultTaxCode: '3' },
      ).ok,
    ).toBe(false);
  });

  it('validates rebill expense cost, markup, and optional positive integer transaction_pk', () => {
    const ok = parseRebillExpenseFormData(
      formDataOf({
        project_id: '2',
        description: 'Flybillett',
        cost_amount: '1 500,50',
        markup_percent: '10,5',
        tax_code: '3',
        transaction_pk: '99',
      }),
      '3',
    );
    expect(ok).toEqual({
      ok: true,
      payload: {
        project_id: 2,
        transaction_pk: 99,
        description: 'Flybillett',
        cost_amount: '1500.50',
        markup_percent: '10.5',
        tax_code: '3',
      },
    });

    expect(
      parseRebillExpenseFormData(
        formDataOf({
          project_id: '2',
          description: 'Flybillett',
          cost_amount: '1500',
          markup_percent: '0',
          transaction_pk: '12.5',
        }),
        '3',
      ).ok,
    ).toBe(false);
    expect(
      parseRebillExpenseFormData(
        formDataOf({
          project_id: '2',
          description: 'Flybillett',
          cost_amount: '0',
          markup_percent: '0',
        }),
        '3',
      ).ok,
    ).toBe(false);
    expect(
      parseRebillExpenseFormData(
        formDataOf({
          project_id: '2',
          description: 'Flybillett',
          cost_amount: '1500',
          markup_percent: '1.500',
        }),
        '3',
      ).ok,
    ).toBe(false);
    expect(
      parseRebillExpenseFormData(
        formDataOf({
          project_id: '2',
          description: 'Flybillett',
          cost_amount: '1500',
          markup_percent: '10 kr',
        }),
        '3',
      ).ok,
    ).toBe(false);
  });
});
