/**
 * What the pages say about sending and receiving EHF over Peppol.
 *
 * Read by /faktura/, which sends and shows how a send stands, by
 * /organisasjon/, which registers the company and toggles receiving, and by
 * /innkommende/, which lists and books received supplier EHF invoices.
 * Kept in one place so every page and help article names each step the same way.
 *
 * Sending is the default, not a second step: from 1 January 2027 an invoice to
 * another bokføringspliktig is only delivered when it travels as EHF, so the
 * review's main button issues and sends in one press whenever the customer can
 * receive (`delivery`).
 */

import type { EhfSending, IncomingEhfStatus, PaymentState, PeppolStanding } from './api';
import { isoDate } from './format';

/** The button on an issued invoice. */
export const SEND_LABEL = 'Send som EHF';
/** The button on an invoice whose send failed. */
export const SEND_AGAIN_LABEL = 'Send EHF på nytt';
/** The review's main button when the invoice goes as EHF the moment it is issued. */
export const ISSUE_AND_SEND_LABEL = 'Utsted og send som EHF';
/** Beside it, for an invoice the person wants issued but not sent yet. */
export const ISSUE_ONLY_LABEL = 'Utsted uten å sende';
/** One-click button that activates both sending and receiving of EHF. */
export const ACTIVATE_BOTH_LABEL = 'Aktiver sending og mottak av e-faktura';
/** Fallback button when the user opts out of receiving or another system holds the inbox. */
export const ACTIVATE_SEND_ONLY_LABEL = 'Aktiver kun sending av e-faktura';
/** Confirm ownership through ID-porten and activate EHF in the same flow. */
export const CONFIRM_AND_ACTIVATE_LABEL = 'Bekreft med ID-porten og aktiver e-faktura';
/** Confirm ownership through ID-porten and turn on receiving right away. */
export const CONFIRM_AND_ENABLE_RECEIVING_LABEL = 'Bekreft med ID-porten og slå på mottak';
/** The company page's button to turn Peppol receiving (ELMA/SMP) on. */
export const ENABLE_RECEIVING_LABEL = 'Slå på mottak av e-faktura';

export type EhfSetupMode = 'send_and_receive' | 'send_only';
export type ExternalReceivingState = 'unknown' | 'free' | 'taken';

export interface PendingEhfSetup {
  companyId: number;
  mode: EhfSetupMode;
  /** Site-relative pathname where the flow started so another page never hijacks it. */
  page: string;
}

const PENDING_EHF_KEY = 'myntos.ehf-oppsett';
const NUDGE_DISMISSED_KEY = 'myntos.ehf-nudge-skjult';
const NUDGE_DISMISS_MS = 14 * 24 * 60 * 60 * 1000;

/** Map a public network lookup answer (`can_receive`) into a three-state setup hint. */
export function externalReceivingState(canReceiveOnNetwork: boolean | null): ExternalReceivingState {
  if (canReceiveOnNetwork === true) return 'taken';
  if (canReceiveOnNetwork === false) return 'free';
  return 'unknown';
}

/**
 * Default EHF setup mode ahead of the 2027 e-invoicing requirement.
 *
 * Receiving is on by default (opt-out) whenever the orgnr is not already
 * registered to receive in another accounting system. When another system
 * already holds receiving, fall back to send-only by default so setup never
 * fails on an avoidable conflict while still preparing outgoing EHF.
 */
export function defaultSetupMode(external: ExternalReceivingState): EhfSetupMode {
  return external === 'taken' ? 'send_only' : 'send_and_receive';
}

/** Whether a company should be nudged to activate EHF receiving on overview or inbox pages. */
export function needsReceivingNudge(
  standing: PeppolStanding | null,
  options: { isSandbox: boolean; canManage: boolean },
): boolean {
  return (
    standing !== null &&
    standing.available &&
    !standing.can_receive &&
    !options.isSandbox &&
    options.canManage
  );
}

/** Whether an API error code means another accounting system (or company) already holds EHF receiving. */
export function isReceivingConflictCode(code: string | null | undefined): boolean {
  return code === 'receiving_conflict' || code === 'receiving_already_claimed';
}

