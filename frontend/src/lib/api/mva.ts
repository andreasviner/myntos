import { API_BASE_URL, json, request, requestBlob } from './core';

// --- MVA-melding -------------------------------------------------------------------

/** One line of the melding: a code, its side, and what it comes to. */
export interface MvaLine {
  mva_kode: string;
  description: string;
  /** A reverse-charge code appears twice, once on each side. */
  side: 'utgaaende' | 'inngaaende';
  /** Absent on a deduction: Skatteetaten wants only the amount there. */
  grunnlag: string | null;
  sats_percent: string | null;
  merverdiavgift: string;
  spesifikasjon: string | null;
}

export interface MvaBlocker {
  code: string;
  message: string;
}

/** One finding from Skatteetaten's validation, in their words. */
export interface MvaFinding {
  sti: string;
  melding: string;
  alvorlighet: string | null;
  kode: string | null;
  mva_kode: string | null;
  detaljer: string | null;
}

/**
 * `annet_program` is not a filing: the person recorded that another program
 * filed the termin. `opphevet` is such a statement taken back.
 */
export type MvaFilingStatus =
  | 'validert'
  | 'avvist'
  | 'sendt'
  | 'mottatt'
  | 'feilet'
  | 'annet_program'
  | 'opphevet';

export interface MvaDocument {
  data_type: string;
  filename: string;
  content_type: string;
  byte_size: number;
}

/** A melding as it was checked, and what happened to it after. */
export interface MvaFiling {
  id: number;
  company_id: number;
  year: number;
  termin: number;
  period_label: string;
  status: MvaFilingStatus;
  fastsatt_merverdiavgift: string;
  lines: MvaLine[];
  merknad: string | null;
  validation_status: string;
  /** Skatteetaten would refuse it, or the answer could not be read. */
  validation_blocks: boolean;
  findings: MvaFinding[];
  validated_at: string;
  submitted_at: string | null;
  submitted_by_name: string | null;
  altinn_instance_id: string | null;
  feedback_received_at: string | null;
  error: string | null;
  payment_kid: string | null;
  payment_amount: string | null;
  payment_due: string | null;
  payment_account: string | null;
  settlement_voucher_id: number | null;
  settlement_voucher_no?: string | null;
  had_settlement_voucher?: boolean | null;
  settlement_reversed?: boolean | null;
  reversal_voucher_id?: number | null;
  reversal_voucher_no?: string | null;
  /**
   * What the books have not yet paid of this melding (negative: a refund still
   * to come in; `0.00` once settled), and the voucher that settled it, both
   * recognised by amounts on 2740. After a correction `unpaid` is the
   * difference. Both null on a melding not filed, or replaced by a correction.
   */
  unpaid: string | null;
  paid_by: MvaPayment | null;
  documents: MvaDocument[];
  /** On the period page: whether the ledger still says what this filing says. */
  matches_ledger: boolean | null;
  /** Which melding: `alminnelig` or `primaernaering`. */
  category: string;
  /** Set on a termin recorded as filed from another program. */
  elsewhere: MvaElsewhere | null;
}

/** The voucher in the books that paid a filed melding. */
export interface MvaPayment {
  voucher_id: number;
  voucher_no: string;
  date: string;
}

/** «Sendt fra et annet program»: the person's statement, not a filing. */
export interface MvaElsewhere {
  filed_on: string;
  /** What the other program filed, when the person said. */
  amount: string | null;
  voucher_id: number | null;
  withdrawn_at: string | null;
  /** Myntos's figure minus `amount`. */
  difference: string | null;
  /** Within a krone: some programs round the settlement to whole kroner. */
  agrees: boolean | null;
}

/** An imported settlement voucher that looks like the old program filed the termin. */
export interface MvaElsewhereProposal {
  voucher_id: number;
  voucher_no: string;
  date: string;
  description: string;
  output_vat: string;
  input_vat: string;
  amount: string;
  /** Output and input exactly Myntos's. */
  matches: boolean;
}

