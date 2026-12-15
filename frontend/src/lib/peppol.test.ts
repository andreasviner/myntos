/**
 * Sending and receiving EHF over Peppol, as the invoice, company and inbox pages say it.
 */

import { beforeEach, describe, expect, it } from 'vitest';

import type { EhfSending, PeppolStanding } from './api';
import {
  clearPendingEhfSetup,
  defaultSetupMode,
  delivery,
  deliverySentence,
  dismissEhfNudge,
  ehfQuotaSentence,
  externalReceivingConflictHint,
  externalReceivingState,
  incomingStatusLabel,
  isEhfNudgeDismissed,
  isReceivingConflictCode,
  needsReceivingNudge,
  needsSetupGate,
  receivingSentence,
  rememberPendingEhfSetup,
  sendable,
  sendingLabel,
  sendingSentence,
  setupOutcomeSentence,
  standingSentence,
  takePendingEhfSetup,
} from './peppol';

const READY: PeppolStanding = {
  available: true,
  company_confirmed: true,
  registered: true,
  verified: true,
  can_send: true,
  can_receive: false,
};

function sending(status: EhfSending['status'], message: string | null = null): EhfSending {
  return {
    status,
    recipient: '0192:910000012',
    sent_at: '2026-11-25T10:00:00Z',
    status_checked_at: null,
    failure_category: status === 'failed' ? 'transport' : null,
    failure_message: message,
  };
}

const ISSUED = {
  status: 'utstedt',
  has_ehf: true,
  buyer_orgnr: '910000012',
  ehf_sending: null as EhfSending | null,
};

describe('sendable', () => {
  it('offers an issued invoice to a business once the company can send', () => {
    expect(sendable(ISSUED, READY)).toBe(true);
  });

  it('never offers an invoice again that went, unless it failed', () => {
    expect(sendable({ ...ISSUED, ehf_sending: sending('pending') }, READY)).toBe(false);
    expect(sendable({ ...ISSUED, ehf_sending: sending('delivered') }, READY)).toBe(false);
    expect(sendable({ ...ISSUED, ehf_sending: sending('failed') }, READY)).toBe(true);
  });

  it('offers nothing before the company can send, or to a buyer without an orgnr', () => {
    expect(sendable(ISSUED, null)).toBe(false);
    expect(sendable(ISSUED, { ...READY, verified: false, can_send: false })).toBe(false);
    expect(sendable({ ...ISSUED, buyer_orgnr: null }, READY)).toBe(false);
    expect(sendable({ ...ISSUED, status: 'utkast', has_ehf: false }, READY)).toBe(false);
  });

  it('never offers EHF sending for already-paid, credited, or written-off invoices', () => {
    expect(sendable({ ...ISSUED, payment_state: 'ubetalt' }, READY)).toBe(true);
    expect(sendable({ ...ISSUED, payment_state: 'delvis_betalt' }, READY)).toBe(true);
    expect(sendable({ ...ISSUED, payment_state: null }, READY)).toBe(true);
    expect(sendable({ ...ISSUED, payment_state: 'betalt' }, READY)).toBe(false);
    expect(sendable({ ...ISSUED, payment_state: 'kreditert' }, READY)).toBe(false);
    expect(sendable({ ...ISSUED, payment_state: 'tapsfort' }, READY)).toBe(false);
  });
});

const BUSINESS = { buyer_name: 'Kunde AS', buyer_orgnr: '910000012', buyer_is_business: true };

describe('delivery', () => {
  it('sends to a business on Peppol, and when the lookup could not be made', () => {
    expect(delivery(BUSINESS, READY, true)).toBe('ehf');
    expect(delivery(BUSINESS, READY, null)).toBe('ehf');
  });

  it('leaves the PDF to the person when the customer is not on Peppol', () => {
    expect(delivery(BUSINESS, READY, false)).toBe('not-on-peppol');
  });

  it('says so when a business customer meets a company that cannot send yet', () => {
    const unregistered = { ...READY, registered: false, verified: false, can_send: false };
    expect(delivery(BUSINESS, unregistered, null)).toBe('not-registered');
    expect(delivery({ ...BUSINESS, buyer_is_business: false }, unregistered, null)).toBe('pdf');
  });

  it('has nothing to send without an orgnr or an access point', () => {
    expect(delivery({ ...BUSINESS, buyer_orgnr: null }, READY, null)).toBe('pdf');
    expect(delivery(BUSINESS, { ...READY, available: false, can_send: false }, true)).toBe('pdf');
    expect(delivery(BUSINESS, null, true)).toBe('pdf');
  });
});

