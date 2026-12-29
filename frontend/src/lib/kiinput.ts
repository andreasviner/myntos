/**
 * The KI text box every page shares (components/KiInput.astro) and standalone
 * level pickers (components/KiLevelPicker.astro).
 *
 * Every box where a person writes something for Myntos's KI has the same three
 * things under its text: a button that puts a picture in it, the choice of
 * level («Lite», «Medium», «Smart», «Ultra»), and the page's own button. The rules
 * are here rather than in each page, because the same box on two pages that
 * disagreed about which levels the company has would be one of them lying.
 *
 * What a box knows about the company comes from `GET …/ki`, asked once per page
 * load (`mountKiInputs().refresh()`), and again after any paid request so the
 * remaining percentage and disabled state stay in step when the weekly quota
 * runs out.
 *
 * The chosen level is remembered in this browser (`myntos.ki-niva`). It is a
 * preference about how to ask, not a fact about any company's books, so it is
 * not cleared with the company record; when nothing was chosen (or the
 * remembered choice is unavailable for the active company), each box defaults
 * to the highest level the company's current membership supports («Ultra» on
 * KI Pro/Ekspert, «Smart» on KI Start/Pluss, or «Lite» without a plan/quota).
 */

import { safeLocalStorage as browserStorage } from './storage';
import {
  ApiError,
  getKiStatus,
  readKiFile,
  type KiChatAttachmentInput,
  type KiChatAttachmentSummary,
  type KiLevel,
  type KiStatus,
} from './api';
import { isKiAvailable } from './features';
import { t } from './i18n';
import {
  createPendingAttachmentChip,
  isDirectVisionImageFile,
  MAX_CHAT_ATTACHMENTS,
  prepareDirectImageAttachment,
  prepareReadingImageFile,
  toAttachmentInputs,
  toAttachmentSummaries,
  toVoucherAttachmentFiles,
  validateKiAttachmentFile,
  type PendingKiAttachment,
} from './kiattachments';
import {
  forwardFilesToInput,
  namePastedFile,
  pastedFiles,
  type ClipboardDataLike,
  type ClipboardItemLike,
} from './kiinput_clipboard';
import {
  formatDay,
  formatPercent,
  highestAvailableLevel,
  isAvailable,
  isKiLevel,
  KI_LEVEL_CHOICES,
  KI_LEVEL_NAMES,
  KI_LEVELS,
  levelHint,
  offersChoice,
  pickLevel,
  QUOTA_SPENT_HINT,
  rememberedLevel,
  rememberLevel,
  ULTRA_PLAN_HINT,
  withReadText,
  type KiLevelChoice,
  type LevelHint,
} from './kiinput_levels';

export {
  formatDay,
  formatPercent,
  forwardFilesToInput,
  highestAvailableLevel,
  isAvailable,
  isKiLevel,
  KI_LEVEL_CHOICES,
  KI_LEVEL_NAMES,
  KI_LEVELS,
  levelHint,
  namePastedFile,
  offersChoice,
  pastedFiles,
  pickLevel,
  rememberedLevel,
  rememberLevel,
  withReadText,
  type ClipboardDataLike,
  type ClipboardItemLike,
  type KiLevelChoice,
  type LevelHint,
};

// --- The boxes on a page ---------------------------------------------------------

/** What a page does with its KI boxes. */
export interface KiInputs {
  /** Ask the server what the company has, and draw every box from it. */
  refresh(): Promise<void>;
  /** The level chosen in the box `id` (the component's `id` prop). */
  level(id: string): KiLevel;
  /** Switch all mounted pickers in this scope to `nextLevel` if available. */
  setLevel?(nextLevel: KiLevel): boolean;
  /**
   * Call with what an answer says it was answered at. Lower than asked means
   * the weekly quota ran out in between, so the boxes are drawn again.
   */
  answered(asked: KiLevel, answeredAt: KiLevel | null | undefined): void;
  /** The last status read, or null before the first. */
  status(): KiStatus | null;
  /** Ready extracted file-context payloads attached to box `id` (`attachMode="context"`). */
  attachments(id: string): KiChatAttachmentInput[];
  /** Metadata-only summaries of ready files attached to box `id` for optimistic rendering. */
  attachmentSummaries(id: string): KiChatAttachmentSummary[];
  /** Original PDF/image files ready to be archived onto a voucher if the user confirms one. */
  attachmentFiles(id: string): File[];
  /** True while one or more files attached to box `id` are still being read or prepared. */
  isReadingFiles(id: string): boolean;
  /** Resolves once all currently in-flight file reads for box `id` have settled. */
  waitForPendingReads(id: string): Promise<void>;
  /** Remove all pending attachments from box `id` (for example right after sending). */
  clearAttachments(id: string): void;
  /** Disable or re-enable the paperclip picker for box `id` while a turn is in flight. */
  setAttachmentsDisabled(id: string, disabled: boolean): void;
}

