import { API_BASE_URL, json, request } from './core';

// --- Aksjeeierbok og aksjonærregisteroppgaven (RF-1086) --------------------------

export interface AksjonaerFinding {
  severity: 'feil' | 'merknad';
  code: string;
  message: string;
}

export interface ShareClassSnapshot {
  shares: number;
  par_value: string;
  share_capital: string;
  paid_in_capital: string;
  paid_in_premium: string;
}

export interface ShareEventLine {
  id: number;
  shareholder_id: number;
  shareholder_name: string;
  role: 'mottaker' | 'avgiver';
  shares: number;
  amount: string | null;
  paid_in_premium: string | null;
  withholding_tax: string | null;
  withholding_tax_rate: number | null;
  withholding_tax_country: string | null;
  counterparty_national_id_masked: string | null;
  counterparty_orgnr: string | null;
}

export interface ShareEvent {
  id: number;
  company_id: number;
  share_class_id: number;
  share_class_code: string;
  event_type: string;
  subtype: string | null;
  event_date: string;
  description: string | null;
  total_shares: number | null;
  par_value_after: string | null;
  total_amount: string | null;
  premium_amount: string | null;
  amount_per_share: string | null;
  details?: Record<string, unknown> | null;
  lines: ShareEventLine[];
}

export interface ShareholderHolding {
  shareholder_id: number;
  kind: 'person' | 'selskap' | 'utenlandsk';
  name: string;
  national_id_masked: string | null;
  has_national_id: boolean;
  orgnr: string | null;
  foreign_id: string | null;
  country_code: string;
  is_own_shares: boolean;
  opening_shares: number;
  closing_shares: number;
  ownership_percent: string;
  dividends_total: string;
}

export interface ShareClassYear {
  id: number;
  company_id: number;
  code: string;
  name: string;
  isin: string | null;
  opening_year: number | null;
  opening_shares: number;
  opening_par_value: string;
  opening_share_capital: string;
  opening_paid_in_capital: string;
  opening_paid_in_premium: string;
  opening: ShareClassSnapshot;
  closing: ShareClassSnapshot;
  liquidated: boolean;
  blocked: boolean;
  findings: AksjonaerFinding[];
  shareholders: ShareholderHolding[];
}

export interface ShareClass {
  id: number;
  company_id: number;
  code: string;
  name: string;
  isin: string | null;
  opening_year: number | null;
  opening_shares: number;
  opening_par_value: string;
  opening_share_capital: string;
  opening_paid_in_capital: string;
  opening_paid_in_premium: string;
}

export interface Shareholder {
  id: number;
  company_id: number;
  kind: 'person' | 'selskap' | 'utenlandsk';
  name: string;
  national_id_masked: string | null;
  has_national_id: boolean;
  orgnr: string | null;
  foreign_id: string | null;
  address: string | null;
  postal_code: string | null;
  city: string | null;
  country_code: string;
  email: string | null;
  is_own_shares: boolean;
  opening_holdings: Record<string, number>;
}

export interface AksjonaerFilingDocument {
  document_type: string;
  filename: string;
  content_type: string;
  byte_size: number;
  fetched_at: string;
}

export interface AksjonaerFiling {
  id: number;
  company_id: number;
  share_class_id: number | null;
  share_class_code: string;
  year: number;
  status: 'sendt' | 'bekreftet' | 'feilet';
  underskjema_count: number;
  hovedskjema_id: string | null;
  leveranse_referanse: string | null;
  dialog_id: string | null;
  forsendelse_id: string | null;
  contact_email: string | null;
  contact_name: string | null;
  findings: AksjonaerFinding[];
  submitted_at: string;
  error: string | null;
  documents: AksjonaerFilingDocument[];
}

