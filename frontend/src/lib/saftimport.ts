/**
 * What the import page decides about the server's imports, kept out of the page
 * so it can be tested: which import is the one on screen, what the button says,
 * and the sentence that sums a review up.
 *
 * The figures themselves are the server's (`review`), never recomputed here.
 */

import type { MvaPeriodRow, SaftArchive, SaftImport, SaftMoveReview } from './api';
import { sanitizeDownloadFilename } from './faktura/downloads';
import { companyFileSlug, fileSize, todayIso } from './format';

/**
 * Whether the server is working on it: the page polls until it is not. Any
 * upload with a status, the printouts' too.
 */
export function isWorking(job: Pick<SaftImport, 'status'>): boolean {
  return job.status === 'reading' || job.status === 'posting';
}

/**
 * The import the page is about: the newest one not yet posted, or else the
 * newest posted one, so a person coming back sees what they left.
 *
 * Only imports of the books; comparisons have their own card.
 */
export function currentImport(jobs: SaftImport[]): SaftImport | null {
  const imports = jobs.filter((job) => job.purpose === 'import');
  return imports.find((job) => job.status !== 'posted') ?? imports[0] ?? null;
}

export function currentComparison(jobs: SaftImport[]): SaftImport | null {
  return jobs.find((job) => job.purpose === 'sammenligning') ?? null;
}

/**
 * Whether the server has posted the books and is keeping the export's
 * documents. `posted_at` is set in the books' own transaction, before the
 * documents, so it tells the two halves of a posting apart, and only the
 * second has a count to show.
 */
export function keepingDocuments(job: SaftImport): boolean {
  return job.status === 'posting' && job.posted_at !== null;
}

/** How many documents (including voucher attachments in a dump) the review's exports hold, kept on the yes. */
export function documentsIn(review: SaftMoveReview): number {
  return review.archives.reduce(
    (sum, archive) => sum + archive.documents + (archive.voucher_attachments ?? 0),
    0,
  );
}

/** «2025», «2024–2026». */
export function yearSpan(review: SaftMoveReview): string {
  const years = review.years.map((year) => year.year);
  if (years.length === 0) return '';
  const first = Math.min(...years);
  const last = Math.max(...years);
  return first === last ? String(first) : `${first}–${last}`;
}

/** What the post button says: the number, so the press says what it does. */
export function postLabel(review: SaftMoveReview): string {
  if (review.vouchers > 0) {
    return `Før ${review.vouchers.toLocaleString('nb-NO')} bilag`;
  }
  const opening = review.opening;
  if (opening !== null && (opening.action === 'post' || opening.action === 'replace')) {
    return 'Før inngående balanse';
  }
  // The books are in Myntos already (brought over before the documents were
  // kept), and the export's documents are what is left to do.
  const documents = documentsIn(review);
  if (documents > 0) return `Ta vare på ${plural(documents, 'dokument', 'dokumenter')}`;
  return 'Ingenting nytt å føre';
}

function plural(count: number, one: string, many: string): string {
  return `${count.toLocaleString('nb-NO')} ${count === 1 ? one : many}`;
}

/** The review in one sentence: what comes over, from where, and where the books start. */
export function summary(review: SaftMoveReview): string {
  const software = review.years.find((year) => year.software)?.software;
  const from = software ? ` fra ${software}` : '';
  const parts = [
    `Filene${from} gir ${plural(review.vouchers, 'nytt bilag', 'nye bilag')} for ${yearSpan(review)}.`,
  ];
  if (review.first_year_before !== null && review.first_year_after < review.first_year_before) {
    parts.push(
      `Regnskapet i Myntos starter da i ${review.first_year_after}, ikke i ${review.first_year_before}.`,
    );
  }
  const already = review.years.reduce((sum, year) => sum + year.already_imported, 0);
  if (already > 0) parts.push(`${plural(already, 'bilag er', 'bilag er')} hentet før og hoppes over.`);
  return parts.join(' ');
}

