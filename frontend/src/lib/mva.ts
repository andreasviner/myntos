/**
 * Pure presentation helpers for pre-filing MVA reconciliation and anomaly checks
 * on `/mva/` (Tier 4 #48). Kept pure so they can be unit-tested with Vitest.
 */

import type {
  MvaPeriodRow,
  MvaReconciliationCheck,
  MvaReconciliationFinding,
  MvaReconciliationSeverity,
} from './api';

const ZERO_DECIMAL_RE = /^-?0(?:\.0+)?$/;

export type MvaPeriodVisibilityRow = Pick<
  MvaPeriodRow,
  'fastsatt_merverdiavgift' | 'is_overdue' | 'status' | 'elsewhere_proposal'
> & {
  line_count?: number;
};

/**
 * Whether an MVA period row is an unfiled, overdue empty zero-krone term that
 * should be omitted from the `/mva/` overview table. Periods that carry actual
 * reportable lines (such as VAT-exempt exports or reverse-charge purchases
 * netting to 0 kr) stay visible so they are not silently hidden.
 */
export function isZeroOverduePeriod(row: MvaPeriodVisibilityRow): boolean {
  return (
    row.is_overdue &&
    row.status === null &&
    row.elsewhere_proposal === null &&
    (row.line_count ?? 0) === 0 &&
    ZERO_DECIMAL_RE.test(row.fastsatt_merverdiavgift.trim())
  );
}

/** Filters out unfiled overdue 0 kr periods from the `/mva/` period overview. */
export function visibleMvaPeriods<T extends MvaPeriodVisibilityRow>(periods: readonly T[]): T[] {
  return periods.filter((row) => !isZeroOverduePeriod(row));
}

export interface ReconciliationActionLink {
  href: string;
  label: string;
}

export function reconciliationSeverityLabel(alvor: MvaReconciliationSeverity): string {
  return alvor === 'advarsel' ? 'Advarsel' : 'Merknad';
}

export function reconciliationSummary(check: Pick<MvaReconciliationCheck, 'funn'>): string {
  if (check.funn.length === 0) return 'Ingen avvik funnet';
  let warnings = 0;
  let infos = 0;
  for (const item of check.funn) {
    if (item.alvor === 'advarsel') warnings += 1;
    else infos += 1;
  }
  const parts: string[] = [];
  if (warnings > 0) parts.push(warnings === 1 ? '1 advarsel' : `${warnings} advarsler`);
  if (infos > 0) parts.push(infos === 1 ? '1 merknad' : `${infos} merknader`);
  return parts.join(' og ');
}

export function reconciliationMeta(
  check: Pick<MvaReconciliationCheck, 'sammenlignet_med_terminer' | 'oppgjorskonto_saldo'>,
  formatAmount: (value: string) => string,
): string {
  const compared =
    check.sammenlignet_med_terminer === 0
      ? 'Ingen tidligere terminer å sammenligne med.'
      : check.sammenlignet_med_terminer === 1
        ? 'Sammenlignet med 1 tidligere termin.'
        : `Sammenlignet med ${check.sammenlignet_med_terminer} tidligere terminer.`;
  return `${compared} Saldo på 2740 Oppgjørskonto mva: ${formatAmount(check.oppgjorskonto_saldo)}.`;
}

export function reconciliationActionLink(
  finding: Pick<MvaReconciliationFinding, 'kode'>,
): ReconciliationActionLink | null {
  if (finding.kode === 'ubokforte_innkommende_fakturaer') {
    return { href: '/innkommende/', label: 'Åpne Mottatt' };
  }
  return null;
}
