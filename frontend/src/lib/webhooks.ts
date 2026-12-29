/**
 * Pure helpers for outbound webhooks management (/webhooks/).
 *
 * Kept free of DOM and network calls so event catalogues, status labels,
 * client-side URL hygiene hints, and error translations can be unit-tested
 * directly under Vitest.
 */

import type { WebhookDeliveryStatus, WebhookEventType } from './api';
import { isEnglish } from './i18n';

export interface WebhookEventOption {
  value: WebhookEventType;
  label: string;
  description: string;
}

/** Closed set of subscribable business events, matching backend WEBHOOK_EVENTS. */
export const WEBHOOK_EVENT_OPTIONS: readonly WebhookEventOption[] = [
  {
    value: 'faktura.utstedt',
    label: 'Faktura utstedt',
    description: 'Når en salgsfaktura blir utstedt og bokført.',
  },
  {
    value: 'faktura.betalt',
    label: 'Faktura betalt',
    description: 'Når en innbetaling registreres på en faktura.',
  },
  {
    value: 'faktura.kreditert',
    label: 'Faktura kreditert',
    description: 'Når en hel eller delvis kreditnota utstedes.',
  },
  {
    value: 'faktura.sendt',
    label: 'Faktura sendt (EHF)',
    description: 'Når en faktura sendes elektronisk over Peppol.',
  },
  {
    value: 'bilag.bokfort',
    label: 'Bilag bokført',
    description: 'Når et nytt bilag føres (betaling, sammensatt eller manuelt bilag).',
  },
  {
    value: 'leverandorfaktura.bokfort',
    label: 'Leverandørfaktura bokført',
    description: 'Når en leverandørfaktura eller kreditnota føres på 2400.',
  },
  {
    value: 'leverandorfaktura.betalt',
    label: 'Leverandørfaktura betalt',
    description: 'Når en betaling registreres mot en leverandørfaktura.',
  },
  {
    value: 'innkommende.mottatt',
    label: 'Innkommende bilag mottatt',
    description: 'Når en EHF-faktura eller e-postfaktura lander i Innboks.',
  },
  {
    value: 'periodelas.endret',
    label: 'Periodelås endret',
    description: 'Når en regnskapsmåned låses eller låses opp.',
  },
  {
    value: 'bank.transaksjoner_synkronisert',
    label: 'Banktransaksjoner synkronisert',
    description: 'Når nye bokførte transaksjoner hentes fra tilkoblet bankkonto (PSD2).',
  },
  {
    value: 'bank.betaling_oppdatert',
    label: 'Bankbetaling oppdatert',
    description: 'Når en PSD2-betaling eller lønnsutbetaling endrer status i banken.',
  },
  {
    value: 'bank.samtykke_utloper',
    label: 'Banksamtykke utløper',
    description: 'Når et PSD2-banksamtykke nærmer seg utløp eller er utløpt.',
  },
];

const EVENT_LABELS: Readonly<Record<string, string>> = {
  ...Object.fromEntries(WEBHOOK_EVENT_OPTIONS.map((opt) => [opt.value, opt.label])),
  'webhook.test': 'Test-hendelse',
};

/** Human-readable Bokmål label for a webhook event type. */
export function webhookEventLabel(eventType: string): string {
  return EVENT_LABELS[eventType] ?? eventType;
}

export interface DeliveryStatusPresentation {
  label: string;
  tone: 'ok' | 'err' | 'muted';
}

/** Map backend delivery status to Bokmål badge label and tone. */
export function deliveryStatusPresentation(
  status: WebhookDeliveryStatus | null,
): DeliveryStatusPresentation {
  switch (status) {
    case 'delivered':
      return { label: 'Levert', tone: 'ok' };
    case 'failed':
      return { label: 'Feilet', tone: 'err' };
    case 'queued':
      return { label: 'I kø', tone: 'muted' };
    default:
      return { label: 'Ingen leveringer', tone: 'muted' };
  }
}

