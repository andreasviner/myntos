/**
 * The words and the link format for /tilbakemelding/ (docs/feedback.md).
 *
 * The page can be opened with what to send already filled in, in the
 * fragment: `/tilbakemelding/#type=feil&tekst=…&side=/faktura/`. That is for
 * an AI helping somebody who uses Myntos without a key: it cannot send
 * anything itself, but it can write the report and hand the person a link,
 * and the person reads it and presses the button. The fragment, not the query
 * string, because a fragment never reaches a server, and the text is whatever
 * somebody was looking at.
 *
 * The same fragment carries `ref=` when the page shows one item to the person
 * who sent it. The API answers with that link (`url` on the answer to a send).
 */

export type FeedbackKind = 'bug' | 'improvement' | 'request';
export type FeedbackStatus = 'new' | 'read' | 'planned' | 'done' | 'declined';

export const KIND_LABELS: Record<FeedbackKind, string> = {
  bug: 'Feil',
  improvement: 'Forbedring',
  request: 'Ønske',
};

export const STATUS_LABELS: Record<FeedbackStatus, string> = {
  new: 'Ikke lest ennå',
  read: 'Lest',
  planned: 'Planlagt',
  done: 'Ferdig',
  declined: 'Blir ikke gjort',
};

// Bokmål as the page and a person say it, and the API's own words, so a link
// written by an AI that read either works.
const KIND_WORDS: Record<string, FeedbackKind> = {
  feil: 'bug',
  bug: 'bug',
  forbedring: 'improvement',
  improvement: 'improvement',
  onske: 'request',
  ønske: 'request',
  request: 'request',
};

/** The kind a word names, or null for a word that names none. */
export function kindFromWord(word: string | null): FeedbackKind | null {
  if (word === null) return null;
  return KIND_WORDS[word.trim().toLowerCase()] ?? null;
}

export interface Prefill {
  kind: FeedbackKind | null;
  text: string | null;
  page: string | null;
  context: string | null;
  reference: string | null;
}

/** Matches backend `PAGE_LENGTH` in `myntos.domain.feedback.models`. */
const MAX_FEEDBACK_PAGE_LENGTH = 300;

function nonEmpty(value: string | null): string | null {
  const trimmed = value?.trim() ?? '';
  return trimmed === '' ? null : trimmed;
}

/**
 * Append hidden debugging context (for example an analysis run id) to the
 * submitted `page` field without showing it in the visible form inputs.
 */
export function feedbackPageWithContext(
  page: string | null,
  context: string | null,
): string | null {
  const cleanPage = nonEmpty(page);
  const cleanContext = nonEmpty(context);
  if (cleanContext === null) return cleanPage;
  if (cleanPage === null) return cleanContext.slice(0, MAX_FEEDBACK_PAGE_LENGTH);
  const suffix = ` · ${cleanContext}`;
  if (cleanPage.endsWith(suffix)) return cleanPage.slice(0, MAX_FEEDBACK_PAGE_LENGTH);
  const maxBase = Math.max(0, MAX_FEEDBACK_PAGE_LENGTH - suffix.length);
  if (maxBase === 0) return cleanContext.slice(0, MAX_FEEDBACK_PAGE_LENGTH);
  return `${cleanPage.slice(0, maxBase).trimEnd()}${suffix}`;
}

/** What a `#type=…&tekst=…&side=…` or `#ref=…` fragment asks the page to show. */
export function prefillFromFragment(hash: string): Prefill {
  const params = new URLSearchParams(hash.startsWith('#') ? hash.slice(1) : hash);
  return {
    kind: kindFromWord(params.get('type')),
    text: nonEmpty(params.get('tekst')),
    page: nonEmpty(params.get('side')),
    context: nonEmpty(params.get('kontekst')),
    reference: nonEmpty(params.get('ref')),
  };
}

/** The link that opens the form filled in. What an AI without a key hands a person. */
export function feedbackLink(
  base: string,
  fields: { kind: FeedbackKind; text?: string; page?: string | null; context?: string | null },
): string {
  const params = new URLSearchParams({ type: fields.kind });
  if (fields.text !== undefined && fields.text !== '') params.set('tekst', fields.text);
  if (fields.page) params.set('side', fields.page);
  if (fields.context) params.set('kontekst', fields.context);
  return `${base.replace(/\/$/, '')}/tilbakemelding/#${params.toString()}`;
}

/**
 * The page somebody came from, when they followed a link here from Myntos itself.
 *
 * The path only: the query string can carry ids, and the fragment can carry
 * a token. Null for another site, for this page and for an unreadable
 * referrer, because a guess in that field is worse than an empty one.
 */
export function pageFromReferrer(referrer: string, origin: string): string | null {
  if (referrer === '') return null;
  let url: URL;
  try {
    url = new URL(referrer);
  } catch {
    return null;
  }
  if (url.origin !== origin || url.pathname.startsWith('/tilbakemelding')) return null;
  return url.pathname;
}

/**
 * Whether the floating bottom-right feedback button should be shown on a page.
 *
 * Suppressed on `/tilbakemelding/` (the full feedback form is already the whole
 * page) and on `/drift/` (the operator console). Shown everywhere else so both
 * signed-in users and visitors can give feedback in one click without leaving
 * what they are doing.
 */
export function shouldShowFeedbackFab(pathname: string): boolean {
  const clean = pathname.trim();
  if (clean.startsWith('/tilbakemelding')) return false;
  if (clean.startsWith('/drift')) return false;
  return true;
}

/**
 * Clean page label captured from the current browser path for the feedback modal.
 *
 * Keeps only the pathname (never query parameters or fragments, which may carry
 * ids or tokens) and returns null for `/tilbakemelding/` or `/drift/`. When a
 * separate portal host prefix is passed (for example `ansatt.myntos.no`), it is
 * prepended so the operator can tell which site the feedback came from.
 */
export function currentFeedbackPage(pathname: string, hostPrefix?: string): string | null {
  const pathOnly = (pathname.split(/[?#]/)[0] ?? '').trim();
  if (pathOnly === '') return hostPrefix ? `${hostPrefix}/` : null;
  const normalised = pathOnly.startsWith('/') ? pathOnly : `/${pathOnly}`;
  if (!hostPrefix && !shouldShowFeedbackFab(normalised)) return null;
  return hostPrefix ? `${hostPrefix.replace(/\/+$/, '')}${normalised}` : normalised;
}
