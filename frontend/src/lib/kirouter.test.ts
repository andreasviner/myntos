import { describe, expect, it } from 'vitest';

import type { KiRouteDecision } from './api';
import {
  buildContinueInChatHandoff,
  buildKiHandoff,
  buildOpenChatThreadHandoff,
  consumeKiHandoff,
  describeRouteSuggestion,
  safeRouteHref,
  storeKiHandoff,
} from './kirouter';

function makeStore(): Storage {
  const map = new Map<string, string>();
  return {
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => {
      map.set(key, value);
    },
    removeItem: (key: string) => {
      map.delete(key);
    },
    clear: () => map.clear(),
    key: () => null,
    get length() {
      return map.size;
    },
  };
}

describe('safeRouteHref', () => {
  it('allows internal relative paths with query strings and anchors', () => {
    expect(safeRouteHref('/faktura/')).toBe('/faktura/');
    expect(safeRouteHref('/tidligere-program/?fra=fiken')).toBe('/tidligere-program/?fra=fiken');
    expect(safeRouteHref('/organisasjon/#selskap')).toBe('/organisasjon/#selskap');
  });

  it('rejects external, protocol-relative, and backslash URLs', () => {
    expect(safeRouteHref('https://evil.example/phish')).toBe('/ki/');
    expect(safeRouteHref('//evil.example/phish')).toBe('/ki/');
    expect(safeRouteHref('/\\evil.example/phish')).toBe('/ki/');
    expect(safeRouteHref('javascript:alert(1)')).toBe('/ki/');
  });
});

