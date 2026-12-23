/**
 * Callback URL construction, sessionStorage context, and outcome classification
 * for BankID PSD2 approval redirects returning to workflow pages.
 */

import type { Psd2PaymentInstruction } from '../api_bank_payments';
import { isoDate } from '../format';
import {
  normalizePositiveIds,
  PSD2_CALLBACK_QUERY_KEYS,
  PSD2_RETURN_CTX_MAX_AGE_MS,
  PSD2_RETURN_CTX_STORAGE_KEY,
  todayLocalIso,
  type Psd2PaymentReturnParams,
  type Psd2ReturnOutcome,
} from './helpers';

export interface StoredPsd2ReturnContext {
  companyId: number;
  instructionIds: number[];
  siblingIds: number[];
  pathname: string;
  hash: string;
  createdAt: number;
}

/**
 * Build the ZTL BankID approval callback URL pointing back to the current
 * workflow page (preserving query params like `?ehf=2` or `?epost=5`, removing
 * any fragment since `_validate_redirect_uri` rejects fragments, and attaching
 * `bank_flow=approve` plus the approved `bank_ids`).
 */
export function buildPsd2WorkflowCallbackUrl(
  currentHref: string,
  instructionIds: readonly number[],
  fallbackOrigin = 'https://myntos.no',
): string {
  const url = new URL(currentHref, fallbackOrigin);
  url.hash = '';
  for (const key of PSD2_CALLBACK_QUERY_KEYS) {
    url.searchParams.delete(key);
  }
  url.searchParams.set('bank_flow', 'approve');
  const cleanIds = normalizePositiveIds(instructionIds);
  if (cleanIds.length > 0) {
    url.searchParams.set('bank_ids', cleanIds.join(','));
  }
  return url.href;
}

/** Parse workflow BankID approval callback parameters from `location.search`. */
export function parsePsd2PaymentReturnParams(search: string): Psd2PaymentReturnParams | null {
  const params = new URLSearchParams(search);
  const flow = (params.get('bank_flow') || params.get('ztl_flow') || '').trim().toLowerCase();
  if (flow !== 'approve') return null;

  const rawIds = (params.get('bank_ids') || '').trim();
  const parsedIds = rawIds
    ? normalizePositiveIds(
        rawIds
          .split(',')
          .map((part) => Number.parseInt(part.trim(), 10))
          .filter((n) => Number.isFinite(n)),
      )
    : [];
  const rawStatus = (params.get('status') || '').trim().toLowerCase();
  return {
    flow: 'approve',
    instructionIds: parsedIds,
    callbackStatus: rawStatus || null,
  };
}

/**
 * Remove transient PSD2 callback query params while keeping page query params
 * (e.g. `?ehf=2`) and optionally restoring a saved same-page hash fragment.
 */
export function stripPsd2CallbackParams(
  currentHref: string,
  restoredHash?: string | null,
  fallbackOrigin = 'https://myntos.no',
): string {
  const url = new URL(currentHref, fallbackOrigin);
  for (const key of PSD2_CALLBACK_QUERY_KEYS) {
    url.searchParams.delete(key);
  }
  const cleanRestoredHash =
    typeof restoredHash === 'string' &&
    restoredHash.startsWith('#') &&
    restoredHash.length > 1 &&
    !/[\s\x00-\x1f\x7f]/.test(restoredHash)
      ? restoredHash
      : '';
  const finalHash = url.hash || cleanRestoredHash;
  return `${url.pathname}${url.search}${finalHash}`;
}

/** Whether a completed PSD2 instruction can be booked directly in one click. */
export function canBookPsd2Instruction(instr: Psd2PaymentInstruction): boolean {
  return (
    instr.status === 'Completed' &&
    (instr.settled_transaction_pk === null || instr.settled_transaction_pk === undefined) &&
    (instr.supplier_invoice_id !== null ||
      instr.mva_filing_id !== null ||
      instr.payroll_run_id !== null ||
      instr.kind === 'payroll')
  );
}

