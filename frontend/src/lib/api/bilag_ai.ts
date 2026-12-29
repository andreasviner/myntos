import { t } from '../i18n';
import { streamSsePost } from './ai_stream';
import type { Direction, DuplicateDocumentMatch } from './cashflow';
import { ApiError, assertCompanyScope } from './core';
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
export type FieldSource = 'dokument' | 'ki' | 'beregnet' | 'bank' | 'tidligere';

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
  /** Concrete model ID and checkpoint revision that actually answered. */
  ki_model?: string | null;
  ki_model_revision?: string | null;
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
  /** Optional abort signal to cancel an in-flight stream cleanly. */
  signal?: AbortSignal;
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

  const form = new FormData();
  for (const file of files) form.append('files', file);
  if (forklaring !== undefined && forklaring.trim() !== '') {
    form.append('forklaring', forklaring.trim());
  }
  if (handlers.retning !== undefined) form.append('retning', handlers.retning);
  if (handlers.bekreftetRetning) form.append('bekreftet_retning', 'true');
  form.append('niva', handlers.niva ?? 'free');

  let suggestion: InvoiceSuggestion | null = null;
  let failure: string | null = null;

  const isRecord = (value: unknown): value is Record<string, unknown> =>
    typeof value === 'object' && value !== null;

  const scope = await streamSsePost(
    path,
    { body: form },
    (name, payload, companyScope) => {
      if (name === 'dokumenter' && Array.isArray(payload)) {
        if (companyScope !== null) assertCompanyScope(companyScope, payload);
        handlers.onDocuments?.(payload as DocumentRead[]);
      } else if (name === 'status' && isRecord(payload)) {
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
      } else if (name === 'thinking' && isRecord(payload)) {
        const text = payload.tekst;
        if (typeof text === 'string' && text !== '') handlers.onThinking?.(text);
      } else if (name === 'advarsel' && isRecord(payload)) {
        const msg = payload.melding;
        if (typeof msg === 'string') handlers.onNotice?.(msg);
      } else if (name === 'beskrivelse' && isRecord(payload)) {
        const text = payload.tekst;
        if (typeof text === 'string') handlers.onDescription?.(text);
      } else if (name === 'forslag' && isRecord(payload)) {
        suggestion = payload as unknown as InvoiceSuggestion;
      } else if (name === 'feil' && isRecord(payload)) {
        const msg = payload.melding;
        failure =
          typeof msg === 'string' && msg.trim() !== ''
            ? msg
            : t(
                'Lesingen ble avbrutt før forslaget var ferdig.',
                'Reading was interrupted before the suggestion finished.',
              );
      }
    },
    handlers.signal,
  );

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
