import { describe, expect, it } from 'vitest';

import type { Chart } from './api';
import {
  CHAT_SUGGESTIONS,
  chartPeriodLabel,
  formatThreadTime,
  parseBlocks,
  parseInline,
  renderMarkdown,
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

  it('parses inline *italic* spans including nested code/bold without breaking arithmetic or code stars', () => {
    expect(
      parseInline(
        'Bilaget er **ikke bokført ennå** – se over detaljene. *(Tips: konto `1520.34.91244`, **viktig**.)*',
      ),
    ).toEqual([
      { kind: 'text', value: 'Bilaget er ' },
      { kind: 'strong', value: 'ikke bokført ennå' },
      { kind: 'text', value: ' – se over detaljene. ' },
      { kind: 'em', value: '(Tips: konto `1520.34.91244`, **viktig**.)' },
    ]);

    // Arithmetic asterisks surrounded by spaces, code spans containing `*`, and
    // unclosed streaming `*` markers stay literal plain text.
    expect(parseInline('10 * 5 * 2 og `a * b * c` og *uferdig strøm')).toEqual([
      { kind: 'text', value: '10 * 5 * 2 og ' },
      { kind: 'code', value: 'a * b * c' },
      { kind: 'text', value: ' og *uferdig strøm' },
    ]);
  });

  it('validates internal markdown hrefs strictly and unwraps /llms/*.md links cleanly', () => {
    expect(safeInternalMarkdownHref('/frister/')).toBe('/frister/');
    expect(safeInternalMarkdownHref('/organisasjon/#selskap')).toBe('/organisasjon/#selskap');
    expect(safeInternalMarkdownHref('/tidligere-program/?fra=fiken')).toBe(
      '/tidligere-program/?fra=fiken',
    );
    expect(safeInternalMarkdownHref('https://myntos.no/mva/')).toBe('/mva/');
    expect(safeInternalMarkdownHref('https://myntos.no/organisasjon/#selskap')).toBe(
      '/organisasjon/#selskap',
    );
    expect(
      safeInternalMarkdownHref('https://myntos.no/llms/help/vat/mva-grense-og-registrering.md'),
    ).toBeNull();
    expect(safeInternalMarkdownHref('/llms/help/vat/send-the-vat-return.md')).toBeNull();
    expect(safeInternalMarkdownHref('//evil.example/a')).toBeNull();
    expect(safeInternalMarkdownHref('https://evil.example')).toBeNull();
    expect(safeInternalMarkdownHref('javascript:alert(1)')).toBeNull();
    expect(safeInternalMarkdownHref('/\\evil.example')).toBeNull();
    expect(safeInternalMarkdownHref('/%2fevil.example')).toBeNull();
    expect(safeInternalMarkdownHref('/%5cevil.example')).toBeNull();
    expect(safeInternalMarkdownHref('https://myntos.no/%2fevil.example')).toBeNull();
    expect(safeInternalMarkdownHref('/a/..//evil.example')).toBeNull();
    expect(safeInternalMarkdownHref('/guide.%6dd')).toBeNull();
    expect(safeInternalMarkdownHref('/%6clms/help/vat/send-the-vat-return.md')).toBeNull();
    expect(safeInternalMarkdownHref('/%E0%A4%A')).toBeNull();

    expect(
      parseInline(
        'Se [Mva-melding](https://myntos.no/mva/) og [mva-registrering](https://myntos.no/llms/help/vat/mva-grense-og-registrering.md).',
      ),
    ).toEqual([
      { kind: 'text', value: 'Se ' },
      { kind: 'link', label: 'Mva-melding', href: '/mva/' },
      { kind: 'text', value: ' og mva-registrering.' },
    ]);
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

  it('keeps ordered lists numbered 1, 2, 3 when items contain nested bullets or blank lines', () => {
    const md = [
      '1. **Endre på Selskapet**',
      '   - Gå til [Innstillinger for selskapet](/organisasjon/)',
      '   - Trykk på blyanten ved **Første regnskapsår i Myntos**',
      '',
      '2. **Trekk tilbake inngående balanse først**',
      '   - Gå til [Inngående balanse](/inngaende-balanse/)',
      '',
      '3. **Lagre nytt år**',
    ].join('\n');

    expect(parseBlocks(md)).toEqual([
      {
        kind: 'ol',
        start: 1,
        items: [
          {
            text: '**Endre på Selskapet**',
            subitems: [
              'Gå til [Innstillinger for selskapet](/organisasjon/)',
              'Trykk på blyanten ved **Første regnskapsår i Myntos**',
            ],
          },
          {
            text: '**Trekk tilbake inngående balanse først**',
            subitems: ['Gå til [Inngående balanse](/inngaende-balanse/)'],
          },
          { text: '**Lagre nytt år**' },
        ],
      },
    ]);
  });

  it('preserves explicit start numbers when an ordered list is split by unindented blocks', () => {
    const md = [
      '1. Første steg',
      '- Unindented bullet',
      '',
      '2. Andre steg',
      '',
      'Et avsnitt mellom.',
      '',
      '3. Tredje steg',
    ].join('\n');

    expect(parseBlocks(md)).toEqual([
      { kind: 'ol', start: 1, items: [{ text: 'Første steg' }] },
      { kind: 'ul', items: ['Unindented bullet'] },
      { kind: 'ol', start: 2, items: [{ text: 'Andre steg' }] },
      { kind: 'paragraph', text: 'Et avsnitt mellom.' },
      { kind: 'ol', start: 3, items: [{ text: 'Tredje steg' }] },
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

  it('renders only validated site-relative anchor hrefs and keeps unsafe URLs literal in DOM output', () => {
    interface FakeNode {
      tag?: string;
      text?: string;
      className?: string;
      href?: string;
      textContent?: string;
      children: FakeNode[];
      append: (...nodes: FakeNode[]) => void;
    }
    const makeNode = (tag?: string): FakeNode => {
      const node: FakeNode = {
        tag,
        children: [],
        append(...nodes: FakeNode[]) {
          this.children.push(...nodes);
        },
      };
      return node;
    };
    const origDocument = globalThis.document;
    globalThis.document = {
      createDocumentFragment: () => makeNode('#fragment'),
      createElement: (tag: string) => makeNode(tag),
      createTextNode: (text: string) => ({ text, children: [], append: () => {} }),
    } as unknown as Document;

    try {
      const frag = renderMarkdown(
        'Se [Frister](https://myntos.no/frister/?aar=2026#mva) og [xss](javascript:alert(1)) og [ekstern](https://evil.example/a).',
      ) as unknown as FakeNode;
      const anchors: FakeNode[] = [];
      const walk = (node: FakeNode): void => {
        if (node.tag === 'a') anchors.push(node);
        for (const child of node.children) walk(child);
      };
      walk(frag);
      expect(anchors).toHaveLength(1);
      expect(anchors[0]?.href).toBe('/frister/?aar=2026#mva');
      expect(anchors[0]?.textContent).toBe('Frister');
      expect(anchors[0]?.className).toBe('chat-inline-link');
    } finally {
      globalThis.document = origDocument;
    }
  });
});
