/**
 * Analyse: ask the books a question, the company's topics, and what deserves a
 * look. Served by the optional `myntos-ki` plugin; the shapes are its response
 * models, and amounts are decimal strings as everywhere in the API.
 */

import { json, request } from './core';
import type { KiLevel } from './ki';
import type { AnalysisKeyFigures, AnalysisPeriod, AnalysisReading, AnalysisRun } from './ki_chat_analyse';

export type AnalysisSide = 'inntekter' | 'kostnader';
export type AnalysisGrouping = 'motpart' | 'kategori' | 'konto' | 'prosjekt';

/** Something a search can be narrowed by. `key` is what to send back. */
export interface AnalysisChoiceItem {
  key: string;
  label: string;
  /** False for a project or department that is over but still on older vouchers. */
  active: boolean;
}

/** Words saved under a name, to search by again. */
export interface AnalysisTopic {
  id: number;
  navn: string;
  ord: string[];
  uten_ord: string[];
}

/** The filters an answer used, by name: what the page shows as chips. */
export interface AnalysisUnderstood {
  side: AnalysisSide | null;
  ord: string[];
  uten_ord: string[];
  motparter: AnalysisChoiceItem[];
  /** A counterparty asked for by a name that is in no register. */
  motpart_navn: string | null;
  prosjekter: AnalysisChoiceItem[];
  dimensjoner: AnalysisChoiceItem[];
  kontoer: AnalysisChoiceItem[];
  kategorier: AnalysisChoiceItem[];
  temaer: AnalysisTopic[];
  /** The question asks for more than a sum, and the KI chat is who can answer it. */
  til_ki: boolean;
}

export interface AnalysisTally {
  bilag: number;
  belop: string;
}

export interface AnalysisSlice {
  key: string;
  label: string;
  belop: string;
  /** Of the side's total, or null when that is zero or less. */
  andel: string | null;
  bilag: number;
}

export interface AnalysisSplit {
  side: AnalysisSide;
  grupper: AnalysisGrouping;
  deler: AnalysisSlice[];
}

/** Why a line counted. `filter` when no words were asked for. */
export type AnalysisMatch = 'filter' | 'konto' | 'kategori' | 'varelinje' | 'bilagstekst' | 'dokumenttekst';

export type AnalysisCertainty = 'sikker' | 'usikker' | 'trenger_menneske' | 'bekreftet';

export interface AnalysisHit {
  id: string;
  bilag_id: number;
  bilagsnr: string;
  dato: string;
  side: AnalysisSide;
  tekst: string;
  motpart: string | null;
  konto: string;
  kontonavn: string;
  kategori: string | null;
  prosjekter: string[];
  belop: string;
  antall: string | null;
  enhet: string | null;
  treff: AnalysisMatch;
  /** Where an item came from, or null for a whole line. */
  kilde: 'faktura' | 'ehf' | 'dokument' | null;
  sikkerhet: AnalysisCertainty;
  dokument_id: number | null;
}

export interface AnalysisSearchCoverage {
  med_varelinjer: AnalysisTally;
  /** Not counted, with a document nobody has read: the answer may lack these. */
  ikke_lest: AnalysisTally;
  /** Not counted, and there is no document to check. */
  uten_dokument: AnalysisTally;
}

/** Hours logged on the chosen project. Never part of the booked figures. */
export interface AnalysisHours {
  timer: string;
  fakturerbare: string;
  intern_kostnad: string | null;
}

export interface AnalysisAnswer {
  periode: AnalysisPeriod;
  forstatt: AnalysisUnderstood;
  nokkeltall: AnalysisKeyFigures;
  antall_bilag: number;
  maneder: Array<{ maned: string; inntekter: string; kostnader: string }>;
  fordeling: AnalysisSplit;
  treff: AnalysisHit[];
  antall_treff: number;
  /** Null when no words were asked for. */
  dekning: AnalysisSearchCoverage | null;
  /** Counted, but on a reading that is not certain. */
  usikkert: AnalysisTally;
  /** Not counted: the text names the counterparty, the books do not. */
  nevner_motpart: AnalysisTally;
  /** Null with the company's KI off. */
  ki: { bilag: AnalysisReading | null; dokumenter: AnalysisReading | null } | null;
  /** Only with a project filter. */
  timer?: AnalysisHours | null;
}

