/**
 * Pure presentation helpers for read-only company mailbox connections used by
 * Myntos KI (Microsoft Graph Mail.Read and encrypted IMAP).
 *
 * Kept outside the `.astro` page so every status badge, callback error marker,
 * and URL cleanup invariant is directly tested by `pnpm test`.
 */

import type { KiMailbox, KiMailboxProvider } from './api';

export interface MailboxStatusBadge {
  text: string;
  tone: 'ok' | 'warn' | 'off';
}

export interface MailboxCallbackBanner {
  text: string;
  tone: 'ok' | 'error';
}

export const MAILBOX_CALLBACK_ERRORS: Readonly<Record<string, string>> = {
  avbrutt: 'Microsoft-tilkoblingen ble avbrutt før den ble fullført.',
  microsoft_avvist: 'Microsoft avviste tilkoblingen. Kontroller at kontoen har tilgang til e-post.',
  ikke_innlogget: 'Logg inn i Myntos igjen og start Microsoft-tilkoblingen på nytt.',
  ugyldig_svar: 'Svaret fra Microsoft var ufullstendig. Prøv å koble til på nytt.',
  annen_nettleser: 'Tilkoblingen ble åpnet i en annen nettleser eller økt. Start på nytt fra denne siden.',
  utlopt: 'Tilkoblingslenken utløp eller var allerede brukt. Start på nytt.',
  grense_nadd: 'Selskapet har allerede nådd grensen for antall tilkoblede e-postbokser.',
  tilkobling_feilet: 'Klarte ikke å fullføre tilkoblingen mot Microsoft 365 / Outlook. Prøv igjen.',
};

export function providerLabel(provider: KiMailboxProvider): string {
  return provider === 'microsoft' ? 'Microsoft 365 / Outlook' : 'IMAP';
}

export function mailboxStatusBadge(mailbox: KiMailbox): MailboxStatusBadge {
  if (!mailbox.enabled) {
    return { text: 'Pauset', tone: 'off' };
  }
  if (mailbox.last_error) {
    return { text: 'Feil', tone: 'warn' };
  }
  return { text: 'Aktiv', tone: 'ok' };
}

export function mailboxTechnicalSummary(mailbox: KiMailbox): string {
  if (mailbox.provider === 'microsoft') {
    return 'Microsoft Graph (kun lesetilgang · Mail.Read)';
  }
  const host = mailbox.imap_host ?? 'ukjent tjener';
  const port = mailbox.imap_port ?? 993;
  const tls = mailbox.imap_use_ssl ? 'SSL/TLS' : 'STARTTLS';
  const folder = mailbox.imap_folder ?? 'INBOX';
  const hint = mailbox.credential_hint ? ` · passord ${mailbox.credential_hint}` : '';
  return `${host}:${port} (${tls}) · mappe ${folder}${hint}`;
}

export function readMailboxCallbackBanner(search: string): MailboxCallbackBanner | null {
  const params = new URLSearchParams(search);
  const connected = params.get('epost_koblet');
  if (connected === 'microsoft') {
    return {
      text: 'Microsoft 365 / Outlook-postboksen er koblet til med lesetilgang for Myntos KI.',
      tone: 'ok',
    };
  }
  const errCode = params.get('epost_feil');
  if (errCode) {
    return {
      text:
        MAILBOX_CALLBACK_ERRORS[errCode] ??
        'Kunne ikke koble til e-postboksen. Prøv igjen fra denne siden.',
      tone: 'error',
    };
  }
  return null;
}

export function hasMailboxCallbackParams(search: string): boolean {
  const params = new URLSearchParams(search);
  return params.has('epost_koblet') || params.has('epost_feil');
}

export function cleanMailboxCallbackUrl(href: string): string {
  const parsed = new URL(href);
  parsed.searchParams.delete('epost_koblet');
  parsed.searchParams.delete('epost_feil');
  const query = parsed.searchParams.toString();
  return `${parsed.pathname}${query ? `?${query}` : ''}${parsed.hash}`;
}