export interface MvaPeriodRow {
  year: number;
  termin: number;
  label: string;
  name: string;
  start: string;
  end: string;
  deadline: string;
  is_over: boolean;
  fastsatt_merverdiavgift: string;
  line_count: number;
  status: MvaFilingStatus | null;
  filed_fastsatt: string | null;
  /** Filed, and the ledger for the period has moved since. */
  changed_since_filed: boolean;
  /** The melding last filed from Myntos, and the voucher that paid it. */
  filed_id: number | null;
  unpaid: string | null;
  paid_by: MvaPayment | null;
  /** Past the deadline with nothing filed or recorded as filed elsewhere. */
  is_overdue: boolean;
  filed_elsewhere: boolean;
  filed_elsewhere_amount: string | null;
  elsewhere_difference: string | null;
  elsewhere_proposal: MvaElsewhereProposal | null;
}

export interface MvaChoice {
  value: string;
  label: string;
}

/** The second melding of a company that files two (a farm with other business). */
export interface MvaSecondMelding {
  category: string;
  label: string;
  period_type: string;
  valid_from: string;
  accounts: { account_number: string; name: string }[];
}

export interface MvaSettings {
  period_type: string;
  category: string;
  period_types: MvaChoice[];
  categories: MvaChoice[];
  second: MvaSecondMelding | null;
}

/** One of the company's meldinger. Almost every company has one. */
export interface MvaNaering {
  category: string;
  label: string;
  period_type: string;
  is_main: boolean;
  valid_from: string | null;
}

export interface MvaOverview {
  company_id: number;
  year: number;
  vat_registered: boolean;
  /** Whether the financial year is closed (locked against further postings). */
  year_closed?: boolean;
  year_closed_at?: string | null;
  /** Cumulative posted balance on 2740 Oppgjørskonto mva (positive owed, negative refund). */
  settlement_account_balance?: string;
  settings: MvaSettings;
  /** Which melding `periods` are for. */
  naering: string;
  naeringer: MvaNaering[];
  periods: MvaPeriodRow[];
  register_lookup_available?: boolean;
  status_lookup_available?: boolean;
}

export interface MvaPeriod {
  company_id: number;
  year: number;
  termin: number;
  label: string;
  name: string;
  start: string;
  end: string;
  deadline: string;
  category: string;
  orgnr: string | null;
  lines: MvaLine[];
  output_vat: string;
  input_vat: string;
  fastsatt_merverdiavgift: string;
  reconciliation: { output_account: string; input_account: string; difference: string };
  /** What the backend says stands in the way. The page shows these, not its own. */
  blockers: MvaBlocker[];
  /** False when this installation cannot check or file; offer the XML instead. */
  submission_available: boolean;
  changed_since_filed: boolean;
  is_overdue: boolean;
  year_closed?: boolean;
  year_closed_at?: string | null;
  settlement_account_balance?: string;
  /** The standing «Sendt fra et annet program» statement, if any. */
  filed_elsewhere: MvaFiling | null;
  elsewhere_proposal: MvaElsewhereProposal | null;
  filings: MvaFiling[];
}

export type MvaReconciliationSeverity = 'advarsel' | 'info';

export interface MvaReconciliationFinding {
  kode: string;
  alvor: MvaReconciliationSeverity;
  tittel: string;
  forklaring: string;
  belop: string | null;
  referanse: string | null;
}

export interface MvaReconciliationCheck {
  company_id: number;
  year: number;
  termin: number;
  label: string;
  naering: string;
  utgaaende_konto: string;
  utgaaende_melding: string;
  inngaaende_konto: string;
  inngaaende_melding: string;
  differanse: string;
  oppgjorskonto_saldo: string;
  sammenlignet_med_terminer: number;
  funn: MvaReconciliationFinding[];
}

/** `&naering=…` for the second melding; nothing for the main one. */
const naeringQuery = (naering?: string | null): string =>
  naering ? `&naering=${encodeURIComponent(naering)}` : '';

export const getMvaOverview = (
  companyId: number,
  year: number,
  naering?: string | null,
): Promise<MvaOverview> =>
  request<MvaOverview>(`/api/v1/companies/${companyId}/mva?aar=${year}${naeringQuery(naering)}`);

export const getMvaReconciliation = (
  companyId: number,
  year: number,
  termin: number,
  naering?: string | null,
): Promise<MvaReconciliationCheck> =>
  request<MvaReconciliationCheck>(
    `/api/v1/companies/${companyId}/mva/avstemming?aar=${year}&termin=${termin}${naeringQuery(naering)}`,
  );

