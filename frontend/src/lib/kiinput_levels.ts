/**
 * Pure level-selection, quota-hint, and storage helpers for `KiInput` boxes
 * and `KiLevelPicker` radiogroups (re-exported by `lib/kiinput.ts`).
 */

import type { KiLevel, KiStatus } from './api';
import { currentLocale } from './i18n';
import { formatLevelList } from './kibackend';

export const KI_LEVELS: readonly KiLevel[] = ['free', 'medium', 'thinking', 'ultra'];

/** The names the page shows, the same as the backend's `name` on each level. */
export const KI_LEVEL_NAMES: Readonly<Record<KiLevel, string>> = {
  free: 'Lite',
  medium: 'Medium',
  thinking: 'Smart',
  ultra: 'Ultra',
};

export interface KiLevelChoice {
  value: KiLevel;
  name: string;
  hint: string;
}

/** Single source of truth for the radiogroup rendered by `KiLevelPicker.astro`. */
export const KI_LEVEL_CHOICES: readonly KiLevelChoice[] = [
  { value: 'free', name: KI_LEVEL_NAMES.free, hint: 'Åpen modell i Norge. Alltid med.' },
  { value: 'medium', name: KI_LEVEL_NAMES.medium, hint: 'En større modell i Norge/EU. Krever KI-plan.' },
  {
    value: 'thinking',
    name: KI_LEVEL_NAMES.thinking,
    hint: 'Resonnerende modell i Norge/EU. Tregere. Krever KI-plan.',
  },
  {
    value: 'ultra',
    name: KI_LEVEL_NAMES.ultra,
    hint: 'Lukket toppmodell i EU. Krever KI Pro eller KI Ekspert.',
  },
];

export const QUOTA_SPENT_HINT = 'Ukekvoten i KI-planen er brukt opp.';
export const ULTRA_PLAN_HINT = 'Krever KI Pro eller KI Ekspert.';

const STORAGE_KEY = 'myntos.ki-niva';

export function isKiLevel(value: unknown): value is KiLevel {
  return typeof value === 'string' && (KI_LEVELS as readonly string[]).includes(value);
}

/** Whether `level` answers now. Unknown status: assume it does, the server falls back. */
export function isAvailable(level: KiLevel, status: KiStatus | null): boolean {
  if (status === null) return true;
  const row = status.levels.find((entry) => entry.level === level);
  if (row !== undefined) return row.available;
  return level === 'free';
}

/** Highest KI level the company currently supports, or `'free'` when status is unknown. */
export function highestAvailableLevel(status: KiStatus | null): KiLevel {
  if (status === null) return 'free';
  for (let i = KI_LEVELS.length - 1; i >= 0; i -= 1) {
    const candidate = KI_LEVELS[i];
    if (candidate !== undefined && isAvailable(candidate, status)) return candidate;
  }
  return 'free';
}

/**
 * The level a box should show: the person's remembered choice if the company
 * can use it now, otherwise the highest level the current membership supports.
 */
export function pickLevel(wanted: KiLevel | null, status: KiStatus | null): KiLevel {
  if (wanted !== null && isAvailable(wanted, status)) return wanted;
  return highestAvailableLevel(status);
}

/**
 * Whether the levels are shown.
 *
 * Shown whenever KI is on and a model is available, even when plans are not yet
 * sold on this installation: «Medium» and «Smart» appear disabled for companies
 * without an active plan or with 0 % quota left, so every KI surface presents
 * the same levels consistently.
 */
export function offersChoice(status: KiStatus | null): boolean {
  if (status === null) return false;
  return status.ki_enabled && status.model_available;
}

/** «85 %», whole percent clamped to 0..100 with Norwegian spacing. */
export function formatPercent(percent: number): string {
  const clamped = Math.max(0, Math.min(100, Math.round(percent)));
  return `${clamped} %`;
}

/** «25. desember» / "25 December", in Norway's time, for when a month ends. */
export function formatDay(iso: string | null): string {
  if (iso === null || iso.trim() === '') return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return new Intl.DateTimeFormat(currentLocale(), {
    day: 'numeric',
    month: 'long',
    timeZone: 'Europe/Oslo',
  }).format(date);
}

