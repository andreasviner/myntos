import { API_BASE_URL, json, queryString, request } from './core';

// --- Skattemelding ---------------------------------------------------------------
//
// An aksjeselskap's or enkeltpersonforetak's skattemelding and næringsspesifikasjon
// for one income year, built from a closed year's books. Checked with Skatteetaten
// on the person's ID-porten login, then sent, as the MVA-melding is. See
// backend/src/myntos/api/v1/skattemelding.py.

/** `feil` stops the check; `merknad` is for reading. */
export interface SkattemeldingFinding {
  severity: 'feil' | 'merknad';
  code: string;
  message: string;
}

export interface SkattemeldingCodeOption {
  code: string;
  name: string;
}

export interface SkattemeldingSkjermingsgrunnlag {
  type: string;
  name: string;
  opening: string;
  closing: string;
  average: string;
  is_debt: boolean;
}

export interface SkattemeldingPersoninntekt {
  skjermingsgrunnlag: SkattemeldingSkjermingsgrunnlag[];
  sum_foer_gjeld: string;
  sum_etter_gjeld: string;
  skjermingsrente: string;
  skjermingsfradrag: string;
  kapitalinntekt: string;
  kapitalkostnad: string;
  rentekostnad_foretaksgjeld: string;
  antall_maaneder: number;
  andel_innehaver: string;
  beregnet_personinntekt: string;
  tilordnet_innehaver: string;
}

export type SkattemeldingInnsendingstype = 'ikkeKomplett' | 'komplett';

export interface SkattemeldingPost {
  category: string;
  code: string;
  name: string;
  /** As sent: the books' own side, turned round where Skatteetaten subtracts. */
  amount: string;
  subtracted: boolean;
  accounts: string[];
}

export interface SkattemeldingSaldo {
  key: string;
  saldogruppe: string;
  label: string;
  opening: string;
  additions: string;
  grants: string;
  disposals: string;
  basis: string;
  depreciation: string;
  income: string;
  closing: string;
  /** What is sent: the depreciation as a percentage of the basis. */
  rate_percent: string;
}

export interface SkattemeldingDifference {
  type: string;
  name: string;
  amount: string;
  /** Added to the result (tillegg), or taken from it. */
  adds: boolean;
}

export type SkattemeldingStatus =
  | 'validert'
  | 'avvist'
  | 'sendt'
  | 'hos_revisor'
  | 'mottatt'
  | 'feilet';

export interface SkattemeldingAvvik {
  stage: string;
  type: string;
  path: string | null;
  received: string | null;
  computed: string | null;
}

export interface SkattemeldingVeiledning {
  type: string;
  text: string | null;
  strategy: string | null;
  path: string | null;
  /** `faktiskFeil`: what stops it. The rest is advice. */
  is_error: boolean;
}

export interface SkattemeldingFiling {
  id: number;
  company_id: number;
  year: number;
  status: SkattemeldingStatus;
  validation_status: string;
  validated_at: string;
  aarsresultat: string;
  skattemessig_resultat: string;
  /** What Skatteetaten computed, in whole kroner. */
  beregnet_skatt: string | null;
  has_auditor: boolean;
  ytelser_til_aksjonaerer: boolean;
  /** Filed early, because the company was wound up in the year. */
  forhaandsfastsetting?: boolean;
  /** What the person stated the shareholders were paid, in whole kroner. */
  likvidasjonsvederlag?: number | null;
  /** `komplett` or (ENK hand-off default) `ikkeKomplett`. */
  innsendingstype?: SkattemeldingInnsendingstype;
  /** Link to skatteetaten.no where an ENK owner finishes personal items. */
  skatteetaten_portal_url?: string | null;
  naeringstype?: string | null;
  kommunenummer?: string | null;
  naeringsbeskrivelse?: string | null;
  antall_maaneder?: number | null;
  andel_innehaver?: string | null;
  findings: SkattemeldingFinding[];
  avvik: SkattemeldingAvvik[];
  veiledninger: SkattemeldingVeiledning[];
  reasons: string[];
  /** On the year: whether the books still build what was checked. */
  matches_books: boolean | null;
  altinn_instance_id: string | null;
  /** Skatteetaten's own view of the instance, where a revisor confirms. */
  viewer_url: string | null;
  submitted_at: string | null;
  submitted_by_name: string | null;
  outcome: string | null;
  outcome_text: string | null;
  feedback_received_at: string | null;
  error: string | null;
  documents: { data_type: string; filename: string; content_type: string; byte_size: number }[];
}

