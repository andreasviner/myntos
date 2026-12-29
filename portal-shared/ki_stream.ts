/**
 * Shared SSE stream client for private employee KI chat across
 * `ansatt.myntos.no` and `timelister.myntos.no`.
 */

import { ApiError, WrongCompanyError, type PortalTranslate } from './api_core';
import type { ClientErrorKind, ClientErrorReportOpts } from './clienterrors';

export interface EmployeeStreamStatus {
  fase: string;
  detalj?: string | null;
}

export interface EmployeeStreamCallbacks<TProposal = unknown, TTurn = unknown> {
  onStart?: () => void;
  onStatus?: (status: EmployeeStreamStatus) => void;
  onThinking?: (text: string) => void;
  onDelta?: (text: string) => void;
  onAction?: (proposal: TProposal) => void;
  onDone?: (turn: TTurn) => void;
  onError?: (message: string) => void;
}

export interface EmployeeChatStreamerDeps {
  apiBaseUrl: string;
  activeCompanyId: () => number | null;
  applyLanguageHeader: (headers?: HeadersInit) => HeadersInit | undefined;
  t: PortalTranslate;
  assertCompanyScope: (companyId: number, body: unknown) => void;
  messageFrom: (status: number, body: unknown) => string;
  reportClientError: (kind: ClientErrorKind, error?: unknown, opts?: ClientErrorReportOpts) => void;
}

function isAbortFailure(error: unknown, signal?: AbortSignal): boolean {
  if (signal?.aborted) return true;
  if (typeof DOMException !== 'undefined' && error instanceof DOMException && error.name === 'AbortError') {
    return true;
  }
  return error instanceof Error && error.name === 'AbortError';
}

export function createEmployeeChatStreamer<
  TLevel extends string,
  TProposal,
  TTurn,
