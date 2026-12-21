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
import { activeCompanyId } from '../tenant';
import {
  API_BASE_URL,
  ApiError,
  assertCompanyScope,
  companyInPath,
  messageFrom,
  withLanguageInit,
  WrongCompanyError,
} from './core';
import type { DocumentRead, InvoiceSuggestion } from './bilag_ai';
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
  const scope = companyInPath(path);
  const active = activeCompanyId();
  if (scope !== null && active !== null && scope !== active) {
    const err = new WrongCompanyError(
      'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
      active,
      scope,
    );
    reportClientError('wrong_company', err);
    throw err;
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method: 'POST',
      credentials: 'include',
      ...withLanguageInit({ ...init, signal: handlers.signal }),
    });
  } catch (err) {
    if (handlers.signal?.aborted || (err instanceof DOMException && err.name === 'AbortError')) {
      throw err;
    }
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }

  if (!response.ok) {
    const text = await response.text();
    let body: unknown = null;
    try {
      body = text ? JSON.parse(text) : null;
    } catch {
      body = null;
    }
    const code =
      typeof body === 'object' && body !== null && typeof (body as { code?: unknown }).code === 'string'
        ? (body as { code: string }).code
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

  const resultEvents = options.resultEvents ?? ['forslag', 'ferdig'];
  let result: TResult | null = null;
  let failure: string | null = null;
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  const handleFrame = (frame: string): void => {
    let name = '';
    const data: string[] = [];
    for (const line of frame.split('\n')) {
      if (line.startsWith('event: ')) name = line.slice('event: '.length).trim();
      else if (line.startsWith('data: ')) data.push(line.slice('data: '.length));
    }
    if (data.length === 0) return;
    let payload: unknown;
    try {
      payload = JSON.parse(data.join('\n'));
    } catch (error) {
      reportClientError('sse_corrupt_frame', error);
      return;
    }
    if (name === 'status' && typeof payload === 'object' && payload !== null) {
      handlers.onStatus?.(payload as AiStreamStatusEvent);
    } else if (name === 'thinking' && typeof payload === 'object' && payload !== null) {
      const text = (payload as { tekst?: unknown }).tekst;
      if (typeof text === 'string' && text !== '') handlers.onThinking?.(text);
    } else if (name === 'dokumenter') {
      handlers.onDocuments?.(payload as DocumentRead[]);
    } else if (name === 'advarsel' && typeof payload === 'object' && payload !== null) {
      const msg = (payload as { melding?: unknown }).melding;
      if (typeof msg === 'string') handlers.onNotice?.(msg);
    } else if (name === 'beskrivelse' && typeof payload === 'object' && payload !== null) {
      const text = (payload as { tekst?: unknown }).tekst;
      if (typeof text === 'string') handlers.onDescription?.(text);
    } else if (resultEvents.includes(name)) {
      result = payload as TResult;
    } else if (name === 'feil' && typeof payload === 'object' && payload !== null) {
      const msg = (payload as { melding?: unknown }).melding;
      if (typeof msg === 'string') failure = msg;
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value ?? new Uint8Array(), { stream: !done }).replace(/\r\n/g, '\n');
      let boundary = buffer.indexOf('\n\n');
      while (boundary !== -1) {
        const frame = buffer.slice(0, boundary).trim();
        buffer = buffer.slice(boundary + 2);
        if (frame !== '') handleFrame(frame);
        boundary = buffer.indexOf('\n\n');
      }
      if (done) {
        if (buffer.trim() !== '') handleFrame(buffer.trim());
        break;
      }
    }
  } finally {
    reader.releaseLock();
  }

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
    answers: { question: string; answer: string; key: string | null }[];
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