/** What a row of `/frister/` is about. */
export type FristKind =
  | 'mva_melding'
  | 'a_melding'
  | 'sammenstillingsoppgave'
  | 'skattemelding'
  | 'arsregnskap'
  | 'aksjonaerregisteroppgave'
  | 'forskuddsskatt'
  | 'annen_skattefrist';

/** One deadline with Skatteetaten, Brønnøysund, or employees. */
export interface Frist {
  kind: FristKind;
  label: string;
  deadline: string;
  /** The year the duty is about (income year or VAT term's year), not the deadline's year. */
  year: number;
  recipient: 'skatteetaten' | 'bronnoysund' | 'ansatte';
  files_from_myntos: boolean;
  /** True met, false known not met, null not known to Myntos. Null is never «missed». */
  done: boolean | null;
  done_by: 'myntos' | 'annet_program' | 'regnskapsregisteret' | 'skatteetaten' | null;
  is_overdue: boolean;
  note: string | null;
  termin: number | null;
  naering: string | null;
  /** Where the date came from: statutory calculation or Skatteetaten's Frister API. */
  kilde: 'beregnet' | 'skatteetaten';
  /** Original statutory date when moved off a weekend/holiday or extended by Skatteetaten. */
  opprinnelig_frist: string | null;
  /** Norwegian name of the weekend day or public holiday that shifted `opprinnelig_frist`. */
  flyttet_grunn: string | null;
}

export interface UnmarkedZeroMvaTerm {
  year: number;
  termin: number;
  label: string;
  deadline: string;
  naering: string | null;
}

export interface Frister {
  company_id: number;
  /** Today in Norway, by the backend's clock: what `is_overdue` was decided against. */
  today: string;
  until: string;
  organisation_form: string | null;
  /** False: only the VAT terms are listed, because the form's yearly deadlines are not known. */
  covers_yearly: boolean;
  vat_registered: boolean;
  register_checked_at: string | null;
  wound_up_on: string | null;
  skatteetaten_status:
    | 'ikke_hentet'
    | 'hentet'
    /** Skatteetaten answered without some of its deadlines; those shown are computed. */
    | 'delvis_hentet'
    | 'ikke_konfigurert'
    | 'mangler_systembruker'
    | 'utilgjengelig';
  skatteetaten_melding: string | null;
  skatteetaten_systembruker_klar: boolean;
  /** What the answer lacked: `skatt`, `merverdiavgift`, `forfalte` or `ukjent`. */
  skatteetaten_mangler?: string[];
  frister: Frist[];
  unmarked_zero_mva_terms?: UnmarkedZeroMvaTerm[];
}

export const getFrister = (
  companyId: number,
  options?: { fraSkatteetaten?: boolean },
): Promise<Frister> =>
  request<Frister>(
    `/api/v1/companies/${companyId}/frister${options?.fraSkatteetaten ? '?fra_skatteetaten=true' : ''}`,
  );

export const getMvaPeriod = (
  companyId: number,
  year: number,
  termin: number,
  naering?: string | null,
): Promise<MvaPeriod> =>
  request<MvaPeriod>(
    `/api/v1/companies/${companyId}/mva/termin?aar=${year}&termin=${termin}${naeringQuery(naering)}`,
  );

/** Set up or change the second melding. `accounts` replaces the list. */
export const setSecondMvaMelding = (
  companyId: number,
  payload: { period_type: string; valid_from: string; accounts: string[] },
): Promise<MvaSettings> =>
  json<MvaSettings>(`/api/v1/companies/${companyId}/mva/andre-melding`, 'PUT', payload);

/** Back to one melding; refused once the second has anything filed. */
export const removeSecondMvaMelding = (companyId: number): Promise<MvaSettings> =>
  request<MvaSettings>(`/api/v1/companies/${companyId}/mva/andre-melding`, { method: 'DELETE' });

/** Record that another program filed the termin. Sends nothing to Skatteetaten. */
export const markMvaFiledElsewhere = (
  companyId: number,
  payload: {
    aar: number;
    termin: number;
    naering?: string | null;
    filed_on: string;
    amount?: string | null;
    voucher_id?: number | null;
    book_settlement?: boolean;
  },
): Promise<MvaFiling> =>
  json<MvaFiling>(`/api/v1/companies/${companyId}/mva/termin/annet-program`, 'POST', payload);

