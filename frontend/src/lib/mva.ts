/**
 * Pure presentation helpers for pre-filing MVA reconciliation and anomaly checks
 * on `/mva/` (Tier 4 #48). Kept pure so they can be unit-tested with Vitest.
 */

import { formatOreBigInt, isZeroDecimal, parseDecimalToOreBigInt } from './amount';
import { latestSentFilingToAutoPoll } from './async_guards';
import type {
  MvaFiling,
  MvaPeriodRow,
  MvaReconciliationCheck,
  MvaReconciliationFinding,
  MvaReconciliationSeverity,
  UnmarkedZeroMvaTerm,
} from './api';
import { sanitizeDownloadFilename } from './faktura/downloads';
import { companyFileSlug } from './format';
import { t } from './i18n';
import { parseNorwegianAmount } from './number_parse';

/**
 * Parse a canonical API decimal string into exact integer units at `scale`
 * fractional digits (BigInt), with `allowThousandsDot: false` so canonical
 * 3-decimal API values like `"1.500"` or `"25.000"` are never misread as
 * thousands grouping, and `-0` is normalized to `0n`.
 */
function parseCanonicalDecimalScaledBigInt(
  raw: string | null | undefined,
  scale: number,
): bigint | null {
  if (raw === null || raw === undefined) return null;
  const norm = parseNorwegianAmount(raw, {
    decimals: Math.max(scale, 6),
    emptyAsZero: false,
    allowThousandsDot: false,
    stripCurrency: false,
  });
  if (norm === null) return null;
  const negative = norm.startsWith('-');
  const unsigned = negative ? norm.slice(1) : norm;
  const [wholePart = '0', fracPart = ''] = unsigned.split('.');
  const fracTrimmed = fracPart.replace(/0+$/, '');
  if (fracTrimmed.length > scale) return null;
  const fracPadded = fracTrimmed.padEnd(scale, '0');
  const factor = 10n ** BigInt(scale);
  const magnitude = BigInt(wholePart || '0') * factor + (scale > 0 ? BigInt(fracPadded || '0') : 0n);
  return negative && magnitude !== 0n ? -magnitude : magnitude;
}

/** True when a decimal string represents zero (e.g. "0", "0.00", "-0.00"). */
export function isZeroAmount(value: string | null | undefined): boolean {
  return isZeroDecimal(value, { emptyIsZero: false });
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
  const diffOre = parseCanonicalDecimalScaledBigInt(row.elsewhere_difference, 2);
  if (diffOre === null || (diffOre > -100n && diffOre < 100n)) return null;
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
    isZeroAmount(row.fastsatt_merverdiavgift)
  );
}

/** Filters out unfiled overdue 0 kr periods from the `/mva/` period overview. */
export function visibleMvaPeriods<T extends MvaPeriodVisibilityRow>(periods: readonly T[]): T[] {
  return periods.filter((row) => !isZeroOverduePeriod(row));
}

/** Returns unfiled overdue 0 kr periods that are kept out of the main `/mva/` table. */
export function zeroOverduePeriods<T extends MvaPeriodVisibilityRow>(periods: readonly T[]): T[] {
  return periods.filter((row) => isZeroOverduePeriod(row));
}

/** Calm summary heading for unmarked overdue 0 kr VAT periods on `/mva/` and `/frister/`. */
export function zeroOverdueSummary(count: number): string {
  return count === 1
    ? t(
        '1 MVA-termin uten bilag er ikke merket som sendt',
        '1 VAT period with no vouchers is not marked as filed',
      )
    : t(
        `${count} MVA-terminer uten bilag er ikke merket som sendt`,
        `${count} VAT periods with no vouchers are not marked as filed`,
      );
}

/** Builds the `/mva/` link from `/frister/` for unmarked overdue 0 kr VAT periods. */
export function zeroOverdueFristerHref(
  terms: readonly Pick<UnmarkedZeroMvaTerm, 'year' | 'termin' | 'naering'>[],
): string {
  if (terms.length === 0) return '/mva/';
  const first = terms[0];
  if (terms.length === 1) {
    const prefix = first.naering ? `${encodeURIComponent(first.naering)}-` : '';
    return `/mva/#${prefix}${first.year}-${first.termin}`;
  }
  const params = new URLSearchParams({ aar: String(first.year) });
  if (first.naering) params.set('naering', first.naering);
  return `/mva/?${params.toString()}`;
}

/**
 * Picks a valid `filed_on` date when marking an ended VAT period as filed from
 * another program: uses the statutory deadline when past due, otherwise today
 * (never earlier than the period's end date).
 */
