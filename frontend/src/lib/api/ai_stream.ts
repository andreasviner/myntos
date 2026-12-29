/**
 * Shared SSE client for streaming AI proposal endpoints across Myntos
 * (`/innkommende/`, `/kontantstrom/`, `/bank/`, `/faktura/`, `/tilbud/`,
 * and `/faktura/#faste`).
 *
 * One reusable transport handles company-scope guards, `Accept-Language` /
 * `X-Myntos-Language` headers, pre-stream HTTP errors (`ApiError`), and
 * live `status` / `thinking` / `dokumenter` / `beskrivelse` / `advarsel` /
 * `forslag` / `feil` SSE frames so every AI surface gets real-time thinking
 * without duplicating stream-parsing code.
 */

import { reportClientError } from '../clienterrors';
import { t } from '../i18n';
import {
  API_BASE_URL,
  ApiError,
  assertActiveCompany,
  assertCompanyScope,
  companyInPath,
  messageFrom,
  withLanguageInit,
} from './core';
import type { DocumentRead, InvoiceSuggestion, SuggestionAnswer } from './bilag_ai';
import type { FakturaDraft } from './faktura';
import type { RecurringFakturaDraft } from './faktura_recurring';
import type { KiChatAttachmentInput, KiLevel } from './ki';

export interface AiStreamStatusEvent {
  fase: string;
  melding?: string;
  detalj?: string;
  leser_regnskapet?: boolean;
  ferdigheter?: string[];
  steg?: number;
  totalt?: number;
}

export interface AiStreamHandlers {
  onStatus?: (status: AiStreamStatusEvent) => void;
  onThinking?: (piece: string) => void;
  onDocuments?: (documents: DocumentRead[]) => void;
  onNotice?: (message: string) => void;
  onDescription?: (piece: string) => void;
  signal?: AbortSignal;
}

const PATH_CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]/;

function isAbortError(error: unknown, signal?: AbortSignal): boolean {
  if (signal?.aborted) return true;
  if (typeof DOMException !== 'undefined' && error instanceof DOMException && error.name === 'AbortError') {
    return true;
  }
  return error instanceof Error && error.name === 'AbortError';
}

function createAbortError(signal?: AbortSignal): unknown {
  if (signal?.reason !== undefined) return signal.reason;
  if (typeof DOMException !== 'undefined') return new DOMException('Aborted', 'AbortError');
  const err = new Error('Aborted');
  err.name = 'AbortError';
  return err;
}

