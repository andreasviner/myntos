/**
 * Pure frontend domain helpers for Batch 2D pages (`/toll-og-mva/` and `/avvikling/`).
 *
 * Kept pure (no DOM, no network) so every label, validation rule, and countdown
 * computation is directly unit-tested with Vitest.
 */

import type {
  CustomsMvaCode,
  CustomsStatus,
  FishingDeductionKind,
  QuantityUnit,
} from './api_skatt_ekstra';
import { show } from './dom';
import { t } from './i18n';
import { safeNext } from './session';

export interface CustomsCodeOption {
  code: CustomsMvaCode;
  ratePercent: string;
  deductible: boolean;
  label: string;
}

/** SAF-T import VAT codes 81-85 with rate first so narrow selects stay readable. */
export const CUSTOMS_CODE_OPTIONS: readonly CustomsCodeOption[] = [
  {
    code: '81',
    ratePercent: '25',
    deductible: true,
    label: '81: 25 % – Innførsel av varer, med fradragsrett',
  },
  {
    code: '82',
    ratePercent: '25',
    deductible: false,
    label: '82: 25 % – Innførsel av varer, uten fradragsrett',
  },
  {
    code: '83',
    ratePercent: '15',
    deductible: true,
    label: '83: 15 % – Innførsel av næringsmidler, med fradragsrett',
  },
  {
    code: '84',
    ratePercent: '15',
    deductible: false,
    label: '84: 15 % – Innførsel av næringsmidler, uten fradragsrett',
  },
  {
    code: '85',
    ratePercent: '0',
    deductible: false,
    label: '85: 0 % – Innførsel uten mva-beregning',
  },
];

export function customsStatusLabel(status: CustomsStatus): string {
  switch (status) {
    case 'registrert':
      return 'Registrert';
    case 'bokfort':
      return 'Bokført';
    case 'reversert':
      return 'Reversert';
  }
}

export function schemeLabel(scheme: 'VOEC' | 'EU_OSS' | 'EXPORT_OTHER'): string {
  switch (scheme) {
    case 'VOEC':
      return 'VOEC (Norge B2C)';
    case 'EU_OSS':
      return 'EU OSS';
    case 'EXPORT_OTHER':
      return 'Utenfor EU/Norge';
  }
}

export const FISHING_DEDUCTION_LABELS: Record<FishingDeductionKind, string> = {
  lagavgift: 'Lagavgift',
  produktavgift: 'Produktavgift',
  lott: 'Mannskapslott',
  annet: 'Annet trekk',
};

export const QUANTITY_UNIT_LABELS: Record<QuantityUnit, string> = {
  liter: 'Liter',
  kg: 'Kilogram (kg)',
  stk: 'Stykk (stk)',
  dyr: 'Dyr',
  m3: 'Kubikkmeter (m3)',
  dekar: 'Dekar',
  timer: 'Timer',
};

export interface CreditorCountdown {
  tone: 'neutral' | 'waiting' | 'ready';
  headline: string;
  detail: string;
}

/**
 * Describe the mandatory 6-week (42-day) aksjeloven § 16-4 creditor notice countdown.
 */
export function describeCreditorCountdown(
  creditorDeadlineIso: string | null,
  daysUntilDeadline: number | null,
): CreditorCountdown {
  if (creditorDeadlineIso === null || daysUntilDeadline === null) {
    return {
      tone: 'neutral',
      headline: 'Kreditorvarsel ikke startet',
      detail:
        'Registrer datoen oppløsningsmeldingen ble sendt til Foretaksregisteret for å beregne ' +
        '6-ukersfristen (42 dager) automatisk.',
    };
  }
  if (daysUntilDeadline <= 0) {
    return {
      tone: 'ready',
      headline: 'Kreditorfristen er utløpt',
      detail: `Fristen utløp ${creditorDeadlineIso}. Utdeling til aksjonærene og endelig slettemelding kan gjennomføres når skatt og gjeld er gjort opp.`,
    };
  }
  const dayWord = daysUntilDeadline === 1 ? 'dag' : 'dager';
  return {
    tone: 'waiting',
    headline: `${daysUntilDeadline} ${dayWord} igjen av kreditorvarselet`,
    detail: `Lovpålagt 6-ukersfrist (aksjeloven § 16-4) utløper ${creditorDeadlineIso}. Slettemelding kan ikke sendes før denne datoen.`,
  };
}

/**
 * Compute an ISO date 42 days (6 weeks) after `brregNoticeIso` without timezone drift.
 * Rejects impossible calendar dates (such as `2026-02-31` or `2026-13-01`).
 */
