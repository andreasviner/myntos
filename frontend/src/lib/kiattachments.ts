/**
 * Shared helpers for attaching files (PDFs, images, and text/CSV/JSON/XML)
 * to Myntos KI text inputs and rendering read-only file badges inside sent
 * chat messages.
 *
 * All DOM construction uses `document.createElement` and `textContent`, never
 * `innerHTML`, because filenames come directly from user uploads.
 */

import type { KiChatAttachmentInput, KiChatAttachmentSummary } from './api';
import { t } from './i18n';

const SVG_NS = 'http://www.w3.org/2000/svg';

export const MAX_CHAT_ATTACHMENTS = 5;
export const MAX_CHAT_ATTACHMENT_BYTES = 25 * 1024 * 1024;
export const MAX_TEXT_ATTACHMENT_BYTES = 2 * 1024 * 1024;
/** Target pixel area (~1.8 MP) for direct multimodal chat images and fast OCR reading copies. */
export const MAX_DIRECT_IMAGE_PIXELS = 1_800_000;
/** Max single edge (px) so tall scrolling receipts remain legible after area scaling. */
export const MAX_DIRECT_IMAGE_EDGE = 2400;
const MAX_DIRECT_IMAGE_DATA_URI_CHARS = 4_800_000;
const DIRECT_VISION_IMAGE_MIME = new Set([
  'image/png',
  'image/jpeg',
  'image/jpg',
  'image/webp',
  'image/gif',
]);
const DIRECT_VISION_IMAGE_EXT = /\.(?:png|jpe?g|webp|gif)$/i;

export const KI_ATTACHMENT_ACCEPT =
  'application/pdf,.pdf,' +
  'image/png,image/jpeg,image/webp,image/gif,image/heic,image/heif,' +
  '.png,.jpg,.jpeg,.webp,.gif,.heic,.heif,' +
  'text/plain,text/markdown,text/csv,text/tab-separated-values,application/json,application/xml,text/xml,' +
  '.txt,.md,.markdown,.csv,.tsv,.json,.xml,.log';

const ACCEPTED_ATTACHMENT_EXT =
  /\.(?:pdf|png|jpe?g|webp|gif|heic|heif|txt|md|markdown|csv|tsv|json|xml|log)$/i;
const TEXT_ATTACHMENT_EXT = /\.(?:txt|md|markdown|csv|tsv|json|xml|log)$/i;

export interface PendingKiAttachment {
  id: string;
  filename: string;
  contentType: string | null;
  pageCount: number | null;
  text: string;
  charCount: number;
  truncated: boolean;
  status: 'reading' | 'ready' | 'error';
  error?: string;
  /** Prepared JPEG data URI sent directly to multimodal chat models (never persisted in DB). */
  imageDataUri?: string | null;
  /** Compact in-memory thumbnail data URI rendered inside the composer chip. */
  previewUrl?: string | null;
  /** Original uploaded file kept in memory so confirming a KI voucher proposal can archive it. */
  file?: File;
  /** Company-scoped temporary attachment token returned by `POST .../ki/les` for archive-on-confirm. */
  workingAttachmentId?: string | null;
}

export interface PreparedDirectImage {
  dataUri: string;
  contentType: 'image/jpeg';
  width: number;
  height: number;
}

function normalizedMimeType(rawType: string): string {
  return rawType.split(';', 1)[0]?.trim().toLowerCase() ?? '';
}

function isAmbiguousMimeType(type: string): boolean {
  return type === '' || type === 'application/octet-stream';
}

/**
 * Whether `file` is a browser-decodable raster image (PNG, JPEG, WebP, GIF)
 * suitable for direct multimodal vision without an upfront `/ki/les` OCR wait.
 * HEIC/HEIF stays on `/ki/les` because desktop browsers cannot decode it natively.
 */
export function isDirectVisionImageFile(file: Pick<File, 'name' | 'type'>): boolean {
  const type = normalizedMimeType(file.type);
  if (DIRECT_VISION_IMAGE_MIME.has(type)) return true;
  return isAmbiguousMimeType(type) && DIRECT_VISION_IMAGE_EXT.test(file.name);
}

/** Compute downscaled dimensions respecting pixel budget and max edge without upscaling. */
export function fitImageDimensions(
  width: number,
  height: number,
  maxPixels: number = MAX_DIRECT_IMAGE_PIXELS,
  maxEdge: number = MAX_DIRECT_IMAGE_EDGE,
): { width: number; height: number } {
  if (width <= 0 || height <= 0) return { width: 1, height: 1 };
  let scale = 1;
  const area = width * height;
  if (area > maxPixels) {
    scale = Math.min(scale, Math.sqrt(maxPixels / area));
  }
  const longest = Math.max(width, height);
  if (longest * scale > maxEdge) {
    scale = Math.min(scale, maxEdge / longest);
  }
  return {
    width: Math.max(1, Math.round(width * scale)),
    height: Math.max(1, Math.round(height * scale)),
  };
}

