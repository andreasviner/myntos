/**
 * The document archive's rules that are worth testing: what a file is called,
 * which documents belong to a loan, a contract or a customer, and when the
 * uploader's name is worth showing.
 *
 * The archive is the company's filing cabinet beside the books: loan
 * agreements, contracts, leases. It is not the bilag archive. A paper here can
 * be renamed, refiled and deleted; a bilag on a voucher never can.
 */

import {
  ApiError,
  deleteArchiveDocument,
  requestBlob,
  updateArchiveDocument,
  type ArchiveDocument,
  type ArchiveFiling,
  type CompanyLoan,
  type Party,
} from './api';
import type { CompanyContract } from './api_spesial';
import { setStatus, triggerBlobDownload } from './dom';
import { sanitizeDownloadFilename } from './faktura/downloads';
import { fileSize, isoDate } from './format';
import { t } from './i18n';

/**
 * What the file dialog offers. The backend decides from the bytes, so this is
 * a convenience for the picker and never the check.
 */
export const ARCHIVE_ACCEPT = [
  '.pdf',
  '.png',
  '.jpg',
  '.jpeg',
  '.webp',
  '.gif',
  '.heic',
  '.docx',
  '.xlsx',
  '.pptx',
  '.odt',
  '.ods',
].join(',');

const KIND_BY_TYPE: Record<string, () => string> = {
  'application/pdf': () => 'PDF',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': () => 'Word',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': () => 'Excel',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation': () => 'PowerPoint',
  'application/vnd.oasis.opendocument.text': () => t('Tekstdokument', 'Text document'),
  'application/vnd.oasis.opendocument.spreadsheet': () => t('Regneark', 'Spreadsheet'),
};

/** A short name for the format, as a person would say it: «PDF», «Word», «Bilde». */
export function documentKind(contentType: string): string {
  const named = KIND_BY_TYPE[contentType];
  if (named !== undefined) return named();
  if (contentType.startsWith('image/')) return t('Bilde', 'Image');
  return t('Fil', 'File');
}

/** The calendar in Norway, as `yyyy-mm-dd` (the `sv-SE` locale writes dates that way). */
const OSLO_DAY = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Europe/Oslo',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

/**
 * The day a document was filed, in Norway, written the way every other date in
 * Myntos is.
 *
 * `uploaded_at` is a UTC instant. `isoDate` alone would cut the date off the
 * string and file something uploaded at 00:30 on 1 March under 28 February.
 */
export function uploadedOn(iso: string): string {
  const moment = new Date(iso);
  if (!Number.isFinite(moment.getTime())) return iso;
  return isoDate(OSLO_DAY.format(moment));
}

/** Whether `doc` is filed under everything `filing` names. */
export function isFiledUnder(doc: ArchiveDocument, filing: ArchiveFiling): boolean {
  if (typeof filing.party_id === 'number' && doc.party_id !== filing.party_id) return false;
  if (typeof filing.loan_id === 'number' && doc.loan_id !== filing.loan_id) return false;
  if (typeof filing.contract_id === 'number' && doc.contract_id !== filing.contract_id) {
    return false;
  }
  return true;
}

/** The documents filed under one loan, contract or customer, newest first as listed. */
export function documentsFor(docs: readonly ArchiveDocument[], filing: ArchiveFiling): ArchiveDocument[] {
  return docs.filter((doc) => isFiledUnder(doc, filing));
}

/**
 * The archive with one item's documents replaced by `replacement`, after a
 * panel uploaded or deleted something. Keeps the page's counts true without
 * asking the server for the whole archive again.
 */
export function replaceFiled(
  docs: readonly ArchiveDocument[],
  filing: ArchiveFiling,
  replacement: readonly ArchiveDocument[],
): ArchiveDocument[] {
  return [...replacement, ...docs.filter((doc) => !isFiledUnder(doc, filing))].sort(newestFirst);
}

/**
 * The archive page's filter value for one filing, such as `loan-5`. The
 * «Dokumenter» sections link to `/dokumentarkiv/?under=<key>`, so the archive
 * opens on the documents the section showed rather than on all of them.
 */