describe('deliverySentence', () => {
  it('names the customer and the address before the press that sends', () => {
    const sentence = deliverySentence('ehf', BUSINESS, '2027-01-01');
    expect(sentence).toContain('Kunde AS (910000012)');
    expect(sentence).toContain('kan ikke kalles tilbake');
  });

  it('names the date the law starts from and requires setup when the company cannot send', () => {
    const sentence = deliverySentence('not-registered', BUSINESS, '2027-01-01');
    expect(sentence).toContain('2027');
    expect(sentence).toContain('Sett opp e-faktura');
  });

  it('says nothing where there is nothing to say', () => {
    expect(deliverySentence('pdf', BUSINESS, '2027-01-01')).toBeNull();
  });
});

describe('needsSetupGate', () => {
  it('gates invoicing only when Peppol is available and sending is not yet set up', () => {
    expect(needsSetupGate(null)).toBe(false);
    expect(needsSetupGate({ ...READY, available: false, can_send: false })).toBe(false);
    expect(needsSetupGate(READY)).toBe(false);
    expect(needsSetupGate({ ...READY, registered: false, verified: false, can_send: false })).toBe(
      true,
    );
    expect(
      needsSetupGate({
        ...READY,
        company_confirmed: false,
        registered: false,
        verified: false,
        can_send: false,
      }),
    ).toBe(true);
  });
});

describe('sendingLabel, sendingSentence and incomingStatusLabel', () => {
  it('says nothing about an invoice that was never sent', () => {
    expect(sendingLabel(null)).toBeNull();
  });

  it('quotes the access point when a send failed', () => {
    expect(sendingLabel(sending('failed'))).toBe('EHF kom ikke fram');
    expect(sendingSentence(sending('failed', 'rejected by receiver'))).toContain(
      '«rejected by receiver»',
    );
  });

  it('does not claim delivery before the receipt', () => {
    expect(sendingLabel(sending('pending'))).toBe('Sendt som EHF');
    expect(sendingSentence(sending('pending'))).toContain('venter på kvittering');
  });

  it('labels each incoming EHF status in Norwegian', () => {
    expect(incomingStatusLabel('ny')).toBe('Ny');
    expect(incomingStatusLabel('bokfort')).toBe('Bokført');
    expect(incomingStatusLabel('avvist')).toBe('Avvist');
  });
});

describe('standingSentence and receivingSentence', () => {
  it('shows no step when the installation has no access point', () => {
    expect(standingSentence({ ...READY, available: false })).toBeNull();
    expect(receivingSentence({ ...READY, available: false })).toBeNull();
  });

  it('names only the first missing step for sending', () => {
    const unconfirmed = {
      ...READY,
      company_confirmed: false,
      registered: false,
      verified: false,
      can_send: false,
    };
    expect(standingSentence(unconfirmed)).toContain('ID-porten');
    expect(receivingSentence(unconfirmed)).toBeNull();
    const unregistered = { ...unconfirmed, company_confirmed: true };
    expect(standingSentence(unregistered)).toContain('ikke registrert');
    expect(standingSentence(READY)).toContain('sendes som EHF når de utstedes');
  });

  it('explains inbox routing before receiving is enabled and points to Mottatt once on', () => {
    const off = receivingSentence(READY);
    const on = receivingSentence({ ...READY, can_receive: true });
    expect(off).toContain('annet regnskapsprogram');
    expect(on).toContain('Mottatt');
    expect(on).toContain('innen et kvarter');
  });

  it('avoids Peppol and ELMA transport jargon in user-facing sentences', () => {
    const unconfirmed = {
      ...READY,
      company_confirmed: false,
      registered: false,
      verified: false,
      can_send: false,
    };
    const unregistered = { ...unconfirmed, company_confirmed: true };
    const sentences = [
      sendingSentence(sending('pending')),
      sendingSentence(sending('delivered')),
      sendingSentence(sending('failed', 'rejected')),
      deliverySentence('ehf', BUSINESS, '2027-01-01'),
      deliverySentence('not-on-peppol', BUSINESS, '2027-01-01'),
      deliverySentence('not-registered', BUSINESS, '2027-01-01'),
      standingSentence(unconfirmed),
      standingSentence(unregistered),
      standingSentence(READY),
      receivingSentence(READY),
      receivingSentence({ ...READY, can_receive: true }),
      externalReceivingConflictHint(),
      setupOutcomeSentence({ canReceive: true, receivingConflictFallback: false }),
      setupOutcomeSentence({
        canReceive: true,
        receivingConflictFallback: false,
        confirmedNow: true,
      }),
      setupOutcomeSentence({ canReceive: false, receivingConflictFallback: true }),
      setupOutcomeSentence({ canReceive: false, receivingConflictFallback: false }),
    ].filter((s): s is string => s !== null);

    for (const sentence of sentences) {
      expect(sentence).not.toMatch(/peppol|elma/i);
    }
  });
});

