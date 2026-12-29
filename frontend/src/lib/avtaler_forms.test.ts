import { describe, expect, it } from 'vitest';

import {
  parseChecklistDraft,
  parseContractDraft,
  parseKpiAdjustmentDraft,
  parseLeaseDraft,
  parseRentInvoicePeriod,
} from './avtaler_forms';

describe('avtaler_forms validators', () => {
  it('validates contract drafts including notice days, date order, and non-negative amounts', () => {
    const valid = parseContractDraft({
      title: 'Kontorleie Storgata 1',
      counterpartyName: 'Gårdeier AS',
      contractKind: 'husleie',
      startDate: '2026-01-01',
      endDate: '2028-12-31',
      noticeDaysRaw: '90',
      autoRenews: true,
      annualValueRaw: '240 000,00 kr',
      notes: '  Indeksreguleres årlig  ',
    });
    expect(valid).toEqual({
      ok: true,
      value: {
        title: 'Kontorleie Storgata 1',
        counterparty_name: 'Gårdeier AS',
        contract_kind: 'husleie',
        start_date: '2026-01-01',
        end_date: '2028-12-31',
        notice_days: 90,
        auto_renews: true,
        annual_value_nok: '240000.00',
        notes: 'Indeksreguleres årlig',
      },
    });

    // Rejects inverted date range, negative/non-integer/huge notice days, and negative annual value.
    expect(
      parseContractDraft({
        title: 'Avtale',
        counterpartyName: 'Motpart AS',
        contractKind: 'annet',
        startDate: '2026-06-01',
        endDate: '2026-05-01',
        noticeDaysRaw: '30',
        autoRenews: false,
        annualValueRaw: '',
        notes: '',
      }).ok,
    ).toBe(false);

    for (const badNotice of ['-5', '30.5', 'abc', '9999']) {
      expect(
        parseContractDraft({
          title: 'Avtale',
          counterpartyName: 'Motpart AS',
          contractKind: 'annet',
          startDate: '2026-01-01',
          endDate: '',
          noticeDaysRaw: badNotice,
          autoRenews: false,
          annualValueRaw: '',
          notes: '',
        }).ok,
      ).toBe(false);
    }

    expect(
      parseContractDraft({
        title: 'Avtale',
        counterpartyName: 'Motpart AS',
        contractKind: 'annet',
        startDate: '2026-01-01',
        endDate: '',
        noticeDaysRaw: '',
        autoRenews: false,
        annualValueRaw: '-500',
        notes: '',
      }).ok,
    ).toBe(false);

    // Normalizes -0,00 to 0.00.
    const negZero = parseContractDraft({
      title: 'Avtale',
      counterpartyName: 'Motpart AS',
      contractKind: 'annet',
      startDate: '2026-01-01',
      endDate: '',
      noticeDaysRaw: '',
      autoRenews: false,
      annualValueRaw: '-0,00',
      notes: '',
    });
    expect(negZero.ok && negZero.value.annual_value_nok).toBe('0.00');
  });

  it('defaults blank CPI base index to 100.00 (never 0.00) and validates tenant and non-negative rent', () => {
    const base = {
      propertyName: 'Storgata 1',
      unitLabel: '3. etasje',
      tenantPartyId: 14,
      startDate: '2026-01-01',
      monthlyRentRaw: '18 500,00',
      monthlySharedCostRaw: '',
      vatApplicable: true,
      depositAmountRaw: '',
      depositAccount: '1234.56.78901',
      cpiBaseIndexRaw: '',
    };
    const ok = parseLeaseDraft(base);
    expect(ok).toEqual({
      ok: true,
      value: {
        property_name: 'Storgata 1',
        unit_label: '3. etasje',
        tenant_party_id: 14,
        start_date: '2026-01-01',
        monthly_rent_nok: '18500.00',
        monthly_shared_cost_nok: '0.00',
        vat_applicable: true,
        deposit_amount_nok: '0.00',
        deposit_account: '1234.56.78901',
        cpi_base_index: '100.00',
      },
    });

    expect(parseLeaseDraft({ ...base, tenantPartyId: 0 }).ok).toBe(false);
    expect(parseLeaseDraft({ ...base, tenantPartyId: Number.NaN }).ok).toBe(false);
    expect(parseLeaseDraft({ ...base, cpiBaseIndexRaw: '0' }).ok).toBe(false);
    expect(parseLeaseDraft({ ...base, cpiBaseIndexRaw: '-120' }).ok).toBe(false);
    expect(parseLeaseDraft({ ...base, monthlyRentRaw: '-100' }).ok).toBe(false);
    expect(parseLeaseDraft({ ...base, monthlySharedCostRaw: '-50' }).ok).toBe(false);
    expect(parseLeaseDraft({ ...base, depositAmountRaw: '-1' }).ok).toBe(false);
  });

  it('validates CPI adjustment draft bounds', () => {
    expect(
      parseKpiAdjustmentDraft({ newCpiIndexRaw: '134,80', sharePercentRaw: '', bruk: false }),
    ).toEqual({
      ok: true,
      value: { new_cpi_index: '134.80', share_percent: '100.00', bruk: false },
    });
    expect(
      parseKpiAdjustmentDraft({ newCpiIndexRaw: '0', sharePercentRaw: '100', bruk: false }).ok,
    ).toBe(false);
    expect(
      parseKpiAdjustmentDraft({ newCpiIndexRaw: '134,8', sharePercentRaw: '0', bruk: false }).ok,
    ).toBe(false);
    expect(
      parseKpiAdjustmentDraft({ newCpiIndexRaw: '134,8', sharePercentRaw: '100,01', bruk: false })
        .ok,
    ).toBe(false);
  });

  it('validates rent invoice billing periods and checklist drafts', () => {
    expect(parseRentInvoicePeriod({ yearRaw: '2026', monthRaw: '4' })).toEqual({
      ok: true,
      value: { year: 2026, month: 4 },
    });
    expect(parseRentInvoicePeriod({ yearRaw: '1999', monthRaw: '4' }).ok).toBe(false);
    expect(parseRentInvoicePeriod({ yearRaw: '2026', monthRaw: '13' }).ok).toBe(false);
    expect(parseRentInvoicePeriod({ yearRaw: '2026.5', monthRaw: '4' }).ok).toBe(false);

    expect(
      parseChecklistDraft({
        title: '  Brannvernrunde Q2 ',
        checklistKind: 'hms',
        promptsRaw: '  Slukker ok?\n\n Rømningsvei fri? ',
      }),
    ).toEqual({
      ok: true,
      value: {
        title: 'Brannvernrunde Q2',
        checklist_kind: 'hms',
        prompts: ['Slukker ok?', 'Rømningsvei fri?'],
      },
    });
    expect(parseChecklistDraft({ title: '  ', checklistKind: 'hms', promptsRaw: 'A' }).ok).toBe(
      false,
    );
    const tooMany = Array.from({ length: 101 }, (_, i) => `Punkt ${i + 1}`).join('\n');
    expect(parseChecklistDraft({ title: 'HMS', checklistKind: 'hms', promptsRaw: tooMany }).ok).toBe(
      false,
    );
  });
});
