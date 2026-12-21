/**
 * Clipboard image and PDF pasting helpers for Myntos KI inputs.
 *
 * Keeps Excel/Word rich-text pastes untouched (when `text/plain` carries real
 * prose alongside a bitmap preview) while forwarding pure screenshots and
 * copied image/PDF files cleanly to `<input type="file">` or inline readers.
 */

/** Minimal shape of `ClipboardEvent.clipboardData` so tests need no browser DOM. */
export interface ClipboardItemLike {
  readonly kind: string;
  readonly type: string;
  getAsFile(): File | null;
}

export interface ClipboardDataLike {
  readonly items?: ArrayLike<ClipboardItemLike> | null;
  readonly files?: ArrayLike<File> | null;
  getData?(format: string): string;
}

const PASTED_FILE_EXT = /\.(?:png|jpe?g|webp|gif|heic|heif|pdf)$/i;

/**
 * Placeholder names browsers synthesize for a screenshot or copied bitmap.
 * Replaced with `skjermbilde-<n>.<ext>` so multiple pasted screenshots do not
 * share one name in the bilag list or archive, and so the backend's camera-roll
 * check recognises them rather than reading «image» as a counterparty name.
 */
const GENERIC_CLIPBOARD_NAME = /^(?:|blob|image(?:\.[a-z0-9]+)?)$/i;

const MIME_EXTENSIONS: Readonly<Record<string, string>> = {
  'image/png': 'png',
  'image/jpeg': 'jpg',
  'image/jpg': 'jpg',
  'image/webp': 'webp',
  'image/gif': 'gif',
  'image/heic': 'heic',
  'image/heif': 'heif',
  'application/pdf': 'pdf',
};

let pastedSequence = 0;

function defaultPasteNumber(): number {
  pastedSequence += 1;
  return pastedSequence;
}

function isSupportedPasteFile(file: File): boolean {
  const type = file.type.toLowerCase();
  // Explicitly allowlist raster images and PDF (rejecting active vector formats like SVG).
  if (type in MIME_EXTENSIONS) return true;
  // OS file managers sometimes omit MIME type for HEIC/HEIF files.
  return type === '' && PASTED_FILE_EXT.test(file.name);
}

/**
 * Whether `plain` is merely the pasted files' own names or file paths.
 *
 * Copying cells from Excel or formatted text from Word places BOTH `text/plain`
 * and an `image/png` bitmap on the clipboard: that is a text paste and must not
 * be hijacked into OCR. Copying image files from macOS Finder or Linux file
 * managers also puts `text/plain` on the clipboard, but only as the filenames or
 * `file://` URIs of those very files, so the file itself is what was pasted.
 */
function isOnlyFileReferences(plain: string, files: readonly File[]): boolean {
  const lines = plain
    .split(/\r?\n/)
    .map((line) => line.trim().replace(/^["']|["']$/g, ''))
    .filter((line) => line !== '');
  if (lines.length === 0) return true;
  const names = new Set(
    files.map((file) => file.name.trim().toLowerCase()).filter((name) => name !== ''),
  );
  if (names.size === 0) return false;
  return lines.every((line) => {
    let decoded = line;
    try {
      decoded = decodeURIComponent(line);
    } catch {
      // A literal `%` in a path is not a URI escape; compare as-is.
    }
    const base = decoded.split(/[\\/]/).pop()?.toLowerCase() ?? '';
    return names.has(base);
  });
}

function extensionFor(file: File): string {
  const fromMime = MIME_EXTENSIONS[file.type.toLowerCase()];
  if (fromMime !== undefined) return fromMime;
  const fromName = file.name.match(/\.([a-z0-9]+)$/i)?.[1]?.toLowerCase();
  if (fromName !== undefined) return fromName;
  const sub = file.type.toLowerCase().match(/^image\/([a-z0-9]+)$/)?.[1];
  return sub ?? 'png';
}

/** Give an unnamed or generic clipboard screenshot a distinct Norwegian name. */
export function namePastedFile(file: File, nextNumber: () => number = defaultPasteNumber): File {
  const trimmed = file.name.trim();
  if (!GENERIC_CLIPBOARD_NAME.test(trimmed)) return file;
  const name = `skjermbilde-${nextNumber()}.${extensionFor(file)}`;
  return new File([file], name, { type: file.type, lastModified: file.lastModified });
}

/**
 * Supported images (and copied PDFs) from a `paste` event's `clipboardData`.
 *
 * Returns `[]` when the clipboard carries real text alongside a preview image
 * (Excel, Word) so normal text pasting is never interrupted.
 */
export function pastedFiles(
  data: ClipboardDataLike | null | undefined,
  nextNumber: () => number = defaultPasteNumber,
): File[] {
  if (data === null || data === undefined) return [];
  const raw: File[] = [];
  if (data.items !== null && data.items !== undefined && data.items.length > 0) {
    for (let i = 0; i < data.items.length; i += 1) {
      const item = data.items[i];
      if (item === undefined || item.kind !== 'file') continue;
      const file = item.getAsFile();
      if (file !== null && isSupportedPasteFile(file)) raw.push(file);
    }
  } else if (data.files !== null && data.files !== undefined) {
    for (let i = 0; i < data.files.length; i += 1) {
      const file = data.files[i];
      if (file !== undefined && isSupportedPasteFile(file)) raw.push(file);
    }
  }
  if (raw.length === 0) return [];

  const plain = (data.getData?.('text/plain') ?? '').trim();
  if (plain !== '' && !isOnlyFileReferences(plain, raw)) return [];

  return raw.map((file) => namePastedFile(file, nextNumber));
}

/**
 * Hand pasted files to an existing `<input type="file">` as if picked in its
 * dialog, so the page's own `change` handler attaches and reads them.
 */
export function forwardFilesToInput(
  input: HTMLInputElement,
  files: readonly File[],
  makeTransfer: () => DataTransfer = () => new DataTransfer(),
): boolean {
  if (input.disabled || files.length === 0) return false;
  const list = input.multiple ? files : files.slice(0, 1);
  const transfer = makeTransfer();
  for (const file of list) transfer.items.add(file);
  input.files = transfer.files;
  input.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
}
