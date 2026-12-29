import { describe, expect, it } from 'vitest';

import {
  computeVatPreview,
  elsewhereDefaultFiledOn,
  elsewhereDiscrepancyBadge,
  isMvaPausedWithFindings,
  isZeroAmount,
  isZeroOverduePeriod,
  mvaReceiptToAutoPoll,
  mvaXmlFilename,
  parseMvaHash,
  reconciliationActionLink,
  reconciliationMeta,
  reconciliationSeverityLabel,
  reconciliationSummary,
  shouldOfferMvaPaymentLink,
  shouldShowElsewhereUnmatchedPaymentNote,
  visibleMvaPeriods,
  withdrawOutcomeMessage,
  withdrawSettlementSummary,
  zeroOverdueFristerHref,
  zeroOverduePeriods,
  zeroOverdueSummary,
} from './mva';
import { owes, unsigned } from './mva_page/altinn_and_lookups';
import { parseMoneyInput } from './mva_registrering_retro';

describe('MVA reconciliation helpers', () => {
  it('summarises empty, warning-only, info-only, and mixed findings', () => {
    expect(reconciliationSummary({ funn: [] })).toBe('Ingen avvik funnet');
    expect(
      reconciliationSummary({
        funn: [
          {
            kode: 'avvik_utgaaende_konto',
            alvor: 'advarsel',
            tittel: 'Avvik',
            forklaring: 'Tekst',
            belop: '500.00',
            referanse: '2026-0001',
          },
        ],
      }),
    ).toBe('1 advarsel');
    expect(
      reconciliationSummary({
        funn: [
          {
            kode: 'fritatt_eller_unntatt_salg',
            alvor: 'info',
            tittel: 'Fritatt',
            forklaring: 'Tekst',
            belop: '1000.00',
            referanse: 'Kode 5',
          },
          {
            kode: 'mva_kode_borte',
            alvor: 'info',
            tittel: 'Kode borte',
            forklaring: 'Tekst',
            belop: '2500.00',
            referanse: 'Kode 3',
          },
        ],
      }),
    ).toBe('2 merknader');
    expect(
      reconciliationSummary({
        funn: [
          {
            kode: 'avvik_utgaaende_konto',
            alvor: 'advarsel',
            tittel: 'Avvik',
            forklaring: 'Tekst',
            belop: '500.00',
            referanse: '2700',
          },
          {
            kode: 'aapen_oppgjorskonto',
            alvor: 'advarsel',
            tittel: '2740',
            forklaring: 'Tekst',
            belop: '1200.00',
            referanse: '2740',
          },
          {
            kode: 'fritatt_eller_unntatt_salg',
            alvor: 'info',
            tittel: 'Fritatt',
            forklaring: 'Tekst',
            belop: '1000.00',
            referanse: 'Kode 5',
          },
        ],
      }),
    ).toBe('2 advarsler og 1 merknad');
  });

  it('labels severities and builds comparison metadata without stress accents', () => {
    expect(reconciliationSeverityLabel('advarsel')).toBe('Advarsel');
    expect(reconciliationSeverityLabel('info')).toBe('Merknad');

    const fmt = (value: string) => `${value} kr`;
    expect(
      reconciliationMeta(
        { sammenlignet_med_terminer: 0, oppgjorskonto_saldo: '0.00' },
        fmt,
      ),
    ).toBe('Ingen tidligere terminer å sammenligne med. Saldo på 2740 Oppgjørskonto mva: 0.00 kr.');
    expect(
      reconciliationMeta(
        { sammenlignet_med_terminer: 1, oppgjorskonto_saldo: '1250.00' },
        fmt,
      ),
    ).toBe('Sammenlignet med 1 tidligere termin. Saldo på 2740 Oppgjørskonto mva: 1250.00 kr.');
    expect(
      reconciliationMeta(
        { sammenlignet_med_terminer: 3, oppgjorskonto_saldo: '0.00' },
        fmt,
      ),
    ).toBe('Sammenlignet med 3 tidligere terminer. Saldo på 2740 Oppgjørskonto mva: 0.00 kr.');
  });

  it('links unbooked Innboks findings to /innkommende/ and leaves others plain', () => {
    expect(reconciliationActionLink({ kode: 'ubokforte_innkommende_fakturaer' })).toEqual({
      href: '/innkommende/',
      label: 'Åpne Innboks',
    });
    expect(reconciliationActionLink({ kode: 'avvik_utgaaende_konto' })).toBeNull();
  });
});

