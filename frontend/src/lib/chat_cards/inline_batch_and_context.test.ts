import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Company, KiContextUsage } from '../api';
import type { ChatActionProposal } from '../api_autopost';
import { LANG_EVENT } from '../i18n';

type Listener = (event: unknown) => void;

class FakeNode {
  tagName: string;
  id = '';
  name = '';
  value = '';
  placeholder = '';
  inputMode = '';
  min = '';
  max = '';
  rows = 0;
  noValidate = false;
  scope = '';
  className = '';
  textContent = '';
  type = '';
  href = '';
  title = '';
  hidden = false;
  disabled = false;
  open = false;
  checked = false;
  isConnected = true;
  style: Record<string, string> = {};
  dataset: Record<string, string> = {};
  attributes = new Map<string, string>();
  children: FakeNode[] = [];
  private listeners = new Map<string, Listener[]>();

  constructor(tagName: string) {
    this.tagName = tagName.toUpperCase();
  }

  setAttribute(name: string, value: string): void {
    this.attributes.set(name, value);
    if (name === 'id') this.id = value;
  }

  getAttribute(name: string): string | null {
    return this.attributes.get(name) ?? null;
  }

  showModal(): void {
    this.open = true;
  }

  close(): void {
    this.open = false;
    this.dispatch('close');
  }

  append(...nodes: Array<FakeNode | string>): void {
    for (const n of nodes) {
      if (typeof n === 'string') {
        const span = new FakeNode('#text');
        span.textContent = n;
        this.children.push(span);
      } else {
        this.children.push(n);
      }
    }
  }

  replaceChildren(...nodes: Array<FakeNode | string>): void {
    this.children = [];
    this.append(...nodes);
  }

  addEventListener(type: string, fn: Listener): void {
    const list = this.listeners.get(type) ?? [];
    list.push(fn);
    this.listeners.set(type, list);
  }

  removeEventListener(type: string, fn: Listener): void {
    const list = this.listeners.get(type);
    if (!list) return;
    this.listeners.set(
      type,
      list.filter((item) => item !== fn),
    );
  }

  dispatch(type: string): void {
    for (const fn of this.listeners.get(type) ?? []) {
      fn({ type, target: this, preventDefault: () => undefined });
    }
  }

  findAll(predicate: (node: FakeNode) => boolean): FakeNode[] {
    const out: FakeNode[] = [];
    if (predicate(this)) out.push(this);
    for (const child of this.children) {
      out.push(...child.findAll(predicate));
    }
    return out;
  }

  allText(): string {
    if (this.children.length === 0) return this.textContent;
    return [this.textContent, ...this.children.map((c) => c.allText())]
      .filter(Boolean)
      .join(' ');
  }
}

interface FakeDocControls {
  body: FakeNode;
  setLang: (lang: 'nb' | 'en') => void;
}

function stubFakeDom(initialLang: 'nb' | 'en' = 'nb'): FakeDocControls {
  const docListeners = new Map<string, Listener[]>();
  const docEl = { dataset: { lang: initialLang } };
  const body = new FakeNode('body');

  vi.stubGlobal('document', {
    body,
    createElement: (tag: string) => new FakeNode(tag),
    createElementNS: (_ns: string, tag: string) => new FakeNode(tag),
    createDocumentFragment: () => new FakeNode('#fragment'),
    createTextNode: (text: string) => {
      const node = new FakeNode('#text');
      node.textContent = text;
      return node;
    },
    documentElement: docEl,
    addEventListener: (type: string, fn: Listener) => {
      const list = docListeners.get(type) ?? [];
      list.push(fn);
      docListeners.set(type, list);
    },
    removeEventListener: (type: string, fn: Listener) => {
      const list = docListeners.get(type);
      if (!list) return;
      docListeners.set(
        type,
        list.filter((item) => item !== fn),
      );
    },
  });
  vi.stubGlobal('window', {
    confirm: () => true,
    localStorage: {
      getItem: () => null,
      setItem: () => undefined,
      removeItem: () => undefined,
      clear: () => undefined,
      key: () => null,
      length: 0,
    },
    sessionStorage: {
      getItem: () => null,
      setItem: () => undefined,
      removeItem: () => undefined,
      clear: () => undefined,
      key: () => null,
      length: 0,
    },
    location: { href: 'https://myntos.no/ki/', origin: 'https://myntos.no' },
  });

  return {
    body,
    setLang(lang: 'nb' | 'en') {
      docEl.dataset.lang = lang;
      for (const fn of docListeners.get(LANG_EVENT) ?? []) {
        fn({ type: LANG_EVENT });
      }
    },
  };
}

function makeCompany(permissions: string[]): Company {
  return {
    id: 7,
    name: 'Fjord Konsult AS',
    orgnr: '938386730',
    role: 'eier',
    permissions,
    vat_registered: true,
    is_test: false,
    bank_accounts: [],
  } as unknown as Company;
}

const OWNER_COMPANY = makeCompany([
  'ledger:read',
  'ledger:write',
  'ledger:chart',
  'quotes:read',
  'quotes:write',
  'invoices:read',
  'invoices:write',
  'products:read',
  'products:write',
  'customers:read',
  'customers:write',
]);

function makeUsage(overrides: Partial<KiContextUsage> = {}): KiContextUsage {
  return {
    used_tokens: 16000,
    limit_tokens: 32000,
    model_context_tokens: 32768,
    percent_used: 50,
    warning: true,
    severity: 'warn',
    history_turns_included: 8,
    history_turns_total: 8,
    history_truncated: false,
    level: 'free',
    can_upgrade_level: true,
    next_level: 'medium',
    estimated: false,
    ...overrides,
  };
}

