/**
 * Pure presentation and calculation helpers for Batch 2E ERP pages:
 * - Lager og innkjøp (`/lager/`)
 * - CRM og salgspipeline (`/crm/`)
 * - Vaktplan og kapasitet (`/vaktplan/`)
 */

import type {
  ActivityKind,
  CrmActivity,
  CrmDeal,
  DealStage,
  PurchaseOrderStatus,
  ShiftSwapStatus,
  StockLevelRow,
  ValuationMethod,
  WorkShiftStatus,
} from './api_erp';
import { isEnglish } from './i18n';

// --- Labels (Norwegian Bokmål) ----------------------------------------------

export const VALUATION_METHOD_LABELS: Record<ValuationMethod, string> = {
  vektet_snitt: 'Vektet gjennomsnitt',
  fifo: 'FIFO (først inn, først ut)',
};

export const PO_STATUS_LABELS: Record<PurchaseOrderStatus, string> = {
  utkast: 'Utkast',
  sendt: 'Sendt',
  delvis_mottatt: 'Delvis mottatt',
  mottatt: 'Mottatt',
  kansellert: 'Kansellert',
};

export const DEAL_STAGES: readonly DealStage[] = [
  'ny',
  'kontaktet',
  'tilbud_sendt',
  'forhandling',
  'vunnet',
  'tapt',
] as const;

export const DEAL_STAGE_LABELS: Record<DealStage, string> = {
  ny: 'Ny',
  kontaktet: 'Kontaktet',
  tilbud_sendt: 'Tilbud sendt',
  forhandling: 'Forhandling',
  vunnet: 'Vunnet',
  tapt: 'Tapt',
};

export const ACTIVITY_KIND_LABELS: Record<ActivityKind, string> = {
  samtale: 'Samtale',
  mote: 'Møte',
  epost: 'E-post',
  notat: 'Notat',
  oppgave: 'Oppgave',
};

export const SHIFT_STATUS_LABELS: Record<WorkShiftStatus, string> = {
  utkast: 'Utkast',
  publisert: 'Publisert',
  bytte_onsket: 'Bytte ønsket',
  avlyst: 'Avlyst',
};

export const SWAP_STATUS_LABELS: Record<ShiftSwapStatus, string> = {
  venter: 'Venter',
  godkjent: 'Godkjent',
  avslatt: 'Avslått',
};

// --- Inventory helpers ------------------------------------------------------

export interface StockHealthBadge {
  label: string;
  tone: 'ok' | 'warn' | 'danger';
}

const CANONICAL_DECIMAL_RE = /^([+-]?)(\d*)(?:\.(\d+))?$/;

function isNonPositiveCanonicalDecimal(raw: string): boolean | null {
  const match = CANONICAL_DECIMAL_RE.exec(raw.trim());
  if (match === null || (match[2] === '' && (match[3] ?? '') === '')) return null;
  const hasNonZero = /[1-9]/.test(match[2] ?? '') || /[1-9]/.test(match[3] ?? '');
  if (!hasNonZero) return true;
  return match[1] === '-';
}

export function stockHealthBadge(row: Pick<StockLevelRow, 'on_hand_qty' | 'below_reorder'>): StockHealthBadge {
  if (isNonPositiveCanonicalDecimal(row.on_hand_qty) === true) {
    return { label: 'Tomt på lager', tone: 'danger' };
  }
  if (row.below_reorder) {
    return { label: 'Lav beholdning', tone: 'warn' };
  }
  return { label: 'På lager', tone: 'ok' };
}

export function formatStockQty(value: string): string {
  const cleaned = value.trim();
  if (!cleaned) return '0';
  const match = CANONICAL_DECIMAL_RE.exec(cleaned);
  if (match === null || (match[2] === '' && (match[3] ?? '') === '')) return cleaned;
  const negative = match[1] === '-';
  const whole = BigInt(match[2] || '0');
  const frac = match[3] ?? '';
  let scaled: bigint;
  if (frac.length <= 3) {
    scaled = whole * 1000n + BigInt(frac.padEnd(3, '0'));
  } else {
    const keep = BigInt(frac.slice(0, 3));
    const nextDigit = Number(frac[3]);
    scaled = whole * 1000n + keep + (nextDigit >= 5 ? 1n : 0n);
  }
  if (scaled === 0n) return '0';
  const outWhole = scaled / 1000n;
  const outFrac = String(scaled % 1000n).padStart(3, '0').replace(/0+$/, '');
  const sign = negative ? '-' : '';
  const normalized = outFrac === '' ? `${sign}${outWhole}` : `${sign}${outWhole}.${outFrac}`;
  return isEnglish() ? normalized : normalized.replace('.', ',');
}

// --- CRM pipeline helpers ---------------------------------------------------

export interface StageColumn {
  stage: DealStage;
  label: string;
  deals: CrmDeal[];
}