export function elsewhereDefaultFiledOn(
  period: { end: string; deadline: string },
  today: string,
): string {
  const candidate = today < period.deadline ? today : period.deadline;
  if (candidate < period.end) return today;
  return candidate;
}

export interface WithdrawSettlementSummary {
  hasActiveSettlement: boolean;
  voucherNo: string | null;
}

/** Whether a standing «filed elsewhere» mark has an unreversed Myntos settlement voucher. */
export function withdrawSettlementSummary(
  filing: Pick<MvaFiling, 'settlement_voucher_id' | 'settlement_voucher_no' | 'settlement_reversed'>,
): WithdrawSettlementSummary {
  return {
    hasActiveSettlement:
      filing.settlement_voucher_id !== null && filing.settlement_reversed !== true,
    voucherNo: filing.settlement_voucher_no ?? null,
  };
}

/** Calm feedback copy shown after undoing a «filed elsewhere» mark. */
export function withdrawOutcomeMessage(
  result: Pick<
    MvaFiling,
    'had_settlement_voucher' | 'settlement_voucher_no' | 'settlement_reversed' | 'reversal_voucher_no'
  >,
): string {
  if (result.settlement_reversed === true) {
    if (result.settlement_voucher_no && result.reversal_voucher_no) {
      return t(
        `Merkingen er angret, og oppgjørsbilag ${result.settlement_voucher_no} er reversert (bilag ${result.reversal_voucher_no}). Terminen kan sendes fra Myntos.`,
        `Marking undone, and settlement voucher ${result.settlement_voucher_no} was reversed (voucher ${result.reversal_voucher_no}). The period can be filed from Myntos.`,
      );
    }
    return t(
      'Merkingen er angret, og oppgjørsbilaget er reversert. Terminen kan sendes fra Myntos.',
      'Marking undone, and the settlement voucher was reversed. The period can be filed from Myntos.',
    );
  }
  if (result.had_settlement_voucher === true) {
    if (result.settlement_voucher_no) {
      return t(
        `Merkingen er angret. Oppgjørsbilag ${result.settlement_voucher_no} står fortsatt bokført i regnskapet.`,
        `Marking undone. Settlement voucher ${result.settlement_voucher_no} remains posted in the ledger.`,
      );
    }
    return t(
      'Merkingen er angret. Oppgjørsbilaget står fortsatt bokført i regnskapet.',
      'Marking undone. The settlement voucher remains posted in the ledger.',
    );
  }
  return t(
    'Merkingen er angret. Terminen kan sendes fra Myntos.',
    'Marking undone. The period can be filed from Myntos.',
  );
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
  return latestSentFilingToAutoPoll(filings, governmentLoggedIn, mayWrite);
}

/**
 * Parses `/mva/` period fragments: `#2026-3` for the main melding, or
 * `#alminnelig-2026-3` / `#omvendtAvgiftsplikt-2026-1` for a named melding.
 */
export function parseMvaHash(
  hash: string,
): { year: number; termin: number; naering: string | null } | null {
  const match = /^#(?:([a-zA-Z0-9_]+)-)?(\d{4})-(\d{1,2})$/.exec(hash.trim());
  if (match === null) return null;
  const year = Number(match[2]);
  const termin = Number(match[3]);
  if (year < 2000 || year > 2100 || termin < 1 || termin > 12) return null;
  return { naering: match[1] ?? null, year, termin };
}

/**
 * Computes exact 2-decimal VAT preview from a user-typed basis and a canonical
 * API percentage rate using BigInt arithmetic (never IEEE-754 floats, with
 * `allowThousandsDot: false` on the rate so `"25.000"` stays 25 % and `-0`
 * normalizes to `0`), returning null when basis <= 0 or invalid.
 */
export function computeVatPreview(basisRaw: string, ratePercentRaw: string): string | null {
  const basisOre = parseDecimalToOreBigInt(basisRaw, { emptyAsZero: false });
  const rateScaled = parseCanonicalDecimalScaledBigInt(ratePercentRaw, 4);
  if (basisOre === null || basisOre <= 0n || rateScaled === null || rateScaled < 0n) return null;
  const vatOre = (basisOre * rateScaled + 500_000n) / 1_000_000n;
  return formatOreBigInt(vatOre);
}

/** Sanitized download filename for an MVA return XML file. */
export function mvaXmlFilename(
  company: { id: number; orgnr: string | null | undefined },
  year: number,
  termin: number,
  naering?: string | null,
): string {
  const suffix = naering && /^[a-zA-Z0-9_]+$/.test(naering) ? `-${naering}` : '';
  return sanitizeDownloadFilename(
    `mva-melding-${companyFileSlug(company)}-${year}-${termin}${suffix}.xml`,
    `mva-melding-${year}-${termin}.xml`,
  );
}