function assertSafeStreamPath(path: string): void {
  if (
    !path.startsWith('/') ||
    path.startsWith('//') ||
    path.includes('\\') ||
    PATH_CONTROL_CHARS_RE.test(path)
  ) {
    throw new ApiError(
      0,
      t('Ugyldig forespørselsadresse.', 'Invalid request path.'),
      'invalid_path',
    );
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

/**
 * Low-level POST SSE transport shared by all Myntos KI streaming endpoints.
 *
 * Enforces active-company scope and relative-path safety before sending,
 * normalizes CRLF across chunk boundaries so split `\r\n\r\n` separators never
 * merge two frames, cancels the reader on early exit/abort, and parses JSON
 * event payloads safely. Returns the scoped company ID from `path`, if any.
 */
export async function streamSsePost(
  path: string,
  init: RequestInit,
  onEvent: (event: string, payload: unknown, scope: number | null) => void,
  signal?: AbortSignal,
): Promise<number | null> {
  const scope = companyInPath(path);
  if (scope !== null) assertActiveCompany(scope);
  assertSafeStreamPath(path);

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method: 'POST',
      credentials: 'include',
      ...withLanguageInit({ ...init, signal }),
    });
  } catch (err) {
    if (isAbortError(err, signal)) throw err;
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }

  if (!response.ok) {
    let text = '';
    try {
      text = await response.text();
    } catch (err) {
      if (isAbortError(err, signal)) throw err;
      throw new ApiError(
        0,
        t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
        'network',
      );
    }
    let body: unknown = null;
    try {
      body = text ? JSON.parse(text) : null;
    } catch {
      body = null;
    }
    const code =
      isRecord(body) && typeof body.code === 'string'
        ? body.code
        : null;
    const err = new ApiError(response.status, messageFrom(response.status, body), code);
    if (response.status >= 500 && body === null) {
      reportClientError('api_unexpected_5xx', err);
    }
    throw err;
  }

  if (response.body === null) {
    throw new ApiError(
      0,
      t('Fikk ikke lest svaret fra serveren.', 'Could not read the response from the server.'),
      'network',
    );
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let streamDone = false;

  const dispatchFrame = (frame: string): void => {
    if (signal?.aborted) throw createAbortError(signal);
    if (scope !== null) assertActiveCompany(scope);
    let name = '';
    const data: string[] = [];
    for (const line of frame.split('\n')) {
      if (line.startsWith('event:')) {
        name = line.slice('event:'.length).trim();
      } else if (line.startsWith('data:')) {
        const raw = line.slice('data:'.length);
        data.push(raw.startsWith(' ') ? raw.slice(1) : raw);
      }
    }
    if (data.length === 0) return;
    let payload: unknown;
    try {
      payload = JSON.parse(data.join('\n'));
    } catch (error) {
      reportClientError('sse_corrupt_frame', error);
      return;
    }
    onEvent(name, payload, scope);
  };

  try {
    while (true) {
      if (signal?.aborted) throw createAbortError(signal);
      let readResult: ReadableStreamReadResult<Uint8Array>;
      try {
        readResult = await reader.read();
      } catch (err) {
        if (isAbortError(err, signal)) throw err;
        throw new ApiError(
          0,
          t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
          'network',
        );
      }
      const { value, done } = readResult;
      // Normalize CRLF and bare CR (keeping a trailing CR until the next chunk
      // so a `\r\n` pair split across read boundaries never double-breaks).
      buffer = (buffer + decoder.decode(value ?? new Uint8Array(), { stream: !done }))
        .replace(/\r\n/g, '\n')
        .replace(/\r(?!$)/g, '\n');
      if (done) {
        streamDone = true;
        buffer = buffer.replace(/\r/g, '\n');
      }
      let boundary = buffer.indexOf('\n\n');
      while (boundary !== -1) {
        if (signal?.aborted) throw createAbortError(signal);
        const frame = buffer.slice(0, boundary).trim();
        buffer = buffer.slice(boundary + 2);
        if (frame !== '') dispatchFrame(frame);
        boundary = buffer.indexOf('\n\n');
      }
      if (done) {
        if (signal?.aborted) throw createAbortError(signal);
        if (buffer.trim() !== '') dispatchFrame(buffer.trim());
        break;
      }
    }
  } finally {
    if (!streamDone) {
      void reader.cancel().catch(() => undefined);
    }
    reader.releaseLock();
  }

  if (scope !== null) assertActiveCompany(scope);
  return scope;
}

/**
 * POST to a Myntos KI SSE endpoint and resolve with its final `forslag`
 * (or `ferdig`) JSON payload while forwarding live `status` and `thinking`
 * events to `handlers`.
 */