export interface MvaYearElsewhereResult {
  company_id: number;
  year: number;
  naering: string;
  marked_count: number;
  skipped_count: number;
  filings: MvaFiling[];
}

/** Mark every open ended VAT period in a year as filed from another program. */
export const markMvaYearFiledElsewhere = (
  companyId: number,
  payload: {
    aar: number;
    naering?: string | null;
    book_settlement?: boolean;
  },
): Promise<MvaYearElsewhereResult> =>
  json<MvaYearElsewhereResult>(`/api/v1/companies/${companyId}/mva/aar/annet-program`, 'POST', payload);

export interface WithdrawMvaElsewhereOptions {
  /** Also post a mirror reversal of any Myntos settlement voucher linked to this mark. */
  reverseSettlement?: boolean;
}

/** Take a «Sendt fra et annet program» statement back. */
export const withdrawMvaFiledElsewhere = (
  companyId: number,
  filingId: number,
  options?: WithdrawMvaElsewhereOptions,
): Promise<MvaFiling> =>
  json<MvaFiling>(
    `/api/v1/companies/${companyId}/mva/innsendinger/${filingId}/angre`,
    'POST',
    { reverse_settlement: Boolean(options?.reverseSettlement) },
  );

export const updateMvaSettings = (
  companyId: number,
  payload: { period_type?: string; category?: string },
): Promise<MvaSettings> =>
  json<MvaSettings>(`/api/v1/companies/${companyId}/mva/innstillinger`, 'PATCH', payload);

/**
 * Send the melding to Skatteetaten's validation. Files nothing.
 *
 * Needs the ID-porten login; rejects with 409 when there is none.
 */
export const checkMvaPeriod = (
  companyId: number,
  year: number,
  termin: number,
  merknad: string | null,
  naering?: string | null,
): Promise<MvaFiling> =>
  json<MvaFiling>(`/api/v1/companies/${companyId}/mva/termin/kontroll`, 'POST', {
    aar: year,
    termin,
    merknad,
    naering: naering || null,
  });

export interface ValidateAndSubmitMvaPayload {
  aar: number;
  termin: number;
  merknad?: string | null;
  naering?: string | null;
  bekreftet: boolean;
  fastsatt_merverdiavgift?: string | null;
}

/**
 * Validate the period's MVA-melding with Skatteetaten and submit immediately
 * through Altinn 3 when validation reports zero findings («ingen avvik»).
 *
 * Returns HTTP 200 with:
 * - `status === 'sendt' | 'mottatt'`: validated cleanly and submitted in one call;
 * - `status === 'validert'`: paused because Skatteetaten returned non-blocking
 *   warnings/findings (`avvikende skattemelding`), so Altinn 3 was not called;
 * - `status === 'avvist'`: blocked by Skatteetaten validation errors.
 */
export const validateAndSubmitMvaPeriod = (
  companyId: number,
  payload: ValidateAndSubmitMvaPayload,
): Promise<MvaFiling> =>
  json<MvaFiling>(`/api/v1/companies/${companyId}/mva/termin/send`, 'POST', {
    aar: payload.aar,
    termin: payload.termin,
    merknad: payload.merknad ?? null,
    naering: payload.naering || null,
    bekreftet: payload.bekreftet,
    fastsatt_merverdiavgift: payload.fastsatt_merverdiavgift ?? null,
  });

/**
 * Irreversible: files the checked melding with Skatteetaten through Altinn.
 *
 * `fastsatt` is the figure the person confirmed. The backend refuses unless it
 * is exactly the checked one, and refuses (`melding_changed`) if the ledger has
 * moved since the check.
 */
export const submitMvaFiling = (
  companyId: number,
  filingId: number,
  fastsatt: string,
): Promise<MvaFiling> =>
  json<MvaFiling>(`/api/v1/companies/${companyId}/mva/innsendinger/${filingId}/send`, 'POST', {
    fastsatt_merverdiavgift: fastsatt,
    bekreftet: true,
  });

/** Fetch the receipt and payment information that arrived after filing. */
export const fetchMvaFeedback = (companyId: number, filingId: number): Promise<MvaFiling> =>
  request<MvaFiling>(`/api/v1/companies/${companyId}/mva/innsendinger/${filingId}/tilbakemelding`, {
    method: 'POST',
  });