function makeProductProposal(index: number, overrides: Partial<ChatActionProposal> = {}): ChatActionProposal {
  return {
    action_id: 100 + index,
    action_type: 'api_utfor',
    title: `Opprett produkt: Tjeneste ${index}`,
    summary: `Oppretter produktet Tjeneste ${index}.`,
    requires_confirmation: true,
    preview_total: '1000.00',
    warnings: [],
    payload: {
      method: 'POST',
      path: '/api/v1/companies/7/produkter',
      body: { name: `Tjeneste ${index}`, unit_price: '1000.00', unit: 'time', tax_code: '3' },
      preview_card: {
        entity_kind: 'produkt',
        badge: 'Produkt',
        title: `Tjeneste ${index}`,
        subtitle: 'Per time · 25 % mva',
        amount: '1 000,00 kr',
        amount_caption: 'eks. mva',
        initials: `T${index}`,
        lines: [],
        primary_rows: [{ label: 'Enhet', value: 'time' }],
        detail_rows: [{ label: 'Salgskonto', value: '3000' }],
        callout: 'Kun grunndata i produktregisteret.',
        confirm_label: 'Opprett produkt',
        open_label: 'Åpne i Produkter',
      },
    },
    executed: false,
    result_kind: null,
    result_id: null,
    result_label: null,
    result_url: null,
    ...overrides,
  };
}

function makeInvoiceProposal(index: number, overrides: Partial<ChatActionProposal> = {}): ChatActionProposal {
  return {
    action_id: 200 + index,
    action_type: 'utkast_faktura',
    title: `Faktura til Kunde ${index} AS`,
    summary: `Oppretter fakturautkast til Kunde ${index} AS.`,
    requires_confirmation: true,
    preview_total: '12500.00',
    warnings: [],
    payload: {
      buyer_name: `Kunde ${index} AS`,
      buyer_orgnr: '938193045',
      due_days: 14,
      currency_code: 'NOK',
      lines: [
        {
          description: `Konsulentbistand ${index}`,
          quantity: '10',
          unit_price: '1000.00',
          tax_code: '3',
        },
      ],
    },
    executed: false,
    result_kind: null,
    result_id: null,
    result_label: null,
    result_url: null,
    ...overrides,
  };
}

function makeQuoteProposal(
  index: number,
  kind: 'tilbud' | 'ordrebekreftelse' = 'tilbud',
): ChatActionProposal {
  return {
    action_id: 300 + index,
    action_type: 'utkast_tilbud',
    title: `${kind === 'ordrebekreftelse' ? 'Ordrebekreftelse' : 'Tilbud'} til Firma ${index} AS`,
    summary: `Utkast til Firma ${index} AS.`,
    requires_confirmation: true,
    preview_total: '5000.00',
    warnings: [],
    payload: {
      kind,
      buyer_name: `Firma ${index} AS`,
      lines: [{ description: 'Arbeid', quantity: '5', unit_price: '800.00', tax_code: '3', unit: 'timer' }],
      preview_card: {
        entity_kind: kind,
        badge: kind === 'ordrebekreftelse' ? 'Ordrebekreftelse' : 'Tilbud',
        title: `Firma ${index} AS`,
        subtitle: 'Utkast · ikke lagret',
        amount: '5 000,00 kr',
        amount_caption: 'inkl. mva',
        initials: `F${index}`,
        lines: [],
        primary_rows: [],
        detail_rows: [],
        callout: null,
        confirm_label: kind === 'ordrebekreftelse' ? 'Opprett ordrebekreftelse' : 'Opprett tilbudsutkast',
        open_label: 'Åpne i Tilbud og ordre',
      },
    },
    executed: false,
    result_kind: null,
    result_id: null,
    result_label: null,
    result_url: null,
  };
}

