/**
 * Formatting, exact duration parsing, ISO week calendar, and safe HTML utilities for Timelister.
 * Respects the active UI language (`nb` default, `en` opt-in).
 */

import { isEnglish } from './i18n';

const WEEKDAY_SHORT = ['Man', 'Tir', 'Ons', 'Tor', 'Fre', 'Lør', 'Søn'] as const;
const WEEKDAY_SHORT_EN = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'] as const;

const EN_MONTHS_SHORT = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
] as const;

const ENTRY_KIND_LABELS: Record<string, string> = {
  normal: 'Normaltid',
  overtid_50: 'Overtid 50 %',
  overtid_100: 'Overtid 100 %',
  kveld_helg: 'Kveld / helg',
  avspasering: 'Avspasering',
};

const ENTRY_KIND_LABELS_EN: Record<string, string> = {
  normal: 'Regular hours',
  overtid_50: 'Overtime 50%',
  overtid_100: 'Overtime 100%',
  kveld_helg: 'Evening / weekend',
  avspasering: 'Time off in lieu',
};

const PERIOD_STATUS_LABELS: Record<string, string> = {
  ikke_sendt: 'Ikke sendt',
  utkast: 'Utkast',
  innsendt: 'Til godkjenning',
  godkjent: 'Godkjent',
  avvist: 'Avvist',
  overfort_lonn: 'Overført til lønn',
};

const PERIOD_STATUS_LABELS_EN: Record<string, string> = {
  ikke_sendt: 'Not submitted',
  utkast: 'Draft',
  innsendt: 'Pending approval',
  godkjent: 'Approved',
  avvist: 'Rejected',
  overfort_lonn: 'Transferred to payroll',
};

