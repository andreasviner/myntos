import type {
  DuplicateReason,
  InboundEmailSettings,
  IncomingEhfSummary,
  IncomingMailSummary,
  MailDocumentStatus,
  SenderPolicy,
  SenderTrust,
} from './api';

export type SourceFilter = 'alle' | 'ehf' | 'epost';
export type InboxStatusFilter = MailDocumentStatus | 'alle';

export type UnifiedInboxItem =
  | {
      source: 'ehf';
      key: string;
      id: number;
      receivedAt: string;
      ehf: IncomingEhfSummary;
    }
  | {
      source: 'epost';
      key: string;
      id: number;
      receivedAt: string;
      mail: IncomingMailSummary;
    };

export type BadgeTone = 'ok' | 'warn' | 'danger' | 'muted';

export interface TrustBadgeInfo {
  label: string;
  shortLabel: string;
  tone: BadgeTone;
}

export interface AuthBadgeInfo {
  label: string;
  tone: BadgeTone;
}

/** Merge received EHF invoices and email invoices, filtered by channel and sorted newest first. */
export function mergeInboxItems(
  ehfs: readonly IncomingEhfSummary[],
  mails: readonly IncomingMailSummary[],
  source: SourceFilter,
): UnifiedInboxItem[] {
  const combined: UnifiedInboxItem[] = [];
  if (source === 'alle' || source === 'ehf') {
    for (const ehf of ehfs) {
      combined.push({
        source: 'ehf',
        key: `ehf-${ehf.id}`,
        id: ehf.id,
        receivedAt: ehf.received_at,
        ehf,
      });
    }
  }
  if (source === 'alle' || source === 'epost') {
    for (const mail of mails) {
      combined.push({
        source: 'epost',
        key: `epost-${mail.id}`,
        id: mail.id,
        receivedAt: mail.received_at,
        mail,
      });
    }
  }
  combined.sort((a, b) => {
    const cmp = b.receivedAt.localeCompare(a.receivedAt);
    if (cmp !== 0) return cmp;
    if (a.source !== b.source) return a.source === 'ehf' ? -1 : 1;
    return b.id - a.id;
  });
  return combined;
}

export function trustBadge(trust: SenderTrust): TrustBadgeInfo {
  switch (trust) {
    case 'egen_opplasting':
      return { label: 'Egen opplasting', shortLabel: 'Egen opplasting', tone: 'ok' };
    case 'egen_bruker':
      return { label: 'Egen bruker', shortLabel: 'Egen bruker', tone: 'ok' };
    case 'godkjent':
      return { label: 'Godkjent avsender', shortLabel: 'Godkjent', tone: 'ok' };
    case 'advarsel':
      return { label: 'Sikkerhetsvarsel', shortLabel: 'Advarsel', tone: 'danger' };
    case 'ukjent':
      return { label: 'Ukjent avsender', shortLabel: 'Ukjent', tone: 'warn' };
  }
}

export function authResultBadge(result: string | null): AuthBadgeInfo {
  switch ((result ?? '').toLowerCase()) {
    case 'pass':
      return { label: 'OK', tone: 'ok' };
    case 'fail':
      return { label: 'Feilet', tone: 'danger' };
    case 'softfail':
      return { label: 'Svak feil', tone: 'warn' };
    case 'neutral':
    case 'none':
    case 'permerror':
    case 'temperror':
      return { label: result ?? 'Ikke sjekket', tone: 'muted' };
    default:
      return { label: 'Ikke sjekket', tone: 'muted' };
  }
}

export function senderPolicyLabel(policy: SenderPolicy): string {
  return policy === 'kun_godkjente' ? 'Kun godkjente avsendere' : 'Alle med avsendervarsel';
}

export function formatSenderDisplay(mail: Pick<IncomingMailSummary, 'sender_name' | 'sender_email'>): string {
  const name = mail.sender_name?.trim();
  if (name && name.toLowerCase() !== mail.sender_email.toLowerCase()) {
    return `${name} <${mail.sender_email}>`;
  }
  return mail.sender_email;
}

export function extractSenderDomainRule(email: string): string | null {
  const idx = email.lastIndexOf('@');
  if (idx < 0 || idx === email.length - 1) return null;
  const host = email.slice(idx + 1).trim().toLowerCase();
  return host.includes('.') ? `@${host}` : null;
}