/** Translate backend delivery error codes into concise Bokmål explanations. */
export function deliveryErrorLabel(errorCode: string | null, httpStatus: number | null): string {
  if (!errorCode) {
    return httpStatus !== null ? `HTTP ${httpStatus}` : '-';
  }
  if (errorCode === 'ssrf_blocked') return 'Blokkert av sikkerhetssjekk (privat/lokal adresse)';
  if (errorCode === 'redirect_rejected') {
    return httpStatus !== null ? `Videresending avvist (HTTP ${httpStatus})` : 'Videresending avvist';
  }
  if (errorCode === 'timeout') return 'Tidsavbrudd mot mottaker';
  if (errorCode === 'network_error') return 'Kunne ikke koble til mottaker';
  if (errorCode.startsWith('http_')) return `Mottaker svarte HTTP ${errorCode.slice(5)}`;
  return errorCode;
}

const BLOCKED_HOST_EXACT = new Set(['localhost', 'localhost.localdomain', 'ip6-localhost']);
const BLOCKED_HOST_SUFFIXES = [
  '.localhost',
  '.local',
  '.internal',
  '.localdomain',
  '.home.arpa',
];

function isBlockedIpv4Literal(host: string): boolean {
  const match = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
  if (match === null) return false;
  const octets = match.slice(1).map((part) => Number(part));
  if (octets.some((n) => !Number.isInteger(n) || n < 0 || n > 255)) return true;
  const [a, b] = octets as [number, number, number, number];
  return (
    a === 0 || // 0.0.0.0/8 unspecified
    a === 10 || // 10.0.0.0/8 RFC 1918
    a === 127 || // 127.0.0.0/8 loopback
    (a === 100 && b >= 64 && b <= 127) || // 100.64.0.0/10 CGNAT
    (a === 169 && b === 254) || // 169.254.0.0/16 link-local / cloud metadata
    (a === 172 && b >= 16 && b <= 31) || // 172.16.0.0/12 RFC 1918
    (a === 192 && b === 168) || // 192.168.0.0/16 RFC 1918
    a >= 224 // multicast & reserved
  );
}

/**
 * Advisory client-side pre-check for webhook URLs before calling the backend.
 *
 * The backend enforces the full SSRF guard (including IP ranges and DNS
 * verification); this helper only catches obvious typos and private/local
 * addresses early for better UX.
 */
export function validateWebhookUrlClient(rawUrl: string): string | null {
  const cleaned = rawUrl.trim();
  if (!cleaned) return 'Skriv inn en HTTPS-adresse for mottakeren.';
  let parsed: URL;
  try {
    parsed = new URL(cleaned);
  } catch {
    return 'Adressen er ikke en gyldig URL (må begynne med https://).';
  }
  if (parsed.protocol !== 'https:') {
    return 'Webhook-adressen må bruke https:// (kryptert tilkobling).';
  }
  if (parsed.username || parsed.password) {
    return 'Adressen kan ikke inneholde brukernavn eller passord.';
  }
  const host = parsed.hostname.replace(/\.+$/, '').toLowerCase();
  if (
    !host ||
    BLOCKED_HOST_EXACT.has(host) ||
    BLOCKED_HOST_SUFFIXES.some((suffix) => host.endsWith(suffix)) ||
    !host.includes('.') ||
    isBlockedIpv4Literal(host)
  ) {
    return 'Bruk et offentlig domenenavn (ikke localhost eller interne adresser).';
  }
  return null;
}