/**
 * Wire every `[data-ki-input]` box in `scope` (the whole page by default).
 *
 * `companyId` is a function, not a number, because the company on screen can
 * move (docs/frontend-conventions.md: ask where you draw it), and a picture
 * read for the previous company would be a request `lib/api.ts` refuses anyway.
 *
 * When `scope` is `document`, boxes marked with `data-ki-scope` (such as the
 * global contextual help drawer) are skipped so page scripts do not double-bind
 * them or fetch KI status before the drawer is opened.
 */
export function mountKiInputs(companyId: () => number, scope: ParentNode = document): KiInputs {
  const found = [...scope.querySelectorAll<HTMLElement>('[data-ki-input]')];
  const roots =
    scope === document ? found.filter((node) => node.dataset.kiScope === undefined) : found;
  let status: KiStatus | null = null;
  let wanted: KiLevel | null = rememberedLevel(browserStorage());
  let refreshSeq = 0;

  const focusIfIdle = (textarea: HTMLTextAreaElement, root: HTMLElement): void => {
    const active = document.activeElement;
    if (active === null || active === document.body || root.contains(active)) {
      textarea.focus();
    }
  };

  interface ContextAttachmentBox {
    items: PendingKiAttachment[];
    pendingReads: Set<Promise<void>>;
    strip: HTMLElement | null;
    note: HTMLElement | null;
    fileInput: HTMLInputElement | null;
    attachLabel: HTMLElement | null;
    disabled: boolean;
    render(): void;
    clear(): void;
    setDisabled(disabled: boolean): void;
  }

  const contextBoxes = new Map<string, ContextAttachmentBox>();
  let attachmentSeq = 0;

  const setBoxNote = (
    note: HTMLElement | null,
    message: string,
    tone: 'ok' | 'error' = 'ok',
  ): void => {
    if (note === null) return;
    note.textContent = message;
    note.dataset.tone = tone;
    note.hidden = message === '';
  };

  const wireDragAndDrop = (
    box: HTMLElement,
    onDropFiles: (files: File[]) => void,
    isAllowed: () => boolean,
  ): void => {
    let dragDepth = 0;
    const clearDrag = (): void => {
      dragDepth = 0;
      delete box.dataset.dragover;
    };
    box.addEventListener('dragenter', (event) => {
      if (!isAllowed()) return;
      if (!event.dataTransfer?.types || !Array.from(event.dataTransfer.types).includes('Files')) {
        return;
      }
      event.preventDefault();
      dragDepth += 1;
      box.dataset.dragover = 'true';
    });
    box.addEventListener('dragover', (event) => {
      if (!isAllowed()) return;
      if (!event.dataTransfer?.types || !Array.from(event.dataTransfer.types).includes('Files')) {
        return;
      }
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
      box.dataset.dragover = 'true';
    });
    box.addEventListener('dragleave', () => {
      if (dragDepth > 0) dragDepth -= 1;
      if (dragDepth === 0) delete box.dataset.dragover;
    });
    box.addEventListener('drop', (event) => {
      clearDrag();
      if (!isAllowed()) return;
      const dropped = event.dataTransfer?.files ? Array.from(event.dataTransfer.files) : [];
      if (dropped.length === 0) return;
      event.preventDefault();
      onDropFiles(dropped);
    });
  };

  const radios = (root: HTMLElement): HTMLInputElement[] => [
    ...root.querySelectorAll<HTMLInputElement>('[data-ki-levels] input[type="radio"]'),
  ];

  function select(level: KiLevel): void {
    for (const root of roots) {
      for (const radio of radios(root)) {
        radio.checked = radio.value === level;
        // So a form's reset() puts back the person's choice, not «Lite».
        radio.defaultChecked = radio.checked;
      }
    }
  }

  function draw(): void {
    const choice = offersChoice(status);
    const hint = levelHint(status);
    const quotaSpent =
      (status?.weekly !== null && (status?.weekly.remaining_percent ?? 1) <= 0) ||
      (status?.current !== null && (status?.current.remaining_percent ?? 1) <= 0);
    for (const root of roots) {
      const group = root.querySelector<HTMLElement>('[data-ki-levels]');
      if (group !== null) group.hidden = !choice;
      for (const radio of radios(root)) {
        const disabled = !isKiLevel(radio.value) || !isAvailable(radio.value, status);
        radio.disabled = disabled;
        const label = radio.closest('label');
        const spec = KI_LEVEL_CHOICES.find((item) => item.value === radio.value);
        if (label !== null && spec !== undefined) {
          if (disabled) label.dataset.unavailable = 'true';
          else delete label.dataset.unavailable;
          if (disabled && quotaSpent && radio.value !== 'free') {
            label.title = QUOTA_SPENT_HINT;
          } else if (
            disabled &&
            radio.value === 'ultra' &&
            (status?.subscription !== null || status?.current !== null)
          ) {
            label.title = ULTRA_PLAN_HINT;
          } else {
            label.title = spec.hint;
          }
        }
      }
      // A box that reads pictures itself needs the model; one whose button is
      // the page's own file picker (the bilag) does not, and keeps it.
      const own = root.querySelector<HTMLElement>('[data-ki-attach]');
      if (own !== null) {
        own.hidden = !isKiAvailable() || (status !== null && (!status.ki_enabled || !status.model_available));
      }
      const line = root.querySelector<HTMLElement>('[data-ki-hint]');
      if (line !== null) {
        line.replaceChildren();
        if (hint !== null) {
          // Styled by the global `a` rule: a page's scoped style never reaches
          // a node built here.
          const anchor = document.createElement('a');
          anchor.href = hint.link.href;
          anchor.textContent = hint.link.label;
          line.append(hint.text, ' ', anchor);
        }
        line.hidden = hint === null;
      }
    }
    select(pickLevel(wanted, status));
  }

  for (const root of roots) {
    const group = root.querySelector<HTMLElement>('[data-ki-levels]');
    // Not a field of the page's form. Stopped here, so a form that marks a
    // field as the person's own on any input inside it (/kontantstrom/'s
    // description) does not take a change of level for an edit of the text.
    for (const event of ['input', 'change']) {
      group?.addEventListener(event, (changed) => {
        changed.stopPropagation();
        const target = changed.target;
        if (event !== 'change' || !(target instanceof HTMLInputElement)) return;
        if (!isKiLevel(target.value)) return;
        wanted = target.value;
        rememberLevel(browserStorage(), target.value);
        select(target.value);
      });
    }

    const file = root.querySelector<HTMLInputElement>('[data-ki-file]');
    const textarea = root.querySelector<HTMLTextAreaElement>('textarea');
    const note = root.querySelector<HTMLElement>('[data-ki-status]');
    const attach = root.querySelector<HTMLElement>('[data-ki-attach]');
    const attachFor = root.querySelector<HTMLElement>('[data-ki-attach-for]')?.dataset.kiAttachFor;
    const attachMode = root.dataset.kiAttachMode ?? 'inline';
    const boxId = root.dataset.kiInput ?? '';
    if (textarea === null) continue;
    const box = root.querySelector<HTMLElement>('.ki-input-box') ?? textarea;

    if (file !== null && attachMode === 'context') {
      const strip = root.querySelector<HTMLElement>('[data-ki-attachments]');
      const ctxBox: ContextAttachmentBox = {
        items: [],
        pendingReads: new Set<Promise<void>>(),
        strip,
        note,
        fileInput: file,
        attachLabel: attach,
        disabled: false,
        render(): void {
          if (strip === null) return;
          strip.replaceChildren();
          for (const item of ctxBox.items) {
            strip.append(
              createPendingAttachmentChip(item, (removeId) => {
                ctxBox.items = ctxBox.items.filter((entry) => entry.id !== removeId);
                ctxBox.render();
                if (ctxBox.items.every((entry) => entry.status !== 'error')) {
                  setBoxNote(note, '');
                }
              }),
            );
          }
          strip.hidden = ctxBox.items.length === 0;
        },
        clear(): void {
          ctxBox.items = [];
          ctxBox.render();
          setBoxNote(note, '');
        },
        setDisabled(disabled: boolean): void {
          ctxBox.disabled = disabled;
          file.disabled = disabled;
          if (disabled) {
            attach?.setAttribute('aria-disabled', 'true');
          } else {
            attach?.removeAttribute('aria-disabled');
          }
        },
      };
      if (boxId !== '') contextBoxes.set(boxId, ctxBox);

      const addContextFiles = async (incoming: readonly File[]): Promise<void> => {
        if (incoming.length === 0 || ctxBox.disabled) return;
        setBoxNote(note, '');
        const accepted: File[] = [];
        for (const candidate of incoming) {
          const validationError = validateKiAttachmentFile(candidate);
          if (validationError !== null) {
            setBoxNote(note, validationError, 'error');
            continue;
          }
          if (ctxBox.items.length + accepted.length >= MAX_CHAT_ATTACHMENTS) {
            setBoxNote(
              note,
              t(
                `Du kan legge ved inntil ${MAX_CHAT_ATTACHMENTS} filer per melding.`,
                `You can attach up to ${MAX_CHAT_ATTACHMENTS} files per message.`,
              ),
              'error',
            );
            break;
          }
          accepted.push(candidate);
        }
        if (accepted.length === 0) return;

        const queued: Array<{ entry: PendingKiAttachment; file: File }> = [];
        for (const picked of accepted) {
          attachmentSeq += 1;
          const entry: PendingKiAttachment = {
            id: `att-${attachmentSeq}`,
            filename: picked.name || t('vedlegg', 'attachment'),
            contentType: picked.type || null,
            pageCount: null,
            text: '',
            charCount: 0,
            truncated: false,
            status: 'reading',
            file: picked,
          };
          ctxBox.items.push(entry);
          queued.push({ entry, file: picked });
        }
        ctxBox.render();

        const processOne = async (entry: PendingKiAttachment, picked: File): Promise<void> => {
          try {
            if (isDirectVisionImageFile(picked)) {
              const prepared = await prepareDirectImageAttachment(picked);
              if (!ctxBox.items.some((item) => item.id === entry.id)) return;
              if (prepared !== null) {
                entry.contentType = prepared.contentType;
                entry.imageDataUri = prepared.dataUri;
                entry.previewUrl = prepared.dataUri;
                entry.text = '';
                entry.charCount = 0;
                entry.truncated = false;
                entry.status = 'ready';
                ctxBox.render();
                return;
              }
            }

            const read = await readKiFile(companyId(), picked, pickLevel(wanted, status));
            if (!ctxBox.items.some((item) => item.id === entry.id)) return;
            const cleanedText = read.text.trim();
            if (read.empty || cleanedText === '') {
              ctxBox.items = ctxBox.items.filter((item) => item.id !== entry.id);
              ctxBox.render();
              setBoxNote(
                note,
                t(
                  `Vi fant ingen lesbar tekst i ${picked.name}.`,
                  `No readable text was found in ${picked.name}.`,
                ),
                'error',
              );
              return;
            }
            entry.filename = read.filename?.trim() || entry.filename;
            entry.contentType = read.content_type?.trim() || entry.contentType;
            entry.pageCount = read.page_count ?? null;
            entry.text = cleanedText;
            entry.charCount = cleanedText.length;
            entry.truncated = Boolean(read.truncated);
            entry.workingAttachmentId = read.working_attachment_id ?? null;
            entry.status = 'ready';
            ctxBox.render();
            if (entry.truncated) {
              setBoxNote(
                note,
                t(
                  `${entry.filename} er lagt ved (avkortet til første del av teksten).`,
                  `${entry.filename} attached (trimmed to the first part of the text).`,
                ),
                'ok',
              );
            }
          } catch (error: unknown) {
            if (!ctxBox.items.some((item) => item.id === entry.id)) return;
            entry.status = 'error';
            entry.error =
              error instanceof ApiError
                ? error.message
                : t('Vi fikk ikke lest filen.', 'Could not read the file.');
            ctxBox.render();
            setBoxNote(note, entry.error, 'error');
          }
        };

        const batch = Promise.all(queued.map(({ entry, file: picked }) => processOne(entry, picked)))
          .then(() => undefined);
        ctxBox.pendingReads.add(batch);
        try {
          await batch;
        } finally {
          ctxBox.pendingReads.delete(batch);
        }
        focusIfIdle(textarea, root);
      };

      for (const event of ['input', 'change']) {
        file.addEventListener(event, (changed) => changed.stopPropagation());
      }
      file.addEventListener('change', () => {
        const picked = file.files ? Array.from(file.files) : [];
        file.value = '';
        if (picked.length === 0) return;
        void addContextFiles(picked);
      });
      box.addEventListener('paste', (event) => {
        if (attach?.hidden === true || ctxBox.disabled) return;
        const pasted = pastedFiles(event.clipboardData);
        if (pasted.length === 0) return;
        event.preventDefault();
        void addContextFiles(pasted);
      });
      wireDragAndDrop(
        box,
        (dropped) => {
          void addContextFiles(dropped);
        },
        () => attach?.hidden !== true && !ctxBox.disabled,
      );
    } else if (file !== null) {
      for (const event of ['input', 'change']) {
        file.addEventListener(event, (changed) => changed.stopPropagation());
      }
      file.addEventListener('change', () => {
        const picked = file.files?.[0];
        // Emptied at once, so the same file can be picked again after an edit.
        file.value = '';
        if (picked === undefined || file.disabled || textarea.disabled) return;
        void readFilesInto([picked], textarea, note, attach, file, root);
      });
      box.addEventListener('paste', (event) => {
        if (attach?.hidden === true) return;
        const images = pastedFiles(event.clipboardData);
        if (images.length === 0) return;
        event.preventDefault();
        if (textarea.disabled || file.disabled) return;
        void readFilesInto(images, textarea, note, attach, file, root);
      });
      wireDragAndDrop(
        box,
        (dropped) => {
          if (textarea.disabled || file.disabled) return;
          void readFilesInto(dropped.slice(0, 1), textarea, note, attach, file, root);
        },
        () => attach?.hidden !== true && !textarea.disabled && !file.disabled,
      );
    } else if (attachFor !== undefined) {
      box.addEventListener('paste', (event) => {
        const target = document.getElementById(attachFor);
        if (!(target instanceof HTMLInputElement) || target.type !== 'file' || target.disabled) {
          return;
        }
        const images = pastedFiles(event.clipboardData);
        if (images.length === 0) return;
        event.preventDefault();
        forwardFilesToInput(target, images);
      });
    }
  }

  async function readFilesInto(
    files: readonly File[],
    textarea: HTMLTextAreaElement,
    note: HTMLElement | null,
    attach: HTMLElement | null,
    fileInput: HTMLInputElement,
    root: HTMLElement,
  ): Promise<void> {
    if (files.length === 0 || !isKiAvailable() || fileInput.disabled) return;
    const say = (message: string, tone: 'ok' | 'error' = 'ok'): void => {
      if (note === null) return;
      note.textContent = message;
      note.dataset.tone = tone;
      note.hidden = message === '';
    };
    const validFiles: File[] = [];
    for (const candidate of files) {
      const validationError = validateKiAttachmentFile(candidate);
      if (validationError !== null) {
        say(validationError, 'error');
        continue;
      }
      validFiles.push(candidate);
    }
    if (validFiles.length === 0) return;
    const many = validFiles.length > 1;
    fileInput.disabled = true;
    attach?.setAttribute('aria-disabled', 'true');
    textarea.disabled = true;
    let added = 0;
    let emptyCount = 0;
    let cut = false;
    try {
      for (const [index, picked] of validFiles.entries()) {
        say(
          many
            ? `Leser bilde ${index + 1} av ${validFiles.length} (${picked.name}) …`
            : `Leser ${picked.name} …`,
        );
        const readingCopy = isDirectVisionImageFile(picked)
          ? await prepareReadingImageFile(picked)
          : picked;
        const read = await readKiFile(companyId(), readingCopy, pickLevel(wanted, status));
        if (read.empty || read.text === '') {
          emptyCount += 1;
          continue;
        }
        const limit = textarea.maxLength > 0 ? textarea.maxLength : null;
        const joined = withReadText(textarea.value, read.text, limit);
        textarea.value = joined.text;
        added += 1;
        if (joined.cut) cut = true;
        // As if typed, so whatever the page does on input (a counter, a mark)
        // happens for read text too.
        textarea.dispatchEvent(new Event('input', { bubbles: true }));
      }
      if (added === 0) {
        say(
          many
            ? 'Vi fant ingen tekst i bildene. Skriv det inn selv.'
            : 'Vi fant ingen tekst i bildet. Skriv det inn selv.',
          'error',
        );
        return;
      }
      if (cut) {
        say(
          many
            ? 'Teksten fra bildene er lagt inn, men ble for lang og er kuttet. Se over den før du sender.'
            : 'Teksten fra bildet er lagt inn, men ble for lang og er kuttet. Se over den før du sender.',
        );
        return;
      }
      if (emptyCount > 0) {
        const missed =
          emptyCount === 1
            ? 'ett bilde hadde ingen lesbar tekst'
            : `${emptyCount} bilder hadde ingen lesbar tekst`;
        say(`Teksten fra bildene er lagt inn, men ${missed}. Se over før du sender.`);
        return;
      }
      say(
        many
          ? 'Teksten fra bildene er lagt inn. Se over den før du sender.'
          : 'Teksten fra bildet er lagt inn. Se over den før du sender.',
      );
    } catch (error: unknown) {
      say(error instanceof ApiError ? error.message : 'Vi fikk ikke lest bildet.', 'error');
    } finally {
      fileInput.disabled = false;
      textarea.disabled = false;
      attach?.removeAttribute('aria-disabled');
      focusIfIdle(textarea, root);
    }
  }

  async function refresh(): Promise<void> {
    const seq = ++refreshSeq;
    if (!isKiAvailable()) {
      status = null;
      draw();
      return;
    }
    // Re-read the browser preference so a choice made in another KI box on the
    // same page (for example the page body vs. the help drawer) stays in step.
    const stored = rememberedLevel(browserStorage());
    if (stored !== null) wanted = stored;
    let nextStatus: KiStatus | null;
    try {
      nextStatus = await getKiStatus(companyId());
    } catch {
      // Nothing worse than before: every level stays offered, and the server
      // answers a paid one the company cannot use at «Lite», with a warning.
      nextStatus = null;
    }
    if (seq !== refreshSeq) return;
    status = nextStatus;
    draw();
  }

  return {
    refresh,
    level(id: string): KiLevel {
      const root = roots.find((candidate) => candidate.dataset.kiInput === id);
      const checked = root?.querySelector<HTMLInputElement>('[data-ki-levels] input:checked');
      const group = root?.querySelector<HTMLElement>('[data-ki-levels]');
      // A hidden choice is no choice: «Lite», whatever was remembered.
      if (group?.hidden === true) return 'free';
      return isKiLevel(checked?.value) ? checked.value : highestAvailableLevel(status);
    },
    setLevel(nextLevel: KiLevel): boolean {
      if (!isAvailable(nextLevel, status)) return false;
      wanted = nextLevel;
      rememberLevel(browserStorage(), nextLevel);
      select(nextLevel);
      return true;
    },
    answered(asked: KiLevel, answeredAt: KiLevel | null | undefined): void {
      if (asked !== 'free') {
        void refresh();
        return;
      }
      if (answeredAt === null || answeredAt === undefined || answeredAt === asked) return;
      void refresh();
    },
    status: () => status,
    attachments(id: string): KiChatAttachmentInput[] {
      const box = contextBoxes.get(id);
      return box === undefined ? [] : toAttachmentInputs(box.items);
    },
    attachmentSummaries(id: string): KiChatAttachmentSummary[] {
      const box = contextBoxes.get(id);
      return box === undefined ? [] : toAttachmentSummaries(box.items);
    },
    attachmentFiles(id: string): File[] {
      const box = contextBoxes.get(id);
      return box === undefined ? [] : toVoucherAttachmentFiles(box.items);
    },
    isReadingFiles(id: string): boolean {
      const box = contextBoxes.get(id);
      return box !== undefined && box.items.some((item) => item.status === 'reading');
    },
    async waitForPendingReads(id: string): Promise<void> {
      const box = contextBoxes.get(id);
      if (box === undefined) return;
      while (box.pendingReads.size > 0) {
        await Promise.allSettled([...box.pendingReads]);
      }
    },
    clearAttachments(id: string): void {
      contextBoxes.get(id)?.clear();
    },
    setAttachmentsDisabled(id: string, disabled: boolean): void {
      contextBoxes.get(id)?.setDisabled(disabled);
    },
  };
}
