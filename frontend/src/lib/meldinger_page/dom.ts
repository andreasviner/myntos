/** Small element helpers for `/meldinger/`. Text from Altinn and Skatteetaten is never HTML. */

import { safeExternalHttpsUrl } from '../links';

export function textEl<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className !== undefined) node.className = className;
  node.textContent = text;
  return node;
}

export function externalLink(href: string, label: string, className?: string): HTMLAnchorElement {
  const safe = safeExternalHttpsUrl(href);
  if (safe === null) {
    throw new TypeError(`Ugyldig ekstern lenkeadresse: ${href}`);
  }
  const link = document.createElement('a');
  link.href = safe;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  if (className !== undefined) link.className = className;
  link.textContent = label;
  return link;
}