/**
 * Decode and downscale a raster image in the browser into a compact JPEG data URI
 * on a clean white background (flattening transparent PNGs and stripping EXIF).
 * Returns `null` if the runtime cannot decode the image, letting callers fall back
 * cleanly to server-side `POST …/ki/les`.
 */
export async function prepareDirectImageAttachment(
  file: File,
): Promise<PreparedDirectImage | null> {
  if (typeof document === 'undefined' || typeof URL === 'undefined') return null;
  if (!isDirectVisionImageFile(file)) return null;

  let drawSource: CanvasImageSource | null = null;
  let naturalWidth = 0;
  let naturalHeight = 0;
  let cleanup: (() => void) | null = null;
  let canvas: HTMLCanvasElement | null = null;

  try {
    if (typeof createImageBitmap === 'function') {
      const bitmap = await createImageBitmap(file);
      drawSource = bitmap;
      naturalWidth = bitmap.width;
      naturalHeight = bitmap.height;
      cleanup = () => bitmap.close();
    } else if (typeof Image !== 'undefined' && typeof URL.createObjectURL === 'function') {
      const objectUrl = URL.createObjectURL(file);
      cleanup = () => URL.revokeObjectURL(objectUrl);
      const img = await new Promise<HTMLImageElement>((resolve, reject) => {
        const el = new Image();
        el.onload = () => resolve(el);
        el.onerror = () => reject(new Error('image decode failed'));
        el.src = objectUrl;
      });
      drawSource = img;
      naturalWidth = img.naturalWidth || img.width;
      naturalHeight = img.naturalHeight || img.height;
    } else {
      return null;
    }

    if (drawSource === null || naturalWidth <= 0 || naturalHeight <= 0) return null;
    const target = fitImageDimensions(naturalWidth, naturalHeight);
    canvas = document.createElement('canvas');
    canvas.width = target.width;
    canvas.height = target.height;
    const ctx = canvas.getContext('2d');
    if (ctx === null) return null;
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, target.width, target.height);
    ctx.drawImage(drawSource, 0, 0, target.width, target.height);

    let dataUri = canvas.toDataURL('image/jpeg', 0.88);
    if (!dataUri.startsWith('data:image/jpeg;base64,')) return null;
    if (dataUri.length > MAX_DIRECT_IMAGE_DATA_URI_CHARS) {
      dataUri = canvas.toDataURL('image/jpeg', 0.76);
    }
    if (dataUri.length > MAX_DIRECT_IMAGE_DATA_URI_CHARS) return null;

    return {
      dataUri,
      contentType: 'image/jpeg',
      width: target.width,
      height: target.height,
    };
  } catch {
    return null;
  } finally {
    if (canvas !== null) {
      canvas.width = 0;
      canvas.height = 0;
    }
    cleanup?.();
  }
}

/**
 * Downscale a raster image into a lightweight JPEG `File` for server-side OCR
 * (`/ki/les` in inline form-filling mode), falling back to the original `File`.
 */
export async function prepareReadingImageFile(file: File): Promise<File> {
  if (!isDirectVisionImageFile(file) || file.size <= 160 * 1024) return file;
  const prepared = await prepareDirectImageAttachment(file);
  if (prepared === null) return file;
  try {
    const comma = prepared.dataUri.indexOf(',');
    if (comma === -1) return file;
    const binary = atob(prepared.dataUri.slice(comma + 1));
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i);
    }
    if (bytes.byteLength >= file.size) return file;
    const stem = file.name.replace(/\.[^.]+$/, '') || 'bilde';
    return new File([bytes], `${stem}.jpg`, {
      type: 'image/jpeg',
      lastModified: file.lastModified,
    });
  } catch {
    return file;
  }
}

const SUPPORTED_TEXT_MIME = new Set([
  'text/plain',
  'text/markdown',
  'text/csv',
  'text/tab-separated-values',
  'application/json',
  'application/xml',
  'text/xml',
]);

export function isTextAttachmentFile(file: Pick<File, 'name' | 'type'>): boolean {
  const type = normalizedMimeType(file.type);
  if (SUPPORTED_TEXT_MIME.has(type)) return true;
  if (type === 'application/vnd.ms-excel' && /\.csv$/i.test(file.name)) return true;
  return isAmbiguousMimeType(type) && TEXT_ATTACHMENT_EXT.test(file.name);
}