describe('KI handoff storage and company isolation', () => {
  it('hands off faktura_fyll once for the matching company and preserves chosen level', () => {
    const store = makeStore();
    const t0 = 1_700_000_000_000;
    const decision: KiRouteDecision = {
      kind: 'faktura_fyll',
      href: '/faktura/',
      label: 'Faktura',
      summary: 'Åpner Faktura …',
      ki_used: true,
      prompt: 'Send faktura til Nordlys AS på 12 000 kr',
      answer: null,
      links: [],
      ki_level: null,
      notices: [],
      tilbud: null,
      kontantstrom: null,
      manuelt_bilag: null,
    };

    const handoff = buildKiHandoff(12, decision, 'medium', t0);
    expect(handoff).not.toBeNull();
    storeKiHandoff(handoff, store);

    // Reading as a different kind leaves it untouched for the actual target page.
    expect(consumeKiHandoff('ki_chat', 12, t0 + 1_000, store)).toBeNull();

    const consumed = consumeKiHandoff('faktura_fyll', 12, t0 + 2_000, store);
    expect(consumed).toEqual({
      kind: 'faktura_fyll',
      companyId: 12,
      text: 'Send faktura til Nordlys AS på 12 000 kr',
      level: 'medium',
      createdAt: t0,
    });
    // One-shot: a reload never replays it.
    expect(consumeKiHandoff('faktura_fyll', 12, t0 + 2_500, store)).toBeNull();
  });

  it('refuses and clears handoffs belonging to a different company', () => {
    const store = makeStore();
    const t0 = 1_700_000_000_000;
    const decision: KiRouteDecision = {
      kind: 'ki_chat',
      href: '/ki/',
      label: 'KI-chat',
      summary: 'Åpner KI-chat …',
      ki_used: true,
      prompt: 'Vis graf over kostnader i år',
      answer: null,
      links: [],
      ki_level: null,
      notices: [],
      tilbud: null,
      kontantstrom: null,
      manuelt_bilag: null,
    };

    storeKiHandoff(buildKiHandoff(12, decision, 'thinking', t0), store);
    expect(consumeKiHandoff('ki_chat', 99, t0 + 500, store)).toBeNull();
    expect(consumeKiHandoff('ki_chat', 12, t0 + 600, store)).toBeNull();
  });

  it('expires stale handoffs after the 60-second TTL', () => {
    const store = makeStore();
    const t0 = 1_700_000_000_000;
    const decision: KiRouteDecision = {
      kind: 'kontantstrom_fyll',
      href: '/kontantstrom/',
      label: 'Betaling og bilag',
      summary: 'Åpner Kontantstrøm …',
      ki_used: true,
      prompt: 'Betalte 499 kr til Telenor',
      answer: null,
      links: [],
      ki_level: null,
      notices: [],
      tilbud: null,
      kontantstrom: {
        direction: 'ut',
        description: 'Telenor mobil',
        gross_amount: '499.00',
        occurred_on: '2026-12-01',
        party_id: null,
        counterparty_name: 'Telenor',
        type_code: 'telefon_internett',
        tax_code: '1',
      },
      manuelt_bilag: null,
    };

    storeKiHandoff(buildKiHandoff(7, decision, 'free', t0), store);
    expect(consumeKiHandoff('kontantstrom_fyll', 7, t0 + 65_000, store)).toBeNull();
  });

  it('returns null handoff for plain navigation decisions', () => {
    const decision: KiRouteDecision = {
      kind: 'navigate',
      href: '/mva/',
      label: 'Mva-melding',
      summary: 'Åpner Mva-melding …',
      ki_used: true,
      prompt: null,
      answer: null,
      links: [],
      ki_level: null,
      notices: [],
      tilbud: null,
      kontantstrom: null,
      manuelt_bilag: null,
    };
    expect(buildKiHandoff(7, decision, 'free')).toBeNull();
  });

  it('returns null handoff for inline_answer and builds a ki_chat handoff to continue in chat', () => {
    const t0 = 1_700_000_000_000;
    const decision: KiRouteDecision = {
      kind: 'inline_answer',
      href: '/frister/',
      label: 'Frister',
      summary: 'Svar klart.',
      ki_used: true,
      prompt: 'Er det noen frister som kommer?',
      answer: 'Neste frist er mva 10. desember.',
      links: [{ href: '/frister/', label: 'Frister', description: 'Kommende frister.' }],
      ki_level: 'free',
      notices: [],
      tilbud: null,
      kontantstrom: null,
      manuelt_bilag: null,
    };
    expect(buildKiHandoff(7, decision, 'free', t0)).toBeNull();
    expect(buildContinueInChatHandoff(7, decision.prompt!, 'medium', t0)).toEqual({
      kind: 'ki_chat',
      companyId: 7,
      prompt: 'Er det noen frister som kommer?',
      level: 'medium',
      createdAt: t0,
    });
  });

  it('hands off ki_chat_thread once for the matching company so /ki/ opens the moved thread', () => {
    const store = makeStore();
    const t0 = 1_700_000_000_000;
    expect(buildOpenChatThreadHandoff(0, 42, 'medium', t0)).toBeNull();
    expect(buildOpenChatThreadHandoff(7, 0, 'medium', t0)).toBeNull();

    const handoff = buildOpenChatThreadHandoff(7, 42, 'thinking', t0);
    expect(handoff).toEqual({
      kind: 'ki_chat_thread',
      companyId: 7,
      threadId: 42,
      level: 'thinking',
      createdAt: t0,
    });

    storeKiHandoff(handoff, store);
    // Reading as plain ki_chat leaves ki_chat_thread intact.
    expect(consumeKiHandoff('ki_chat', 7, t0 + 1_000, store)).toBeNull();
    // Consuming for the matching company returns the thread once and clears it.
    expect(consumeKiHandoff('ki_chat_thread', 7, t0 + 2_000, store)).toEqual(handoff);
    expect(consumeKiHandoff('ki_chat_thread', 7, t0 + 2_500, store)).toBeNull();

    // Wrong company clears the handoff rather than delivering it.
    storeKiHandoff(handoff, store);
    expect(consumeKiHandoff('ki_chat_thread', 99, t0 + 3_000, store)).toBeNull();
    expect(consumeKiHandoff('ki_chat_thread', 7, t0 + 3_500, store)).toBeNull();

    // Malformed threadId is rejected.
    store.setItem(
      'myntos.ki.handoff',
      JSON.stringify({ kind: 'ki_chat_thread', companyId: 7, threadId: 'bad', createdAt: t0 }),
    );
    expect(consumeKiHandoff('ki_chat_thread', 7, t0 + 4_000, store)).toBeNull();
  });
});

