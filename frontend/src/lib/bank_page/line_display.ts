/**
 * Pure presentation helpers for compact bank reconciliation rows and
 * progressive-disclosure defaults on `/bank/`.
 */

export interface BankLineDisplayInput {
  counterparty_name: string | null;
  remittance: string | null;
  kid: string | null;
  additional_info: string | null;
}

export interface FormattedBankLineDisplay {
  title: string;
  metaParts: string[];
}

function clean(value: string | null | undefined): string | null {
  if (!value) return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function sameText(a: string | null, b: string | null): boolean {
  if (!a || !b) return false;
  return a.trim().toLocaleLowerCase('nb') === b.trim().toLocaleLowerCase('nb');
}

/**
 * Derive a scannable headline and deduplicated secondary metadata for a bank line.
 *
 * Norwegian banks (notably SpareBank 1 / ZTL PSD2 card and fee feeds) routinely
 * stamp the company's own name as `counterparty_name` on card purchases and bank
 * fees, hiding the actual merchant or description inside `remittance`. When
 * `counterparty_name` matches the active company and `remittance` / `additional_info`
 * carries the real text, promote that text to the title so the user scans merchants
 * rather than their own company name repeated on every row.
 */
export function formatLineDisplay(
  line: BankLineDisplayInput,
  companyName: string | null | undefined,
  fallbackTitle: string,
): FormattedBankLineDisplay {
  const counterparty = clean(line.counterparty_name);
  const remittance = clean(line.remittance);
  const additional = clean(line.additional_info);
  const kid = clean(line.kid);
  const ownName = clean(companyName);

  const isSelfCounterparty = counterparty !== null && ownName !== null && sameText(counterparty, ownName);

  let title: string;
  const metaParts: string[] = [];

  if (isSelfCounterparty && (remittance !== null || additional !== null)) {
    title = remittance ?? additional ?? counterparty;
    if (kid !== null) metaParts.push(`KID ${kid}`);
    if (additional !== null && !sameText(additional, title)) {
      metaParts.push(additional);
    }
  } else {
    title = counterparty ?? remittance ?? additional ?? fallbackTitle;
    if (remittance !== null && !sameText(remittance, title)) {
      metaParts.push(remittance);
    }
    if (kid !== null) metaParts.push(`KID ${kid}`);
    if (additional !== null && !sameText(additional, title) && !sameText(additional, remittance)) {
      metaParts.push(additional);
    }
  }

  return { title, metaParts };
}

/**
 * Whether the manual camt.053 / CSV import disclosure should open automatically.
 *
 * Companies with active PSD2 accounts and existing transactions almost always
 * arrive to reconcile synced lines, so keeping the upload dropzone collapsed puts
 * the transaction list above the fold. File-only companies (no PSD2) or empty
 * accounts still get the dropzone open immediately with zero extra clicks.
 */
export function shouldOpenImportByDefault(
  hasPsd2Accounts: boolean,
  hasAnyLinesOrStatements: boolean,
): boolean {
  return !hasPsd2Accounts || !hasAnyLinesOrStatements;
}

export interface LineSuggestionPartitionInput {
  hasPsd2Bookable: boolean;
  hasKidInvoiceSettle: boolean;
  strongVoucherCount: number;
  weakVoucherCount: number;
  strongSupplierCount: number;
  weakSupplierCount: number;
  strongSubledgerCount?: number;
  strongMottakCount: number;
  weakMottakCount: number;
}

export interface LineSuggestionVisibility {
  /** Fold supplier/voucher/Mottatt suggestions behind a secondary disclosure when an exact PSD2 booking already explains the line. */
  foldAllSecondaryUnderPsd2: boolean;
  /** Fold weaker ("Mulig") suggestions behind a secondary disclosure when at least one strong ("Trolig") or exact match is already shown. */
  foldWeakSuggestions: boolean;
}

/**
 * Decide which suggestion tiers stay directly visible versus folded behind
 * «Vis N andre forslag» so an exact PSD2 or strong match is never drowned out
 * by weaker fuzzy candidates on the same bank line.
 */
export function resolveSuggestionVisibility(
  input: LineSuggestionPartitionInput,
): LineSuggestionVisibility {
  if (input.hasPsd2Bookable) {
    return { foldAllSecondaryUnderPsd2: true, foldWeakSuggestions: true };
  }
  const hasStrongPrimary =
    input.hasKidInvoiceSettle ||
    input.strongVoucherCount > 0 ||
    input.strongSupplierCount > 0 ||
    (input.strongSubledgerCount ?? 0) > 0 ||
    input.strongMottakCount > 0;
  return {
    foldAllSecondaryUnderPsd2: false,
    foldWeakSuggestions: hasStrongPrimary,
  };
}

export type VisibleCountMode = 'reset' | 'keep' | 'more' | 'all';

/**
 * Compute how many rows should be visible in a progressively revealed list.
 */
export function computeVisibleCount(
  currentVisible: number,
  totalLoaded: number,
  initialSize: number,
  stepSize: number,
  mode: VisibleCountMode,
): number {
  const safeInitial = Math.max(1, initialSize);
  const safeStep = Math.max(1, stepSize);
  if (mode === 'reset') return safeInitial;
  if (mode === 'all') return Math.max(safeInitial, totalLoaded);
  if (mode === 'more') return Math.max(safeInitial, currentVisible) + safeStep;
  return Math.max(safeInitial, currentVisible);
}