describe('KI context warning banner (> 50% context)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it('places Start ny samtale FIRST as primary green and Bytt til / Oppgrader KI SECOND as secondary, with concise copy', async () => {
    stubFakeDom('nb');
    const { createKiContextWarning } = await import('../ki_context_warning');
    const onNewChat = vi.fn();
    const onSwitchLevel = vi.fn();
    const banner = createKiContextWarning({
      isLevelAvailable: (lv) => lv === 'medium',
      onSwitchLevel,
      onNewChat,
    });
    const el = banner.element as unknown as FakeNode;

    // Below 50% -> hidden
    banner.update(makeUsage({ percent_used: 42, warning: false, severity: 'ok' }));
    expect(el.hidden).toBe(true);

    // 50% -> visible warn with Start ny samtale FIRST (primary green) and Bytt til Medium SECOND (secondary)
    banner.update(makeUsage({ percent_used: 50, warning: true, severity: 'warn' }));
    expect(el.hidden).toBe(false);
    expect(el.dataset.severity).toBe('warn');
    expect(el.allText()).toContain('50 %');
    expect(el.allText()).toContain('Mye arbeid for denne KI-en. Start en ny samtale eller oppgrader KI.');
    expect(el.allText()).not.toContain('av konteksten er brukt');
    expect(el.allText()).not.toContain('\u2014');

    const actionRow = el.findAll((n) => n.className === 'ki-ctx-warn__actions')[0];
    expect(actionRow?.children).toHaveLength(2);
    expect(actionRow?.children[0]?.dataset.role).toBe('context-new-chat');
    expect(actionRow?.children[0]?.className).toContain('ki-ctx-warn__btn--primary');
    expect(actionRow?.children[0]?.textContent).toBe('Start ny samtale');
    expect(actionRow?.children[1]?.dataset.role).toBe('context-switch-level');
    expect(actionRow?.children[1]?.className).toContain('ki-ctx-warn__btn--secondary');
    expect(actionRow?.children[1]?.textContent).toBe('Bytt til Medium');

    actionRow?.children[0]?.dispatch('click');
    expect(onNewChat).toHaveBeenCalledTimes(1);
    actionRow?.children[1]?.dispatch('click');
    expect(onSwitchLevel).toHaveBeenCalledWith('medium');

    // Dismissing at warn hides it and suppresses subsequent warn updates
    const dismissBtn = el.findAll((n) => n.dataset.role === 'context-dismiss')[0];
    expect(dismissBtn?.getAttribute('aria-label')).toBe('Skjul varsel');
    dismissBtn?.dispatch('click');
    expect(el.hidden).toBe(true);

    banner.update(makeUsage({ percent_used: 72, warning: true, severity: 'warn' }));
    expect(el.hidden).toBe(true);

    // Climbing to high (>= 80%) automatically re-shows the banner!
    banner.update(makeUsage({ percent_used: 85, warning: true, severity: 'high' }));
    expect(el.hidden).toBe(false);
    expect(el.dataset.severity).toBe('high');
    expect(el.allText()).toContain('85 %');

    // Reset hides cleanly and clears dismissal
    banner.reset();
    expect(el.hidden).toBe(true);
    banner.update(makeUsage({ percent_used: 55, warning: true, severity: 'warn' }));
    expect(el.hidden).toBe(false);
    banner.destroy();
  });

  it('uses ultra-concise copy in compact mode, renders /planer/ as secondary, omits billing on employee surfaces, and switches to English', async () => {
    const dom = stubFakeDom('nb');
    const { createKiContextWarning } = await import('../ki_context_warning');

    // Compact banner (Help Drawer / /kontohjelp/ / /analyse/)
    const compactBanner = createKiContextWarning({
      compact: true,
      isLevelAvailable: () => false,
      onSwitchLevel: vi.fn(),
      onNewChat: vi.fn(),
    });
    compactBanner.update(makeUsage({ percent_used: 62, can_upgrade_level: true, next_level: 'medium' }));
    const compactEl = compactBanner.element as unknown as FakeNode;
    const msgEl = compactEl.findAll((n) => n.dataset.role === 'context-message')[0];
    expect(msgEl?.textContent).toBe('Mye arbeid for KI-en. Start ny samtale eller oppgrader.');

    const actionRow = compactEl.findAll((n) => n.className === 'ki-ctx-warn__actions')[0];
    expect(actionRow?.children[0]?.dataset.role).toBe('context-new-chat');
    expect(actionRow?.children[0]?.className).toContain('ki-ctx-warn__btn--primary');
    expect(actionRow?.children[1]?.dataset.role).toBe('context-upgrade-link');
    expect(actionRow?.children[1]?.className).toContain('ki-ctx-warn__btn--secondary');
    expect(actionRow?.children[1]?.href).toBe('/planer/');
    expect(actionRow?.children[1]?.textContent).toBe('Oppgrader KI');

    // Live switch to English
    dom.setLang('en');
    expect(compactEl.findAll((n) => n.dataset.role === 'context-message')[0]?.textContent).toBe(
      'Heavy load for AI. Start new chat or upgrade.',
    );
    expect(compactEl.findAll((n) => n.dataset.role === 'context-new-chat')[0]?.textContent).toBe('Start new chat');
    expect(compactEl.findAll((n) => n.dataset.role === 'context-upgrade-link')[0]?.textContent).toBe('Upgrade AI');
    expect(compactEl.findAll((n) => n.dataset.role === 'context-dismiss')[0]?.getAttribute('aria-label')).toBe(
      'Dismiss warning',
    );

    // Employee surface (`allowUpgradeLink: false`) -> zero /planer/ links, concise no-upgrade copy
    const empBanner = createKiContextWarning({
      compact: true,
      allowUpgradeLink: false,
      isLevelAvailable: () => false,
      onSwitchLevel: vi.fn(),
      onNewChat: vi.fn(),
    });
    empBanner.update(makeUsage({ percent_used: 60, can_upgrade_level: true, next_level: 'medium' }));
    const empEl = empBanner.element as unknown as FakeNode;
    expect(empEl.findAll((n) => n.tagName === 'A')).toHaveLength(0);
    expect(empEl.findAll((n) => n.dataset.role === 'context-message')[0]?.textContent).toBe(
      'High context used. Start a new chat.',
    );

    compactBanner.destroy();
    empBanner.destroy();
  });

  it('renders a multi-level Bytt KI-nivå select when 2+ higher levels are available and switches to Smart or Ultra', async () => {
    const dom = stubFakeDom('nb');
    const { createKiContextWarning } = await import('../ki_context_warning');
    const onSwitchLevel = vi.fn();
    const banner = createKiContextWarning({
      isLevelAvailable: (lv) => lv === 'medium' || lv === 'thinking' || lv === 'ultra',
      onSwitchLevel,
      onNewChat: vi.fn(),
    });
    const el = banner.element as unknown as FakeNode;

    banner.update(makeUsage({ level: 'free', percent_used: 58, can_upgrade_level: true, next_level: 'medium' }));
    const select = el.findAll((n) => n.dataset.role === 'context-level-select')[0];
    expect(select).toBeDefined();
    expect(select?.tagName).toBe('SELECT');
    expect(select?.getAttribute('aria-label')).toBe('Bytt KI-nivå');

    const options = select?.children ?? [];
    expect(options).toHaveLength(4);
    expect(options[0]?.disabled).toBe(true);
    expect(options[0]?.textContent).toBe('Bytt KI-nivå');
    expect(options[1]?.value).toBe('medium');
    expect(options[1]?.textContent).toBe('Medium · større kontekst');
    expect(options[2]?.value).toBe('thinking');
    expect(options[2]?.textContent).toBe('Smart · tenkende modell');
    expect(options[3]?.value).toBe('ultra');
    expect(options[3]?.textContent).toBe('Ultra · størst kontekst');

    select!.value = 'thinking';
    select!.dispatch('change');
    expect(onSwitchLevel).toHaveBeenCalledWith('thinking');
    expect(select!.value).toBe('');

    select!.value = 'ultra';
    select!.dispatch('change');
    expect(onSwitchLevel).toHaveBeenCalledWith('ultra');

    // Switching language to English updates placeholder and options
    dom.setLang('en');
    const enSelect = el.findAll((n) => n.dataset.role === 'context-level-select')[0];
    expect(enSelect?.children[0]?.textContent).toBe('Change AI level');
    expect(enSelect?.children[2]?.textContent).toBe('Smart · thinking model');
    expect(enSelect?.children[3]?.textContent).toBe('Ultra · largest context');

    // Only 1 higher level available (on Smart -> Ultra) renders a secondary button instead of select
    banner.update(makeUsage({ level: 'thinking', percent_used: 65, can_upgrade_level: true, next_level: 'ultra' }));
    expect(el.findAll((n) => n.dataset.role === 'context-level-select')).toHaveLength(0);
    const ultraBtn = el.findAll((n) => n.dataset.role === 'context-switch-level')[0];
    expect(ultraBtn?.textContent).toBe('Switch to Ultra');
    ultraBtn?.dispatch('click');
    expect(onSwitchLevel).toHaveBeenCalledWith('ultra');

    banner.destroy();
  });

  it('shows Komprimer samtale only when compaction is supported/allowed, handles compaction + errors, and renders compaction dividers cleanly', async () => {
    stubFakeDom('nb');
    const { createKiContextWarning } = await import('../ki_context_warning');
    const { createCompactionMessage } = await import('../ki_conversation/message');
    const { ApiError } = await import('../api');

    let resolveCompact: () => void = () => undefined;
    const onCompact = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveCompact = resolve;
        }),
    );

    const banner = createKiContextWarning({
      isLevelAvailable: (lv) => lv === 'thinking' || lv === 'ultra',
      onSwitchLevel: vi.fn(),
      onNewChat: vi.fn(),
      onCompact,
    });
    const el = banner.element as unknown as FakeNode;

    // Lite/free (`supports_compaction: false`, `can_compact: false`) -> NO compact button
    banner.update(
      makeUsage({
        level: 'free',
        percent_used: 62,
        supports_compaction: false,
        can_compact: false,
      }),
    );
    expect(el.findAll((n) => n.dataset.role === 'context-compact')).toHaveLength(0);

    // Medium with `can_compact: true` -> Komprimer samtale placed right after Start ny samtale
    banner.update(
      makeUsage({
        level: 'medium',
        percent_used: 68,
        supports_compaction: true,
        can_compact: true,
      }),
    );
    const actionRow = el.findAll((n) => n.className === 'ki-ctx-warn__actions')[0];
    expect(actionRow?.children[0]?.dataset.role).toBe('context-new-chat');
    expect(actionRow?.children[1]?.dataset.role).toBe('context-compact');
    expect(actionRow?.children[1]?.textContent).toBe('Komprimer samtale');

    // Clicking disables controls and displays Komprimerer …
    const compactBtn = actionRow?.children[1];
    compactBtn?.dispatch('click');
    expect(onCompact).toHaveBeenCalledTimes(1);
    expect(compactBtn?.disabled).toBe(true);
    expect(compactBtn?.textContent).toBe('Komprimerer …');
    expect(actionRow?.children[0]?.disabled).toBe(true);

    // Completing compaction updates usage below 50% and clears banner
    resolveCompact();
    await vi.waitFor(() => expect(onCompact).toHaveBeenCalledTimes(1));
    banner.update(makeUsage({ level: 'medium', percent_used: 18, warning: false, severity: 'ok' }));
    expect(el.hidden).toBe(true);

    // Compaction failure surfaces calm inline error without hiding the banner
    const failingBanner = createKiContextWarning({
      onNewChat: vi.fn(),
      onCompact: vi.fn().mockRejectedValue(new ApiError(502, 'Komprimering feilet midlertidig.', 'ki_failed')),
    });
    const failEl = failingBanner.element as unknown as FakeNode;
    failingBanner.update(makeUsage({ level: 'ultra', percent_used: 82, can_upgrade_level: false, can_compact: true }));
    failEl.findAll((n) => n.dataset.role === 'context-compact')[0]?.dispatch('click');
    await vi.waitFor(() =>
      expect(failEl.findAll((n) => n.dataset.role === 'context-error')[0]?.textContent).toBe(
        'Komprimering feilet midlertidig.',
      ),
    );
    expect(failEl.hidden).toBe(false);

    // Compaction divider renders as collapsed <details> (never a chat bubble)
    const divider = createCompactionMessage('Oppsummert: 3 bilag kontrollert.') as unknown as FakeNode;
    expect(divider.tagName).toBe('DETAILS');
    expect(divider.className).toBe('chat-compaction-divider');
    expect(divider.open).toBe(false);
    expect(divider.allText()).toContain('Samtalen ble komprimert · tidligere meldinger oppsummert for KI');
    expect(divider.allText()).toContain('Oppsummert: 3 bilag kontrollert.');
    expect(divider.findAll((n) => n.className.includes('chat-bubble'))).toHaveLength(0);

    banner.destroy();
    failingBanner.destroy();
  });
});

