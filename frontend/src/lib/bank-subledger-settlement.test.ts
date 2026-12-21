import { describe, expect, it } from 'vitest';

import type { Party, SubledgerReport } from './api';
import {
  buildOpenBalanceMap,
  describeSubledgerImpact,
  hasPositiveOpenBalance,
  isSubledgerSettlementType,
  missingSubledgerPartyConfirmMessage,
  partitionPartiesForSubledger,
  subledgerCutoffDateIso,
  subledgerTargetForType,
} from './bank_page/subledger_settlement';
import { NO_DOCUMENT_ALLOWED_TYPES } from './cashflow-form';

const makeParty = (
  id: number,
  partyType: 'kunde' | 'leverandor',
  name: string,
  partyId = `1000${id}`,
): Party => ({
  id,
  party_type: partyType,
  party_id: partyId,
  name,
  orgnr: null,
  address_line: null,
  postal_code: null,
  city: null,
  country: 'NO',
  balance_account_id: partyType === 'kunde' ? 15 : 24,
});

const makeSubledger = (
  partyType: 'kunde' | 'leverandor',
  rows: Array<{ party_id: number; closing_balance: string }>,
): SubledgerReport => ({
  company_id: 1,
  party_type: partyType,
  as_of: '2027-12-31',
  period_start: '2027-01-01',
  control_accounts: [partyType === 'kunde' ? '1500' : '2400'],
  parties: rows.map((row, idx) => ({
    party_id: row.party_id,
    party_number: String(10000 + idx),
    name: `Party ${row.party_id}`,
    orgnr: null,
    balance_account: partyType === 'kunde' ? '1500' : '2400',
    opening_balance: row.closing_balance,
    period_debit: '0.00',
    period_credit: '0.00',
    closing_balance: row.closing_balance,
    aging: {
      ikke_forfalt: row.closing_balance,
      dager_1_30: '0.00',
      dager_31_60: '0.00',
      dager_61_90: '0.00',
      over_90: '0.00',
    },
    open_items: [],
  })),
  totals: {
    opening_balance: '0.00',
    period_debit: '0.00',
    period_credit: '0.00',
    closing_balance: '0.00',
    aging: {
      ikke_forfalt: '0.00',
      dager_1_30: '0.00',
      dager_31_60: '0.00',
      dager_61_90: '0.00',
      over_90: '0.00',
    },
  },
  control_account_balance: '0.00',
  unallocated_balance: '0.00',
  reconciles: true,
});

describe('subledgerTargetForType & NO_DOCUMENT_ALLOWED_TYPES', () => {
  it('recognises kundefordring_oppgjor and leverandorgjeld_oppgjor', () => {
    expect(subledgerTargetForType('kundefordring_oppgjor')).toEqual({
      partyType: 'kunde',
      accountNumber: '1500',
    });
    expect(subledgerTargetForType('leverandorgjeld_oppgjor')).toEqual({
      partyType: 'leverandor',
      accountNumber: '2400',
    });
    expect(subledgerTargetForType('salg_hoy_sats')).toBeNull();
    expect(isSubledgerSettlementType('kundefordring_oppgjor')).toBe(true);
    expect(isSubledgerSettlementType('leverandorgjeld_oppgjor')).toBe(true);
    expect(isSubledgerSettlementType('bankgebyr')).toBe(false);
  });

  it('allows posting 1500/2400 settlements without a new receipt attachment', () => {
    expect(NO_DOCUMENT_ALLOWED_TYPES.has('kundefordring_oppgjor')).toBe(true);
    expect(NO_DOCUMENT_ALLOWED_TYPES.has('leverandorgjeld_oppgjor')).toBe(true);
  });

  it('uses end of next calendar year as subledger cutoff so upcoming IB entries appear', () => {
    expect(subledgerCutoffDateIso(new Date('2026-12-18T14:52:00Z'))).toBe('2027-12-31');
    expect(subledgerCutoffDateIso(new Date('2027-01-05T10:00:00Z'))).toBe('2028-12-31');
  });
});

describe('buildOpenBalanceMap & partitionPartiesForSubledger', () => {
  it('filters to the target party type and puts positive open balances first sorted descending', () => {
    const parties: Party[] = [
      makeParty(1, 'kunde', 'Alpha AS'),
      makeParty(2, 'kunde', 'Beta AS'),
      makeParty(3, 'kunde', 'Gamma AS'),
      makeParty(4, 'leverandor', 'Leverandør AS'),
    ];
    const openMap = buildOpenBalanceMap(
      makeSubledger('kunde', [
        { party_id: 1, closing_balance: '0.00' },
        { party_id: 2, closing_balance: '2500.00' },
        { party_id: 3, closing_balance: '12500.00' },
      ]),
    );
    expect(hasPositiveOpenBalance(openMap)).toBe(true);

    const { open, other } = partitionPartiesForSubledger(parties, 'kunde', openMap);
    expect(open.map((row) => row.party.id)).toEqual([3, 2]);
    expect(open.map((row) => row.balance)).toEqual(['12500.00', '2500.00']);
    expect(other.map((p) => p.id)).toEqual([1]);
  });

  it('reports false for hasPositiveOpenBalance when balances are zero or negative', () => {
    const openMap = buildOpenBalanceMap(
      makeSubledger('kunde', [
        { party_id: 1, closing_balance: '0.00' },
        { party_id: 2, closing_balance: '-500.00' },
      ]),
    );
    expect(hasPositiveOpenBalance(openMap)).toBe(false);
  });
});

describe('describeSubledgerImpact', () => {
  it('shows exact zero-out with settled tone when bank amount matches open balance', () => {
    const impact = describeSubledgerImpact('kunde', '12500.00', '12500.00');
    expect(impact).not.toBeNull();
    expect(impact?.tone).toBe('settled');
    expect(impact?.text).toContain('0,00');
    expect(impact?.text).not.toContain('\u2014');
  });

  it('shows remaining open balance when payment is partial', () => {
    const impact = describeSubledgerImpact('kunde', '12500.00', '2500.00');
    expect(impact.tone).toBe('partial');
    expect(impact.text).toContain('10\u00a0000,00');
  });

  it('warns with over tone when payment exceeds open balance', () => {
    const impact = describeSubledgerImpact('leverandor', '1000.00', '1500.00');
    expect(impact.tone).toBe('over');
    expect(impact.text).toContain('500,00');
  });

  it('explains when party has no positive open balance', () => {
    const impact = describeSubledgerImpact('kunde', undefined, '500.00');
    expect(impact.tone).toBe('none');
    expect(impact.text).toContain('1500');
  });

  it('returns clear confirmation prompt without em dashes when party is omitted', () => {
    const msgCustomer = missingSubledgerPartyConfirmMessage('kunde');
    const msgSupplier = missingSubledgerPartyConfirmMessage('leverandor');
    expect(msgCustomer).toContain('1500');
    expect(msgSupplier).toContain('2400');
    expect(msgCustomer).not.toContain('\u2014');
    expect(msgSupplier).not.toContain('\u2014');
  });
});