export interface AksjonaerCodes {
  share_classes: Record<string, string>;
  utbytte_subtypes: Record<string, string>;
  emisjon_subtypes: Record<string, string>;
  overdragelse_subtypes: Record<string, string>;
  fondsemisjon_subtypes: Record<string, string>;
  kapitalforhoyelse_palydende_subtypes: Record<string, string>;
  kapitalnedsettelse_subtypes: Record<string, string>;
  likvidasjon_subtypes: Record<string, string>;
  fusjon_tilgang_subtypes: Record<string, string>;
  fisjon_tilgang_subtypes: Record<string, string>;
  fusjon_avgang_subtypes: Record<string, string>;
  fisjon_avgang_subtypes: Record<string, string>;
  utfisjonering_subtypes: Record<string, string>;
  klasseendring_subtypes: Record<string, string>;
  tilbakebetaling_kapital_subtypes: Record<string, string>;
}

export interface RegisterRoleCandidate {
  name: string;
  role_code: string;
  role_description: string;
  group: string;
  orgnr: string | null;
  kind: 'person' | 'selskap';
}

export interface RegisterPrefill {
  fetched_at: string;
  established_on: string | null;
  registered_in_foretaksregisteret_on: string | null;
  share_capital: string | null;
  currency: string | null;
  shares: number | null;
  par_value: string | null;
  par_value_exact: boolean;
  newly_founded_in_year: boolean;
  role_candidates: RegisterRoleCandidate[];
}

export interface BookedDividendHint {
  id: number;
  decision_date: string;
  fiscal_year: number;
  kind: string;
  total_amount: string;
  notes: string | null;
}

export interface AksjonaerYear {
  company_id: number;
  company_name: string;
  orgnr: string | null;
  organisation_form: string | null;
  year: number;
  submission_available: boolean;
  systembruker_approved: boolean;
  contact_email_default: string | null;
  contact_name_default: string | null;
  contact_role_default: string | null;
  contact_phone_default: string | null;
  company_opening_capital: string;
  company_closing_capital: string;
  ledger_share_capital: string | null;
  classes: ShareClassYear[];
  shareholders: Shareholder[];
  events: ShareEvent[];
  findings: AksjonaerFinding[];
  blocked: boolean;
  filings: AksjonaerFiling[];
  codes: AksjonaerCodes;
  register_prefill: RegisterPrefill | null;
  booked_dividends: BookedDividendHint[];
}

export interface AksjonaerPrefillResult {
  company_id: number;
  year: number;
  oppgave_status: string | null;
  share_classes_imported: number;
  shareholders_imported: number;
}

export interface RegisterPrefillImportResult {
  company_id: number;
  year: number;
  register_prefill: RegisterPrefill;
  share_class_created: boolean;
  share_class: ShareClass | null;
}

export interface ShareClassPayload {
  code?: string;
  name?: string;
  isin?: string | null;
  clear_isin?: boolean;
  opening_year?: number | null;
  clear_opening_year?: boolean;
  opening_shares?: number;
  opening_par_value?: string;
  opening_share_capital?: string;
  opening_paid_in_capital?: string;
  opening_paid_in_premium?: string;
}

export interface ShareholderPayload {
  kind?: 'person' | 'selskap' | 'utenlandsk';
  name?: string;
  national_id?: string | null;
  orgnr?: string | null;
  foreign_id?: string | null;
  address?: string | null;
  postal_code?: string | null;
  city?: string | null;
  country_code?: string;
  email?: string | null;
  is_own_shares?: boolean;
  opening_holdings?: Record<number, number>;
}

export interface ShareEventLinePayload {
  shareholder_id: number;
  role?: 'mottaker' | 'avgiver';
  shares?: number;
  amount?: string | null;
  paid_in_premium?: string | null;
  withholding_tax?: string | null;
  withholding_tax_rate?: number | null;
  withholding_tax_country?: string | null;
  counterparty_national_id?: string | null;
  counterparty_orgnr?: string | null;
}

export interface ShareEventPayload {
  share_class_id: number;
  event_type: string;
  subtype?: string | null;
  event_date: string;
  description?: string | null;
  total_shares?: number | null;
  par_value_after?: string | null;
  total_amount?: string | null;
  premium_amount?: string | null;
  amount_per_share?: string | null;
  details?: Record<string, unknown> | null;
  lines: ShareEventLinePayload[];
}

export const getAksjonaer = (companyId: number, year?: number): Promise<AksjonaerYear> => {
  const query = year !== undefined ? `?aar=${year}` : '';
  return request<AksjonaerYear>(`/api/v1/companies/${companyId}/aksjonaer${query}`);
};

