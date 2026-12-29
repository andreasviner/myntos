import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Chart, Company } from './api';
import { streamAiEndpoint } from './api/ai_stream';
import { streamRouteKiIntent } from './api/ki';
import { streamKiChatMessage } from './api/ki_chat_analyse';
import { readSuggestionPrompt } from './ki_chat_page';
import { clearActiveCompany, setActiveCompany } from './tenant';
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

  it('reads the visible translated suggestion chip text rather than stale Norwegian attributes', () => {
    const translatedChip = {
      textContent: '  Can you show a chart of revenue and expenses by month this year?  ',
    };
    expect(readSuggestionPrompt(translatedChip)).toBe(
      'Can you show a chart of revenue and expenses by month this year?',
    );
    const restoredChip = {
      textContent: 'Kan du vise en graf over inntekter og kostnader per måned i år?',
    };
    expect(readSuggestionPrompt(restoredChip)).toBe(
      'Kan du vise en graf over inntekter og kostnader per måned i år?',
    );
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

  it('normalizes bare CR and Unicode line separators in parseBlocks without stalling', () => {
    const md = '## Overskrift\rAvsnitt\u2028- Punkt 1\r- Punkt 2\u20291. Steg 1\r2. Steg 2';
    expect(parseBlocks(md)).toEqual([
      { kind: 'heading', level: 2, text: 'Overskrift' },
      { kind: 'paragraph', text: 'Avsnitt' },
      { kind: 'ul', items: ['Punkt 1', 'Punkt 2'] },
      { kind: 'ol', start: 1, items: [{ text: 'Steg 1' }, { text: 'Steg 2' }] },
    ]);
  });
});

