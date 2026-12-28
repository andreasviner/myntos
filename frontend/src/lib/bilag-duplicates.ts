/**
 * Client-side SHA-256 hashing and duplicate-bilag helpers for `/kontantstrom/`.
 *
 * Hashing happens in the browser with Web Crypto (`crypto.subtle`) so a user
 * who accidentally picks the same PDF they just registered gets a warning
 * within milliseconds, even while AI document reading is still running or when
 * KI is disabled / not installed. If `crypto.subtle` is unavailable (for
 * example in an insecure non-localhost dev context), server-side matches from
 * `InvoiceSuggestion.duplicate_attachments` still feed the same grouping helper.
 */

import type { DuplicateDocumentMatch } from './api';
import { isoDate } from './format';
import { t } from './i18n';

export interface FileDuplicateGroup {
  /** The chosen File when known, or null for server-only matches without a local digest. */
  file: File | null;
  /** Display filename (the newly chosen file's name, falling back to the archived filename). */
  filename: string;
  /** Matching active vouchers in this company, newest first and deduplicated by voucher_id. */
  matches: DuplicateDocumentMatch[];
}

/**
 * Lowercase 64-character SHA-256 hex digest of `blob`, or `null` when Web Crypto
 * is unavailable or reading the file fails.
 */
export async function sha256Hex(blob: Blob): Promise<string | null> {
  const subtle = globalThis.crypto?.subtle;
  if (subtle === undefined) return null;
  try {
    const buffer = await blob.arrayBuffer();
    const digest = await subtle.digest('SHA-256', buffer);
    const bytes = new Uint8Array(digest);
    let hex = '';
    for (const byte of bytes) {
      hex += byte.toString(16).padStart(2, '0');
    }
    return hex;
  } catch {
    return null;
  }
}

function deduplicateByVoucher(matches: readonly DuplicateDocumentMatch[]): DuplicateDocumentMatch[] {
  const seen = new Set<number>();
  const unique: DuplicateDocumentMatch[] = [];
  for (const match of matches) {
    if (seen.has(match.voucher_id)) continue;
    seen.add(match.voucher_id);
    unique.push(match);
  }
  return unique;
}

/**
 * Pair the currently chosen files with any matching active vouchers returned by
 * the backend (`duplikatsjekk` or `suggestion.duplicate_attachments`).
 *
 * When local SHA-256 digests are available, every match is tied directly to its
 * `File` object so the UI can mark the exact file row and offer a one-click
 * «Fjern fil». When `crypto.subtle` was unavailable, unmatched server results
 * are still grouped by `sha256` so the warning never goes silent.
 */
export function groupDuplicateFiles(
  files: readonly File[],
  digestsByFile: ReadonlyMap<File, string | null>,
  matches: readonly DuplicateDocumentMatch[],
): FileDuplicateGroup[] {
  if (matches.length === 0 || files.length === 0) return [];

  const byDigest = new Map<string, DuplicateDocumentMatch[]>();
  for (const match of matches) {
    const key = match.sha256.toLowerCase();
    const list = byDigest.get(key);
    if (list === undefined) byDigest.set(key, [match]);
    else list.push(match);
  }

  const groups: FileDuplicateGroup[] = [];
  const matchedDigests = new Set<string>();

  for (const file of files) {
    const digest = digestsByFile.get(file)?.toLowerCase() ?? null;
    if (digest === null) continue;
    const found = byDigest.get(digest);
    if (found === undefined || found.length === 0) continue;
    matchedDigests.add(digest);
    groups.push({
      file,
      filename: file.name,
      matches: deduplicateByVoucher(found),
    });
  }

  // Fallback when local hashing was unavailable (for example plain HTTP in dev):
  // surface server-detected duplicates from the proposal anyway.
  const hasUnhashedFiles = files.some((file) => (digestsByFile.get(file) ?? null) === null);
  if (hasUnhashedFiles) {
    for (const [digest, found] of byDigest.entries()) {
      if (matchedDigests.has(digest)) continue;
      const unique = deduplicateByVoucher(found);
      if (unique.length === 0) continue;
      const onlyFile = files.length === 1 ? (files[0] ?? null) : null;
      groups.push({
        file: onlyFile,
        filename: onlyFile?.name ?? unique[0]!.filename,
        matches: unique,
      });
    }
  }

  return groups;
}

function duplicateVoucherRef(
  match: Pick<DuplicateDocumentMatch, 'voucher_no' | 'journal_id'>,
): string {
  const journal = (match.journal_id ?? '').trim();
  return journal ? `${journal} ${match.voucher_no}` : match.voucher_no;
}

/**
 * Whether a backend warning string in `InvoiceSuggestion.warnings` is already
 * represented by our dedicated duplicate-file banner. Filtering these out of
 * `#doc-warnings` prevents showing the exact same warning twice on `/kontantstrom/`.
 */
export function isDuplicateWarningLine(
  warning: string,
  matches: readonly DuplicateDocumentMatch[],
): boolean {
  if (matches.length === 0) return false;
  return matches.some((match) => {
    const ref = duplicateVoucherRef(match);
    return (
      warning.includes(`er kanskje allerede lastet opp (bilag ${ref}`) ||
      warning.includes(`er kanskje allerede lastet opp (bilag ${match.voucher_no}`) ||
      warning.includes(`may already have been uploaded (voucher ${ref}`) ||
      warning.includes(`may already have been uploaded (voucher ${match.voucher_no}`)
    );
  });
}

/** Headline for the duplicate warning card above the entry fields. */
export function duplicateWarningHeading(groupCount: number): string {
  return groupCount === 1
    ? t('Denne filen er kanskje allerede lastet opp', 'This file may already have been uploaded')
    : t('Disse filene er kanskje allerede lastet opp', 'These files may already have been uploaded');
}

/** Short factual summary of one existing voucher that already carries the file. */
export function duplicateVoucherSummary(match: DuplicateDocumentMatch): string {
  const when = isoDate(match.occurred_on);
  const desc = match.description.trim();
  const ref = duplicateVoucherRef(match);
  const base = t(`Bilag ${ref} (${when})`, `Voucher ${ref} (${when})`);
  return desc ? `${base}: ${desc}` : base;
}

/**
 * Confirmation text when attaching a file directly onto an existing register row
 * and that exact file already sits on an active voucher.
 */
export function duplicateRowConfirmMessage(groups: readonly FileDuplicateGroup[]): string {
  const lines = groups.map((group) => {
    const first = group.matches[0]!;
    const extra = group.matches.length - 1;
    const suffix = extra > 0 ? t(` (+ ${extra} til)`, ` (+ ${extra} more)`) : '';
    const quoted = t(`«${group.filename}»`, `"${group.filename}"`);
    return `${quoted}: ${duplicateVoucherSummary(first)}${suffix}`;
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
