import { describe, expect, it } from 'vitest';

import {
  isZeroOverduePeriod,
  reconciliationActionLink,
  reconciliationMeta,
  reconciliationSeverityLabel,
  reconciliationSummary,
  visibleMvaPeriods,
} from './mva';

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

  it('links unbooked Mottatt findings to /innkommende/ and leaves others plain', () => {
    expect(reconciliationActionLink({ kode: 'ubokforte_innkommende_fakturaer' })).toEqual({
      href: '/innkommende/',
      label: 'Åpne Mottatt',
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
});
