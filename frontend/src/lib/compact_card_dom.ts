/**
 * Shared DOM helpers for compact booking cards (`/kontantstrom/` and `/innkommende/`).
 */

export function createCompactRow(label: string, valueNode: Node | string): HTMLDivElement {
  const row = document.createElement('div');
  row.className = 'compact-row';
  const dt = document.createElement('dt');
  dt.className = 'compact-row__label';
  dt.textContent = label;
  const dd = document.createElement('dd');
  dd.className = 'compact-row__value';
  if (typeof valueNode === 'string') {
    dd.textContent = valueNode;
  } else {
    dd.append(valueNode);
  }
  row.append(dt, dd);
  return row;
}

export function buildDocumentIconSvg(): SVGSVGElement {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('width', '13');
  svg.setAttribute('height', '13');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute(
    'd',
    'M4.25 2h4.9L12.5 5.35V13a1 1 0 0 1-1 1h-7.25a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1Z',
  );
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '1.45');
  path.setAttribute('stroke-linejoin', 'round');
  svg.append(path);
  return svg;
}