export interface LandbrukSkattekortSummary {
  saved: boolean;
  driftsenhet: string;
  kommunenummer: string | null;
  jordbrukskonto_aktiv: boolean;
  jordbruk_utgaaende_saldo: string;
  jordbruk_skattemessig_effekt: string;
  toemmerkonto_aktiv: boolean;
  toemmer_utgaaende_saldo: string;
  toemmer_skattemessig_effekt: string;
  jordbruksfradrag_vilkaar_oppfylt: boolean;
  jordbruksfradrag_totalt: string;
  jordbruksfradrag_innehaver: string;
  jordbruksfradrag_ektefelle: string;
  ektefelle_andel_prosent: string;
}

export interface SkattemeldingLinearAsset {
  key: string;
  label: string;
  acquired_on: string | null;
  disposed_on: string | null;
  opening: string;
  additions: string;
  cost: string;
  useful_life_years: number | null;
  grants: string;
  disposals: string;
  basis: string;
  depreciation: string;
  closing: string;
}

export interface SkattemeldingNonDepreciableAsset {
  key: string;
  label: string;
  acquired_on: string | null;
  disposed_on: string | null;
  opening: string;
  additions: string;
  grants: string;
  disposals: string;
  basis: string;
  closing: string;
}

export interface SkattemeldingAttachment {
  id: number;
  company_id: number;
  year: number;
  bilag_attachment_id: number | null;
  filename: string;
  content_type: string;
  byte_size: number;
  sha256: string;
  created_at: string;
}

export interface SkattemeldingAttachmentList {
  company_id: number;
  year: number;
  attachments: SkattemeldingAttachment[];
}

export interface SkattemeldingFormueValuationSummary {
  id: number;
  tax_year: number;
  asset_kind: string;
  label: string;
  kommune_nr: string | null;
  gnr_bnr: string | null;
  book_value: string;
  formue_value: string;
}

export interface SkattemeldingFritaksmetodenSummary {
  exempt_dividends: string;
  taxable_three_percent: string;
  exempt_realized_gain: string;
  non_deductible_realized_loss: string;
  security_count: number;
}

export interface SkattemeldingValidationJob {
  company_id: number;
  year: number;
  job_id: string;
  status: 'pending' | 'running' | 'completed' | 'failed';
  payload_bytes: number;
  poll_url: string;
  filing: SkattemeldingFiling | null;
  error: string | null;
}

export type SkattemeldingCheckResult = SkattemeldingFiling | SkattemeldingValidationJob;

export function isSkattemeldingValidationJob(
  result: SkattemeldingCheckResult,
): result is SkattemeldingValidationJob {
  return 'job_id' in result && typeof result.job_id === 'string';
}

export interface SkattemeldingTempDiffOption {
  code: string;
  name: string;
  tilleggskategori: string | null;
  adds: boolean;
}

export interface SkattemeldingTemporaryDifference {
  type: string;
  name: string;
  tilleggskategori: string | null;
  adds: boolean;
  regnskapsmessig: string | null;
  skattemessig: string | null;
  regnskapsmessig_forrige: string | null;
  skattemessig_forrige: string | null;
  beskrivelse: string | null;
  forskjell: string;
  forskjell_forrige: string;
  endring: string;
}

