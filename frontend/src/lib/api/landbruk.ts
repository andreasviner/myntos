import { json, request } from './core';
import type { YearFinding } from './ledger';

// --- Landbruk: the farming add-on ---------------------------------------------------

/**
 * Whether the books have the farming add-on, and why.
 *
 * `source` is `naeringskode` when the company's næringskode decided (01 and 02
 * have it unless somebody said no) and `valgt` when a person did.
 */
export interface Landbruk {
  enabled: boolean;
  source: 'naeringskode' | 'valgt';
  industry_code: string | null;
  /** The add-on's accounts the kontoplan does not have yet. */
  missing_accounts: string[];
  /** Set by a switch: what it added, and what it left alone under the same number. */
  added_accounts: string[];
  kept_accounts: string[];
}

export const getLandbruk = (companyId: number): Promise<Landbruk> =>
  request<Landbruk>(`/api/v1/companies/${companyId}/landbruk`);

/** `true` on, `false` off, `null` to hand the decision back to the næringskode. */
export const setLandbruk = (companyId: number, enabled: boolean | null): Promise<Landbruk> =>
  json<Landbruk>(`/api/v1/companies/${companyId}/landbruk`, 'PUT', { enabled });

// --- Landbruk: the year-end count and private uttak ---------------------------------
//
// Review-then-post, as the opening balance: the values, the VAT and the voucher
// are the backend's (`…/kontroll`), never computed here. The year is a query or
// body field, so the company id stays the only id in a path.

export type CountKind = 'buskap' | 'egenprodusert' | 'innkjopt';
export type CountValuation = 'normalverdi' | 'snitt' | 'kostpris' | 'verdsatt';

/** Which year's takseringsregler the catalogue is from, and whether the year asked for is out. */
export interface FarmRates {
  year: number;
  published: boolean;
  source: string;
  url: string;
}

export interface CountCategory {
  code: string;
  kind: CountKind;
  label: string;
  unit: string;
  value: string | null;
  valuation: CountValuation;
  species: string | null;
  adult: boolean;
  nibio: string | null;
}

/** One row as typed. Quantities and values are decimal strings. */
export interface CountLineInput {
  side: 'inngaende' | 'utgaende';
  category: string;
  quantity: string;
  description?: string;
  kind?: CountKind | null;
  unit?: string | null;
  valuation?: CountValuation | null;
  unit_value?: string | null;
  account_number?: string | null;
}

export interface CountLine {
  side: 'inngaende' | 'utgaende';
  kind: CountKind;
  category: string;
  label: string;
  description: string;
  quantity: string;
  unit: string;
  valuation: string;
  unit_value: string;
  value: string;
  account_number: string;
  nibio: string | null;
}

export interface CountKindTotal {
  kind: CountKind;
  naeringsspesifikasjon: string;
  opening: string;
  closing: string;
}

export interface CountAccountChange {
  account_number: string;
  account_description: string | null;
  kind: CountKind;
  booked: string;
  counted: string;
  change: string;
  opening_booked: string;
  opening_counted: string;
}

export interface FarmVoucherLine {
  account_number: string;
  description: string;
  debit: string;
  credit: string;
}

export interface CountReview {
  company_id: number;
  year: number;
  counted_on: string | null;
  opening_source: string;
  opening: CountLine[];
  closing: CountLine[];
  accounts: CountAccountChange[];
  voucher_lines: FarmVoucherLine[];
  totals: CountKindTotal[];
  postable: boolean;
  findings: YearFinding[];
}

export interface FarmCount {
  company_id: number;
  id: number;
  year: number;
  counted_on: string;
  opening_source: string;
  withdrawn: boolean;
  corrects_id: number | null;
  voucher_id: number | null;
  voucher_no: string | null;
  created_at: string;
  opening: CountLine[];
  closing: CountLine[];
  totals: CountKindTotal[];
}

export interface CountState {
  company_id: number;
  year: number;
  counted_on: string | null;
  allowed: boolean;
  refusal: string | null;
  rates: FarmRates;
  categories: CountCategory[];
  /** `forrige_telling`: last year's closing rows, unchanged; `oppgitt`: typed. */
  opening_source: 'forrige_telling' | 'oppgitt';
  opening: CountLine[];
  booked: { account_number: string; account_description: string; kind: CountKind; balance: string }[];
  standing: FarmCount | null;
  history: FarmCount[];
}

const countPath = (companyId: number): string => `/api/v1/companies/${companyId}/landbruk/telling`;

export const getCountState = (companyId: number, year: number): Promise<CountState> =>
  request<CountState>(`${countPath(companyId)}?aar=${year}`);

export const reviewCount = (companyId: number, year: number, lines: CountLineInput[]): Promise<CountReview> =>
  json<CountReview>(`${countPath(companyId)}/kontroll`, 'POST', { aar: year, lines });

/** Posts the count; `correct` reverses the standing one and replaces it. */
export const postCount = (
  companyId: number,
  year: number,
  lines: CountLineInput[],
  correct: boolean,
): Promise<FarmCount> => json<FarmCount>(countPath(companyId), 'POST', { aar: year, lines, korriger: correct });

export const withdrawCount = (companyId: number, year: number): Promise<FarmCount> =>
  json<FarmCount>(`${countPath(companyId)}/reversering`, 'POST', { aar: year });

export interface UttakProduct {
  code: string;
  label: string;
  unit: string;
  /** The norm per unit, or null for omsetningsverdi (the person states it). */
  value: string | null;
  account: string;
  food: boolean;
  note: string;
}