export function filterKey(filing: ArchiveFiling): string {
  if (typeof filing.loan_id === 'number') return `loan-${filing.loan_id}`;
  if (typeof filing.contract_id === 'number') return `contract-${filing.contract_id}`;
  if (typeof filing.party_id === 'number') return `party-${filing.party_id}`;
  return '';
}

/**
 * Whether `doc` belongs under a filter value: one from {@link filterKey},
 * `none` for documents filed under nothing, or empty for all of them. An
 * unknown value hides nothing, so a stale link still shows the archive.
 */
export function matchesFilter(doc: ArchiveDocument, key: string): boolean {
  if (key === 'none') {
    return doc.party_id === null && doc.loan_id === null && doc.contract_id === null;
  }
  const match = /^(party|loan|contract)-(\d+)$/.exec(key);
  if (match === null) return true;
  const id = Number(match[2]);
  if (match[1] === 'party') return doc.party_id === id;
  if (match[1] === 'loan') return doc.loan_id === id;
  return doc.contract_id === id;
}

export function newestFirst(a: ArchiveDocument, b: ArchiveDocument): number {
  if (a.uploaded_at !== b.uploaded_at) return a.uploaded_at < b.uploaded_at ? 1 : -1;
  return b.id - a.id;
}

/** The label on a «Dokumenter» button: the count only when there is one. */
export function documentsButtonLabel(count: number): string {
  return count > 0 ? t(`Dokumenter (${count})`, `Documents (${count})`) : t('Dokumenter', 'Documents');
}

export interface FilingLabel {
  kind: 'party' | 'loan' | 'contract';
  label: string;
}

/** What a document is filed under, as short labels for its row. */
export function filingLabels(doc: ArchiveDocument): FilingLabel[] {
  const labels: FilingLabel[] = [];
  if (doc.party_id !== null) {
    labels.push({ kind: 'party', label: doc.party_name ?? t('Kunde eller leverandør', 'Customer or supplier') });
  }
  if (doc.loan_id !== null) {
    labels.push({ kind: 'loan', label: `${t('Lån', 'Loan')}: ${doc.loan_name ?? ''}`.trim() });
  }
  if (doc.contract_id !== null) {
    labels.push({
      kind: 'contract',
      label: `${t('Avtale', 'Contract')}: ${doc.contract_title ?? ''}`.trim(),
    });
  }
  return labels;
}

/**
 * Distinct uploaders, counting "not recorded" as one of them.
 *
 * The rule from lib/authors.ts: who uploaded a document is shown only when the
 * archive has more than one hand in it, and hands are told apart by id, never
 * by name.
 */
export function uploaderCount(docs: readonly ArchiveDocument[]): number {
  return new Set(docs.map((doc) => doc.uploaded_by_user_id ?? 'ukjent')).size;
}

/** Whether a document matches what was typed in the search box. */
export function matchesSearch(doc: ArchiveDocument, query: string): boolean {
  const needle = query.trim().toLocaleLowerCase('nb');
  if (needle === '') return true;
  return [doc.title, doc.filename, doc.party_name, doc.loan_name, doc.contract_title]
    .filter((value): value is string => typeof value === 'string')
    .some((value) => value.toLocaleLowerCase('nb').includes(needle));
}

export interface FilingChoice {
  value: number;
  label: string;
}

export interface FilingChoiceGroup {
  label: string;
  choices: FilingChoice[];
}

export function partyChoiceGroups(parties: readonly Party[]): FilingChoiceGroup[] {
  const byName = [...parties].sort((a, b) => a.name.localeCompare(b.name, 'nb'));
  return [
    {
      label: t('Kunder', 'Customers'),
      choices: byName
        .filter((p) => p.party_type === 'kunde')
        .map((p) => ({ value: p.id, label: p.name })),
    },
    {
      label: t('Leverandører', 'Suppliers'),
      choices: byName
        .filter((p) => p.party_type !== 'kunde')
        .map((p) => ({ value: p.id, label: p.name })),
    },
  ].filter((group) => group.choices.length > 0);
}

