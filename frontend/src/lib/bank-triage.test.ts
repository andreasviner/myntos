import { describe, expect, it } from 'vitest';

import type { BankAccount, BankLine } from './api';
import {
  compactBankAccountLabel,
  filterLinesForTriage,
  formatOreAsDecimal,
  groupSmartLinesForReview,
  isNeedsReviewLine,
  isOneClickReadyLine,
  summarizeSelectedSmartLines,
  summarizeTriageLines,
  transferPairKey,
} from './bank_page/triage_logic';

function makeLine(overrides: Partial<BankLine> & { id: number }): BankLine {
  return {
    company_id: 1,
    statement_id: 1,
    bank_account_id: 10,
    booking_date: '2026-10-31',
    value_date: null,
    amount: '100.00',
    direction: 'ut',
    counterparty_name: null,
    remittance: null,
    kid: null,
    bank_reference: null,
    additional_info: null,
    voucher_id: null,
    voucher_no: null,
    match_kind: null,
    matched_at: null,
    voucher_reversed: false,
    matched_vouchers: [],
    suggestions: [],
    invoice: null,
    supplier_invoice_suggestions: [],
    incoming_ehf_suggestions: [],
    incoming_mail_suggestions: [],
    rule_suggestion: null,
    internal_transfer_suggestion: null,
    smart_suggestion: null,
    refund_hint: null,
    ...overrides,
  };
}