>(deps: EmployeeChatStreamerDeps) {
  const {
    apiBaseUrl,
    activeCompanyId,
    applyLanguageHeader,
    t,
    assertCompanyScope,
    messageFrom,
    reportClientError,
  } = deps;

  return async function streamEmployeeChat(
    companyId: number,
    threadId: number,
    payload: { content: string; level: TLevel; surface: 'ansatt' | 'timelister' },
    callbacks: EmployeeStreamCallbacks<TProposal, TTurn>,
    signal?: AbortSignal,
  ): Promise<void> {
    if (!Number.isInteger(companyId) || companyId <= 0 || !Number.isInteger(threadId) || threadId <= 0) {
      throw new ApiError(0, t('Ugyldig samtale-ID.', 'Invalid conversation ID.'), 'invalid_id');
    }
    const active = activeCompanyId();
    if (active !== null && companyId !== active) {
      const err = new WrongCompanyError(
        t(
          'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
          'We blocked a request for a different company than the one you are viewing. Please reload the page.',
        ),
        active,
        companyId,
      );
      reportClientError('wrong_company', err);
      throw err;
    }

    let res: Response;
    try {
      res = await fetch(
        `${apiBaseUrl}/api/v1/companies/${companyId}/ansatt/ki/samtaler/${threadId}/meldinger/strom`,
        {
          method: 'POST',
          credentials: 'include',
          headers: applyLanguageHeader({ 'Content-Type': 'application/json' }),
          body: JSON.stringify(payload),
          signal,
        },
      );
    } catch (error) {
      if (isAbortFailure(error, signal)) throw error;
      throw new ApiError(
        0,
        t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
        'network',
      );
    }

    if (!res.ok) {
      let body: unknown = null;
      try {
        body = await res.json();
      } catch {
        body = null;
      }
      const code =
        typeof body === 'object' && body !== null && typeof (body as { code?: unknown }).code === 'string'
          ? (body as { code: string }).code
          : null;
      const err = new ApiError(res.status, messageFrom(res.status, body), code);
      if (res.status >= 500 && body === null) {
        reportClientError('api_unexpected_5xx', err);
      }
      throw err;
    }

    if (!res.body) {
      throw new ApiError(
        502,
        t('KI svarte ikke akkurat nå.', 'AI did not respond right now.'),
        'ki_stream_incomplete',
      );
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let sawDone = false;
    let sawError = false;

    const dispatch = (rawEvent: string) => {
      const lines = rawEvent.split('\n');
      let eventName = 'message';
      const dataParts: string[] = [];
      for (const ln of lines) {
        if (ln.startsWith('event:')) eventName = ln.slice(6).trim();
        else if (ln.startsWith('data:')) dataParts.push(ln.slice(5).trim());
      }
      if (dataParts.length === 0) return;
      const raw = dataParts.join('\n');
      let parsed: unknown;
      try {
        parsed = JSON.parse(raw);
      } catch (error) {
        reportClientError('sse_corrupt_frame', error);
        return;
      }
      const isRecord = (value: unknown): value is Record<string, unknown> =>
        typeof value === 'object' && value !== null;
      if (eventName === 'start') {
        callbacks.onStart?.();
      } else if (eventName === 'status' && isRecord(parsed)) {
        callbacks.onStatus?.({
          fase: typeof parsed.fase === 'string' ? parsed.fase : 'tenker',
          detalj: typeof parsed.detalj === 'string' ? parsed.detalj : null,
        });
      } else if (eventName === 'thinking' && isRecord(parsed) && typeof parsed.tekst === 'string') {
        callbacks.onThinking?.(parsed.tekst);
      } else if (eventName === 'delta' && isRecord(parsed) && typeof parsed.tekst === 'string') {
        callbacks.onDelta?.(parsed.tekst);
      } else if (eventName === 'forslag' && isRecord(parsed)) {
        assertCompanyScope(companyId, parsed);
        callbacks.onAction?.(parsed as TProposal);
      } else if (eventName === 'ferdig') {
        assertCompanyScope(companyId, parsed);
        if (isRecord(parsed) && 'thread' in parsed) {
          assertCompanyScope(companyId, parsed.thread);
        }
        sawDone = true;
        callbacks.onDone?.(parsed as TTurn);
      } else if (eventName === 'feil') {
        sawError = true;
        const rawMsg = isRecord(parsed) ? parsed.melding : undefined;
        callbacks.onError?.(
          typeof rawMsg === 'string' && rawMsg.trim() !== ''
            ? rawMsg
            : t('KI svarte ikke akkurat nå.', 'AI did not respond right now.'),
        );
      }
    };

    let streamDone = false;
    try {
      while (true) {
        let readResult: ReadableStreamReadResult<Uint8Array>;
        try {
          readResult = await reader.read();
        } catch (error) {
          if (isAbortFailure(error, signal)) throw error;
          throw new ApiError(
            0,
            t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
            'network',
          );
        }
        const { done, value } = readResult;
        // Normalize CRLF across chunk boundaries so a `\r\n\r\n` separator
        // split between two reads never merges two SSE frames.
        buffer = (buffer + decoder.decode(value ?? new Uint8Array(), { stream: !done })).replace(
          /\r\n/g,
          '\n',
        );
        if (done) {
          streamDone = true;
          buffer = buffer.replace(/\r/g, '\n');
        }
        let idx = buffer.indexOf('\n\n');
        while (idx !== -1) {
          const chunk = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);
          if (chunk.trim()) dispatch(chunk);
          idx = buffer.indexOf('\n\n');
        }
        if (done) break;
      }
      if (buffer.trim()) dispatch(buffer);
    } finally {
      if (!streamDone) {
        void reader.cancel().catch(() => undefined);
      }
      reader.releaseLock();
    }

    if (!sawDone && !sawError) {
      throw new ApiError(
        502,
        t(
          'Svaret ble avbrutt før det ble ferdig. Prøv igjen.',
          'The reply was interrupted before it finished. Please try again.',
        ),
        'ki_stream_incomplete',
      );
    }
  };
}