describe('KI SSE stream framing, cancellation, and payload guards', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function chunkedSseResponse(chunks: string[], onCancel?: () => void): Response {
    const encoder = new TextEncoder();
    let idx = 0;
    const body = new ReadableStream<Uint8Array>({
      pull(controller) {
        if (idx < chunks.length) {
          controller.enqueue(encoder.encode(chunks[idx]!));
          idx += 1;
        } else {
          controller.close();
        }
      },
      cancel() {
        onCancel?.();
      },
    });
    return new Response(body, {
      status: 200,
      headers: { 'Content-Type': 'text/event-stream' },
    });
  }

  it('parses SSE frames when CRLF boundaries are split across read chunks', async () => {
    const statuses: string[] = [];
    const thoughts: string[] = [];
    // Split `\r\n\r\n` in both `\r` + `\n\r\n` and `\r\n\r` + `\n` positions.
    const chunks = [
      'event: status\r\ndata: {"fase":"tenker","melding":"A"}\r',
      '\n\r\nevent:thinking\r\ndata:{"tekst":"Tankerekke"}\r\n\r',
      '\nevent: forslag\r\ndata: {"ok":true}\r\n\r\n',
    ];
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => chunkedSseResponse(chunks)),
    );

    const result = await streamAiEndpoint<{ ok: boolean }>(
      '/api/v1/companies/12/faktura/forslag/strom',
      { body: '{}' },
      {
        onStatus: (s) => statuses.push(s.melding ?? ''),
        onThinking: (t) => thoughts.push(t),
      },
    );

    expect(statuses).toEqual(['A']);
    expect(thoughts).toEqual(['Tankerekke']);
    expect(result).toEqual({ ok: true });
  });

  it('cancels the underlying stream reader when exiting early on abort or handler error', async () => {
    const cancelled = vi.fn();
    const encoder = new TextEncoder();
    let pullCount = 0;
    const body = new ReadableStream<Uint8Array>({
      pull(controller) {
        pullCount += 1;
        if (pullCount === 1) {
          controller.enqueue(
            encoder.encode('event: status\ndata: {"fase":"tenker"}\n\n'),
          );
        }
      },
      cancel() {
        cancelled();
      },
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(body, {
            status: 200,
            headers: { 'Content-Type': 'text/event-stream' },
          }),
      ),
    );

    await expect(
      streamAiEndpoint('/api/v1/companies/12/faktura/forslag/strom', { body: '{}' }, {
        onStatus: () => {
          throw new Error('stop_early');
        },
      }),
    ).rejects.toThrow('stop_early');

    expect(cancelled).toHaveBeenCalledTimes(1);
  });

  it('ignores malformed null/non-string SSE frames in streamRouteKiIntent and streamKiChatMessage', async () => {
    const deltas: string[] = [];
    const routeSse = [
      'event: delta\ndata: null\n\n',
      'event: delta\ndata: {}\n\n',
      'event: delta\ndata: {"tekst":"Hei"}\n\n',
      'event: ferdig\ndata: {"kind":"inline_answer","href":"/ki/","label":"KI","summary":"ok","ki_used":true,"prompt":null,"answer":"Hei","links":[],"ki_level":"free","notices":[],"tilbud":null,"kontantstrom":null,"manuelt_bilag":null}\n\n',
    ];
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => chunkedSseResponse(routeSse)),
    );

    const decision = await streamRouteKiIntent(12, 'Hei', 'free', {
      onDelta: (piece) => deltas.push(piece),
    });
    expect(deltas).toEqual(['Hei']);
    expect(decision.answer).toBe('Hei');

    // Empty feil payload falls back to a readable localized error instead of undefined.
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => chunkedSseResponse(['event: feil\ndata: {}\n\n'])),
    );
    await expect(streamKiChatMessage(12, 4, 'Hei', 'free')).rejects.toThrow(
      'KI svarte ikke akkurat nå.',
    );
  });

  it('rejects protocol-relative stream paths before calling fetch', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    await expect(streamAiEndpoint('//evil.example/api', {})).rejects.toThrow(
      'Ugyldig forespørselsadresse.',
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('aborts mid-stream and cancels the reader if the active company switches via setActiveCompany', async () => {
    setActiveCompany({
      id: 12,
      name: 'Selskap A',
      orgnr: '123456789',
      verified: true,
    } as unknown as Company);

    const cancelled = vi.fn();
    const seenStatuses: string[] = [];
    const encoder = new TextEncoder();
    let pullCount = 0;
    const streamBody = new ReadableStream<Uint8Array>({
      pull(controller) {
        pullCount += 1;
        if (pullCount === 1) {
          controller.enqueue(
            encoder.encode('event: status\ndata: {"fase":"tenker","melding":"Start"}\n\n'),
          );
        } else if (pullCount === 2) {
          controller.enqueue(encoder.encode('event: forslag\ndata: {"ok":true}\n\n'));
        }
      },
      cancel() {
        cancelled();
      },
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(streamBody, {
            status: 200,
            headers: { 'Content-Type': 'text/event-stream' },
          }),
      ),
    );

    try {
      await expect(
        streamAiEndpoint(
          '/api/v1/companies/12/faktura/forslag/strom',
          { body: '{}' },
          {
            onStatus: (s) => {
              seenStatuses.push(s.melding ?? '');
              setActiveCompany({
                id: 99,
                name: 'Selskap B',
                orgnr: '987654321',
                verified: true,
              } as unknown as Company);
            },
          },
        ),
      ).rejects.toMatchObject({ name: 'WrongCompanyError', code: 'wrong-company' });

      expect(seenStatuses).toEqual(['Start']);
      expect(cancelled).toHaveBeenCalledTimes(1);
    } finally {
      clearActiveCompany();
    }
  });

  it('stops dispatching remaining buffered frames in a chunk once aborted and handles bare CR + null feil', async () => {
    const controller = new AbortController();
    const seen: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        chunkedSseResponse([
          'event: status\rdata: {"fase":"tenker","melding":"One"}\r\revent: status\rdata: {"fase":"tenker","melding":"Two"}\r\r',
        ]),
      ),
    );

    await expect(
      streamAiEndpoint(
        '/api/v1/companies/12/faktura/forslag/strom',
        { body: '{}' },
        {
          signal: controller.signal,
          onStatus: (s) => {
            seen.push(s.melding ?? '');
            controller.abort();
          },
        },
      ),
    ).rejects.toMatchObject({ name: 'AbortError' });
    expect(seen).toEqual(['One']);

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => chunkedSseResponse(['event: feil\ndata: null\n\n'])),
    );
    await expect(
      streamAiEndpoint('/api/v1/companies/12/faktura/forslag/strom', { body: '{}' }),
    ).rejects.toMatchObject({ code: 'ai_stream_error' });
  });
});
