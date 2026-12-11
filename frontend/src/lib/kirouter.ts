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
  KiChatAttachmentInput,
  KiLevel,
  KiRouteDecision,
  KontantstromPrefill,
  ManueltBilagPrefill,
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

/** Build a `ki_chat` handoff so the user can send a routed prompt in `/ki/`. */
export function buildContinueInChatHandoff(
  companyId: number,
  prompt: string,
  chosenLevel: KiLevel,
  now: number = Date.now(),
): KiHandoff | null {
  if (!Number.isInteger(companyId) || companyId <= 0) return null;
  const trimmed = prompt.trim();
  if (trimmed === '') return null;
  const level: KiLevel = isKiLevel(chosenLevel) ? chosenLevel : 'free';
  return {
    kind: 'ki_chat',
    companyId,
    prompt: trimmed,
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