export function loanFilingChoices(loans: readonly CompanyLoan[]): FilingChoice[] {
  return loans.map((loan) => ({ value: loan.id, label: `${loan.name} (${loan.lender_name})` }));
}

export function contractFilingChoices(contracts: readonly CompanyContract[]): FilingChoice[] {
  return contracts.map((c) => ({ value: c.id, label: `${c.title} (${c.counterparty_name})` }));
}

/**
 * Populate a filing `<select>` with grouped choices.
 *
 * When `selectedId` is not present in `groups` (for example if loading the
 * reference list failed transiently or the linked record was archived), a
 * preserved `<option>` is inserted so editing a document's title can never
 * silently detach its existing filing link.
 */
export function fillFilingSelect(
  select: HTMLSelectElement,
  groups: readonly FilingChoiceGroup[],
  selectedId: number | null,
  fallbackLabel?: string | null,
): void {
  const none = document.createElement('option');
  none.value = '';
  none.textContent = t('Ingen', 'None');
  select.replaceChildren(none);

  let foundSelected = selectedId === null;
  for (const group of groups) {
    let parent: HTMLSelectElement | HTMLOptGroupElement = select;
    if (groups.length > 1) {
      const optgroup = document.createElement('optgroup');
      optgroup.label = group.label;
      parent = optgroup;
    }
    for (const choice of group.choices) {
      const option = document.createElement('option');
      option.value = String(choice.value);
      option.textContent = choice.label;
      option.dataset.noTranslate = '';
      if (choice.value === selectedId) {
        option.selected = true;
        foundSelected = true;
      }
      parent.append(option);
    }
    if (parent !== select) select.append(parent);
  }

  if (!foundSelected && selectedId !== null) {
    const kept = document.createElement('option');
    kept.value = String(selectedId);
    kept.textContent = fallbackLabel?.trim() || `#${selectedId}`;
    kept.dataset.noTranslate = '';
    kept.selected = true;
    select.append(kept);
  }
}

export function selectedNumericOption(select: HTMLSelectElement): number | null {
  return select.value === '' ? null : Number(select.value);
}

/** Uploader label for one archive row, distinguishing a real user name from «Ukjent». */
export function archiveUploaderLabel(
  doc: Pick<ArchiveDocument, 'uploaded_by_name'>,
): { text: string; isKnown: boolean } {
  const trimmed = doc.uploaded_by_name?.trim() ?? '';
  if (trimmed !== '') return { text: trimmed, isKnown: true };
  return { text: t('Ukjent', 'Unknown'), isKnown: false };
}

/** Rebuild the archive filter dropdown to list only entities that have filed documents. */
export function populateArchiveFilterSelect(
  select: HTMLSelectElement,
  docs: readonly ArchiveDocument[],
  initialWanted: string,
): void {
  const previous = select.value;
  const all = document.createElement('option');
  all.value = '';
  all.textContent = t('Alle dokumenter', 'All documents');
  const options: HTMLElement[] = [all];
  if (docs.some((doc) => matchesFilter(doc, 'none'))) {
    const none = document.createElement('option');
    none.value = 'none';
    none.textContent = t('Ikke arkivert under noe', 'Not filed under anything');
    options.push(none);
  }
  const groups: { label: string; kind: string; entries: Map<number, string> }[] = [
    { label: t('Kunder og leverandører', 'Customers and suppliers'), kind: 'party', entries: new Map() },
    { label: t('Lån', 'Loans'), kind: 'loan', entries: new Map() },
    { label: t('Avtaler', 'Contracts'), kind: 'contract', entries: new Map() },
  ];
  for (const doc of docs) {
    if (doc.party_id !== null) {
      groups[0]!.entries.set(
        doc.party_id,
        doc.party_name?.trim() || t('Kunde eller leverandør', 'Customer or supplier'),
      );
    }
    if (doc.loan_id !== null) {
      groups[1]!.entries.set(doc.loan_id, doc.loan_name?.trim() || `${t('Lån', 'Loan')} #${doc.loan_id}`);
    }
    if (doc.contract_id !== null) {
      groups[2]!.entries.set(
        doc.contract_id,
        doc.contract_title?.trim() || `${t('Avtale', 'Contract')} #${doc.contract_id}`,
      );
    }
  }
  for (const group of groups) {
    if (group.entries.size === 0) continue;
    const optgroup = document.createElement('optgroup');
    optgroup.label = group.label;
    const sorted = [...group.entries].sort((a, b) => a[1].localeCompare(b[1], 'nb'));
    for (const [id, label] of sorted) {
      const option = document.createElement('option');
      option.value = `${group.kind}-${id}`;
      option.textContent = label;
      option.dataset.noTranslate = '';
      optgroup.append(option);
    }
    options.push(optgroup);
  }
  select.replaceChildren(...options);
  const wanted = initialWanted || previous;
  select.value = [...select.options].some((o) => o.value === wanted) ? wanted : '';
}