export interface SaveSkattemeldingPriorPayload {
  aar: number;
  fremfoert_underskudd?: string | null;
  inngaaende_egenkapital_overstyring?: string | null;
  midlertidige_forskjeller?: {
    type: string;
    regnskapsmessig?: string | null;
    skattemessig?: string | null;
    regnskapsmessig_forrige?: string | null;
    skattemessig_forrige?: string | null;
    beskrivelse?: string | null;
  }[];
}

export interface SkattemeldingPriorImportResult {
  source: string;
  source_year: number | null;
  saldi_imported: number;
  temp_diffs_imported: number;
  fremfoert_underskudd: string | null;
  inngaaende_egenkapital: string | null;
  notes: string[];
  overview: SkattemeldingYear;
}

export interface SkattemeldingYear {
  company_id: number;
  year: number;
  supported_years: number[];
  organisation_form: string | null;
  year_closed: boolean;
  /** The year's last day: 31 December, or a wound-up company's last day. */
  last_day: string;
  is_over: boolean;
  /**
   * The wound-up company's last year, filed early as a forhåndsfastsetting,
   * with the payout to the shareholders the books suggest.
   */
  forhaandsfastsetting: boolean;
  likvidasjonsvederlag_forslag: string | null;
  /** The register has deleted the company and no longer lists its roles. */
  revisor_unknown: boolean;
  submission_available: boolean;
  /** True for an AS with an approved Altinn 3 systembruker covering Skattemelding validation/read. */
  systembruker_approved?: boolean;
  regnskapsplikt: string;
  rules: string | null;
  /** null: Myntos has no answer from Enhetsregisteret for the company. */
  has_auditor: boolean | null;
  auditor_name: string | null;
  posts: SkattemeldingPost[];
  saldi: SkattemeldingSaldo[];
  permanent_differences: SkattemeldingDifference[];
  equity_opening: string;
  equity_changes: SkattemeldingDifference[];
  equity_closing: string;
  aarsresultat: string;
  tillegg: string;
  fradrag: string;
  skattemessig_resultat: string;
  /** Whole kroner. */
  formue: { with_discount: number; without_discount: number; debt: number };
  findings: SkattemeldingFinding[];
  blocked: boolean;
  /** Newest first. */
  filings: SkattemeldingFiling[];
  /** True for an enkeltpersonforetak (ENK). */
  er_enk?: boolean;
  naeringstype_forslag?: string | null;
  naeringstyper?: SkattemeldingCodeOption[];
  kommunenummer_forslag?: string | null;
  naeringsbeskrivelse_forslag?: string | null;
  antall_maaneder_forslag?: number | null;
  andel_innehaver_forslag?: string | null;
  personinntekt?: SkattemeldingPersoninntekt | null;
  landbruk_skattekort?: LandbrukSkattekortSummary | null;
  linear_assets?: SkattemeldingLinearAsset[];
  non_depreciable_assets?: SkattemeldingNonDepreciableAsset[];
  attachments?: SkattemeldingAttachment[];
  formue_valuations?: SkattemeldingFormueValuationSummary[];
  fritaksmetoden?: SkattemeldingFritaksmetodenSummary | null;
  async_threshold_bytes?: number;
  fremfoert_underskudd?: string | null;
  midlertidige_forskjeller?: SkattemeldingTemporaryDifference[];
  midlertidig_forskjell_endring?: string;
  inngaaende_egenkapital_overstyring?: string | null;
  midlertidig_forskjellstyper?: SkattemeldingTempDiffOption[];
  prior_import_source?: Record<string, unknown>;
}

/** The year as the books have it now, or last year when `year` is left out. */
export const getSkattemeldingYear = (companyId: number, year?: number): Promise<SkattemeldingYear> =>
  request<SkattemeldingYear>(
    `/api/v1/companies/${companyId}/skattemelding${year === undefined ? '' : `?aar=${year}`}`,
  );