const EVENT_EN: Readonly<Record<string, { label: string; description: string }>> = {
  'faktura.utstedt': {
    label: 'Invoice issued',
    description: 'When a sales invoice is issued and booked.',
  },
  'faktura.betalt': {
    label: 'Invoice paid',
    description: 'When a payment is recorded on an invoice.',
  },
  'faktura.kreditert': {
    label: 'Invoice credited',
    description: 'When a full or partial credit note is issued.',
  },
  'faktura.sendt': {
    label: 'Invoice sent (EHF)',
    description: 'When an invoice is sent electronically over Peppol.',
  },
  'bilag.bokfort': {
    label: 'Voucher booked',
    description: 'When a new voucher is posted (payment, compound, or manual voucher).',
  },
  'leverandorfaktura.bokfort': {
    label: 'Supplier invoice booked',
    description: 'When a supplier invoice or credit note is posted to account 2400.',
  },
  'leverandorfaktura.betalt': {
    label: 'Supplier invoice paid',
    description: 'When a payment is recorded against a supplier invoice.',
  },
  'innkommende.mottatt': {
    label: 'Incoming document received',
    description: 'When an EHF invoice or email invoice arrives in Received.',
  },
  'periodelas.endret': {
    label: 'Period lock changed',
    description: 'When an accounting month is locked or unlocked.',
  },
  'bank.transaksjoner_synkronisert': {
    label: 'Bank transactions synced',
    description: 'When new booked transactions are fetched from a linked bank account (PSD2).',
  },
  'bank.betaling_oppdatert': {
    label: 'Bank payment updated',
    description: 'When a PSD2 payment or payroll disbursement changes status at the bank.',
  },
  'bank.samtykke_utloper': {
    label: 'Bank consent expiring',
    description: 'When a PSD2 bank consent is nearing expiry or has expired.',
  },
  'webhook.test': {
    label: 'Test event',
    description: 'Manual test ping sent from Myntos.',
  },
};

export function localizedWebhookEventLabel(eventType: string): string {
  if (!isEnglish()) return webhookEventLabel(eventType);
  return EVENT_EN[eventType]?.label ?? eventType;
}

export function localizedWebhookEventDescription(eventType: string, fallbackNb: string): string {
  if (!isEnglish()) return fallbackNb;
  return EVENT_EN[eventType]?.description ?? fallbackNb;
}

export function localizedDeliveryStatus(
  status: WebhookDeliveryStatus | null,
): DeliveryStatusPresentation {
  const base = deliveryStatusPresentation(status);
  if (!isEnglish()) return base;
  switch (status) {
    case 'delivered':
      return { label: 'Delivered', tone: 'ok' };
    case 'failed':
      return { label: 'Failed', tone: 'err' };
    case 'queued':
      return { label: 'Queued', tone: 'muted' };
    default:
      return { label: 'No deliveries', tone: 'muted' };
  }
}

export function localizedDeliveryError(
  errorCode: string | null,
  httpStatus: number | null,
): string {
  if (!isEnglish()) return deliveryErrorLabel(errorCode, httpStatus);
  if (!errorCode) return httpStatus !== null ? `HTTP ${httpStatus}` : '-';
  if (errorCode === 'ssrf_blocked') return 'Blocked by security check (private/local address)';
  if (errorCode === 'redirect_rejected') {
    return httpStatus !== null ? `Redirect rejected (HTTP ${httpStatus})` : 'Redirect rejected';
  }
  if (errorCode === 'timeout') return 'Timed out waiting for receiver';
  if (errorCode === 'network_error') return 'Could not connect to receiver';
  if (errorCode.startsWith('http_')) return `Receiver returned HTTP ${errorCode.slice(5)}`;
  return errorCode;
}

export function localizedWebhookUrlValidation(rawUrl: string): string | null {
  const err = validateWebhookUrlClient(rawUrl);
  if (err === null || !isEnglish()) return err;
  const cleaned = rawUrl.trim();
  if (!cleaned) return 'Enter an HTTPS URL for the receiver.';
  let parsed: URL;
  try {
    parsed = new URL(cleaned);
  } catch {
    return 'The address is not a valid URL (must start with https://).';
  }
  if (parsed.protocol !== 'https:') {
    return 'The webhook URL must use https:// (encrypted connection).';
  }
  if (parsed.username || parsed.password) {
    return 'The URL cannot include a username or password.';
  }
  return 'Use a public domain name (not localhost or internal addresses).';
}