function archiveCell(...children: (Node | string)[]): HTMLTableCellElement {
  const td = document.createElement('td');
  td.append(...children);
  return td;
}

/**
 * Download one company-scoped archive document through `requestBlob()`,
 * enforcing the active-company tenant wall, filename sanitization, MIME
 * neutralization, and `pagehide`-safe object URL cleanup.
 */
export async function downloadArchiveDocument(options: {
  companyId: number;
  documentId: number;
  filename: string;
  trigger?: HTMLButtonElement | null;
  onError?: (error: unknown) => void;
}): Promise<void> {
  const { companyId, documentId, filename, trigger = null, onError } = options;
  if (trigger?.disabled || trigger?.dataset.downloading === 'true') return;
  if (
    !Number.isSafeInteger(companyId) ||
    companyId < 1 ||
    !Number.isSafeInteger(documentId) ||
    documentId < 1
  ) {
    onError?.(
      new ApiError(
        0,
        t('Ugyldig dokumentadresse.', 'Invalid document address.'),
        'invalid_path',
      ),
    );
    return;
  }

  if (trigger !== null) {
    trigger.dataset.downloading = 'true';
    trigger.disabled = true;
    trigger.setAttribute('aria-busy', 'true');
  }
  try {
    const blob = await requestBlob(
      `/api/v1/companies/${companyId}/dokumentarkiv/${documentId}/fil`,
      { cache: 'no-store' },
    );
    const safeName = sanitizeDownloadFilename(filename, `dokument-${documentId}`);
    triggerBlobDownload(blob, safeName, 4000);
  } catch (error: unknown) {
    onError?.(error);
  } finally {
    if (trigger !== null) {
      delete trigger.dataset.downloading;
      trigger.disabled = false;
      trigger.removeAttribute('aria-busy');
    }
  }
}