/** Save prior-year carry-forward values (fremførbart underskudd, midlertidige forskjeller, IB EK). */
export const saveSkattemeldingPriorValues = (
  companyId: number,
  payload: SaveSkattemeldingPriorPayload,
): Promise<SkattemeldingYear> =>
  json<SkattemeldingYear>(`/api/v1/companies/${companyId}/skattemelding/fjoraret`, 'PUT', payload);

/** Import prior-year skattemelding / næringsspesifikasjon XML or ZIP files. */
export const importSkattemeldingPriorFiles = (
  companyId: number,
  year: number,
  files: readonly File[],
): Promise<SkattemeldingPriorImportResult> => {
  const form = new FormData();
  form.append('aar', String(year));
  for (const file of files) form.append('files', file);
  return request<SkattemeldingPriorImportResult>(
    `/api/v1/companies/${companyId}/skattemelding/importer-fjoraret`,
    { method: 'POST', body: form },
  );
};

/** Fetch last year's assessed skattemelding from Skatteetaten (requires ID-porten login). */
export const fetchSkattemeldingPriorFromSkatteetaten = (
  companyId: number,
  year: number,
): Promise<SkattemeldingPriorImportResult> =>
  json<SkattemeldingPriorImportResult>(
    `/api/v1/companies/${companyId}/skattemelding/hent-fjoraret`,
    'POST',
    { aar: year },
  );

/** What only the person can say about a wound-up or deleted company. */
export interface FinalYearAnswers {
  /** The last year only (`forhaandsfastsetting`): paid to the shareholders in all, whole kroner. */
  likvidasjonsvederlag?: number;
  /** Only for a company the register has deleted (`revisor_unknown`). */
  revisor?: boolean;
}

/** What the ENK owner confirms before checking with Skatteetaten. */
export interface EnkCheckAnswers {
  naeringstype: string;
  kommunenummer?: string;
  naeringsbeskrivelse?: string;
  innsendingstype: SkattemeldingInnsendingstype;
  antall_maaneder: number;
  andel_innehaver: string;
  revisor?: boolean;
}

/**
 * Have Skatteetaten check the year for an aksjeselskap. Files nothing.
 *
 * Needs the ID-porten login; rejects with 409 when there is none, and with
 * `skattemelding_not_ready` while the year's review has a feil. For a
 * wound-up company's last year it also needs `finalYear`, and may reject
 * with `skattemelding_not_available` while Skatteetaten prepares the melding.
 */
export const checkSkattemelding = (
  companyId: number,
  year: number,
  ytelserTilAksjonaerer: boolean,
  finalYear?: FinalYearAnswers,
): Promise<SkattemeldingCheckResult> =>
  json<SkattemeldingCheckResult>(`/api/v1/companies/${companyId}/skattemelding/kontroll`, 'POST', {
    aar: year,
    ytelser_til_aksjonaerer: ytelserTilAksjonaerer,
    ...(finalYear ?? {}),
  });

/**
 * Have Skatteetaten check the year for an enkeltpersonforetak (ENK). Files nothing.
 *
 * Uses the logged-in owner's fødselsnummer from ID-porten and preserves all
 * personal items in their fetched skattemelding.
 */
export const checkEnkSkattemelding = (
  companyId: number,
  year: number,
  answers: EnkCheckAnswers,
): Promise<SkattemeldingCheckResult> =>
  json<SkattemeldingCheckResult>(`/api/v1/companies/${companyId}/skattemelding/kontroll`, 'POST', {
    aar: year,
    ...answers,
  });

/** Poll an asynchronous (>10 MB) Skatteetaten validation job until completion. */
export const pollSkattemeldingValidationJob = (
  companyId: number,
  year: number,
  jobId: string,
): Promise<SkattemeldingValidationJob> =>
  request<SkattemeldingValidationJob>(
    `/api/v1/companies/${companyId}/skattemelding/${year}/validering-jobb/${encodeURIComponent(jobId)}`,
  );

