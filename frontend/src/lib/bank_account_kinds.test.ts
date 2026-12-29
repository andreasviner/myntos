import { describe, expect, it } from 'vitest';

import {
  CREDIT_CARD_LIABILITY_ACCOUNT,
  bankAccountDisplayName,
  bankAccountKindOf,
  effectiveLedgerAccountNumber,
  formatAccountReference,
  invoiceEligibleBankAccounts,
  isCreditCardLiabilityAccount,
  isInvoiceEligibleBankAccount,
  resolveInvoiceBankAccount,
} from './bank_account_kinds';

describe('bank_account_kinds helpers', () => {
  it('defaults missing account_kind to norsk_bank and ledger account to 1920', () => {
    expect(bankAccountKindOf({})).toBe('norsk_bank');
    expect(effectiveLedgerAccountNumber({})).toBe('1920');
    expect(effectiveLedgerAccountNumber({ ledger_account_number: '1960' })).toBe('1960');
  });

  it('excludes brokerage and annet accounts from invoicing, and requires IBAN for foreign banks', () => {
    const accounts = [
      { id: 1, account: '15062033158', account_kind: 'norsk_bank' as const, iban: null },
      { id: 2, account: 'Nordnet-12345', account_kind: 'aksjemegler' as const, iban: null },
      { id: 3, account: 'BE68539007547034', account_kind: 'utenlandsk_bank' as const, iban: 'BE68539007547034' },
      { id: 4, account: '123456', account_kind: 'utenlandsk_bank' as const, iban: null },
      { id: 5, account: 'PayPal', account_kind: 'annet' as const, iban: null },
    ];
    expect(isInvoiceEligibleBankAccount(accounts[0]!)).toBe(true);
    expect(isInvoiceEligibleBankAccount(accounts[1]!)).toBe(false);
    expect(isInvoiceEligibleBankAccount(accounts[2]!)).toBe(true);
    expect(isInvoiceEligibleBankAccount(accounts[3]!)).toBe(false);
    expect(isInvoiceEligibleBankAccount(accounts[4]!)).toBe(false);

    const eligible = invoiceEligibleBankAccounts(accounts as never[]);
    expect(eligible.map((a) => a.id)).toEqual([1, 3]);
  });

  it('formats Norwegian 11-digit accounts, IBANs, and brokerage references cleanly', () => {
    expect(formatAccountReference('15062033158', 'norsk_bank')).toBe('1506.20.33158');
    expect(formatAccountReference('BE68539007547034', 'utenlandsk_bank')).toBe('BE68 5390 0754 7034');
    expect(formatAccountReference('Nordnet-12345678', 'aksjemegler')).toBe('Nordnet-12345678');
  });

  it('prefers custom label over synced PSD2 bank_name and resolves invoice accounts by id or digits', () => {
    expect(bankAccountDisplayName({ label: 'Hoved konto', bank_name: 'Firmak' })).toBe('Hoved konto');
    expect(bankAccountDisplayName({ label: null, bank_name: 'Sponset' })).toBe('Sponset');
    expect(bankAccountDisplayName({ label: '   ', bank_name: 'Firmak' })).toBe('Firmak');
    expect(bankAccountDisplayName({ label: null, bank_name: null })).toBeNull();

    const accounts = [
      { id: 1, account: '42143341180', label: 'Hoved konto', bank_name: 'Firmak', is_primary: true },
      { id: 2, account: '42146010339', label: null, bank_name: 'Sponset', is_primary: false },
    ];
    expect(
      resolveInvoiceBankAccount(
        { bank_account_id: 2, seller_bank_account: '42146010339' },
        accounts,
      )?.bank_name,
    ).toBe('Sponset');
    expect(
      resolveInvoiceBankAccount(
        { bank_account_id: null, seller_bank_account: '4214.33.41180' },
        accounts,
      )?.label,
    ).toBe('Hoved konto');
  });

  it('keeps credit-card liability (2385) excluded from invoice-eligible bank accounts and preserves IBAN country prefixes', () => {
    expect(CREDIT_CARD_LIABILITY_ACCOUNT).toBe('2385');
    expect(isCreditCardLiabilityAccount('2385')).toBe(true);
    expect(isCreditCardLiabilityAccount(' 2385 ')).toBe(true);
    expect(isCreditCardLiabilityAccount('1920')).toBe(false);
    expect(isCreditCardLiabilityAccount(null)).toBe(false);

    expect(
      isInvoiceEligibleBankAccount({
        account_kind: 'norsk_bank',
        iban: null,
        ledger_account_number: '2385',
      }),
    ).toBe(false);

    const foreignAccounts = [
      {
        id: 10,
        account: 'BE68539007547034',
        iban: 'BE68539007547034',
        label: 'Belgium EUR',
        is_primary: false,
      },
      {
        id: 11,
        account: 'DE68539007547034',
        iban: 'DE68539007547034',
        label: 'Germany EUR',
        is_primary: false,
      },
    ];
    expect(
      resolveInvoiceBankAccount(
        { bank_account_id: null, seller_bank_account: 'DE68 5390 0754 7034' },
        foreignAccounts,
      )?.id,
    ).toBe(11);
  });
});