/** Render one document table row for `/dokumentarkiv/`. */
export function buildArchiveTableRow(options: {
  companyId: number;
  doc: ArchiveDocument;
  showUploader: boolean;
  canWrite: boolean;
  onEdit: (doc: ArchiveDocument, row: HTMLTableRowElement) => void;
  onDelete: (doc: ArchiveDocument, row: HTMLTableRowElement) => void;
  onDownloadError?: (error: unknown) => void;
}): HTMLTableRowElement {
  const { companyId, doc, showUploader, canWrite, onEdit, onDelete, onDownloadError } = options;
  const row = document.createElement('tr');

  const docCell = document.createElement('div');
  docCell.className = 'doc-cell';
  const downloadBtn = document.createElement('button');
  downloadBtn.type = 'button';
  downloadBtn.className = 'doc-download-btn';
  downloadBtn.textContent = doc.title;
  downloadBtn.title = t(`Last ned ${doc.filename}`, `Download ${doc.filename}`);
  downloadBtn.dataset.noTranslate = '';
  downloadBtn.addEventListener('click', () => {
    void downloadArchiveDocument({
      companyId,
      documentId: doc.id,
      filename: doc.filename,
      trigger: downloadBtn,
      onError: onDownloadError,
    });
  });
  const file = document.createElement('span');
  file.className = 'doc-file';
  file.textContent = doc.filename;
  file.dataset.noTranslate = '';
  docCell.append(downloadBtn, file);

  const filed = document.createElement('div');
  filed.className = 'filed';
  const labels = filingLabels(doc);
  if (labels.length === 0) {
    filed.textContent = '-';
  } else {
    for (const item of labels) {
      const badge = document.createElement('span');
      badge.className = 'badge';
      badge.textContent = item.label;
      badge.title = item.label;
      badge.dataset.noTranslate = '';
      filed.append(badge);
    }
  }

  const when = document.createElement('div');
  when.className = 'when';
  when.textContent = uploadedOn(doc.uploaded_at);
  const whenCell = archiveCell(when);
  if (showUploader) {
    const by = document.createElement('div');
    by.className = 'by-line';
    const uploader = archiveUploaderLabel(doc);
    by.textContent = uploader.text;
    if (uploader.isKnown) by.dataset.noTranslate = '';
    whenCell.append(by);
  }

  const format = document.createElement('span');
  format.className = 'format';
  format.textContent = `${documentKind(doc.content_type)} · ${fileSize(doc.byte_size)}`;

  const actions = document.createElement('div');
  actions.className = 'row-actions';
  row.append(archiveCell(docCell), archiveCell(filed), whenCell, archiveCell(format), archiveCell(actions));

  if (!canWrite) return row;

  const edit = document.createElement('button');
  edit.type = 'button';
  edit.className = 'btn-link';
  edit.textContent = t('Endre', 'Edit');
  edit.setAttribute('aria-label', t(`Endre «${doc.title}»`, `Edit "${doc.title}"`));
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'btn-danger-link';
  remove.textContent = t('Slett', 'Delete');
  remove.setAttribute('aria-label', t(`Slett «${doc.title}»`, `Delete "${doc.title}"`));
  actions.append(edit, remove);

  edit.addEventListener('click', () => onEdit(doc, row));
  remove.addEventListener('click', () => onDelete(doc, row));
  return row;
}

function archiveStepRow(className: string, ...content: Node[]): HTMLTableRowElement {
  const tr = document.createElement('tr');
  tr.className = `detail-row step-row ${className}`;
  const td = document.createElement('td');
  td.colSpan = 5;
  td.append(...content);
  tr.append(td);
  return tr;
}

function archiveErrorText(err: unknown, fallback: string): string {
  return err instanceof ApiError ? err.message : fallback;
}

export interface ArchiveStepDeps {
  companyId: number;
  parties: readonly Party[];
  loans: readonly CompanyLoan[];
  contracts: readonly CompanyContract[];
  canWrite: () => boolean;
  onClose: (step: HTMLTableRowElement, row: HTMLTableRowElement) => void;
  onSaved: (updated: ArchiveDocument) => void;
  onDeleted: (doc: ArchiveDocument) => void;
}

