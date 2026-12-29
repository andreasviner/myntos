import { afterEach, describe, expect, it, vi } from 'vitest';
import type { IncomingMailDetail, InvoiceSuggestion, SuggestionOption, SuggestionQuestion } from './api';
import * as api from './api';
import * as kithinking from './kithinking';
import {
  actionableSuggestionQuestions,
  applyMailClarificationOption,
  normalizeSuggestionNotes,
  runMailKiAnalysis,
} from './mottak_ai_panel';

function baseSuggestion(overrides: Partial<InvoiceSuggestion> = {}): InvoiceSuggestion {
  return {
    direction: 'ut',
    type_code: 'varekjop',
    type_label: 'Varekjøp',
    type_source: 'ki',
    tax_code: '0',
    occurred_on: '2026-11-11',
    gross_amount: '1740.94',
    vat_amount: null,
    description: 'Ordre 36027672501041854, 3 stk digitale servoer',
    party_id: null,
    counterparty_name: 'Alibaba',
    counterparty_orgnr: null,
    invoice_number: '36027672501041854',
    currency_code: 'USD',
    foreign_amount: '182.50',
    exchange_rate: '9.5394',
    rate_quoted_on: '2026-11-11',
    filled: ['type_code', 'tax_code', 'gross_amount'],
    sources: { type_code: 'ki', tax_code: 'dokument', gross_amount: 'beregnet' },
    warnings: [],
    ki_used: true,
    ki_level: 'thinking',
    questions: [],
    reading_id: null,
    documents_read: [],
    context_used: true,
    ...overrides,
  };
}

