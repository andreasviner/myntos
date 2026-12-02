import { describe, expect, it } from 'vitest';

import type { Chart } from './api';
import {
  CHAT_SUGGESTIONS,
  chartPeriodLabel,
  formatThreadTime,
  parseBlocks,
  parseInline,
  safeInternalMarkdownHref,
} from './kichat';

describe('kichat markdown parser', () => {
  it('parses inline bold, code, and safe internal links while keeping raw HTML and external URLs literal', () => {
    const tokens = parseInline(
      'Konto `6300` er **12 500,00 kr** på [Frister](/frister/) og [ond](https://evil.example) og [xss](javascript:alert(1)) og <script>alert(1)</script>',
    );
    expect(tokens).toEqual([
      { kind: 'text', value: 'Konto ' },
      { kind: 'code', value: '6300' },
      { kind: 'text', value: ' er ' },
      { kind: 'strong', value: '12 500,00 kr' },
      { kind: 'text', value: ' på ' },
      { kind: 'link', label: 'Frister', href: '/frister/' },
      {
        kind: 'text',
        value:
          ' og [ond](https://evil.example) og [xss](javascript:alert(1)) og <script>alert(1)</script>',
      },
    ]);
  });

  it('validates internal markdown hrefs strictly', () => {
    expect(safeInternalMarkdownHref('/frister/')).toBe('/frister/');
    expect(safeInternalMarkdownHref('/organisasjon/#selskap')).toBe('/organisasjon/#selskap');
    expect(safeInternalMarkdownHref('/tidligere-program/?fra=fiken')).toBe(
      '/tidligere-program/?fra=fiken',
    );
    expect(safeInternalMarkdownHref('//evil.example/a')).toBeNull();
    expect(safeInternalMarkdownHref('https://evil.example')).toBeNull();
    expect(safeInternalMarkdownHref('javascript:alert(1)')).toBeNull();
    expect(safeInternalMarkdownHref('/\\evil.example')).toBeNull();
  });

  it('parses headings, lists, paragraphs, and tables cleanly', () => {
    const md = [
      '## Kostnader',
      '',
      'Her er oversikten:',
      '',
      '- Husleie: **10 000 kr**',
      '- Telefon: 990 kr',
      '',
      '| Konto | Beløp |',
      '| --- | --- |',
      '| 6300 | 10 000 kr |',
      '| 6900 | 990 kr |',
    ].join('\n');

    const blocks = parseBlocks(md);
    expect(blocks).toEqual([
      { kind: 'heading', level: 2, text: 'Kostnader' },
      { kind: 'paragraph', text: 'Her er oversikten:' },
      { kind: 'ul', items: ['Husleie: **10 000 kr**', 'Telefon: 990 kr'] },
      {
        kind: 'table',
        headers: ['Konto', 'Beløp'],
        rows: [
          ['6300', '10 000 kr'],
          ['6900', '990 kr'],
        ],
      },
    ]);
  });

  it('provides non-empty Norwegian starter suggestions', () => {
    expect(CHAT_SUGGESTIONS.length).toBeGreaterThanOrEqual(3);
    for (const s of CHAT_SUGGESTIONS) {
      expect(s.endsWith('?')).toBe(true);
    }
  });

  it('formats same-day thread times as HH:MM and older dates as day + month', () => {
    const now = new Date('2026-11-27T15:00:00Z');
    expect(formatThreadTime('2026-11-27T13:30:00Z', now)).toBe('14:30');
    expect(formatThreadTime('2026-11-20T10:00:00Z', now)).toMatch(/20\. nov/);
  });

  it('formats Norwegian period labels from chart dataset params', () => {
    const chart: Chart = {
      id: 'chat-1-0-kostnader_per_maned',
      view: 'kolonner',
      title: 'Kostnader per måned',
      caption: null,
      unit: 'kr',
      x: { kind: 'maned', labels: ['2026-01'] },
      series: [{ key: 'kostnader', label: '2026', role: 'hoved', values: ['1000.00'] }],
      slices: null,
      total: '1000.00',
      dataset: {
        name: 'kostnader_per_maned',
        params: { fra: '2026-01-01', til: '2026-04-30', sammenlign: 'true' },
      },
    };
    const label = chartPeriodLabel(chart);
    expect(label).not.toBeNull();
    expect(label).toContain('2026');
    expect(label).toContain(' til ');

    const noPeriod: Chart = { ...chart, dataset: { name: 'kostnader_per_maned', params: {} } };
    expect(chartPeriodLabel(noPeriod)).toBeNull();
  });
});