/** List queued PDF attachments (skattemelding-vedlegg) for a tax year. */
export const listSkattemeldingAttachments = (
  companyId: number,
  year: number,
): Promise<SkattemeldingAttachmentList> =>
  request<SkattemeldingAttachmentList>(
    `/api/v1/companies/${companyId}/skattemelding/${year}/vedlegg`,
  );

/** Upload a PDF attachment to be included with the year's skattemelding submission. */
export const uploadSkattemeldingAttachment = (
  companyId: number,
  year: number,
  file: File,
): Promise<SkattemeldingAttachment> => {
  const form = new FormData();
  form.append('file', file);
  return request<SkattemeldingAttachment>(
    `/api/v1/companies/${companyId}/skattemelding/${year}/vedlegg`,
    { method: 'POST', body: form },
  );
};

/** Remove a queued PDF attachment from a tax year. */
export const deleteSkattemeldingAttachment = (
  companyId: number,
  year: number,
  attachmentId: number,
): Promise<void> =>
  request<void>(
    `/api/v1/companies/${companyId}/skattemelding/${year}/vedlegg/${attachmentId}`,
    { method: 'DELETE' },
  );

/**
 * Irreversible: files the checked skattemelding through Altinn.
 *
 * `skattemessigResultat` is the figure the person confirmed. The backend
 * refuses unless it is exactly the checked one, and refuses
 * (`skattemelding_changed`) if the books have moved since the check.
 */
export const submitSkattemelding = (
  companyId: number,
  filingId: number,
  skattemessigResultat: string,
): Promise<SkattemeldingFiling> =>
  json<SkattemeldingFiling>(
    `/api/v1/companies/${companyId}/skattemelding/innsendinger/${filingId}/send`,
    'POST',
    { skattemessig_resultat: skattemessigResultat, bekreftet: true },
  );

/** Fetch Skatteetaten's answer once it has processed the melding. */
export const fetchSkattemeldingAnswer = (
  companyId: number,
  filingId: number,
): Promise<SkattemeldingFiling> =>
  request<SkattemeldingFiling>(
    `/api/v1/companies/${companyId}/skattemelding/innsendinger/${filingId}/tilbakemelding`,
    { method: 'POST' },
  );

/** `naeringsspesifikasjon`, `skattemelding`, `forespoersel`, `validering`, or a stored document's type. */
export const skattemeldingDocumentUrl = (companyId: number, filingId: number, type: string): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/skattemelding/innsendinger/${filingId}/dokument?type=${encodeURIComponent(type)}`;

// --- Altinn 3 systembruker -------------------------------------------------------

export interface SystemUserItem {
  id: number;
  system_id: string;
  status: string;
  approved: boolean;
  resources: string[];
  access_packages: string[];
  confirm_url: string | null;
  requested_at: string;
  checked_at: string | null;
  approved_at: string | null;
}

export interface SystemUserStatus {
  company_id: number;
  available: boolean;
  approved: boolean;
  system_id: string | null;
  system_user: SystemUserItem | null;
  resource_labels: Record<string, string>;
  /** Resources pre-selected when creating a new systembruker request. */
  default_resources: string[];
  /** True when the company is confirmed/verified in Myntos. */
  company_verified: boolean;
}

export interface CreateSystemUserOptions {
  resources?: string[];
  even_if_claimed?: boolean;
}

export const getSystemUserStatus = (companyId: number): Promise<SystemUserStatus> =>
  request<SystemUserStatus>(`/api/v1/companies/${companyId}/altinn/systembruker`);

export const createSystemUserRequest = (
  companyId: number,
  options?: string[] | CreateSystemUserOptions,
): Promise<SystemUserStatus> => {
  const payload: CreateSystemUserOptions = {};
  if (Array.isArray(options)) {
    payload.resources = options;
  } else if (options !== undefined) {
    if (options.resources !== undefined) payload.resources = options.resources;
    if (options.even_if_claimed !== undefined) payload.even_if_claimed = options.even_if_claimed;
  }
  return json<SystemUserStatus>(
    `/api/v1/companies/${companyId}/altinn/systembruker`,
    'POST',
    payload,
  );
};

export const refreshSystemUserStatus = (
  companyId: number,
  options?: { even_if_claimed?: boolean },
): Promise<SystemUserStatus> =>
  options?.even_if_claimed === true
    ? json<SystemUserStatus>(
        `/api/v1/companies/${companyId}/altinn/systembruker/oppdater`,
        'POST',
        { even_if_claimed: true },
      )
    : request<SystemUserStatus>(`/api/v1/companies/${companyId}/altinn/systembruker/oppdater`, {
        method: 'POST',
      });

// --- Revocable iCal (.ics) deadline subscription feed -------------------------------

export interface CalendarFeedStatus {
  company_id: number;
  active: boolean;
  created_at: string | null;
  rotated_at: string | null;
}

export interface CalendarFeedCreated extends CalendarFeedStatus {
  feed_url: string;
}

export const getCalendarFeedStatus = (companyId: number): Promise<CalendarFeedStatus> =>
  request<CalendarFeedStatus>(`/api/v1/companies/${companyId}/frister/kalender`);

export const createOrRotateCalendarFeed = (companyId: number): Promise<CalendarFeedCreated> =>
  request<CalendarFeedCreated>(`/api/v1/companies/${companyId}/frister/kalender`, {
    method: 'POST',
  });

export const revokeCalendarFeed = (companyId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/frister/kalender`, { method: 'DELETE' });

