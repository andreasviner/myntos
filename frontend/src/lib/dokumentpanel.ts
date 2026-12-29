/**
 * The «Dokumenter» section under one loan, contract or customer.
 *
 * Shows what is filed under that one thing, takes new files for it, and
 * deletes. It keeps its own list after the page hands it the first one, so an
 * upload or a deletion repaints the section and nothing else, and reports the
 * new list back for the page's count.
 *
 * Built in script, so its styles live in BaseLayout (`.doc-panel`), not in any
 * page's scoped `<style>` (docs/frontend-conventions.md).
 */

import {
  ApiError,
  archiveDocumentUrl,
  deleteArchiveDocument,
  uploadArchiveDocument,
  type ArchiveDocument,
  type ArchiveFiling,
} from './api';
import { clearStatus, setStatus } from './dom';
import {
  ARCHIVE_ACCEPT,
  documentKind,
  filterKey,
  newestFirst,
  uploadedOn,
} from './dokumentarkiv';
import { fileSize } from './format';
import { t } from './i18n';

export interface DocumentPanelOptions {
  companyId: number;
  /** What a new upload is filed under: the loan, contract or customer this section belongs to. */
  filing: ArchiveFiling;
  /** The documents already filed under it. */
  documents: readonly ArchiveDocument[];
  writable: boolean;
  /** Called with this item's documents after every upload or deletion. */
  onChange?: (documents: ArchiveDocument[]) => void;
}

function errorText(err: unknown, fallback: string): string {
  return err instanceof ApiError ? err.message : fallback;
}

