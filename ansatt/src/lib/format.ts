/**
 * Locale-aware formatting helpers for Ansattportal (Norwegian bokmål default, English opt-in).
 */

import { isEnglish, translateText } from './i18n';

const DATE_EN = new Intl.DateTimeFormat('en-GB', {
  day: '2-digit',
  month: 'short',
  year: 'numeric',
});

export const ROLE_LABELS: Record<string, string> = {
  owner: 'Eier',
  admin: 'Administrator',
  regnskapsforer: 'Regnskapsfører',
  member: 'Medlem',
  viewer: 'Leser',
  revisor: 'Revisor',
  faktura: 'Salg og faktura',
  tilbud: 'Tilbud og ordre',
  ansatt: 'Ansatt (kun timelister & ansattportal)',
};

export const ABSENCE_KIND_LABELS: Record<string, string> = {
  ferie: 'Ferie',
  egenmelding: 'Egenmelding',
  sykemelding: 'Sykmelding',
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
  kansellert: 'Kansellert',
};

export const CLAIM_STATUS_LABELS: Record<string, string> = {
  utkast: 'Utkast (venter på behandling)',
  godkjent: 'Godkjent',
  bokfort: 'Bokført',
  utbetalt: 'Utbetalt',
  reversert: 'Reversert',
};

export const SHIFT_STATUS_LABELS: Record<string, string> = {
  publisert: 'Publisert',
  bytte_onsket: 'Bytte ønsket',
  avlyst: 'Avlyst',
  fullfort: 'Fullført',
  kansellert: 'Kansellert',
};

export const SWAP_STATUS_LABELS: Record<string, string> = {
  venter: 'Venter på leder',
  avventer: 'Venter på leder',
  godkjent: 'Godkjent',
  avslatt: 'Avslått',
};

export function badgeClassForClaimStatus(status: string): string {
  if (status === 'utbetalt' || status === 'bokfort' || status === 'godkjent') return 'badge-ok';
  if (status === 'reversert' || status === 'avvist') return 'badge-err';
  if (status === 'innsendt') return 'badge-warn';
  return '';
}

export function badgeClassForShiftStatus(status: string): string {
  if (status === 'avlyst' || status === 'kansellert') return 'badge-err';
  if (status === 'bytte_onsket') return 'badge-warn';
  return 'badge-ok';
}

export function badgeClassForSwapStatus(status: string): string {
  if (status === 'godkjent') return 'badge-ok';
  if (status === 'avslatt') return 'badge-err';
  if (status === 'venter' || status === 'avventer') return 'badge-warn';
  return '';
}

export function badgeClassForAbsenceStatus(status: string): string {
  if (status === 'godkjent') return 'badge-ok';
  if (status === 'avslatt') return 'badge-err';
  if (status === 'kansellert') return '';
  return 'badge-warn';
}

export function localizeMapLabel(map: Readonly<Record<string, string>>, key: string): string {
  const label = Object.hasOwn(map, key) ? map[key] : key;
  return isEnglish() ? translateText(label) : label;
}

function parseDisplayNumber(value: string | number | null | undefined): number {
  if (typeof value === 'number') return value;
  const cleaned = String(value ?? '0')
    .replace(/[\s\u00a0\u2009\u202f]+/g, '')
    .replace(',', '.');
  return Number(cleaned);
}

export function fmtNok(value: string | number | null | undefined): string {
  const num = parseDisplayNumber(value);
  const en = isEnglish();
  if (!Number.isFinite(num)) return en ? 'NOK 0.00' : '0,00 kr';
  const normalized = Math.abs(num) < 0.005 ? 0 : num;
  if (en) {
    const abs = Math.abs(normalized).toLocaleString('en-GB', {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    return normalized < 0 ? `-NOK ${abs}` : `NOK ${abs}`;
  }
  return `${normalized.toLocaleString('nb-NO', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} kr`;
}

export function fmtHours(value: string | number | null | undefined): string {
  const num = parseDisplayNumber(value);
  const en = isEnglish();
  if (!Number.isFinite(num)) return en ? '0.00' : '0,00';
  const normalized = Math.abs(num) < 0.005 ? 0 : num;
  return en ? normalized.toFixed(2) : normalized.toFixed(2).replace('.', ',');
}

export function fmtDays(value: string | number | null | undefined): string {
  const num = parseDisplayNumber(value);
  if (!Number.isFinite(num)) return '0';
  const normalized = Math.abs(num) < 0.05 ? 0 : num;
  if (Number.isInteger(normalized)) return String(normalized);
  return isEnglish() ? normalized.toFixed(1) : normalized.toFixed(1).replace('.', ',');
}

export function fmtDateNo(iso: string | null | undefined): string {
  if (!iso) return '–';
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!match) return iso;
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
    return iso;
  }
  return `${d}.${m}.${y}`;
}

export function isoDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export function safeFilenameSegment(raw: string | undefined, fallback = 'fil'): string {
  const cleaned = (raw ?? '').replace(/[^A-Za-z0-9._-]/g, '_').replace(/^\.+/, '');
  return cleaned.length > 0 ? cleaned.slice(0, 64) : fallback;
}

function appendInlineMarkdown(parent: Node, text: string): void {
  const tokenRe = /`([^`]+)`|\*\*([^*\n]+?)\*\*/g;
  let lastIdx = 0;
  let m: RegExpExecArray | null = tokenRe.exec(text);
  while (m !== null) {
    if (m.index > lastIdx) {
      parent.appendChild(document.createTextNode(text.slice(lastIdx, m.index)));
    }
    if (m[1] !== undefined) {
      const code = document.createElement('code');
      code.textContent = m[1];
      parent.appendChild(code);
    } else if (m[2] !== undefined) {
      const strong = document.createElement('strong');
      strong.textContent = m[2];
      parent.appendChild(strong);
    }
    lastIdx = m.index + m[0].length;
    m = tokenRe.exec(text);
  }
  if (lastIdx < text.length) {
    parent.appendChild(document.createTextNode(text.slice(lastIdx)));
  }
}

/**
 * Render simple markdown (`**bold**`, `` `code` ``, unordered `-`/`*` lists,
 * paragraphs) into pure DOM nodes with zero `innerHTML` usage.
 */
export function renderMarkdownFragment(md: string): DocumentFragment {
  const frag = document.createDocumentFragment();
  const lines = md.split(/\r?\n/);
  let currentList: HTMLUListElement | null = null;
  for (const raw of lines) {
    const listMatch = /^\s*[-*]\s+(.*)$/.exec(raw);
    if (listMatch !== null) {
      if (currentList === null) {
        currentList = document.createElement('ul');
        frag.appendChild(currentList);
      }
      const li = document.createElement('li');
      appendInlineMarkdown(li, listMatch[1] ?? '');
      currentList.appendChild(li);
    } else {
      currentList = null;
      if (raw.trim() !== '') {
        const p = document.createElement('p');
        appendInlineMarkdown(p, raw);
        frag.appendChild(p);
      }
    }
  }
  return frag;
}