const SUPPORTED_RASTER_IMAGE_MIME = new Set([
  'image/png',
  'image/jpeg',
  'image/jpg',
  'image/webp',
  'image/gif',
  'image/heic',
  'image/heif',
]);

export function isSupportedKiAttachmentFile(file: Pick<File, 'name' | 'type'>): boolean {
  const type = normalizedMimeType(file.type);
  if (type === 'application/pdf' || SUPPORTED_RASTER_IMAGE_MIME.has(type)) return true;
  if (isTextAttachmentFile(file)) return true;
  // Only fall back to filename extension when the OS/browser omitted a specific
  // MIME type, so spoofed active formats (`text/html`, `image/svg+xml`) are rejected.
  return isAmbiguousMimeType(type) && ACCEPTED_ATTACHMENT_EXT.test(file.name);
}

/**
 * Validate a candidate file before uploading to `/ki/les` or attaching to chat.
 * Returns a localized error message if unsupported or over the size limit, or `null` when valid.
 */
export function validateKiAttachmentFile(
  file: Pick<File, 'name' | 'type' | 'size'>,
): string | null {
  if (!isSupportedKiAttachmentFile(file)) {
    return t(
      `Filtypen for ${file.name} støttes ikke. Bruk PDF, bilde eller tekstfil (TXT, MD, CSV, JSON, XML).`,
      `The file type of ${file.name} is not supported. Use PDF, an image, or a text file (TXT, MD, CSV, JSON, XML).`,
    );
  }
  const maxBytes = isTextAttachmentFile(file)
    ? MAX_TEXT_ATTACHMENT_BYTES
    : MAX_CHAT_ATTACHMENT_BYTES;
  if (file.size > maxBytes) {
    const mb = Math.round(maxBytes / (1024 * 1024));
    return t(
      `${file.name} er større enn ${mb} MB.`,
      `${file.name} is larger than ${mb} MB.`,
    );
  }
  return null;
}

export function isImageAttachment(contentType: string | null | undefined, filename: string): boolean {
  const type = contentType ? normalizedMimeType(contentType) : '';
  if (SUPPORTED_RASTER_IMAGE_MIME.has(type)) return true;
  return isAmbiguousMimeType(type) && /\.(?:png|jpe?g|webp|gif|heic|heif)$/i.test(filename);
}

/** Whether `file` is a PDF or raster image that the bilag archive accepts. */
export function isVoucherAttachmentFile(file: Pick<File, 'name' | 'type'>): boolean {
  const type = normalizedMimeType(file.type);
  if (type === 'application/pdf' || SUPPORTED_RASTER_IMAGE_MIME.has(type)) return true;
  return isAmbiguousMimeType(type) && /\.(?:pdf|png|jpe?g|webp|gif|heic|heif)$/i.test(file.name);
}

export function attachmentMetaLabel(item: {
  pageCount?: number | null;
  page_count?: number | null;
  truncated?: boolean;
}): string {
  const pages = item.pageCount ?? item.page_count ?? null;
  const parts: string[] = [];
  if (typeof pages === 'number' && pages >= 1) {
    parts.push(
      pages === 1
        ? t('1 side', '1 page')
        : t(`${pages} sider`, `${pages} pages`),
    );
  }
  if (item.truncated) {
    parts.push(t('avkortet', 'trimmed'));
  }
  return parts.join(' · ');
}

export function defaultAttachmentQuestion(count: number): string {
  if (count > 1) {
    return t('Se vedlagte filer.', 'Review the attached files.');
  }
  return t('Se vedlagt fil.', 'Review the attached file.');
}

export function toAttachmentInputs(
  items: readonly PendingKiAttachment[],
): KiChatAttachmentInput[] {
  const ready: KiChatAttachmentInput[] = [];
  for (const item of items) {
    const hasText = item.text.trim() !== '';
    const hasImage = typeof item.imageDataUri === 'string' && item.imageDataUri !== '';
    if (item.status !== 'ready' || (!hasText && !hasImage)) continue;
    ready.push({
      filename: item.filename,
      text: hasText ? item.text : '',
      content_type: item.contentType,
      page_count: item.pageCount,
      truncated: item.truncated,
      ...(hasImage ? { image_data_uri: item.imageDataUri } : {}),
      ...(item.workingAttachmentId ? { working_attachment_id: item.workingAttachmentId } : {}),
    });
  }
  return ready;
}