export const mvaPeriodXmlPath = (
  companyId: number,
  year: number,
  termin: number,
  naering?: string | null,
): string =>
  `/api/v1/companies/${companyId}/mva/termin/xml?aar=${year}&termin=${termin}${naeringQuery(naering)}`;

export const downloadMvaPeriodXml = (
  companyId: number,
  year: number,
  termin: number,
  naering?: string | null,
): Promise<Blob> => requestBlob(mvaPeriodXmlPath(companyId, year, termin, naering), { cache: 'no-store' });

export const mvaPeriodXmlUrl = (
  companyId: number,
  year: number,
  termin: number,
  naering?: string | null,
): string => `${API_BASE_URL}${mvaPeriodXmlPath(companyId, year, termin, naering)}`;

export const mvaFiledXmlPath = (companyId: number, filingId: number): string =>
  `/api/v1/companies/${companyId}/mva/innsendinger/${filingId}/melding.xml`;

export const downloadMvaFiledXml = (companyId: number, filingId: number): Promise<Blob> =>
  requestBlob(mvaFiledXmlPath(companyId, filingId), { cache: 'no-store' });

export const mvaFiledXmlUrl = (companyId: number, filingId: number): string =>
  `${API_BASE_URL}${mvaFiledXmlPath(companyId, filingId)}`;

/** One filing, with `unpaid` and `paid_by` answered. 404 `filing_not_found` for another company's. */
export const getMvaFiling = (companyId: number, filingId: number): Promise<MvaFiling> =>
  request<MvaFiling>(`/api/v1/companies/${companyId}/mva/innsendinger/${filingId}`);

export const mvaDocumentPath = (companyId: number, filingId: number, dataType: string): string =>
  `/api/v1/companies/${companyId}/mva/innsendinger/${filingId}/dokument?type=${encodeURIComponent(dataType)}`;

export const mvaDocumentUrl = (companyId: number, filingId: number, dataType: string): string =>
  `${API_BASE_URL}${mvaDocumentPath(companyId, filingId, dataType)}`;

export const downloadMvaDocument = (
  companyId: number,
  filingId: number,
  dataType: string,
): Promise<Blob> => requestBlob(mvaDocumentPath(companyId, filingId, dataType), { cache: 'no-store' });

export interface MvaRegisterStatus {
  company_id: number;
  orgnr: string | null;
  kilde: 'skatteetaten' | 'lokal';
  oppslag_status: 'hentet' | 'ikke_konfigurert' | 'utilgjengelig';
  melding: string | null;
  registered: boolean;
  register_status: string;
  registration_date: string | null;
  deregistration_date: string | null;
  category: string | null;
  categories: string[];
  period_type: string | null;
  fetched_at: string | null;
}

export interface MvaTermSubmissionStatus {
  year: number;
  termin: number | null;
  period_name: string | null;
  category: string | null;
  status: string;
  submitted_at: string | null;
  deadline: string | null;
  reference: string | null;
}

export interface MvaSubmissionStatus {
  company_id: number;
  orgnr: string | null;
  year: number;
  kilde: 'skatteetaten' | 'lokal';
  oppslag_status: 'hentet' | 'ikke_konfigurert' | 'utilgjengelig';
  melding: string | null;
  terms: MvaTermSubmissionStatus[];
  fetched_at: string | null;
}

/** Query Skatteetaten's mvaregisteravgiftssubjekt API (or local fallback when unconfigured). */
export const getMvaRegisterStatus = (companyId: number): Promise<MvaRegisterStatus> =>
  request<MvaRegisterStatus>(`/api/v1/companies/${companyId}/mva/registerstatus`);

/** Query Skatteetaten's mvameldinginnsendingstatus API for a year (or local fallback). */
export const getMvaSubmissionStatus = (
  companyId: number,
  year?: number,
): Promise<MvaSubmissionStatus> =>
  request<MvaSubmissionStatus>(
    `/api/v1/companies/${companyId}/mva/innsendingsstatus${year === undefined ? '' : `?year=${year}`}`,
  );

// --- Uttak, tap på krav og justering (mva-meldingens spesifikasjon) --------------

export type Spesifikasjon =
  | 'uttak'
  | 'tapPåKrav'
  | 'justering'
  | 'tilbakeføringAvInngåendeMerverdiavgift';