describe('KI multi-action batch workbench, Preview, and Quick Edit', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it('delegates 1 proposal unchanged, omits repeated type badges in homogeneous batches, and keeps badges in mixed batches', async () => {
    stubFakeDom('nb');
    const executeSpy = vi.fn();
    vi.doMock('../api_autopost', () => ({ executeKiChatAction: executeSpy }));

    const { renderChatActionGroup } = await import('./inline_batch_stack');
    const host = {
      getCompany: () => OWNER_COMPANY,
      getActiveThreadId: () => 12,
      getLevel: () => 'free' as const,
      pendingVoucherFiles: new Map<number, File[]>(),
      clearThreadVoucherFiles: () => {},
    };

    // Single proposal -> standard card, not .compact-batch
    const single = renderChatActionGroup([makeProductProposal(1)], host) as unknown as FakeNode;
    expect(single.className).not.toContain('compact-batch');
    expect(executeSpy).not.toHaveBeenCalled();

    // 3 products (homogeneous) -> no repeated row type pills, hasBatchPrimary=true
    const batch = renderChatActionGroup(
      [makeProductProposal(1), makeProductProposal(2), makeProductProposal(3)],
      host,
    ) as unknown as FakeNode;
    expect(batch.className).toBe('compact-batch');
    expect(batch.dataset.mixedBatch).toBe('false');
    expect(batch.dataset.hasBatchPrimary).toBe('true');
    expect(batch.findAll((n) => n.className === 'compact-batch__badge')).toHaveLength(0);
    expect(executeSpy).not.toHaveBeenCalled();

    // Open links have no decorative trailing arrow (Unslop #35)
    const rowLinks = batch.findAll((n) => n.dataset.role === 'batch-row-link');
    expect(rowLinks.every((l) => l.textContent === 'Åpne')).toBe(true);

    const title = batch.findAll((n) => n.dataset.role === 'batch-title')[0];
    expect(title?.textContent).toBe('3 produkter klare');
    const progress = batch.findAll((n) => n.dataset.role === 'batch-progress')[0];
    expect(progress?.textContent).toBe('0 av 3 lagret');
    const total = batch.findAll((n) => n.dataset.role === 'batch-total')[0];
    expect(total?.textContent).toContain('3');

    // Row #1 expanded, #2 & #3 collapsed
    const heads = batch.findAll((n) => n.dataset.role === 'batch-row-head');
    expect(heads).toHaveLength(3);
    expect(heads[0]?.getAttribute('aria-expanded')).toBe('true');
    expect(heads[1]?.getAttribute('aria-expanded')).toBe('false');
    expect(heads[2]?.getAttribute('aria-expanded')).toBe('false');

    // Vis alle expands all rows and switches label to Skjul alle
    const toggleAll = batch.findAll((n) => n.dataset.role === 'batch-toggle-all')[0];
    expect(toggleAll?.textContent).toBe('Vis alle');
    toggleAll?.dispatch('click');
    expect(heads.every((h) => h.getAttribute('aria-expanded') === 'true')).toBe(true);
    expect(toggleAll?.textContent).toBe('Skjul alle');
    expect(executeSpy).not.toHaveBeenCalled();

    // Mixed batch -> shows per-row type badges
    const mixed = renderChatActionGroup([makeInvoiceProposal(1), makeProductProposal(2)], host) as unknown as FakeNode;
    expect(mixed.dataset.mixedBatch).toBe('true');
    expect(mixed.findAll((n) => n.className === 'compact-batch__badge')).toHaveLength(2);
  });

  it('renders Rediger + Forhåndsvis on pending invoice, quote, order, and product cards with calm badges (no sparkle SVG)', async () => {
    const dom = stubFakeDom('nb');
    const executeSpy = vi.fn();
    vi.doMock('../api_autopost', () => ({ executeKiChatAction: executeSpy }));

    const { renderChatActionCard } = await import('../ki_chat_action_card');
    const host = {
      getCompany: () => OWNER_COMPANY,
      getActiveThreadId: () => 12,
      getLevel: () => 'free' as const,
      pendingVoucherFiles: new Map<number, File[]>(),
      clearThreadVoucherFiles: () => {},
    };

    const samples = [
      makeInvoiceProposal(1),
      makeQuoteProposal(1, 'tilbud'),
      makeQuoteProposal(2, 'ordrebekreftelse'),
      makeProductProposal(1),
    ];

    for (const sample of samples) {
      const card = renderChatActionCard(sample, host) as unknown as FakeNode;
      const article = card.findAll((n) => n.tagName === 'ARTICLE')[0];
      expect(article?.className).toBe('compact-card');
      expect(article?.dataset.pending).toBe('true');

      // At most 2 calm badges, zero sparkle SVGs inside badges
      const badges = card.findAll((n) => n.className.includes('compact-badge'));
      expect(badges.length).toBeLessThanOrEqual(2);
      expect(badges.every((b) => b.findAll((c) => c.tagName === 'SVG').length === 0)).toBe(true);

      // Both Rediger and Forhåndsvis controls present
      const editBtn = card.findAll((n) => n.dataset.role === 'edit-proposal')[0];
      const previewBtn = card.findAll((n) => n.dataset.role === 'preview-proposal')[0];
      expect(editBtn).toBeDefined();
      expect(previewBtn?.textContent).toBe('Forhåndsvis');

      // Clicking Forhåndsvis opens live preview dialog without mutating DB
      previewBtn?.dispatch('click');
      const previewDialog = dom.body.findAll((n) => n.className.includes('compact-doc-preview-dialog'))[0];
      expect(previewDialog?.open).toBe(true);
      expect(executeSpy).not.toHaveBeenCalled();

      // Clicking Rediger inside preview closes preview FIRST (depth <= 1) and opens edit dialog
      const switchToEdit = previewDialog?.findAll((n) => n.dataset.role === 'preview-to-edit')[0];
      expect(switchToEdit).toBeDefined();
      switchToEdit?.dispatch('click');
      expect(previewDialog?.open).toBe(false);
      const editDialog = dom.body.findAll((n) => n.className === 'compact-edit-dialog')[0];
      expect(editDialog?.open).toBe(true);
      editDialog?.close();
    }
  });

  it('edits an invoice inside a batch via exact BigInt math, updates row + batch total, and passes action_id + payload on execution', async () => {
    const dom = stubFakeDom('nb');
    const executeSpy = vi.fn().mockImplementation(async (_cid: number, _tid: number, req: Record<string, unknown>) => ({
      company_id: 7,
      thread_id: 12,
      action_id: Number(req.action_id ?? 201),
      action_type: 'utkast_faktura',
      result_kind: 'faktura_utkast',
      result_id: 501,
      result_label: 'Fakturautkast #501',
      result_url: '/faktura/#utkast-501',
      summary: 'Opprettet fakturautkast',
      attached_documents: [],
      attachment_warnings: [],
    }));
    vi.doMock('../api_autopost', () => ({ executeKiChatAction: executeSpy }));

    const { renderChatActionGroup } = await import('./inline_batch_stack');
    const { isProposalLocallyEdited } = await import('./proposal_preview_edit');

    const p1 = makeInvoiceProposal(1); // 10 * 1000 * 1.25 = 12 500,00 kr
    const p2 = makeInvoiceProposal(2); // 10 * 1000 * 1.25 = 12 500,00 kr
    const batch = renderChatActionGroup([p1, p2], {
      getCompany: () => OWNER_COMPANY,
      getActiveThreadId: () => 12,
      getLevel: () => 'free' as const,
      pendingVoucherFiles: new Map<number, File[]>(),
      clearThreadVoucherFiles: () => {},
    }) as unknown as FakeNode;

    // Initial combined total = 25 000,00 kr
    const totalEl = batch.findAll((n) => n.dataset.role === 'batch-total')[0];
    expect(totalEl?.textContent).toContain('25');

    // Open Quick Edit on row #1 (expanded by default)
    const editBtn = batch.findAll((n) => n.dataset.role === 'edit-proposal')[0];
    expect(editBtn).toBeDefined();
    editBtn?.dispatch('click');

    const editDialog = dom.body.findAll((n) => n.className === 'compact-edit-dialog')[0];
    expect(editDialog?.open).toBe(true);

    // Edit buyer name + unit price to 2000.00 (10 * 2000 * 1.25 = 25 000,00 kr)
    const buyerInp = editDialog?.findAll((n) => n.name === 'buyer_name')[0];
    const priceInp = editDialog?.findAll((n) => n.name === 'line_price_0')[0];
    const formEl = editDialog?.findAll((n) => n.tagName === 'FORM')[0];
    expect(buyerInp).toBeDefined();
    expect(priceInp).toBeDefined();
    buyerInp!.value = 'Birkeland Bygg AS';
    priceInp!.value = '2000,00';
    priceInp!.dispatch('input');
    formEl!.dispatch('submit');

    expect(editDialog?.open).toBe(false);
    expect(isProposalLocallyEdited(p1)).toBe(true);
    expect(p1.preview_total).toBe('25000.00');
    expect((p1.payload.preview as Record<string, string>).total_eks_mva).toBe('20000.00');
    expect((p1.payload.preview as Record<string, string>).total_mva).toBe('5000.00');
    expect((p1.payload.preview as Record<string, string>).total_inkl_mva).toBe('25000.00');

    // Batch row title, row amount, AND combined batch total (25 000 + 12 500 = 37 500) updated immediately!
    const rowTitles = batch.findAll((n) => n.className === 'compact-batch__row-title');
    expect(rowTitles[0]?.textContent).toBe('Birkeland Bygg AS');
    const rowAmounts = batch.findAll((n) => n.className === 'compact-batch__row-amount');
    expect(rowAmounts[0]?.textContent).toContain('25');
    expect(totalEl?.textContent).toContain('37');

    // Running Opprett alle sends BOTH action_id AND edited payload for p1, and only action_id for unedited p2!
    const runAllBtn = batch.findAll((n) => n.dataset.role === 'batch-execute-all')[0];
    runAllBtn?.dispatch('click');
    await vi.waitFor(() => expect(executeSpy).toHaveBeenCalledTimes(2));

    const call1 = executeSpy.mock.calls[0]?.[2] as Record<string, unknown>;
    const call2 = executeSpy.mock.calls[1]?.[2] as Record<string, unknown>;
    expect(call1.action_id).toBe(201);
    expect((call1.payload as Record<string, unknown>).buyer_name).toBe('Birkeland Bygg AS');
    expect(call2.action_id).toBe(202);
    expect(call2.payload).toBeUndefined();
  });

  it('edits a product via Quick Edit and recalculates VAT/gross without floats', async () => {
    const dom = stubFakeDom('nb');
    const executeSpy = vi.fn().mockResolvedValue({
      company_id: 7,
      thread_id: 12,
      action_id: 101,
      action_type: 'api_utfor',
      result_kind: 'produkt',
      result_id: 99,
      result_label: 'Produkt #99',
      result_url: '/produkter/',
      summary: 'Opprettet produkt',
      attached_documents: [],
      attachment_warnings: [],
    });
    vi.doMock('../api_autopost', () => ({ executeKiChatAction: executeSpy }));

    const { mountInlineEntityFromChatAction } = await import('./inline_entity_card');
    const prod = makeProductProposal(1);
    const card = mountInlineEntityFromChatAction(prod, {
      getCompany: () => OWNER_COMPANY,
      getActiveThreadId: () => 12,
    }) as unknown as FakeNode;

    card.findAll((n) => n.dataset.role === 'edit-proposal')[0]?.dispatch('click');
    const dialog = dom.body.findAll((n) => n.className === 'compact-edit-dialog')[0];
    const nameInp = dialog?.findAll((n) => n.name === 'name')[0];
    const priceInp = dialog?.findAll((n) => n.name === 'unit_price')[0];
    const formEl = dialog?.findAll((n) => n.tagName === 'FORM')[0];
    nameInp!.value = 'Rådgivning senior';
    priceInp!.value = '1499,90';
    formEl!.dispatch('submit');

    expect(prod.preview_total).toBe('1499.90');
    expect((prod.payload.body as Record<string, unknown>).name).toBe('Rådgivning senior');
    expect(card.allText()).toContain('Rådgivning senior');

    // Confirming edited product passes both action_id AND payload
    card.findAll((n) => n.dataset.role === 'confirm-entity-action')[0]?.dispatch('click');
    await vi.waitFor(() => expect(executeSpy).toHaveBeenCalledTimes(1));
    const req = executeSpy.mock.calls[0]?.[2] as Record<string, unknown>;
    expect(req.action_id).toBe(101);
    expect((req.payload as Record<string, Record<string, unknown>>).body?.unit_price).toBe('1499.90');
  });

  it('formats headings for multiple invoices, quotes, order confirmations, and mixed batches', async () => {
    stubFakeDom('nb');
    vi.doMock('../api_autopost', () => ({ executeKiChatAction: vi.fn() }));
    const { batchHeadingLabel } = await import('./inline_batch_stack');

    expect(batchHeadingLabel([makeInvoiceProposal(1), makeInvoiceProposal(2), makeInvoiceProposal(3)])).toBe(
      '3 fakturautkast klare',
    );
    expect(batchHeadingLabel([makeQuoteProposal(1, 'tilbud'), makeQuoteProposal(2, 'tilbud')])).toBe(
      '2 tilbudsutkast klare',
    );
    expect(
      batchHeadingLabel([
        makeQuoteProposal(1, 'ordrebekreftelse'),
        makeQuoteProposal(2, 'ordrebekreftelse'),
        makeQuoteProposal(3, 'ordrebekreftelse'),
      ]),
    ).toBe('3 ordrebekreftelser klare');
    expect(batchHeadingLabel([makeInvoiceProposal(1), makeProductProposal(2)])).toBe(
      '2 forslag klare',
    );
  });

  it('executes Opprett alle sequentially, updates progress 0/3 -> 3/3, and skips items with pending clarifications', async () => {
    stubFakeDom('nb');
    const order: string[] = [];
    const executeSpy = vi.fn().mockImplementation(async (_cid: number, _tid: number, payload: { action_id?: number }) => {
      const id = payload.action_id ?? 0;
      order.push(`start-${id}`);
      await Promise.resolve();
      order.push(`end-${id}`);
      return {
        company_id: 7,
        thread_id: 12,
        action_id: id,
        action_type: 'api_utfor',
        result_kind: 'produkt',
        result_id: id,
        result_label: `Produkt #${id}`,
        result_url: '/produkter/',
        summary: `Opprettet produkt #${id}`,
        attached_documents: [],
        attachment_warnings: [],
      };
    });
    vi.doMock('../api_autopost', () => ({ executeKiChatAction: executeSpy }));

    const { renderChatActionGroup } = await import('./inline_batch_stack');
    const host = {
      getCompany: () => OWNER_COMPANY,
      getActiveThreadId: () => 12,
      getLevel: () => 'free' as const,
      pendingVoucherFiles: new Map<number, File[]>(),
      clearThreadVoucherFiles: () => {},
    };

    const p1 = makeProductProposal(1);
    const p2 = makeInvoiceProposal(2, {
      payload: {
        buyer_name: 'Ukjent',
        clarifications: [
          {
            key: 'buyer_register_confirm',
            kind: 'confirm',
            question: 'Mente du Ukjent AS?',
            blocking: true,
            options: [{ id: 'accept', label: 'Ja', style: 'primary' }],
          },
        ],
      },
    });
    const p3 = makeProductProposal(3);

    const batch = renderChatActionGroup([p1, p2, p3], host) as unknown as FakeNode;
    const executeAllBtn = batch.findAll((n) => n.dataset.role === 'batch-execute-all')[0];
    expect(executeAllBtn?.hidden).toBe(false);
    expect(executeAllBtn?.textContent).toBe('Opprett alle (2)');

    executeAllBtn?.dispatch('click');
    await vi.waitFor(() => expect(executeSpy).toHaveBeenCalledTimes(2));

    expect(order).toEqual(['start-101', 'end-101', 'start-103', 'end-103']);
    expect(p1.executed).toBe(true);
    expect(p2.executed).toBe(false);
    expect(p3.executed).toBe(true);

    const progress = batch.findAll((n) => n.dataset.role === 'batch-progress')[0];
    expect(progress?.textContent).toBe('2 av 3 lagret');
    expect(executeAllBtn?.hidden).toBe(true);
    expect(batch.dataset.hasBatchPrimary).toBe('false');

    executeSpy.mockClear();
    const cleanBatch = renderChatActionGroup(
      [makeProductProposal(1), makeProductProposal(2), makeProductProposal(3)],
      host,
    ) as unknown as FakeNode;
    const run3Btn = cleanBatch.findAll((n) => n.dataset.role === 'batch-execute-all')[0];
    expect(run3Btn?.textContent).toBe('Opprett alle (3)');
    run3Btn?.dispatch('click');
    await vi.waitFor(() => expect(executeSpy).toHaveBeenCalledTimes(3));
    const cleanProgress = cleanBatch.findAll((n) => n.dataset.role === 'batch-progress')[0];
    expect(cleanProgress?.textContent).toBe('3 av 3 fullført');
    expect(cleanProgress?.dataset.complete).toBe('true');
  });

  it('pauses cleanly on error during Opprett alle and advances to next item on manual confirm', async () => {
    stubFakeDom('nb');
    const executeSpy = vi
      .fn()
      .mockResolvedValueOnce({
        company_id: 7,
        thread_id: 12,
        action_id: 101,
        action_type: 'api_utfor',
        result_kind: 'produkt',
        result_id: 1,
        result_label: 'Produkt 1',
        result_url: '/produkter/',
        summary: 'Opprettet produkt 1',
      })
      .mockRejectedValueOnce(new Error('boom'));
    vi.doMock('../api_autopost', () => ({ executeKiChatAction: executeSpy }));

    const { renderChatActionGroup } = await import('./inline_batch_stack');
    const host = {
      getCompany: () => OWNER_COMPANY,
      getActiveThreadId: () => 12,
      getLevel: () => 'free' as const,
      pendingVoucherFiles: new Map<number, File[]>(),
      clearThreadVoucherFiles: () => {},
    };

    const batch = renderChatActionGroup(
      [makeProductProposal(1), makeProductProposal(2), makeProductProposal(3)],
      host,
    ) as unknown as FakeNode;

    const runBtn = batch.findAll((n) => n.dataset.role === 'batch-execute-all')[0];
    runBtn?.dispatch('click');
    await vi.waitFor(() => expect(executeSpy).toHaveBeenCalledTimes(2));

    const errEl = batch.findAll((n) => n.dataset.role === 'batch-error')[0];
    expect(errEl?.hidden).toBe(false);
    expect(errEl?.textContent).toContain('Stoppet ved punkt 2');
    const heads = batch.findAll((n) => n.dataset.role === 'batch-row-head');
    expect(heads[1]?.getAttribute('aria-expanded')).toBe('true');

    executeSpy.mockResolvedValueOnce({
      company_id: 7,
      thread_id: 12,
      action_id: 101,
      action_type: 'api_utfor',
      result_kind: 'produkt',
      result_id: 1,
      result_label: 'Produkt 1',
      result_url: '/produkter/',
      summary: 'Opprettet produkt 1',
    });
    const manualBatch = renderChatActionGroup(
      [makeProductProposal(1), makeProductProposal(2)],
      host,
    ) as unknown as FakeNode;
    const manualHeads = manualBatch.findAll((n) => n.dataset.role === 'batch-row-head');
    expect(manualHeads[0]?.getAttribute('aria-expanded')).toBe('true');
    expect(manualHeads[1]?.getAttribute('aria-expanded')).toBe('false');

    const firstConfirm = manualBatch.findAll((n) => n.dataset.role === 'confirm-entity-action')[0];
    firstConfirm?.dispatch('click');
    await vi.waitFor(() =>
      expect(manualBatch.findAll((n) => n.dataset.role === 'batch-progress')[0]?.textContent).toBe(
        '1 av 2 lagret',
      ),
    );
    expect(manualHeads[1]?.getAttribute('aria-expanded')).toBe('true');
  });

  it('enforces entity-specific write permissions while keeping Forhåndsvis available to read-only users', async () => {
    stubFakeDom('nb');
    vi.doMock('../api_autopost', () => ({ executeKiChatAction: vi.fn() }));
    const { mountInlineQuoteFromChatAction } = await import('./inline_quote_card');
    const { mountInlineEntityFromChatAction } = await import('./inline_entity_card');
    const { mountInlineInvoiceFromChatAction } = await import('../faktura/inline_invoice_card');

    const restricted = makeCompany(['ledger:read', 'quotes:read', 'products:read', 'invoices:read']);
    const invEl = mountInlineInvoiceFromChatAction(makeInvoiceProposal(1), {
      surface: 'chat',
      getCompany: () => restricted,
      getActiveThreadId: () => 1,
    }) as unknown as FakeNode;
    expect(invEl.findAll((n) => n.dataset.role === 'create-inline-draft')).toHaveLength(0);
    expect(invEl.findAll((n) => n.dataset.role === 'edit-proposal')).toHaveLength(0);
    expect(invEl.findAll((n) => n.dataset.role === 'preview-proposal')).toHaveLength(1);

    const quoteEl = mountInlineQuoteFromChatAction(makeQuoteProposal(1), {
      getCompany: () => restricted,
      getActiveThreadId: () => 1,
    }) as unknown as FakeNode;
    expect(quoteEl.findAll((n) => n.dataset.role === 'confirm-quote-draft')).toHaveLength(0);
    expect(quoteEl.findAll((n) => n.dataset.role === 'edit-proposal')).toHaveLength(0);
    expect(quoteEl.findAll((n) => n.dataset.role === 'preview-proposal')).toHaveLength(1);

    const prodEl = mountInlineEntityFromChatAction(makeProductProposal(1), {
      getCompany: () => restricted,
      getActiveThreadId: () => 1,
    }) as unknown as FakeNode;
    expect(prodEl.findAll((n) => n.dataset.role === 'confirm-entity-action')).toHaveLength(0);
    expect(prodEl.findAll((n) => n.dataset.role === 'edit-proposal')).toHaveLength(0);
    expect(prodEl.findAll((n) => n.dataset.role === 'preview-proposal')).toHaveLength(1);

    const tilbudRole = makeCompany(['quotes:read', 'quotes:write', 'customers:write']);
    const quoteAllowedEl = mountInlineQuoteFromChatAction(makeQuoteProposal(1), {
      getCompany: () => tilbudRole,
      getActiveThreadId: () => 1,
    }) as unknown as FakeNode;
    expect(quoteAllowedEl.findAll((n) => n.dataset.role === 'confirm-quote-draft')).toHaveLength(1);
    expect(quoteAllowedEl.findAll((n) => n.dataset.role === 'edit-proposal')).toHaveLength(1);

    const prodBlockedEl = mountInlineEntityFromChatAction(makeProductProposal(1), {
      getCompany: () => tilbudRole,
      getActiveThreadId: () => 1,
    }) as unknown as FakeNode;
    expect(prodBlockedEl.findAll((n) => n.dataset.role === 'confirm-entity-action')).toHaveLength(0);

    const memberRole = makeCompany(['ledger:write', 'products:write']);
    const kontoProposal = makeProductProposal(4, {
      payload: {
        method: 'POST',
        path: '/api/v1/companies/7/kontoplan',
        preview_card: {
          entity_kind: 'konto',
          badge: 'Konto',
          title: '6890 Annet',
          subtitle: 'Kostnad',
          amount: null,
          amount_caption: null,
          initials: '68',
          lines: [],
          primary_rows: [],
          detail_rows: [],
          callout: null,
          confirm_label: 'Opprett konto',
          open_label: 'Åpne i Kontoplan',
        },
      },
    });
    const kontoBlocked = mountInlineEntityFromChatAction(kontoProposal, {
      getCompany: () => memberRole,
      getActiveThreadId: () => 1,
    }) as unknown as FakeNode;
    expect(kontoBlocked.findAll((n) => n.dataset.role === 'confirm-entity-action')).toHaveLength(0);
  });
});