/** One export in the review: «fiken-komplett-gard.zip»: 1 204 dokumenter, 512.0 MB. */
export function archiveLine(archive: SaftArchive): string {
  const attached = archive.voucher_attachments ?? 0;
  if (archive.dump_source && attached > 0) {
    const bits = [`${plural(attached, 'bilagsvedlegg', 'bilagsvedlegg')} som legges rett på bilagene`];
    if (archive.documents > 0) {
      bits.push(`${plural(archive.documents, 'annet dokument', 'andre dokumenter')} til dokumentarkivet`);
    }
    if ((archive.products_count ?? 0) > 0) {
      bits.push(plural(archive.products_count ?? 0, 'produkt', 'produkter'));
    }
    return `«${archive.file_name}» (${fileSize(archive.bytes)}) har ${bits.join(' og ')}.`;
  }
  return (
    `«${archive.file_name}» har ${plural(archive.documents, 'dokument', 'dokumenter')} ` +
    `(${fileSize(archive.bytes)}) som tas vare på i Myntos.`
  );
}

/** Why a file in the export is not kept, as the review lists it. */
export function skipReason(reason: SaftArchive['skipped'][number]['reason']): string {
  switch (reason) {
    case 'encrypted':
      return 'låst med passord';
    case 'too_large':
      return 'større enn 100 MB';
    case 'too_many':
      return 'over det Myntos tar fra en eksport';
    case 'broken':
      return 'kunne ikke pakkes ut';
  }
}

/** What was kept of the exports' documents, once they are; null before or without any. */
export function keptSummary(archives: SaftArchive[]): string | null {
  if (
    archives.length === 0 ||
    archives.every(
      (archive) =>
        archive.kept === null &&
        (archive.attached === null || archive.attached === undefined),
    )
  ) {
    return null;
  }
  const sum = (pick: (archive: SaftArchive) => number | null | undefined): number =>
    archives.reduce((total, archive) => total + (pick(archive) ?? 0), 0);
  const parts: string[] = [];
  const attached = sum((a) => a.attached);
  const alreadyAttached = sum((a) => a.already_attached);
  const productsAdded = sum((a) => a.products_added);
  const kept = sum((a) => a.kept);
  const already = sum((a) => a.already_kept);
  const hasDump = archives.some((a) => Boolean(a.dump_source));

  if (attached > 0) {
    parts.push(`La ${plural(attached, 'vedlegg', 'vedlegg')} rett på bilagene.`);
  }
  if (alreadyAttached > 0) {
    parts.push(`${plural(alreadyAttached, 'bilagsvedlegg var', 'bilagsvedlegg var')} lagt på fra før.`);
  }
  if (productsAdded > 0) {
    parts.push(`La til ${plural(productsAdded, 'produkt', 'produkter')}.`);
  }
  if (!hasDump || kept > 0 || parts.length === 0) {
    parts.push(`Tok vare på ${plural(kept, 'dokument', 'dokumenter')} fra eksporten.`);
  }
  if (already > 0) parts.push(`${plural(already, 'dokument', 'dokumenter')} var tatt vare på fra før.`);
  const skipped = sum((a) => a.skipped_count);
  if (skipped > 0) parts.push(`${plural(skipped, 'fil', 'filer')} i eksporten ble ikke tatt vare på.`);
  return parts.join(' ');
}

/** «Ført 601 bilag for 2025–2026.» for a posted import, and what was kept of its export. */
export function postedSummary(result: SaftMoveReview): string {
  const kept = keptSummary(result.archives);
  // A posting of the documents alone posted no books, and says nothing about them.
  if (!result.postable) return kept ?? '';
  const parts = [`Ført ${plural(result.vouchers, 'bilag', 'bilag')} for ${yearSpan(result)}.`];
  const opening = result.opening;
  if (opening !== null && (opening.action === 'post' || opening.action === 'replace')) {
    parts.push(`Inngående balanse er ført per 1. januar ${opening.year}.`);
  }
  const added = [
    result.accounts_to_add.length > 0 ? plural(result.accounts_to_add.length, 'konto', 'kontoer') : null,
    result.parties_to_add.length > 0
      ? plural(result.parties_to_add.length, 'kunde eller leverandør', 'kunder og leverandører')
      : null,
    result.dimensions_to_add.length > 0
      ? plural(result.dimensions_to_add.length, 'avdeling eller produkt', 'avdelinger og produkter')
      : null,
  ].filter((part): part is string => part !== null);
  if (added.length > 0) parts.push(`La til ${added.join(', ')}.`);
  if (kept !== null) parts.push(kept);
  return parts.join(' ');
}

