/**
 * Shared localized label/badge builders, pure account/filename validation
 * helpers, and legacy bank-redirect URL handling for `/betalinger/`.
 */

import { ApiError } from '../api';
import type {
  BalanceCheckStatus,
  OcrItemMatchStatus,
  PaymentBatchKind,
  PaymentBatchStatus,
  PaymentItemKind,
  PaymentItemStatus,
} from '../api_bank_payments';
import {
  batchItemStatusBadge,
  batchKindLabel,
  batchStatusBadge,
  isValidIban,
  isValidNorwegianAccount,
  itemKindLabel,
  ocrMatchBadge,
  reconciliationBadge,
  type StatusBadge,
} from '../bank_payments';
import { isEnglish, t } from '../i18n';

export function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export function localizedBatchKindLabel(kind: PaymentBatchKind): string {
  if (!isEnglish()) return batchKindLabel(kind);
  const map: Record<PaymentBatchKind, string> = {
    leverandor: 'Supplier invoices',
    lonn: 'Payroll and withholding tax',
    skatt_mva: 'Tax and VAT',
    blandet: 'Mixed batch',
  };
  return map[kind] ?? batchKindLabel(kind);
}

export function localizedItemKindLabel(kind: PaymentItemKind): string {
  if (!isEnglish()) return itemKindLabel(kind);
  const map: Record<PaymentItemKind, string> = {
    leverandorfaktura: 'Supplier invoice',
    nettolonn: 'Net pay',
    forskuddstrekk: 'Withholding tax (Skatteetaten)',
    mva: 'VAT',
    skatt: 'Tax',
    manuell: 'Manual payment',
  };
  return map[kind] ?? itemKindLabel(kind);
}

export function localizedBatchStatusBadge(status: PaymentBatchStatus): StatusBadge {
  const base = batchStatusBadge(status);
  if (!isEnglish()) return base;
  const map: Record<PaymentBatchStatus, string> = {
    utkast: 'Draft',
    godkjent: 'Approved',
    eksportert: 'Exported (pain.001)',
    sendt: 'Sent to bank',
    betalt: 'Paid',
    delvis_betalt: 'Partially paid',
    avvist: 'Rejected by bank',
  };
  return { label: map[status] ?? base.label, tone: base.tone };
}

export function localizedBatchItemStatusBadge(status: PaymentItemStatus): StatusBadge {
  const base = batchItemStatusBadge(status);
  if (!isEnglish()) return base;
  const map: Record<PaymentItemStatus, string> = {
    venter: 'Pending',
    akseptert: 'Accepted',
    betalt: 'Paid',
    avvist: 'Rejected',
  };
  return { label: map[status] ?? base.label, tone: base.tone };
}

export function localizedOcrMatchBadge(status: OcrItemMatchStatus): StatusBadge {
  const base = ocrMatchBadge(status);
  if (!isEnglish()) return base;
  const map: Record<OcrItemMatchStatus, string> = {
    treff: 'Matched invoice',
    overbetaling: 'Overpayment',
    allerede_betalt: 'Already paid',
    ukjent_kid: 'Unknown KID',
    utgaende: 'Outgoing / return',
    bokfort: 'Posted',
  };
  return { label: map[status] ?? base.label, tone: base.tone };
}

export function localizedReconciliationBadge(status: BalanceCheckStatus): StatusBadge {
  const base = reconciliationBadge(status);
  if (!isEnglish()) return base;
  const map: Record<BalanceCheckStatus, string> = {
    avstemt: 'Reconciled',
    avvik: 'Discrepancy',
    mangler_utskrift: 'Missing statement',
  };
  return { label: map[status] ?? base.label, tone: base.tone };
}

export function localizedApprovalReason(reason: string): string {
  if (!isEnglish()) return reason;
  if (reason === 'Bare Administrator eller Eier kan godkjenne betalingsbunter.') {
    return 'Only an Administrator or Owner can approve payment batches.';
  }
  if (reason === 'To-personers godkjenning krever at en annen kollega godkjenner bunten.') {
    return 'Two-person approval requires a different colleague to approve this batch.';
  }
  return reason;
}

export function localizedDirection(direction: string): string {
  if (direction === 'inn') return t('inn', 'in');
  if (direction === 'ut') return t('ut', 'out');
  return direction;
}