describe('normalizeSuggestionNotes', () => {
  it('returns backend structured notes directly when present', () => {
    const suggestion = baseSuggestion({
      notes: [
        {
          code: 'voec_vat',
          severity: 'warn',
          title: 'VOEC-mva (25 %) gir ikke fradrag',
          body: 'Mva-koden er satt til 0.',
          link_href: '/voec-og-importmva/',
          link_label: 'Les om VOEC og import-mva',
        },
      ],
    });
    const notes = normalizeSuggestionNotes(suggestion);
    expect(notes).toHaveLength(1);
    expect(notes[0]?.link_href).toBe('/voec-og-importmva/');
    expect(notes[0]?.severity).toBe('warn');
  });

  it('upgrades legacy cached VOEC + Norges Bank warnings into concise structured notes with guide link', () => {
    const suggestion = baseSuggestion({
      warnings: [
        'Bilaget er i USD og viser en avgiftslinje («Sales tax») som tilsvarer 25 %. Dette tyder på VOEC-mva for forbrukere.',
        'Bilaget er i USD. Vi har regnet om 182,50 USD med Norges Banks kurs 11.11.2026 (9,5394) til 1 740,94 kr.',
      ],
    });
    const notes = normalizeSuggestionNotes(suggestion);
    expect(notes).toHaveLength(2);
    expect(notes[0]?.code).toBe('voec_vat');
    expect(notes[0]?.link_href).toBe('/voec-og-importmva/');
    expect(notes[1]?.code).toBe('foreign_currency_converted');
    expect(notes[1]?.body).toContain('182,50 USD');
  });

  it('surfaces bilag_required as a danger note', () => {
    const suggestion = baseSuggestion({
      bilag_required: true,
      bilag_warning: 'Dokumentet mangler varebeskrivelse (§ 5-1-1).',
      warnings: ['Dokumentet mangler varebeskrivelse (§ 5-1-1).'],
    });
    const notes = normalizeSuggestionNotes(suggestion);
    expect(notes).toHaveLength(1);
    expect(notes[0]?.severity).toBe('danger');
    expect(notes[0]?.body).toContain('§ 5-1-1');
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('1-tap clarification prompts in Mottatt', () => {
  it('filters actionable 1-tap questions by answered keys and excludes add_pages', () => {
    const questions: SuggestionQuestion[] = [
      {
        key: 'bil_mva',
        text: 'Gjelder utgiften personbil eller varebil kl. 2?',
        field: 'tax_code',
        asked_by_model: false,
        options: [
          { label: 'Personbil (0 % mva)', type_code: null, tax_code: '0', split: false, action: 'set_tax_0' },
          { label: 'Varebil kl. 2 (25 % mva)', type_code: null, tax_code: '1', split: false, action: 'set_tax_1' },
        ],
      },
      {
        key: 'manglende_sider',
        text: 'Mangler side 2?',
        field: null,
        asked_by_model: false,
        options: [
          { label: 'Legg til side 2', type_code: null, tax_code: null, split: false, action: 'add_pages' },
        ],
      },
      {
        key: 'open_text',
        text: 'Hva gjaldt kjøpet?',
        field: null,
        asked_by_model: true,
        options: [],
      },
    ];

    const open = actionableSuggestionQuestions({ questions });
    expect(open.map((q) => q.key)).toEqual(['bil_mva']);

    const afterAnswer = actionableSuggestionQuestions({ questions }, new Set(['bil_mva']));
    expect(afterAnswer).toEqual([]);
  });

  it('applies unpaid supplier invoice, private outlay, tax/type/account, and safe navigate options deterministically', () => {
    const mailModeSelect = { value: 'paid' } as unknown as HTMLSelectElement;
    const mailTypeSelect = {
      value: 'bilkostnad',
      options: [{ value: 'bilkostnad' }, { value: 'representasjon' }],
    } as unknown as HTMLSelectElement;
    const mailTaxSelect = { value: '0' } as unknown as HTMLSelectElement;

    const syncBookingMode = vi.fn();
    const syncTax = vi.fn();
    const syncReverseCharge = vi.fn();
    const onTaxPicked = vi.fn();
    const onAccountSuggested = vi.fn();
    const onSingleSuggested = vi.fn();
    const navigate = vi.fn();

    const baseCallbacks = {
      mailModeSelect,
      mailTypeSelect,
      mailTaxSelect,
      syncBookingMode,
      syncTax,
      syncReverseCharge,
      onTaxPicked,
      onAccountSuggested,
      onSingleSuggested,
      navigate,
    };

    // Supplier invoice switches mode inline instead of navigating away from /innkommende/
    const apOpt: SuggestionOption = {
      label: 'Ubetalt',
      type_code: null,
      tax_code: null,
      split: false,
      action: 'unpaid_supplier_invoice',
      navigate_href: '/leverandorfaktura/',
    };
    expect(applyMailClarificationOption(apOpt, baseCallbacks)).toEqual({ navigated: false });
    expect(mailModeSelect.value).toBe('supplier_invoice');
    expect(syncBookingMode).toHaveBeenCalledTimes(1);
    expect(navigate).not.toHaveBeenCalled();

    // Private outlay switches mode inline
    const privOpt: SuggestionOption = {
      label: 'Betalt privat',
      type_code: null,
      tax_code: null,
      split: false,
      action: 'paid_private_utlegg',
      navigate_href: '/utlegg/',
    };
    expect(applyMailClarificationOption(privOpt, baseCallbacks)).toEqual({ navigated: false });
    expect(mailModeSelect.value).toBe('private_outlay');

    // Type + tax + account + collapse composite
    const repOpt: SuggestionOption = {
      label: 'Fradragsberettiget representasjon',
      type_code: 'representasjon',
      tax_code: '0',
      split: false,
      account_number: '7350',
      collapse_composite: true,
    };
    expect(applyMailClarificationOption(repOpt, baseCallbacks)).toEqual({ navigated: false });
    expect(onSingleSuggested).toHaveBeenCalledTimes(1);
    expect(mailTypeSelect.value).toBe('representasjon');
    expect(onAccountSuggested).toHaveBeenCalledWith('7350');
    expect(mailTaxSelect.value).toBe('0');
    expect(onTaxPicked).toHaveBeenCalledTimes(1);

    // Unsafe navigate_href is rejected while safe site-relative href navigates
    const badNav: SuggestionOption = {
      label: 'Ond lenke',
      type_code: null,
      tax_code: null,
      split: false,
      navigate_href: '//evil.example/phish',
    };
    expect(applyMailClarificationOption(badNav, baseCallbacks)).toEqual({ navigated: false });
    expect(navigate).not.toHaveBeenCalled();

    const goodNav: SuggestionOption = {
      label: 'Reiseregning',
      type_code: null,
      tax_code: null,
      split: false,
      navigate_href: '/reise/',
    };
    expect(applyMailClarificationOption(goodNav, baseCallbacks)).toEqual({ navigated: true });
    expect(navigate).toHaveBeenCalledWith('/reise/');

    // Combined mode switch + tax code applies both without navigating away
    const mailTaxWithOpts = {
      value: '1',
      options: [{ value: '0' }, { value: '1' }],
    } as unknown as HTMLSelectElement;
    const comboOpt: SuggestionOption = {
      label: 'Privat utlegg uten mva',
      type_code: null,
      tax_code: '0',
      split: false,
      action: 'paid_private_utlegg',
      navigate_href: '/utlegg/',
    };
    expect(
      applyMailClarificationOption(comboOpt, { ...baseCallbacks, mailTaxSelect: mailTaxWithOpts }),
    ).toEqual({ navigated: false });
    expect(mailModeSelect.value).toBe('private_outlay');
    expect(mailTaxWithOpts.value).toBe('0');

    // Unknown tax_code option is ignored rather than silently blanking out selection
    const badTaxOpt: SuggestionOption = {
      label: 'Ukjent kode',
      type_code: null,
      tax_code: '999',
      split: false,
    };
    applyMailClarificationOption(badTaxOpt, { ...baseCallbacks, mailTaxSelect: mailTaxWithOpts });
    expect(mailTaxWithOpts.value).toBe('0');
  });

  it('populates form inputs before invoking onSuggestionApplied during manual KI analysis', async () => {
    const makeDomNode = (tag = 'div') => {
      const node: Record<string, unknown> = {
        tagName: tag.toUpperCase(),
        className: '',
        textContent: '',
        value: '',
        hidden: false,
        disabled: false,
        dataset: {} as Record<string, string>,
        attributes: {} as Record<string, string>,
        children: [] as unknown[],
        options: [] as Array<{ value: string; disabled?: boolean; textContent?: string }>,
        append(...items: unknown[]) {
          (node.children as unknown[]).push(...items);
        },
        prepend(item: unknown) {
          (node.children as unknown[]).unshift(item);
        },
        replaceChildren(...items: unknown[]) {
          node.children = [...items];
        },
        setAttribute(k: string, v: string) {
          (node.attributes as Record<string, string>)[k] = v;
        },
        addEventListener: vi.fn(),
        querySelector: () => null,
      };
      return node;
    };

    const bySelector: Record<string, ReturnType<typeof makeDomNode>> = {
      '#mail-ki-thinking': makeDomNode('div'),
      '#mail-ki-output': makeDomNode('div'),
      '#mail-book-amount': makeDomNode('input'),
      '#mail-book-date': makeDomNode('input'),
      '#mail-book-desc': makeDomNode('input'),
      '#mail-book-invoice-number': makeDomNode('input'),
    };
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      querySelector: (sel: string) => bySelector[sel] ?? null,
      createElement: (tag: string) => makeDomNode(tag),
      createElementNS: (_ns: string, tag: string) => makeDomNode(tag),
      createTextNode: (text: string) => ({ textContent: text }),
    });

    const suggestion = baseSuggestion({
      type_code: 'varekjop',
      tax_code: '0',
      gross_amount: '1740.94',
      occurred_on: '2026-11-11',
      description: 'Alibaba servoer',
    });
    const analyzeSpy = vi
      .spyOn(api, 'analyzeIncomingMailStreaming')
      .mockResolvedValueOnce(suggestion);
    const thinkingSpy = vi.spyOn(kithinking, 'mountInlineThinking').mockReturnValueOnce({
      element: makeDomNode('details') as unknown as HTMLDetailsElement,
      setPhase: vi.fn(),
      pushStatus: vi.fn(),
      setProgress: vi.fn(),
      resume: vi.fn(),
      appendThinking: vi.fn(),
      finish: vi.fn(() => ({
        hasThinking: false,
        thinking: '',
        steps: [],
        wasOpen: false,
        label: '',
        readBooks: false,
        readLaws: false,
      })),
      stop: vi.fn(),
      isOpen: vi.fn(() => false),
      getThinking: vi.fn(() => ''),
      getSteps: vi.fn(() => []),
    });

    const mailTypeSelect = {
      value: 'annen_kostnad',
      options: [{ value: 'annen_kostnad' }, { value: 'varekjop' }],
    } as unknown as HTMLSelectElement;
    const mailTaxSelect = {
      value: '1',
      options: [{ value: '0' }, { value: '1' }],
    } as unknown as HTMLSelectElement;
    const mailPartySelect = {
      value: '',
      options: [{ value: '' }],
    } as unknown as HTMLSelectElement;

    let observedAmount = '';
    let observedType = '';
    let observedTax = '';
    let observedOutputVisible = false;

    const mailKiBtn = makeDomNode('button') as unknown as HTMLButtonElement;
    const mailDetailStatus = makeDomNode('p') as unknown as HTMLParagraphElement;

    runMailKiAnalysis({
      companyId: 12,
      doc: { id: 77 } as IncomingMailDetail,
      level: 'thinking',
      hasPsd2: false,
      mailKiBtn,
      mailDetailStatus,
      mailTypeSelect,
      mailTaxSelect,
      mailPartySelect,
      syncTax: vi.fn(),
      syncReverseCharge: vi.fn(),
      isStillSelected: () => true,
      onAnswered: vi.fn(),
      onSuggestionApplied: () => {
        observedAmount = String(bySelector['#mail-book-amount']!.value);
        observedType = mailTypeSelect.value;
        observedTax = mailTaxSelect.value;
        observedOutputVisible = bySelector['#mail-ki-output']!.hidden === false;
      },
      onActiveThinkingChange: vi.fn(),
      previousThinking: null,
    });

    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(analyzeSpy).toHaveBeenCalledTimes(1);
    expect(observedAmount).toBe('1740,94');
    expect(observedType).toBe('varekjop');
    expect(observedTax).toBe('0');
    expect(observedOutputVisible).toBe(true);
    analyzeSpy.mockRestore();
    thinkingSpy.mockRestore();
  });
});