export interface AnalysisChoices {
  motparter: AnalysisChoiceItem[];
  prosjekter: AnalysisChoiceItem[];
  dimensjoner: AnalysisChoiceItem[];
  kontoer: AnalysisChoiceItem[];
  kategorier: AnalysisChoiceItem[];
  temaer: AnalysisTopic[];
}

const base = (companyId: number): string => `/api/v1/companies/${companyId}/analyse`;

/** An exact answer from the books. `params` carries the route's own parameter names. */
export const searchBooks = (companyId: number, params: URLSearchParams): Promise<AnalysisAnswer> => {
  const query = params.toString();
  return request<AnalysisAnswer>(`${base(companyId)}/sok${query === '' ? '' : `?${query}`}`);
};

/** What a search can be narrowed by in this company's books. */
export const getAnalysisChoices = (companyId: number): Promise<AnalysisChoices> =>
  request<AnalysisChoices>(`${base(companyId)}/valg`);

export interface AnalysisTopicInput {
  navn: string;
  ord: string[];
  uten_ord: string[];
}

export const createAnalysisTopic = (companyId: number, body: AnalysisTopicInput): Promise<AnalysisTopic> =>
  json<AnalysisTopic>(`${base(companyId)}/temaer`, 'POST', body);

export const changeAnalysisTopic = (
  companyId: number,
  topicId: number,
  body: Partial<AnalysisTopicInput>,
): Promise<AnalysisTopic> => json<AnalysisTopic>(`${base(companyId)}/temaer/${topicId}`, 'PATCH', body);

export const deleteAnalysisTopic = (companyId: number, topicId: number): Promise<void> =>
  request<void>(`${base(companyId)}/temaer/${topicId}`, { method: 'DELETE' });

/** A reading KI is not sure of (`dokument`), or a check of the books (`kontroll`). */
export interface AnalysisAttention {
  type: 'dokument' | 'kontroll';
  kode: string;
  emne: string;
  alvor: 'viktig' | 'se-pa' | 'trolig-ok';
  tittel: string;
  forklaring: string;
  hva_gjore: string;
  bilag: Array<{ id: number; bilagsnr: string }>;
  belop: string | null;
  dokument_id: number | null;
  /** A stronger KI has not tried yet. */
  kan_leses_pa_nytt: boolean;
}

export const getAnalysisAttention = (
  companyId: number,
  period: Partial<AnalysisPeriod> & { all_tid?: boolean },
): Promise<{ periode: AnalysisPeriod; funn: AnalysisAttention[] }> => {
  const params = new URLSearchParams();
  if (period.fra !== undefined) params.set('fra', period.fra);
  if (period.til !== undefined) params.set('til', period.til);
  if (period.all_tid === true && period.fra === undefined && period.til === undefined) {
    params.set('all_tid', 'true');
  }
  const query = params.toString();
  return request(`${base(companyId)}/verdt-en-titt${query === '' ? '' : `?${query}`}`);
};

export interface AnalysisDocumentLine {
  tekst: string;
  belop: string;
  antall: string | null;
  enhet: string | null;
  enhetspris: string | null;
}

/** Everything KI has stored about one document. */
export interface AnalysisDocument {
  id: number;
  bilag_id: number;
  bilagsnr: string;
  vedlegg_id: number;
  filnavn: string;
  tekst: string;
  merknader: string | null;
  fakta: Record<string, string>;
  linjer: AnalysisDocumentLine[];
  sikkerhet: AnalysisCertainty;
  grunner: string[];
  kilde: 'tekst' | 'bilde';
  niva: string;
  lest: string;
  bekreftet: string | null;
}

export const getAnalysisDocument = (companyId: number, documentId: number): Promise<AnalysisDocument> =>
  request<AnalysisDocument>(`${base(companyId)}/dokumenter/${documentId}`);

/**
 * A person says the reading is right, or gives the right items: all of them,
 * each with every field it came with, since they take the place of the stored ones.
 */
export const confirmAnalysisDocument = (
  companyId: number,
  documentId: number,
  lines: AnalysisDocumentLine[] | null,
): Promise<AnalysisDocument> =>
  json<AnalysisDocument>(`${base(companyId)}/dokumenter/${documentId}/bekreft`, 'POST', { linjer: lines });

/** Have KI read the documents on these vouchers again. `kjoring` is null when there was nothing to read. */
export const startDocumentReading = (
  companyId: number,
  vouchers: number[],
  level: KiLevel,
): Promise<{ kjoring: AnalysisRun | null }> =>
  json(`${base(companyId)}/lesing`, 'POST', { bilag: vouchers, pa_nytt: true, niva: level });