describe('MVA overview period visibility', () => {
  it('omits unfiled overdue zero-krone periods and keeps active, non-zero, and filed periods', () => {
    const periods = [
      {
        termin: 1,
        fastsatt_merverdiavgift: '0.00',
        is_overdue: true,
        status: null,
        elsewhere_proposal: null,
      },
      {
        termin: 2,
        fastsatt_merverdiavgift: '-0.00',
        is_overdue: true,
        status: null,
        elsewhere_proposal: null,
      },
      {
        termin: 3,
        fastsatt_merverdiavgift: '1250.00',
        is_overdue: true,
        status: null,
        elsewhere_proposal: null,
      },
      {
        termin: 4,
        fastsatt_merverdiavgift: '0.00',
        is_overdue: true,
        status: 'validert' as const,
        elsewhere_proposal: null,
      },
      {
        termin: 5,
        fastsatt_merverdiavgift: '0.00',
        is_overdue: false,
        status: null,
        elsewhere_proposal: null,
      },
      {
        termin: 6,
        fastsatt_merverdiavgift: '48331.00',
        is_overdue: false,
        status: null,
        elsewhere_proposal: null,
      },
    ];

    expect(isZeroOverduePeriod(periods[0])).toBe(true);
    expect(isZeroOverduePeriod(periods[1])).toBe(true);
    expect(isZeroOverduePeriod(periods[2])).toBe(false);
    expect(isZeroOverduePeriod(periods[3])).toBe(false);
    expect(isZeroOverduePeriod(periods[4])).toBe(false);
    expect(visibleMvaPeriods(periods).map((row) => row.termin)).toEqual([3, 4, 5, 6]);
  });

  it('keeps an overdue zero-krone period when SAF-T proposed an elsewhere filing', () => {
    const row = {
      fastsatt_merverdiavgift: '0.00',
      is_overdue: true,
      status: null,
      elsewhere_proposal: {
        voucher_id: 12,
        voucher_no: '2026-0009',
        date: '2026-02-28',
        description: 'MVA oppgjør',
        output_vat: '0.00',
        input_vat: '0.00',
        amount: '0.00',
        matches: true,
      },
    };
    expect(isZeroOverduePeriod(row)).toBe(false);
  });

  it('keeps an overdue zero-krone period when it has reportable VAT lines (e.g. reverse charge or exempt sales)', () => {
    const row = {
      fastsatt_merverdiavgift: '0.00',
      line_count: 2,
      is_overdue: true,
      status: null,
      elsewhere_proposal: null,
    };
    expect(isZeroOverduePeriod(row)).toBe(false);
  });

  it('extracts zero-overdue periods, builds calm summary copy without stress accents, and targets /mva/ links', () => {
    const periods = [
      {
        termin: 1,
        fastsatt_merverdiavgift: '0.00',
        line_count: 0,
        is_overdue: true,
        status: null,
        elsewhere_proposal: null,
      },
      {
        termin: 2,
        fastsatt_merverdiavgift: '0.00',
        line_count: 0,
        is_overdue: true,
        status: null,
        elsewhere_proposal: null,
      },
      {
        termin: 3,
        fastsatt_merverdiavgift: '2500.00',
        line_count: 1,
        is_overdue: true,
        status: null,
        elsewhere_proposal: null,
      },
    ];
    expect(zeroOverduePeriods(periods).map((p) => p.termin)).toEqual([1, 2]);
    expect(zeroOverdueSummary(1)).toBe('1 MVA-termin uten bilag er ikke merket som sendt');
    expect(zeroOverdueSummary(4)).toBe('4 MVA-terminer uten bilag er ikke merket som sendt');
    expect(zeroOverdueFristerHref([])).toBe('/mva/');
    expect(
      zeroOverdueFristerHref([{ year: 2026, termin: 2, naering: null }]),
    ).toBe('/mva/#2026-2');
    expect(
      zeroOverdueFristerHref([{ year: 2026, termin: 2, naering: 'alminnelig' }]),
    ).toBe('/mva/#alminnelig-2026-2');
    expect(
      zeroOverdueFristerHref([
        { year: 2026, termin: 1, naering: null },
        { year: 2026, termin: 2, naering: null },
      ]),
    ).toBe('/mva/?aar=2026');
    expect(
      elsewhereDefaultFiledOn({ end: '2026-02-28', deadline: '2026-04-10' }, '2026-06-01'),
    ).toBe('2026-04-10');
    expect(
      elsewhereDefaultFiledOn({ end: '2026-02-28', deadline: '2026-04-10' }, '2026-03-15'),
    ).toBe('2026-03-15');
  });
});