export async function streamAiEndpoint<TResult>(
  path: string,
  init: RequestInit,
  handlers: AiStreamHandlers = {},
  options: { resultEvents?: readonly string[] } = {},
): Promise<TResult> {
  const resultEvents = options.resultEvents ?? ['forslag', 'ferdig'];
  let result: TResult | null = null;
  let failure: string | null = null;

  const scope = await streamSsePost(
    path,
    init,
    (name, payload, companyScope) => {
      if (name === 'status' && isRecord(payload)) {
        handlers.onStatus?.(payload as unknown as AiStreamStatusEvent);
      } else if (name === 'thinking' && isRecord(payload)) {
        const text = payload.tekst;
        if (typeof text === 'string' && text !== '') handlers.onThinking?.(text);
      } else if (name === 'dokumenter' && Array.isArray(payload)) {
        if (companyScope !== null) assertCompanyScope(companyScope, payload);
        handlers.onDocuments?.(payload as DocumentRead[]);
      } else if (name === 'advarsel' && isRecord(payload)) {
        const msg = payload.melding;
        if (typeof msg === 'string') handlers.onNotice?.(msg);
      } else if (name === 'beskrivelse' && isRecord(payload)) {
        const text = payload.tekst;
        if (typeof text === 'string') handlers.onDescription?.(text);
      } else if (resultEvents.includes(name)) {
        result = payload as TResult;
      } else if (name === 'feil') {
        const msg = isRecord(payload) ? payload.melding : undefined;
        failure =
          typeof msg === 'string' && msg.trim() !== ''
            ? msg
            : t('KI svarte ikke akkurat nå.', 'AI did not respond right now.');
      }
    },
    handlers.signal,
  );

  if (failure !== null) throw new ApiError(502, failure, 'ai_stream_error');
  if (result === null) {
    throw new ApiError(
      0,
      t(
        'Strømmen ble avbrutt før forslaget var ferdig. Prøv igjen.',
        'The stream was interrupted before the proposal finished. Try again.',
      ),
      'stream_interrupted',
    );
  }
  if (scope !== null) assertCompanyScope(scope, result);
  return result;
}

/** Stream live KI analysis of a Mottatt email document (steps + reasoning + proposal). */
export function analyzeIncomingMailStreaming(
  companyId: number,
  mailId: number,
  niva: KiLevel = 'free',
  handlers: AiStreamHandlers = {},
): Promise<InvoiceSuggestion> {
  return streamAiEndpoint<InvoiceSuggestion>(
    `/api/v1/companies/${companyId}/mottak/epost/${mailId}/analyser/strom`,
    {
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ niva }),
    },
    handlers,
  );
}

/** Stream follow-up question answers on an active cash-flow reading. */
export function answerSuggestionStreaming(
  companyId: number,
  readingId: string,
  payload: {
    answers: SuggestionAnswer[];
    forklaring?: string;
    niva?: KiLevel;
    retning?: 'inn' | 'ut';
  },
  handlers: AiStreamHandlers = {},
): Promise<InvoiceSuggestion> {
  return streamAiEndpoint<InvoiceSuggestion>(
    `/api/v1/companies/${companyId}/cashflow/forslag/${encodeURIComponent(readingId)}/svar/strom`,
    {
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    handlers,
  );
}

/** Stream live invoice/quote draft prefill with real customer/Brreg/reasoning steps. */
export function draftFakturaStreaming(
  companyId: number,
  text: string,
  level: KiLevel = 'free',
  handlers: AiStreamHandlers = {},
  attachments?: readonly KiChatAttachmentInput[],
): Promise<FakturaDraft> {
  return streamAiEndpoint<FakturaDraft>(
    `/api/v1/companies/${companyId}/faktura/forslag/strom`,
    {
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text,
        level,
        ...(attachments && attachments.length > 0 ? { attachments } : {}),
      }),
    },
    handlers,
  );
}

/** Stream live recurring-invoice setup prefill. */
export function draftRecurringFakturaStreaming(
  companyId: number,
  text: string,
  level: KiLevel = 'free',
  handlers: AiStreamHandlers = {},
  attachments?: readonly KiChatAttachmentInput[],
): Promise<RecurringFakturaDraft> {
  return streamAiEndpoint<RecurringFakturaDraft>(
    `/api/v1/companies/${companyId}/faste-fakturaer/forslag/strom`,
    {
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text,
        level,
        ...(attachments && attachments.length > 0 ? { attachments } : {}),
      }),
    },
    handlers,
  );
}