/** Plain-Norwegian notice shown when live lookup detects receiving in another accounting program. */
export function externalReceivingConflictHint(): string {
  return (
    'Organisasjonsnummeret er allerede registrert for mottak av e-faktura i et annet ' +
    'regnskapsprogram. Slå av mottak der først for å flytte leverandørfakturaene til Myntos. ' +
    'Sending kan aktiveres med en gang.'
  );
}

/** One clear receipt sentence describing what EHF setup just activated. */
export function setupOutcomeSentence(outcome: {
  canReceive: boolean;
  receivingConflictFallback: boolean;
  confirmedNow?: boolean;
}): string {
  const prefix = outcome.confirmedNow === true ? 'Eierskapet er bekreftet i Altinn, og ' : '';
  if (outcome.canReceive) {
    return (
      `${prefix}${prefix ? 'e' : 'E'}-faktura (EHF) er aktivert for både sending og mottak. ` +
      'Leverandørfakturaer kommer nå rett inn under Innboks.'
    );
  }
  if (outcome.receivingConflictFallback) {
    return (
      `${prefix}${prefix ? 's' : 'S'}ending av e-faktura (EHF) er aktivert. ` +
      'Mottak kunne ikke slås på ennå fordi organisasjonsnummeret allerede mottar e-faktura i ' +
      'et annet regnskapsprogram. Slå av mottak der først, og slå det på under Innstillinger ' +
      'for selskapet → Tilkoblinger → E-faktura.'
    );
  }
  return (
    `${prefix}${prefix ? 's' : 'S'}ending av e-faktura (EHF) er aktivert. ` +
    'Fakturaer til bedrifter som kan ta imot e-faktura, sendes nå automatisk som EHF når de utstedes.'
  );
}

/** Remember a confirm-and-activate EHF flow across an ID-porten redirect (tab-scoped). */
export function rememberPendingEhfSetup(pending: PendingEhfSetup): void {
  try {
    window.sessionStorage.setItem(PENDING_EHF_KEY, JSON.stringify(pending));
  } catch {
    // Private-mode Safari can throw on storage access; the button still works on the next press.
  }
}

/** Read and clear a pending EHF setup if it belongs to `page` (and `companyId`, when supplied). */
export function takePendingEhfSetup(page: string, companyId?: number): PendingEhfSetup | null {
  try {
    const raw = window.sessionStorage.getItem(PENDING_EHF_KEY);
    if (raw === null) return null;
    const parsed = JSON.parse(raw) as Partial<PendingEhfSetup> | null;
    if (
      parsed === null ||
      typeof parsed !== 'object' ||
      typeof parsed.companyId !== 'number' ||
      !Number.isFinite(parsed.companyId) ||
      (parsed.mode !== 'send_and_receive' && parsed.mode !== 'send_only') ||
      typeof parsed.page !== 'string'
    ) {
      window.sessionStorage.removeItem(PENDING_EHF_KEY);
      return null;
    }
    if (parsed.page !== page) return null;
    if (companyId !== undefined && parsed.companyId !== companyId) return null;
    window.sessionStorage.removeItem(PENDING_EHF_KEY);
    return {
      companyId: parsed.companyId,
      mode: parsed.mode,
      page: parsed.page,
    };
  } catch {
    return null;
  }
}

/** Clear any pending EHF setup (for example after an aborted ID-porten login). */
export function clearPendingEhfSetup(): void {
  try {
    window.sessionStorage.removeItem(PENDING_EHF_KEY);
  } catch {
    // Ignore storage access errors.
  }
}

function readDismissedMap(): Record<string, number> {
  try {
    const raw = window.localStorage.getItem(NUDGE_DISMISSED_KEY);
    if (raw === null) return {};
    const parsed = JSON.parse(raw) as unknown;
    if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) return {};
    const out: Record<string, number> = {};
    for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
      if (typeof value === 'number' && Number.isFinite(value)) out[key] = value;
    }
    return out;
  } catch {
    return {};
  }
}

