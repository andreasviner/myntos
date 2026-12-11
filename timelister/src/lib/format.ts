/**
 * Formatting, ISO week calendar, and safe HTML utilities for Timelister.
 * Respects the active UI language (`nb` default, `en` opt-in).
 */

import { isEnglish } from './i18n';

export const WEEKDAY_SHORT = ['Man', 'Tir', 'Ons', 'Tor', 'Fre', 'Lør', 'Søn'] as const;
export const WEEKDAY_SHORT_EN = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'] as const;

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

export const ENTRY_KIND_LABELS: Record<string, string> = {
  normal: 'Normaltid',
  overtid_50: 'Overtid 50 %',
  overtid_100: 'Overtid 100 %',
  kveld_helg: 'Kveld / helg',
  avspasering: 'Avspasering',
};

export const ENTRY_KIND_LABELS_EN: Record<string, string> = {
  normal: 'Regular hours',
  overtid_50: 'Overtime 50%',
  overtid_100: 'Overtime 100%',
  kveld_helg: 'Evening / weekend',
  avspasering: 'Time off in lieu',
};

export const PERIOD_STATUS_LABELS: Record<string, string> = {
  ikke_sendt: 'Ikke sendt',
  utkast: 'Utkast',
  innsendt: 'Til godkjenning',
  godkjent: 'Godkjent',
  avvist: 'Avvist',
  overfort_lonn: 'Overført til lønn',
};

export const PERIOD_STATUS_LABELS_EN: Record<string, string> = {
  ikke_sendt: 'Not submitted',
  utkast: 'Draft',
  innsendt: 'Pending approval',
  godkjent: 'Approved',
  avvist: 'Rejected',
  overfort_lonn: 'Transferred to payroll',
};

export const ROLE_LABELS: Record<string, string> = {
  owner: 'Eier',
  admin: 'Administrator',
  member: 'Medlem',
  viewer: 'Leser',
  ansatt: 'Ansatt (kun timelister & ansattportal)',
};

export const ROLE_LABELS_EN: Record<string, string> = {
  owner: 'Owner',
  admin: 'Administrator',
  member: 'Member',
  viewer: 'Viewer',
  ansatt: 'Employee (timesheets & employee portal only)',
};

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

export function hourUnit(): 't' | 'h' {
  return isEnglish() ? 'h' : 't';
}

export function fmtHours(value: string | number | null | undefined): string {
  const num = typeof value === 'number' ? value : Number(String(value ?? '0').replace(',', '.'));
  const formatted = Number.isFinite(num) ? num.toFixed(2) : '0.00';
  return isEnglish() ? formatted : formatted.replace('.', ',');
}

export function fmtSignedHours(value: string | number | null | undefined): string {
  const num = typeof value === 'number' ? value : Number(String(value ?? '0').replace(',', '.'));
  if (!Number.isFinite(num)) return isEnglish() ? '0.00' : '0,00';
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

export function parseHoursInput(raw: string): string | null {
  const cleaned = raw.trim().replace(/\s+/g, '').replace(',', '.');
  if (!cleaned) return null;
  if (!/^\d+(?:\.\d{1,2})?$/.test(cleaned)) return null;
  const num = Number(cleaned);
  if (!Number.isFinite(num) || num < 0 || num > 24) return null;
  return num.toFixed(2);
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

export function parseIsoDate(iso: string): Date {
  const [y, m, d] = iso.split('-').map(Number);
  return new Date(y, (m || 1) - 1, d || 1);
}

export function addDaysIso(iso: string, days: number): string {
  const d = parseIsoDate(iso);
  d.setDate(d.getDate() + days);
  return isoDate(d);
}

export function fmtDateNo(iso: string | null | undefined): string {
  if (!iso) return '–';
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!match) return escapeHtml(iso);
  const [, y, m, d] = match;
  if (isEnglish()) {
    const mon = EN_MONTHS_SHORT[Number(m) - 1];
    if (mon) return `${Number(d)} ${mon} ${y}`;
  }
  return `${d}.${m}.${y}`;
}

export function fmtShortDateNo(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!match) return escapeHtml(iso);
  const [, , m, d] = match;
  if (isEnglish()) {
    const mon = EN_MONTHS_SHORT[Number(m) - 1];
    if (mon) return `${Number(d)} ${mon}`;
  }
  return `${d}.${m}`;
}

export function computeRangeHours(startHHMM: string, endHHMM: string, breakMin: number): number | null {
  const m1 = /^(\d{2}):(\d{2})$/.exec(startHHMM.trim());
  const m2 = /^(\d{2}):(\d{2})$/.exec(endHHMM.trim());
  if (!m1 || !m2) return null;
  const s = Number(m1[1]) * 60 + Number(m1[2]);
  const e = Number(m2[1]) * 60 + Number(m2[2]);
  const netMin = e - s - Math.max(0, breakMin);
  if (netMin <= 0) return null;
  return Math.round((netMin / 60) * 100) / 100;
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
      if (line.trim() === '') {
        out.push('');
      } else {
        out.push(`<p>${line}</p>`);
      }
    }
  }
  if (inList) out.push('</ul>');
  return out.join('\n');
}
