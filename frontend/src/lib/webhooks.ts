/**
 * Pure helpers for outbound webhooks management (/webhooks/).
 *
 * Kept free of DOM and network calls so event catalogues, status labels,
 * client-side URL hygiene hints, and error translations can be unit-tested
 * directly under Vitest.
 */

import type { WebhookDeliveryStatus, WebhookEventType } from './api';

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

/**
 * Advisory client-side pre-check for webhook URLs before calling the backend.
 *
 * The backend enforces the full SSRF guard (including IP ranges and DNS
 * verification); this helper only catches obvious typos early for better UX.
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
  const host = parsed.hostname.toLowerCase();
  if (!host || host === 'localhost' || host.endsWith('.localhost') || !host.includes('.')) {
    return 'Bruk et offentlig domenenavn (ikke localhost eller interne adresser).';
  }
  return null;
}
