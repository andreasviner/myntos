/**
 * Client-side helpers for the guided company setup checklist («Oppsett») and
 * its red notification counter in the right-side company menu.
 *
 * The server decides which steps are still open (`Company.setup_pending_steps`
 * and `GET /api/v1/companies/{id}/oppsett`). Optional per-step dismissals are
 * stored per company id in `localStorage` so skipping an optional step (such as
 * Altinn systembruker or Bankintegrasjon) clears the red badge on this browser
 * without hiding newly unlocked steps later (e.g. when the company upgrades to
 * a paid tier and `bankintegrasjon` appears).
 */

import type { Company, CompanySetupStep } from './api';
import { t } from './i18n';

const DISMISSED_KEY_PREFIX = 'myntos.setup-dismissed.';

function storage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function dismissedKey(companyId: number): string {
  return `${DISMISSED_KEY_PREFIX}${companyId}`;
}

/** Step codes the user chose to hide from the company-menu setup badge for `companyId`. */
export function readDismissedSetupSteps(companyId: number): Set<string> {
  const store = storage();
  if (store === null) return new Set();
  try {
    const raw = store.getItem(dismissedKey(companyId));
    if (!raw) return new Set();
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set();
    return new Set(parsed.filter((item): item is string => typeof item === 'string' && item !== ''));
  } catch {
    return new Set();
  }
}

function writeDismissedSetupSteps(companyId: number, codes: ReadonlySet<string>): void {
  const store = storage();
  if (store === null) return;
  try {
    if (codes.size === 0) {
      store.removeItem(dismissedKey(companyId));
    } else {
      store.setItem(dismissedKey(companyId), JSON.stringify([...codes].sort()));
    }
  } catch {
    // Locked-down or full storage must not break setup controls.
  }
}

/** Hide one optional setup step from the company-menu badge for `companyId`. */
export function dismissSetupStep(companyId: number, code: string): Set<string> {
  const next = readDismissedSetupSteps(companyId);
  if (code.trim() !== '') next.add(code.trim());
  writeDismissedSetupSteps(companyId, next);
  return next;
}

/** Restore a previously skipped setup step into the company-menu badge for `companyId`. */
export function restoreSetupStep(companyId: number, code: string): Set<string> {
  const next = readDismissedSetupSteps(companyId);
  next.delete(code.trim());
  writeDismissedSetupSteps(companyId, next);
  return next;
}

/** Pending setup step codes that should drive the company-menu red counter right now. */
export function visiblePendingSetupSteps(
  company: Pick<Company, 'id' | 'setup_pending_steps'> | undefined,
): string[] {
  if (company === undefined || !Array.isArray(company.setup_pending_steps)) return [];
  const dismissed = readDismissedSetupSteps(company.id);
  return company.setup_pending_steps.filter((code) => !dismissed.has(code));
}

/** Count pill beside «Oppsett» in the menu. Empty at 0 so the badge hides. */
export function setupBadge(count: number): string {
  if (!Number.isFinite(count) || count <= 0) return '';
  const whole = Math.floor(count);
  return whole > 99 ? '99+' : String(whole);
}

/** Accessible label / tooltip for the «Oppsett» count badge. */
export function setupBadgeTitle(steps: readonly string[]): string {
  const count = steps.length;
  if (count <= 0) return '';
  const includesBank = steps.includes('bankintegrasjon');
  if (count === 1 && includesBank) {
    return t(
      '1 oppsettpunkt gjenstår: Bankintegrasjon er klar til oppsett',
      '1 setup step left: Bank integration is ready to set up',
    );
  }
  if (count === 1) {
    return t('1 oppsettpunkt gjenstår for selskapet', '1 setup step left for the company');
  }
  if (includesBank) {
    return t(
      `${count} oppsettpunkter gjenstår for selskapet (inkludert bankintegrasjon)`,
      `${count} setup steps left for the company (including bank integration)`,
    );
  }
  return t(
    `${count} oppsettpunkter gjenstår for selskapet`,
    `${count} setup steps left for the company`,
  );
}

/**
 * Order setup steps for `/organisasjon/#oppsett`: active incomplete steps lead
 * so the next action is immediately visible above the fold, skipped steps come
 * next, completed steps sit below, and locked paid-tier steps sit calmly at
 * the bottom.
 */
export function orderSetupSteps(
  steps: readonly CompanySetupStep[],
  dismissed: ReadonlySet<string>,
): CompanySetupStep[] {
  const rank = (step: CompanySetupStep): number => {
    if (step.status === 'krever_plan') return 3;
    if (step.completed) return 2;
    if (dismissed.has(step.code)) return 1;
    return 0;
  };
  return [...steps].sort((a, b) => rank(a) - rank(b));
}