/** Whether the user dismissed the dashboard EHF nudge for `companyId` within the cooldown window. */
export function isEhfNudgeDismissed(companyId: number, nowMs: number = Date.now()): boolean {
  const expiresAt = readDismissedMap()[String(companyId)];
  return typeof expiresAt === 'number' && expiresAt > nowMs;
}

/** Dismiss the dashboard EHF nudge for `companyId` for 14 days (keyed by company id). */
export function dismissEhfNudge(companyId: number, nowMs: number = Date.now()): void {
  const map = readDismissedMap();
  const next: Record<string, number> = {};
  for (const [key, value] of Object.entries(map)) {
    if (value > nowMs) next[key] = value;
  }
  next[String(companyId)] = nowMs + NUDGE_DISMISS_MS;
  try {
    window.localStorage.setItem(NUDGE_DISMISSED_KEY, JSON.stringify(next));
  } catch {
    // Ignore storage errors.
  }
}

/** The status column's word for a sent invoice. */
export function sendingLabel(sending: EhfSending | null): string | null {
  if (sending === null) return null;
  if (sending.status === 'delivered') return 'Levert som EHF';
  if (sending.status === 'failed') return 'EHF kom ikke fram';
  return 'Sendt som EHF';
}

/** One sentence about a send, for the invoice that was just sent or opened. */
export function sendingSentence(sending: EhfSending): string {
  if (sending.status === 'delivered') {
    return 'EHF-en er levert til kundens system.';
  }
  if (sending.status === 'failed') {
    const why = sending.failure_message ? ` Tilgangspunktet sa: «${sending.failure_message}».` : '';
    return `EHF-en kom ikke fram til kunden.${why} Du kan sende den på nytt, eller sende PDF-en selv.`;
  }
  return 'EHF-en er sendt. Vi venter på kvittering fra kundens system.';
}

/** Status label for an incoming EHF or email document in the inbox. */
export function incomingStatusLabel(status: IncomingEhfStatus | 'spam'): string {
  if (status === 'bokfort') return 'Bokført';
  if (status === 'avvist') return 'Avvist';
  if (status === 'spam') return 'Søppelpost';
  return 'Ny';
}

/**
 * Whether to offer the send button on a document.
 *
 * A failed send is offered again; a pending or delivered one never is, because
 * an invoice that arrives twice can be paid twice. Settled, credited, and
 * written-off invoices are also closed for EHF sending so an already-paid or
 * reversed bill is never pushed into a customer's AP ledger as a fresh payable.
 * Credit notes carry `payment_state: null` and remain sendable.
 */
export function sendable(
  item: {
    status: string;
    has_ehf: boolean;
    buyer_orgnr: string | null;
    ehf_sending: EhfSending | null;
    payment_state?: PaymentState | null;
  },
  standing: PeppolStanding | null,
): boolean {
  if (standing === null || !standing.can_send) return false;
  if (item.status !== 'utstedt' || !item.has_ehf || !item.buyer_orgnr) return false;
  if (
    item.payment_state === 'betalt' ||
    item.payment_state === 'kreditert' ||
    item.payment_state === 'tapsfort'
  ) {
    return false;
  }
  return item.ehf_sending === null || item.ehf_sending.status === 'failed';
}

/**
 * Whether the invoice page should prompt the user to set up EHF before
 * creating and sending their first business invoice.
 *
 * True whenever the deployment has a Peppol access point configured and this
 * company cannot send yet. Private-consumer (B2C) invoices remain available
 * via an explicit opt-out link on the setup card.
 */
export function needsSetupGate(standing: PeppolStanding | null): boolean {
  return standing !== null && standing.available && !standing.can_send;
}

export type Delivery = 'ehf' | 'not-on-peppol' | 'not-registered' | 'pdf';

export function delivery(
  draft: { buyer_orgnr: string | null; buyer_is_business: boolean },
  standing: PeppolStanding | null,
  receives: boolean | null,
): Delivery {
  if (standing === null || !standing.available) return 'pdf';
  if (!standing.can_send) return draft.buyer_is_business ? 'not-registered' : 'pdf';
  if (!draft.buyer_orgnr) return 'pdf';
  return receives === false ? 'not-on-peppol' : 'ehf';
}