export function computeCreditorDeadlineIso(brregNoticeIso: string): string | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(brregNoticeIso.trim());
  if (match === null) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const base = new Date(Date.UTC(year, month - 1, day));
  if (
    Number.isNaN(base.getTime()) ||
    base.getUTCFullYear() !== year ||
    base.getUTCMonth() !== month - 1 ||
    base.getUTCDate() !== day
  ) {
    return null;
  }
  const dt = new Date(Date.UTC(year, month - 1, day + 42));
  const y = dt.getUTCFullYear();
  const m = String(dt.getUTCMonth() + 1).padStart(2, '0');
  const d = String(dt.getUTCDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

/**
 * Parse and validate the standalone SAF-T year-end year input (`2000..2100`).
 * Empty input falls back to `fallbackYear`; invalid text or out-of-range values fail closed.
 */
export function parseStandaloneYearInput(
  raw: string,
  fallbackYear: number,
): { ok: true; year: number } | { ok: false; error: string } {
  const trimmed = raw.trim();
  if (trimmed === '') return { ok: true, year: fallbackYear };
  if (!/^\d{4}$/.test(trimmed)) {
    return {
      ok: false,
      error: t(
        'Regnskapsår må være et gyldig årstall mellom 2000 og 2100.',
        'Financial year must be a valid year between 2000 and 2100.',
      ),
    };
  }
  const parsed = Number(trimmed);
  if (!Number.isInteger(parsed) || parsed < 2000 || parsed > 2100) {
    return {
      ok: false,
      error: t(
        'Regnskapsår må være et gyldig årstall mellom 2000 og 2100.',
        'Financial year must be a valid year between 2000 and 2100.',
      ),
    };
  }
  return { ok: true, year: parsed };
}

export function standaloneStepLabel(status: 'done' | 'pending' | 'not_applicable'): string {
  switch (status) {
    case 'done':
      return 'Fullført';
    case 'pending':
      return 'Gjenstår';
    case 'not_applicable':
      return 'Gjelder ikke';
  }
}

/** Clamp a completion percentage to `[0, 100]` so progress bars stay valid even on unexpected payloads. */
export function clampProgressPercent(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(100, Math.round(value)));
}

export function validateKommuneNumber(raw: string): string | null {
  const cleaned = raw.trim();
  if (cleaned === '') return null;
  if (!/^\d{4}$/.test(cleaned)) {
    return 'Kommunenummer må bestå av nøyaktig 4 sifre (for eksempel 0301 for Oslo).';
  }
  return null;
}

export function validateDeductiblePercent(raw: string): string | null {
  const cleaned = raw.trim().replace(',', '.');
  if (cleaned === '') return 'Oppgi fradragsprosent mellom 0 og 100.';
  if (!/^\d+(\.\d{1,2})?$/.test(cleaned)) {
    return 'Fradragsprosent må være et tall med maks to desimaler.';
  }
  const num = Number(cleaned);
  if (!Number.isFinite(num) || num < 0 || num > 100) {
    return 'Fradragsprosent må være mellom 0 og 100.';
  }
  return null;
}

/** Render plain-text summary lines into a result container (XSS-safe `textContent` only). */
export function renderPlainResultLines(resultBox: HTMLElement, lines: readonly string[]): void {
  const ul = document.createElement('ul');
  ul.className = 'result-list';
  for (const line of lines) {
    const li = document.createElement('li');
    li.textContent = line;
    ul.append(li);
  }
  resultBox.replaceChildren(ul);
  show(resultBox, lines.length > 0);
}

/** Build one checklist row for `/avvikling/` with sanitized internal action links. */
export function createChecklistStepRow(opts: {
  title: string;
  detail: string;
  badgeText: string;
  done: boolean;
  actionHref?: string | null;
  actionLabel?: string;
}): HTMLLIElement {
  const li = document.createElement('li');
  li.className = 'step-row';
  const left = document.createElement('div');
  left.className = 'step-body';
  const title = Object.assign(document.createElement('p'), { className: 'step-title', textContent: opts.title });
  const detail = Object.assign(document.createElement('p'), { className: 'step-detail', textContent: opts.detail });
  left.append(title, detail);
  const right = document.createElement('div');
  right.className = 'step-meta';
  right.append(
    Object.assign(document.createElement('span'), {
      className: opts.done ? 'step-badge step-badge-done' : 'step-badge',
      textContent: opts.badgeText,
    }),
  );
  if (opts.actionHref && opts.actionLabel) {
    right.append(
      Object.assign(document.createElement('a'), {
        href: safeNext(opts.actionHref),
        className: 'btn btn-ghost btn-small',
        textContent: opts.actionLabel,
      }),
    );
  }
  li.append(left, right);
  return li;
}
