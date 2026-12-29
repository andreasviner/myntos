/**
 * Regression tests for the public homepage, interactive showcase, shoebox,
 * hero mascot, and front-page KI controller audit fixes (Pass 1).
 */

import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Company, KiRouteDecision } from './api';
import { eyesIn } from './home_mynt_eyes';
import { withEyes } from './home_mynt_face';

const LIB_DIR = dirname(fileURLToPath(import.meta.url));
const SRC_DIR = join(LIB_DIR, '..');

type Listener = (event: Record<string, unknown>) => void;

class MockClassList {
  private readonly items = new Set<string>();
  constructor(initial = '') {
    for (const part of initial.split(/\s+/).filter(Boolean)) this.items.add(part);
  }
  add(...names: string[]): void {
    for (const n of names) this.items.add(n);
  }
  remove(...names: string[]): void {
    for (const n of names) this.items.delete(n);
  }
  toggle(name: string, force?: boolean): boolean {
    if (force === true) {
      this.items.add(name);
      return true;
    }
    if (force === false) {
      this.items.delete(name);
      return false;
    }
    if (this.items.has(name)) {
      this.items.delete(name);
      return false;
    }
    this.items.add(name);
    return true;
  }
  contains(name: string): boolean {
    return this.items.has(name);
  }
  toString(): string {
    return [...this.items].join(' ');
  }
}

class MockNode {
  tagName: string;
  id = '';
  classList: MockClassList;
  textContent = '';
  value = '';
  title = '';
  href = '';
  src = '';
  placeholder = '';
  loading = 'lazy';
  hidden = false;
  disabled = false;
  open = false;
  tabIndex = 0;
  offsetWidth = 80;
  offsetLeft = 0;
  clientWidth = 300;
  clientHeight = 200;
  scrollHeight = 200;
  scrollTop = 0;
  isConnected = true;
  dataset: Record<string, string> = {};
  attrs: Record<string, string> = {};
  style: Record<string, string> = {};
  children: MockNode[] = [];
  parentElement: MockNode | null = null;
  focused = false;
  scrolledIntoViewCalls: Array<Record<string, unknown>> = [];
  scrollToCalls: Array<Record<string, unknown>> = [];
  rect = { left: 0, top: 0, bottom: 200, width: 200, height: 200 };
  private readonly listeners = new Map<string, Listener[]>();

  constructor(tagName = 'div', className = '') {
    this.tagName = tagName.toUpperCase();
    this.classList = new MockClassList(className);
  }

  get className(): string {
    return this.classList.toString();
  }
  set className(val: string) {
    this.classList = new MockClassList(val);
  }
  get childNodes(): MockNode[] {
    return this.children;
  }

  append(...nodes: Array<MockNode | string>): void {
    for (const node of nodes) {
      if (typeof node === 'string') {
        this.textContent += node;
      } else {
        if (node.parentElement !== null) {
          node.parentElement.children = node.parentElement.children.filter((c) => c !== node);
        }
        node.parentElement = this;
        this.children.push(node);
      }
    }
  }

  replaceChildren(...nodes: Array<MockNode | string>): void {
    for (const c of this.children) c.parentElement = null;
    this.children = [];
    this.textContent = '';
    this.append(...nodes);
  }

  remove(): void {
    if (this.parentElement !== null) {
      this.parentElement.children = this.parentElement.children.filter((c) => c !== this);
      this.parentElement = null;
    }
  }

  setAttribute(name: string, value: string): void {
    this.attrs[name] = value;
  }
  getAttribute(name: string): string | null {
    return this.attrs[name] ?? null;
  }
  removeAttribute(name: string): void {
    delete this.attrs[name];
  }
  toggleAttribute(name: string, force?: boolean): boolean {
    if (force === true) {
      this.attrs[name] = '';
      return true;
    }
    if (force === false) {
      delete this.attrs[name];
      return false;
    }
    if (name in this.attrs) {
      delete this.attrs[name];
      return false;
    }
    this.attrs[name] = '';
    return true;
  }

  addEventListener(type: string, fn: Listener): void {
    const list = this.listeners.get(type) ?? [];
    list.push(fn);
    this.listeners.set(type, list);
  }

  dispatch(type: string, event: Record<string, unknown> = {}): void {
    const payload = { preventDefault: () => {}, ...event };
    for (const fn of this.listeners.get(type) ?? []) fn(payload);
  }

  focus(): void {
    this.focused = true;
  }

  scrollIntoView(opts?: Record<string, unknown>): void {
    this.scrolledIntoViewCalls.push(opts ?? {});
  }

  scrollTo(opts?: Record<string, unknown>): void {
    this.scrollToCalls.push(opts ?? {});
  }

  getBoundingClientRect(): { left: number; top: number; bottom: number; width: number; height: number } {
    return this.rect;
  }

  getAnimations(): Animation[] {
    return [];
  }

  contains(other: MockNode | null): boolean {
    let cur = other;
    while (cur !== null) {
      if (cur === this) return true;
      cur = cur.parentElement;
    }
    return false;
  }

  querySelector(selector: string): MockNode | null {
    return this.querySelectorAll(selector)[0] ?? null;
  }