// --- Meldinger (Altinn Dialogporten) og krav og betalinger (Skatteetaten) -----------

export interface KravItem {
  krav_id: string | null;
  kravtype: string;
  beskrivelse: string;
  periode: string | null;
  opprinnelig_belop: string;
  gjenstaaende_belop: string;
  renter_belop: string;
  gebyr_belop: string;
  forfallsdato: string | null;
  kid: string | null;
  kontonummer: string | null;
  status: string;
}

export interface BetalingItem {
  betaling_id: string | null;
  retning: 'innbetaling' | 'utbetaling';
  dato: string | null;
  belop: string;
  beskrivelse: string;
  kid: string | null;
  kontonummer: string | null;
  status: string | null;
}

export interface TilgodeItem {
  tilgode_id: string | null;
  beskrivelse: string;
  belop: string;
  periode: string | null;
  status: string | null;
}

export interface KravOgBetalinger {
  company_id: number;
  tilgjengelig: boolean;
  status: 'ok' | 'ikke_konfigurert' | 'mangler_systembruker' | 'ingen_tilgang_pilot' | 'utilgjengelig';
  status_melding: string | null;
  pilot_merknad: string;
  systembruker_godkjent: boolean;
  fra_dato: string;
  til_dato: string;
  hentet_tidspunkt: string | null;
  sum_utestaaende: string;
  sum_forfalt: string;
  sum_renter: string;
  sum_tilgode: string;
  sum_innbetalinger: string;
  sum_utbetalinger: string;
  netto_saldo: string;
  krav: KravItem[];
  betalinger: BetalingItem[];
  tilgode: TilgodeItem[];
}

export interface DialogGuiAction {
  id: string | null;
  title: string;
  url: string;
  priority: string | null;
  action: string | null;
}

export interface DialogAttachment {
  id: string | null;
  display_name: string;
  url: string | null;
  media_type: string | null;
}

export interface DialogTransmission {
  id: string | null;
  type: string;
  created_at: string | null;
  sender_name: string | null;
  title: string;
  summary: string | null;
  attachments: DialogAttachment[];
}

export interface DialogSummary {
  dialog_id: string;
  org: string;
  service_resource: string;
  party: string;
  title: string;
  summary: string | null;
  sender_name: string;
  status: string;
  extended_status: string | null;
  created_at: string | null;
  updated_at: string | null;
  due_at: string | null;
  has_unopened_content: boolean;
  is_unread: boolean;
  from_service_owner_transmissions_count: number;
  altinn_url: string;
}