export function toAttachmentSummaries(
  items: readonly PendingKiAttachment[],
): KiChatAttachmentSummary[] {
  const ready: KiChatAttachmentSummary[] = [];
  for (const item of items) {
    const hasText = item.text.trim() !== '';
    const hasImage = typeof item.imageDataUri === 'string' && item.imageDataUri !== '';
    if (item.status !== 'ready' || (!hasText && !hasImage)) continue;
    ready.push({
      filename: item.filename,
      content_type: item.contentType,
      page_count: item.pageCount,
      char_count: item.charCount,
      truncated: item.truncated,
    });
  }
  return ready;
}

/** Original PDF/image File objects from ready pending attachments, for archiving on posted vouchers. */
export function toVoucherAttachmentFiles(items: readonly PendingKiAttachment[]): File[] {
  const files: File[] = [];
  for (const item of items) {
    if (item.status !== 'ready' || item.file === undefined) continue;
    if (!isVoucherAttachmentFile(item.file)) continue;
    files.push(item.file);
  }
  return files;
}

function createFileTypeIconSvg(isImage: boolean): SVGSVGElement {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 20 20');
  svg.setAttribute('width', '14');
  svg.setAttribute('height', '14');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  svg.setAttribute('class', 'ki-att-icon');

  const path = document.createElementNS(SVG_NS, 'path');
  path.setAttribute(
    'd',
    isImage
      ? 'M3.5 5.5A1.5 1.5 0 0 1 5 4h10a1.5 1.5 0 0 1 1.5 1.5v9A1.5 1.5 0 0 1 15 16H5a1.5 1.5 0 0 1-1.5-1.5v-9ZM4 13.5l3.5-3.5 3 3 2-2 3.5 3.5'
      : 'M5.5 3h6l3.5 3.5V16a1 1 0 0 1-1 1h-8.5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Zm6 0v3.5H15',
  );
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '1.5');
  path.setAttribute('stroke-linecap', 'round');
  path.setAttribute('stroke-linejoin', 'round');
  svg.append(path);
  return svg;
}

/** Build one composer chip for a pending/reading/ready/failed file attachment. */
export function createPendingAttachmentChip(
  item: PendingKiAttachment,
  onRemove: (id: string) => void,
): HTMLElement {
  const chip = document.createElement('span');
  chip.className = 'ki-att-chip';
  chip.dataset.status = item.status;
  chip.title = item.error ? `${item.filename}: ${item.error}` : item.filename;

  if (typeof item.previewUrl === 'string' && item.previewUrl.startsWith('data:image/')) {
    const thumb = document.createElement('img');
    thumb.className = 'ki-att-thumb';
    thumb.src = item.previewUrl;
    thumb.alt = '';
    thumb.setAttribute('aria-hidden', 'true');
    chip.append(thumb);
  } else {
    chip.append(createFileTypeIconSvg(isImageAttachment(item.contentType, item.filename)));
  }

  const name = document.createElement('span');
  name.className = 'ki-att-name';
  name.textContent = item.filename;
  chip.append(name);

  let metaText = '';
  if (item.status === 'reading') {
    metaText = t('Leser …', 'Reading …');
  } else if (item.status === 'error') {
    metaText = t('Feilet', 'Failed');
  } else {
    metaText = attachmentMetaLabel(item);
  }
  if (metaText !== '') {
    const meta = document.createElement('span');
    meta.className = 'ki-att-meta';
    meta.textContent = metaText;
    chip.append(meta);
  }

  const removeBtn = document.createElement('button');
  removeBtn.type = 'button';
  removeBtn.className = 'ki-att-remove';
  removeBtn.textContent = '×';
  removeBtn.setAttribute(
    'aria-label',
    t(`Fjern ${item.filename}`, `Remove ${item.filename}`),
  );
  removeBtn.addEventListener('click', (event) => {
    event.preventDefault();
    event.stopPropagation();
    onRemove(item.id);
  });
  chip.append(removeBtn);

  return chip;
}

/** Render compact read-only attachment pills inside a sent user chat message. */
export function renderMessageAttachments(
  attachments: readonly KiChatAttachmentSummary[] | null | undefined,
): HTMLElement | null {
  if (!attachments || attachments.length === 0) return null;
  const list = document.createElement('div');
  list.className = 'ki-msg-attachments';
  for (const att of attachments) {
    const pill = document.createElement('span');
    pill.className = 'ki-msg-att';
    pill.title = att.filename;
    pill.append(createFileTypeIconSvg(isImageAttachment(att.content_type, att.filename)));

    const name = document.createElement('span');
    name.className = 'ki-att-name';
    name.textContent = att.filename;
    pill.append(name);

    const metaText = attachmentMetaLabel(att);
    if (metaText !== '') {
      const meta = document.createElement('span');
      meta.className = 'ki-att-meta';
      meta.textContent = metaText;
      pill.append(meta);
    }
    list.append(pill);
  }
  return list;
}
