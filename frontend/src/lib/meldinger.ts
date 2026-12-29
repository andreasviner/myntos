/**
 * Pure presentation helpers for `/meldinger/` (Altinn Dialogporten and
 * Skatteetaten Krav og betalinger).
 *
 * Lives in `lib/` so Vitest covers every status mapping, exact decimal sum
 * (via integer ore BigInt arithmetic, never floating point), and external URL
 * safety check. All text returned by Altinn and Skatteetaten is untrusted
 * third-party data and is rendered strictly via `textContent`.
 */

import { formatOreBigInt } from './amount';
import type { DialogSummary, KravItem, KravMangel, KravOgBetalinger } from './api';
import { kontonummer } from './format';
import { safeExternalHttpsUrl } from './links';

export type DialogTone = 'attention' | 'unread' | 'done' | 'neutral';
export type KravTone = 'over' | 'open' | 'done';

const DIALOG_STATUS_LABELS: Record<string, string> = {
  New: 'Ny',
  RequiresAttention: 'Krever handling',
  InProgress: 'Pågår',
  Awaiting: 'Venter',
  Sent: 'Sendt',
  Completed: 'Fullført',
  Draft: 'Utkast',
  NotApplicable: 'Informasjon',
};

/** Bokmal label for an Altinn Dialogporten dialog status. */
export function dialogStatusLabel(status: string): string {
  return Object.hasOwn(DIALOG_STATUS_LABELS, status) ? DIALOG_STATUS_LABELS[status] : status;
}

/** Visual badge tone for a dialog row. */
export function dialogStatusTone(status: string, isUnread: boolean): DialogTone {
  if (status === 'RequiresAttention') return 'attention';
  if (isUnread || status === 'New') return 'unread';
  if (status === 'Completed' || status === 'Sent') return 'done';
  return 'neutral';
}

/** Count how many dialogs in a listing carry unread or unopened content. */
export function unreadCount(items: readonly DialogSummary[]): number {
  return items.filter((item) => item.is_unread || item.has_unopened_content).length;
}

/** Short Bokmal service label derived from a Dialogporten `serviceResource` URN. */
export function formatDialogResource(serviceResource: string): string {
  const low = serviceResource.toLowerCase();
  if (low.includes('skattemelding')) return 'Skattemelding';
  if (low.includes('mva-melding') || low.includes('mvamelding')) return 'Mva-melding';
  if (low.includes('aksjonaerregister') || low.includes('1086')) return 'Aksjonærregisteroppgave';
  if (low.includes('aarsregnskap')) return 'Årsregnskap';
  if (low.includes('skatteoppgjor') || low.includes('skatteoppgjoer')) return 'Skatteoppgjør';
  if (low.includes('amelding') || low.includes('a-melding')) return 'A-melding';
  if (low.includes('krav')) return 'Krav og betalinger';
  if (low.includes('frist')) return 'Frister';
  const stripped = serviceResource.replace(/^urn:altinn:resource:/i, '').trim();
  return stripped || 'Altinn-tjeneste';
}

/**
 * Parse a decimal string (`"1250.50"`, `"-42.10"`) to integer ore using BigInt
 * so monetary sums never pass through IEEE-754 floating point.
 */
export function parseOre(amount: string): bigint {
  const trimmed = amount.trim();
  if (!trimmed) return 0n;
  const negative = trimmed.startsWith('-');
  const unsigned = negative || trimmed.startsWith('+') ? trimmed.slice(1) : trimmed;
  const parts = unsigned.split('.');
  if (parts.length > 2) return 0n;
  const [wholeRaw = '0', fracRaw = ''] = parts;
  if (!/^\d+$/.test(wholeRaw) || (fracRaw !== '' && !/^\d+$/.test(fracRaw))) {
    return 0n;
  }
  const fracPadded = `${fracRaw}00`.slice(0, 2);
  const ore = BigInt(wholeRaw) * 100n + BigInt(fracPadded);
  return negative && ore !== 0n ? -ore : ore;
}

/** Format integer ore back into a two-decimal string (`"1250.50"`). */
export function formatOreAsDecimal(ore: bigint): string {
  return formatOreBigInt(ore);
}

/** Exact sum of decimal amount strings without floating point. */
export function sumDecimalStrings(amounts: readonly string[]): string {
  let total = 0n;
  for (const amount of amounts) {
    total += parseOre(amount);
  }
  return formatOreAsDecimal(total);
}

/** Total open amount for one Skatteetaten claim (principal + interest + fees). */
export function kravTotalAmount(krav: KravItem): string {
  return sumDecimalStrings([krav.gjenstaaende_belop, krav.renter_belop, krav.gebyr_belop]);
}

/** Whether a decimal string represents an amount strictly greater than zero. */
export function isPositiveAmount(amount: string): boolean {
  return parseOre(amount) > 0n;
}

function hasUnpaidKravBalance(krav: KravItem): boolean {
  return (
    parseOre(krav.gjenstaaende_belop) > 0n ||
    parseOre(krav.renter_belop) > 0n ||
    parseOre(krav.gebyr_belop) > 0n
  );
}

/** Whether a claim is past its due date and still carries an unpaid balance. */
export function isKravOverdue(krav: KravItem, todayIso: string): boolean {
  if (krav.status === 'forfalt') return true;
  if (krav.forfallsdato === null) return false;
  return hasUnpaidKravBalance(krav) && krav.forfallsdato < todayIso;
}

/** Bokmal status badge text for a Skatteetaten claim. */
export function kravStatusLabel(krav: KravItem, todayIso: string): string {
  if (!hasUnpaidKravBalance(krav)) {
    return 'Betalt';
  }
  if (isKravOverdue(krav, todayIso)) return 'Forfalt';
  if (krav.status === 'delvis_betalt') return 'Delvis betalt';
  return 'Åpent';
}

/** Visual badge tone for a Skatteetaten claim. */
export function kravStatusTone(krav: KravItem, todayIso: string): KravTone {
  if (!hasUnpaidKravBalance(krav)) {
    return 'done';
  }
  if (isKravOverdue(krav, todayIso)) return 'over';
  return 'open';
}

/** Whether Skatteetaten's answer was read in full for every one of these parts. */
export function isComplete(
  data: Pick<KravOgBetalinger, 'mangler'>,
  parts: readonly KravMangel['omraade'][],
): boolean {
  return !(data.mangler ?? []).some((item) => parts.includes(item.omraade));
}

/**
 * Which cash flow type books the payment of a claim. The description follows the
 * page's language, so the words are matched in both.
 */
export function inferCashFlowTypeForKrav(item: Pick<KravItem, 'kravtype' | 'beskrivelse'>): string {
  const text = `${item.kravtype} ${item.beskrivelse}`.toLowerCase();
  if (/mva|merverdiavgift|value added tax|\bvat\b/.test(text)) return 'mva_oppgjor';
  if (/forskuddstrekk|skattetrekk|withholding|tax deduction/.test(text)) return 'forskuddstrekk';
  if (/arbeidsgiveravgift|\baga\b|national insurance/.test(text)) {
    return 'arbeidsgiveravgift_oppgjor';
  }
  if (/forskuddsskatt|advance tax/.test(text)) return 'forskuddsskatt';
  return 'skatt_oppgjor';
}

/** Format an account number for display or return empty string when absent. */
export function formatAccountNumber(account: string | null): string {
  if (account === null || !account.trim()) return '';
  return kontonummer(account);
}

/** Defense-in-depth client check: only allow `https://` links from external APIs. */
export function isSafeExternalUrl(url: string | null): boolean {
  return safeExternalHttpsUrl(url) !== null;
}