export function buildTableHead(
  columns: Array<{ label: string; numeric?: boolean }>,
): HTMLTableSectionElement {
  const thead = document.createElement('thead');
  const tr = document.createElement('tr');
  for (const col of columns) {
    const th = document.createElement('th');
    th.scope = 'col';
    if (col.numeric) th.className = 'num';
    th.textContent = col.label;
    tr.append(th);
  }
  thead.append(tr);
  return thead;
}

export function makeBadge(label: string, tone: 'ok' | 'warn' | 'error' | 'neutral'): HTMLSpanElement {
  const span = document.createElement('span');
  span.className = `pill pill-${tone}`;
  span.textContent = label;
  return span;
}

/**
 * Advisory client-side validation for domestic 11-digit Norwegian accounts,
 * Norwegian IBANs (`NO` + 2 mod-97 check digits + 11 mod-11 BBAN digits), and
 * international IBANs. Returns a localized error string or `null` when valid.
 */
export function validatePaymentAccountInput(rawAccount: string, rawCountry: string): string | null {
  const compact = rawAccount.trim().replace(/[\s.-]+/g, '').toUpperCase();
  const country = (rawCountry || 'NO').trim().toUpperCase();
  if (!compact) return null;

  if (compact.startsWith('NO')) {
    if (!isValidIban(compact)) {
      return t(
        'IBAN-nummeret har ugyldig format eller kontrollsiffer (mod-97).',
        'The IBAN has an invalid format or check digit (mod-97).',
      );
    }
    if (!isValidNorwegianAccount(compact)) {
      return t(
        'Kontonummeret har ugyldig mod-11 kontrollsiffer.',
        'The account number has an invalid mod-11 check digit.',
      );
    }
    return null;
  }

  if (/^\d+$/.test(compact) && country === 'NO') {
    if (compact.length !== 11) {
      return t(
        'Kontonummeret må være 11 siffer (eller gyldig IBAN).',
        'The account number must be 11 digits (or a valid IBAN).',
      );
    }
    if (!isValidNorwegianAccount(compact)) {
      return t(
        'Kontonummeret har ugyldig mod-11 kontrollsiffer.',
        'The account number has an invalid mod-11 check digit.',
      );
    }
    return null;
  }

  if (/^[A-Z]{2}/.test(compact) && !isValidIban(compact)) {
    return t(
      'IBAN-nummeret har ugyldig format eller kontrollsiffer (mod-97).',
      'The IBAN has an invalid format or check digit (mod-97).',
    );
  }

  return null;
}

/** Build a sanitized download filename for an ISO 20022 `pain.001` XML file. */
export function safePain001Filename(batchReference: string): string {
  const cleaned = batchReference
    .trim()
    .replace(/[^A-Za-z0-9._-]+/g, '-')
    .replace(/\.{2,}/g, '-')
    .replace(/^[.-]+|[.-]+$/g, '');
  return `pain001-${cleaned || 'bunt'}.xml`;
}

/**
 * Resolve legacy `/betalinger/#bankkobling` or `?bank_flow=` / `?ztl_flow=`
 * links into their new home under `/organisasjon/#bankintegrasjon`, preserving
 * sanitized callback query parameters. Returns `null` when no redirect applies.
 */
export function buildLegacyBankkoblingRedirect(search: string, hash: string): string | null {
  const legacyParams = new URLSearchParams(search);
  const legacyFlow = legacyParams.get('ztl_flow') || legacyParams.get('bank_flow');
  if (
    hash !== '#bankkobling' &&
    legacyParams.get('tab') !== 'bankkobling' &&
    legacyFlow === null
  ) {
    return null;
  }
  const nextParams = new URLSearchParams();
  if (legacyFlow) nextParams.set('bank_flow', legacyFlow);
  const statusParam = legacyParams.get('status');
  if (statusParam) nextParams.set('status', statusParam);
  const rawIds = legacyParams.get('bank_ids');
  if (rawIds) {
    const cleanIds = rawIds
      .split(',')
      .map((s) => s.trim())
      .filter((s) => /^\d+$/.test(s) && Number(s) > 0)
      .slice(0, 20);
    if (cleanIds.length > 0) nextParams.set('bank_ids', cleanIds.join(','));
  }
  const qs = nextParams.toString();
  return `/organisasjon/${qs ? `?${qs}` : ''}#bankintegrasjon`;
}