/** Build the inline edit row beneath a document row on `/dokumentarkiv/`. */
export function buildArchiveEditRow(
  doc: ArchiveDocument,
  row: HTMLTableRowElement,
  deps: ArchiveStepDeps,
): HTMLTableRowElement {
  const form = document.createElement('form');
  form.noValidate = true;
  const grid = document.createElement('div');
  grid.className = 'edit-grid';

  const titleLabel = document.createElement('label');
  titleLabel.className = 'field';
  const titleText = document.createElement('span');
  titleText.textContent = t('Tittel', 'Title');
  const title = document.createElement('input');
  title.type = 'text';
  title.maxLength = 200;
  title.value = doc.title;
  titleLabel.append(titleText, title);
  grid.append(titleLabel);

  function choiceField(
    label: string,
    groups: FilingChoiceGroup[],
    current: number | null,
    fallbackLabel: string | null,
  ): HTMLSelectElement | null {
    if (groups.every((group) => group.choices.length === 0) && current === null) return null;
    const wrap = document.createElement('label');
    wrap.className = 'field';
    const text = document.createElement('span');
    text.textContent = label;
    const select = document.createElement('select');
    fillFilingSelect(select, groups, current, fallbackLabel);
    wrap.append(text, select);
    grid.append(wrap);
    return select;
  }

  const party = choiceField(
    t('Kunde eller leverandør', 'Customer or supplier'),
    partyChoiceGroups(deps.parties),
    doc.party_id,
    doc.party_name,
  );
  const loan = choiceField(
    t('Lån', 'Loan'),
    [{ label: '', choices: loanFilingChoices(deps.loans) }],
    doc.loan_id,
    doc.loan_name,
  );
  const contract = choiceField(
    t('Avtale', 'Contract'),
    [{ label: '', choices: contractFilingChoices(deps.contracts) }],
    doc.contract_id,
    doc.contract_title,
  );

  const actions = document.createElement('div');
  actions.className = 'step-actions';
  const save = document.createElement('button');
  save.type = 'submit';
  save.className = 'btn btn-primary btn-small';
  save.textContent = t('Lagre', 'Save');
  const cancel = document.createElement('button');
  cancel.type = 'button';
  cancel.className = 'btn btn-ghost btn-small';
  cancel.textContent = t('Avbryt', 'Cancel');
  const status = document.createElement('p');
  status.className = 'status';
  status.setAttribute('role', 'status');
  status.hidden = true;
  actions.append(save, cancel, status);
  form.append(grid, actions);

  const step = archiveStepRow('edit-row', form);
  cancel.addEventListener('click', () => deps.onClose(step, row));
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (save.disabled || !deps.canWrite()) return;
    if (title.value.trim() === '') {
      setStatus(status, t('Skriv en tittel på dokumentet.', 'Give the document a title.'));
      title.focus();
      return;
    }
    const changes: { title: string } & ArchiveFiling = { title: title.value };
    if (party !== null) changes.party_id = selectedNumericOption(party);
    if (loan !== null) changes.loan_id = selectedNumericOption(loan);
    if (contract !== null) changes.contract_id = selectedNumericOption(contract);
    save.disabled = true;
    save.textContent = t('Lagrer …', 'Saving …');
    updateArchiveDocument(deps.companyId, doc.id, changes)
      .then((updated) => deps.onSaved(updated))
      .catch((err: unknown) => {
        setStatus(
          status,
          archiveErrorText(err, t('Vi fikk ikke lagret endringen.', 'We could not save the change.')),
        );
        save.disabled = false;
        save.textContent = t('Lagre', 'Save');
      });
  });
  return step;
}

/** Build the inline permanent-delete confirmation row beneath a document row on `/dokumentarkiv/`. */
export function buildArchiveConfirmRow(
  doc: ArchiveDocument,
  row: HTMLTableRowElement,
  deps: Pick<ArchiveStepDeps, 'companyId' | 'canWrite' | 'onClose' | 'onDeleted'>,
): HTMLTableRowElement {
  const text = document.createElement('p');
  text.className = 'confirm-text';
  text.textContent = t(
    `Slette «${doc.title}» for godt? Filen kan ikke hentes tilbake.`,
    `Delete "${doc.title}" for good? The file cannot be recovered.`,
  );
  const actions = document.createElement('div');
  actions.className = 'step-actions';
  const yes = document.createElement('button');
  yes.type = 'button';
  yes.className = 'btn btn-fare btn-small';
  yes.textContent = t('Slett for godt', 'Delete for good');
  const no = document.createElement('button');
  no.type = 'button';
  no.className = 'btn btn-ghost btn-small';
  no.textContent = t('Avbryt', 'Cancel');
  const status = document.createElement('p');
  status.className = 'status';
  status.setAttribute('role', 'status');
  status.hidden = true;
  actions.append(yes, no, status);

  const step = archiveStepRow('confirm-row', text, actions);
  no.addEventListener('click', () => deps.onClose(step, row));
  yes.addEventListener('click', () => {
    if (yes.disabled || !deps.canWrite()) return;
    yes.disabled = true;
    no.disabled = true;
    yes.textContent = t('Sletter …', 'Deleting …');
    deleteArchiveDocument(deps.companyId, doc.id)
      .then(() => deps.onDeleted(doc))
      .catch((err: unknown) => {
        setStatus(
          status,
          archiveErrorText(
            err,
            t('Vi fikk ikke slettet dokumentet.', 'We could not delete the document.'),
          ),
        );
        yes.disabled = false;
        no.disabled = false;
        yes.textContent = t('Slett for godt', 'Delete for good');
      });
  });
  return step;
}
