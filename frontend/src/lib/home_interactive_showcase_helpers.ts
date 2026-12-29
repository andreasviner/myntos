/**
 * Shared types, scene metadata, and DOM/timing helpers for the public
 * homepage interactive showcase («Se Myntos i bruk.»).
 */

import { t } from './i18n';

export type SceneId =
  | 'ki'
  | 'kvitteringer'
  | 'mva'
  | 'faktura'
  | 'skattemelding'
  | 'lonn'
  | 'app';

export interface SceneConfig {
  id: SceneId;
  url: string;
  durationMs: number;
  caption: () => string;
}

export interface TypeSlowlyOptions {
  charDelay?: number;
  onInput?: () => void;
  focusTarget?: HTMLElement | null;
}

export interface ShowcaseCtx {
  reducedMotion: boolean;
  pdfBackdrop: HTMLElement | null;
  syncPdfLanguage: () => void;
  hideCursor: () => void;
  moveCursorTo: (
    targetEl: HTMLElement | null,
    signal: AbortSignal,
    offsetRatioX?: number,
    offsetRatioY?: number,
  ) => Promise<void>;
  clickAt: (targetEl: HTMLElement | null, signal: AbortSignal) => Promise<void>;
  typeSlowly: (
    inputEl: HTMLInputElement | HTMLTextAreaElement | null,
    text: string,
    signal: AbortSignal,
    options?: TypeSlowlyOptions,
  ) => Promise<void>;
}

export interface SceneRunner {
  resetStatic: (step?: string | null) => void;
  run: (signal: AbortSignal) => Promise<void>;
}

export const SCENES: readonly SceneConfig[] = [
  {
    id: 'ki',
    url: 'myntos.no/ki/',
    durationMs: 22000,
    caption: () =>
      t(
        'La KI gjøre hele regnskapet for deg. Bare skriv hva du trenger hjelp til.',
        'Let AI handle your entire books for you. Just write what you need help with.',
      ),
  },
  {
    id: 'kvitteringer',
    url: 'myntos.no/kontantstrom/',
    durationMs: 13600,
    caption: () =>
      t(
        'Slipp kvitteringer og fakturaer rett inn, så foreslår KI konto og mva.',
        'Drop receipts and invoices straight in, and AI suggests the account and VAT.',
      ),
  },
  {
    id: 'mva',
    url: 'myntos.no/mva/',
    durationMs: 11800,
    caption: () =>
      t(
        'Automatisk avstemt mva-melding som sendes rett til Altinn for 0 kr.',
        'Automatically reconciled VAT returns filed straight to Altinn for NOK 0.',
      ),
  },
  {
    id: 'faktura',
    url: 'myntos.no/faktura/',
    durationMs: 21400,
    caption: () =>
      t(
        'Gratis faktura og e-faktura over EHF eller e-post, rett fra tekst.',
        'Free invoices and e-invoices over EHF or email, straight from plain text.',
      ),
  },
  {
    id: 'skattemelding',
    url: 'myntos.no/skattemelding/',
    durationMs: 12600,
    caption: () =>
      t(
        'Kontrollert automatisk hos Skatteetaten før du leverer med ett klikk.',
        'Checked automatically with Skatteetaten before you file in one click.',
      ),
  },
  {
    id: 'lonn',
    url: 'myntos.no/lonn/',
    durationMs: 12600,
    caption: () =>
      t(
        'Kjør lønn med automatisk skattetrekk, lønnsslipper og A-melding for 0 kr.',
        'Run payroll with automatic tax withholding, payslips, and A-melding for NOK 0.',
      ),
  },
  {
    id: 'app',
    url: 'myntos.no/app/',
    durationMs: 19200,
    caption: () =>
      t(
        'Skann bilag med kameraet, før timer og følg frister i Myntos-appen.',
        'Scan receipts with your camera, log hours, and track deadlines in the Myntos app.',
      ),
  },
];

export function isSceneId(value: string | undefined | null): value is SceneId {
  return SCENES.some((scene) => scene.id === value);
}

export function byId<T extends HTMLElement>(id: string): T | null {
  return document.getElementById(id) as T | null;
}

export function parseNbNumber(raw: string | null | undefined): number {
  if (!raw) return 0;
  const cleaned = raw
    .replace(/\s+/g, '')
    .replace(',', '.')
    .replace(/[^0-9.-]/g, '');
  const value = Number.parseFloat(cleaned);
  return Number.isFinite(value) && value >= 0 ? value : 0;
}

export function formatKr(value: number): string {
  const fixed = (Math.round(value * 100) / 100).toFixed(2);
  const [intPart = '0', decPart = '00'] = fixed.split('.');
  const grouped = intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  return `${grouped},${decPart} kr`;
}

export function wait(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException('Aborted', 'AbortError'));
      return;
    }
    const timer = window.setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    function onAbort(): void {
      window.clearTimeout(timer);
      reject(new DOMException('Aborted', 'AbortError'));
    }
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

export function animateScrollTop(
  el: HTMLElement | null,
  targetTop: number,
  durationMs: number,
  signal: AbortSignal,
  reducedMotion: boolean,
): Promise<void> {
  if (el === null || reducedMotion || durationMs <= 0) {
    if (el !== null) el.scrollTop = targetTop;
    return Promise.resolve();
  }
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException('Aborted', 'AbortError'));
      return;
    }
    const startTop = el.scrollTop;
    const delta = targetTop - startTop;
    const startTime = performance.now();
    let rafId = 0;

    function onAbort(): void {
      window.cancelAnimationFrame(rafId);
      reject(new DOMException('Aborted', 'AbortError'));
    }
    signal.addEventListener('abort', onAbort, { once: true });

    function tick(now: number): void {
      if (signal.aborted) return;
      const ratio = Math.max(0, Math.min(1, (now - startTime) / durationMs));
      const eased = ratio < 0.5 ? 2 * ratio * ratio : 1 - Math.pow(-2 * ratio + 2, 2) / 2;
      if (el !== null) el.scrollTop = Math.round(startTop + delta * eased);
      if (ratio < 1) {
        rafId = window.requestAnimationFrame(tick);
      } else {
        signal.removeEventListener('abort', onAbort);
        resolve();
      }
    }
    rafId = window.requestAnimationFrame(tick);
  });
}
