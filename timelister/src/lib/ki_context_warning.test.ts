import { afterEach, describe, expect, it, vi } from 'vitest';

import type { KiContextUsage } from './ki_context_warning';

type Listener = (event: unknown) => void;

class FakeNode {
  tagName: string;
  value = '';
  className = '';
  textContent = '';
  type = '';
  title = '';
  hidden = false;
  disabled = false;
  open = false;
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
  }

  getAttribute(name: string): string | null {
    return this.attributes.get(name) ?? null;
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

  dispatch(type: string): void {
    for (const fn of this.listeners.get(type) ?? []) {
      fn({ type, target: this, preventDefault: () => undefined });
    }
  }

  findAll(predicate: (node: FakeNode) => boolean): FakeNode[] {
    const out: FakeNode[] = [];
    if (predicate(this)) out.push(this);
    for (const child of this.children) out.push(...child.findAll(predicate));
    return out;
  }

  allText(): string {
    if (this.children.length === 0) return this.textContent;
    return [this.textContent, ...this.children.map((c) => c.allText())].filter(Boolean).join(' ');
  }
}

function stubDom(): void {
  vi.stubGlobal('document', {
    createElement: (tag: string) => new FakeNode(tag),
    createElementNS: (_ns: string, tag: string) => new FakeNode(tag),
    documentElement: { dataset: { lang: 'nb' } },
  });
}

function makeUsage(overrides: Partial<KiContextUsage> = {}): KiContextUsage {
  return {
    used_tokens: 16000,
    limit_tokens: 32000,
    model_context_tokens: 32768,
    percent_used: 60,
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

describe('Timelister employee KI context warning & compaction', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it('renders multi-level select without billing links, supports Komprimer samtale only when allowed, and builds compaction divider', async () => {
    stubDom();
    const { createEmployeeCompactionDivider, createEmployeeContextWarning } = await import(
      './ki_context_warning'
    );
    const slot = new FakeNode('div');
    const onSwitchLevel = vi.fn();
    const onCompact = vi.fn().mockResolvedValue(undefined);
    const onNewChat = vi.fn();

    const ctrl = createEmployeeContextWarning({
      slot: slot as unknown as HTMLElement,
      getLevelLabel: (lv) => ({ free: 'Lite', medium: 'Medium', thinking: 'Smart', ultra: 'Ultra' }[lv]),
      isLevelAvailable: (lv) => lv !== 'free',
      onSwitchLevel,
      onCompact,
      onNewChat,
    });

    ctrl.update(makeUsage({ level: 'free', supports_compaction: false, can_compact: false }));
    expect(slot.findAll((n) => n.tagName === 'A')).toHaveLength(0);
    expect(slot.findAll((n) => n.dataset.role === 'context-compact')).toHaveLength(0);

    const select = slot.findAll((n) => n.dataset.role === 'context-level-select')[0]!;
    expect(select.children).toHaveLength(4);
    select.value = 'ultra';
    select.dispatch('change');
    expect(onSwitchLevel).toHaveBeenCalledWith('ultra');

    ctrl.update(makeUsage({ level: 'medium', supports_compaction: true, can_compact: true }));
    const compactBtn = slot.findAll((n) => n.dataset.role === 'context-compact')[0]!;
    expect(compactBtn.textContent).toBe('Komprimer samtale');
    compactBtn.dispatch('click');
    await vi.waitFor(() => expect(onCompact).toHaveBeenCalledTimes(1));

    const divider = createEmployeeCompactionDivider('Oppsummert tekst', (txt) => {
      const p = new FakeNode('p');
      p.textContent = txt;
      return p as unknown as DocumentFragment;
    }) as unknown as FakeNode;
    expect(divider.tagName).toBe('DETAILS');
    expect(divider.className).toBe('chat-compaction-divider');
    expect(divider.allText()).toContain('Oppsummert tekst');
  });

  it('guards abandoned onCompact() rejection/completion after reset() with monotonic compactGen', async () => {
    stubDom();
    const { ApiError } = await import('./api');
    const { createEmployeeContextWarning } = await import('./ki_context_warning');
    const slot = new FakeNode('div');

    let rejectFirst!: (err: unknown) => void;
    let resolveSecond!: () => void;
    const onCompact = vi
      .fn<() => Promise<void>>()
      .mockImplementationOnce(
        () =>
          new Promise<void>((_res, rej) => {
            rejectFirst = rej;
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise<void>((res) => {
            resolveSecond = res;
          }),
      );

    const ctrl = createEmployeeContextWarning({
      slot: slot as unknown as HTMLElement,
      getLevelLabel: (lv) => ({ free: 'Lite', medium: 'Medium', thinking: 'Smart', ultra: 'Ultra' }[lv]),
      isLevelAvailable: () => true,
      onSwitchLevel: vi.fn(),
      onCompact,
      onNewChat: vi.fn(),
    });

    // Thread A starts compacting
    ctrl.update(makeUsage({ level: 'medium', supports_compaction: true, can_compact: true }));
    const firstBtn = slot.findAll((n) => n.dataset.role === 'context-compact')[0]!;
    firstBtn.dispatch('click');
    expect(onCompact).toHaveBeenCalledTimes(1);

    // User switches to Thread B before Thread A's compaction finishes
    ctrl.reset();
    ctrl.update(makeUsage({ level: 'medium', supports_compaction: true, can_compact: true }));

    // Thread B starts its own compaction
    const secondBtn = slot.findAll((n) => n.dataset.role === 'context-compact')[0]!;
    secondBtn.dispatch('click');
    expect(onCompact).toHaveBeenCalledTimes(2);
    expect(secondBtn.disabled).toBe(true);

    // Abandoned Thread A compaction rejects -> must NOT leak error or clear Thread B's compacting state
    rejectFirst(new ApiError(500, 'Gammel tråd feilet', 'server_error'));
    await Promise.resolve();
    await Promise.resolve();

    expect(slot.findAll((n) => n.dataset.role === 'context-error')).toHaveLength(0);
    expect(secondBtn.disabled).toBe(true);

    // Thread B finishes cleanly -> controls re-enable
    resolveSecond();
    await vi.waitFor(() => {
      const btnAfter = slot.findAll((n) => n.dataset.role === 'context-compact')[0]!;
      expect(btnAfter.disabled).toBe(false);
    });
    expect(slot.findAll((n) => n.dataset.role === 'context-error')).toHaveLength(0);
  });
});