/** The complete earlier years the import left open, for the link to Årsavslutning. */
export function yearsToClose(review: SaftMoveReview): number[] {
  const last = Math.max(...review.years.map((year) => year.year));
  return review.years.filter((year) => year.complete && year.year < last).map((year) => year.year);
}

/**
 * The VAT terms of the imported years to ask about: over, and neither filed
 * from Myntos nor already said to be filed elsewhere.
 *
 * Asked here because this is the moment a person knows the answer: they have
 * just brought the old program's books over. Left to the MVA page, every one
 * of those terms read as overdue and offered «Send», and a second melding for
 * a term replaces the first at Skatteetaten.
 */
export function termsToConfirm(periods: MvaPeriodRow[]): MvaPeriodRow[] {
  return periods.filter(
    (row) =>
      row.is_over && !row.filed_elsewhere && row.status !== 'sendt' && row.status !== 'mottatt',
  );
}

/**
 * The day recorded as the filing day when the person does not give one.
 *
 * The deadline once it has passed, today before then: the same default the
 * MVA page fills in, and always a day the backend accepts (after the term
 * ended, not in the future).
 */
export function defaultFiledOn(row: MvaPeriodRow, today: string): string {
  return today < row.deadline ? today : row.deadline;
}

/** Format `yyyymmddhhmmss` in Europe/Oslo time, matching Skatteetaten's RF-1363 SAF-T filename rule. */
export function saftOsloTimestamp(now: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Europe/Oslo',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(now);
  const pick = (type: Intl.DateTimeFormatPartTypes): string =>
    parts.find((p) => p.type === type)?.value ?? '00';
  return `${pick('year')}${pick('month')}${pick('day')}${pick('hour')}${pick('minute')}${pick('second')}`;
}

export function saftExportFilename(
  company: { id: number; orgnr: string | null | undefined },
  now: Date = new Date(),
): string {
  const slug = companyFileSlug(company);
  return sanitizeDownloadFilename(`SAF-T Financial_${slug}_${saftOsloTimestamp(now)}_1_1.xml`, 'SAF-T.xml');
}

export function excelExportFilename(
  company: { id: number; orgnr: string | null | undefined },
  year: number,
): string {
  return sanitizeDownloadFilename(`regnskap_${companyFileSlug(company)}_${year}.xlsx`, `regnskap_${year}.xlsx`);
}

export function dumpExportFilename(
  company: { id: number; orgnr: string | null | undefined },
  year?: number,
  today: string = todayIso(),
): string {
  const stamp = today.replace(/-/g, '');
  const slug = companyFileSlug(company);
  const raw =
    year === undefined ? `myntos-dump-${slug}-${stamp}.zip` : `myntos-dump-${slug}-${year}-${stamp}.zip`;
  return sanitizeDownloadFilename(raw, 'myntos-dump.zip');
}

export function fullExportFilename(
  company: { id: number; orgnr: string | null | undefined },
  today: string = todayIso(),
): string {
  const stamp = today.replace(/-/g, '');
  return sanitizeDownloadFilename(`myntos-eksport-${companyFileSlug(company)}-${stamp}.zip`, 'myntos-eksport.zip');
}

export function section75Filename(
  company: { id: number; orgnr: string | null | undefined },
  format: 'pdf' | 'txt',
): string {
  return sanitizeDownloadFilename(
    `melding-paragraf-7-5-${companyFileSlug(company)}.${format}`,
    `paragraf-7-5.${format}`,
  );
}
