import { reportClientError } from '../clienterrors';
import { t } from '../i18n';
import { activeCompanyId } from '../tenant';
import type { Direction, DuplicateDocumentMatch } from './cashflow';
import {
  API_BASE_URL,
  ApiError,
  assertCompanyScope,
  companyInPath,
  json,
  messageFrom,
  request,
  withLanguageInit,
  WrongCompanyError,
} from './core';
import type { KiLevel } from './ki';


/** Where a proposed category came from. See /ki. */
/** Where one proposed field came from: the text of the bilag, or Løynd. */
/**
 * Where a proposed value came from.
 *
 * `beregnet` is neither of the other two: it is arithmetic on something read,
 * and the only thing that produces it is a foreign total multiplied by a
 * published Norges Bank rate. Shown differently because the user can check it
 * against a rate table, which is true of no other proposal.
 */
export type FieldSource = 'dokument' | 'ki' | 'beregnet';

/**
 * What an uploaded document appears to say, as form values.
 *
 * Everything is nullable: the backend proposes only what it actually found, so
 * a null means "we could not tell", never "zero" or "none". `sources` names the
 * fields that were proposed and where each one came from, which is what lets the
 * form mark them as read rather than typed, and a reading apart from a guess.
 */
export interface InvoiceSuggestion {
  direction: Direction;
  type_code: string | null;
  type_label: string | null;
  type_source: FieldSource | null;
  tax_code: string | null;
  occurred_on: string | null;
  gross_amount: string | null;
  vat_amount: string | null;
  description: string | null;
  party_id: number | null;
  counterparty_name: string | null;
  counterparty_orgnr: string | null;
  invoice_number: string | null;
  currency_code: string | null;
  /**
   * The total as the bilag prints it, when that is not in kroner.
   *
   * `gross_amount` is null in that case on purpose: the ledger is in kroner, and
   * what the account was charged is on the bank statement rather than on the
   * document. This is the number to show the user while they look it up.
   */
  foreign_amount: string | null;
  /**
   * Norges Bank's rate, and the day it is quoted for, when `gross_amount` was
   * worked out from `foreign_amount` instead of read off the page. Both are
   * shown next to the amount so the multiplication can be repeated by hand.
   */
  exchange_rate: string | null;
  rate_quoted_on: string | null;
  filled: string[];
  sources: Record<string, FieldSource>;
  warnings: string[];
  /** Whether a model was actually consulted. False when KI is off, unconfigured, or down. */
  ki_used: boolean;
  /**
   * The KI level that answered: lower than the one asked for when the company
   * had no plan or no tokens left (a warning then says why), null when no
   * model was asked.
   */
  ki_level?: KiLevel | null;
  /**
   * What the register still needs to know. Answered with `answerSuggestion`,
   * which comes back with a better proposal.
   */
  questions: SuggestionQuestion[];
  /**
   * Where the answers go: `answerSuggestion` continues from this reading
   * instead of reading the files again. Null when no model was asked, and then
   * the bilag is simply read again.
   */
  reading_id: string | null;
  /** One row per uploaded file, in upload order. */
  documents_read: DocumentRead[];
  /**
   * Whether anything besides the documents was put in front of the model: the
   * company's registered formål and aktivitet, and the sentence the user typed.
   */
  context_used: boolean;
  /**
   * True when the request was text-only (no files attached) and the model or
   * bookkeeping rules say a receipt or invoice is required before posting.
   */
  bilag_required?: boolean;
  /** Actionable explanation shown when `bilag_required` is true. */
  bilag_warning?: string | null;
  /** Active vouchers in this company whose bilag archive already holds an uploaded file. */
  duplicate_attachments?: DuplicateDocumentMatch[];
  /**
   * True when the direction pre-check disagreed with the direction the user
   * selected on the form, pausing before extraction and classification until
   * the user confirms whether this is income or an expense.
   */
  needs_direction_confirmation?: boolean;
  /** Direction detected by the model during the pre-check (`inn` or `ut`). */
  detected_direction?: Direction | null;
  /** Direction the user had selected when the mismatch was detected. */
  requested_direction?: Direction | null;
}

/** Something the documents did not settle. */
export interface SuggestionQuestion {
  text: string;
  /** The form field the answer would fill, when it maps to one. */
  field: string | null;
  /** True for the one question the model composed rather than the register. */
  asked_by_model: boolean;
  /**
   * Which question this is (`belop`, `innbetaling`, `kategori_tvil`,
   * `kategori`, `mva_satser`, `driftsmiddel`, or `ki` for the model's own).
   * Sent back with the answer; an answered key is not asked again.
   */
  key: string;
  /** The answers it can be given with one press. Empty for an open question. */
  options: SuggestionOption[];
}

