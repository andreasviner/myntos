import { describe, expect, it } from 'vitest';

import type { KiRouteDecision, RecurringFakturaDraft } from './api';
import {
  buildFakturaDraftPrefillHandoff,
  buildKiHandoff,
  buildOpenChatThreadHandoff,
  buildRecurringPrefillHandoff,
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

  it('rejects external, protocol-relative, dot-segment, encoded-slash, and backslash URLs', () => {
    expect(safeRouteHref('https://evil.example/phish')).toBe('/ki/');
    expect(safeRouteHref('//evil.example/phish')).toBe('/ki/');
    expect(safeRouteHref('/\\evil.example/phish')).toBe('/ki/');
    expect(safeRouteHref('/.//evil.example/phish')).toBe('/ki/');
    expect(safeRouteHref('/a/..//evil.example/phish')).toBe('/ki/');
    expect(safeRouteHref('/%2f/evil.example/phish')).toBe('/ki/');
    expect(safeRouteHref('/%5cevil.example/phish')).toBe('/ki/');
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

  it('returns null handoff for inline_answer', () => {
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

  it('hands off fast_faktura_fyll once with prefilled draft and enforces company isolation', () => {
    const store = makeStore();
    const t0 = 1_700_000_000_000;
    const draft: RecurringFakturaDraft = {
      title: 'Driftsavtale',
      interval: 'maanedlig',
      next_issue_date: null,
      end_date: null,
      automation_mode: 'auto_send',
      delivery_channel: 'epost',
      email_subject: null,
      email_message: null,
      include_share_link: null,
      customers: [],
      payment_terms_days: null,
      currency_code: null,
      language: null,
      note: null,
      delivery_place: null,
      buyer_reference: null,
      order_reference: null,
      project_reference: null,
      document_discount_percent: null,
      document_discount_amount: null,
      reverse_charge: null,
      payment_reference_auto: null,
      pdf_style: null,
      lines: [
        {
          description: 'Månedlig drift',
          quantity: '1',
          unit_code: 'MON',
          unit_price: '5000.00',
          tax_code: '3',
          discount_percent: '0.00',
        },
      ],
      filled_fields: ['title', 'interval', 'automation_mode', 'lines'],
      missing_fields: [
        {
          field: 'next_issue_date',
          part: 1,
          label: 'Neste fakturadato',
          reason: 'Oppstartsdato ble ikke oppgitt.',
          required: true,
          line_index: null,
          party_id: null,
        },
      ],
      warnings: [],
      ki_level: 'free',
    };

    const decision: KiRouteDecision = {
      kind: 'fast_faktura_fyll',
      href: '/faktura/#faste',
      label: 'Faste fakturaer',
      summary: 'Klar til å åpne Faste fakturaer.',
      ki_used: true,
      prompt: 'Sett opp månedlig driftsavtale på 5000 kr',
      answer: null,
      links: [],
      ki_level: 'free',
      notices: [],
      tilbud: null,
      kontantstrom: null,
      manuelt_bilag: null,
      fast_faktura: draft,
    };

    const handoff = buildKiHandoff(15, decision, 'medium', t0);
    expect(handoff).toEqual({
      kind: 'fast_faktura_fyll',
      companyId: 15,
      prompt: 'Sett opp månedlig driftsavtale på 5000 kr',
      fast_faktura: draft,
      level: 'medium',
      createdAt: t0,
    });
    storeKiHandoff(handoff, store);
    // Wrong company clears the handoff
    expect(consumeKiHandoff('fast_faktura_fyll', 99, t0 + 1_000, store)).toBeNull();
    expect(consumeKiHandoff('fast_faktura_fyll', 15, t0 + 1_200, store)).toBeNull();

    // Direct handoff from /ki/ chat
    const chatHandoff = buildRecurringPrefillHandoff(
      15,
      draft,
      'Sett opp månedlig driftsavtale',
      'medium',
      t0,
    );
    expect(chatHandoff).not.toBeNull();
    storeKiHandoff(chatHandoff, store);
    const consumed = consumeKiHandoff('fast_faktura_fyll', 15, t0 + 2_000, store);
    expect(consumed?.kind).toBe('fast_faktura_fyll');
    expect(consumed?.fast_faktura?.title).toBe('Driftsavtale');
    expect(consumeKiHandoff('fast_faktura_fyll', 15, t0 + 2_500, store)).toBeNull();
  });

  it('hands off faktura_draft_prefill once and enforces company isolation', () => {
    const store = makeStore();
    const t0 = 1_700_000_000_000;
    const draft = {
      party_id: null,
      party_match: null,
      buyer_name: 'Lindeman Technologies AS',
      buyer_orgnr: '938193045',
      buyer_orgnr_source: 'enhetsregisteret' as const,
      buyer_register_suggestion: null,
      buyer_address_line: null,
      buyer_postal_code: null,
      buyer_city: null,
      buyer_is_business: true,
      invoice_email: null,
      delivery_date: null,
      delivery_place: null,
      due_date: null,
      buyer_reference: 'Andreas Lindeman',
      order_reference: null,
      note: 'KI på pro nivå',
      currency_code: 'NOK',
      language: 'nb',
      edit_draft_id: null,
      lines: [],
      warnings: [],
      ki_level: 'free' as const,
    };

    const handoff = buildFakturaDraftPrefillHandoff(15, draft, 'Send faktura', t0);
    storeKiHandoff(handoff, store);
    // Wrong company clears the handoff
    expect(consumeKiHandoff('faktura_draft_prefill', 99, t0 + 1_000, store)).toBeNull();
    expect(consumeKiHandoff('faktura_draft_prefill', 15, t0 + 1_200, store)).toBeNull();

    storeKiHandoff(handoff, store);
    const consumed = consumeKiHandoff('faktura_draft_prefill', 15, t0 + 2_000, store);
    expect(consumed?.kind).toBe('faktura_draft_prefill');
    expect(consumed?.draft.buyer_name).toBe('Lindeman Technologies AS');
    expect(consumeKiHandoff('faktura_draft_prefill', 15, t0 + 2_500, store)).toBeNull();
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

    const recurringNb = describeRouteSuggestion(
      { ...baseDecision, kind: 'fast_faktura_fyll', href: '/faktura/#faste', label: 'Faste fakturaer' },
      'nb',
    );
    expect(recurringNb.usesHandoff).toBe(true);
    expect(recurringNb.href).toBe('/faktura/#faste');
    expect(recurringNb.actionLabel).toContain('Faste fakturaer');

    const recurringEn = describeRouteSuggestion(
      {
        ...baseDecision,
        kind: 'fast_faktura_fyll',
        href: '/faktura/#faste',
        label: 'Recurring invoices',
      },
      'en',
    );
    expect(recurringEn.usesHandoff).toBe(true);
    expect(recurringEn.actionLabel).toContain('Recurring invoices');
  });

  it('sanitizes external URLs through safeRouteHref', () => {
    const unsafe = describeRouteSuggestion(
      { ...baseDecision, kind: 'navigate', href: 'https://evil.example/steal', label: 'Mva' },
      'nb',
    );
    expect(unsafe.href).toBe('/ki/');
  });
});
