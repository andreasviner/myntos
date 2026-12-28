/** Which KI level a run on the Analyse page uses, and what that costs of the plan. */

import type { KiLevel, KiStatus } from './api';
import { t } from './i18n';
import { formatPercent, isAvailable, isKiLevel, KI_LEVEL_NAMES, KI_LEVELS } from './kiinput';

/** Said beside a start button, before anything is spent. Empty for free «Lite». */
export function costText(level: KiLevel, status: KiStatus | null): string {
  if (level === 'free') return '';
  const name = KI_LEVEL_NAMES[level];
  const custom = status?.custom_backend ?? null;
  if (custom !== null && custom.enabled && custom.levels.includes(level)) {
    return t(`${name} går på deres egen KI-tilkobling.`, `${name} runs on your own AI connection.`);
  }
  const left = status?.weekly?.remaining_percent;
  const spends = t(`${name} bruker av KI-planen.`, `${name} uses some of the AI plan.`);
  if (left === undefined) return spends;
  return `${spends} ${t(`Dere har ${formatPercent(left)} igjen denne uken.`, `You have ${Math.round(left)}% left this week.`)}`;
}

/**
 * What to read an uncertain document with next.
 *
 * `free` first when it has not been tried, since it costs nothing. Otherwise
 * the first level above the one that read it, or a plan when the company has
 * none that covers it. Null when nothing stronger is left.
 */
export function nextReading(readWith: string, status: KiStatus | null): KiLevel | 'plan' | null {
  if (!isKiLevel(readWith)) return 'free';
  const above = KI_LEVELS.slice(KI_LEVELS.indexOf(readWith) + 1);
  if (above.length === 0) return null;
  const next = above.find((level) => isAvailable(level, status));
  if (next !== undefined) return next;
  return status?.plans_on_sale === true ? 'plan' : null;
}
