import { describe, expect, it } from 'vitest';
import {
  WEBHOOK_EVENT_OPTIONS,
  deliveryErrorLabel,
  deliveryStatusPresentation,
  validateWebhookUrlClient,
  webhookEventLabel,
} from './webhooks';

describe('webhook event catalogue and labels', () => {
  it('exposes the twelve closed-set business events plus test event label', () => {
    expect(WEBHOOK_EVENT_OPTIONS.map((o) => o.value)).toEqual([
      'faktura.utstedt',
      'faktura.betalt',
      'faktura.kreditert',
      'faktura.sendt',
      'bilag.bokfort',
      'leverandorfaktura.bokfort',
      'leverandorfaktura.betalt',
      'innkommende.mottatt',
      'periodelas.endret',
      'bank.transaksjoner_synkronisert',
      'bank.betaling_oppdatert',
      'bank.samtykke_utloper',
    ]);
    expect(webhookEventLabel('faktura.utstedt')).toBe('Faktura utstedt');
    expect(webhookEventLabel('faktura.kreditert')).toBe('Faktura kreditert');
    expect(webhookEventLabel('leverandorfaktura.betalt')).toBe('Leverandørfaktura betalt');
    expect(webhookEventLabel('bank.transaksjoner_synkronisert')).toBe('Banktransaksjoner synkronisert');
    expect(webhookEventLabel('bank.betaling_oppdatert')).toBe('Bankbetaling oppdatert');
    expect(webhookEventLabel('bank.samtykke_utloper')).toBe('Banksamtykke utløper');
    expect(webhookEventLabel('webhook.test')).toBe('Test-hendelse');
    expect(webhookEventLabel('ukjent')).toBe('ukjent');
  });
});

describe('deliveryStatusPresentation and deliveryErrorLabel', () => {
  it('maps statuses to Bokmal labels and tones', () => {
    expect(deliveryStatusPresentation('delivered')).toEqual({ label: 'Levert', tone: 'ok' });
    expect(deliveryStatusPresentation('failed')).toEqual({ label: 'Feilet', tone: 'err' });
    expect(deliveryStatusPresentation('queued')).toEqual({ label: 'I kø', tone: 'muted' });
    expect(deliveryStatusPresentation(null)).toEqual({ label: 'Ingen leveringer', tone: 'muted' });
  });

  it('translates delivery error codes clearly', () => {
    expect(deliveryErrorLabel('ssrf_blocked', null)).toContain('sikkerhetssjekk');
    expect(deliveryErrorLabel('redirect_rejected', 302)).toBe('Videresending avvist (HTTP 302)');
    expect(deliveryErrorLabel('timeout', null)).toBe('Tidsavbrudd mot mottaker');
    expect(deliveryErrorLabel('http_502', 502)).toBe('Mottaker svarte HTTP 502');
    expect(deliveryErrorLabel(null, 200)).toBe('HTTP 200');
  });
});

describe('validateWebhookUrlClient', () => {
  it('accepts public HTTPS URLs', () => {
    expect(validateWebhookUrlClient('https://hooks.example.no/myntos')).toBeNull();
  });

  it('rejects HTTP, credentials, localhost, and single-label hosts', () => {
    expect(validateWebhookUrlClient('')).not.toBeNull();
    expect(validateWebhookUrlClient('http://hooks.example.no/myntos')).not.toBeNull();
    expect(validateWebhookUrlClient('https://user:pw@hooks.example.no/myntos')).not.toBeNull();
    expect(validateWebhookUrlClient('https://localhost/hook')).not.toBeNull();
    expect(validateWebhookUrlClient('https://metadata/hook')).not.toBeNull();
  });
});