  querySelectorAll(selector: string): MockNode[] {
    const out: MockNode[] = [];
    const match = (node: MockNode): boolean => {
      if (selector.startsWith('#')) return node.id === selector.slice(1);
      if (selector.startsWith('.')) return node.classList.contains(selector.slice(1));
      if (selector.startsWith('[') && selector.endsWith(']')) {
        const inner = selector.slice(1, -1);
        const [attr, val] = inner.split('=');
        if (!attr) return false;
        if (attr.startsWith('data-')) {
          const camel = attr.slice(5).replace(/-([a-z])/g, (_, ch: string) => ch.toUpperCase());
          const actual = node.dataset[camel];
          if (val === undefined) return actual !== undefined;
          return actual === val.replace(/^['"]|['"]$/g, '');
        }
        return val === undefined
          ? attr in node.attrs
          : node.attrs[attr] === val.replace(/^['"]|['"]$/g, '');
      }
      return node.tagName.toLowerCase() === selector.toLowerCase();
    };
    const walk = (node: MockNode): void => {
      for (const child of node.children) {
        if (match(child)) out.push(child);
        walk(child);
      }
    };
    walk(this);
    return out;
  }
}

function makeCompany(overrides: Partial<Company> = {}): Company {
  return {
    id: 10,
    name: 'Testbedrift AS',
    orgnr: '999888777',
    organization_id: 1,
    role: 'owner',
    permissions: ['ledger:read', 'ledger:write', 'organization:manage'],
    vat_registered: true,
    ki_enabled: true,
    ...overrides,
  } as Company;
}

function makeDecision(overrides: Partial<KiRouteDecision> = {}): KiRouteDecision {
  return {
    kind: 'inline_answer',
    href: '/analyse/',
    label: 'Analyse',
    summary: 'Svar klart.',
    ki_used: true,
    prompt: 'Spørsmål',
    answer: 'Svar',
    thinking: null,
    reads_books: true,
    links: [],
    ki_level: 'free',
    notices: [],
    tilbud: null,
    kontantstrom: null,
    manuelt_bilag: null,
    ...overrides,
  };
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('home_mynt_face and home_mynt_eyes guards', () => {
  it('throws cleanly if eyes slice is empty instead of corrupting the SVG root', () => {
    expect(() => withEyes('<svg></svg>', 'celebrate')).toThrow();
  });

  it('does not throw when eyes element has no Web Animations API .animate()', () => {
    const root = new MockNode('div');
    const eyes = new MockNode('g', 'mynt-eyes');
    root.append(eyes);
    const ctrl = eyesIn(root as unknown as ParentNode);
    expect(ctrl).not.toBeNull();
    ctrl!.look({ x: 1.25, y: -2.5 });
    expect(eyes.style.translate).toBe('1.3px -2.5px');
    expect(() => ctrl!.blink()).not.toThrow();
  });
});

describe('home_shoebox lifecycle and reduced-motion hygiene', () => {
  it('installs zero observers or scroll listeners under prefers-reduced-motion: reduce', async () => {
    const resizeCtor = vi.fn();
    const intersectionCtor = vi.fn();
    const addWinListener = vi.fn();
    const scene = new MockNode('svg');
    scene.dataset.shoebox = '';

    vi.stubGlobal('ResizeObserver', resizeCtor);
    vi.stubGlobal('IntersectionObserver', intersectionCtor);
    vi.stubGlobal('document', {
      hidden: false,
      body: new MockNode('body'),
      querySelector: () => scene,
      addEventListener: vi.fn(),
    });
    vi.stubGlobal('window', {
      matchMedia: () => ({ matches: true }),
      addEventListener: addWinListener,
      scrollY: 0,
      innerHeight: 800,
    });

    const { initHomeShoebox } = await import('./home_shoebox');
    initHomeShoebox();

    expect(resizeCtor).not.toHaveBeenCalled();
    expect(intersectionCtor).not.toHaveBeenCalled();
    expect(addWinListener).not.toHaveBeenCalled();
  });

  it('skips RAF scheduling when the shoebox is hidden (height === 0) on the signed-in dashboard', async () => {
    let resizeCb: (() => void) | null = null;
    const rafSpy = vi.fn(() => 1);
    const cancelSpy = vi.fn();
    const scene = new MockNode('svg');
    scene.dataset.shoebox = '';
    scene.rect = { left: 0, top: 0, bottom: 0, width: 0, height: 0 };

    class FakeResizeObserver {
      constructor(cb: () => void) {
        resizeCb = cb;
      }
      observe(): void {}
    }
    class FakeIntersectionObserver {
      observe(): void {}
    }

    vi.stubGlobal('ResizeObserver', FakeResizeObserver);
    vi.stubGlobal('IntersectionObserver', FakeIntersectionObserver);
    vi.stubGlobal('requestAnimationFrame', rafSpy);
    vi.stubGlobal('cancelAnimationFrame', cancelSpy);
    vi.stubGlobal('document', {
      hidden: false,
      body: new MockNode('body'),
      querySelector: () => scene,
      addEventListener: vi.fn(),
    });
    vi.stubGlobal('window', {
      matchMedia: () => ({ matches: false }),
      addEventListener: vi.fn(),
      scrollY: 0,
      innerHeight: 800,
    });

    const { initHomeShoebox } = await import('./home_shoebox');
    initHomeShoebox();
    resizeCb!();
    expect(rafSpy).not.toHaveBeenCalled();
  });
});

describe('home_hero inline bundling and background timer hygiene', () => {
  it('imports only mynt_* modules so astro assetsInlineLimit keeps the hero script inlined', () => {
    const source = readFileSync(join(LIB_DIR, 'home_hero.ts'), 'utf8');
    const imports = [...source.matchAll(/from\s+['"]([^'"]+)['"]/g)].map((m) => m[1]);
    expect(imports.length).toBeGreaterThan(0);
    for (const spec of imports) {
      expect(spec).toMatch(/^\.\/mynt_/);
    }
  });

  it('skips initial timers/animation when signed-in dashboard hides the public hero', async () => {
    vi.useFakeTimers();
    const stage = new MockNode('div');
    stage.dataset.heroStage = '';
    const svg = new MockNode('svg');
    svg.dataset.heroMynt = '';
    // Populate minimal data-mynt parts expected by mynt_stage painter
    for (const name of [
      'shadow',
      'body',
      'eyes',
      'closed',
      'joy',
      'mouth',
      'legLeft',
      'legRight',
      'armLeft',
      'armRight',
      'held',
      'check',
      'flying',
      'trail',
      'waves',
    ]) {
      const part = new MockNode('g');
      part.dataset.mynt = name;
      svg.append(part);
    }
    const ticks = new MockNode('circle');
    ticks.dataset.heroTicks = '120';
    stage.append(svg, ticks);

    const rafSpy = vi.fn(() => 1);
    class FakeIO {
      observe(): void {}
    }

    vi.stubGlobal('IntersectionObserver', FakeIO);
    vi.stubGlobal('requestAnimationFrame', rafSpy);
    const docEl = new MockNode('html');
    docEl.dataset.auth = 'inn';
    vi.stubGlobal('document', {
      hidden: false,
      documentElement: docEl,
      querySelector: (sel: string) => (sel === '[data-hero-stage]' ? stage : null),
      querySelectorAll: () => [],
      addEventListener: vi.fn(),
    });
    vi.stubGlobal('window', {
      matchMedia: () => ({ matches: false }),
      setTimeout: globalThis.setTimeout.bind(globalThis),
      clearTimeout: globalThis.clearTimeout.bind(globalThis),
    });

    const { initHomeHero } = await import('./home_hero');
    initHomeHero();

    expect(rafSpy).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });

  it('stops AFK and idle timers completely when tab is hidden instead of looping every 60s', async () => {
    vi.useFakeTimers();
    const stage = new MockNode('div');
    stage.dataset.heroStage = '';
    const svg = new MockNode('svg');
    svg.dataset.heroMynt = '';
    for (const name of [
      'shadow',
      'body',
      'eyes',
      'closed',
      'joy',
      'mouth',
      'legLeft',
      'legRight',
      'armLeft',
      'armRight',
      'held',
      'check',
      'flying',
      'trail',
      'waves',
    ]) {
      const part = new MockNode('g');
      part.dataset.mynt = name;
      svg.append(part);
    }
    const ticks = new MockNode('circle');
    ticks.dataset.heroTicks = '120';
    stage.append(svg, ticks);

    const docListeners = new Map<string, Listener[]>();
    const doc = {
      hidden: false,
      documentElement: new MockNode('html'),
      querySelector: (sel: string) => (sel === '[data-hero-stage]' ? stage : null),
      querySelectorAll: () => [],
      addEventListener: (type: string, fn: Listener) => {
        const list = docListeners.get(type) ?? [];
        list.push(fn);
        docListeners.set(type, list);
      },
    };
    doc.documentElement.dataset.auth = 'ut';

    class FakeIO {
      observe(): void {}
    }

    vi.stubGlobal('IntersectionObserver', FakeIO);
    vi.stubGlobal('requestAnimationFrame', () => 1);
    vi.stubGlobal('cancelAnimationFrame', vi.fn());
    vi.stubGlobal('document', doc);
    vi.stubGlobal('window', {
      matchMedia: () => ({ matches: false }),
      setTimeout: globalThis.setTimeout.bind(globalThis),
      clearTimeout: globalThis.clearTimeout.bind(globalThis),
    });

    const { initHomeHero } = await import('./home_hero');
    initHomeHero();
    // Intro finished synchronously (no running animations), so timers are armed.
    expect(vi.getTimerCount()).toBeGreaterThan(0);

    // Hide tab -> all timers cleared and stay at 0 even after advancing 5 minutes.
    doc.hidden = true;
    for (const fn of docListeners.get('visibilitychange') ?? []) fn({});
    expect(vi.getTimerCount()).toBe(0);
    vi.advanceTimersByTime(300_000);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('home_public LANG_EVENT, focus preservation, and WAI-ARIA tablist', () => {
  function setupPublicDom(reducedMotion = false) {
    const byIdMap = new Map<string, MockNode>();
    const register = (id: string, tag = 'div', cls = ''): MockNode => {
      const node = new MockNode(tag, cls);
      node.id = id;
      byIdMap.set(id, node);
      return node;
    };

    const invSendBtn = register('inv-send-btn', 'button');
    const invSentPill = register('inv-sent-pill', 'button');
    invSentPill.hidden = true;
    const invStatusSub = register('inv-status-sub', 'small');
    invStatusSub.textContent = 'Klar til utsending';
    const invCheckText = register('inv-check-text', 'span');
    invCheckText.textContent = 'Kontrollert etter norske fakturaregler';

    const kiConfirmBtn = register('ki-confirm-btn', 'button');
    const kiConfirmedPill = register('ki-confirmed-pill', 'button');
    kiConfirmedPill.hidden = true;

    const surface = new MockNode('div');
    surface.id = 'ai-chat-surface';
    surface.dataset.aiPreview = '';
    surface.dataset.host = 'chatgpt';
    const simTitle = new MockNode('span');
    simTitle.dataset.simTitle = '';
    const simTool = new MockNode('span');
    simTool.dataset.simTool = '';
    const simReply = new MockNode('p');
    simReply.dataset.aiReply = '';
    surface.append(simTitle, simTool, simReply);

    const tabs = (['chatgpt', 'claude', 'gemini'] as const).map((host, idx) => {
      const btn = register(`ai-host-tab-${host}`, 'button');
      btn.dataset.aiHost = host;
      btn.tabIndex = idx === 0 ? 0 : -1;
      return btn;
    });

    const faqMore = register('faq-more-group', 'details');
    faqMore.open = false;
    const faqCost = register('faq-hva-koster', 'details');
    faqCost.open = false;
    const faqSummary = new MockNode('summary');
    faqCost.append(faqSummary);
    faqMore.append(faqCost);

    const docEl = new MockNode('html');
    docEl.dataset.lang = 'nb';
    const docListeners = new Map<string, Listener[]>();

    // Use real HTMLDetailsElement prototype check via custom class stub
    vi.stubGlobal('HTMLDetailsElement', MockNode);
    vi.stubGlobal('document', {
      hidden: false,
      documentElement: docEl,
      getElementById: (id: string) => byIdMap.get(id) ?? null,
      querySelector: (sel: string) => {
        if (sel === '[data-ai-preview]') return surface;
        return null;
      },
      querySelectorAll: (sel: string) => {
        if (sel === '[data-ai-host]') return tabs;
        return [];
      },
      addEventListener: (type: string, fn: Listener) => {
        const list = docListeners.get(type) ?? [];
        list.push(fn);
        docListeners.set(type, list);
      },
    });
    vi.stubGlobal('window', {
      location: { search: '', hash: '#faq-hva-koster' },
      scrollY: 0,
      matchMedia: () => ({ matches: reducedMotion }),
      addEventListener: vi.fn(),
    });

    return {
      docEl,
      docListeners,
      invSendBtn,
      invSentPill,
      invStatusSub,
      invCheckText,
      kiConfirmBtn,
      kiConfirmedPill,
      surface,
      tabs,
      faqMore,
      faqCost,
    };
  }

  it('restores Norwegian invoice preview labels on EN->NO toggle after send+reset and preserves focus', async () => {
    const dom = setupPublicDom(true);
    vi.resetModules();
    const { initHomePublic } = await import('./home_public');
    initHomePublic();

    // Direct hash #faq-hva-koster opened collapsed #faq-more-group and scrolled with auto under reduced motion
    expect(dom.faqMore.open).toBe(true);
    expect(dom.faqCost.open).toBe(true);
    expect(dom.faqCost.scrolledIntoViewCalls).toEqual([{ behavior: 'auto', block: 'center' }]);

    // Switch to English, click Send then click Sent pill to reset
    dom.docEl.dataset.lang = 'en';
    dom.invSendBtn.dispatch('click');
    expect(dom.invSentPill.focused).toBe(true);
    expect(dom.invStatusSub.textContent).toBe('Sent via Peppol EHF');

    dom.invSentPill.dispatch('click');
    expect(dom.invSendBtn.focused).toBe(true);
    expect(dom.invStatusSub.textContent).toBe('Ready to send');

    // Switch back to Norwegian -> LANG_EVENT must restore Norwegian even though invoiceSent === false
    dom.docEl.dataset.lang = 'nb';
    for (const fn of dom.docListeners.get('myntos:language') ?? []) fn({});
    expect(dom.invStatusSub.textContent).toBe('Klar til utsending');
    expect(dom.invCheckText.textContent).toBe('Kontrollert etter norske fakturaregler');

    // Local KI toggle preserves focus
    dom.kiConfirmBtn.dispatch('click');
    expect(dom.kiConfirmedPill.focused).toBe(true);
    dom.kiConfirmedPill.dispatch('click');
    expect(dom.kiConfirmBtn.focused).toBe(true);

    // WAI-ARIA tablist supports End/Home, roving tabIndex, and updates aria-labelledby
    dom.tabs[0]!.dispatch('keydown', { key: 'End' });
    expect(dom.tabs[2]!.focused).toBe(true);
    expect(dom.tabs[2]!.tabIndex).toBe(0);
    expect(dom.tabs[0]!.tabIndex).toBe(-1);
    expect(dom.surface.getAttribute('aria-labelledby')).toBe('ai-host-tab-gemini');

    dom.tabs[2]!.dispatch('keydown', { key: 'Home' });
    expect(dom.tabs[0]!.focused).toBe(true);
    expect(dom.tabs[0]!.tabIndex).toBe(0);
    expect(dom.surface.getAttribute('aria-labelledby')).toBe('ai-host-tab-chatgpt');
  });
});

describe('home_interactive_showcase reduced-motion, ARIA live region, and font-ready sync', () => {
  it('hides autoplay/replay under reduced motion, sets aria-live=polite, and honors Home/End + fonts.ready', async () => {
    const byIdMap = new Map<string, MockNode>();
    const reg = (id: string, tag = 'div'): MockNode => {
      const n = new MockNode(tag);
      n.id = id;
      byIdMap.set(id, n);
      return n;
    };

    const section = reg('se-i-bruk', 'section');
    reg('his-stage');
    reg('his-canvas');
    const indicator = reg('his-tab-indicator', 'span');
    const caption = reg('his-scene-caption', 'p');
    reg('his-browser-url-text', 'span');
    reg('his-cursor');
    reg('his-progress-fill');
    const autoplayBtn = reg('his-toggle-autoplay', 'button');
    reg('his-autoplay-dot', 'span');
    reg('his-autoplay-label', 'span');
    const replayBtn = reg('his-replay-btn', 'button');
    const tablist = reg('his-tablist');

    const sceneIds = ['ki', 'kvitteringer', 'mva', 'faktura', 'skattemelding', 'lonn', 'app'];
    const tabs = sceneIds.map((id, i) => {
      const btn = reg(`his-tab-${id}`, 'button');
      btn.dataset.hisScene = id;
      btn.offsetLeft = i * 90;
      btn.offsetWidth = 80;
      tablist.append(btn);
      reg(`his-panel-${id}`);
      return btn;
    });

    let resolveFonts!: () => void;
    const fontsReady = new Promise<void>((r) => {
      resolveFonts = r;
    });

    vi.stubGlobal('IntersectionObserver', undefined);
    vi.stubGlobal('ResizeObserver', undefined);
    vi.stubGlobal('document', {
      hidden: false,
      documentElement: new MockNode('html'),
      fonts: { ready: fontsReady },
      getElementById: (id: string) => byIdMap.get(id) ?? null,
      querySelectorAll: (sel: string) => (sel === '.his-tab' ? tabs : []),
      addEventListener: vi.fn(),
    });
    vi.stubGlobal('window', {
      location: { search: '' },
      matchMedia: () => ({ matches: true }),
      addEventListener: vi.fn(),
      cancelAnimationFrame: vi.fn(),
      requestAnimationFrame: vi.fn(() => 1),
    });

    vi.resetModules();
    const { initHomeInteractiveShowcase } = await import('./home_interactive_showcase');
    initHomeInteractiveShowcase();

    expect(section).toBeDefined();
    expect(replayBtn.hidden).toBe(true);
    expect(autoplayBtn.hidden).toBe(true);
    expect(caption.getAttribute('aria-live')).toBe('polite');

    // Clicking hidden autoplay button under reduced motion does not flip aria-pressed to true
    autoplayBtn.dispatch('click');
    expect(autoplayBtn.getAttribute('aria-pressed')).toBe('false');

    // Keyboard End jumps to last tab ('app') and scrolls strip with auto behavior
    tabs[0]!.dispatch('keydown', { key: 'End' });
    expect(tabs[6]!.focused).toBe(true);
    expect(tabs[6]!.tabIndex).toBe(0);
    expect(tablist.scrollToCalls.at(-1)).toMatchObject({ behavior: 'auto' });

    // Resolving document.fonts.ready AFTER switching tabs keeps indicator on 'app' (offsetLeft = 540), not 'ki' (0)
    resolveFonts();
    await fontsReady;
    expect(indicator.style.transform).toBe('translate3d(540px, 0, 0)');
  });
});

describe('home_ki_route URL defense-in-depth and home_ki_controller concurrency guards', () => {
  it('sanitizes javascript: and protocol-relative hrefs in renderHomeRouteSuggestion', async () => {
    const docEl = new MockNode('html');
    docEl.dataset.lang = 'nb';
    vi.stubGlobal('document', {
      documentElement: docEl,
      createElement: (tag: string) => new MockNode(tag),
    });

    const { renderHomeRouteSuggestion } = await import('./home_ki_route');
    const answerCard = new MockNode('div');
    const titleEl = new MockNode('span');
    const levelEl = new MockNode('span');
    const thinkingEl = new MockNode('div');
    const bodyEl = new MockNode('div');
    const noticesEl = new MockNode('ul');
    const actionsEl = new MockNode('div');
    const statusEl = new MockNode('p');

    renderHomeRouteSuggestion(
      {
        answerCard: answerCard as unknown as HTMLElement,
        titleEl: titleEl as unknown as HTMLElement,
        levelEl: levelEl as unknown as HTMLElement,
        thinkingEl: thinkingEl as unknown as HTMLElement,
        bodyEl: bodyEl as unknown as HTMLElement,
        noticesEl: noticesEl as unknown as HTMLUListElement,
        actionsEl: actionsEl as unknown as HTMLElement,
        statusEl: statusEl as unknown as HTMLElement,
      },
      () => makeCompany(),
      makeDecision({ kind: 'navigate', href: 'javascript:alert(1)', label: 'Skadelig' }),
      'Hei',
      'free',
    );

    const anchor = actionsEl.children[0]!;
    expect(anchor.tagName).toBe('A');
    expect(anchor.href).toBe('/ki/');
  });

  it('unlocks composer immediately on Lukk even if an in-flight stream resolves right after abort', async () => {
    const byIdMap = new Map<string, MockNode>();
    const reg = (id: string, tag = 'div'): MockNode => {
      const n = new MockNode(tag);
      n.id = id;
      byIdMap.set(id, n);
      return n;
    };

    const kiWelcome = reg('ki-welcome', 'section');
    const attachEl = new MockNode('label');
    attachEl.dataset.kiAttach = '';
    kiWelcome.append(attachEl);

    const kiHomeForm = reg('ki-home-form', 'form');
    const kiHomeInput = reg('ki-home-input', 'textarea');
    const kiHomeSend = reg('ki-home-send', 'button');
    reg('ki-home-status', 'p');
    reg('ki-home-thread');
    reg('ki-home-history');
    reg('ki-home-prompt');
    reg('ki-home-answer');
    reg('ki-home-answer-title', 'span');
    reg('ki-home-answer-level', 'span');
    const kiHomeAnswerClose = reg('ki-home-answer-close', 'button');
    reg('ki-home-answer-thinking');
    reg('ki-home-answer-body');
    reg('ki-home-answer-proposals');
    reg('ki-home-answer-notices', 'ul');
    reg('ki-home-answer-actions');

    const docEl = new MockNode('html');
    docEl.dataset.lang = 'nb';
    vi.stubGlobal('document', {
      documentElement: docEl,
      querySelector: (sel: string) => (sel.startsWith('#') ? byIdMap.get(sel.slice(1)) ?? null : null),
      createElement: (tag: string) => new MockNode(tag),
      createDocumentFragment: () => new MockNode('#fragment'),
      createTextNode: (text: string) => {
        const n = new MockNode('#text');
        n.textContent = text;
        return n;
      },
    });
    vi.stubGlobal('window', {
      addEventListener: vi.fn(),
      location: { href: '/' },
    });

    const resolvers: Array<{
      resolve: (d: KiRouteDecision) => void;
      reject: (err: unknown) => void;
      signal?: AbortSignal;
    }> = [];
    const streamMock = vi.fn(
      (_companyId: number, _text: string, _level: string, _cbs: unknown, signal?: AbortSignal) =>
        new Promise<KiRouteDecision>((resolve, reject) => {
          resolvers.push({ resolve, reject, signal });
        }),
    );

    let resolveReadOnlyRefresh!: () => void;
    const refreshMock = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveReadOnlyRefresh = resolve;
        }),
    );

    vi.resetModules();
    vi.doMock('./api', () => ({
      ApiError: class extends Error {},
      createKiChatThread: vi.fn(),
      streamRouteKiIntent: streamMock,
    }));
    vi.doMock('./kiinput', () => ({
      KI_LEVEL_NAMES: { free: 'Lite', medium: 'Medium', thinking: 'Smart', ultra: 'Ultra' },
      mountKiInputs: () => ({
        refresh: refreshMock,
        level: () => 'free',
        answered: vi.fn(),
        status: () => null,
        attachments: () => [],
        attachmentSummaries: () => [],
        attachmentFiles: () => [],
        isReadingFiles: () => false,
        waitForPendingReads: async () => {},
        clearAttachments: vi.fn(),
        setAttachmentsDisabled: vi.fn(),
      }),
    }));
    vi.doMock('./kithinking', () => ({
      createLiveThinkingBlock: () => ({
        element: new MockNode('div'),
        setPhase: vi.fn(),
        appendThinking: vi.fn(),
        finish: () => ({ wasOpen: false, label: '', thinking: '' }),
        resume: vi.fn(),
        stop: vi.fn(),
      }),
      createSavedThinkingBlock: () => null,
    }));

    const { mountHomeKiController } = await import('./home_ki_controller');
    let activeCompany: Company = makeCompany({ id: 1, permissions: ['ledger:read'] });
    const controller = mountHomeKiController(() => activeCompany);

    // 1. Permission race on setCompany: read-only company 1 refresh resolves AFTER switching to writable company 2
    controller.setCompany(activeCompany, true);
    const firstRefreshResolve = resolveReadOnlyRefresh;
    activeCompany = makeCompany({ id: 2, permissions: ['ledger:read', 'ledger:write'] });
    controller.setCompany(activeCompany, true);
    firstRefreshResolve();
    await Promise.resolve();
    expect(attachEl.hidden).toBe(false);

    // 2. Submit turn 1, click Lukk while in flight -> composer unlocks IMMEDIATELY
    kiHomeInput.value = 'Hva skylder vi i mva?';
    kiHomeForm.dispatch('submit');
    expect(kiHomeInput.disabled).toBe(true);
    expect(kiHomeSend.disabled).toBe(true);

    kiHomeAnswerClose.dispatch('click');
    expect(kiHomeInput.disabled).toBe(false);
    expect(kiHomeSend.disabled).toBe(false);
    expect(kiHomeInput.focused).toBe(true);

    // Start turn 2 immediately, then reject stale turn 1 -> must NOT unlock turn 2!
    kiHomeInput.value = 'Ny forespørsel';
    kiHomeForm.dispatch('submit');
    expect(kiHomeInput.disabled).toBe(true);
    resolvers[0]!.reject(new DOMException('Aborted', 'AbortError'));
    await Promise.resolve();
    await Promise.resolve();
    expect(kiHomeInput.disabled).toBe(true);
    expect(kiHomeSend.disabled).toBe(true);

    // Resolve turn 2 cleanly -> unlocks composer
    resolvers[1]!.resolve(makeDecision({ answer: 'Alt i orden.' }));
    await Promise.resolve();
    await Promise.resolve();
    expect(kiHomeInput.disabled).toBe(false);
    expect(kiHomeSend.disabled).toBe(false);

    // 3. Submit turn 3 (follow-up), click Lukk while in flight, then RESOLVE (not reject)
    //    turn 3 after abort -> composer must stay unlocked!
    kiHomeInput.value = 'Oppfølging';
    kiHomeForm.dispatch('submit');
    expect(kiHomeInput.disabled).toBe(true);
    kiHomeAnswerClose.dispatch('click');
    expect(kiHomeInput.disabled).toBe(false);
    resolvers[2]!.resolve(makeDecision({ answer: 'Sent svar' }));
    await Promise.resolve();
    await Promise.resolve();
    expect(kiHomeInput.disabled).toBe(false);
    expect(kiHomeSend.disabled).toBe(false);
  });
});

describe('owned homepage static copy, security, and accessibility guardrails', () => {
  const astroFiles = [
    'components/HomeAiAgentsSection.astro',
    'components/HomeSiblingSection.astro',
    'components/home/HomeFaqSection.astro',
    'components/home/HomeInteractiveShowcase.astro',
    'components/home/HomeOverviewCards.astro',
    'components/home/HomePublicHero.astro',
    'components/home/HomeShoebox.astro',
    'components/home/HomeShowcaseApp.astro',
    'components/home/HomeShowcaseFilings.astro',
    'components/home/HomeShowcaseKiFaktura.astro',
    'components/home/HomeShowcaseSections.astro',
  ];

  it('enforces public-repo copy invariants and rel=noopener noreferrer on external tabs', () => {
    for (const rel of astroFiles) {
      const content = readFileSync(join(SRC_DIR, rel), 'utf8');
      expect(content, `${rel} em dash`).not.toContain('\u2014');
      expect(content, `${rel} stress accent`).not.toMatch(/\b[éÉ]n\b|\b[éÉ]tt\b/);
      expect(content, `${rel} open source wording`).not.toMatch(/åpen kildekode|open[\s-]source/i);

      for (const m of content.matchAll(/target="_blank"[^>]{0,120}>/g)) {
        expect(m[0], `${rel} target=_blank missing rel`).toContain('rel="noopener noreferrer"');
      }
    }
  });

  it('keeps mobile replay button accessible label instead of hiding it with display: none', () => {
    const css = readFileSync(join(SRC_DIR, 'styles/home-interactive-showcase.css'), 'utf8');
    expect(css).not.toMatch(/\.his-chrome-replay-btn\s+span\s*\{\s*display:\s*none;/);
    const astro = readFileSync(join(SRC_DIR, 'components/home/HomeInteractiveShowcase.astro'), 'utf8');
    expect(astro).toContain('aria-label="Spill av denne visningen på nytt"');
  });
});

describe('Pass 2 audit regressions: hero offscreen timers, showcase RAF, and KI controller isolation', () => {
  it('clears hero idle/AFK timers immediately when scrolled offscreen and stays silent while signed-in dashboard hides public view', async () => {
    vi.useFakeTimers();
    const makeHeroDom = (auth: 'inn' | 'ut') => {
      const stage = new MockNode('div');
      stage.dataset.heroStage = '';
      const svg = new MockNode('svg');
      svg.dataset.heroMynt = '';
      for (const name of [
        'shadow', 'body', 'eyes', 'closed', 'joy', 'mouth',
        'legLeft', 'legRight', 'armLeft', 'armRight',
        'held', 'check', 'flying', 'trail', 'waves',
      ]) {
        const part = new MockNode('g');
        part.dataset.mynt = name;
        svg.append(part);
      }
      const ticks = new MockNode('circle');
      ticks.dataset.heroTicks = '120';
      stage.append(svg, ticks);
      const docEl = new MockNode('html');
      docEl.dataset.auth = auth;
      const listeners = new Map<string, Listener[]>();
      const doc = {
        hidden: false,
        documentElement: docEl,
        querySelector: (sel: string) => (sel === '[data-hero-stage]' ? stage : null),
        querySelectorAll: () => [],
        addEventListener: (type: string, fn: Listener) => {
          const list = listeners.get(type) ?? [];
          list.push(fn);
          listeners.set(type, list);
        },
        removeEventListener: vi.fn(),
      };
      return { stage, doc, listeners };
    };

    let ioCb: ((entries: Array<{ isIntersecting: boolean }>) => void) | null = null;
    class ControllableIO {
      constructor(cb: (entries: Array<{ isIntersecting: boolean }>) => void) {
        ioCb = cb;
      }
      observe(): void {}
      disconnect(): void {}
    }

    // 1. Signed-in dashboard: user events BEFORE IO fires must never arm hero timers
    const signedIn = makeHeroDom('inn');
    vi.stubGlobal('IntersectionObserver', ControllableIO);
    vi.stubGlobal('requestAnimationFrame', () => 1);
    vi.stubGlobal('cancelAnimationFrame', vi.fn());
    vi.stubGlobal('document', signedIn.doc);
    vi.stubGlobal('window', {
      matchMedia: () => ({ matches: false }),
      setTimeout: globalThis.setTimeout.bind(globalThis),
      clearTimeout: globalThis.clearTimeout.bind(globalThis),
    });

    vi.resetModules();
    const { initHomeHero } = await import('./home_hero');
    initHomeHero();
    for (const fn of signedIn.listeners.get('scroll') ?? []) fn({});
    for (const fn of signedIn.listeners.get('keydown') ?? []) fn({});
    for (const fn of signedIn.listeners.get('visibilitychange') ?? []) fn({});
    expect(vi.getTimerCount()).toBe(0);

    // 2. Public view: scrolling past hero cancels idle and AFK timers immediately
    const pub = makeHeroDom('ut');
    vi.stubGlobal('document', pub.doc);
    initHomeHero();
    expect(vi.getTimerCount()).toBeGreaterThan(0);
    ioCb!([{ isIntersecting: false }]);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('aborts animateScrollTop cleanly without mutating scrollTop or scheduling extra RAF frames', async () => {
    let scheduledTick: ((now: number) => void) | null = null;
    const rafSpy = vi.fn((cb: (now: number) => void) => {
      scheduledTick = cb;
      return 7;
    });
    const cancelSpy = vi.fn();
    vi.stubGlobal('window', {
      requestAnimationFrame: rafSpy,
      cancelAnimationFrame: cancelSpy,
    });
    vi.stubGlobal('performance', { now: () => 100 });

    const { animateScrollTop } = await import('./home_interactive_showcase_helpers');
    const el = new MockNode('div');
    el.scrollTop = 10;
    const ac = new AbortController();
    const promise = animateScrollTop(el as unknown as HTMLElement, 200, 300, ac.signal, false);

    // Negative delta (RAF timestamp slightly earlier than performance.now) stays clamped to startTop
    scheduledTick!(95);
    expect(el.scrollTop).toBe(10);
    const rafCountBeforeAbort = rafSpy.mock.calls.length;

    ac.abort();
    await expect(promise).rejects.toThrow('Aborted');
    // Even if a queued frame fires after abort, it must not write scrollTop or schedule more frames
    scheduledTick!(250);
    expect(el.scrollTop).toBe(10);
    expect(rafSpy.mock.calls.length).toBe(rafCountBeforeAbort);
  });

  it('isolates attachments/drafts across company switches, ignores non-persisted pageshow, and guards late invoice callbacks', async () => {
    const byIdMap = new Map<string, MockNode>();
    const reg = (id: string, tag = 'div'): MockNode => {
      const n = new MockNode(tag);
      n.id = id;
      byIdMap.set(id, n);
      return n;
    };

    const kiWelcome = reg('ki-welcome', 'section');
    const attachEl = new MockNode('label');
    attachEl.dataset.kiAttach = '';
    kiWelcome.append(attachEl);

    const kiHomeForm = reg('ki-home-form', 'form');
    const kiHomeInput = reg('ki-home-input', 'textarea');
    const kiHomeSend = reg('ki-home-send', 'button');
    const kiHomeStatus = reg('ki-home-status', 'p');
    reg('ki-home-thread');
    reg('ki-home-history');
    reg('ki-home-prompt');
    reg('ki-home-answer');
    reg('ki-home-answer-title', 'span');
    reg('ki-home-answer-level', 'span');
    const kiHomeAnswerClose = reg('ki-home-answer-close', 'button');
    reg('ki-home-answer-thinking');
    reg('ki-home-answer-body');
    reg('ki-home-answer-proposals');
    reg('ki-home-answer-notices', 'ul');
    reg('ki-home-answer-actions');

    const docEl = new MockNode('html');
    docEl.dataset.lang = 'nb';
    const winListeners = new Map<string, Listener[]>();
    vi.stubGlobal('document', {
      documentElement: docEl,
      querySelector: (sel: string) => (sel.startsWith('#') ? byIdMap.get(sel.slice(1)) ?? null : null),
      createElement: (tag: string) => new MockNode(tag),
      createDocumentFragment: () => new MockNode('#fragment'),
      createTextNode: (text: string) => {
        const n = new MockNode('#text');
        n.textContent = text;
        return n;
      },
    });
    vi.stubGlobal('window', {
      addEventListener: (type: string, fn: Listener) => {
        const list = winListeners.get(type) ?? [];
        list.push(fn);
        winListeners.set(type, list);
      },
      location: { href: '/' },
    });

    const resolvers: Array<{
      resolve: (d: KiRouteDecision) => void;
      signal?: AbortSignal;
      priorDraftId?: number | null;
    }> = [];
    const streamMock = vi.fn(
      (
        _companyId: number,
        _text: string,
        _level: string,
        _cbs: unknown,
        signal?: AbortSignal,
        _followup?: unknown,
        _attachments?: unknown,
        priorDraftId?: number | null,
      ) =>
        new Promise<KiRouteDecision>((resolve) => {
          resolvers.push({ resolve, signal, priorDraftId });
        }),
    );

    const clearAttachmentsMock = vi.fn();
    const answeredMock = vi.fn();
    const refreshMock = vi.fn(async () => {
      // Simulate async GET /ki followed by kiinput.draw() unhiding [data-ki-attach].
      await Promise.resolve();
      attachEl.hidden = false;
    });
    let capturedInvoiceHost: {
      onDraftReady?: (saved: { id: number }) => void;
      onDraftIssued?: () => void;
      onDraftDiscarded?: () => void;
    } | null = null;

    vi.resetModules();
    vi.doMock('./api', () => ({
      ApiError: class extends Error {},
      createKiChatThread: vi.fn(),
      streamRouteKiIntent: streamMock,
    }));
    vi.doMock('./faktura/inline_invoice_card', () => ({
      mountInlineInvoiceFromDraft: (_draft: unknown, host: typeof capturedInvoiceHost) => {
        capturedInvoiceHost = host;
        return new MockNode('div', 'inline-invoice-host');
      },
    }));
    vi.doMock('./kiinput', () => ({
      KI_LEVEL_NAMES: { free: 'Lite', medium: 'Medium', thinking: 'Smart', ultra: 'Ultra' },
      isAvailable: () => true,
      mountKiInputs: () => ({
        refresh: refreshMock,
        level: () => 'thinking',
        answered: answeredMock,
        status: () => null,
        attachments: () => [],
        attachmentSummaries: () => [],
        attachmentFiles: () => [],
        isReadingFiles: () => false,
        waitForPendingReads: async () => {},
        clearAttachments: clearAttachmentsMock,
        setAttachmentsDisabled: vi.fn(),
      }),
    }));
    vi.doMock('./kithinking', () => ({
      createLiveThinkingBlock: () => ({
        element: new MockNode('div'),
        setPhase: vi.fn(),
        appendThinking: vi.fn(),
        finish: () => ({ wasOpen: false, label: '', thinking: '' }),
        resume: vi.fn(),
        stop: vi.fn(),
      }),
      createSavedThinkingBlock: () => null,
    }));

    const { mountHomeKiController } = await import('./home_ki_controller');
    let activeCompany: Company = makeCompany({ id: 1, permissions: ['ledger:read', 'ledger:write'] });
    const controller = mountHomeKiController(() => activeCompany);

    // 1. Company switch clears pending attachments, unsent draft text, and stale status;
    //    read-only company hides [data-ki-attach] immediately AND keeps it hidden after paid answer.
    controller.setCompany(activeCompany, true);
    await Promise.resolve();
    await Promise.resolve();
    kiHomeInput.value = 'Hemmelig utkast for Selskap 1';
    kiHomeStatus.textContent = 'Gammel feil';
    activeCompany = makeCompany({ id: 2, permissions: ['ledger:read'] });
    controller.setCompany(activeCompany, true);
    expect(clearAttachmentsMock).toHaveBeenCalledWith('forside-ki');
    expect(kiHomeInput.value).toBe('');
    expect(kiHomeStatus.textContent).toBe('');
    expect(attachEl.hidden).toBe(true);
    await Promise.resolve();
    await Promise.resolve();
    expect(attachEl.hidden).toBe(true);

    // Read-only user submits paid-level query -> pageshow(persisted=false) must NOT abort it!
    kiHomeInput.value = 'Hva er omsetningen?';
    kiHomeForm.dispatch('submit');
    for (const fn of winListeners.get('pageshow') ?? []) fn({ persisted: false });
    expect(resolvers[0]!.signal?.aborted).toBe(false);
    expect(kiHomeSend.disabled).toBe(true);

    resolvers[0]!.resolve(makeDecision({ answer: '100 000 kr', ki_level: 'thinking' }));
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    expect(attachEl.hidden).toBe(true);

    // 2. Switch back to writable company -> attach button restored; BFCache pageshow(persisted=true) DOES abort
    activeCompany = makeCompany({ id: 1, permissions: ['ledger:read', 'ledger:write'] });
    controller.setCompany(activeCompany, true);
    expect(attachEl.hidden).toBe(false);

    kiHomeInput.value = 'Pågående forespørsel';
    kiHomeForm.dispatch('submit');
    for (const fn of winListeners.get('pageshow') ?? []) fn({ persisted: true });
    expect(resolvers[1]!.signal?.aborted).toBe(true);
    expect(kiHomeSend.disabled).toBe(false);

    // 3. Inline invoice draft: clicking Lukk before async onDraftReady must prevent poisoning next turn
    kiHomeInput.value = 'Send faktura til Acme AS';
    kiHomeForm.dispatch('submit');
    resolvers[2]!.resolve(
      makeDecision({
        kind: 'faktura_fyll',
        faktura: { buyer_name: 'Acme AS', lines: [], ki_level: 'free' } as unknown as KiRouteDecision['faktura'],
      }),
    );
    await Promise.resolve();
    await Promise.resolve();
    expect(capturedInvoiceHost).not.toBeNull();

    kiHomeAnswerClose.dispatch('click');
    const placeholderAfterClose = kiHomeInput.placeholder;
    capturedInvoiceHost!.onDraftReady?.({ id: 999 });
    expect(kiHomeInput.placeholder).toBe(placeholderAfterClose);

    // Next unrelated query must pass priorInvoiceDraftId = null (not stale 999)
    kiHomeInput.value = 'Hva er mva-fristen?';
    kiHomeForm.dispatch('submit');
    expect(resolvers[3]!.priorDraftId).toBeNull();
  });
});
