/**
 * Client-side handoff between the front-page «Hva kan jeg hjelpe med?» KI box
 * (`POST …/ki/ruter`) and the destination pages (`/ki/`, `/faktura/`,
 * `/tilbud/`, `/kontantstrom/`, `/manuelt-bilag/`).
 *
 * Every handoff travels through same-origin `sessionStorage` stamped with the
 * active `companyId` and a short TTL (60 s), rather than a URL query parameter:
 *
 * - An external link cannot spend AI quota or prefill forms on a GET navigation.
 * - Switching company can never deliver one company's prompt or prefill into
 *   another company's form (`docs/company-isolation.md` rule 3).
 * - Consuming a handoff removes it immediately so reloading the destination
 *   page never replays the action.
 */

import type {
  FakturaDraft,
  KiChatAttachmentInput,
  KiLevel,
  KiRouteDecision,
  KontantstromPrefill,
  ManueltBilagPrefill,
  RecurringFakturaDraft,
  TilbudPrefill,
} from './api';
import { isKiLevel } from './kiinput';

const HANDOFF_KEY = 'myntos.ki.handoff';
const HANDOFF_TTL_MS = 60_000;

export type KiHandoff =
  | {
      kind: 'ki_chat';
      companyId: number;
      prompt: string;
      level: KiLevel;
      attachments?: KiChatAttachmentInput[];
      createdAt: number;
    }
  | {
      kind: 'ki_chat_thread';
      companyId: number;
      threadId: number;
      level: KiLevel;
      createdAt: number;
    }
  | { kind: 'faktura_fyll'; companyId: number; text: string; level: KiLevel; createdAt: number }
  | {
      kind: 'faktura_draft_prefill';
      companyId: number;
      draft: FakturaDraft;
      prompt?: string;
      createdAt: number;
    }
  | {
      kind: 'fast_faktura_fyll';
      companyId: number;
      fast_faktura: RecurringFakturaDraft | null;
      prompt?: string;
      level: KiLevel;
      createdAt: number;
    }
  | { kind: 'tilbud_fyll'; companyId: number; tilbud: TilbudPrefill; createdAt: number }
  | {
      kind: 'kontantstrom_fyll';
      companyId: number;
      kontantstrom: KontantstromPrefill;
      createdAt: number;
    }
  | {
      kind: 'manuelt_bilag_fyll';
      companyId: number;
      manuelt_bilag: ManueltBilagPrefill;
      createdAt: number;
    };

export type KiHandoffKind = KiHandoff['kind'];

export interface RouteSuggestion {
  /** Short card heading (`Forslag` / `Suggestion`). */
  title: string;
  /** Plain-language description shown inline before the user chooses to navigate. */
  message: string;
  /** Primary button or link label. */
  actionLabel: string;
  /** Validated site-relative target URL. */
  href: string;
  /** Whether clicking should store a fresh `KiHandoff` in `sessionStorage` before navigating. */
  usesHandoff: boolean;
}

/**
 * Format a non-inline router decision as an explicit inline suggestion card so
 * the front-page AI box never navigates the browser without a user click.
 */
