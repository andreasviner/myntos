import type { ChatActionProposal, ChatActionType } from '../api_autopost';
import { reportClientError } from '../clienterrors';
import { t } from '../i18n';
import {
  API_BASE_URL,
  ApiError,
  assertActiveCompany,
  assertCompanyScope,
  companyInPath,
  fetchCompanyBlob,
  json,
  messageFrom,
  PDF_FILE_TYPES,
  request,
  withLanguageInit,
} from './core';
import type { KiChatAttachmentInput, KiChatAttachmentSummary, KiLevel, KiStatusEvent } from './ki';

// --- KI Chat -----------------------------------------------------------------------

export interface KiChatThreadSummary {
  id: number;
  title: string;
  message_count: number;
  preview: string | null;
  created_at: string;
  updated_at: string;
}

export type ChatPdfDisplayMode = 'forhandsvisning' | 'nedlasting';

export type ChatPdfKind = 'dokument' | 'rapport';

export interface ChatPdfDocument {
  document_id: number | null;
  title: string;
  subtitle: string | null;
  filename: string;
  display_mode: ChatPdfDisplayMode;
  doc_kind: ChatPdfKind;
  page_count: number;
  byte_size: number;
}

export interface KiChatMessage {
  id: number;
  role: 'user' | 'assistant' | string;
  content: string;
  thinking?: string | null;
  level: KiLevel | null;
  requested_level: KiLevel | null;
  notices: string[];
  charts: Chart[];
  proposed_actions?: ChatActionProposal[];
  documents?: ChatPdfDocument[];
  attachments?: KiChatAttachmentSummary[];
  created_at: string;
}

export interface KiChatThreadDetail {
  id: number;
  title: string;
  created_at: string;
  updated_at: string;
  messages: KiChatMessage[];
}

export interface KiChatTurn {
  thread: KiChatThreadSummary;
  user_message: KiChatMessage;
  assistant_message: KiChatMessage;
  ki_level: KiLevel;
  notices: string[];
}

export interface KiChatStreamStart {
  thread_id: number;
  thread_title: string;
  user_message: KiChatMessage;
  ki_level: KiLevel;
  reads_books?: boolean;
}

export type KiChatSurface = 'chat' | 'help';

export interface KiChatContextOptions {
  /** Optional site-relative Myntos path the user is currently viewing (e.g. `/faktura/`). */
  currentPage?: string;
  /** Optional UI surface (`help` for the help window / Kontohjelp, `chat` for full KI chat). */
  surface?: KiChatSurface;
  /** Optional extracted file context attached to this user message. */
  attachments?: KiChatAttachmentInput[];
}

export interface KiChatStreamHandlers extends KiChatContextOptions {
  onStart?: (info: KiChatStreamStart) => void;
  onStatus?: (status: KiStatusEvent) => void;
  onThinking?: (text: string) => void;
  onDelta?: (text: string) => void;
  onReset?: () => void;
  onChart?: (chart: Chart) => void;
  onDocument?: (doc: ChatPdfDocument) => void;
}

export interface KiChatInitialActionInput {
  action_type: ChatActionType;
  payload: Record<string, unknown>;
}

export interface KiChatInitialTurn {
  user_content: string;
  assistant_content: string;
  level?: KiLevel | null;
  requested_level?: KiLevel | null;
  thinking?: string | null;
  notices?: string[];
  user_attachments?: KiChatAttachmentInput[];
  proposed_actions?: KiChatInitialActionInput[];
}

export interface CreateKiChatThreadOptions {
  title?: string;
  initial_turn?: KiChatInitialTurn;
  initial_turns?: KiChatInitialTurn[];
}

export const listKiChatThreads = (companyId: number): Promise<KiChatThreadSummary[]> =>
  request<KiChatThreadSummary[]>(`/api/v1/companies/${companyId}/ki/samtaler`);

export const createKiChatThread = (
  companyId: number,
  options?: string | CreateKiChatThreadOptions,
): Promise<KiChatThreadDetail> => {
  const payload =
    typeof options === 'string' ? { title: options } : options !== undefined ? options : {};
  return json<KiChatThreadDetail>(`/api/v1/companies/${companyId}/ki/samtaler`, 'POST', payload);
};

