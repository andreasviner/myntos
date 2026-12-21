/**
 * Pure presentation helpers for pre-filing MVA reconciliation and anomaly checks
 * on `/mva/` (Tier 4 #48). Kept pure so they can be unit-tested with Vitest.
 */

import type {
  MvaFiling,
  MvaPeriodRow,
  MvaReconciliationCheck,
  MvaReconciliationFinding,
  MvaReconciliationSeverity,
} from './api';
import { t } from './i18n';

const ZERO_DECIMAL_RE = /^-?0(?:\.0+)?$/;

/** True when a decimal string represents zero (e.g. "0", "0.00", "-0.00"). */
export function isZeroAmount(value: string | null | undefined): boolean {
  return value !== null && value !== undefined && ZERO_DECIMAL_RE.test(value.trim());
}

export interface ElsewhereDiscrepancyBadge {
  label: string;
  tone: 'error' | 'warn';
  title: string;
}

/**
 * Badge shown next to «Sendt fra et annet program» when Myntos's imported or
 * booked VAT lines differ by 1 kr or more from the recorded amount.
 *
 * On an open year (e.g. a live parallel run) this is an actionable red error
 * badge; on a closed financial year it softens to an informational amber badge
 * so users are not alarmed about historical imported adjustments that cannot
 * and do not alter their closed accounts.
 */
export function elsewhereDiscrepancyBadge(
  row: Pick<MvaPeriodRow, 'filed_elsewhere' | 'elsewhere_difference'>,
  options: { yearClosed: boolean },
): ElsewhereDiscrepancyBadge | null {
  if (!row.filed_elsewhere || row.elsewhere_difference === null) return null;
  if (Math.abs(Number(row.elsewhere_difference)) < 1) return null;
  if (options.yearClosed) {
    return {
      label: t('Historisk avvik', 'Historical difference'),
      tone: 'warn',
      title: t(
        'Avvik mellom det forrige programmet og importerte bilag i et avsluttet år. Kun til oversikt; påvirker ikke regnskapet eller saldoene.',
        'Difference between the previous program and imported vouchers in a closed year. Informational only; does not affect your accounts or balances.',
      ),
    };
  }
  return {
    label: t('Avvik mot Myntos', 'Discrepancy vs. Myntos'),
    tone: 'error',
    title: t(
      'Forskjell mellom beløpet som ble levert og mva-kodene i Myntos for terminen. Åpne terminen for å se avviket.',
      'Difference between the filed amount and VAT-coded vouchers in Myntos for this period. Open the period to inspect the difference.',
    ),
  };
}

/**
 * Whether to offer the «Før betalingen» / «Før tilbakebetalingen» shortcut for
 * a period.
 *
 * Periods filed directly from Myntos keep the shortcut whenever `unpaid` is
 * non-zero (for example, period 6 of a just-closed year due in February).
 * Periods filed from another program suppress the shortcut once the year is
 * closed or account 2740 is already settled at 0 kr, because payment matching
 * requires an exact single voucher on 2740 and nagging invites double-booking.
 */
export function shouldOfferMvaPaymentLink(input: {
  filedId: number | null;
  unpaid: string | null;
  filedElsewhere: boolean;
  mayWrite: boolean;
  yearClosed: boolean;
  settlementAccountBalance?: string | null;
}): boolean {
  if (!input.mayWrite || input.filedId === null || input.unpaid === null || isZeroAmount(input.unpaid)) {
    return false;
  }
  if (input.filedElsewhere) {
    if (input.yearClosed) return false;
    if (
      input.settlementAccountBalance !== undefined &&
      input.settlementAccountBalance !== null &&
      isZeroAmount(input.settlementAccountBalance)
    ) {
      return false;
    }
  }
  return true;
}

/**
 * Whether the opened detail card for an «annet_program» period should explain
 * why «Betalt» was not matched automatically instead of offering to record a
 * new payment.
 */
export function shouldShowElsewhereUnmatchedPaymentNote(input: {
  filedElsewhere: boolean;
  paidBy: unknown;
  unpaid: string | null;
  yearClosed: boolean;
  settlementAccountBalance?: string | null;
}): boolean {
  if (!input.filedElsewhere || input.paidBy !== null) return false;
  if (input.unpaid === null || isZeroAmount(input.unpaid)) return false;
  if (input.yearClosed) return true;
  return (
    input.settlementAccountBalance !== undefined &&
    input.settlementAccountBalance !== null &&
    isZeroAmount(input.settlementAccountBalance)
  );
}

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
      ? t('Ingen tidligere terminer å sammenligne med.', 'No previous periods to compare with.')
      : check.sammenlignet_med_terminer === 1
        ? t('Sammenlignet med 1 tidligere termin.', 'Compared against 1 previous period.')
        : t(
            `Sammenlignet med ${check.sammenlignet_med_terminer} tidligere terminer.`,
            `Compared against ${check.sammenlignet_med_terminer} previous periods.`,
          );
  return t(
    `${compared} Saldo på 2740 Oppgjørskonto mva: ${formatAmount(check.oppgjorskonto_saldo)}.`,
    `${compared} Balance on 2740 VAT settlement account: ${formatAmount(check.oppgjorskonto_saldo)}.`,
  );
}

export function reconciliationActionLink(
  finding: Pick<MvaReconciliationFinding, 'kode'>,
): ReconciliationActionLink | null {
  if (finding.kode === 'ubokforte_innkommende_fakturaer') {
    return { href: '/innkommende/', label: 'Åpne Innboks' };
  }
  return null;
}

/**
 * True when Skatteetaten accepted validation with warnings/findings
 * (`avvikende skattemelding`), so conditional 1-click paused before Altinn 3.
 */
export function isMvaPausedWithFindings(
  filing: Pick<MvaFiling, 'status' | 'validation_status' | 'findings'>,
): boolean {
  return (
    filing.status === 'validert' &&
    (filing.findings.length > 0 || filing.validation_status !== 'ingen avvik')
  );
}

/**
 * Returns the latest MVA filing to auto-poll for receipt/payment info on period
 * load, or null when polling should not start automatically.
 */
export function mvaReceiptToAutoPoll<T extends Pick<MvaFiling, 'id' | 'status'>>(
  filings: readonly T[],
  governmentLoggedIn: boolean,
  mayWrite: boolean,
): T | null {
  if (!mayWrite || !governmentLoggedIn) return null;
  const latest = filings[0];
  if (latest === undefined || latest.status !== 'sendt') return null;
  return latest;
}