/** Classify the authoritative post-BankID outcome across one or more instructions. */
export function classifyPsd2ReturnOutcome(
  instructions: readonly Psd2PaymentInstruction[],
  callbackStatus: string | null,
  todayIso: string = todayLocalIso(),
): Psd2ReturnOutcome {
  if (instructions.length === 0) {
    if (callbackStatus === 'cancelled' || callbackStatus === 'rejected') {
      return {
        kind: 'cancelled',
        tone: 'warn',
        titleNb: 'BankID-godkjenningen ble ikke fullført',
        titleEn: 'BankID approval was not completed',
        messageNb:
          'Du avbrøt eller avviste BankID-steget. Eventuelle ugodkjente betalinger ligger fortsatt klare under Bankintegrasjon.',
        messageEn:
          'You cancelled or declined the BankID step. Any unapproved payments remain ready under Bank integration.',
      };
    }
    return {
      kind: 'unknown',
      tone: 'info',
      titleNb: 'Tilbake fra banken',
      titleEn: 'Back from the bank',
      messageNb:
        'Vi kunne ikke hente detaljstatus automatisk akkurat nå. Du finner siste status under Bankintegrasjon.',
      messageEn:
        'We could not fetch detailed status automatically right now. You can find the latest status under Bank integration.',
    };
  }

  const plural = instructions.length > 1;
  const completed = instructions.filter((i) => i.status === 'Completed');
  const approved = instructions.filter(
    (i) => i.status === 'Authorized' || i.status === 'Scheduled' || i.status === 'InProgress',
  );
  const partlySigned = instructions.filter(
    (i) =>
      i.status === 'PartlySigned' ||
      i.status === 'CustomerActionRequired' ||
      i.status_reason === 'PartlySigned',
  );
  const unsigned = instructions.filter(
    (i) => i.status === 'Unsigned' && i.status_reason !== 'PartlySigned',
  );
  const rejected = instructions.filter(
    (i) =>
      i.status === 'Rejected' ||
      i.status === 'Cancelled' ||
      i.status === 'Failed' ||
      i.status === 'PartiallyFailed',
  );

  if (completed.length === instructions.length) {
    const allBooked = completed.every(
      (i) => i.settled_transaction_pk !== null && i.settled_transaction_pk !== undefined,
    );
    if (allBooked) {
      return {
        kind: 'completed',
        tone: 'info',
        titleNb: plural ? 'Betalingene er gjennomført og bokført' : 'Betalingen er gjennomført og bokført',
        titleEn: plural ? 'Payments completed and booked' : 'Payment completed and booked',
        messageNb: plural
          ? 'Banken har gjennomført betalingene, og de er allerede bokført i regnskapet.'
          : 'Banken har gjennomført betalingen, og den er allerede bokført i regnskapet.',
        messageEn: plural
          ? 'The bank has completed the payments, and they are already booked in the ledger.'
          : 'The bank has completed the payment, and it is already booked in the ledger.',
      };
    }
    return {
      kind: 'completed',
      tone: 'info',
      titleNb: plural ? 'Betalingene er gjennomført' : 'Betalingen er gjennomført',
      titleEn: plural ? 'Payments completed' : 'Payment completed',
      messageNb: plural
        ? 'Banken har bekreftet at betalingene er gjennomført. Du kan bokføre dem med ett klikk under, eller senere under Bankintegrasjon.'
        : 'Banken har bekreftet at betalingen er gjennomført. Du kan bokføre den med ett klikk under, eller senere under Bankintegrasjon.',
      messageEn: plural
        ? 'The bank has confirmed that the payments are completed. You can book them in one click below, or later under Bank integration.'
        : 'The bank has confirmed that the payment is completed. You can book it in one click below, or later under Bank integration.',
    };
  }

  if (
    completed.length + approved.length === instructions.length &&
    partlySigned.length === 0 &&
    unsigned.length === 0 &&
    rejected.length === 0
  ) {
    const dueDates = Array.from(new Set(approved.map((i) => i.due_date.slice(0, 10)).filter(Boolean)));
    const allFuture = dueDates.length > 0 && dueDates.every((d) => d > todayIso);
    if (allFuture && dueDates.length === 1) {
      const formattedDue = isoDate(dueDates[0]);
      return {
        kind: 'approved',
        tone: 'info',
        titleNb: plural ? 'Betalingene er godkjent i banken' : 'Betalingen er godkjent i banken',
        titleEn: plural ? 'Payments approved in the bank' : 'Payment approved in the bank',
        messageNb: plural
          ? `Godkjent med BankID. Betalingene ligger klare i nettbanken til forfall ${formattedDue}. Når banken har utført dem, kan du bokføre dem med ett klikk i Myntos.`
          : `Godkjent med BankID. Betalingen ligger klar i nettbanken til forfall ${formattedDue}. Når banken har utført den, kan du bokføre den med ett klikk i Myntos.`,
        messageEn: plural
          ? `Approved with BankID. The payments are scheduled in your online bank for ${formattedDue}. Once executed, you can book them in one click in Myntos.`
          : `Approved with BankID. The payment is scheduled in your online bank for ${formattedDue}. Once executed, you can book it in one click in Myntos.`,
      };
    }
    if (allFuture) {
      return {
        kind: 'approved',
        tone: 'info',
        titleNb: 'Betalingene er godkjent i banken',
        titleEn: 'Payments approved in the bank',
        messageNb:
          'Godkjent med BankID. Betalingene ligger klare i nettbanken til forfallsdato. Når banken har utført dem, kan du bokføre dem med ett klikk i Myntos.',
        messageEn:
          'Approved with BankID. The payments are scheduled in your online bank for their due dates. Once executed, you can book them in one click in Myntos.',
      };
    }
    return {
      kind: 'approved',
      tone: 'info',
      titleNb: plural ? 'Betalingene er godkjent i banken' : 'Betalingen er godkjent i banken',
      titleEn: plural ? 'Payments approved in the bank' : 'Payment approved in the bank',
      messageNb: plural
        ? 'Godkjent med BankID og sendt til behandling i banken. Når banken har utført betalingene, kan du bokføre dem med ett klikk i Myntos.'
        : 'Godkjent med BankID og sendt til behandling i banken. Når banken har utført betalingen, kan du bokføre den med ett klikk i Myntos.',
      messageEn: plural
        ? 'Approved with BankID and sent to the bank for processing. Once executed, you can book the payments in one click in Myntos.'
        : 'Approved with BankID and sent to the bank for processing. Once executed, you can book the payment in one click in Myntos.',
    };
  }

  if (partlySigned.length > 0 && unsigned.length === 0 && rejected.length === 0) {
    return {
      kind: 'partly_signed',
      tone: 'warn',
      titleNb: 'Venter på ny godkjenning i banken',
      titleEn: 'Awaiting second approval in the bank',
      messageNb:
        'Første BankID-signering er fullført. Banken krever godkjenning fra en ekstra signaturberettiget før betalingen utføres.',
      messageEn:
        'The first BankID signature is complete. Your bank requires approval from a second authorised signatory before executing the payment.',
    };
  }

  if (unsigned.length === instructions.length) {
    return {
      kind: 'cancelled',
      tone: 'warn',
      titleNb: 'BankID-godkjenningen ble ikke fullført',
      titleEn: 'BankID approval was not completed',
      messageNb: plural
        ? 'Betalingene er fortsatt opprettet i banken, men mangler BankID-godkjenning. Du kan prøve igjen nå eller godkjenne senere under Bankintegrasjon.'
        : 'Betalingen er fortsatt opprettet i banken, men mangler BankID-godkjenning. Du kan prøve igjen nå eller godkjenne senere under Bankintegrasjon.',
      messageEn: plural
        ? 'The payments are still created in the bank, but still need BankID approval. You can try again now or approve later under Bank integration.'
        : 'The payment is still created in the bank, but still needs BankID approval. You can try again now or approve later under Bank integration.',
    };
  }

  if (rejected.length === instructions.length) {
    return {
      kind: 'rejected',
      tone: 'err',
      titleNb: plural ? 'Betalingene ble ikke gjennomført' : 'Betalingen ble ikke gjennomført',
      titleEn: plural ? 'Payments were not completed' : 'Payment was not completed',
      messageNb: plural
        ? 'Banken avviste eller kansellerte betalingene. Se detaljene under.'
        : 'Banken avviste eller kansellerte betalingen. Se detaljene under.',
      messageEn: plural
        ? 'The bank rejected or cancelled the payments. See the details below.'
        : 'The bank rejected or cancelled the payment. See the details below.',
    };
  }

  const okCount = completed.length + approved.length;
  const remainingCount = instructions.length - okCount;
  return {
    kind: 'mixed',
    tone: 'warn',
    titleNb: 'Betalingsstatus oppdatert fra banken',
    titleEn: 'Payment status updated from the bank',
    messageNb: `${okCount} godkjent eller betalt, og ${remainingCount} krever fortsatt oppfølging. Se status for hver betaling under.`,
    messageEn: `${okCount} approved or paid, and ${remainingCount} still require attention. Review each payment below.`,
  };
}

