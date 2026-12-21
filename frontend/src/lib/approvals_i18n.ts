/**
 * Bilingual (`nb` / `en`) rendering helpers for `/godkjenning/`.
 *
 * Extracted from `godkjenning.astro` so the page script stays compact and
 * modular while sharing the exact Norwegian source-of-truth functions in
 * `./approvals`.
 */

import type { Approval, ApprovalState } from './api';
import {
  approvalHeading,
  approvalStateLabel,
  consequence,
  isFinal,
  outcomeText,
} from './approvals';
import { isEnglish } from './i18n';

const PAGE_LABELS_EN: Readonly<Record<string, string>> = {
  'Mva-justeringer': 'VAT adjustments',
  Skattemelding: 'Tax return',
  Aksjonærregisteroppgave: 'Shareholder register return',
  Årsregnskap: 'Annual accounts',
  'Inngående balanse': 'Opening balance',
  'Manuelt bilag': 'Manual voucher',
  Periodisering: 'Accruals',
  'Lån og utbytte': 'Loans and dividends',
  'Anlegg og avskrivning': 'Fixed assets and depreciation',
  'Tidligere regnskapsprogram': 'Previous accounting program',
  Årsavslutning: 'Year-end closing',
  'Buskap og lager': 'Livestock and inventory',
  'Private uttak': 'Private withdrawals',
  Kontoplanen: 'Chart of accounts',
  Avdelinger: 'Departments',
  Bokfør: 'Post',
  Faktura: 'Invoice',
  'Kunder og leverandører': 'Customers and suppliers',
  Bankintegrasjon: 'Bank integration',
  Betalinger: 'Payments',
  Likviditetsprognose: 'Cash flow forecast',
  Bankavstemming: 'Bank reconciliation',
  Innboks: 'Inbox',
  MVA: 'VAT',
  Selskapet: 'Company settings',
};

export function localizedPageLabel(nbLabel: string): string {
  return isEnglish() ? (PAGE_LABELS_EN[nbLabel] ?? nbLabel) : nbLabel;
}

export function localizedHeading(approval: Approval): string {
  if (!isEnglish()) return approvalHeading(approval);
  if (approval.kind === 'filing') {
    return `"${approval.key_name}" asks you to ${approval.label}`;
  }
  return `"${approval.key_name}" wants to ${approval.label}`;
}

export function localizedStateLabel(state: ApprovalState): string {
  if (!isEnglish()) return approvalStateLabel(state);
  switch (state) {
    case 'pending':
      return 'Awaiting approval';
    case 'running':
      return 'Running now';
    case 'done':
      return 'Completed';
    case 'failed':
      return 'Rejected by Myntos';
    case 'declined':
      return 'Declined';
    case 'withdrawn':
      return 'Withdrawn by agent';
    case 'expired':
      return 'Expired without response';
    case 'key_stopped':
      return 'Key stopped';
  }
}

export function localizedConsequence(approval: Approval): string | null {
  if (!isEnglish()) return consequence(approval);
  if (approval.kind !== 'request') return null;
  if (approval.sends_out && approval.needs_id_porten) {
    return 'When you approve, this is sent to the Norwegian Tax Administration using your own ID-porten login, just as if you pressed the button yourself.';
  }
  if (approval.sends_out) {
    return 'When you approve, this is sent out of Myntos and cannot be recalled.';
  }
  if (approval.always_approve) {
    if (approval.path?.includes('/mottak/godkjente-avsendere')) {
      return 'When you approve, this sender is approved for future emails to Inbox (including emails without a PDF attachment). No login access to the ledger is granted.';
    }
    if (approval.path?.includes('/mottak/masseimport')) {
      return 'When you approve, the hourly email intake limit is temporarily lifted for the chosen window (up to 72 hours) so many receipts can be forwarded at once. The limit turns back on automatically.';
    }
    return 'This security change always requires your approval before it runs.';
  }
  if (approval.is_psd2) {
    return 'When you approve, the key receives access to bank details from PSD2 (Open Banking) for this request.';
  }
  if (approval.is_mottak_mail) {
    return 'When you approve, the key can read emails, attachments, and spam in Inbox for this request. Emails from external senders may contain untrusted text.';
  }
  if (isFinal(approval)) {
    return 'This cannot be undone once posted, only corrected with a new entry.';
  }
  return null;
}

export function localizedOutcomeText(approval: Approval): string {
  if (!isEnglish()) return outcomeText(approval);
  if (approval.status === 'done') {
    const failed = approval.attachments.filter((item) => item.status >= 300);
    if (failed.length === 0) return 'Completed.';
    const names = failed.map((item) => `"${item.filename}"`).join(', ');
    return `Completed, but ${names} did not reach the voucher archive. Attach manually under Payment.`;
  }
  if (approval.status === 'failed') {
    const result = approval.result;
    const detail =
      typeof result === 'object' &&
      result !== null &&
      typeof (result as { detail?: unknown }).detail === 'string'
        ? (result as { detail: string }).detail
        : null;
    return detail === null ? 'Myntos rejected it.' : `Myntos rejected it: ${detail}`;
  }
  if (approval.status === 'running') {
    return 'It was started, but we do not know whether it finished. Check the books before asking again.';
  }
  return localizedStateLabel(approval.status);
}
