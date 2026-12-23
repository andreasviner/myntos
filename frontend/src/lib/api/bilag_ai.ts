import { reportClientError } from '../clienterrors';
import { t } from '../i18n';
import { activeCompanyId } from '../tenant';
import type { Direction, DuplicateDocumentMatch } from './cashflow';
import {
  API_BASE_URL,
  ApiError,
  assertCompanyScope,
  companyInPath,
  messageFrom,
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
export type FieldSource = 'dokument' | 'ki' | 'beregnet' | 'bank';

export type NoteSeverity = 'info' | 'warn' | 'danger' | 'ok';

export interface SuggestionNote {
  code: string;
  severity: NoteSeverity;
  title: string;
  body: string;
  link_href?: string | null;
  link_label?: string | null;
}

export interface BankMatchInfo {
  bank_line_id: number;
  booking_date: string;
  amount: string;
  remittance?: string | null;
  counterparty_name?: string | null;
  matched_by?: string;
}

/** One proposed line of a composite voucher (`POST .../cashflow/sammensatt`). */
export interface SuggestedCompositeLine {
  type_code: string;
  type_label?: string | null;
  gross_amount: string;
  tax_code?: string | null;
  description?: string | null;
  account_number?: string | null;
}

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
  /** Optional NS 4102 account override when settled to a specific account in the chart. */
  account_number?: string | null;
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
  /** Structured AI findings (severity, title, concise body, optional help link). */
  notes?: SuggestionNote[];
  /** Matched unreconciled NOK bank transaction from PSD2 / imported statements. */
  bank_match?: BankMatchInfo | null;
  /** True when synced bank lines were checked while resolving foreign currency. */
  psd2_checked?: boolean;
  /** Whether a model was actually consulted. False when KI is off, unconfigured, or down. */
  ki_used: boolean;
  /**
   * The KI level that answered: lower than the one asked for when the company
   * had no plan or no tokens left (a warning then says why), null when no
   * model was asked.
   */
  ki_level?: KiLevel | null;
  /**
   * What the register still needs to know. Answered with `answerSuggestionStreaming`,
   * which comes back with a better proposal.
   */
  questions: SuggestionQuestion[];
  /**
   * Where the answers go: `answerSuggestionStreaming` continues from this reading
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
  /**
   * Proposed lines when the document represents one composite voucher
   * (`POST .../cashflow/sammensatt`, 2+ lines such as import VAT + freight or
   * a mixed-rate receipt).
   */
  suggested_lines?: SuggestedCompositeLine[];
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
  /** Deterministic action identifier (e.g. `'add_pages'`, `'restore_import_split'`). */
  action?: string | null;
  /** Specific NS 4102 account override within the category's account type. */
  account_number?: string | null;
  /** True when picking this option collapses a composite split back to one line. */
  collapse_composite?: boolean;
  /** Safe site-relative path (e.g. `'/leverandorfaktura/'` or `'/reise/'`) to navigate to. */
  navigate_href?: string | null;
}

/** What the person said to one question. */
export interface SuggestionAnswer {
  key: string | null;
  question: string;
  answer: string;
  /** Action identifier from the chosen `SuggestionOption`, when present. */
  action?: string | null;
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
/** Live step progress reported by the streaming bilag reader. */
export interface InterpretStatus {
  fase: string;
  melding: string;
  detalj?: string;
  leser_regnskapet?: boolean;
  ferdigheter?: string[];
  steg?: number;
  totalt?: number;
}

/** What the streaming reader reports on its way to a proposal. */
export interface InterpretHandlers {
  /** Which files were read, and how much text came out of each. Arrives first. */
  onDocuments?: (documents: DocumentRead[]) => void;
  /**
   * Live step updates while reading, analysing images one by one (with optional
   * `steg`/`totalt` counts), checking direction, bank lines, VAT rules, and filling fields.
   */
  onStatus?: (status: InterpretStatus) => void;
  /** Live model reasoning chunks streamed by Smart / Ultra models. */
  onThinking?: (piece: string) => void;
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
 * Read a bilag and stream progress updates as the proposal is worked out.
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
    else if (name === 'status' && typeof payload === 'object' && payload !== null) {
      const rec = payload as Partial<InterpretStatus>;
      handlers.onStatus?.({
        ...rec,
        fase: typeof rec.fase === 'string' ? rec.fase : 'tenker',
        melding:
          typeof rec.melding === 'string'
            ? rec.melding
            : typeof rec.detalj === 'string'
              ? rec.detalj
              : '',
      });
    } else if (name === 'thinking' && typeof payload === 'object' && payload !== null) {
      const text = (payload as { tekst?: unknown }).tekst;
      if (typeof text === 'string' && text !== '') handlers.onThinking?.(text);
    } else if (name === 'advarsel') handlers.onNotice?.((payload as { melding: string }).melding);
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
