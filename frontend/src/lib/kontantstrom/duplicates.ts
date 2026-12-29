import { checkDuplicateDocuments, type DuplicateDocumentMatch } from '../api';
import {
  duplicateWarningHeading,
  groupDuplicateFiles,
  sha256Hex,
} from '../bilag-duplicates';
import {
  formatVoucherRef,
  voucherDuplicateHref,
  voucherDuplicateSummary,
} from '../voucher-ref';
import { el, show } from '../dom';
import { isKiAvailable } from '../features';
import { fileSize } from '../format';
import { t } from '../i18n';
import { currentDirection, kindOf, type KontantstromContext } from './state';

export interface FileDuplicatesController {
  mergeDuplicateMatches(incoming: readonly DuplicateDocumentMatch[]): void;
  refreshDuplicateWarning(): void;
  showFiles(): void;
  clearFile(): void;
}

/**
 * Whether a 1-tap `add_pages` question is currently visible on screen.
 *
 * Lets picking, dragging, pasting, or photographing missing page(s) trigger an
 * immediate combined KI reading while keeping ordinary initial uploads manual
 * so users can still attach multiple files, write a note, or switch KI level.
 */
export function hasActiveAddPagesPrompt(
  ctx: Pick<KontantstromContext, 'askBox' | 'askTurn' | 'shown'>,
): boolean {
  if (ctx.askBox.hidden || ctx.askTurn.hidden || ctx.shown === null) return false;
  return ctx.shown.options.some((opt) => opt.action === 'add_pages');
}

