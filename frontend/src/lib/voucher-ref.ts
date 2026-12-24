/**
 * Journal-qualified voucher reference and duplicate-warning formatting helpers.
 *
 * Norwegian bookkeeping numbers vouchers sequentially per journal and year
 * (``KONTANT 2026-0004``, ``SALG 2026-0004``, ``KJOP 2026-0004``,
 * ``MANUELT 2026-0004``). Including the journal code alongside ``voucher_no``
 * keeps cross-journal references, duplicate banners, and deep links to
 * ``/bilag/`` unambiguous when two journals share the same number.
 */

import type { DuplicateDocumentMatch } from './api';
import type { FileDuplicateGroup } from './bilag-duplicates';
import { isoDate } from './format';
import { t } from './i18n';

/** Format an unambiguous cross-journal voucher reference («KONTANT 2026-0004»). */
export function formatVoucherRef(
  match: Pick<DuplicateDocumentMatch, 'voucher_no' | 'journal_id'>,
): string {
  const journal = match.journal_id?.trim();
  return journal ? `${journal} ${match.voucher_no}` : match.voucher_no;
}

/**
 * Whether a backend warning string in `InvoiceSuggestion.warnings` is already
 * represented by our dedicated duplicate-file banner (accepts both bare and
 * journal-prefixed voucher numbers).
 */
export function isDuplicateVoucherWarningLine(
  warning: string,
  matches: readonly DuplicateDocumentMatch[],
): boolean {
  if (matches.length === 0) return false;
  return matches.some((match) => {
    const ref = formatVoucherRef(match);
    return (
      warning.includes(`er kanskje allerede lastet opp (bilag ${ref}`) ||
      warning.includes(`er kanskje allerede lastet opp (bilag ${match.voucher_no}`) ||
      warning.includes(`may already have been uploaded (voucher ${ref}`) ||
      warning.includes(`may already have been uploaded (voucher ${match.voucher_no}`)
    );
  });
}

/** Short factual summary of one existing voucher that already carries the file. */
export function voucherDuplicateSummary(match: DuplicateDocumentMatch): string {
  const when = isoDate(match.occurred_on);
  const desc = match.description.trim();
  const ref = formatVoucherRef(match);
  const base = t(`Bilag ${ref} (${when})`, `Voucher ${ref} (${when})`);
  return desc ? `${base}: ${desc}` : base;
}

/** Deep-link to `/bilag/` scoped to both journal and voucher number. */
export function voucherDuplicateHref(
  match: Pick<DuplicateDocumentMatch, 'financial_year' | 'voucher_no' | 'journal_id'>,
): string {
  const journal = match.journal_id?.trim();
  const journalParam = journal ? `&journal=${encodeURIComponent(journal)}` : '';
  return `/bilag/?aar=${match.financial_year}${journalParam}&sok=${encodeURIComponent(match.voucher_no)}`;
}

/** Confirmation text when attaching a file onto an existing register row. */
export function voucherDuplicateRowConfirmMessage(groups: readonly FileDuplicateGroup[]): string {
  const lines = groups.map((group) => {
    const first = group.matches[0]!;
    const extra = group.matches.length - 1;
    const suffix = extra > 0 ? t(` (+ ${extra} til)`, ` (+ ${extra} more)`) : '';
    const quoted = t(`«${group.filename}»`, `"${group.filename}"`);
    return `${quoted}: ${voucherDuplicateSummary(first)}${suffix}`;
  });
  const intro =
    groups.length === 1
      ? t(
          'Denne filen er kanskje allerede lastet opp:',
          'This file may already have been uploaded:',
        )
      : t(
          'Disse filene er kanskje allerede lastet opp:',
          'These files may already have been uploaded:',
        );
  const question =
    groups.length === 1
      ? t('Vil du legge ved filen likevel?', 'Do you want to attach the file anyway?')
      : t('Vil du legge ved filene likevel?', 'Do you want to attach the files anyway?');
  return `${intro}\n\n${lines.join('\n')}\n\n${question}`;
}