/** The line under the levels: what the company has, or what it would take. */
export interface LevelHint {
  text: string;
  link: { href: string; label: string };
}

const PLANS = '/planer/';
const LEVELS_ABOUT = '/ki/about/#nivaer';
const DEV_BACKEND = '/utvikler/#ki-backend';

export function levelHint(status: KiStatus | null): LevelHint | null {
  if (!offersChoice(status) || status === null) return null;
  const about = { href: LEVELS_ABOUT, label: 'Om KI-nivåene' };

  const custom = status.custom_backend ?? null;
  if (custom !== null && custom.enabled && custom.levels.length > 0) {
    const covered = formatLevelList(custom.levels);
    const source = custom.provider === 'loynd' ? 'din egen Løynd-nøkkel' : 'egen KI-backend';
    return {
      text: `Bruker ${source} for ${covered}.`,
      link: { href: DEV_BACKEND, label: 'Utviklerinnstillinger' },
    };
  }

  const sub = status.subscription;
  const weekly = status.weekly;
  if (sub !== null && weekly !== null) {
    const resetDay = formatDay(weekly.resets_at);
    if (weekly.remaining_percent <= 0) {
      return {
        text: `Ukekvoten i ${sub.plan_name} er brukt opp (0 % igjen). Nullstilles mandag ${resetDay}.`,
        link: status.can_manage_subscription ? { href: PLANS, label: 'Bytt plan' } : about,
      };
    }
    return {
      text: `${sub.plan_name}: ${formatPercent(weekly.remaining_percent)} igjen denne uken.`,
      link: about,
    };
  }

  const current = status.current;
  if (current === null) {
    return {
      text: 'Medium, Smart og Ultra krever en KI-plan.',
      link: { href: PLANS, label: 'Se KI-planene' },
    };
  }
  const until = formatDay(current.ends_at);
  if (weekly !== null && weekly.remaining_percent <= 0 && current.remaining_percent > 0) {
    const resetDay = formatDay(weekly.resets_at);
    return {
      text: `Ukekvoten i ${current.plan_name} er brukt opp (0 % igjen). Nullstilles mandag ${resetDay}.`,
      link: about,
    };
  }
  if (current.remaining_percent <= 0) {
    const next = status.upcoming[0];
    if (next !== undefined) {
      return {
        text: `Kvoten i ${current.plan_name} er brukt opp. Neste måned starter ${until}.`,
        link: about,
      };
    }
    return {
      text: `Kvoten i ${current.plan_name} er brukt opp til ${until}.`,
      link: status.plans_on_sale ? { href: PLANS, label: 'Velg en ny plan' } : about,
    };
  }
  if (weekly !== null) {
    return {
      text: `${current.plan_name}: ${formatPercent(weekly.remaining_percent)} igjen denne uken.`,
      link: about,
    };
  }
  return {
    text: `${current.plan_name}: ${formatPercent(current.remaining_percent)} igjen, til ${until}.`,
    link: about,
  };
}

/**
 * The box's text with what was read off a picture added at the end.
 */
export function withReadText(
  existing: string,
  read: string,
  maxLength: number | null,
): { text: string; cut: boolean } {
  const before = existing.trimEnd();
  const joined = before === '' ? read.trim() : `${before}\n\n${read.trim()}`;
  if (maxLength !== null && maxLength > 0 && joined.length > maxLength) {
    return { text: joined.slice(0, maxLength), cut: true };
  }
  return { text: joined, cut: false };
}

/** The level remembered in this browser, or null. Never throws. */
export function rememberedLevel(storage: Pick<Storage, 'getItem'> | null): KiLevel | null {
  try {
    const value = storage?.getItem(STORAGE_KEY) ?? null;
    return isKiLevel(value) ? value : null;
  } catch {
    return null;
  }
}

export function rememberLevel(storage: Pick<Storage, 'setItem'> | null, level: KiLevel): void {
  try {
    storage?.setItem(STORAGE_KEY, level);
  } catch {
    // Private window or blocked storage: the choice still holds for this page.
  }
}
