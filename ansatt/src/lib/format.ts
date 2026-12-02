/**
 * Locale-aware formatting helpers for Ansattportal (Norwegian bokmål default, English opt-in).
 */

import { isEnglish } from './i18n';

const DATE_EN = new Intl.DateTimeFormat('en-GB', {
  day: '2-digit',
  month: 'short',
  year: 'numeric',
});

export const ROLE_LABELS: Record<string, string> = {
  owner: 'Eier',
  admin: 'Administrator',
  member: 'Medlem',
  viewer: 'Leser',
  ansatt: 'Ansatt (kun timelister & ansattportal)',
};

export const ABSENCE_KIND_LABELS: Record<string, string> = {
  ferie: 'Ferie',
  egenmelding: 'Egenmelding',
  sykmelding: 'Sykmelding',
  avspasering: 'Avspasering',
  omsorgsdager: 'Omsorgsdager (sykt barn)',
  ulonnet_permisjon: 'Ulønnet permisjon',
  foreldrepermisjon: 'Foreldrepermisjon',
  velferdspermisjon: 'Velferdspermisjon',
};

export const ABSENCE_STATUS_LABELS: Record<string, string> = {
  utkast: 'Utkast',
  sokt: 'Søkt (venter på svar)',
  godkjent: 'Godkjent',
  avslatt: 'Avslått',
};

export const CLAIM_STATUS_LABELS: Record<string, string> = {
  utkast: 'Utkast (venter på behandling)',
  godkjent: 'Godkjent',
  bokfort: 'Bokført',
  utbetalt: 'Utbetalt',
};

export const SHIFT_STATUS_LABELS: Record<string, string> = {
  publisert: 'Publisert',
  bytte_onsket: 'Bytte ønsket',
  fullfort: 'Fullført',
  kansellert: 'Kansellert',
};

export const SWAP_STATUS_LABELS: Record<string, string> = {
  avventer: 'Venter på leder',
  godkjent: 'Godkjent',
  avslatt: 'Avslått',
};

export function fmtNok(value: string | number | null | undefined): string {
  const num = typeof value === 'number' ? value : Number(String(value ?? '0').replace(',', '.'));
  const en = isEnglish();
  if (!Number.isFinite(num)) return en ? 'NOK 0.00' : '0,00 kr';
  if (en) {
    const abs = Math.abs(num).toLocaleString('en-GB', {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    return num < 0 ? `-NOK ${abs}` : `NOK ${abs}`;
  }
  return `${num.toLocaleString('nb-NO', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} kr`;
}

export function fmtHours(value: string | number | null | undefined): string {
  const num = typeof value === 'number' ? value : Number(String(value ?? '0').replace(',', '.'));
  const en = isEnglish();
  if (!Number.isFinite(num)) return en ? '0.00' : '0,00';
  return en ? num.toFixed(2) : num.toFixed(2).replace('.', ',');
}

export function fmtDays(value: string | number | null | undefined): string {
  const num = typeof value === 'number' ? value : Number(String(value ?? '0').replace(',', '.'));
  if (!Number.isFinite(num)) return '0';
  if (Number.isInteger(num)) return String(num);
  return isEnglish() ? num.toFixed(1) : num.toFixed(1).replace('.', ',');
}

export function fmtDateNo(iso: string | null | undefined): string {
  if (!iso) return '—';
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!match) return escapeHtml(iso);
  const [, y, m, d] = match;
  if (isEnglish()) {
    const year = Number(y);
    const month = Number(m);
    const day = Number(d);
    const date = new Date(year, month - 1, day);
    if (
      Number.isFinite(date.getTime()) &&
      date.getFullYear() === year &&
      date.getMonth() === month - 1 &&
      date.getDate() === day
    ) {
      return DATE_EN.format(date);
    }
    return escapeHtml(iso);
  }
  return `${d}.${m}.${y}`;
}

export function isoDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export function escapeHtml(input: string): string {
  return input
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

export function renderMarkdownSimple(md: string): string {
  const lines = escapeHtml(md).split('\n');
  const out: string[] = [];
  let inList = false;
  for (const raw of lines) {
    const line = raw
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(/`([^`]+)`/g, '<code>$1</code>');
    if (/^\s*[-*]\s+/.test(raw)) {
      if (!inList) {
        out.push('<ul>');
        inList = true;
      }
      out.push(`<li>${line.replace(/^\s*[-*]\s+/, '')}</li>`);
    } else {
      if (inList) {
        out.push('</ul>');
        inList = false;
      }
      if (line.trim() === '') out.push('');
      else out.push(`<p>${line}</p>`);
    }
  }
  if (inList) out.push('</ul>');
  return out.join('\n');
}