const ROLE_LABELS: Record<string, string> = {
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

const ROLE_LABELS_EN: Record<string, string> = {
  owner: 'Owner',
  admin: 'Administrator',
  regnskapsforer: 'Accountant',
  member: 'Member',
  viewer: 'Viewer',
  revisor: 'Auditor',
  faktura: 'Sales & invoicing',
  tilbud: 'Quotes & orders',
  ansatt: 'Employee (timesheets & employee portal only)',
};

export type DurationLocale = 'nb' | 'en';

export type ParsedDurationErrorReason =
  | 'empty'
  | 'format'
  | 'minutes_range'
  | 'range'
  | 'too_many_decimals';

export type ParsedDurationInput =
  | { ok: true; kind: 'zero' }
  | { ok: true; kind: 'hhmm'; durationMinutes: number; durationSeconds: number }
  | { ok: true; kind: 'decimal'; hours: string; durationSeconds: number }
  | { ok: false; reason: ParsedDurationErrorReason };

const SECONDS_PER_MINUTE = 60;
const SECONDS_PER_HOUR = 3600;
const MAX_DURATION_MINUTES = 24 * 60;

function fromHundredths(hundredths: number): string {
  const sign = hundredths < 0 ? '-' : '';
  const abs = Math.abs(hundredths);
  const whole = Math.floor(abs / 100);
  const frac = String(abs % 100).padStart(2, '0');
  return `${sign}${whole}.${frac}`;
}

export function weekdayShort(index: number): string {
  return (isEnglish() ? WEEKDAY_SHORT_EN : WEEKDAY_SHORT)[index] ?? '';
}

export function entryKindLabel(kind: string): string {
  const map = isEnglish() ? ENTRY_KIND_LABELS_EN : ENTRY_KIND_LABELS;
  return Object.hasOwn(map, kind) ? map[kind] : kind;
}

export function periodStatusLabel(status: string): string {
  const map = isEnglish() ? PERIOD_STATUS_LABELS_EN : PERIOD_STATUS_LABELS;
  return Object.hasOwn(map, status) ? map[status] : status;
}

export function roleLabel(role: string): string {
  const map = isEnglish() ? ROLE_LABELS_EN : ROLE_LABELS;
  return Object.hasOwn(map, role) ? map[role] : role;
}

function hourUnit(): 't' | 'h' {
  return isEnglish() ? 'h' : 't';
}

export function fmtHours(value: string | number | null | undefined): string {
  const raw = typeof value === 'number' ? value : Number(String(value ?? '0').replace(',', '.'));
  const num = Number.isFinite(raw) ? (Math.abs(raw) < 0.005 ? 0 : raw) : 0;
  const formatted = num.toFixed(2);
  return isEnglish() ? formatted : formatted.replace('.', ',');
}

export function fmtSignedHours(value: string | number | null | undefined): string {
  const raw = typeof value === 'number' ? value : Number(String(value ?? '0').replace(',', '.'));
  if (!Number.isFinite(raw)) return isEnglish() ? '0.00' : '0,00';
  const num = Math.abs(raw) < 0.005 ? 0 : raw;
  const sign = num > 0 ? '+' : '';
  const formatted = `${sign}${num.toFixed(2)}`;
  return isEnglish() ? formatted : formatted.replace('.', ',');
}

export function fmtHoursUnit(value: string | number | null | undefined): string {
  return `${fmtHours(value)} ${hourUnit()}`;
}

export function fmtSignedHoursUnit(value: string | number | null | undefined): string {
  return `${fmtSignedHours(value)} ${hourUnit()}`;
}

/** Convert a decimal hour value (e.g. `"7.50"`) to exact integer seconds. */
function durationSecondsFromHours(value: string | number | null | undefined): number {
  if (value === null || value === undefined) return 0;
  const cleaned = String(value).trim().replace(/\s+/g, '').replace(',', '.');
  const num = Number(cleaned);
  if (!Number.isFinite(num)) return 0;
  return Math.round(num * SECONDS_PER_HOUR);
}

/** Resolve exact duration in seconds from an API item that carries optional `duration_seconds`. */
export function resolveDurationSeconds(
  explicitSeconds: number | null | undefined,
  fallbackHours: string | number | null | undefined,
): number {
  if (typeof explicitSeconds === 'number' && Number.isFinite(explicitSeconds)) {
    return explicitSeconds;
  }
  return durationSecondsFromHours(fallbackHours);
}

/** Format an API item's duration using exact seconds when present, else fallback hours. */
export function fmtDurationOrHours(
  explicitSeconds: number | null | undefined,
  fallbackHours: string | number | null | undefined,
): string {
  return formatDuration(resolveDurationSeconds(explicitSeconds, fallbackHours));
}

/**
 * Format an exact duration in seconds (`1 t 20 min` / `4 t 00 min` in `nb`,
 * `1 h 20 min` / `4 h 00 min` in `en`) when whole minutes, falling back to
 * clean 2-decimal hours (`1,33 t` / `1.33 h`) otherwise.
 */
export function formatDuration(seconds: number, locale?: DurationLocale): string {
  const lang: DurationLocale = locale ?? (isEnglish() ? 'en' : 'nb');
  const safe = Number.isFinite(seconds) ? Math.round(seconds) : 0;
  const sign = safe < 0 ? '-' : '';
  const abs = Math.abs(safe);
  const unit = lang === 'en' ? 'h' : 't';

  if (abs % SECONDS_PER_MINUTE === 0) {
    const totalMinutes = abs / SECONDS_PER_MINUTE;
    const hoursPart = Math.floor(totalMinutes / 60);
    const minutesPart = totalMinutes % 60;
    return `${sign}${hoursPart} ${unit} ${String(minutesPart).padStart(2, '0')} min`;
  }

  let roundedHundredths = Math.floor((abs * 100 + 1800) / SECONDS_PER_HOUR);
  if (abs > 0 && roundedHundredths === 0) {
    roundedHundredths = 1;
  }
  const dec = fromHundredths(roundedHundredths);
  return `${sign}${lang === 'en' ? dec : dec.replace('.', ',')} ${unit}`;
}

/**
 * Format an exact cell duration for the compact weekly grid `<input>`.
 *
 * Non-terminating minute values such as `1:20` (4800 s, not divisible by 36 s)
 * render as `1:20` so re-focusing or tabbing through the cell never truncates
 * them to `1,33`. Terminating decimal values render cleanly as `7,50` / `7.50`.
 */
export function formatGridCellDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '';
  const rounded = Math.round(seconds);
  if (rounded <= 0) return '';
  if (rounded % SECONDS_PER_MINUTE === 0 && rounded % 36 !== 0) {
    const totalMinutes = rounded / SECONDS_PER_MINUTE;
    const h = Math.floor(totalMinutes / 60);
    const m = totalMinutes % 60;
    return `${h}:${String(m).padStart(2, '0')}`;
  }
  let hundredths = Math.floor((rounded * 100 + 1800) / SECONDS_PER_HOUR);
  if (hundredths === 0) hundredths = 1;
  const dec = fromHundredths(hundredths);
  return isEnglish() ? dec : dec.replace('.', ',');
}

/**
 * Parse both `H:MM` / `HH:MM` (e.g. `"1:20"`, `"0:45"`, `"24:00"`) and decimal
 * hours (`"7,5"`, `"1.25"`). Optionally allows `"0"` / `"0:00"` for clearing a
 * weekly grid cell.
 */
