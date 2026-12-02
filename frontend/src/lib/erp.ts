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
  MovementKind,
  PurchaseOrderStatus,
  ShiftSwapStatus,
  StockLevelRow,
  ValuationMethod,
  WorkShiftStatus,
} from './api_erp';

// --- Labels (Norwegian Bokmål) ----------------------------------------------

export const VALUATION_METHOD_LABELS: Record<ValuationMethod, string> = {
  vektet_snitt: 'Vektet gjennomsnitt',
  fifo: 'FIFO (først inn, først ut)',
};

export const MOVEMENT_KIND_LABELS: Record<MovementKind, string> = {
  mottak: 'Varemottak',
  uttak: 'Uttak',
  salg: 'Salg',
  justering: 'Justering',
  telling: 'Varetelling',
  overforing: 'Overføring',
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

export function stockHealthBadge(row: Pick<StockLevelRow, 'on_hand_qty' | 'below_reorder'>): StockHealthBadge {
  const qty = Number(row.on_hand_qty);
  if (Number.isFinite(qty) && qty <= 0) {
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
  const num = Number(cleaned);
  if (!Number.isFinite(num)) return cleaned;
  const fixed = num.toFixed(3).replace(/\.?0+$/, '');
  return fixed.replace('.', ',');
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

function parseLocalIso(iso: string): Date {
  const [y, m, d] = iso.split('-').map(Number);
  return new Date(y ?? 2026, (m ?? 1) - 1, d ?? 1);
}

function toLocalIso(dt: Date): string {
  const y = dt.getFullYear();
  const m = String(dt.getMonth() + 1).padStart(2, '0');
  const d = String(dt.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

/** Snap an ISO date string (`YYYY-MM-DD`) to the Monday of its ISO week. */
export function mondayOfIsoWeek(iso: string): string {
  const dt = parseLocalIso(iso);
  const weekday = (dt.getDay() + 6) % 7; // Monday = 0, Sunday = 6
  dt.setDate(dt.getDate() - weekday);
  return toLocalIso(dt);
}

/** Shift an ISO date string by `deltaWeeks` whole weeks. */
export function shiftIsoWeek(iso: string, deltaWeeks: number): string {
  const dt = parseLocalIso(iso);
  dt.setDate(dt.getDate() + deltaWeeks * 7);
  return toLocalIso(dt);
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
  const dt = parseLocalIso(iso);
  const dayIdx = (dt.getDay() + 6) % 7;
  const wd = WEEKDAY_SHORT[dayIdx] ?? '';
  const mo = MONTH_SHORT[dt.getMonth()] ?? '';
  return `${wd} ${dt.getDate()}. ${mo}`;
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
