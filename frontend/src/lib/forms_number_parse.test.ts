import { describe, expect, it } from 'vitest';

import { computeExactLineAmount, formatParValue } from './aksjonaer';
import { readShareClassFormPayload } from './aksjonaer_page/class_form';
import { parseContractDraft, parseLeaseDraft } from './avtaler_forms';
import {
  parseAssociationMemberDraft,
  parseCrmDealForm,
  parseDonorGiftDraft,
} from './forening_crm_forms';
import { parseKonsernbidragDraft, parseKonsernEliminationDraft } from './konsern_forms';
import { parseStockMovementForm, parseStocktakeItems } from './lager_forms';

describe('unified form number parsing across lager, avtaler, konsern, forening, crm, aksjonaer', () => {
  it('parses Norwegian thousands dots ("1.500", "45.000") and "12 500 kr" without shrinking or zeroing', () => {
    const stocktake = parseStocktakeItems([
      { productId: 1, qtyRaw: '1.500', costRaw: '12 500 kr' },
    ]);
    expect(stocktake).toEqual({
      ok: true,
      value: [{ product_id: 1, counted_qty: '1500', unit_cost_override: '12500' }],
    });

    const lease = parseLeaseDraft({
      propertyName: 'Storgata 1',
      unitLabel: '2A',
      tenantPartyId: 5,
      startDate: '2026-01-01',
      monthlyRentRaw: '12 500 kr',
      monthlySharedCostRaw: '1.500',
      vatApplicable: false,
      depositAmountRaw: '45.000',
      depositAccount: '',
      cpiBaseIndexRaw: '130,20',
    });
    expect(lease.ok).toBe(true);
    if (lease.ok) {
      expect(lease.value.monthly_rent_nok).toBe('12500');
      expect(lease.value.monthly_shared_cost_nok).toBe('1500');
      expect(lease.value.deposit_amount_nok).toBe('45000');
      expect(lease.value.cpi_base_index).toBe('130.20');
    }

    const kb = parseKonsernbidragDraft({
      direction: 'gitt',
      counterpartyName: 'Datter AS',
      amountRaw: '100.000 kr',
      withTaxEffect: true,
      ownershipOver90: true,
      giverIncomeRaw: '',
    });
    expect(kb.ok).toBe(true);
    if (kb.ok) {
      expect(kb.value.amount_nok).toBe('100000');
      expect(kb.value.giver_taxable_income_before).toBeNull();
    }

    const member = parseAssociationMemberDraft({
      fullName: 'Kari Nordmann',
      memberNumber: '',
      email: '',
      tierName: 'Ordinær',
      annualDuesRaw: '1 200 kr',
      joinedOn: '2026-01-01',
    });
    expect(member.ok).toBe(true);
    if (member.ok) expect(member.value.annual_dues_nok).toBe('1200');

    const fd = new FormData();
    fd.set('title', 'Storkunde');
    fd.set('stage', 'ny');
    fd.set('value_nok', '12 500 kr');
    const deal = parseCrmDealForm(fd);
    expect(deal.ok).toBe(true);
    if (deal.ok) expect(deal.value.value_nok).toBe('12500');
  });

  it('rejects unreadable amounts cleanly instead of silently saving 0.00', () => {
    const badLease = parseLeaseDraft({
      propertyName: 'Storgata 1',
      unitLabel: '2A',
      tenantPartyId: 5,
      startDate: '2026-01-01',
      monthlyRentRaw: 'tolv tusen',
      monthlySharedCostRaw: '',
      vatApplicable: false,
      depositAmountRaw: '',
      depositAccount: '',
      cpiBaseIndexRaw: '130',
    });
    expect(badLease.ok).toBe(false);

    const badContract = parseContractDraft({
      title: 'Avtale',
      counterpartyName: 'Leverandør AS',
      contractKind: 'leverandor',
      startDate: '2026-01-01',
      endDate: '',
      noticeDaysRaw: '90',
      autoRenews: true,
      annualValueRaw: '12 500 eur',
      notes: '',
    });
    expect(badContract.ok).toBe(false);

    const badElim = parseKonsernEliminationDraft({
      financialYear: 2026,
      accountNumber: '3000',
      description: 'Internt',
      debitRaw: 'ugyldig',
      creditRaw: '0',
    });
    expect(badElim.ok).toBe(false);

    const badGift = parseDonorGiftDraft({
      donorName: 'Ola',
      donorIdMasked: '',
      giftDate: '2026-05-01',
      amountRaw: 'fem hundre',
      taxDeductible: true,
      notes: '',
    });
    expect(badGift.ok).toBe(false);

    const fdMove = new FormData();
    fdMove.set('movement_kind', 'mottak');
    fdMove.set('warehouse_id', '1');
    fdMove.set('product_id', '2');
    fdMove.set('quantity', '10');
    fdMove.set('unit_cost', 'ikke et tall');
    expect(parseStockMovementForm(fdMove, '2026-05-01').ok).toBe(false);

    const fdDeal = new FormData();
    fdDeal.set('title', 'Avtale');
    fdDeal.set('stage', 'ny');
    fdDeal.set('value_nok', 'abc kr');
    expect(parseCrmDealForm(fdDeal).ok).toBe(false);
  });

  it('preserves share par value decimals like "2.375" in both NB and EN modes', () => {
    const fakeForm = {
      querySelector: (selector: string): { value: string } | null => {
        const values: Record<string, string> = {
          'input[name="name"]': 'A-aksjer',
          'input[name="opening_shares"]': '1000',
          'input[name="opening_par_value"]': '2.375',
          'input[name="opening_share_capital"]': '30.000',
        };
        const value = values[selector];
        return value !== undefined ? { value } : null;
      },
    } as unknown as HTMLFormElement;
    const prevFormData = globalThis.FormData;
    const fields = new Map<string, string>([
      ['name', 'A-aksjer'],
      ['opening_shares', '1000'],
      ['opening_par_value', '2.375'],
      ['opening_share_capital', '30.000'],
    ]);
    class MockFormData {
      get(key: string): string | null {
        return fields.get(key) ?? null;
      }
    }
    const prevDoc = (globalThis as { document?: unknown }).document;
    const mockDoc = { documentElement: { dataset: { lang: 'nb' as string } } };
    (globalThis as { document?: unknown }).document = mockDoc;
    (globalThis as { FormData?: unknown }).FormData = MockFormData;
    try {
      const nbRes = readShareClassFormPayload(fakeForm, '');
      expect(nbRes.opening_par_value).toBe('2.375');
      expect(nbRes.opening_share_capital).toBe('30000');

      mockDoc.documentElement.dataset.lang = 'en';
      const enRes = readShareClassFormPayload(fakeForm, '');
      expect(enRes.opening_par_value).toBe('2.375');

      // Par value formatting & exact line amounts must never multiply 2.375 by 1000 in NB either.
      mockDoc.documentElement.dataset.lang = 'nb';
      expect(formatParValue('2.375')).toBe('2,375 kr');
      expect(computeExactLineAmount(100, '2.375')).toBe('237.50');
    } finally {
      (globalThis as { FormData?: unknown }).FormData = prevFormData;
      if (prevDoc === undefined) delete (globalThis as { document?: unknown }).document;
      else (globalThis as { document?: unknown }).document = prevDoc;
    }
  });
});