/** One answer to a question, given with a press. */
export interface SuggestionOption {
  /** What the button says, and what is sent back as the answer. */
  label: string;
  /** The category this answer means, when it means one. */
  type_code: string | null;
  /** The VAT code this answer means, when it means one. */
  tax_code: string | null;
  /** The payment is several things: one line each, in a composite entry. */
  split: boolean;
}

/** What the person said to one question. */
export interface SuggestionAnswer {
  key: string | null;
  question: string;
  answer: string;
}

/** One uploaded file, and how much text came out of it. */
export interface DocumentRead {
  filename: string;
  content_type: string;
  /** Zero means nothing was read from this one: a blurred photo, a blank page. */
  chars: number;
}

/**
 * Read the uploaded bilag and get the entry form filled in. Stores nothing.
 *
 * Takes a list because a bilag is often not one file. A purchase from a private
 * seller on FINN is documented by the advert, the chat where the price was
 * agreed, the receipt and the line on the bank statement, and no one of the four
 * is the bilag; together they are. There is deliberately no limit on how many.
 *
 * `forklaring` is the sentence the user typed about the payment, for the bilag
 * the documents cannot settle on their own: three thousand kroner arriving from
 * a private account is a deposit from the owner, a repaid loan or a sale, and
 * the paperwork looks identical in all three cases. This request only shows it to
 * the model; it is the form's description field, so registering the payment is
 * what stores and posts it, as the bilagstekst.
 */
/**
 * Read a bilag and propose the entry, in one JSON answer.
 *
 * The register's own page uses `interpretDocumentStreaming` below, because the
 * wait is worth showing. This is the same proposal without the frames, kept
 * because the route is: a caller that only wants the answer should not have to
 * parse a stream to get it.
 */
export const interpretDocument = (
  companyId: number,
  files: File[],
  forklaring?: string,
  retning?: Direction,
  niva: KiLevel = 'free',
  bekreftetRetning = false,
): Promise<InvoiceSuggestion> => {
  const form = new FormData();
  for (const file of files) form.append('files', file);
  if (forklaring !== undefined && forklaring.trim() !== '') {
    form.append('forklaring', forklaring.trim());
  }
  if (retning !== undefined) form.append('retning', retning);
  if (bekreftetRetning) form.append('bekreftet_retning', 'true');
  form.append('niva', niva);
  return request<InvoiceSuggestion>(`/api/v1/companies/${companyId}/cashflow/forslag`, {
    method: 'POST',
    body: form,
  });
};

/**
 * Answer the questions on a proposal, and get the proposal again.
 *
 * Nothing is uploaded: the reading `reading_id` names is kept on the server for
 * ten minutes after its last use, and the model is asked a follow-up to the
 * conversation it already had about the bilag. `answers` is every answer given
 * on this bilag so far, not only the newest, so a reading that is gone can be
 * replaced by reading the files again and sending the same list. That is what
 * an `ApiError` with code `reading_not_found` asks for.
 *
 * `forklaring` is the description as it stands, sent only when it is the
 * person's own sentence, as for `interpretDocument`.
 */
export const answerSuggestion = (
  companyId: number,
  readingId: string,
  answers: SuggestionAnswer[],
  forklaring?: string,
  niva?: KiLevel,
  retning?: Direction,
): Promise<InvoiceSuggestion> =>
  json<InvoiceSuggestion>(
    `/api/v1/companies/${companyId}/cashflow/forslag/${encodeURIComponent(readingId)}/svar`,
    'POST',
    {
      answers,
      forklaring: forklaring !== undefined && forklaring.trim() !== '' ? forklaring.trim() : null,
      // Left out, the server answers at the level the bilag was first read at.
      niva: niva ?? null,
      ...(retning !== undefined ? { retning } : {}),
    },
  );

/** Live step progress reported by the streaming bilag reader. */
export interface InterpretStatus {
  fase: string;
  melding: string;
  steg?: number;
  totalt?: number;
}

