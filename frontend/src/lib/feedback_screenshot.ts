/**
 * Optional screenshot attachment, Ctrl+V/Cmd+V paste, and client-side redaction
 * canvas for the Myntos feedback dialog and `/tilbakemelding/` page.
 *
 * Stays collapsed by default so the 90 % text-only flow remains completely calm.
 * Pasting an image anywhere inside the feedback form opens the disclosure
 * automatically and lets the sender drag redaction boxes over sensitive names,
 * account numbers, or amounts before uploading.
 */

import { show } from './dom';
import { t } from './i18n';

export const MAX_FEEDBACK_SCREENSHOT_BYTES = 5 * 1024 * 1024;
const MAX_EXPORT_DIMENSION = 1920;
const MAX_PNG_EXPORT_BYTES = 1_500_000;
const MIN_REDACT_SIZE = 4;

export const ALLOWED_FEEDBACK_IMAGE_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/webp',
]);

/** User-facing screenshot processing or export failure (fail-closed, safe to show in status). */
export class FeedbackScreenshotError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'FeedbackScreenshotError';
  }
}

export interface RedactionBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface FeedbackScreenshotController {
  hasFile: () => boolean;
  exportFile: () => Promise<{ blob: Blob; filename: string } | null>;
  reset: () => void;
}

/** Validate an image file's MIME type and byte size before reading or uploading. */
export function validateFeedbackImageFile(file: { type: string; size: number }): string | null {
  if (file.size <= 0) {
    return t(
      'Skjermbildet er tomt. Velg eller lim inn et bilde først.',
      'The screenshot is empty. Choose or paste an image first.',
    );
  }
  if (file.size > MAX_FEEDBACK_SCREENSHOT_BYTES) {
    return t('Skjermbildet kan være høyst 5 MB.', 'The screenshot can be at most 5 MB.');
  }
  if (!ALLOWED_FEEDBACK_IMAGE_TYPES.has(file.type.toLowerCase())) {
    return t(
      'Skjermbildet må være i PNG-, JPEG- eller WebP-format.',
      'The screenshot must be in PNG, JPEG, or WebP format.',
    );
  }
  return null;
}

/** Pull the first supported image file from a clipboard paste or drag-drop DataTransfer. */
export function extractClipboardImage(data: DataTransfer | null | undefined): File | null {
  if (!data) return null;
  if (data.items) {
    for (let i = 0; i < data.items.length; i += 1) {
      const item = data.items[i];
      if (item.kind === 'file' && ALLOWED_FEEDBACK_IMAGE_TYPES.has(item.type.toLowerCase())) {
        const file = item.getAsFile();
        if (file !== null) return file;
      }
    }
  }
  if (data.files) {
    for (let i = 0; i < data.files.length; i += 1) {
      const file = data.files[i];
      if (ALLOWED_FEEDBACK_IMAGE_TYPES.has(file.type.toLowerCase())) {
        return file;
      }
    }
  }
  return null;
}

/** Normalize a pointer drag into an in-bounds rectangle, or null if too small. */
export function normalizeRedactionBox(
  startX: number,
  startY: number,
  endX: number,
  endY: number,
  width: number,
  height: number,
): RedactionBox | null {
  const clamp = (val: number, max: number): number => Math.max(0, Math.min(max, val));
  const x1 = clamp(Math.min(startX, endX), width);
  const y1 = clamp(Math.min(startY, endY), height);
  const x2 = clamp(Math.max(startX, endX), width);
  const y2 = clamp(Math.max(startY, endY), height);
  const w = x2 - x1;
  const h = y2 - y1;
  if (w < MIN_REDACT_SIZE || h < MIN_REDACT_SIZE) return null;
  return { x: x1, y: y1, w, h };
}

function loadHtmlImage(file: File): Promise<{ img: HTMLImageElement; revoke: () => void }> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => resolve({ img, revoke: () => URL.revokeObjectURL(url) });
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error('image_decode_failed'));
    };
    img.src = url;
  });
}

function canvasToBlob(canvas: HTMLCanvasElement, type: string, quality?: number): Promise<Blob | null> {
  return new Promise((resolve) => {
    canvas.toBlob((blob) => resolve(blob), type, quality);
  });
}