export function groupDealsByStage(deals: CrmDeal[]): StageColumn[] {
  const map = new Map<DealStage, CrmDeal[]>();
  for (const stage of DEAL_STAGES) {
    map.set(stage, []);
  }
  for (const deal of deals) {
    const bucket = map.get(deal.stage);
    if (bucket !== undefined) bucket.push(deal);
  }
  return DEAL_STAGES.map((stage) => ({
    stage,
    label: DEAL_STAGE_LABELS[stage],
    deals: map.get(stage) ?? [],
  }));
}

export function isActivityOverdue(
  activity: Pick<CrmActivity, 'completed' | 'due_date'>,
  todayIso: string,
): boolean {
  if (activity.completed || activity.due_date === null) return false;
  return activity.due_date < todayIso;
}

// --- Shift & ISO week helpers -----------------------------------------------

const HHMM_PATTERN = /^([01]\d|2[0-3]):([0-5]\d)$/;

/** Compute net shift hours preview from start/end HH:MM and break minutes (handles overnight). */
export function computeShiftPreviewHours(
  startTime: string,
  endTime: string,
  breakMinutes: number,
): string | null {
  const startMatch = HHMM_PATTERN.exec(startTime.trim());
  const endMatch = HHMM_PATTERN.exec(endTime.trim());
  if (startMatch === null || endMatch === null) return null;
  if (!Number.isInteger(breakMinutes) || breakMinutes < 0 || breakMinutes > 480) return null;

  const startMin = Number(startMatch[1]) * 60 + Number(startMatch[2]);
  const endMin = Number(endMatch[1]) * 60 + Number(endMatch[2]);
  let grossMin = endMin - startMin;
  if (grossMin <= 0) grossMin += 24 * 60;
  const netMin = grossMin - breakMinutes;
  if (netMin <= 0 || netMin > 24 * 60) return null;
  return (netMin / 60).toFixed(2);
}

const ISO_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

function parseUtcIso(iso: string): Date | null {
  const match = ISO_DATE_RE.exec(iso.trim());
  if (match === null) return null;
  const y = Number(match[1]);
  const m = Number(match[2]);
  const d = Number(match[3]);
  const dt = new Date(Date.UTC(y, m - 1, d));
  if (
    !Number.isFinite(dt.getTime()) ||
    dt.getUTCFullYear() !== y ||
    dt.getUTCMonth() !== m - 1 ||
    dt.getUTCDate() !== d
  ) {
    return null;
  }
  return dt;
}

function toUtcIso(dt: Date): string {
  const y = String(dt.getUTCFullYear()).padStart(4, '0');
  const m = String(dt.getUTCMonth() + 1).padStart(2, '0');
  const d = String(dt.getUTCDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

/** Snap an ISO date string (`YYYY-MM-DD`) to the Monday of its ISO week (DST-safe UTC). */
export function mondayOfIsoWeek(iso: string): string {
  const dt = parseUtcIso(iso);
  if (dt === null) return iso;
  const weekday = (dt.getUTCDay() + 6) % 7; // Monday = 0, Sunday = 6
  dt.setUTCDate(dt.getUTCDate() - weekday);
  return toUtcIso(dt);
}

/** Shift an ISO date string by `deltaWeeks` whole weeks (DST-safe UTC). */
export function shiftIsoWeek(iso: string, deltaWeeks: number): string {
  const dt = parseUtcIso(iso);
  if (dt === null || !Number.isFinite(deltaWeeks)) return iso;
  dt.setUTCDate(dt.getUTCDate() + Math.trunc(deltaWeeks) * 7);
  return toUtcIso(dt);
}

const WEEKDAY_SHORT = ['Man', 'Tir', 'Ons', 'Tor', 'Fre', 'Lør', 'Søn'] as const;
const MONTH_SHORT = [
  'jan',
  'feb',
  'mar',
  'apr',
  'mai',
  'jun',
  'jul',
  'aug',
  'sep',
  'okt',
  'nov',
  'des',
] as const;

export function formatShortWeekdayDate(iso: string): string {
  const dt = parseUtcIso(iso);
  if (dt === null) return iso;
  const dayIdx = (dt.getUTCDay() + 6) % 7;
  const wd = WEEKDAY_SHORT[dayIdx] ?? '';
  const mo = MONTH_SHORT[dt.getUTCMonth()] ?? '';
  return `${wd} ${dt.getUTCDate()}. ${mo}`;
}

export type CapacityTone = 'overbooked' | 'high' | 'normal' | 'low';

export function capacityTone(utilizationPercent: string, overbooked: boolean): CapacityTone {
  if (overbooked) return 'overbooked';
  const pct = Number(utilizationPercent);
  if (!Number.isFinite(pct)) return 'low';
  if (pct > 100) return 'overbooked';
  if (pct >= 85) return 'high';
  if (pct >= 50) return 'normal';
  return 'low';
}