export const createShareClass = (
  companyId: number,
  payload: ShareClassPayload,
): Promise<ShareClass> =>
  json<ShareClass>(`/api/v1/companies/${companyId}/aksjonaer/aksjeklasser`, 'POST', payload);

export const updateShareClass = (
  companyId: number,
  shareClassId: number,
  payload: ShareClassPayload,
): Promise<ShareClass> =>
  json<ShareClass>(
    `/api/v1/companies/${companyId}/aksjonaer/aksjeklasser/${shareClassId}`,
    'PATCH',
    payload,
  );

export const deleteShareClass = (companyId: number, shareClassId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/aksjonaer/aksjeklasser/${shareClassId}`, {
    method: 'DELETE',
  });

export const createShareholder = (
  companyId: number,
  payload: ShareholderPayload,
): Promise<Shareholder> =>
  json<Shareholder>(`/api/v1/companies/${companyId}/aksjonaer/aksjonaerer`, 'POST', payload);

export const updateShareholder = (
  companyId: number,
  shareholderId: number,
  payload: ShareholderPayload,
): Promise<Shareholder> =>
  json<Shareholder>(
    `/api/v1/companies/${companyId}/aksjonaer/aksjonaerer/${shareholderId}`,
    'PATCH',
    payload,
  );

export const deleteShareholder = (companyId: number, shareholderId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/aksjonaer/aksjonaerer/${shareholderId}`, {
    method: 'DELETE',
  });

export const createShareEvent = (
  companyId: number,
  payload: ShareEventPayload,
): Promise<ShareEvent> =>
  json<ShareEvent>(`/api/v1/companies/${companyId}/aksjonaer/hendelser`, 'POST', payload);