describe('MVA withdraw settlement summary and feedback helpers', () => {
  it('identifies active vs already-reversed settlement vouchers', () => {
    expect(
      withdrawSettlementSummary({
        settlement_voucher_id: 42,
        settlement_voucher_no: '2026-0012',
        settlement_reversed: false,
      }),
    ).toEqual({ hasActiveSettlement: true, voucherNo: '2026-0012' });
    expect(
      withdrawSettlementSummary({
        settlement_voucher_id: 42,
        settlement_voucher_no: '2026-0012',
        settlement_reversed: true,
      }),
    ).toEqual({ hasActiveSettlement: false, voucherNo: '2026-0012' });
    expect(
      withdrawSettlementSummary({
        settlement_voucher_id: null,
        settlement_voucher_no: null,
        settlement_reversed: false,
      }),
    ).toEqual({ hasActiveSettlement: false, voucherNo: null });
  });

  it('returns clear Norwegian feedback for reversed, kept, and absent settlement vouchers', () => {
    expect(
      withdrawOutcomeMessage({
        had_settlement_voucher: true,
        settlement_voucher_no: '2026-0012',
        settlement_reversed: true,
        reversal_voucher_no: '2026-0015',
      }),
    ).toBe(
      'Merkingen er angret, og oppgjørsbilag 2026-0012 er reversert (bilag 2026-0015). Terminen kan sendes fra Myntos.',
    );
    expect(
      withdrawOutcomeMessage({
        had_settlement_voucher: true,
        settlement_voucher_no: '2026-0012',
        settlement_reversed: false,
        reversal_voucher_no: null,
      }),
    ).toBe('Merkingen er angret. Oppgjørsbilag 2026-0012 står fortsatt bokført i regnskapet.');
    expect(
      withdrawOutcomeMessage({
        had_settlement_voucher: false,
        settlement_voucher_no: null,
        settlement_reversed: false,
        reversal_voucher_no: null,
      }),
    ).toBe('Merkingen er angret. Terminen kan sendes fra Myntos.');
  });
});

describe('MVA conditional 1-click and receipt polling helpers', () => {
  it('flags validated filings with warnings or findings as paused', () => {
    expect(
      isMvaPausedWithFindings({
        status: 'validert',
        validation_status: 'ingen avvik',
        findings: [],
      }),
    ).toBe(false);
    expect(
      isMvaPausedWithFindings({
        status: 'validert',
        validation_status: 'avvikende skattemelding',
        findings: [],
      }),
    ).toBe(true);
    expect(
      isMvaPausedWithFindings({
        status: 'validert',
        validation_status: 'ingen avvik',
        findings: [
          {
            sti: '/linje/1',
            alvorlighet: 'advarsel',
            kode: null,
            mva_kode: '3',
            melding: 'Sjekk',
            detaljer: null,
          },
        ],
      }),
    ).toBe(true);
    expect(
      isMvaPausedWithFindings({
        status: 'avvist',
        validation_status: 'ugyldig skattemelding',
        findings: [
          {
            sti: '/linje/1',
            alvorlighet: 'feil',
            kode: null,
            mva_kode: '3',
            melding: 'Feil',
            detaljer: null,
          },
        ],
      }),
    ).toBe(false);
  });

  it('auto-polls only when latest filing is sendt, user is logged in to ID-porten, and mayWrite', () => {
    const sent = { id: 10, status: 'sendt' as const };
    const received = { id: 11, status: 'mottatt' as const };
    expect(mvaReceiptToAutoPoll([sent], true, true)).toEqual(sent);
    expect(mvaReceiptToAutoPoll([sent], false, true)).toBeNull();
    expect(mvaReceiptToAutoPoll([sent], true, false)).toBeNull();
    expect(mvaReceiptToAutoPoll([received, sent], true, true)).toBeNull();
    expect(mvaReceiptToAutoPoll([], true, true)).toBeNull();
  });
});

