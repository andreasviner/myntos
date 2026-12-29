/**
 * Pure presentation and validation helpers for the Batch 2F specialist pages:
 * `/konsern/`, `/forening/`, `/avtaler/`, and `/klimaregnskap/`.
 *
 * Kept pure and framework-free so Vitest (`spesial.test.ts`) verifies every
 * formatting rule, checklist state computation, and partner ownership check.
 */

import { formatOreBigInt, parseDecimalToOreBigInt } from './amount';
import { triggerBlobDownload } from './dom';
import type {
  ChecklistItemResult,
  ChecklistKind,
  ChecklistStatus,
  ClimateActivityUnit,
  ClimateScope,
  ContractKind,
  ContractStatus,
  ControlChecklistItem,
} from './api_spesial';

export const CONTRACT_KIND_LABELS: Record<ContractKind, string> = {
  leverandor: 'Leverandør',
  kunde: 'Kunde',
  husleie: 'Husleie',
  forsikring: 'Forsikring',
  lisens: 'Lisens / IT',
  finans: 'Finans / lån',
  annet: 'Annet',
};

export const CONTRACT_STATUS_LABELS: Record<ContractStatus, string> = {
  aktiv: 'Aktiv',
  utlop_snart: 'Utløper snart',
  oppsagt: 'Oppsagt',
  utlopt: 'Utløpt',
};

export const ALERT_SEVERITY_LABELS: Record<'forfalt' | 'haster' | 'snart', string> = {
  forfalt: 'Oppsigelsesfrist passert',
  haster: 'Haster (≤ 30 dager)',
  snart: 'Kommer snart',
};

export const CHECKLIST_KIND_LABELS: Record<ChecklistKind, string> = {
  hms: 'HMS / vernerunde',
  kvalitet: 'Kvalitetskontroll',
  sjekkliste: 'Sjekkliste',
  avvik: 'Avviksbehandling',
};

export const CHECKLIST_STATUS_LABELS: Record<ChecklistStatus, string> = {
  apen: 'Åpen',
  godkjent: 'Godkjent og signert',
  avvik_lukket: 'Avvik lukket',
};

export const CHECKLIST_RESULT_LABELS: Record<ChecklistItemResult, string> = {
  venter: 'Venter',
  ok: 'OK',
  avvik: 'Avvik',
  ikke_relevant: 'Ikke relevant',
};

export const CLIMATE_SCOPE_LABELS: Record<ClimateScope, string> = {
  scope_1: 'Scope 1 (direkte)',
  scope_2: 'Scope 2 (energi)',
  scope_3: 'Scope 3 (verdikjede)',
};

export const CLIMATE_UNIT_LABELS: Record<ClimateActivityUnit, string> = {
  kWh: 'Strøm (kWh)',
  liter_diesel: 'Diesel (liter)',
  liter_bensin: 'Bensin (liter)',
  km_bil: 'Bil (km)',
  km_fly: 'Fly (km)',
  kg_co2e: 'Direkte (kg CO2e)',
};

export const MONTH_LABELS_NB: readonly { value: number; label: string }[] = [
  { value: 1, label: 'Januar' },
  { value: 2, label: 'Februar' },
  { value: 3, label: 'Mars' },
  { value: 4, label: 'April' },
  { value: 5, label: 'Mai' },
  { value: 6, label: 'Juni' },
  { value: 7, label: 'Juli' },
  { value: 8, label: 'August' },
  { value: 9, label: 'September' },
  { value: 10, label: 'Oktober' },
  { value: 11, label: 'November' },
  { value: 12, label: 'Desember' },
];

const NUM_2 = new Intl.NumberFormat('nb-NO', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const NUM_3 = new Intl.NumberFormat('nb-NO', {
  minimumFractionDigits: 3,
  maximumFractionDigits: 3,
});

function sanitizeZero(val: number, halfStep: number): number {
  return Math.abs(val) < halfStep ? 0 : val;
}

export function formatKgCo2e(kgStr: string): string {
  const trimmed = kgStr.trim();
  if (trimmed === '') return `${kgStr} kg CO2e`;
  const val = Number(trimmed);
  return Number.isFinite(val) ? `${NUM_2.format(sanitizeZero(val, 0.005))} kg CO2e` : `${kgStr} kg CO2e`;
}

export function formatTonnesCo2e(tonnesStr: string): string {
  const trimmed = tonnesStr.trim();
  if (trimmed === '') return `${tonnesStr} t CO2e`;
  const val = Number(trimmed);
  return Number.isFinite(val) ? `${NUM_3.format(sanitizeZero(val, 0.0005))} t CO2e` : `${tonnesStr} t CO2e`;
}

export function formatPercent(pctStr: string | null): string {
  if (pctStr === null) return '-';
  const trimmed = pctStr.trim();
  if (trimmed === '') return '-';
  const val = Number(trimmed);
  return Number.isFinite(val) ? `${NUM_2.format(sanitizeZero(val, 0.005))} %` : `${pctStr} %`;
}

export interface ChecklistSummary {
  total: number;
  ok: number;
  avvik: number;
  ikke_relevant: number;
  venter: number;
  canSign: boolean;
}

/** Summarize checkpoint progress; signing is allowed only when zero items remain 'venter'. */
export function summarizeChecklist(
  items: readonly Pick<ControlChecklistItem, 'result'>[],
): ChecklistSummary {
  let ok = 0;
  let avvik = 0;
  let ikke_relevant = 0;
  let venter = 0;
  for (const item of items) {
    if (item.result === 'ok') ok += 1;
    else if (item.result === 'avvik') avvik += 1;
    else if (item.result === 'ikke_relevant') ikke_relevant += 1;
    else venter += 1;
  }
  return {
    total: items.length,
    ok,
    avvik,
    ikke_relevant,
    venter,
    canSign: venter === 0,
  };
}

/** Verify DA/ANS partner ownership percentages sum to 100.00 % (exact integer hundredths). */
export function validatePartnerOwnershipTotal(percentages: readonly string[]): {
  valid: boolean;
  totalPercent: string;
} {
  let hundredths = 0n;
  for (const raw of percentages) {
    const parsed = parseDecimalToOreBigInt(raw, { emptyAsZero: false });
    if (parsed === null || parsed <= 0n) {
      return { valid: false, totalPercent: '0.00' };
    }
    hundredths += parsed;
  }
  const total = formatOreBigInt(hundredths);
  return { valid: percentages.length > 0 && hundredths === 10000n, totalPercent: total };
}

/** Describe remaining notice days in clear bokmål without stress accents. */
export function formatNoticeCountdown(daysUntilNotice: number): string {
  if (daysUntilNotice < 0) {
    const overdue = Math.abs(daysUntilNotice);
    return overdue === 1 ? 'Passert for 1 dag siden' : `Passert for ${overdue} dager siden`;
  }
  if (daysUntilNotice === 0) return 'Frist i dag';
  if (daysUntilNotice === 1) return '1 dag igjen';
  return `${daysUntilNotice} dager igjen`;
}

export { triggerBlobDownload };