/** Mount the auto-collapsed optional screenshot + redaction widget inside a feedback form. */
export function mountFeedbackScreenshot(options: {
  container: HTMLElement;
  pasteTarget: HTMLElement;
  onError?: (message: string) => void;
}): FeedbackScreenshotController | null {
  const { container, pasteTarget, onError } = options;
  const details = container.querySelector<HTMLDetailsElement>('[data-fb-shot-details]');
  const badge = container.querySelector<HTMLElement>('[data-fb-shot-badge]');
  const dropzone = container.querySelector<HTMLElement>('[data-fb-shot-drop]');
  const pickBtn = container.querySelector<HTMLButtonElement>('[data-fb-shot-pick]');
  const fileInput = container.querySelector<HTMLInputElement>('[data-fb-shot-input]');
  const previewWrap = container.querySelector<HTMLElement>('[data-fb-shot-preview]');
  const canvas = container.querySelector<HTMLCanvasElement>('[data-fb-shot-canvas]');
  const undoBtn = container.querySelector<HTMLButtonElement>('[data-fb-shot-undo]');
  const removeBtn = container.querySelector<HTMLButtonElement>('[data-fb-shot-remove]');
  const errorNote = container.querySelector<HTMLElement>('[data-fb-shot-error]');

  if (
    !details ||
    !badge ||
    !dropzone ||
    !pickBtn ||
    !fileInput ||
    !previewWrap ||
    !canvas ||
    !undoBtn ||
    !removeBtn ||
    !errorNote
  ) {
    return null;
  }

  let currentFile: File | null = null;
  let loadedImg: HTMLImageElement | null = null;
  let revokeImgUrl: (() => void) | null = null;
  let boxes: RedactionBox[] = [];
  let dragStart: { x: number; y: number } | null = null;
  let dragCurrent: { x: number; y: number } | null = null;
  let loadSeq = 0;
  let pendingLoad: Promise<void> | null = null;

  const setLocalError = (message: string): void => {
    errorNote.textContent = message;
    show(errorNote, message !== '');
    if (message !== '' && onError) onError(message);
  };

  const syncBadgeAndButtons = (): void => {
    const hasImg = currentFile !== null;
    if (hasImg) {
      badge.textContent =
        boxes.length > 0
          ? t(`1 bilde · ${boxes.length} sladdet`, `1 image · ${boxes.length} redacted`)
          : t('1 bilde', '1 image');
    } else {
      badge.textContent = '';
    }
    show(badge, hasImg);
    show(previewWrap, hasImg);
    show(dropzone, !hasImg);
    undoBtn.disabled = boxes.length === 0;
  };

  const drawCanvas = (): boolean => {
    if (!loadedImg) return false;
    const ctx = canvas.getContext('2d');
    if (!ctx) return false;
    // Paint an opaque white backdrop so transparent PNGs flatten cleanly when exported as JPEG.
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(loadedImg, 0, 0, canvas.width, canvas.height);

    ctx.fillStyle = '#10201c';
    for (const box of boxes) {
      ctx.fillRect(box.x, box.y, box.w, box.h);
    }

    if (dragStart && dragCurrent) {
      const live = normalizeRedactionBox(
        dragStart.x,
        dragStart.y,
        dragCurrent.x,
        dragCurrent.y,
        canvas.width,
        canvas.height,
      );
      if (live) {
        ctx.fillStyle = 'rgba(16, 32, 28, 0.72)';
        ctx.fillRect(live.x, live.y, live.w, live.h);
        ctx.strokeStyle = '#ffffff';
        ctx.lineWidth = Math.max(1.5, canvas.width / 500);
        ctx.setLineDash([6, 4]);
        ctx.strokeRect(live.x, live.y, live.w, live.h);
        ctx.setLineDash([]);
      }
    }
    return true;
  };

  const canvasCoords = (event: PointerEvent): { x: number; y: number } => {
    const rect = canvas.getBoundingClientRect();
    const scaleX = rect.width > 0 ? canvas.width / rect.width : 1;
    const scaleY = rect.height > 0 ? canvas.height / rect.height : 1;
    return {
      x: (event.clientX - rect.left) * scaleX,
      y: (event.clientY - rect.top) * scaleY,
    };
  };

  const releaseImage = (): void => {
    if (revokeImgUrl) {
      revokeImgUrl();
      revokeImgUrl = null;
    }
    loadedImg = null;
  };

  const clearAttachment = (): void => {
    loadSeq += 1;
    releaseImage();
    currentFile = null;
    boxes = [];
    dragStart = null;
    dragCurrent = null;
    fileInput.value = '';
    setLocalError('');
    syncBadgeAndButtons();
  };

  const attachFile = (file: File): Promise<void> => {
    const validationErr = validateFeedbackImageFile(file);
    if (validationErr !== null) {
      details.open = true;
      setLocalError(validationErr);
      return Promise.resolve();
    }
    const seq = ++loadSeq;
    setLocalError('');
    const task = (async (): Promise<void> => {
      try {
        const { img, revoke } = await loadHtmlImage(file);
        if (seq !== loadSeq) {
          revoke();
          return;
        }
        releaseImage();
        revokeImgUrl = revoke;
        loadedImg = img;
        currentFile = file;
        boxes = [];
        dragStart = null;
        dragCurrent = null;

        const scale = Math.min(1, MAX_EXPORT_DIMENSION / Math.max(img.naturalWidth, img.naturalHeight, 1));
        canvas.width = Math.max(1, Math.round(img.naturalWidth * scale));
        canvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
        details.open = true;
        syncBadgeAndButtons();
        drawCanvas();
      } catch {
        if (seq !== loadSeq) return;
        details.open = true;
        setLocalError(
          t(
            'Kunne ikke lese bildet. Bruk en gyldig PNG-, JPEG- eller WebP-fil.',
            'Could not read the image. Use a valid PNG, JPEG, or WebP file.',
          ),
        );
      } finally {
        if (seq === loadSeq) pendingLoad = null;
      }
    })();
    pendingLoad = task;
    return task;
  };

  pickBtn.addEventListener('click', () => {
    fileInput.click();
  });

  fileInput.addEventListener('change', () => {
    const picked = fileInput.files?.[0];
    if (picked) void attachFile(picked);
  });

  dropzone.addEventListener('dragover', (event) => {
    event.preventDefault();
    dropzone.dataset.dragOver = 'true';
  });

  dropzone.addEventListener('dragleave', () => {
    delete dropzone.dataset.dragOver;
  });

  dropzone.addEventListener('drop', (event) => {
    event.preventDefault();
    delete dropzone.dataset.dragOver;
    const dropped = extractClipboardImage(event.dataTransfer);
    if (dropped) {
      void attachFile(dropped);
    } else if (event.dataTransfer?.files?.length) {
      setLocalError(
        t(
          'Skjermbildet må være i PNG-, JPEG- eller WebP-format.',
          'The screenshot must be in PNG, JPEG, or WebP format.',
        ),
      );
    }
  });

  pasteTarget.addEventListener('paste', (event: ClipboardEvent) => {
    if (container.hidden) return;
    const pasted = extractClipboardImage(event.clipboardData);
    if (pasted === null) return;
    event.preventDefault();
    void attachFile(pasted);
  });

  canvas.addEventListener('pointerdown', (event) => {
    if (!loadedImg || event.button !== 0) return;
    event.preventDefault();
    canvas.setPointerCapture?.(event.pointerId);
    const point = canvasCoords(event);
    dragStart = point;
    dragCurrent = point;
    drawCanvas();
  });

  canvas.addEventListener('pointermove', (event) => {
    if (!dragStart) return;
    dragCurrent = canvasCoords(event);
    drawCanvas();
  });

  const finishDrag = (event: PointerEvent): void => {
    if (!dragStart) return;
    const end = canvasCoords(event);
    const created = normalizeRedactionBox(
      dragStart.x,
      dragStart.y,
      end.x,
      end.y,
      canvas.width,
      canvas.height,
    );
    dragStart = null;
    dragCurrent = null;
    if (created) {
      boxes = [...boxes, created];
      syncBadgeAndButtons();
    }
    drawCanvas();
  };

  canvas.addEventListener('pointerup', finishDrag);
  canvas.addEventListener('pointercancel', () => {
    dragStart = null;
    dragCurrent = null;
    drawCanvas();
  });

  undoBtn.addEventListener('click', () => {
    if (boxes.length === 0) return;
    boxes = boxes.slice(0, -1);
    syncBadgeAndButtons();
    drawCanvas();
  });

  removeBtn.addEventListener('click', () => {
    clearAttachment();
  });

  const exportFile = async (): Promise<{ blob: Blob; filename: string } | null> => {
    if (pendingLoad !== null) await pendingLoad;
    if (!currentFile) return null;
    // Fail closed rather than falling back to the unredacted original file:
    // uploading the raw file would bypass any redaction boxes and keep original
    // metadata/filename in an anonymous feedback report.
    if (!loadedImg || !drawCanvas()) {
      throw new FeedbackScreenshotError(
        t(
          'Kunne ikke behandle skjermbildet i nettleseren. Fjern bildet eller prøv på nytt.',
          'Could not process the screenshot in the browser. Remove the image or try again.',
        ),
      );
    }
    const pngBlob = await canvasToBlob(canvas, 'image/png');
    if (pngBlob && pngBlob.size <= MAX_PNG_EXPORT_BYTES) {
      return { blob: pngBlob, filename: 'skjermbilde.png' };
    }
    const jpgBlob = await canvasToBlob(canvas, 'image/jpeg', 0.88);
    if (jpgBlob && jpgBlob.size <= MAX_FEEDBACK_SCREENSHOT_BYTES) {
      return { blob: jpgBlob, filename: 'skjermbilde.jpg' };
    }
    const compactJpgBlob = await canvasToBlob(canvas, 'image/jpeg', 0.72);
    if (compactJpgBlob && compactJpgBlob.size <= MAX_FEEDBACK_SCREENSHOT_BYTES) {
      return { blob: compactJpgBlob, filename: 'skjermbilde.jpg' };
    }
    if (pngBlob && pngBlob.size <= MAX_FEEDBACK_SCREENSHOT_BYTES) {
      return { blob: pngBlob, filename: 'skjermbilde.png' };
    }
    if (pngBlob || jpgBlob || compactJpgBlob) {
      throw new FeedbackScreenshotError(
        t('Skjermbildet kan være høyst 5 MB.', 'The screenshot can be at most 5 MB.'),
      );
    }
    throw new FeedbackScreenshotError(
      t(
        'Kunne ikke eksportere det sladdede skjermbildet. Fjern bildet eller prøv en annen nettleser.',
        'Could not export the redacted screenshot. Remove the image or try another browser.',
      ),
    );
  };

  if (typeof window !== 'undefined') {
    window.addEventListener('pagehide', releaseImage);
  }

  syncBadgeAndButtons();

  return {
    hasFile: () => currentFile !== null,
    exportFile,
    reset: () => {
      clearAttachment();
      details.open = false;
    },
  };
}