describe('describeRouteSuggestion', () => {
  const baseDecision: KiRouteDecision = {
    kind: 'navigate',
    href: '/mva/',
    label: 'Mva-melding',
    summary: 'Klar til å åpne Mva-melding.',
    ki_used: true,
    prompt: null,
    answer: null,
    links: [],
    ki_level: null,
    notices: [],
    tilbud: null,
    kontantstrom: null,
    manuelt_bilag: null,
  };

  it('builds a plain link suggestion without handoff for navigate decisions', () => {
    const nb = describeRouteSuggestion(baseDecision, 'nb');
    expect(nb.title).toBe('Forslag');
    expect(nb.actionLabel).toBe('Gå til Mva-melding →');
    expect(nb.href).toBe('/mva/');
    expect(nb.usesHandoff).toBe(false);

    const en = describeRouteSuggestion({ ...baseDecision, label: 'VAT return' }, 'en');
    expect(en.title).toBe('Suggestion');
    expect(en.actionLabel).toBe('Go to VAT return →');
    expect(en.usesHandoff).toBe(false);
  });

  it('requires an explicit button with handoff for ki_chat and prefill kinds', () => {
    const chat = describeRouteSuggestion(
      { ...baseDecision, kind: 'ki_chat', href: '/ki/', label: 'KI-chat', prompt: 'Vis graf' },
      'nb',
    );
    expect(chat.usesHandoff).toBe(true);
    expect(chat.actionLabel).toBe('Åpne i KI-chat →');
    expect(chat.href).toBe('/ki/');

    const invoice = describeRouteSuggestion(
      { ...baseDecision, kind: 'faktura_fyll', href: '/faktura/', label: 'Faktura' },
      'en',
    );
    expect(invoice.usesHandoff).toBe(true);
    expect(invoice.actionLabel).toBe('Open Invoices and prefill →');
    expect(invoice.href).toBe('/faktura/');

    const quote = describeRouteSuggestion(
      {
        ...baseDecision,
        kind: 'tilbud_fyll',
        href: '/tilbud/',
        label: 'Tilbud og ordre',
        tilbud: {
          quote_kind: 'ordrebekreftelse',
          party_id: null,
          buyer_name: 'Nordlys AS',
          buyer_orgnr: null,
          buyer_address_line: null,
          buyer_postal_code: null,
          buyer_city: null,
          buyer_is_business: true,
          buyer_reference: null,
          delivery_date: null,
          valid_until: null,
          lines: [],
          warnings: [],
        },
      },
      'nb',
    );
    expect(quote.usesHandoff).toBe(true);
    expect(quote.message).toContain('ordrebekreftelse til Nordlys AS');

    const cashflow = describeRouteSuggestion(
      { ...baseDecision, kind: 'kontantstrom_fyll', href: '/kontantstrom/' },
      'nb',
    );
    expect(cashflow.usesHandoff).toBe(true);
    expect(cashflow.href).toBe('/kontantstrom/');

    const manual = describeRouteSuggestion(
      { ...baseDecision, kind: 'manuelt_bilag_fyll', href: '/manuelt-bilag/' },
      'en',
    );
    expect(manual.usesHandoff).toBe(true);
    expect(manual.href).toBe('/manuelt-bilag/');
  });

  it('sanitizes external URLs through safeRouteHref', () => {
    const unsafe = describeRouteSuggestion(
      { ...baseDecision, kind: 'navigate', href: 'https://evil.example/steal', label: 'Mva' },
      'nb',
    );
    expect(unsafe.href).toBe('/ki/');
  });
});