/** What the streaming reader reports on its way to a proposal. */
export interface InterpretHandlers {
  /** Which files were read, and how much text came out of each. Arrives first. */
  onDocuments?: (documents: DocumentRead[]) => void;
  /**
   * Live step updates while reading, analysing images one by one (with optional
   * `steg`/`totalt` counts), checking direction, and filling fields.
   */
  onStatus?: (status: InterpretStatus) => void;
  /**
   * Something worth saying while the user waits: so far only that the bilag is
   * long and the model will take longer over it. At most once, before the
   * description starts.
   */
  onNotice?: (message: string) => void;
  /** The next piece of the description, as the model writes it. */
  onDescription?: (piece: string) => void;
  /**
   * Which way the money went, when the user has said so. It decides the
   * direction and narrows the categories, and the model is told it.
   */
  retning?: Direction;
  /** True once the user has explicitly confirmed direction on this draft. */
  bekreftetRetning?: boolean;
  /** The KI level chosen beside the description. `free` when left out. */
  niva?: KiLevel;
}

/**
 * The same proposal as `interpretDocument`, reported as it is worked out.
 *
 * Reading a bilag is not a uniform wait: a PDF's text layer is milliseconds,
 * and a photographed receipt is a vision model looking at a page. Nine
 * screenshots take about a minute and a half. Spending that on a spinner and
 * then filling the whole form at once is the worst arrangement of the same
 * time. So the file list arrives as soon as the text does, and the description
 * is typed out as it is written.
 *
 * Resolves with the finished suggestion, which is exactly what the plain route
 * returns; a caller that passes no handlers has simply chosen not to watch.
 * Anything the server can refuse it refuses before the stream opens, so a bad
 * upload is still an `ApiError` with a status rather than a frame.
 */
export const interpretDocumentStreaming = async (
  companyId: number,
  files: File[],
  forklaring: string | undefined,
  handlers: InterpretHandlers = {},
): Promise<InvoiceSuggestion> => {
  const path = `/api/v1/companies/${companyId}/cashflow/forslag/strom`;
  // The same guard the plain path applies, and for the same reason: a request
  // for the wrong company must not be sent, let alone have its answer painted.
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

  const form = new FormData();
  for (const file of files) form.append('files', file);
  if (forklaring !== undefined && forklaring.trim() !== '') {
    form.append('forklaring', forklaring.trim());
  }
  if (handlers.retning !== undefined) form.append('retning', handlers.retning);
  if (handlers.bekreftetRetning) form.append('bekreftet_retning', 'true');
  form.append('niva', handlers.niva ?? 'free');

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method: 'POST',
      credentials: 'include',
      ...withLanguageInit({ body: form }),
    });
  } catch {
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

  let suggestion: InvoiceSuggestion | null = null;
  let failure: string | null = null;
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  const handle = (frame: string): void => {
    let name = '';
    const data: string[] = [];
    for (const line of frame.split('\n')) {
      if (line.startsWith('event: ')) name = line.slice('event: '.length);
      // Only ever one data line per frame here, but the format allows several
      // and joining them with a newline is what the format says to do.
      else if (line.startsWith('data: ')) data.push(line.slice('data: '.length));
    }
    if (data.length === 0) return;
    let payload: unknown;
    try {
      payload = JSON.parse(data.join('\n'));
    } catch (error) {
      // A frame we cannot read costs nothing. The proposal arrives in the last
      // one, and that is the only frame anything depends on.
      reportClientError('sse_corrupt_frame', error);
      return;
    }
    if (name === 'dokumenter') handlers.onDocuments?.(payload as DocumentRead[]);
    else if (name === 'status') handlers.onStatus?.(payload as InterpretStatus);
    else if (name === 'advarsel') handlers.onNotice?.((payload as { melding: string }).melding);
    else if (name === 'beskrivelse') handlers.onDescription?.((payload as { tekst: string }).tekst);
    else if (name === 'forslag') suggestion = payload as InvoiceSuggestion;
    else if (name === 'feil') failure = (payload as { melding: string }).melding;
  };

  try {
    for (;;) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done }).replace(/\r\n/g, '\n');
      // Frames are separated by a blank line; a partial one stays in the buffer.
      let split = buffer.indexOf('\n\n');
      while (split !== -1) {
        handle(buffer.slice(0, split));
        buffer = buffer.slice(split + 2);
        split = buffer.indexOf('\n\n');
      }
      if (done) break;
    }
    if (buffer.trim() !== '') handle(buffer);
  } finally {
    reader.releaseLock();
  }

  if (failure !== null) throw new ApiError(500, failure, 'stream');
  if (suggestion === null) {
    // The stream ended without a proposal: the connection dropped, or the
    // server died mid-answer. Either way there is nothing to fill the form in
    // with, and saying so is better than leaving a half-painted form.
    throw new ApiError(
      0,
      t(
        'Lesingen ble avbrutt før forslaget var ferdig.',
        'Reading was interrupted before the suggestion finished.',
      ),
      'network',
    );
  }
  if (scope !== null) assertCompanyScope(scope, suggestion);
  return suggestion;
};