export function savePsd2ReturnContext(
  companyId: number,
  instructionIds: readonly number[],
  siblingIds: readonly number[],
): void {
  try {
    const payload: StoredPsd2ReturnContext = {
      companyId,
      instructionIds: normalizePositiveIds(instructionIds),
      siblingIds: normalizePositiveIds(siblingIds),
      pathname: window.location.pathname,
      hash: window.location.hash || '',
      createdAt: Date.now(),
    };
    window.sessionStorage.setItem(PSD2_RETURN_CTX_STORAGE_KEY, JSON.stringify(payload));
  } catch {
    // Non-fatal in restricted storage modes; URL query params still carry bank_ids.
  }
}

export function readPsd2ReturnContext(
  companyId: number,
  consume: boolean,
): StoredPsd2ReturnContext | null {
  try {
    const raw = window.sessionStorage.getItem(PSD2_RETURN_CTX_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<StoredPsd2ReturnContext>;
    if (
      typeof parsed.companyId !== 'number' ||
      parsed.companyId !== companyId ||
      typeof parsed.createdAt !== 'number' ||
      Date.now() - parsed.createdAt > PSD2_RETURN_CTX_MAX_AGE_MS
    ) {
      if (consume) window.sessionStorage.removeItem(PSD2_RETURN_CTX_STORAGE_KEY);
      return null;
    }
    if (consume) {
      window.sessionStorage.removeItem(PSD2_RETURN_CTX_STORAGE_KEY);
    }
    return {
      companyId: parsed.companyId,
      instructionIds: Array.isArray(parsed.instructionIds)
        ? normalizePositiveIds(parsed.instructionIds)
        : [],
      siblingIds: Array.isArray(parsed.siblingIds)
        ? normalizePositiveIds(parsed.siblingIds)
        : [],
      pathname: typeof parsed.pathname === 'string' ? parsed.pathname : '',
      hash: typeof parsed.hash === 'string' ? parsed.hash : '',
      createdAt: parsed.createdAt,
    };
  } catch {
    return null;
  }
}

/**
 * Restore a same-page hash fragment (e.g. `/mva/#2026-t5` or `/lonn/#lonnskjoringer`)
 * when returning from a BankID redirect, before the page's initial hash reader runs.
 */
export function restorePsd2ReturnHash(companyId: number): string | null {
  if (typeof window === 'undefined') return null;
  if (window.location.hash) return window.location.hash;
  if (!parsePsd2PaymentReturnParams(window.location.search)) return null;
  const ctx = readPsd2ReturnContext(companyId, false);
  if (!ctx || ctx.pathname !== window.location.pathname || !ctx.hash.startsWith('#')) {
    return null;
  }
  return ctx.hash;
}