export const getKiChatThread = (
  companyId: number,
  threadId: number,
): Promise<KiChatThreadDetail> =>
  request<KiChatThreadDetail>(`/api/v1/companies/${companyId}/ki/samtaler/${threadId}`);

export const deleteKiChatThread = (companyId: number, threadId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/ki/samtaler/${threadId}`, { method: 'DELETE' });

/** Direct attachment download URL for an AI-generated PDF inside a KI chat thread. */
export const kiChatDocumentPdfUrl = (
  companyId: number,
  threadId: number,
  documentId: number,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/ki/samtaler/${threadId}/dokumenter/${documentId}/pdf`;

/**
 * Fetch an AI-generated chat PDF as a verified `application/pdf` Blob for
 * inline preview inside the chat window (docs/frontend-conventions.md).
 *
 * Refuses with `WrongCompanyError` if `companyId` disagrees with the active
 * company, and returns `null` unless the response is genuinely `application/pdf`
 * so an object URL can never frame HTML on the page's origin.
 */
export const fetchKiChatDocumentPdf = (
  companyId: number,
  threadId: number,
  documentId: number,
  signal?: AbortSignal,
): Promise<Blob | null> =>
  fetchCompanyBlob(
    companyId,
    `/api/v1/companies/${companyId}/ki/samtaler/${threadId}/dokumenter/${documentId}/pdf`,
    {
      allowedTypes: PDF_FILE_TYPES,
      init: { signal },
      rethrowAbort: true,
    },
  );

/**
 * Send a chat question and stream the assistant's reply over Server-Sent Events.
 * Refusals (404, 409, 502) arrive as `ApiError` before the stream opens.
 */
export const streamKiChatMessage = async (
  companyId: number,
  threadId: number,
  content: string,
  level: KiLevel,
  handlers: KiChatStreamHandlers = {},
  signal?: AbortSignal,
): Promise<KiChatTurn> => {
  const path = `/api/v1/companies/${companyId}/ki/samtaler/${threadId}/meldinger/strom`;
  const scope = companyInPath(path);
  if (scope !== null) assertActiveCompany(scope);

  const payload: Record<string, unknown> = { content, level };
  if (handlers.currentPage !== undefined && handlers.currentPage.trim() !== '') {
    payload.current_page = handlers.currentPage;
  }
  if (handlers.surface !== undefined) {
    payload.surface = handlers.surface;
  }
  if (handlers.attachments !== undefined && handlers.attachments.length > 0) {
    payload.attachments = handlers.attachments;
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method: 'POST',
      credentials: 'include',
      ...withLanguageInit({
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
        signal,
      }),
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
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

  const state: { doneTurn: KiChatTurn | null; failure: string | null } = {
    doneTurn: null,
    failure: null,
  };
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  const handle = (frame: string): void => {
    let name = '';
    const data: string[] = [];
    for (const line of frame.split('\n')) {
      if (line.startsWith('event: ')) name = line.slice('event: '.length);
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
    if (name === 'start') handlers.onStart?.(payload as KiChatStreamStart);
    else if (name === 'status') handlers.onStatus?.(payload as KiStatusEvent);
    else if (name === 'tenker') handlers.onThinking?.((payload as { tekst: string }).tekst);
    else if (name === 'delta') handlers.onDelta?.((payload as { tekst: string }).tekst);
    else if (name === 'nullstill') handlers.onReset?.();
    else if (name === 'diagram') handlers.onChart?.(payload as Chart);
    else if (name === 'dokument') handlers.onDocument?.(payload as ChatPdfDocument);
    else if (name === 'ferdig') state.doneTurn = payload as KiChatTurn;
    else if (name === 'feil') state.failure = (payload as { melding: string }).melding;
  };

  try {
    for (;;) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      buffer = buffer.replace(/\r\n/g, '\n');
      let sep = buffer.indexOf('\n\n');
      while (sep !== -1) {
        handle(buffer.slice(0, sep));
        buffer = buffer.slice(sep + 2);
        sep = buffer.indexOf('\n\n');
      }
      if (done) break;
    }
    if (buffer.trim() !== '') handle(buffer);
  } finally {
    reader.releaseLock();
  }

  if (state.failure !== null) {
    throw new ApiError(502, state.failure, 'ki_stream_failed');
  }
  if (state.doneTurn === null) {
    throw new ApiError(
      502,
      t(
        'Svaret ble avbrutt før det ble ferdig. Prøv igjen.',
        'The response was interrupted before it finished. Please try again.',
      ),
      'ki_stream_incomplete',
    );
  }
  if (scope !== null) {
    assertCompanyScope(scope, state.doneTurn);
    assertCompanyScope(scope, state.doneTurn.thread);
  }
  return state.doneTurn;
};

// --- Analyse: the chart spec (backend/src/myntos/domain/analyse/charts.py) -----------

/**
 * How a chart is drawn. A dataset names the views it may be drawn as, and the
 * backend refuses any other combination before it sends one.
 */
export type ChartView = 'kolonner' | 'linje' | 'smultring' | 'stolper' | 'tabell' | 'tall';

export type ChartUnit = 'kr' | 'prosent' | 'antall';

/**
 * `hoved` is the period being looked at, `sammenligning` the same dates a
 * year earlier, drawn quieter behind it; `serie` is one of several equal
 * series (income, costs and result side by side).
 */
export type ChartSeriesRole = 'hoved' | 'sammenligning' | 'serie';

export interface ChartAxis {
  kind: 'maned' | 'dato' | 'kategori';
  /** `YYYY-MM` when `kind` is `maned`, `YYYY-MM-DD` when `kind` is `dato`. */
  labels: string[];
}

export interface ChartSeries {
  key: string;
  /** «2026», «Samme tid i fjor», «Inntekter». */
  label: string;
  role: ChartSeriesRole;
  /**
   * One per x label. `null` is a month with no books, which is not the same as
   * a month that came to zero: a company that started in May has no January,
   * and a zero column would read as a bad January.
   */
  values: Array<string | null>;
}

export interface ChartSlice {
  key: string;
  label: string;
  value: string;
  /** A fraction of the whole (`"0.38"`). The backend lets «Andre» absorb the rounding, so they sum to 1. */
  share: string;
}

/**
 * One chart, whoever asked for it: the default page picks datasets in code, a
 * model picks a dataset, a view and a period, and the backend fills the
 * numbers either way. It carries no colour, font or markup; `lib/charts.ts`
 * draws it with the site's tokens.
 *
 * Amounts are decimal strings, as everywhere in the API. With `unit: 'prosent'`
 * a value is a fraction like `share` (`"0.125"` is 12,5 %).
 */
export interface Chart {
  /** Unique in its response; used for aria ids and anchors. */
  id: string;
  view: ChartView;
  /** Bokmål, at most 60 characters. */
  title: string;
  /** One sentence under the chart, at most 200 characters. */
  caption: string | null;
  unit: ChartUnit;
  /** `kolonner` and `linje` have one; the views over slices do not. */
  x: ChartAxis | null;
  /** At most four, on `kolonner` and `linje`; `tabell` may use them instead of slices. */
  series: ChartSeries[];
  /** `smultring` (at most six), `stolper` (at most ten), or `tabell`. */
  slices: ChartSlice[] | null;
  /** The whole the slices are parts of, or the one value a `tall` shows. */
  total: string | null;
  /** Whether `kolonner` series stack vertically per month rather than standing side by side (WP6). */
  stacked?: boolean;
  /** Where the numbers came from. */
  dataset: { name: string; params: Record<string, string> };
}

// --- Analyse: the figures (optional `myntos-ki` plugin responses) --------------------

export interface AnalysisPeriod {
  /** ISO dates, both included. */
  fra: string;
  til: string;
}

export interface AnalysisTotals {
  inntekter: string;
  kostnader: string;
  /** Before tax: accounts 83-89 are out. */
  resultat: string;
}

export interface AnalysisKeyFigures extends AnalysisTotals {
  /** The same dates a year earlier, or null when there is nothing to compare with. */
  forrige: AnalysisTotals | null;
}

/** How far a run has come, every part of it seen together. The words are the server's, in the language asked in. */
export interface AnalysisProgress {
  /** 0 to 99, with a decimal. It never goes back. */
  prosent: number;
  /** What it does right now: «Vurderer funn 13 av 48: Bank og kontanter». */
  na: string;
  /** What the run does, in order. One part is `na`, the ones before it `ferdig`. */
  deler: Array<{ navn: string; status: 'ferdig' | 'na' | 'venter' }>;
  /** About how long is left, or null while nobody can tell. */
  igjen_sekunder: number | null;
  /** Null while it works. `foran` is how many jobs are ahead in line, when that is known. */
  venter: { grunn: 'tur' | 'i_bruk'; sekunder: number; foran: number | null } | null;
}

/** How far a piece of KI's background work has come, the same for every kind of it. */
export interface AnalysisRunProgress {
  /** Null when the run is over. */
  framdrift?: AnalysisProgress | null;
  /** What it is doing, in the language asked in; null before the first step. */
  step: string | null;
  /** Read so far, of `total`. What is counted is `teller`. */
  done: number;
  total: number;
  /** What `done` and `total` count, or null in a step that counts nothing. */
  teller: 'bilag' | 'dokument' | null;
  /**
   * Why nothing happens just now: `tur` when others on Lite are ahead,
   * `i_bruk` while somebody is using Lite this minute. Else null.
   */
  venter: 'tur' | 'i_bruk' | null;
}

/** A KI reading going on now, started by this request or an earlier one (WP5b). */
export interface AnalysisReading extends AnalysisRunProgress {
  id: number;
  status: 'queued' | 'running';
}

/**
 * Per side, the share of the period's amount on lines KI has given a `hva`,
 * as a decimal string rounded down to two places ("0.89" is not yet 90 %),
 * or null for a side that comes to nothing.
 */
export interface AnalysisCoverage {
  inntekter: string | null;
  kostnader: string | null;
}

export interface AnalysisKi {
  /** Null when nothing is being read, or when the period is read already. */
  lesing: AnalysisReading | null;
  dekning: AnalysisCoverage;
}

/**
 * The default Analyse page in one answer. Every number is the books', and
 * no model wrote any of it: `tekst` is fixed templates over the figures.
 * With KI on, KI's tags may choose which slice a line goes in (WP5b).
 */
export interface AnalysisFigures {
  periode: AnalysisPeriod;
  /**
   * Null when not asked for, or when the books do not cover every month of
   * the same dates a year earlier: a comparison with a year the company was
   * only partly in Myntos for would mislead.
   */
  sammenligning: AnalysisPeriod | null;
  /** Income and costs as the income statement counts them, not the bank. */
  grunnlag: 'regnskap';
  /** The last voucher's date, or null for books with nothing in them yet. */
  bokfort_til: string | null;
  nokkeltall: AnalysisKeyFigures;
  /** Two to four bokmål sentences, to be shown as text. */
  tekst: string[];
  /**
   * Income per month, costs per month, income split, costs split, in that
   * order. A side KI has read to 90 % is split by `hva` (`*_per_hva`).
   */
  diagrammer: Chart[];
  /** Null when the company's KI is off: nothing read, splits by account. */
  ki: AnalysisKi | null;
}

export interface AnalysisQuery {
  /** Both or neither; without them the backend reads this year so far, in Norway. */
  fra?: string;
  til?: string;
  /** Cover all booked history up to today when explicit dates are omitted. */
  all_tid?: boolean;
  sammenlign: boolean;
}

export interface AnalysisDatasetQuery extends AnalysisQuery {
  visning?: ChartView;
  topp?: number;
}

/** Income, costs and result before tax for a period, with sentences and four charts. */
export const getAnalysis = (companyId: number, query: AnalysisQuery): Promise<AnalysisFigures> => {
  const params = new URLSearchParams({ sammenlign: String(query.sammenlign) });
  if (query.fra !== undefined) params.set('fra', query.fra);
  if (query.til !== undefined) params.set('til', query.til);
  if (query.all_tid === true && query.fra === undefined && query.til === undefined) {
    params.set('all_tid', 'true');
  }
  return request<AnalysisFigures>(`/api/v1/companies/${companyId}/analyse?${params.toString()}`);
};

/** One named Analyse dataset drawn as a live chart for the chosen period. */
export const getAnalysisDatasetChart = (
  companyId: number,
  name: string,
  query: AnalysisDatasetQuery,
): Promise<Chart> => {
  const params = new URLSearchParams({ sammenlign: String(query.sammenlign) });
  if (query.fra !== undefined) params.set('fra', query.fra);
  if (query.til !== undefined) params.set('til', query.til);
  if (query.all_tid === true && query.fra === undefined && query.til === undefined) {
    params.set('all_tid', 'true');
  }
  if (query.visning !== undefined) params.set('visning', query.visning);
  if (query.topp !== undefined) params.set('topp', String(query.topp));
  return request<Chart>(
    `/api/v1/companies/${companyId}/analyse/datasett/${encodeURIComponent(name)}?${params.toString()}`,
  );
};

/** One piece of KI's background work for a company, as `GET …/analyse/kjoringer/{id}` answers it. */
export interface AnalysisRun extends AnalysisRunProgress {
  id: number;
  type: 'merking' | 'dyp' | 'revisor' | 'rydding' | 'lesing';
  status: 'queued' | 'running' | 'done' | 'failed' | 'cancelled';
  /** The level asked for: always `free` for the reading «Analyse» starts. */
  niva: string;
  periode: AnalysisPeriod | null;
  notices: string[];
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  /** Why a `failed` run stopped, for the code to read; never shown as it is. */
  error_code: string | null;
  /** Finished report id once a `dyp` or `revisor` run has ended `done`, else null (WP6). */
  report_id?: number | null;
}

/** How far a run has come; 404 for one that is not this company's. */
export const getAnalysisRun = (companyId: number, runId: number): Promise<AnalysisRun> =>
  request<AnalysisRun>(`/api/v1/companies/${companyId}/analyse/kjoringer/${runId}`);

// --- Analyse: «Dyp analyse» and «KI-revisor» runs and reports (WP6/WP7) ----------

export interface AnalysisStale {
  nye_bilag: number;
}

export interface AnalysisReportSummary {
  id: number;
  run_id: number;
  type: 'dyp' | 'revisor';
  periode: AnalysisPeriod;
  /** The level that answered (`free`, `medium`, `thinking`). */
  niva: string;
  requested_level: string;
  overskrift: string;
  created_at: string;
  utdatert: AnalysisStale | null;
}

export interface AnalysisReportSection {
  tittel: string;
  tekst: string;
  diagram: Chart | null;
}

export interface AnalysisReportSuggestion {
  tittel: string;
  tekst: string;
}

export type RevisorSeverity = 'viktig' | 'se-pa' | 'trolig-ok';

export interface RevisorFinding {
  kode: string;
  emne: string;
  kilde: 'kontroll' | 'ki';
  alvor: RevisorSeverity;
  min_alvor: RevisorSeverity | null;
  tittel: string;
  forklaring: string;
  hva_gjore: string;
  bilag: string[];
  /** The audit area it belongs under; missing on reports from before the areas. */
  omrade?: string | null;
  avvist: boolean;
  avvist_merknad: string | null;
  avvist_tidspunkt: string | null;
}

/** One area a KI-revisor review went through, whether or not it found anything. */
export interface RevisorArea {
  kode: string;
  navn: string;
  /** `ikke_mulig`: could not be checked. `ikke_aktuelt`: the company has nothing of the kind, such as pay or stock. */
  status: 'i_orden' | 'funn' | 'ikke_mulig' | 'ikke_aktuelt';
  kontroller: number;
  funn: number;
  /** Always there for an area that was not checked or does not apply. Some checks may lack data where others ran. */
  merknad: string | null;
  /** The page that helps, as a path. */
  lenke?: string | null;
  /** What the books were held up against, with its date. */
  grunnlag?: string | null;
}

/** Something KI-revisor cannot do, with the page in Myntos that helps when there is one. */
export interface RevisorTask {
  tekst: string;
  lenke?: string | null;
}

export interface DismissedFinding {
  kode: string;
  emne: string;
  tittel: string;
  merknad: string | null;
  avvist_tidspunkt: string;
  bilag: string[];
}

export interface AnalysisReport extends AnalysisReportSummary {
  sammendrag: string;
  avsnitt: AnalysisReportSection[];
  forslag: AnalysisReportSuggestion[];
  /** Verbatim D1 disclaimer for `revisor` reports, null for `dyp`. */
  forbehold?: string | null;
  /** Grouped findings for `revisor` reports, empty for `dyp`. */
  funn?: RevisorFinding[];
  /** Previously dismissed findings excluded from this `revisor` run. */
  avviste_funn?: DismissedFinding[];
  /** What a `revisor` report went through; missing on older reports. */
  omrader?: RevisorArea[] | null;
  /** What a person or a real auditor has to do. */
  ma_gjores_av_mennesker?: Array<string | RevisorTask> | null;
}

export interface StartAnalysisRequest {
  type: 'dyp' | 'revisor' | 'rydding';
  fra?: string;
  til?: string;
  all_tid?: boolean;
  niva?: KiLevel;
}

export interface StartAnalysisResult {
  /** Queued or running job (HTTP 202), else null. */
  kjoring: AnalysisRun | null;
  /** Cached report when the exact packet already had one at this level or higher (HTTP 200). */
  rapport: AnalysisReport | null;
}

/** Start a deep analysis or KI-revisor run, or return a cached report with 0 tokens. */
export const startAnalysis = (
  companyId: number,
  body: StartAnalysisRequest,
): Promise<StartAnalysisResult> =>
  json<StartAnalysisResult>(`/api/v1/companies/${companyId}/analyse/kjoringer`, 'POST', body);

/** Stop an active analysis run before its next step or batch. */
export const cancelAnalysisRun = (companyId: number, runId: number): Promise<AnalysisRun> =>
  request<AnalysisRun>(`/api/v1/companies/${companyId}/analyse/kjoringer/${runId}/avbryt`, {
    method: 'POST',
  });

export interface AnalysisReportsList {
  rapporter: AnalysisReportSummary[];
  /** Most recent active deep or revisor run, so a reopened page resumes showing progress. */
  aktiv_kjoring?: AnalysisRun | null;
  /** All active deep and revisor runs for this company, newest first. */
  aktive_kjoringer?: AnalysisRun[];
}

/** List finished analysis reports for this company, newest first. */
export const listAnalysisReports = (
  companyId: number,
  type?: 'dyp' | 'revisor',
): Promise<AnalysisReportsList> => {
  const query = type !== undefined ? `?type=${encodeURIComponent(type)}` : '';
  return request<AnalysisReportsList>(
    `/api/v1/companies/${companyId}/analyse/rapporter${query}`,
  );
};

/** Read one finished report, with live charts or live finding dismissals hydrated from the books. */
export const getAnalysisReport = (companyId: number, reportId: number): Promise<AnalysisReport> =>
  request<AnalysisReport>(`/api/v1/companies/${companyId}/analyse/rapporter/${reportId}`);

export interface DismissFindingRequest {
  kode: string;
  emne: string;
  merknad?: string | null;
}

export interface UndoDismissFindingRequest {
  kode: string;
  emne: string;
}

export interface FindingDismissalResult {
  kode: string;
  emne: string;
  avvist: boolean;
  merknad: string | null;
  avvist_tidspunkt: string | null;
}

/** Dismiss a KI-revisor finding («Dette er riktig») so future reviews skip it. */
export const dismissAnalysisFinding = (
  companyId: number,
  body: DismissFindingRequest,
): Promise<FindingDismissalResult> =>
  json<FindingDismissalResult>(`/api/v1/companies/${companyId}/analyse/funn/avvis`, 'POST', body);

/** Undo a finding dismissal so future KI-revisor runs include it again. */
export const undoAnalysisFindingDismissal = (
  companyId: number,
  body: UndoDismissFindingRequest,
): Promise<FindingDismissalResult> =>
  json<FindingDismissalResult>(`/api/v1/companies/${companyId}/analyse/funn/angre`, 'POST', body);

export interface DeletedKiData {
  cancelled_runs: number;
  line_tags: number;
  finding_dismissals: number;
  reports: number;
  voucher_analyses: number;
  documents: number;
  tags: number;
  runs: number;
  total: number;
}

/** Delete every stored KI analysis row for this company without touching ledger vouchers. */
export const deleteCompanyKiAnalysisData = (companyId: number): Promise<DeletedKiData> =>
  request<DeletedKiData>(`/api/v1/companies/${companyId}/analyse/ki-data`, {
    method: 'DELETE',
  });
