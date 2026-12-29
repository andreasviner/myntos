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

/** Toggle the standard `#review` / `#form-card` pair used on ledger review wizards. */
export function toggleReviewPanel(visible: boolean): void {
  show(el('#review'), visible);
  show(el('#form-card'), !visible);
}

/** Activate a tab button and its corresponding panel by `data-tab` key. */
export function selectTabPanel(
  tabs: readonly HTMLButtonElement[],
  panels: Readonly<Record<string, HTMLElement>>,
  name: string,
): void {
  for (const tab of tabs) {
    tab.setAttribute('aria-selected', tab.dataset.tab === name ? 'true' : 'false');
  }
  for (const [key, panel] of Object.entries(panels)) {
    show(panel, key === name);
  }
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

/** Enable or disable a group of form inputs together (e.g. radio pickers during save). */
export function setInputsDisabled(inputs: readonly HTMLInputElement[], disabled: boolean): void {
  for (const input of inputs) {
    input.disabled = disabled;
  }
}

/** Trigger a browser file download for an already company-checked Blob. */
export function triggerBlobDownload(blob: Blob, filename: string, revokeDelayMs = 1000): void {
  const url = URL.createObjectURL(blob);
  let revoked = false;
  let timerId: number | null = null;
  const revoke = (): void => {
    if (revoked) return;
    revoked = true;
    if (timerId !== null && typeof window !== 'undefined' && typeof window.clearTimeout === 'function') {
      window.clearTimeout(timerId);
      timerId = null;
    }
    if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
      window.removeEventListener('pagehide', revoke);
    }
    URL.revokeObjectURL(url);
  };

  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.rel = 'noopener';
  try {
    document.body.append(link);
    link.click();
  } catch (error) {
    revoke();
    throw error;
  } finally {
    link.remove();
  }

  try {
    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
      window.addEventListener('pagehide', revoke, { once: true });
    }
    const delay = Number.isFinite(revokeDelayMs) ? Math.max(0, revokeDelayMs) : 1000;
    timerId = window.setTimeout(revoke, delay);
  } catch (error) {
    revoke();
    throw error;
  }
}

/** Create a `<td>` with textContent and optional className (or `true` for `'num'`). */
export function tableCell(text: string, style?: boolean | string): HTMLTableCellElement {
  const td = document.createElement('td');
  td.textContent = text;
  if (style === true) td.className = 'num';
  else if (typeof style === 'string' && style !== '') td.className = style;
  return td;
}

/** Create an HTML element with optional textContent and className (never innerHTML). */
export function createNode<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const made = document.createElement(tag);
  if (text !== undefined) made.textContent = text;
  if (className !== undefined && className !== '') made.className = className;
  return made;
}

/** Create an HTML element with optional className first and textContent second. */
export function createStyledNode<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  return createNode(tag, text, className);
}

/** Create a non-submit `<button type="button">` with label, className, and click handler. */
export function createButton(
  text: string,
  className: string,
  onClick: () => void,
): HTMLButtonElement {
  const made = createNode('button', text, className);
  made.type = 'button';
  made.addEventListener('click', onClick);
  return made;
}

const UNSAFE_LINK_CHARS_RE = /[\u0000-\u001f\u007f\\]/;
const ENCODED_SLASH_PREFIX_RE = /^\/(?:%2f|%5c)/i;
const ENCODED_UNSAFE_PATH_RE = /(?:%5c|%0[0-9a-f]|%1[0-9a-f]|%7f)/i;
const FALLBACK_LINK_ORIGIN = 'https://myntos.invalid';

function currentHttpOrigin(): string | null {
  if (
    typeof window !== 'undefined' &&
    window.location !== undefined &&
    typeof window.location.origin === 'string' &&
    /^https?:\/\//i.test(window.location.origin)
  ) {
    return window.location.origin;
  }
  return null;
}

function isSafeLinkHref(trimmed: string): boolean {
  if (trimmed === '' || UNSAFE_LINK_CHARS_RE.test(trimmed)) return false;
  if (trimmed.startsWith('#')) return true;
  if (trimmed.startsWith('/')) {
    if (trimmed.startsWith('//') || ENCODED_SLASH_PREFIX_RE.test(trimmed)) return false;
    try {
      const base = new URL(currentHttpOrigin() ?? FALLBACK_LINK_ORIGIN);
      const parsed = new URL(trimmed, base);
      return (
        parsed.origin === base.origin &&
        parsed.pathname.startsWith('/') &&
        !parsed.pathname.startsWith('//') &&
        !parsed.pathname.includes('\\') &&
        !ENCODED_SLASH_PREFIX_RE.test(parsed.pathname) &&
        !ENCODED_UNSAFE_PATH_RE.test(parsed.pathname)
      );
    } catch {
      return false;
    }
  }
  if (/^https?:\/\//i.test(trimmed)) {
    try {
      const parsed = new URL(trimmed);
      return (
        (parsed.protocol === 'https:' || parsed.protocol === 'http:') &&
        parsed.hostname !== '' &&
        parsed.username === '' &&
        parsed.password === ''
      );
    } catch {
      return false;
    }
  }
  if (/^mailto:/i.test(trimmed)) {
    return trimmed.slice('mailto:'.length).trim() !== '';
  }
  if (/^blob:/i.test(trimmed)) {
    const inner = trimmed.slice('blob:'.length);
    if (!/^https?:\/\//i.test(inner)) return false;
    try {
      const parsed = new URL(inner);
      if (
        (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') ||
        parsed.hostname === '' ||
        parsed.username !== '' ||
        parsed.password !== ''
      ) {
        return false;
      }
      const expectedOrigin = currentHttpOrigin();
      return expectedOrigin === null || parsed.origin === expectedOrigin;
    } catch {
      return false;
    }
  }
  return false;
}

/** Create an anchor element with a safe href, textContent, and optional className. */
export function createLink(
  href: string,
  text: string,
  className = 'btn btn-ghost',
): HTMLAnchorElement {
  const trimmed = href.trim();
  if (!isSafeLinkHref(trimmed)) {
    throw new TypeError(`Ugyldig lenkeadresse: ${href}`);
  }
  const made = createNode('a', text, className);
  made.href = trimmed;
  return made;
}

/** Open a `<details>` element targeted by `window.location.hash` (and any enclosing `<details>`). */
export function openHashedDetails(): void {
  const rawHash = window.location.hash.slice(1);
  if (!rawHash) return;
  let id = rawHash;
  try {
    id = decodeURIComponent(rawHash);
  } catch {
    // Keep raw fragment when percent-encoding is malformed.
  }
  let current: Element | null = document.getElementById(id);
  while (current !== null) {
    if (current instanceof HTMLDetailsElement) {
      current.open = true;
    }
    current = current.parentElement;
  }
}

/** Populate an HTML list element with plain text items and toggle its visibility. */
export function renderMessageList(target: HTMLElement, messages: readonly string[]): void {
  target.replaceChildren(
    ...messages.map((message) => {
      const item = document.createElement('li');
      item.textContent = message;
      return item;
    }),
  );
  show(target, messages.length > 0);
}
