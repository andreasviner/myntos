import { describe, expect, it } from 'vitest';
import type { SuggestionNote } from './api';
import {
  canShowMottakCompactCard,
  compactNoteViewModels,
  mottakCompactSubtitle,
} from './mottak_compact_card';

describe('canShowMottakCompactCard', () => {
  it('allows ready unhandled NOK invoices', () => {
    expect(
      canShowMottakCompactCard({
        status: 'ny',
        mayWrite: true,
        amount: '1490.00',
        occurredOn: '2026-12-14',
        hasAccountOrType: true,
        currency: 'NOK',
      }),
    ).toBe(true);
  });

  it('falls back to full form for foreign currency, missing amount, or already-booked docs', () => {
    const base = {
      status: 'ny',
      mayWrite: true,
      amount: '1490.00',
      occurredOn: '2026-12-14',
      hasAccountOrType: true,
      currency: 'NOK',
    };
    expect(canShowMottakCompactCard({ ...base, currency: 'EUR' })).toBe(false);
    expect(canShowMottakCompactCard({ ...base, amount: '' })).toBe(false);
    expect(canShowMottakCompactCard({ ...base, status: 'bokfort' })).toBe(false);
    expect(canShowMottakCompactCard({ ...base, supplierModeNeedsInfo: true })).toBe(false);
  });

  it('allows compact card for complete multi-line composite suggestions and blocks incomplete ones', () => {
    const base = {
      status: 'ny',
      mayWrite: true,
      amount: '',
      occurredOn: '2026-12-14',
      hasAccountOrType: false,
      currency: 'NOK',
    };
    expect(
      canShowMottakCompactCard({
        ...base,
        composite: {
          lineCount: 2,
          allComplete: true,
          netDirection: 'ut',
          netAmount: '1124.00',
        },
      }),
    ).toBe(true);
    expect(
      canShowMottakCompactCard({
        ...base,
        composite: {
          lineCount: 2,
          allComplete: false,
          netDirection: 'ut',
          netAmount: '1124.00',
        },
      }),
    ).toBe(false);
  });
});

describe('mottakCompactSubtitle', () => {
  it('includes composite line count in subtitle when compositeLineCount >= 2', () => {
    expect(
      mottakCompactSubtitle({
        source: 'epost',
        dateIso: '2026-12-13',
        bookingMode: 'paid',
        paymentMethod: 'bank',
        compositeLineCount: 2,
      }),
    ).toBe('E-post · Sammensatt bilag (2 linjer) · 13. des. 2026 · Bedriftskonto');
  });
  it('shows EHF with due date for supplier invoices', () => {
    expect(
      mottakCompactSubtitle({
        source: 'ehf',
        dateIso: '2026-12-14',
        dueDateIso: '2026-12-28',
        bookingMode: 'supplier_invoice',
      }),
    ).toBe('EHF · forfall 28. des.');
  });

  it('shows uploaded receipt date and payment method for paid items', () => {
    expect(
      mottakCompactSubtitle({
        source: 'opplasting',
        dateIso: '2026-12-13',
        bookingMode: 'paid',
        paymentMethod: 'bank',
      }),
    ).toBe('Opplastet · 13. des. 2026 · Bedriftskonto');
  });
});

describe('compactNoteViewModels', () => {
  it('keeps full warning body and link while shortening green ok box to just its title', () => {
    const notes: SuggestionNote[] = [
      {
        code: 'bank_match',
        severity: 'ok',
        title: 'Beløp hentet fra banken',
        body: 'Fant beløpet 1 821,29 kr i banken (13.11.2026) i stedet for estimert midkurs.',
      },
      {
        code: 'voec_vat',
        severity: 'warn',
        title: 'Trolig VOEC-mva (25 %): gir ikke fradrag',
        body: '25 % «Sales tax» tyder på VOEC-mva for forbrukere, som ikke gir fradrag.',
        link_href: '/voec-og-importmva/',
        link_label: 'Hvorfor? Les om VOEC og import-mva',
      },
    ];

    const view = compactNoteViewModels(notes);
    expect(view).toHaveLength(2);
    expect(view[0]).toEqual({
      severity: 'warn',
      title: 'Trolig VOEC-mva (25 %): gir ikke fradrag',
      body: '25 % «Sales tax» tyder på VOEC-mva for forbrukere, som ikke gir fradrag.',
      linkHref: '/voec-og-importmva/',
      linkLabel: 'Hvorfor? Les om VOEC og import-mva →',
    });
    expect(view[1]).toEqual({
      severity: 'ok',
      title: 'Beløp hentet fra banken',
      body: null,
      linkHref: null,
      linkLabel: null,
    });
  });

  it('synthesizes compact green bank-match title when legacy cached suggestion lacks ok note', () => {
    const view = compactNoteViewModels([], { hasBankMatch: true });
    expect(view).toEqual([
      {
        severity: 'ok',
        title: 'Beløp hentet fra banken',
        body: null,
        linkHref: null,
        linkLabel: null,
      },
    ]);
  });

  it('drops unsafe note link_href values including backslash, control-char, and javascript URLs', () => {
    const badHrefs = ['/\\evil.example', '/\t/evil.example', '//evil.example', 'javascript:alert(1)'];
    for (const href of badHrefs) {
      const view = compactNoteViewModels([
        {
          code: 'warn_link',
          severity: 'warn',
          title: 'Advarsel',
          body: 'Detalj',
          link_href: href,
          link_label: 'Les mer',
        },
      ]);
      expect(view[0]?.linkHref).toBeNull();
      expect(view[0]?.linkLabel).toBeNull();
    }
  });
});