export function deliverySentence(
  how: Delivery,
  draft: { buyer_name: string; buyer_orgnr: string | null },
  mandatoryFrom: string,
): string | null {
  if (how === 'ehf') {
    return (
      `Når den er utstedt, sendes den som e-faktura (EHF) til ${draft.buyer_name} ` +
      `(${draft.buyer_orgnr ?? ''}), rett inn i kundens regnskapssystem. En faktura som er ` +
      'sendt, kan ikke kalles tilbake.'
    );
  }
  if (how === 'not-on-peppol') {
    return (
      `${draft.buyer_name} kan ikke ta imot e-faktura (EHF), så fakturaen sendes ikke herfra. ` +
      'Last ned PDF-en når den er utstedt, og send den selv.'
    );
  }
  if (how === 'not-registered') {
    return (
      `Fra ${isoDate(mandatoryFrom)} skal fakturaer til andre bokføringspliktige sendes som ` +
      'e-faktura (EHF), og e-faktura er standard i Myntos. Sett opp e-faktura før du kan ' +
      'utstede faktura til en bedrift.'
    );
  }
  return null;
}

/**
 * The company page's sentence for where the company stands on sending EHF.
 *
 * `null` when the deployment has no access point: there is then no step a
 * person can take, and the card is not shown.
 */
export function standingSentence(standing: PeppolStanding): string | null {
  if (!standing.available) return null;
  if (standing.can_send) {
    return (
      'Selskapet er registrert for sending. Fakturaer til bedrifter som kan ta imot e-faktura, ' +
      'sendes som EHF når de utstedes på Faktura-siden.'
    );
  }
  if (!standing.company_confirmed) {
    return (
      'For å sende eller motta e-faktura (EHF) må selskapet først bekreftes med ID-porten, så ' +
      'bare de som kan handle for selskapet kan sende og motta fakturaer i dets navn.'
    );
  }
  return (
    'Selskapet er ikke registrert for e-faktura ennå. Registrer det for å sende fakturaer som ' +
    'e-faktura (EHF). Selve registreringen er bare for å sende, så e-fakturaer du mottar i dag, ' +
    'kommer fram som før.'
  );
}

/** The company page's sentence for receiving supplier EHFs. */
export function receivingSentence(standing: PeppolStanding): string | null {
  if (!standing.available || !standing.company_confirmed) return null;
  if (standing.can_receive) {
    return (
      'Mottak av e-faktura er slått på. Leverandørfakturaer sendt til selskapets ' +
      'organisasjonsnummer kommer inn under Innboks av seg selv, som regel med en gang og ' +
      'ellers innen et kvarter.'
    );
  }
  return (
    'Mottak av e-faktura er slått av. Når du slår det på, rutes leverandørfakturaer til ' +
    'organisasjonsnummeret ditt rett inn i Myntos. Hvis selskapet allerede mottar e-faktura i ' +
    'et annet regnskapsprogram, må mottak slås av der først.'
  );
}

function formatCount(value: number): string {
  return String(value).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
}

/** One line shown only if the default anti-abuse safeguard for Peppol EHF has been reached. */
export function ehfQuotaSentence(standing: PeppolStanding): string | null {
  const usage = standing.monthly_usage ?? null;
  if (!standing.available || usage === null || usage.limit === null) return null;
  if (usage.used < usage.limit) return null;
  const used = formatCount(usage.used);
  const limit = formatCount(usage.limit);
  return (
    `Standard sikkerhetssperre mot misbruk for EHF er nådd (${used} av ${limit} sendte og ` +
    'mottatte EHF denne måneden). EHF over Peppol er 100 % gratis i Myntos: send en e-post til ' +
    'kontakt@myntos.no, så fjerner vi sperren kostnadsfritt. Innkommende fakturaer mottas som ' +
    'vanlig.'
  );
}