describe('EHF setup defaults, nudges and resume helpers', () => {
  const memSession = new Map<string, string>();
  const memLocal = new Map<string, string>();

  beforeEach(() => {
    memSession.clear();
    memLocal.clear();
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        sessionStorage: {
          getItem: (k: string) => memSession.get(k) ?? null,
          setItem: (k: string, v: string) => void memSession.set(k, v),
          removeItem: (k: string) => void memSession.delete(k),
        },
        localStorage: {
          getItem: (k: string) => memLocal.get(k) ?? null,
          setItem: (k: string, v: string) => void memLocal.set(k, v),
          removeItem: (k: string) => void memLocal.delete(k),
        },
      },
    });
  });

  it('defaults to send + receive when free or unknown, and send-only when already taken elsewhere', () => {
    expect(externalReceivingState(false)).toBe('free');
    expect(externalReceivingState(true)).toBe('taken');
    expect(externalReceivingState(null)).toBe('unknown');

    expect(defaultSetupMode('free')).toBe('send_and_receive');
    expect(defaultSetupMode('unknown')).toBe('send_and_receive');
    expect(defaultSetupMode('taken')).toBe('send_only');
  });

  it('nudges only admins of non-sandbox companies without receiving enabled', () => {
    expect(needsReceivingNudge(READY, { isSandbox: false, canManage: true })).toBe(true);
    expect(
      needsReceivingNudge({ ...READY, can_receive: true }, { isSandbox: false, canManage: true }),
    ).toBe(false);
    expect(
      needsReceivingNudge({ ...READY, available: false }, { isSandbox: false, canManage: true }),
    ).toBe(false);
    expect(needsReceivingNudge(READY, { isSandbox: true, canManage: true })).toBe(false);
    expect(needsReceivingNudge(READY, { isSandbox: false, canManage: false })).toBe(false);
    expect(needsReceivingNudge(null, { isSandbox: false, canManage: true })).toBe(false);
  });

  it('recognises both remote ELMA and local Myntos receiving conflicts', () => {
    expect(isReceivingConflictCode('receiving_conflict')).toBe(true);
    expect(isReceivingConflictCode('receiving_already_claimed')).toBe(true);
    expect(isReceivingConflictCode('company_address_missing')).toBe(false);
    expect(isReceivingConflictCode(null)).toBe(false);
  });

  it('scopes pending EHF setup resume by page and company id and consumes once', () => {
    rememberPendingEhfSetup({ companyId: 42, mode: 'send_and_receive', page: '/nytt-selskap/' });
    expect(takePendingEhfSetup('/faktura/', 42)).toBeNull();
    expect(takePendingEhfSetup('/nytt-selskap/', 99)).toBeNull();

    expect(takePendingEhfSetup('/nytt-selskap/', 42)).toEqual({
      companyId: 42,
      mode: 'send_and_receive',
      page: '/nytt-selskap/',
    });
    expect(takePendingEhfSetup('/nytt-selskap/', 42)).toBeNull();

    rememberPendingEhfSetup({ companyId: 7, mode: 'send_only', page: '/faktura/' });
    clearPendingEhfSetup();
    expect(takePendingEhfSetup('/faktura/', 7)).toBeNull();
  });

  it('tracks dashboard nudge dismissal per company id with expiry', () => {
    const t0 = 1_700_000_000_000;
    expect(isEhfNudgeDismissed(11, t0)).toBe(false);
    dismissEhfNudge(11, t0);
    expect(isEhfNudgeDismissed(11, t0 + 1000)).toBe(true);
    expect(isEhfNudgeDismissed(12, t0 + 1000)).toBe(false);
    expect(isEhfNudgeDismissed(11, t0 + 15 * 24 * 60 * 60 * 1000)).toBe(false);
  });
});

describe('ehfQuotaSentence', () => {
  it('returns null when Peppol is unavailable or uncapped', () => {
    expect(ehfQuotaSentence({ ...READY, available: false })).toBeNull();
    expect(ehfQuotaSentence(READY)).toBeNull();
    expect(
      ehfQuotaSentence({
        ...READY,
        monthly_usage: {
          used: 5,
          sent: 3,
          received: 2,
          limit: null,
          remaining: null,
          resets_at: '2026-12-01T00:00:00Z',
        },
      }),
    ).toBeNull();
  });

  it('stays hidden below the anti-abuse safeguard and points to kontakt@myntos.no once reached', () => {
    const ok = ehfQuotaSentence({
      ...READY,
      monthly_usage: {
        used: 12,
        sent: 7,
        received: 5,
        limit: 100,
        remaining: 88,
        resets_at: '2026-12-01T00:00:00Z',
      },
    });
    expect(ok).toBeNull();

    const capped = ehfQuotaSentence({
      ...READY,
      monthly_usage: {
        used: 100,
        sent: 60,
        received: 40,
        limit: 100,
        remaining: 0,
        resets_at: '2026-12-01T00:00:00Z',
      },
    });
    expect(capped).toContain('sikkerhetssperre mot misbruk');
    expect(capped).toContain('kontakt@myntos.no');
    expect(capped).not.toContain('KI-planer');
  });
});