export interface UttakLineInput {
  product: string;
  quantity: string;
  description?: string;
  unit_value?: string | null;
  unit?: string | null;
  account_number?: string | null;
}

export interface UttakLine {
  product: string;
  label: string;
  description: string;
  quantity: string;
  unit: string;
  unit_value: string;
  value: string;
  account_number: string;
  tax_code: string | null;
  vat_rate: string | null;
  vat: string;
  vat_reason: 'fritatt' | 'avgiftspliktig' | 'uregistrert';
}

export interface UttakReview {
  company_id: number;
  year: number;
  occurred_on: string | null;
  lines: UttakLine[];
  total_value: string;
  total_vat: string;
  postable: boolean;
  findings: YearFinding[];
}

export interface FarmUttak {
  company_id: number;
  id: number;
  year: number;
  occurred_on: string;
  withdrawn: boolean;
  corrects_id: number | null;
  voucher_id: number | null;
  voucher_no: string | null;
  created_at: string;
  lines: UttakLine[];
  total_value: string;
  total_vat: string;
}

export interface UttakState {
  company_id: number;
  year: number;
  occurred_on: string | null;
  allowed: boolean;
  refusal: string | null;
  rates: FarmRates;
  products: UttakProduct[];
  standing: FarmUttak | null;
  history: FarmUttak[];
}

const uttakPath = (companyId: number): string => `/api/v1/companies/${companyId}/landbruk/uttak`;

export const getUttakState = (companyId: number, year: number): Promise<UttakState> =>
  request<UttakState>(`${uttakPath(companyId)}?aar=${year}`);

export const reviewUttak = (
  companyId: number,
  year: number,
  lines: UttakLineInput[],
  date: string | null,
): Promise<UttakReview> =>
  json<UttakReview>(`${uttakPath(companyId)}/kontroll`, 'POST', { aar: year, dato: date, lines });

export const postUttak = (
  companyId: number,
  year: number,
  lines: UttakLineInput[],
  date: string | null,
  correct: boolean,
): Promise<FarmUttak> =>
  json<FarmUttak>(uttakPath(companyId), 'POST', { aar: year, dato: date, lines, korriger: correct });

export const withdrawUttak = (companyId: number, year: number): Promise<FarmUttak> =>
  json<FarmUttak>(`${uttakPath(companyId)}/reversering`, 'POST', { aar: year });

// --- Landbruk ENK tax cards (jordbrukskonto, tømmerkonto, jordbruksfradrag) ---------

export interface JordbrukskontoState {
  aktiv: boolean;
  inngaaende_saldo: string;
  overfoert_fra_drift: string;
  grunnlag: string;
  lovfestet_sats: string;
  min_sats: string;
  max_sats: string;
  valgt_sats: string;
  inntektsfoering: string;
  fradragsfoering: string;
  utgaaende_saldo: string;
  skattemessig_effekt: string;
}

export interface ToemmerkontoState {
  aktiv: boolean;
  inngaaende_saldo: string;
  overfoert_fra_skogbruk: string;
  grunnlag: string;
  lovfestet_sats: string;
  min_sats: string;
  max_sats: string;
  valgt_sats: string;
  inntektsfoering: string;
  fradragsfoering: string;
  utgaaende_saldo: string;
  skattemessig_effekt: string;
}

export interface JordbruksfradragRates {
  year: number;
  bunnfradrag: string;
  tilleggssats_prosent: string;
  maksimalt_fradrag: string;
  kilde: string;
}

export interface JordbruksfradragState {
  vilkaar_oppfylt: boolean;
  grunnlag_fra_regnskap: string;
  grunnlag_overstyrt: string | null;
  grunnlag: string;
  grunnlag_kilde: string;
  satser: JordbruksfradragRates;
  satser_publisert: boolean;
  totalt_fradrag: string;
  ektefelle_andel_prosent: string;
  innehaver_andel_prosent: string;
  innehaver_fradrag: string;
  ektefelle_fradrag: string;
}

export interface FarmTaxCardState {
  company_id: number;
  year: number;
  allowed: boolean;
  refusal: string | null;
  saved: boolean;
  driftsenhet: string;
  kommunenummer: string | null;
  regnskapsresultat: string;
  jordbrukskonto: JordbrukskontoState;
  toemmerkonto: ToemmerkontoState;
  jordbruksfradrag: JordbruksfradragState;
  updated_at: string | null;
}

export interface FarmTaxCardUpdatePayload {
  aar: number;
  driftsenhet?: string | null;
  kommunenummer?: string | null;
  jordbrukskonto_aktiv: boolean;
  jordbruk_inngaaende_saldo: string;
  jordbruk_overfoert_fra_drift: string;
  jordbruk_sats?: string | null;
  toemmerkonto_aktiv: boolean;
  toemmer_inngaaende_saldo: string;
  toemmer_overfoert_fra_skogbruk: string;
  toemmer_sats?: string | null;
  jordbruksfradrag_vilkaar_oppfylt: boolean;
  jordbruksfradrag_grunnlag_overstyrt?: string | null;
  ektefelle_andel_prosent: string;
}

export const getFarmTaxCard = (companyId: number, year: number): Promise<FarmTaxCardState> =>
  request<FarmTaxCardState>(`/api/v1/companies/${companyId}/landbruk/skattekort?aar=${year}`);

export const updateFarmTaxCard = (
  companyId: number,
  payload: FarmTaxCardUpdatePayload,
): Promise<FarmTaxCardState> =>
  json<FarmTaxCardState>(`/api/v1/companies/${companyId}/landbruk/skattekort`, 'PUT', payload);