describe('bank triage logic', () => {
  it('deduplicates transfer pairs and groups same-day smart fees into one voucher count', () => {
    const transferOut = makeLine({
      id: 1,
      bank_account_id: 10,
      direction: 'ut',
      amount: '30000.00',
      booking_date: '2026-11-11',
      internal_transfer_suggestion: {
        from_line_id: 1,
        to_line_id: 2,
        paired_line_id: 2,
        from_bank_account_id: 10,
        from_account: '15062033158',
        from_account_label: 'Driftskonto',
        from_ledger_account: '1920',
        to_bank_account_id: 11,
        to_account: '15062033166',
        to_account_label: 'Sparekonto',
        to_ledger_account: '1921',
        same_ledger_account: false,
        booking_date: '2026-11-11',
        paired_booking_date: '2026-11-11',
        amount: '30000.00',
        score: 100,
        confidence: 'sterk',
        reasons: ['Samme dato'],
      },
    });
    const transferIn = makeLine({
      id: 2,
      bank_account_id: 11,
      direction: 'inn',
      amount: '30000.00',
      booking_date: '2026-11-11',
      internal_transfer_suggestion: {
        ...transferOut.internal_transfer_suggestion!,
        paired_line_id: 1,
      },
    });
    const fee1 = makeLine({
      id: 3,
      amount: '8.00',
      smart_suggestion: {
        kind: 'bankgebyr',
        type_code: 'bankgebyr',
        type_label: 'Bank- og kortgebyr',
        tax_code: '0',
        description: 'Kort- og transaksjonsgebyr (SpareBank 1 SMN)',
        reason: 'Kort- og transaksjonsgebyr fra banken (krever ikke eget vedlegg)',
        no_receipt_required: true,
      },
    });
    const fee2 = makeLine({ id: 4, amount: '4.00', smart_suggestion: fee1.smart_suggestion });
    const fee3 = makeLine({ id: 5, amount: '12.00', smart_suggestion: fee1.smart_suggestion });
    const cardPurchase = makeLine({
      id: 6,
      amount: '3987.99',
      remittance: '*8144 29.10 NOK 3987.99 ALIEXPRESSCOM Kurs: 1.0000',
    });

    const all = [transferOut, transferIn, fee1, fee2, fee3, cardPurchase];
    const summary = summarizeTriageLines(all);

    expect(summary.total).toBe(6);
    expect(summary.readyCount).toBe(5);
    expect(summary.transferLineCount).toBe(2);
    expect(summary.transferPairs).toHaveLength(1);
    expect(summary.smartLines).toHaveLength(3);
    expect(summary.smartGroupedVoucherCount).toBe(1);
    expect(formatOreAsDecimal(summary.smartTotalOre)).toBe('-24.00');
    expect(summary.needsReviewLines.map((ln) => ln.id)).toEqual([6]);

    expect(isOneClickReadyLine(transferOut)).toBe(true);
    expect(isOneClickReadyLine(fee1)).toBe(true);
    expect(isNeedsReviewLine(cardPurchase)).toBe(true);

    expect(filterLinesForTriage(all, 'overforinger').map((ln) => ln.id)).toEqual([1, 2]);
    expect(filterLinesForTriage(all, 'gebyr').map((ln) => ln.id)).toEqual([3, 4, 5]);
    expect(filterLinesForTriage(all, 'bilag').map((ln) => ln.id)).toEqual([6]);
    expect(filterLinesForTriage(all, 'klar').map((ln) => ln.id)).toEqual([1, 2, 3, 4, 5]);
  });

  it('formats compact bank account labels cleanly', () => {
    const labeled: BankAccount = {
      id: 1,
      account: '15062033158',
      label: 'Driftskonto',
      is_primary: true,
      ledger_account_number: '1920',
      currency: 'NOK',
      iban: null,
      bic: null,
      ocr_enabled: false,
    };
    const unlabeled: BankAccount = { ...labeled, id: 2, label: null };
    const psd2Named: BankAccount = { ...labeled, id: 3, label: null, bank_name: 'Firmak' };
    expect(compactBankAccountLabel(labeled)).toBe('Driftskonto');
    expect(compactBankAccountLabel(psd2Named)).toBe('Firmak');
    expect(compactBankAccountLabel(unlabeled)).toBe('···3158');
  });

  it('classifies strong subledger suggestions as one-click ready instead of needs-review', () => {
    const subledgerLine = makeLine({
      id: 42,
      direction: 'inn',
      amount: '5000.00',
      subledger_suggestions: [
        {
          party_id: 9,
          party_name: 'Kunde AS',
          account_number: '1500',
          type_code: 'kundefordring_oppgjor',
          open_balance: '5000.00',
          unlinked_open_balance: '5000.00',
          score: 95,
          confidence: 'sterk',
          reasons: ['Samme beløp'],
        },
      ],
    });
    expect(isOneClickReadyLine(subledgerLine)).toBe(true);
    expect(isNeedsReviewLine(subledgerLine)).toBe(false);
    expect(summarizeTriageLines([subledgerLine]).readyCount).toBe(1);
    expect(summarizeTriageLines([subledgerLine]).needsReviewLines).toHaveLength(0);
  });

  it('groups smart fees for review and recalculates voucher counts as items are unchecked', () => {
    const feeSuggestion = {
      kind: 'bankgebyr' as const,
      type_code: 'bankgebyr',
      type_label: 'Bank- og kortgebyr',
      tax_code: '0',
      description: 'Kortgebyr',
      reason: 'Kortgebyr fra banken',
      no_receipt_required: true,
    };
    const oct31a = makeLine({ id: 10, booking_date: '2026-10-31', amount: '8.00', smart_suggestion: feeSuggestion });
    const oct31b = makeLine({ id: 11, booking_date: '2026-10-31', amount: '4.00', smart_suggestion: feeSuggestion });
    const nov30 = makeLine({ id: 12, booking_date: '2026-11-30', amount: '12.00', smart_suggestion: feeSuggestion });

    const groups = groupSmartLinesForReview([oct31a, oct31b, nov30]);
    expect(groups).toHaveLength(2);
    expect(groups[0].booking_date).toBe('2026-11-30');
    expect(groups[0].totalOre).toBe(-1200);
    expect(groups[1].booking_date).toBe('2026-10-31');
    expect(groups[1].lines.map((ln) => ln.id)).toEqual([10, 11]);
    expect(groups[1].totalOre).toBe(-1200);

    const allSelected = summarizeSelectedSmartLines([oct31a, oct31b, nov30], new Set());
    expect(allSelected.selectedLines).toHaveLength(3);
    expect(allSelected.voucherCount).toBe(2);
    expect(formatOreAsDecimal(allSelected.totalOre)).toBe('-24.00');

    const oneUnchecked = summarizeSelectedSmartLines([oct31a, oct31b, nov30], new Set([10]));
    expect(oneUnchecked.selectedLines.map((ln) => ln.id)).toEqual([11, 12]);
    expect(oneUnchecked.voucherCount).toBe(2);
    expect(formatOreAsDecimal(oneUnchecked.totalOre)).toBe('-16.00');

    const wholeDayUnchecked = summarizeSelectedSmartLines(
      [oct31a, oct31b, nov30],
      new Set([10, 11]),
    );
    expect(wholeDayUnchecked.selectedLines.map((ln) => ln.id)).toEqual([12]);
    expect(wholeDayUnchecked.voucherCount).toBe(1);
    expect(formatOreAsDecimal(wholeDayUnchecked.totalOre)).toBe('-12.00');

    expect(
      transferPairKey({
        from_line_id: 1,
        to_line_id: 2,
        paired_line_id: 2,
        from_bank_account_id: 10,
        from_account: '15062033158',
        from_account_label: null,
        from_ledger_account: '1920',
        to_bank_account_id: 11,
        to_account: '15062033166',
        to_account_label: null,
        to_ledger_account: '1921',
        same_ledger_account: false,
        booking_date: '2026-11-11',
        paired_booking_date: '2026-11-11',
        amount: '100.00',
        score: 100,
        confidence: 'sterk',
        reasons: [],
      }),
    ).toBe('1:2');
  });
});
