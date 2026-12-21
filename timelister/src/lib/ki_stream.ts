/**
 * SSE stream client for private employee KI chat on timelister.myntos.no.
 */

import type { EmployeeChatTurnResponse, KiLevel, ProposedTimerAction } from './api';
import {
  API_BASE_URL,
  ApiError,
  WrongCompanyError,
  assertCompanyScope,
  messageFrom,
} from './api_core';
import { reportClientError } from './clienterrors';
import { applyLanguageHeader, t } from './i18n';
import { activeCompanyId } from './tenant';

export interface EmployeeStreamStatus {
  fase: string;
  detalj?: string | null;
}

export interface EmployeeStreamCallbacks {
  onStart?: () => void;
  onStatus?: (status: EmployeeStreamStatus) => void;
  onThinking?: (text: string) => void;
  onDelta?: (text: string) => void;
  onAction?: (proposal: ProposedTimerAction) => void;
  onDone?: (turn: EmployeeChatTurnResponse) => void;
  onError?: (message: string) => void;
}

export async function streamEmployeeChat(
  companyId: number,
  threadId: number,
  payload: { content: string; level: KiLevel; surface: 'timelister' | 'ansatt' },
  callbacks: EmployeeStreamCallbacks,
  signal?: AbortSignal,
): Promise<void> {
  const active = activeCompanyId();
  if (active !== null && companyId !== active) {
    const err = new WrongCompanyError(
      t(
        'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
        'We stopped a request for a different company than the one you are viewing. Reload the page.',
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
      `${API_BASE_URL}/api/v1/companies/${companyId}/ansatt/ki/samtaler/${threadId}/meldinger/strom`,
      {
        method: 'POST',
        credentials: 'include',
        headers: applyLanguageHeader({ 'Content-Type': 'application/json' }),
        body: JSON.stringify(payload),
        signal,
      },
    );
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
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
    if (eventName === 'start') {
      callbacks.onStart?.();
    } else if (eventName === 'status' && typeof parsed === 'object' && parsed !== null) {
      const rec = parsed as { fase?: unknown; detalj?: unknown };
      callbacks.onStatus?.({
        fase: typeof rec.fase === 'string' ? rec.fase : 'tenker',
        detalj: typeof rec.detalj === 'string' ? rec.detalj : null,
      });
    } else if (eventName === 'thinking' && typeof (parsed as { tekst?: unknown }).tekst === 'string') {
      callbacks.onThinking?.((parsed as { tekst: string }).tekst);
    } else if (eventName === 'delta' && typeof (parsed as { tekst?: unknown }).tekst === 'string') {
      callbacks.onDelta?.((parsed as { tekst: string }).tekst);
    } else if (eventName === 'forslag') {
      callbacks.onAction?.(parsed as ProposedTimerAction);
    } else if (eventName === 'ferdig') {
      assertCompanyScope(companyId, parsed);
      if (typeof parsed === 'object' && parsed !== null && 'thread' in parsed) {
        assertCompanyScope(companyId, (parsed as { thread?: unknown }).thread);
      }
      sawDone = true;
      callbacks.onDone?.(parsed as EmployeeChatTurnResponse);
    } else if (eventName === 'feil') {
      sawError = true;
      callbacks.onError?.(
        String(
          (parsed as { melding?: unknown }).melding ??
            t('KI svarte ikke akkurat nå.', 'AI did not respond right now.'),
        ),
      );
    }
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done }).replace(/\r\n/g, '\n');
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
}