export interface Adjustment {
  id: number;
  voucher_no: string;
  occurred_on: string;
  spesifikasjon: Spesifikasjon;
  tax_code: string;
  /** Signed as the melding signs it: positive is owed, negative is credited. */
  merverdiavgift: string;
  grunnlag: string | null;
  account_number: string;
  account_description: string;
  description: string;
  is_reversal: boolean;
  reversed_by_id: number | null;
}

export interface AdjustmentList {
  year: number;
  kinds: { spesifikasjon: Spesifikasjon; tax_codes: string[]; default_account: string }[];
  entries: Adjustment[];
}

export const listAdjustments = (companyId: number, year: number): Promise<AdjustmentList> =>
  request<AdjustmentList>(`/api/v1/companies/${companyId}/mva/spesifikasjoner?aar=${year}`);

export const recordAdjustment = (
  companyId: number,
  payload: {
    spesifikasjon: Spesifikasjon;
    occurred_on: string;
    tax_code: string;
    amount: string;
    description: string;
    account_number?: string | null;
    party_id?: number | null;
  },
): Promise<Adjustment> =>
  json<Adjustment>(`/api/v1/companies/${companyId}/mva/spesifikasjoner`, 'POST', payload);

export const reverseAdjustment = (companyId: number, adjustmentId: number): Promise<Adjustment> =>
  json<Adjustment>(
    `/api/v1/companies/${companyId}/mva/spesifikasjoner/${adjustmentId}/reversering`,
    'POST',
    {},
  );

export interface TransferCodeOption {
  code: string;
  description: string;
  side: string;
  rate_percent: string;
  default_account: string;
}

export interface TermTransfer {
  company_id: number;
  id: number;
  from_voucher_id: number;
  from_voucher_no: string;
  from_date: string;
  from_termin_label: string;
  to_voucher_id: number;
  to_voucher_no: string;
  to_date: string;
  to_termin_label: string;
  tax_code: string;
  side: string;
  basis: string;
  vat_amount: string;
  account_number: string;
  account_description: string;
  description: string;
  is_reversed: boolean;
  reversed_by_from_id: number | null;
  reversed_by_to_id: number | null;
}

export interface Code6Reclassification {
  company_id: number;
  id: number;
  voucher_no: string;
  occurred_on: string;
  termin_label: string;
  tax_code: string;
  basis: string;
  account_number: string;
  account_description: string;
  description: string;
  is_reversal: boolean;
  reversed_by_id: number | null;
}

export interface ReclassificationList {
  company_id: number;
  year: number;
  transfer_codes: TransferCodeOption[];
  term_transfers: TermTransfer[];
  code6_reclassifications: Code6Reclassification[];
}

export const listVatReclassifications = (
  companyId: number,
  year: number,
): Promise<ReclassificationList> =>
  request<ReclassificationList>(`/api/v1/companies/${companyId}/mva/omposteringer?aar=${year}`);

export const recordVatTermTransfer = (
  companyId: number,
  payload: {
    from_date: string;
    to_date: string;
    tax_code: string;
    basis: string;
    description: string;
    account_number?: string | null;
  },
): Promise<TermTransfer> =>
  json<TermTransfer>(`/api/v1/companies/${companyId}/mva/terminflytting`, 'POST', payload);

export const reverseVatTermTransfer = (
  companyId: number,
  transferId: number,
): Promise<TermTransfer> =>
  json<TermTransfer>(
    `/api/v1/companies/${companyId}/mva/terminflytting/${transferId}/reversering`,
    'POST',
    {},
  );

export const recordCode6Reclassification = (
  companyId: number,
  payload: {
    occurred_on: string;
    amount: string;
    description: string;
    account_number?: string | null;
  },
): Promise<Code6Reclassification> =>
  json<Code6Reclassification>(
    `/api/v1/companies/${companyId}/mva/omsetning-kode6`,
    'POST',
    payload,
  );

export const reverseCode6Reclassification = (
  companyId: number,
  reclassificationId: number,
): Promise<Code6Reclassification> =>
  json<Code6Reclassification>(
    `/api/v1/companies/${companyId}/mva/omsetning-kode6/${reclassificationId}/reversering`,
    'POST',
    {},
  );
