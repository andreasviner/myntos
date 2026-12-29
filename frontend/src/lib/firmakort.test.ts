import { describe, expect, it } from 'vitest';

import type { LedgerAccount } from './api';
import type { CardTransaction } from './api_firmakort';
import {
  allowedCardTaxCodes,
  cleanLastFour,
  filterBookableCardExpenseAccounts,
  filterCardTransactionsLocally,
  formatCardOptionLabel,
  formatForeignMeta,
  isRefundTransaction,
  isVatRegisteredOnDate,
  issuerLabel,
  kortVoucherUrl,
  maskCardNumber,
  parsePositiveCardNokAmount,
  settleableCorporateCards,
  suggestBookingDefaults,
  txStatusLabel,
  txStatusTone,
  validateCardSettlementDraft,
  validateLiabilityAccount,
} from './firmakort';

describe('firmakort helpers', () => {
  it('validates and masks last four card digits', () => {
    expect(cleanLastFour('4821')).toBe('4821');
    expect(cleanLastFour('**** 4821')).toBe('4821');
    expect(cleanLastFour('123')).toBeNull();
    expect(cleanLastFour('12345')).toBeNull();
    expect(maskCardNumber('4821')).toBe('•••• 4821');
  });

  it('maps issuer labels and transaction status badges cleanly', () => {
    expect(issuerLabel('eurocard')).toBe('Eurocard');
    expect(issuerLabel('pleo')).toBe('Pleo');
    expect(issuerLabel('mynt')).toBe('Mynt');
    expect(txStatusLabel('uavstemt')).toBe('Uavstemt');
    expect(txStatusLabel('bokfort')).toBe('Bokført');
    expect(txStatusTone('uavstemt')).toBe('warn');
    expect(txStatusTone('bokfort')).toBe('ok');
    expect(txStatusTone('ignorert')).toBe('muted');
  });

  it('detects refunds, formats foreign currency amounts, and builds KORT voucher links', () => {
    expect(isRefundTransaction({ amount: '-250.00' })).toBe(true);
    expect(isRefundTransaction({ amount: '1250.00' })).toBe(false);
    expect(formatForeignMeta({ currency: 'NOK', foreign_amount: null })).toBe('');
    expect(formatForeignMeta({ currency: 'USD', foreign_amount: '39.00' })).toBe('39,00 USD');
    expect(kortVoucherUrl('2026-0004')).toBe('/bilag/?journal=KORT&sok=2026-0004&aar=2026');
  });

  it('suggests Norwegian NS 4102 accounts and VAT codes by merchant and VAT status', () => {
    expect(
      suggestBookingDefaults(
        { merchant: 'OpenAI', description: 'ChatGPT Team', currency: 'USD' },
        true,
      ),
    ).toEqual({ expenseAccount: '6810', taxCode: '86' });

    expect(
      suggestBookingDefaults(
        { merchant: 'OpenAI', description: 'ChatGPT Team', currency: 'USD' },
        false,
      ),
    ).toEqual({ expenseAccount: '6810', taxCode: '0' });

    expect(
      suggestBookingDefaults(
        { merchant: 'Scandic Hotel', description: 'Overnatting', currency: 'NOK' },
        true,
      ),
    ).toEqual({ expenseAccount: '7140', taxCode: '13' });

    expect(
      suggestBookingDefaults(
        { merchant: 'Fremtind Service', description: 'AutoPASS bompenger', currency: 'NOK' },
        true,
      ),
    ).toEqual({ expenseAccount: '7000', taxCode: '0' });

    // Case-insensitive currency handling.
    expect(
      suggestBookingDefaults(
        { merchant: 'OpenAI', description: 'ChatGPT', currency: 'usd' },
        true,
      ),
    ).toEqual({ expenseAccount: '6810', taxCode: '86' });
    expect(formatForeignMeta({ currency: 'nok', foreign_amount: '100.00' })).toBe('');
  });

  it('enforces VAT status orgnr parity, -0.00 refund safety, and 2xxx liability account guard', () => {
    // Matches backend vatstatus.registered_on: companies without orgnr are never VAT-registered.
    expect(
      isVatRegisteredOnDate({ orgnr: null, vat_registered: true }, '2026-06-01'),
    ).toBe(false);
    expect(
      allowedCardTaxCodes({ orgnr: null, vat_registered: true }, '2026-06-01').map((c) => c.code),
    ).toEqual(['0']);
    expect(
      allowedCardTaxCodes({ orgnr: '912345678', vat_registered: false }, '2026-06-01').map(
        (c) => c.code,
      ),
    ).toEqual(['0', '87', '89']);
    expect(
      isVatRegisteredOnDate(
        {
          orgnr: '912345678',
          vat_registered: true,
          vat_registered_from: '2026-05-01',
          vat_registered_until: '2026-08-31',
        },
        '2026-04-30',
      ),
    ).toBe(false);
    expect(
      isVatRegisteredOnDate(
        {
          orgnr: '912345678',
          vat_registered: true,
          vat_registered_from: '2026-05-01',
          vat_registered_until: '2026-08-31',
        },
        '2026-06-15',
      ),
    ).toBe(true);

    expect(isRefundTransaction({ amount: '-0.00' })).toBe(false);
    expect(isRefundTransaction({ amount: '0.00' })).toBe(false);
    expect(isRefundTransaction({ amount: '-0.01' })).toBe(true);

    // Firmakort uses liability accounts (default 2385), never bank accounts like 1920.
    expect(validateLiabilityAccount('')).toBe('2385');
    expect(validateLiabilityAccount('2385')).toBe('2385');
    expect(validateLiabilityAccount('2386')).toBe('2386');
    expect(validateLiabilityAccount('1920')).toBeNull();
    expect(validateLiabilityAccount('1900')).toBeNull();
    expect(validateLiabilityAccount('238')).toBeNull();
    expect(validateLiabilityAccount('23850')).toBeNull();
  });

  it('filters bookable expense accounts, validates settlements, and searches transactions locally', () => {
    const makeAcct = (
      id: number,
      number: string,
      description: string,
      account_type: LedgerAccount['account_type'],
      is_active: boolean,
    ): LedgerAccount => ({
      id,
      number,
      description,
      account_type,
      is_active,
      is_locked: false,
      has_postings: false,
      created_date: null,
      grouping_category: null,
      grouping_code: null,
      grouping_chosen_at: null,
      is_bank_account: false,
    });
    const accounts: LedgerAccount[] = [
      makeAcct(1, '6810', 'Data', 'kostnad', true),
      makeAcct(2, '1280', 'Kontormaskiner', 'eiendel', true),
      makeAcct(3, '2385', 'Firmakort', 'gjeld', true),
      makeAcct(4, '2710', 'Inngående mva', 'eiendel', true),
      makeAcct(5, '8300', 'Betalbar skatt', 'kostnad', true),
      makeAcct(6, '6800', 'Inaktiv', 'kostnad', false),
    ];
    expect(filterBookableCardExpenseAccounts(accounts, '2385').map((a) => a.number)).toEqual([
      '6810',
      '1280',
    ]);

    expect(parsePositiveCardNokAmount('12 500,50')).toBe('12500.50');
    expect(parsePositiveCardNokAmount('0')).toBeNull();
    expect(parsePositiveCardNokAmount('-100')).toBeNull();

    expect(
      validateCardSettlementDraft({
        cardIdRaw: '3',
        settlementDate: '2026-04-30',
        amountRaw: '14 250,00',
        descriptionRaw: '  April  ',
      }),
    ).toEqual({
      ok: true,
      value: {
        cardId: 3,
        amount: '14250.00',
        settlement_date: '2026-04-30',
        description: 'April',
      },
    });
    expect(
      validateCardSettlementDraft({
        cardIdRaw: '0',
        settlementDate: '2026-04-30',
        amountRaw: '100',
        descriptionRaw: '',
      }).ok,
    ).toBe(false);

    const txs = [
      { id: 1, merchant: 'OpenAI', description: 'ChatGPT', card_name: 'Eurocard', holder_name: 'Kari', amount: '249.00' },
      { id: 2, merchant: 'SAS', description: 'Oslo-Bergen', card_name: 'Pleo', holder_name: 'Ola', amount: '1290.00' },
    ] as unknown as CardTransaction[];
    expect(filterCardTransactionsLocally(txs, 'chatgpt').map((t) => t.id)).toEqual([1]);
    expect(filterCardTransactionsLocally(txs, '1290').map((t) => t.id)).toEqual([2]);
    expect(filterCardTransactionsLocally(txs, '').map((t) => t.id)).toEqual([1, 2]);
  });

  it('keeps deactivated cards with open 2385 liability balance selectable for settlement', () => {
    const cards = [
      { id: 1, card_name: 'Aktiv', last_four: '1111', holder_name: 'Kari', active: true, liability_balance: '0.00' },
      { id: 2, card_name: 'Utgått med saldo', last_four: '2222', holder_name: 'Ola', active: false, liability_balance: '4500.00' },
      { id: 3, card_name: 'Utgått gjort opp', last_four: '3333', holder_name: 'Per', active: false, liability_balance: '0.00' },
    ] as never[];

    expect(settleableCorporateCards(cards).map((c) => c.id)).toEqual([1, 2]);
    expect(
      formatCardOptionLabel({
        card_name: 'Utgått med saldo',
        last_four: '2222',
        holder_name: 'Ola',
        active: false,
      }),
    ).toContain('(deaktivert)');
    expect(
      formatCardOptionLabel({
        card_name: 'Aktiv',
        last_four: '1111',
        holder_name: 'Kari',
        active: true,
      }),
    ).not.toContain('deaktivert');
  });
});
