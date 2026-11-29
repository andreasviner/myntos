import { describe, expect, it } from 'vitest';

import {
  reconciliationActionLink,
  reconciliationMeta,
  reconciliationSeverityLabel,
  reconciliationSummary,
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