export const deleteShareEvent = (companyId: number, eventId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/aksjonaer/hendelser/${eventId}`, {
    method: 'DELETE',
  });

export const importAksjonaerPrefill = (
  companyId: number,
  year: number,
): Promise<AksjonaerPrefillResult> =>
  json<AksjonaerPrefillResult>(`/api/v1/companies/${companyId}/aksjonaer/prefill`, 'POST', {
    aar: year,
  });

export const fetchAksjonaerFromRegister = (
  companyId: number,
  year: number,
  createShareClass = false,
): Promise<RegisterPrefillImportResult> =>
  json<RegisterPrefillImportResult>(
    `/api/v1/companies/${companyId}/aksjonaer/hent-fra-register`,
    'POST',
    {
      aar: year,
      opprett_aksjeklasse: createShareClass,
    },
  );

export const importAksjonaerXml = (
  companyId: number,
  year: number,
  files: readonly File[],
): Promise<AksjonaerPrefillResult> => {
  const form = new FormData();
  form.append('aar', String(year));
  for (const file of files) form.append('files', file);
  return request<AksjonaerPrefillResult>(
    `/api/v1/companies/${companyId}/aksjonaer/importer-xml`,
    { method: 'POST', body: form },
  );
};

export const sendAksjonaer = (
  companyId: number,
  payload: {
    aar: number;
    share_class_id?: number | null;
    contact_email?: string | null;
    contact_name?: string | null;
    contact_role?: string | null;
    contact_phone?: string | null;
    bekreftet: boolean;
  },
): Promise<AksjonaerFiling> =>
  json<AksjonaerFiling>(`/api/v1/companies/${companyId}/aksjonaer/send`, 'POST', payload);

export const aksjonaerXmlUrl = (
  companyId: number,
  year: number,
  klasse: string,
  skjema: 'hovedskjema' | 'underskjema',
  aksjonaerId?: number,
): string => {
  const params = new URLSearchParams({ aar: String(year), klasse, skjema });
  if (aksjonaerId !== undefined) params.set('aksjonaer_id', String(aksjonaerId));
  return `${API_BASE_URL}/api/v1/companies/${companyId}/aksjonaer/xml?${params.toString()}`;
};

export const aksjonaerDocumentUrl = (
  companyId: number,
  filingId: number,
  documentType: string,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/aksjonaer/innsendinger/${filingId}/dokument?type=${encodeURIComponent(documentType)}`;

export const aksjeeierbokPdfUrl = (companyId: number, year: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/aksjonaer/aksjeeierbok.pdf?aar=${year}`;

// --- Årsregnskap til Regnskapsregisteret (RR-0002) --------------------------------

export interface AarsregnskapFinding {
  severity: 'feil' | 'merknad';
  code: string;
  message: string;
}

export interface AarsregnskapLine {
  key: string;
  label: string;
  kind: 'post' | 'sum';
  section: string;
  orid_current: number | null;
  orid_prior: number | null;
  current: number;
  prior: number | null;
  note_ref: string | null;
  editable_prior: boolean;
  accounts?: string[];
}

export interface AarsregnskapAccountAssignment {
  account_number: string;
  description: string;
  statement: 'resultat' | 'balanse';
  default_key: string;
  mapped_key: string;
  is_custom: boolean;
  amount: number;
}

export interface AarsregnskapLineOption {
  key: string;
  label: string;
}

export interface AarsregnskapPriorImportResult {
  source: string;
  source_year: number | null;
  lines_imported: number;
  notes: string[];
  overview: AarsregnskapOverview;
}

export interface AarsregnskapShareholderSummary {
  name: string;
  shares: number;
  ownership_percent: string;
  share_class: string;
}

export interface AarsregnskapFixedAssetNote {
  tangible_opening_cost: number;
  tangible_additions: number;
  tangible_disposals: number;
  tangible_closing_cost: number;
  tangible_year_depreciation: number;
  tangible_accumulated_depreciation: number;
  tangible_carrying_value: number;
  intangible_opening_cost: number;
  intangible_additions: number;
  intangible_disposals: number;
  intangible_closing_cost: number;
  intangible_year_depreciation: number;
  intangible_accumulated_depreciation: number;
  intangible_carrying_value: number;
}

export interface AarsregnskapCustomNote {
  tittel: string;
  tekst: string;
}

export interface AarsregnskapNotes {
  regnskapsprinsipper: string;
  usikkerhet_fortsatt_drift: boolean;
  usikkerhet_fortsatt_drift_tekst: string;
  antall_aarsverk: string;
  har_otp_plikt: boolean;
  otp_tekst: string;
  lonn_aarets: number;
  lonn_fjoraarets: number | null;
  arbeidsgiveravgift_aarets: number;
  arbeidsgiveravgift_fjoraarets: number | null;
  pensjon_aarets: number;
  pensjon_fjoraarets: number | null;
  andre_ytelser_aarets: number;
  andre_ytelser_fjoraarets: number | null;
  sum_lonnskostnad_aarets: number;
  sum_lonnskostnad_fjoraarets: number | null;
  lonnskostnad_fritekst: string;
  aksjekapital_tekst: string;
  antall_aksjer: number | null;
  paalydende: string | null;
  aksjonaerer: AarsregnskapShareholderSummary[];
  egne_aksjer_antall: number;
  anleggsmidler: AarsregnskapFixedAssetNote;
  anleggsmidler_fritekst: string;
  bundne_bankinnskudd: number;
  gjeld_over_fem_aar: number;
  pantstillelser_gjeld: number;
  pantsatte_eiendeler_verdi: number;
  garantiforpliktelser: number;
  gjeld_fritekst: string;
  laan_til_styret: number;
  laan_til_daglig_leder: number;
  sikkerhet_styret: number;
  sikkerhet_daglig_leder: number;
  laan_rentesats_styret: string | null;
  laan_rentesats_daglig_leder: string | null;
  laan_vilkaar_styret: string;
  laan_vilkaar_daglig_leder: string;
  laan_fritekst: string;
  egenkapital_ib: number;
  egenkapital_aarsresultat: number;
  egenkapital_utbytte: number;
  egenkapital_andre_endringer: number;
  egenkapital_ub: number;
  skatt_tekst: string;
  ytterligere_opplysninger: string;
  egendefinerte_noter: AarsregnskapCustomNote[];
}

export interface AarsregnskapBoardMember {
  name: string;
  role: string;
}

export interface AarsregnskapDraftSettings {
  small_company: boolean;
  is_parent: boolean;
  consolidated: boolean;
  winding_up_accounts: boolean;
  auditor_elected_out: boolean;
  prepared_by_external_accountant: boolean;
  external_accountant_assistance: boolean;
  approval_date: string | null;
  confirming_representative: string | null;
  contact_email: string | null;
  board_meeting_date: string | null;
  board_place: string | null;
  board_members: AarsregnskapBoardMember[];
  general_meeting_date: string | null;
  general_meeting_place: string | null;
  general_meeting_chair: string | null;
  general_meeting_cosigner: string | null;
  dividend_proposed: string;
  prior_year_overrides: Record<string, number>;
  account_mapping?: Record<string, string>;
}

export interface AarsregnskapFilingDocument {
  id: number;
  document_type: string;
  filename: string;
  content_type: string;
  byte_size: number;
  sha256: string;
  fetched_at: string;
}

export type AarsregnskapFilingStatus = 'klargjort' | 'laast' | 'signert' | 'mottatt' | 'feilet';

export interface AarsregnskapFiling {
  id: number;
  year: number;
  status: AarsregnskapFilingStatus;
  auth_method: 'systembruker' | 'id_porten';
  altinn_instance_id: string | null;
  hovedskjema_data_id: string | null;
  underskjema_data_id: string | null;
  altinn_portal_url: string | null;
  content_hash: string;
  stale: boolean;
  aarsresultat: string;
  sum_eiendeler: string;
  sum_egenkapital: string;
  fastsettelsedato: string | null;
  bekreftende_representant: string | null;
  validation_issues: Record<string, unknown>[];
  findings: AarsregnskapFinding[];
  signed_by_name: string | null;
  created_at: string;
  locked_at: string | null;
  signed_at: string | null;
  receipt_received_at: string | null;
  error: string | null;
  documents: AarsregnskapFilingDocument[];
}

export interface AarsregnskapOverview {
  company_id: number;
  orgnr: string | null;
  company_name: string;
  organisation_form: string | null;
  year: number;
  start_date: string;
  end_date: string;
  year_closed: boolean;
  brreg_last_submitted_year?: number | null;
  has_prior_year_in_books: boolean;
  uses_prior_year_overrides: boolean;
  driftsinntekter: number;
  driftsresultat: number;
  resultat_for_skatt: number;
  skattekostnad: number;
  aarsresultat: number;
  sum_anleggsmidler: number;
  sum_omlopsmidler: number;
  sum_eiendeler: number;
  sum_innskutt_egenkapital: number;
  sum_opptjent_egenkapital: number;
  sum_egenkapital: number;
  sum_langsiktig_gjeld: number;
  sum_kortsiktig_gjeld: number;
  sum_gjeld: number;
  sum_egenkapital_og_gjeld: number;
  balance_diff: number;
  rounding_adjustment: number;
  content_hash: string;
  result_lines: AarsregnskapLine[];
  disposition_lines: AarsregnskapLine[];
  balance_asset_lines: AarsregnskapLine[];
  balance_equity_liability_lines: AarsregnskapLine[];
  off_balance_lines: AarsregnskapLine[];
  account_assignments?: AarsregnskapAccountAssignment[];
  available_result_lines?: AarsregnskapLineOption[];
  available_balance_lines?: AarsregnskapLineOption[];
  draft: AarsregnskapDraftSettings;
  notes: AarsregnskapNotes;
  findings: AarsregnskapFinding[];
  blocked: boolean;
  submission_available: boolean;
  systembruker_available: boolean;
  systembruker_approved: boolean;
  id_porten_available: boolean;
  id_porten_logged_in: boolean;
  filings: AarsregnskapFiling[];
}

export interface SaveAarsregnskapDraftPayload {
  aar: number;
  small_company?: boolean;
  is_parent?: boolean;
  consolidated?: boolean;
  winding_up_accounts?: boolean;
  auditor_elected_out?: boolean;
  prepared_by_external_accountant?: boolean;
  external_accountant_assistance?: boolean;
  approval_date?: string | null;
  confirming_representative?: string | null;
  contact_email?: string | null;
  board_meeting_date?: string | null;
  board_place?: string | null;
  board_members?: AarsregnskapBoardMember[];
  general_meeting_date?: string | null;
  general_meeting_place?: string | null;
  general_meeting_chair?: string | null;
  general_meeting_cosigner?: string | null;
  dividend_proposed?: string;
  prior_year_overrides?: Record<string, number | null>;
  account_mapping?: Record<string, string | null>;
  notes?: Record<string, unknown>;
}

export const getAarsregnskap = (
  companyId: number,
  year?: number,
): Promise<AarsregnskapOverview> => {
  const query = year !== undefined ? `?aar=${year}` : '';
  return request<AarsregnskapOverview>(`/api/v1/companies/${companyId}/aarsregnskap${query}`);
};

export const saveAarsregnskapDraft = (
  companyId: number,
  payload: SaveAarsregnskapDraftPayload,
): Promise<AarsregnskapOverview> =>
  json<AarsregnskapOverview>(`/api/v1/companies/${companyId}/aarsregnskap`, 'PUT', payload);

export const fetchAarsregnskapFromBrreg = (
  companyId: number,
  year: number,
): Promise<AarsregnskapPriorImportResult> =>
  json<AarsregnskapPriorImportResult>(
    `/api/v1/companies/${companyId}/aarsregnskap/hent-brreg`,
    'POST',
    { aar: year },
  );

export const importAarsregnskapPriorFiles = (
  companyId: number,
  year: number,
  files: readonly File[],
): Promise<AarsregnskapPriorImportResult> => {
  const form = new FormData();
  form.append('aar', String(year));
  for (const file of files) form.append('files', file);
  return request<AarsregnskapPriorImportResult>(
    `/api/v1/companies/${companyId}/aarsregnskap/importer-fjoraret`,
    { method: 'POST', body: form },
  );
};

export const prepareAarsregnskapSystembruker = (
  companyId: number,
  payload: {
    aar: number;
    aarsresultat: number;
    sum_eiendeler: number;
    bekreftet: boolean;
    laas?: boolean;
    legg_ved_pdf?: boolean;
  },
): Promise<AarsregnskapFiling> =>
  json<AarsregnskapFiling>(`/api/v1/companies/${companyId}/aarsregnskap/klargjor`, 'POST', payload);

export const sendAarsregnskapIdPorten = (
  companyId: number,
  payload: {
    aar: number;
    aarsresultat: number;
    sum_eiendeler: number;
    bekreftet: boolean;
    laas?: boolean;
    signer_direkte?: boolean;
    legg_ved_pdf?: boolean;
  },
): Promise<AarsregnskapFiling> =>
  json<AarsregnskapFiling>(`/api/v1/companies/${companyId}/aarsregnskap/send`, 'POST', payload);

export const signAarsregnskapFiling = (
  companyId: number,
  filingId: number,
  payload: { bekreftet: boolean; sjekk_endringer?: boolean },
): Promise<AarsregnskapFiling> =>
  json<AarsregnskapFiling>(
    `/api/v1/companies/${companyId}/aarsregnskap/innsendinger/${filingId}/signer`,
    'POST',
    payload,
  );

export const refreshAarsregnskapStatus = (
  companyId: number,
  filingId: number,
): Promise<AarsregnskapFiling> =>
  request<AarsregnskapFiling>(
    `/api/v1/companies/${companyId}/aarsregnskap/innsendinger/${filingId}/status`,
    { method: 'POST' },
  );

export const aarsregnskapXmlUrl = (
  companyId: number,
  year: number,
  part: 'hovedskjema' | 'underskjema',
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/aarsregnskap/xml?aar=${year}&del=${part}`;

export const aarsregnskapPdfUrl = (
  companyId: number,
  year: number,
  doc: 'aarsregnskap' | 'styreprotokoll' | 'generalforsamling',
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/aarsregnskap/pdf?aar=${year}&dokument=${doc}`;

export const aarsregnskapDocumentUrl = (
  companyId: number,
  filingId: number,
  documentType: string,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/aarsregnskap/innsendinger/${filingId}/dokument?type=${encodeURIComponent(documentType)}`;