export function createFileDuplicates(ctx: KontantstromContext): FileDuplicatesController {
  async function digestOf(file: File): Promise<string | null> {
    if (ctx.fileDigests.has(file)) return ctx.fileDigests.get(file) ?? null;
    const hex = await sha256Hex(file);
    ctx.fileDigests.set(file, hex);
    return hex;
  }

  function currentDigestMap(files: readonly File[]): Map<File, string | null> {
    const map = new Map<File, string | null>();
    for (const file of files) {
      map.set(file, ctx.fileDigests.get(file) ?? null);
    }
    return map;
  }

  function mergeDuplicateMatches(incoming: readonly DuplicateDocumentMatch[]): void {
    const seen = new Set(
      ctx.duplicateMatches.map((m) => `${m.sha256.toLowerCase()}:${m.voucher_id}`),
    );
    let added = false;
    for (const match of incoming) {
      const key = `${match.sha256.toLowerCase()}:${match.voucher_id}`;
      if (seen.has(key)) continue;
      seen.add(key);
      ctx.duplicateMatches = [...ctx.duplicateMatches, match];
      added = true;
    }
    if (added) refreshDuplicateWarning();
  }

  function cancelInFlightRead(): void {
    if (!ctx.aiFillBusy && ctx.reading.hidden) return;
    if (typeof ctx.actions.cancelReading === 'function') {
      ctx.actions.cancelReading();
      return;
    }
    ctx.reads += 1;
    ctx.reading.hidden = true;
    ctx.submit.disabled = false;
    ctx.actions.syncAiFillButton(false);
    ctx.actions.describing(false);
  }

  function removeChosenFile(file: File): void {
    ctx.chosen = ctx.chosen.filter((candidate) => candidate !== file);
    ctx.readingId = null;
    ctx.directionConfirmed = false;
    ctx.pendingAddPagesReread = false;
    ctx.actions.hideDirectionConfirm();
    if (ctx.chosen.length === 0) {
      ctx.duplicateCheckSeq += 1;
      ctx.duplicateMatches = [];
      // If the user removed the only file right after seeing the duplicate
      // warning while reading was still in flight, cancel the read (even when
      // the inline thinking block hid `ctx.reading`) so stale fields never land.
      cancelInFlightRead();
    }
    showFiles();
    refreshDuplicateWarning();
  }

  function syncFileDuplicateBadges(): void {
    const dupSet = new Set(
      ctx.duplicateGroups.map((group) => group.file).filter((f): f is File => f !== null),
    );
    const rows = [...ctx.dropFiles.children];
    for (const [index, file] of ctx.chosen.entries()) {
      const row = rows[index];
      if (!(row instanceof HTMLElement)) continue;
      const isDup = dupSet.has(file);
      const existing = row.querySelector<HTMLSpanElement>('.file-dup-badge');
      if (isDup) {
        row.dataset.duplicate = 'true';
        if (existing === null) {
          const badge = document.createElement('span');
          badge.className = 'file-dup-badge';
          badge.textContent = t('Allerede lastet opp', 'Already uploaded');
          const dropBtn = row.querySelector<HTMLButtonElement>('button');
          if (dropBtn !== null) row.insertBefore(badge, dropBtn);
          else row.append(badge);
        }
      } else {
        delete row.dataset.duplicate;
        existing?.remove();
      }
    }
  }

  function refreshDuplicateWarning(): void {
    ctx.duplicateGroups = groupDuplicateFiles(
      ctx.chosen,
      currentDigestMap(ctx.chosen),
      ctx.duplicateMatches,
    );
    syncFileDuplicateBadges();
    if (ctx.duplicateGroups.length === 0) {
      ctx.dupWarningList.replaceChildren();
      show(ctx.dupWarning, false);
      return;
    }
    ctx.dupWarningTitle.textContent = duplicateWarningHeading(ctx.duplicateGroups.length);
    const items: HTMLLIElement[] = [];
    for (const group of ctx.duplicateGroups) {
      const li = document.createElement('li');
      li.className = 'dup-item';
      const first = group.matches[0]!;
      const extra = group.matches.length - 1;

      const line = document.createElement('p');
      line.className = 'dup-item-line';
      const fileSpan = document.createElement('span');
      fileSpan.className = 'dup-item-file';
      fileSpan.textContent = group.filename;
      const extraText = extra > 0 ? t(` (+ ${extra} til)`, ` (+ ${extra} more)`) : '';
      line.append(fileSpan, ` · ${voucherDuplicateSummary(first)}${extraText}`);

      const actions = document.createElement('p');
      actions.className = 'dup-item-actions';

      if (ctx.entryFocusers.has(first.voucher_id)) {
        const showBtn = document.createElement('button');
        showBtn.type = 'button';
        showBtn.className = 'btn-link';
        showBtn.textContent = t('Vis i registeret', 'View in register');
        showBtn.addEventListener('click', () => {
          ctx.actions.focusRegisterEntry(first.voucher_id);
        });
        actions.append(showBtn);
      } else {
        const link = document.createElement('a');
        link.href = voucherDuplicateHref(first);
        const ref = formatVoucherRef(first);
        link.textContent = t(`Åpne bilag ${ref}`, `Open voucher ${ref}`);
        actions.append(link);
      }

      if (group.file !== null) {
        const targetFile = group.file;
        const removeBtn = document.createElement('button');
        removeBtn.type = 'button';
        removeBtn.className = 'btn-link';
        removeBtn.textContent = t('Fjern filen', 'Remove file');
        removeBtn.addEventListener('click', () => {
          removeChosenFile(targetFile);
        });
        actions.append(removeBtn);
      }

      li.append(line, actions);
      items.push(li);
    }
    ctx.dupWarningList.replaceChildren(...items);
    show(ctx.dupWarning, true);
  }

  /**
   * Hash every chosen file locally and check the company's archive immediately,
   * without waiting for AI reading (and even when KI is disabled or unavailable).
   */
  async function checkChosenDuplicates(): Promise<void> {
    const seq = ++ctx.duplicateCheckSeq;
    const files = [...ctx.chosen];
    if (files.length === 0) {
      ctx.duplicateMatches = [];
      refreshDuplicateWarning();
      return;
    }
    const hashes = await Promise.all(files.map((file) => digestOf(file)));
    if (seq !== ctx.duplicateCheckSeq) return;
    const uniqueDigests = [...new Set(hashes.filter((hex): hex is string => hex !== null))];
    if (uniqueDigests.length === 0) {
      refreshDuplicateWarning();
      return;
    }
    try {
      const result = await checkDuplicateDocuments(ctx.company.id, uniqueDigests.slice(0, 50));
      if (seq !== ctx.duplicateCheckSeq) return;
      ctx.duplicateMatches = result.matches;
      refreshDuplicateWarning();
    } catch {
      // Advisory check only: a transient hiccup must never block registering a payment.
    }
  }

  function showFiles(): void {
    // Avgrenset til `#dropzone`, så den ikke treffer masseimportens egen `.dropzone-cta` lenger oppe.
    el<HTMLLabelElement>('#dropzone .dropzone-cta').hidden = ctx.chosen.length > 0;
    ctx.dropFiles.hidden = ctx.chosen.length === 0;
    ctx.dropMore.hidden = ctx.chosen.length === 0;
    ctx.actions.syncAiFillButton();
    ctx.dropFiles.replaceChildren(
      ...ctx.chosen.map((file) => {
        const row = document.createElement('li');
        const badge = document.createElement('span');
        badge.className = 'badge';
        badge.textContent = kindOf(file.type);
        const name = document.createElement('span');
        name.className = 'file-name';
        name.textContent = `${file.name} (${fileSize(file.size)})`;
        name.dataset.noTranslate = '';
        const drop = document.createElement('button');
        drop.type = 'button';
        drop.className = 'btn-link';
        drop.textContent = 'Fjern';
        drop.addEventListener('click', () => {
          removeChosenFile(file);
          // Ikke lest på nytt automatisk. Å fjerne én av seks filer skal ikke
          // koste et halvt minutts venting og skrive over det brukeren har
          // rettet i skjemaet i mellomtiden.
        });
        row.append(badge, name, drop);
        return row;
      }),
    );
    syncFileDuplicateBadges();
    ctx.actions.refreshCompactCard();
  }

  function clearFile(): void {
    ctx.fileInput.value = '';
    ctx.chosen = [];
    ctx.duplicateCheckSeq += 1;
    ctx.duplicateMatches = [];
    ctx.duplicateGroups = [];
    ctx.dupWarningList.replaceChildren();
    show(ctx.dupWarning, false);
    ctx.lastSuggestion = null;
    ctx.lastWarnedReadingKey = null;
    cancelInFlightRead();
    showFiles();
    ctx.actions.clearMarks();
    // No bilag, no name off one, so nothing lingers as something the form would
    // go and register. Keep `direction` touched whenever a radio is still
    // checked so the next read never silently flips the active page's side.
    const keptDirection = currentDirection(ctx);
    ctx.touched.clear();
    if (keptDirection !== null) ctx.touched.add('direction');
    ctx.byAnswer.clear();
    ctx.splitByAnswer = false;
    ctx.actions.setPartyText('', null);
    // Svarene gjaldt dette bilaget, og lesingen de ble sendt til, likeså.
    ctx.answers = [];
    ctx.readingId = null;
    ctx.directionConfirmed = false;
    ctx.pendingAddPagesReread = false;
    ctx.actions.hideDirectionConfirm();
    ctx.skipped.clear();
    ctx.actions.dropQuestions();
    ctx.written = '';
    ctx.readWith = '';
    ctx.userPromptText = '';
    ctx.ownDescription = false;
  }

  /** Add files to the bilag, skipping any already on it. */
  function addFiles(files: FileList | null | undefined): void {
    const shouldAutoRead = ctx.pendingAddPagesReread || hasActiveAddPagesPrompt(ctx);
    ctx.pendingAddPagesReread = false;
    if (!files || files.length === 0) return;
    ctx.actions.hidePostedReceipt();
    let added = false;
    for (const file of files) {
      // Same name and same size is the same file picked twice, which is what
      // happens when somebody re-opens the dialog rather than adding to it.
      const already = ctx.chosen.some(
        (candidate) => candidate.name === file.name && candidate.size === file.size,
      );
      if (!already) {
        ctx.chosen.push(file);
        added = true;
      }
    }
    // Emptied so that picking the same file again after removing it still fires
    // a change event; the array above is what we actually keep.
    ctx.fileInput.value = '';
    if (added) {
      ctx.readingId = null;
      ctx.directionConfirmed = false;
      ctx.actions.hideDirectionConfirm();
    }
    if (ctx.chosen.length > 0) delete ctx.warningList.dataset.severity;
    // Starter ikke KI automatisk ved vanlig opplasting: brukeren kan først
    // legge til flere filer, skrive en beskrivelse eller bytte KI-nivå, og så
    // trykke «Fyll ut med KI» (eller «Oppdater»). Når KI derimot ba om flere
    // sider (`add_pages`), leses det samlede bilaget automatisk med en gang.
    showFiles();
    if (!isKiAvailable()) ctx.actions.revealFields();
    void checkChosenDuplicates();
    if (added && shouldAutoRead && isKiAvailable()) {
      void ctx.actions.readDocuments();
    }
  }

  ctx.fileInput.addEventListener('change', () => {
    addFiles(ctx.fileInput.files);
  });
  ctx.fileInput.addEventListener('cancel', () => {
    ctx.pendingAddPagesReread = false;
  });
  ctx.cameraInput.addEventListener('change', () => {
    addFiles(ctx.cameraInput.files);
    // Tømt av samme grunn som filfeltet: neste bilde skal også gi en hendelse.
    ctx.cameraInput.value = '';
  });

  el<HTMLButtonElement>('#file-clear').addEventListener('click', clearFile);

  for (const event of ['dragenter', 'dragover'] as const) {
    ctx.dropzone.addEventListener(event, (dragEvent) => {
      dragEvent.preventDefault();
      ctx.dropzone.dataset.drag = 'true';
    });
  }
  for (const event of ['dragleave', 'drop'] as const) {
    ctx.dropzone.addEventListener(event, () => {
      delete ctx.dropzone.dataset.drag;
    });
  }
  ctx.dropzone.addEventListener('drop', (dropEvent) => {
    dropEvent.preventDefault();
    // Every dropped file, not just the first. Dragging a folder of screenshots
    // onto the zone is the natural way to assemble a multi-document bilag.
    addFiles(dropEvent.dataTransfer?.files);
  });

  return {
    mergeDuplicateMatches,
    refreshDuplicateWarning,
    showFiles,
    clearFile,
  };
}