describe('MVA closed-year and elsewhere presentation helpers', () => {
  it('detects zero decimal strings accurately', () => {
    expect(isZeroAmount('0')).toBe(true);
    expect(isZeroAmount('0.00')).toBe(true);
    expect(isZeroAmount('-0.00')).toBe(true);
    expect(isZeroAmount('0.01')).toBe(false);
    expect(isZeroAmount('-1.00')).toBe(false);
    expect(isZeroAmount(null)).toBe(false);
    expect(isZeroAmount(undefined)).toBe(false);
  });

  it('softens elsewhere discrepancy badge on closed years while keeping red error on open years', () => {
    expect(
      elsewhereDiscrepancyBadge(
        { filed_elsewhere: false, elsewhere_difference: '500.00' },
        { yearClosed: false },
      ),
    ).toBeNull();
    expect(
      elsewhereDiscrepancyBadge(
        { filed_elsewhere: true, elsewhere_difference: '0.99' },
        { yearClosed: false },
      ),
    ).toBeNull();
    expect(
      elsewhereDiscrepancyBadge(
        { filed_elsewhere: true, elsewhere_difference: '-0.50' },
        { yearClosed: true },
      ),
    ).toBeNull();

    const openBadge = elsewhereDiscrepancyBadge(
      { filed_elsewhere: true, elsewhere_difference: '250.00' },
      { yearClosed: false },
    );
    expect(openBadge?.label).toBe('Avvik mot Myntos');
    expect(openBadge?.tone).toBe('error');

    const closedBadge = elsewhereDiscrepancyBadge(
      { filed_elsewhere: true, elsewhere_difference: '-120.00' },
      { yearClosed: true },
    );
    expect(closedBadge?.label).toBe('Historisk avvik');
    expect(closedBadge?.tone).toBe('warn');
  });

  it('suppresses Record payment for closed-year or settled-2740 elsewhere terms but keeps it for Myntos filings', () => {
    // Closed year, filed from another program -> suppress.
    expect(
      shouldOfferMvaPaymentLink({
        filedId: 42,
        unpaid: '4500.00',
        filedElsewhere: true,
        mayWrite: true,
        yearClosed: true,
        settlementAccountBalance: '4500.00',
      }),
    ).toBe(false);

    // Open year, filed from another program, but 2740 is already 0.00 -> suppress.
    expect(
      shouldOfferMvaPaymentLink({
        filedId: 42,
        unpaid: '4500.00',
        filedElsewhere: true,
        mayWrite: true,
        yearClosed: false,
        settlementAccountBalance: '0.00',
      }),
    ).toBe(false);

    // Open year, filed from another program, and 2740 genuinely has an open balance -> offer.
    expect(
      shouldOfferMvaPaymentLink({
        filedId: 42,
        unpaid: '4500.00',
        filedElsewhere: true,
        mayWrite: true,
        yearClosed: false,
        settlementAccountBalance: '4500.00',
      }),
    ).toBe(true);

    // Closed year, filed directly from Myntos (e.g. T6 due in February) -> still offer.
    expect(
      shouldOfferMvaPaymentLink({
        filedId: 42,
        unpaid: '4500.00',
        filedElsewhere: false,
        mayWrite: true,
        yearClosed: true,
        settlementAccountBalance: '4500.00',
      }),
    ).toBe(true);

    // Read-only user or zero unpaid -> never offer.
    expect(
      shouldOfferMvaPaymentLink({
        filedId: 42,
        unpaid: '0.00',
        filedElsewhere: false,
        mayWrite: true,
        yearClosed: false,
        settlementAccountBalance: '4500.00',
      }),
    ).toBe(false);
    expect(
      shouldOfferMvaPaymentLink({
        filedId: 42,
        unpaid: '4500.00',
        filedElsewhere: false,
        mayWrite: false,
        yearClosed: false,
        settlementAccountBalance: '4500.00',
      }),
    ).toBe(false);
  });

  it('shows the calm unmatched payment explanation on closed years or settled 2740', () => {
    expect(
      shouldShowElsewhereUnmatchedPaymentNote({
        filedElsewhere: true,
        paidBy: null,
        unpaid: '4500.00',
        yearClosed: true,
        settlementAccountBalance: '4500.00',
      }),
    ).toBe(true);
    expect(
      shouldShowElsewhereUnmatchedPaymentNote({
        filedElsewhere: true,
        paidBy: null,
        unpaid: '4500.00',
        yearClosed: false,
        settlementAccountBalance: '0.00',
      }),
    ).toBe(true);
    expect(
      shouldShowElsewhereUnmatchedPaymentNote({
        filedElsewhere: true,
        paidBy: null,
        unpaid: '4500.00',
        yearClosed: false,
        settlementAccountBalance: '4500.00',
      }),
    ).toBe(false);
    expect(
      shouldShowElsewhereUnmatchedPaymentNote({
        filedElsewhere: true,
        paidBy: { voucher_id: 1, voucher_no: '2025-0010', date: '2025-04-08' },
        unpaid: '0.00',
        yearClosed: true,
        settlementAccountBalance: '0.00',
      }),
    ).toBe(false);
  });

  it('parses /mva/ hashes including camelCase categories and rejects out-of-range values', () => {
    expect(parseMvaHash('#2026-3')).toEqual({ naering: null, year: 2026, termin: 3 });
    expect(parseMvaHash('#alminnelig-2026-6')).toEqual({
      naering: 'alminnelig',
      year: 2026,
      termin: 6,
    });
    expect(parseMvaHash('#omvendtAvgiftsplikt-2026-1')).toEqual({
      naering: 'omvendtAvgiftsplikt',
      year: 2026,
      termin: 1,
    });
    expect(parseMvaHash('#1999-1')).toBeNull();
    expect(parseMvaHash('#2026-0')).toBeNull();
    expect(parseMvaHash('#2026-13')).toBeNull();
    expect(parseMvaHash('#../evil-2026-1')).toBeNull();
  });

  it('computes exact BigInt VAT previews without IEEE-754 float drift', () => {
    expect(computeVatPreview('100,05', '25')).toBe('25.01');
    expect(computeVatPreview('100,05', '25.000')).toBe('25.01');
    expect(computeVatPreview('100,00', '12.500')).toBe('12.50');
    expect(computeVatPreview('10 000,50', '25')).toBe('2500.13');
    expect(computeVatPreview('100', '11.11')).toBe('11.11');
    expect(computeVatPreview('100', '-0.00')).toBe('0.00');
    expect(computeVatPreview('0', '25')).toBeNull();
    expect(computeVatPreview('-100', '25')).toBeNull();
    expect(computeVatPreview('abc', '25')).toBeNull();
  });

  it('parses canonical API decimals with allowThousandsDot: false and sanitizes XML filenames', () => {
    // Canonical 3-decimal "0.500" must stay 0.50 kr (< 1 kr threshold), never 500 kr.
    expect(
      elsewhereDiscrepancyBadge(
        { filed_elsewhere: true, elsewhere_difference: '0.500' },
        { yearClosed: false },
      ),
    ).toBeNull();
    expect(
      elsewhereDiscrepancyBadge(
        { filed_elsewhere: true, elsewhere_difference: '1.500' },
        { yearClosed: false },
      )?.tone,
    ).toBe('error');
    expect(mvaXmlFilename({ id: 7, orgnr: '912 345 678' }, 2026, 3)).toBe(
      'mva-melding-912345678-2026-3.xml',
    );
    expect(mvaXmlFilename({ id: 7, orgnr: null }, 2026, 1, 'alminnelig')).toBe(
      'mva-melding-privat-7-2026-1-alminnelig.xml',
    );
    expect(mvaXmlFilename({ id: 7, orgnr: '912345678' }, 2026, 1, '../../evil')).toBe(
      'mva-melding-912345678-2026-1.xml',
    );
  });

  it('normalizes -0.00 as non-refundable and handles exact BigInt money parsing', () => {
    expect(owes('-0.00')).toBe(true);
    expect(owes('0')).toBe(true);
    expect(owes('-0.01')).toBe(false);
    expect(unsigned('-0.00')).not.toContain('-');
    expect(
      elsewhereDiscrepancyBadge(
        { filed_elsewhere: true, elsewhere_difference: '1.00' },
        { yearClosed: false },
      )?.tone,
    ).toBe('error');
    expect(
      elsewhereDiscrepancyBadge(
        { filed_elsewhere: true, elsewhere_difference: 'invalid' },
        { yearClosed: false },
      ),
    ).toBeNull();
    expect(parseMoneyInput('0.00')).toBeNull();
    expect(parseMoneyInput('-0.00')).toBeNull();
    expect(parseMoneyInput('100 000,05')).toBe('100000.05');
    expect(parseMoneyInput('999999999999.99')).toBe('999999999999.99');
  });
});