export function parseDurationInput(
  raw: string,
  options?: { allowZero?: boolean },
): ParsedDurationInput {
  const allowZero = options?.allowZero === true;
  const text = raw.trim();
  if (!text) return { ok: false, reason: 'empty' };

  if (text.includes(':')) {
    const match = /^(\d{1,2}):(\d{2})$/.exec(text);
    if (!match) return { ok: false, reason: 'format' };
    const hoursPart = Number(match[1]);
    const minutesPart = Number(match[2]);
    if (minutesPart >= 60) return { ok: false, reason: 'minutes_range' };
    const totalMinutes = hoursPart * 60 + minutesPart;
    if (totalMinutes === 0) {
      return allowZero ? { ok: true, kind: 'zero' } : { ok: false, reason: 'range' };
    }
    if (totalMinutes > MAX_DURATION_MINUTES) {
      return { ok: false, reason: 'range' };
    }
    return {
      ok: true,
      kind: 'hhmm',
      durationMinutes: totalMinutes,
      durationSeconds: totalMinutes * SECONDS_PER_MINUTE,
    };
  }

  const normalized = text.replace(/\s+/g, '').replace(',', '.');
  if (!/^-?\d+(?:\.\d+)?$/.test(normalized)) {
    return { ok: false, reason: 'format' };
  }
  if (normalized.startsWith('-')) {
    return { ok: false, reason: 'range' };
  }
  const [wholePart, fracPart = ''] = normalized.split('.');
  if (fracPart.length > 2) {
    return { ok: false, reason: 'too_many_decimals' };
  }
  const hundredths = Number(wholePart) * 100 + Number(fracPart.padEnd(2, '0'));
  if (!Number.isFinite(hundredths) || hundredths > 2400) {
    return { ok: false, reason: 'range' };
  }
  if (hundredths === 0) {
    return allowZero ? { ok: true, kind: 'zero' } : { ok: false, reason: 'range' };
  }
  return {
    ok: true,
    kind: 'decimal',
    hours: fromHundredths(hundredths),
    durationSeconds: hundredths * 36,
  };
}

export function fmtDurationClock(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const h = Math.floor(safe / 3600);
  const m = Math.floor((safe % 3600) / 60);
  const s = safe % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

export function isoDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export function isValidIsoDate(raw: string): boolean {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw);
  if (!m) return false;
  const y = Number(m[1]);
  const mo = Number(m[2]);
  const d = Number(m[3]);
  if (mo < 1 || mo > 12 || d < 1 || d > 31) return false;
  const dt = new Date(Date.UTC(y, mo - 1, d));
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === mo - 1 && dt.getUTCDate() === d;
}

export function addDaysIso(iso: string, days: number): string {
  const [y, m, d] = iso.split('-').map(Number);
  const dt = new Date(Date.UTC(y, (m || 1) - 1, d || 1));
  dt.setUTCDate(dt.getUTCDate() + days);
  const yy = String(dt.getUTCFullYear()).padStart(4, '0');
  const mm = String(dt.getUTCMonth() + 1).padStart(2, '0');
  const dd = String(dt.getUTCDate()).padStart(2, '0');
  return `${yy}-${mm}-${dd}`;
}

export function fmtDateNo(iso: string | null | undefined): string {
  if (!iso) return '–';
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!match) return iso;
  const [, y, m, d] = match;
  if (isEnglish()) {
    const mon = EN_MONTHS_SHORT[Number(m) - 1];
    if (mon) return `${Number(d)} ${mon} ${y}`;
  }
  return `${d}.${m}.${y}`;
}

export function fmtShortDateNo(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!match) return iso;
  const [, , m, d] = match;
  if (isEnglish()) {
    const mon = EN_MONTHS_SHORT[Number(m) - 1];
    if (mon) return `${Number(d)} ${mon}`;
  }
  return `${d}.${m}`;
}

/** Compute exact net duration in seconds from HH:MM start/end minus break minutes. */
export function computeRangeSeconds(
  startHHMM: string,
  endHHMM: string,
  breakMin: number,
): number | null {
  if (!Number.isFinite(breakMin) || breakMin < 0) return null;
  const m1 = /^(\d{2}):(\d{2})$/.exec(startHHMM.trim());
  const m2 = /^(\d{2}):(\d{2})$/.exec(endHHMM.trim());
  if (!m1 || !m2) return null;
  const h1 = Number(m1[1]);
  const min1 = Number(m1[2]);
  const h2 = Number(m2[1]);
  const min2 = Number(m2[2]);
  if (h1 > 23 || min1 > 59 || min2 > 59 || h2 > 24 || (h2 === 24 && min2 > 0)) return null;
  const s = h1 * 60 + min1;
  const e = h2 * 60 + min2;
  const netMin = e - s - breakMin;
  if (!Number.isFinite(netMin) || netMin <= 0) return null;
  return Math.round(netMin) * SECONDS_PER_MINUTE;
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
  const lines = md.split('\n');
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