export interface DialogerList {
  company_id: number;
  tilgjengelig: boolean;
  status: 'ok' | 'ikke_konfigurert' | 'mangler_systembruker' | 'utilgjengelig';
  status_melding: string | null;
  systembruker_godkjent: boolean;
  altinn_innboks_url: string;
  items: DialogSummary[];
  has_next_page: boolean;
  continuation_token: string | null;
}

export interface DialogDetail extends DialogSummary {
  company_id: number;
  additional_info: string | null;
  transmissions: DialogTransmission[];
  attachments: DialogAttachment[];
  gui_actions: DialogGuiAction[];
}

export const getKravOgBetalinger = (
  companyId: number,
  params?: { fraDato?: string; tilDato?: string },
): Promise<KravOgBetalinger> =>
  request<KravOgBetalinger>(
    `/api/v1/companies/${companyId}/skatt/krav-og-betalinger${queryString({
      fra_dato: params?.fraDato,
      til_dato: params?.tilDato,
    })}`,
  );

export const listAltinnDialoger = (
  companyId: number,
  params?: {
    org?: string;
    status?: string;
    sok?: string;
    limit?: number;
    continuationToken?: string;
  },
): Promise<DialogerList> =>
  request<DialogerList>(
    `/api/v1/companies/${companyId}/altinn/dialoger${queryString({
      org: params?.org,
      status: params?.status,
      sok: params?.sok,
      limit: params?.limit === undefined ? undefined : String(params.limit),
      continuation_token: params?.continuationToken,
    })}`,
  );

export const getAltinnDialog = (companyId: number, dialogId: string): Promise<DialogDetail> =>
  request<DialogDetail>(
    `/api/v1/companies/${companyId}/altinn/dialoger/${encodeURIComponent(dialogId)}`,
  );

// --- Multi-client overview and Altinn client delegations ---------------------------

export interface ClientDeadline {
  title: string;
  due_date: string;
  overdue: boolean;
  kind: string;
}

export interface ClientOverviewRow {
  company_id: number;
  name: string;
  orgnr: string | null;
  organisation_form: string | null;
  role: string;
  verified: boolean;
  system_user_approved: boolean;
  next_deadline: ClientDeadline | null;
  overdue_deadlines_count: number;
  unbooked_incoming_count: number;
  open_receivables_count: number;
  overdue_receivables_count: number;
  open_payables_count: number;
  overdue_payables_count: number;
  last_voucher_date: string | null;
  locked_through: string | null;
  has_logo?: boolean;
  logo_version?: string | null;
  psd2_connected_accounts?: number;
  psd2_consent_status?: 'utlopt' | 'utlop_snart' | 'aktiv' | 'venter' | string | null;
  psd2_consent_expires_at?: string | null;
  psd2_last_synced_at?: string | null;
  psd2_pending_payments_count?: number;
}

export interface ClientOverviewSummary {
  company_count: number;
  overdue_deadlines_total: number;
  unbooked_incoming_total: number;
  unverified_companies_count: number;
  open_receivables_total: number;
  overdue_receivables_total: number;
  open_payables_total: number;
  overdue_payables_total: number;
}

export interface ClientOverview {
  today: string;
  summary: ClientOverviewSummary;
  clients: ClientOverviewRow[];
}

export const getClientOverview = (sok?: string): Promise<ClientOverview> =>
  request<ClientOverview>(`/api/v1/klienter${queryString({ sok })}`);

export interface AltinnDelegatedClient {
  orgnr: string;
  name: string;
  unit_type: string | null;
  provider_name: string | null;
  provider_orgnr: string | null;
  access_packages: string[];
  roles: string[];
  already_in_myntos: boolean;
  company_id: number | null;
}

export const listAltinnClients = (): Promise<AltinnDelegatedClient[]> =>
  request<AltinnDelegatedClient[]>('/api/v1/skatt/altinn/klienter');
