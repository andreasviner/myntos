/**
 * Regression tests for `interpretDocumentStreaming` (`lib/api/bilag_ai.ts`)
 * reusing the shared SSE transport (`streamSsePost`):
 * - CRLF frame boundaries split across read chunks (`\r\n\r` + `\n`)
 * - `reader.cancel()` called on early exit/error
 * - Null/malformed SSE payload fields handled safely without crashing
 * - Company-scope wall enforced on `dokumenter` as well as `forslag`
 * - Colon-without-space SSE lines (`event:forslag` / `data:{...}`)
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

function fakeStorage(initial: Record<string, string> = {}) {
  const items = new Map(Object.entries(initial));
  return {
    getItem: (key: string) => items.get(key) ?? null,
    setItem: (key: string, value: string) => void items.set(key, value),
    removeItem: (key: string) => void items.delete(key),
    clear: () => items.clear(),
    key: (index: number) => [...items.keys()][index] ?? null,
    get length() {
      return items.size;
    },
  };
}

function makeStreamResponse(
  chunks: string[],
  onCancel?: () => void,
): Response {
  const encoder = new TextEncoder();
  let index = 0;
  const stream = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (index < chunks.length) {
        controller.enqueue(encoder.encode(chunks[index++]!));
      } else {
        controller.close();
      }
    },
    cancel() {
      onCancel?.();
    },
  });
  return new Response(stream, {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  });
}

async function setupStreamApi(chunks: string[], onCancel?: () => void) {
  const fetchMock = vi.fn(async () => makeStreamResponse(chunks, onCancel));
  vi.stubGlobal('window', {
    localStorage: fakeStorage({
      'myntos.company': JSON.stringify({ id: 12, name: 'Test AS', verified: true }),
    }),
  });
  vi.stubGlobal('fetch', fetchMock);
  vi.resetModules();
  const api = await import('./api');
  return { api, fetchMock };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('interpretDocumentStreaming SSE hardening', () => {
  it('parses CRLF boundaries split across read chunks without merging frames', async () => {
    const { api } = await setupStreamApi([
      'event: beskrivelse\r\ndata: {"tekst":"Del 1"}\r\n\r',
      '\nevent:beskrivelse\r\ndata:{"tekst":" del 2"}\r\n\r\n',
      'event:forslag\r\ndata:{"company_id":12,"description":"Del 1 del 2"}\r\n\r\n',
    ]);

    const pieces: string[] = [];
    const suggestion = await api.interpretDocumentStreaming(12, [], undefined, {
      onDescription: (piece) => void pieces.push(piece),
    });

    expect(pieces).toEqual(['Del 1', ' del 2']);
    expect(suggestion.description).toBe('Del 1 del 2');
  });

  it('ignores null or wrongly-typed SSE payload fields instead of throwing TypeError', async () => {
    const { api } = await setupStreamApi([
      'event: dokumenter\ndata: "not-an-array"\n\n',
      'event: advarsel\ndata: null\n\n',
      'event: beskrivelse\ndata: {"tekst": 123}\n\n',
      'event: thinking\ndata: null\n\n',
      'event: status\ndata: {"detalj":"Leser PDF"}\n\n',
      'event: forslag\ndata: {"company_id":12,"description":"OK"}\n\n',
    ]);

    const notices: string[] = [];
    const descriptions: string[] = [];
    const statuses: Array<{ fase: string; melding: string }> = [];
    const docs: unknown[] = [];

    const suggestion = await api.interpretDocumentStreaming(12, [], undefined, {
      onDocuments: (d) => void docs.push(...d),
      onNotice: (m) => void notices.push(m),
      onDescription: (d) => void descriptions.push(d),
      onStatus: (s) => void statuses.push({ fase: s.fase, melding: s.melding }),
    });

    expect(docs).toEqual([]);
    expect(notices).toEqual([]);
    expect(descriptions).toEqual([]);
    expect(statuses).toEqual([{ fase: 'tenker', melding: 'Leser PDF' }]);
    expect(suggestion.description).toBe('OK');
  });

  it('enforces company scope on dokumenter frames and cancels the reader on early exit', async () => {
    let cancelled = false;
    const { api } = await setupStreamApi(
      [
        'event: dokumenter\ndata: [{"company_id":99,"filename":"leaked.pdf","content_type":"application/pdf","chars":10}]\n\n',
        'event: forslag\ndata: {"company_id":12,"description":"Never reached"}\n\n',
      ],
      () => {
        cancelled = true;
      },
    );

    await expect(api.interpretDocumentStreaming(12, [], undefined)).rejects.toBeInstanceOf(
      api.WrongCompanyError,
    );
    expect(cancelled).toBe(true);
  });

  it('falls back to a safe error message when a feil frame omits melding', async () => {
    const { api } = await setupStreamApi([
      'event: feil\ndata: {}\n\n',
    ]);

    await expect(api.interpretDocumentStreaming(12, [], undefined)).rejects.toMatchObject({
      status: 500,
      code: 'stream',
    });
  });
});