export function describeRouteSuggestion(
  decision: KiRouteDecision,
  language: 'nb' | 'en' = 'nb',
): RouteSuggestion {
  const en = language === 'en';
  const title = en ? 'Suggestion' : 'Forslag';
  const href = safeRouteHref(decision.href);

  if (decision.kind === 'ki_chat') {
    return {
      title,
      message: en
        ? 'This works best in AI chat, where I can create charts, PDFs, or go deeper into the numbers.'
        : 'Dette passer best i KI-chat, der jeg kan lage grafer, PDF-er eller gå dypere i tallene.',
      actionLabel: en ? 'Open in AI chat →' : 'Åpne i KI-chat →',
      href,
      usesHandoff: true,
    };
  }
  if (decision.kind === 'faktura_fyll') {
    return {
      title,
      message: en
        ? 'I can open Invoices and prefill an invoice draft from what you wrote. Nothing is sent until you review and approve.'
        : 'Jeg kan åpne Faktura og fylle ut et fakturautkast ut fra det du skrev. Ingenting sendes før du ser over og godkjenner.',
      actionLabel: en ? 'Open Invoices and prefill →' : 'Åpne Faktura og fyll ut →',
      href,
      usesHandoff: true,
    };
  }
  if (decision.kind === 'fast_faktura_fyll') {
    return {
      title,
      message: en
        ? 'I can open Recurring invoices with the setup prefilled and mark any missing fields for you. Nothing is saved or sent until you review.'
        : 'Jeg kan åpne Faste fakturaer med oppsettet forhåndsutfylt og merke feltene som mangler. Ingenting lagres eller sendes før du ser over.',
      actionLabel: en ? 'Open Recurring invoices →' : 'Åpne Faste fakturaer →',
      href: '/faktura/#faste',
      usesHandoff: true,
    };
  }
  if (decision.kind === 'tilbud_fyll') {
    const isOrder = decision.tilbud?.quote_kind === 'ordrebekreftelse';
    const buyer = decision.tilbud?.buyer_name?.trim() ?? '';
    const message = en
      ? `I can open Quotes & orders with ${isOrder ? 'an order confirmation draft' : 'a quote draft'}${buyer !== '' ? ` for ${buyer}` : ''} prefilled for review. Nothing is sent until you approve.`
      : `Jeg kan åpne Tilbud og ordre med et forhåndsutfylt utkast til ${isOrder ? 'ordrebekreftelse' : 'tilbud'}${buyer !== '' ? ` til ${buyer}` : ''}. Ingenting sendes før du ser over.`;
    return {
      title,
      message,
      actionLabel: en ? 'Open Quotes and prefill →' : 'Åpne Tilbud og fyll ut →',
      href,
      usesHandoff: true,
    };
  }
  if (decision.kind === 'kontantstrom_fyll') {
    return {
      title,
      message: en
        ? 'I can open Post with the payment prefilled for review. Nothing is posted until you save.'
        : 'Jeg kan åpne Bokfør med betalingen forhåndsutfylt for gjennomgang. Ingenting bokføres før du lagrer.',
      actionLabel: en ? 'Open Post and prefill →' : 'Åpne Bokfør og fyll ut →',
      href,
      usesHandoff: true,
    };
  }
  if (decision.kind === 'manuelt_bilag_fyll') {
    return {
      title,
      message: en
        ? 'I can open Manual voucher with suggested journal lines ready for review. Nothing is posted until you approve.'
        : 'Jeg kan åpne Manuelt bilag med forslag til posteringer klart til gjennomgang. Ingenting bokføres før du godkjenner.',
      actionLabel: en ? 'Open Manual voucher and prefill →' : 'Åpne Manuelt bilag og fyll ut →',
      href,
      usesHandoff: true,
    };
  }
  const label = decision.label.trim() || (en ? 'AI chat' : 'KI-chat');
  return {
    title,
    message: en
      ? `You can open ${label} to continue.`
      : `Du kan åpne ${label} for å fortsette.`,
    actionLabel: en ? `Go to ${label} →` : `Gå til ${label} →`,
    href,
    usesHandoff: false,
  };
}

function defaultStore(): Storage | null {
  try {
    return typeof window === 'undefined' ? null : window.sessionStorage;
  } catch {
    return null;
  }
}

/**
 * Only site-relative paths may be navigated to by the router. Rejects protocol-
 * relative URLs (`//evil.example`), absolute URLs, and backslash tricks.
 */
export function safeRouteHref(href: string): string {
  const trimmed = href.trim();
  if (!trimmed.startsWith('/') || trimmed.startsWith('//') || trimmed.includes('\\')) {
    return '/ki/';
  }
  try {
    const parsed = new URL(trimmed, 'https://myntos.invalid');
    if (parsed.origin !== 'https://myntos.invalid') return '/ki/';
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return '/ki/';
  }
}

/** Turn a server routing decision into a typed handoff object, or `null` for plain navigation. */
export function buildKiHandoff(
  companyId: number,
  decision: KiRouteDecision,
  chosenLevel: KiLevel,
  now: number = Date.now(),
  attachments?: KiChatAttachmentInput[],
): KiHandoff | null {
  if (!Number.isInteger(companyId) || companyId <= 0) return null;
  const level: KiLevel = isKiLevel(chosenLevel) ? chosenLevel : 'free';
  if (decision.kind === 'ki_chat' && decision.prompt && decision.prompt.trim() !== '') {
    return {
      kind: 'ki_chat',
      companyId,
      prompt: decision.prompt.trim(),
      level,
      ...(attachments && attachments.length > 0 ? { attachments } : {}),
      createdAt: now,
    };
  }
  if (decision.kind === 'faktura_fyll' && decision.prompt && decision.prompt.trim() !== '') {
    return {
      kind: 'faktura_fyll',
      companyId,
      text: decision.prompt.trim(),
      level,
      createdAt: now,
    };
  }
  if (decision.kind === 'fast_faktura_fyll') {
    const promptText = decision.prompt?.trim() ?? '';
    const draft = decision.fast_faktura ?? null;
    if (draft !== null || promptText !== '') {
      return {
        kind: 'fast_faktura_fyll',
        companyId,
        fast_faktura: draft,
        ...(promptText !== '' ? { prompt: promptText } : {}),
        level,
        createdAt: now,
      };
    }
  }
  if (decision.kind === 'tilbud_fyll' && decision.tilbud !== null) {
    return {
      kind: 'tilbud_fyll',
      companyId,
      tilbud: decision.tilbud,
      createdAt: now,
    };
  }
  if (decision.kind === 'kontantstrom_fyll' && decision.kontantstrom !== null) {
    return {
      kind: 'kontantstrom_fyll',
      companyId,
      kontantstrom: decision.kontantstrom,
      createdAt: now,
    };
  }
  if (decision.kind === 'manuelt_bilag_fyll' && decision.manuelt_bilag !== null) {
    return {
      kind: 'manuelt_bilag_fyll',
      companyId,
      manuelt_bilag: decision.manuelt_bilag,
      createdAt: now,
    };
  }
  return null;
}