export function buildDocumentPanel(options: DocumentPanelOptions): HTMLElement {
  let documents = [...options.documents].sort(newestFirst);
  const deletingIds = new Set<number>();
  let uploading = false;

  const panel = document.createElement('section');
  panel.className = 'doc-panel';

  const head = document.createElement('div');
  head.className = 'doc-panel-head';
  const heading = document.createElement('h4');
  heading.className = 'doc-panel-title';
  heading.textContent = t('Dokumenter', 'Documents');
  const archiveLink = document.createElement('a');
  archiveLink.className = 'doc-panel-link';
  archiveLink.href = `/dokumentarkiv/?under=${encodeURIComponent(filterKey(options.filing))}`;
  archiveLink.textContent = t('Hele dokumentarkivet', 'Whole document archive');
  head.append(heading, archiveLink);

  const list = document.createElement('ul');
  list.className = 'doc-list';

  const empty = document.createElement('p');
  empty.className = 'doc-empty';
  empty.textContent = options.writable
    ? t(
        'Ingen dokumenter her ennå. Legg ved avtalen eller andre papirer som hører til.',
        'No documents here yet. Attach the agreement or other papers that belong here.',
      )
    : t('Ingen dokumenter her ennå.', 'No documents here yet.');

  const status = document.createElement('p');
  status.className = 'status';
  status.setAttribute('role', 'status');
  status.hidden = true;

  panel.append(head, list, empty);

  function report(): void {
    options.onChange?.([...documents]);
  }

  function renderList(): void {
    list.replaceChildren(...documents.map(buildRow));
    list.hidden = documents.length === 0;
    empty.hidden = documents.length > 0;
  }

  function buildRow(doc: ArchiveDocument): HTMLLIElement {
    const row = document.createElement('li');
    row.className = 'doc-row';

    const main = document.createElement('div');
    main.className = 'doc-main';
    const link = document.createElement('a');
    link.className = 'doc-title';
    link.href = archiveDocumentUrl(options.companyId, doc.id);
    link.textContent = doc.title;
    link.title = t(`Last ned ${doc.filename}`, `Download ${doc.filename}`);
    link.dataset.noTranslate = '';
    const meta = document.createElement('span');
    meta.className = 'doc-meta';
    meta.textContent = [
      documentKind(doc.content_type),
      fileSize(doc.byte_size),
      uploadedOn(doc.uploaded_at),
    ].join(' · ');
    main.append(link, meta);
    row.append(main);

    if (!options.writable) return row;

    const actions = document.createElement('div');
    actions.className = 'doc-actions';
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'btn-danger-link';
    remove.textContent = t('Slett', 'Delete');
    remove.disabled = deletingIds.has(doc.id);
    remove.setAttribute('aria-label', t(`Slett «${doc.title}»`, `Delete "${doc.title}"`));
    actions.append(remove);
    row.append(actions);

    // Deleting cannot be undone, so it is a step on the row rather than a
    // browser dialog (docs/frontend-conventions.md, irreversible actions).
    const confirm = document.createElement('div');
    confirm.className = 'doc-confirm';
    confirm.hidden = true;
    const question = document.createElement('p');
    question.textContent = t(
      `Slette «${doc.title}» for godt? Filen kan ikke hentes tilbake.`,
      `Delete "${doc.title}" for good? The file cannot be recovered.`,
    );
    const yes = document.createElement('button');
    yes.type = 'button';
    yes.className = 'btn btn-fare btn-small';
    yes.textContent = t('Slett for godt', 'Delete for good');
    const no = document.createElement('button');
    no.type = 'button';
    no.className = 'btn btn-ghost btn-small';
    no.textContent = t('Avbryt', 'Cancel');
    const buttons = document.createElement('div');
    buttons.className = 'doc-confirm-actions';
    buttons.append(yes, no);
    confirm.append(question, buttons);
    row.append(confirm);

    remove.addEventListener('click', () => {
      confirm.hidden = false;
      remove.hidden = true;
      no.focus();
    });
    no.addEventListener('click', () => {
      confirm.hidden = true;
      remove.hidden = false;
      remove.focus();
    });
    yes.addEventListener('click', () => {
      if (deletingIds.has(doc.id)) return;
      deletingIds.add(doc.id);
      yes.disabled = true;
      no.disabled = true;
      yes.textContent = t('Sletter …', 'Deleting …');
      clearStatus(status);
      deleteArchiveDocument(options.companyId, doc.id)
        .then(() => {
          deletingIds.delete(doc.id);
          documents = documents.filter((other) => other.id !== doc.id);
          renderList();
          setStatus(status, t(`«${doc.title}» er slettet.`, `"${doc.title}" was deleted.`), 'ok');
          report();
        })
        .catch((err: unknown) => {
          deletingIds.delete(doc.id);
          setStatus(status, errorText(err, t('Vi fikk ikke slettet dokumentet.', 'We could not delete the document.')));
          yes.disabled = false;
          no.disabled = false;
          yes.textContent = t('Slett for godt', 'Delete for good');
        });
    });
    return row;
  }

  if (options.writable) {
    const upload = document.createElement('label');
    upload.className = 'btn btn-soft btn-small doc-upload';
    const uploadText = document.createElement('span');
    uploadText.textContent = t('Legg ved dokument', 'Attach document');
    const input = document.createElement('input');
    input.type = 'file';
    input.multiple = true;
    input.accept = ARCHIVE_ACCEPT;
    input.className = 'visually-hidden';
    upload.append(uploadText, input);

    const hint = document.createElement('p');
    hint.className = 'doc-hint';
    hint.textContent = t(
      'PDF, bilde, Word, Excel eller OpenDocument, inntil 25 MB per fil.',
      'PDF, image, Word, Excel or OpenDocument, up to 25 MB per file.',
    );

    const uploadAll = async (files: File[]): Promise<void> => {
      if (uploading) return;
      uploading = true;
      upload.setAttribute('aria-disabled', 'true');
      input.disabled = true;
      clearStatus(status);
      const rejected: string[] = [];
      let lastError = '';
      // One at a time, so a refusal is reported with the file's name rather
      // than as one of several failures at once.
      for (const [index, file] of files.entries()) {
        uploadText.textContent =
          files.length === 1
            ? t('Laster opp …', 'Uploading …')
            : t(`Laster opp … ${index + 1} av ${files.length}`, `Uploading … ${index + 1} of ${files.length}`);
        try {
          const made = await uploadArchiveDocument(options.companyId, file, options.filing);
          documents = [made, ...documents.filter((d) => d.id !== made.id)].sort(newestFirst);
          renderList();
        } catch (err: unknown) {
          rejected.push(file.name);
          lastError = errorText(err, t('Vi fikk ikke lagret dokumentet.', 'We could not save the document.'));
        }
      }
      uploading = false;
      uploadText.textContent = t('Legg ved dokument', 'Attach document');
      upload.removeAttribute('aria-disabled');
      input.disabled = false;
      if (rejected.length > 0) {
        setStatus(
          status,
          t(
            `Ikke lastet opp: ${rejected.join(', ')}. ${lastError}`,
            `Not uploaded: ${rejected.join(', ')}. ${lastError}`,
          ),
        );
      }
      if (rejected.length < files.length) report();
    };

    input.addEventListener('change', () => {
      const files = [...(input.files ?? [])];
      input.value = '';
      if (files.length === 0) return;
      void uploadAll(files);
    });

    const foot = document.createElement('div');
    foot.className = 'doc-panel-foot';
    foot.append(upload, hint);
    panel.append(foot);
  }

  panel.append(status);
  renderList();
  return panel;
}