export function formatByteSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1).replace('.', ',')} MB`;
}

export function parseSourceFilter(raw: string | null | undefined): SourceFilter {
  if (raw === 'ehf' || raw === 'epost' || raw === 'alle') return raw;
  return 'alle';
}

export function parseInboxFilter(raw: string | null | undefined): InboxStatusFilter {
  if (raw === 'ny' || raw === 'bokfort' || raw === 'avvist' || raw === 'spam' || raw === 'alle') {
    return raw;
  }
  return 'ny';
}

/** Whether ``senderEmail`` is already trusted as a company member or via exact/domain allowlist. */
export function isSenderApproved(
  senderEmail: string,
  settings: Pick<InboundEmailSettings, 'member_emails' | 'allowed_senders'> | null,
): boolean {
  if (settings === null) return false;
  const normalised = senderEmail.trim().toLowerCase();
  if (!normalised) return false;
  if (settings.member_emails.some((m) => m.toLowerCase() === normalised)) return true;
  for (const rawRule of settings.allowed_senders) {
    const rule = rawRule.trim().toLowerCase();
    if (!rule) continue;
    if (rule.startsWith('@')) {
      if (normalised.endsWith(rule)) return true;
    } else if (normalised === rule) {
      return true;
    }
  }
  return false;
}

/** Whole days left before a quarantined Søppelpost item is auto-deleted, or null. */
export function spamDaysRemaining(
  spamExpiresAt: string | null | undefined,
  now: Date = new Date(),
): number | null {
  if (!spamExpiresAt) return null;
  const parsed = Date.parse(spamExpiresAt);
  if (Number.isNaN(parsed)) return null;
  const diffMs = parsed - now.getTime();
  return Math.max(0, Math.ceil(diffMs / (24 * 60 * 60 * 1000)));
}

/** Short retention countdown label for a row or detail banner in Søppelpost. */
export function spamExpiryShortLabel(
  spamExpiresAt: string | null | undefined,
  now: Date = new Date(),
): string {
  const days = spamDaysRemaining(spamExpiresAt, now);
  if (days === null) return 'Slettes automatisk etter 30 dager';
  if (days <= 1) return 'Slettes innen 1 dag';
  return `Slettes om ${days} dager`;
}

/** Human-readable Bokmål explanation for why an item in Innboks was flagged as a possible duplicate. */
export function duplicateReasonLabel(reason: DuplicateReason): string {
  switch (reason) {
    case 'same_file':
      return 'Identisk fil (samme filinnhold) finnes allerede i Innboks eller på et bokført bilag.';
    case 'same_email_body':
      return 'Samme e-postinnhold er mottatt tidligere de siste 30 dagene.';
    case 'same_invoice_number':
      return 'Samme leverandør og fakturanummer finnes allerede i Innboks.';
    case 'same_amount_and_date':
      return 'Samme leverandør, beløp og dato finnes allerede i Innboks.';
  }
}

/** Whether temporary bulk-import mode is currently active (bulk_import_until is in the future). */
export function isBulkImportActive(
  bulkImportUntil: string | null | undefined,
  now: Date = new Date(),
): boolean {
  if (!bulkImportUntil) return false;
  const parsed = Date.parse(bulkImportUntil);
  return !Number.isNaN(parsed) && parsed > now.getTime();
}

export interface DetailQueryTarget {
  source: 'ehf' | 'epost';
  id: number;
}

/** Parse `?ehf=<id>` or `?epost=<id>` from URL search params for direct fullscreen opening. */
export function parseDetailTarget(params: URLSearchParams): DetailQueryTarget | null {
  const ehfRaw = params.get('ehf');
  if (ehfRaw !== null && /^\d+$/.test(ehfRaw)) {
    const id = Number(ehfRaw);
    if (Number.isSafeInteger(id) && id > 0) return { source: 'ehf', id };
  }
  const mailRaw = params.get('epost');
  if (mailRaw !== null && /^\d+$/.test(mailRaw)) {
    const id = Number(mailRaw);
    if (Number.isSafeInteger(id) && id > 0) return { source: 'epost', id };
  }
  return null;
}

/**
 * Pick the next unhandled (`ny`) invoice to step to from the current item.
 *
 * - If the current item is still in `unreadItems`, advance to the item right
 *   after it, wrapping around to the start if it is the last item.
 * - If the current item is no longer in `unreadItems` (e.g. just booked or
 *   dismissed, or viewing a previously booked/dismissed invoice), pick the item
 *   at `preferredIndex` (clamped/wrapped) so stepping continues smoothly in order.
 * - Never returns the item already open (`currentKey`).
 */
export function findNextUnreadItem(
  unreadItems: readonly UnifiedInboxItem[],
  currentKey: string | null,
  preferredIndex = 0,
): UnifiedInboxItem | null {
  if (unreadItems.length === 0) return null;

  if (currentKey !== null) {
    const currentIdx = unreadItems.findIndex((item) => item.key === currentKey);
    if (currentIdx !== -1) {
      if (unreadItems.length <= 1) return null;
      return unreadItems[(currentIdx + 1) % unreadItems.length] ?? null;
    }
  }

  const startIdx =
    preferredIndex >= 0 && preferredIndex < unreadItems.length ? preferredIndex : 0;
  return unreadItems[startIdx] ?? null;
}

/** Number of unread (`ny`) invoices other than the currently open item. */
export function countOtherUnreadItems(
  unreadItems: readonly UnifiedInboxItem[],
  currentKey: string | null,
): number {
  if (currentKey === null) return unreadItems.length;
  return unreadItems.reduce((acc, item) => (item.key === currentKey ? acc : acc + 1), 0);
}

/** Count pill beside «Innboks» in the menu. Empty at 0 so the badge hides. */
export function incomingBadge(count: number): string {
  if (!Number.isFinite(count) || count <= 0) return '';
  const whole = Math.floor(count);
  return whole > 99 ? '99+' : String(whole);
}

/** Accessible label / tooltip for the «Innboks» count badge. */
export function incomingBadgeTitle(count: number): string {
  if (!Number.isFinite(count) || count <= 0) return '';
  const whole = Math.floor(count);
  return whole === 1
    ? '1 ubehandlet faktura i Innboks'
    : `${whole} ubehandlede fakturaer i Innboks`;
}
