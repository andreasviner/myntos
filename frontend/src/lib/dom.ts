/** Small DOM helpers, so pages read as logic rather than as null checks. */

/** Find an element that the page is known to contain, or fail loudly. */
export function el<T extends HTMLElement>(selector: string, root: ParentNode = document): T {
  const node = root.querySelector<T>(selector);
  if (node === null) throw new Error(`Fant ikke elementet ${selector}`);
  return node;
}

/** Find an element that may legitimately be absent on this page. */
export function maybe<T extends HTMLElement>(selector: string, root: ParentNode = document): T | null {
  return root.querySelector<T>(selector);
}

export function show(node: HTMLElement, visible: boolean): void {
  node.hidden = !visible;
}

/**
 * Put a message in a status box.
 *
 * `textContent`, never `innerHTML`: some of these messages come from the API
 * and one of them could one day contain something a user typed.
 */
export function setStatus(node: HTMLElement, message: string, tone: 'error' | 'ok' = 'error'): void {
  if (typeof node.hasAttribute === 'function' && typeof node.setAttribute === 'function') {
    if (!node.hasAttribute('role')) {
      node.setAttribute('role', 'status');
    }
    if (!node.hasAttribute('aria-live')) {
      node.setAttribute('aria-live', 'polite');
    }
  }
  node.textContent = message;
  node.dataset.tone = tone;
  node.hidden = message === '';
}

export function clearStatus(node: HTMLElement): void {
  setStatus(node, '');
}

/** Trigger a browser file download for an already company-checked Blob. */
export function triggerBlobDownload(blob: Blob, filename: string, revokeDelayMs = 1000): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), revokeDelayMs);
}