/** Build a `faktura_draft_prefill` handoff so `/faktura/` opens an already-parsed AI draft without re-running the LLM. */
export function buildFakturaDraftPrefillHandoff(
  companyId: number,
  draft: FakturaDraft,
  prompt?: string,
  now: number = Date.now(),
): KiHandoff | null {
  if (!Number.isInteger(companyId) || companyId <= 0) return null;
  const trimmed = prompt?.trim() ?? '';
  return {
    kind: 'faktura_draft_prefill',
    companyId,
    draft,
    ...(trimmed !== '' ? { prompt: trimmed } : {}),
    createdAt: now,
  };
}

/** Build a `fast_faktura_fyll` handoff from a validated recurring prefill (e.g. from `/ki/` chat). */
export function buildRecurringPrefillHandoff(
  companyId: number,
  draft: RecurringFakturaDraft,
  prompt?: string,
  chosenLevel: KiLevel = 'free',
  now: number = Date.now(),
): KiHandoff | null {
  if (!Number.isInteger(companyId) || companyId <= 0) return null;
  const level: KiLevel = isKiLevel(chosenLevel) ? chosenLevel : 'free';
  const trimmed = prompt?.trim() ?? '';
  return {
    kind: 'fast_faktura_fyll',
    companyId,
    fast_faktura: draft,
    ...(trimmed !== '' ? { prompt: trimmed } : {}),
    level,
    createdAt: now,
  };
}

/**
 * Build a `ki_chat_thread` handoff so «Fortsett i KI-chat →» opens the already
 * created conversation thread on `/ki/` instead of re-asking the question.
 */
export function buildOpenChatThreadHandoff(
  companyId: number,
  threadId: number,
  chosenLevel: KiLevel,
  now: number = Date.now(),
): KiHandoff | null {
  if (!Number.isInteger(companyId) || companyId <= 0) return null;
  if (!Number.isInteger(threadId) || threadId <= 0) return null;
  const level: KiLevel = isKiLevel(chosenLevel) ? chosenLevel : 'free';
  return {
    kind: 'ki_chat_thread',
    companyId,
    threadId,
    level,
    createdAt: now,
  };
}

/** Store a handoff for the destination page. Never throws if storage is blocked. */
export function storeKiHandoff(
  handoff: KiHandoff | null,
  store: Storage | null = defaultStore(),
): void {
  if (store === null) return;
  try {
    if (handoff === null) {
      store.removeItem(HANDOFF_KEY);
      return;
    }
    store.setItem(HANDOFF_KEY, JSON.stringify(handoff));
  } catch {
    // Private mode / blocked storage: destination page still opens cleanly.
  }
}

/**
 * Read and consume a pending handoff of `expectedKind` for `companyId`.
 *
 * Returns `null` (and clears any expired or wrong-company entry) when the
 * stored payload belongs to another company, is stale, or is malformed.
 */
export function consumeKiHandoff<K extends KiHandoffKind>(
  expectedKind: K,
  companyId: number,
  now: number = Date.now(),
  store: Storage | null = defaultStore(),
): Extract<KiHandoff, { kind: K }> | null {
  if (store === null || !Number.isInteger(companyId) || companyId <= 0) return null;
  let raw: string | null = null;
  try {
    raw = store.getItem(HANDOFF_KEY);
  } catch {
    return null;
  }
  if (raw === null) return null;

  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    try {
      store.removeItem(HANDOFF_KEY);
    } catch {
      // Ignore storage error.
    }
    return null;
  }
  if (typeof parsed !== 'object' || parsed === null) {
    try {
      store.removeItem(HANDOFF_KEY);
    } catch {
      // Ignore storage error.
    }
    return null;
  }
  const rec = parsed as Record<string, unknown>;
  const createdAt = typeof rec.createdAt === 'number' ? rec.createdAt : null;
  const expired =
    createdAt === null || now - createdAt > HANDOFF_TTL_MS || now < createdAt - 5_000;
  const wrongCompany = rec.companyId !== companyId;
  const matchedKind = rec.kind === expectedKind;

  if (expired || wrongCompany || matchedKind) {
    try {
      store.removeItem(HANDOFF_KEY);
    } catch {
      // Ignore storage error.
    }
  }
  if (expired || wrongCompany || !matchedKind) return null;
  if (expectedKind === 'ki_chat_thread') {
    const threadId = rec.threadId;
    if (typeof threadId !== 'number' || !Number.isInteger(threadId) || threadId <= 0) {
      return null;
    }
  }
  return parsed as Extract<KiHandoff, { kind: K }>;
}
