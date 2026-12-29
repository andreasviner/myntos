import { afterEach, describe, expect, it, vi } from 'vitest';
import { isQuickNavAllowed } from './chrome';
import {
  createButton,
  createLink,
  createNode,
  createStyledNode,
  openHashedDetails,
  renderMessageList,
  tableCell,
  triggerBlobDownload,
} from './dom';
import { safeLocalStorage, safeSessionStorage } from './storage';

interface StubEl {
  tagName: string;
  textContent: string;
  className: string;
  type: string;
  hidden: boolean;
  children: StubEl[];
  listeners: Record<string, Array<() => void>>;
  replaceChildren: (...nodes: StubEl[]) => void;
  addEventListener: (event: string, fn: () => void) => void;
}

function makeStubEl(tag: string): StubEl {
  const el: StubEl = {
    tagName: tag.toUpperCase(),
    textContent: '',
    className: '',
    type: '',
    hidden: false,
    children: [],
    listeners: {},
    replaceChildren(...nodes: StubEl[]) {
      el.children = nodes;
    },
    addEventListener(event: string, fn: () => void) {
      (el.listeners[event] ??= []).push(fn);
    },
  };
  return el;
}

describe('dom helpers', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('createNode sets text first and className second while ignoring empty className', () => {
    vi.stubGlobal('document', { createElement: (tag: string) => makeStubEl(tag) });
    const a = createNode('span', 'Hei', 'badge') as unknown as StubEl;
    expect(a.tagName).toBe('SPAN');
    expect(a.textContent).toBe('Hei');
    expect(a.className).toBe('badge');

    const b = createNode('div', undefined, '') as unknown as StubEl;
    expect(b.textContent).toBe('');
    expect(b.className).toBe('');
  });

  it('createStyledNode sets className first and textContent second', () => {
    vi.stubGlobal('document', { createElement: (tag: string) => makeStubEl(tag) });
    const el = createStyledNode('p', 'muted', 'Tekst') as unknown as StubEl;
    expect(el.tagName).toBe('P');
    expect(el.className).toBe('muted');
    expect(el.textContent).toBe('Tekst');
  });

  it('createButton always produces type="button" and wires click handler', () => {
    vi.stubGlobal('document', { createElement: (tag: string) => makeStubEl(tag) });
    const onClick = vi.fn();
    const btn = createButton('Lagre', 'btn btn-primary', onClick) as unknown as StubEl;
    expect(btn.tagName).toBe('BUTTON');
    expect(btn.type).toBe('button');
    expect(btn.textContent).toBe('Lagre');
    expect(btn.className).toBe('btn btn-primary');
    btn.listeners.click?.[0]?.();
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('renderMessageList populates plain-text <li> items and toggles hidden', () => {
    vi.stubGlobal('document', { createElement: (tag: string) => makeStubEl(tag) });
    const ul = makeStubEl('ul');
    renderMessageList(ul as unknown as HTMLElement, ['<b>ikke html</b>', 'Linje 2']);
    expect(ul.hidden).toBe(false);
    expect(ul.children.map((c) => [c.tagName, c.textContent])).toEqual([
      ['LI', '<b>ikke html</b>'],
      ['LI', 'Linje 2'],
    ]);

    renderMessageList(ul as unknown as HTMLElement, []);
    expect(ul.hidden).toBe(true);
    expect(ul.children).toEqual([]);
  });

  it('createLink sets href, textContent, and default className, and rejects unsafe schemes and open-redirect paths', () => {
    vi.stubGlobal('document', { createElement: (tag: string) => makeStubEl(tag) });
    vi.stubGlobal('window', { location: { origin: 'https://myntos.no' } });
    const a = createLink('/bilag/', 'Åpne') as unknown as StubEl & { href: string };
    expect(a.tagName).toBe('A');
    expect(a.href).toBe('/bilag/');
    expect(a.textContent).toBe('Åpne');
    expect(a.className).toBe('btn btn-ghost');

    expect((createLink('#detaljer', 'Hopp') as unknown as StubEl & { href: string }).href).toBe('#detaljer');
    expect((createLink('https://myntos.no/priser/', 'Priser') as unknown as StubEl & { href: string }).href).toBe(
      'https://myntos.no/priser/',
    );
    expect((createLink('mailto:kontakt@myntos.no', 'E-post') as unknown as StubEl & { href: string }).href).toBe(
      'mailto:kontakt@myntos.no',
    );
    expect(
      (createLink('blob:https://myntos.no/1234-abcd', 'PDF') as unknown as StubEl & { href: string }).href,
    ).toBe('blob:https://myntos.no/1234-abcd');

    for (const bad of [
      '',
      'javascript:alert(1)',
      'JavaScript:alert(1)',
      'data:text/html,<svg/onload=alert(1)>',
      'vbscript:msgbox(1)',
      '//evil.example/phish',
      '/\\evil.example',
      '/.//evil.example/phish',
      '/a/..//evil.example/phish',
      '/%2fevil.example/phish',
      '/%5cevil.example/phish',
      '/bilag/\nfoo',
      'https://',
      'https://user:pass@myntos.no/',
      'mailto:',
      'blob:javascript:alert(1)',
      'blob:https://evil.example/1234',
    ]) {
      expect(() => createLink(bad, 'Ugyldig'), `expected throw for ${bad}`).toThrow(TypeError);
    }
  });

  it('triggerBlobDownload cleans up link in finally, revokes immediately on click error, and revokes once on pagehide or timeout', () => {
    const createObjectURL = vi.fn(() => 'blob:https://myntos.no/doc-1');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', { createObjectURL, revokeObjectURL });

    const appended: unknown[] = [];
    const winListeners = new Map<string, Set<() => void>>();
    let scheduledCb: (() => void) | null = null;
    const runScheduled = (): void => {
      scheduledCb?.();
    };
    const clearTimeoutSpy = vi.fn(() => {
      scheduledCb = null;
    });
    const setTimeoutSpy = vi.fn((cb: () => void) => {
      scheduledCb = cb;
      return 77;
    });

    vi.stubGlobal('window', {
      addEventListener: (name: string, fn: () => void) => {
        const set = winListeners.get(name) ?? new Set();
        set.add(fn);
        winListeners.set(name, set);
      },
      removeEventListener: (name: string, fn: () => void) => {
        winListeners.get(name)?.delete(fn);
      },
      setTimeout: setTimeoutSpy,
      clearTimeout: clearTimeoutSpy,
    });

    let shouldThrowOnClick = false;
    let removedCount = 0;
    const makeAnchor = () => ({
      href: '',
      download: '',
      rel: '',
      click() {
        if (shouldThrowOnClick) throw new Error('blocked click');
      },
      remove() {
        removedCount += 1;
        const idx = appended.indexOf(this);
        if (idx !== -1) appended.splice(idx, 1);
      },
    });
    vi.stubGlobal('document', {
      createElement: () => makeAnchor(),
      body: {
        append: (node: unknown) => appended.push(node),
      },
    });

    // 1) Normal download + pagehide before timer fires -> revokes once and cancels timer.
    triggerBlobDownload(new Blob(['secret']), 'rapport.pdf', 5000);
    expect(appended).toHaveLength(0);
    expect(removedCount).toBe(1);
    expect(winListeners.get('pagehide')?.size).toBe(1);
    for (const fn of [...(winListeners.get('pagehide') ?? [])]) fn();
    expect(revokeObjectURL).toHaveBeenCalledTimes(1);
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:https://myntos.no/doc-1');
    expect(clearTimeoutSpy).toHaveBeenCalledWith(77);
    expect(winListeners.get('pagehide')?.size).toBe(0);

    // 2) Normal download + timer fires -> revokes once and detaches pagehide listener.
    revokeObjectURL.mockClear();
    triggerBlobDownload(new Blob(['ok']), 'bilag.pdf', 1000);
    expect(winListeners.get('pagehide')?.size).toBe(1);
    runScheduled();
    expect(revokeObjectURL).toHaveBeenCalledTimes(1);
    expect(winListeners.get('pagehide')?.size).toBe(0);

    // 3) link.click() throws -> link is still removed in finally and URL is revoked immediately.
    revokeObjectURL.mockClear();
    shouldThrowOnClick = true;
    expect(() => triggerBlobDownload(new Blob(['fail']), 'err.pdf', 5000)).toThrow('blocked click');
    expect(appended).toHaveLength(0);
    expect(removedCount).toBe(3);
    expect(revokeObjectURL).toHaveBeenCalledTimes(1);
    expect(winListeners.get('pagehide')?.size).toBe(0);
  });

  it('openHashedDetails decodes percent-encoded IDs and opens nested ancestor details', () => {
    class FakeDetails {
      open = false;
      parentElement: FakeDetails | null = null;
    }
    vi.stubGlobal('HTMLDetailsElement', FakeDetails);
    const outer = new FakeDetails();
    const inner = new FakeDetails();
    inner.parentElement = outer;
    const child = { parentElement: inner };
    const getElementById = vi.fn((id: string) => (id === 'årsoppgjør' ? child : null));
    vi.stubGlobal('window', { location: { hash: '#%C3%A5rsoppgj%C3%B8r' } });
    vi.stubGlobal('document', { getElementById });

    openHashedDetails();
    expect(getElementById).toHaveBeenCalledWith('årsoppgjør');
    expect(inner.open).toBe(true);
    expect(outer.open).toBe(true);
  });

  it('isQuickNavAllowed blocks unauthenticated, portalOnly, salesOnly, quotesOnly, and books=nei', () => {
    expect(isQuickNavAllowed({ auth: 'inn' })).toBe(true);
    expect(isQuickNavAllowed({ auth: 'ut' })).toBe(false);
    expect(isQuickNavAllowed({ auth: 'inn', portalOnly: 'true' })).toBe(false);
    expect(isQuickNavAllowed({ auth: 'inn', salesOnly: 'true' })).toBe(false);
    expect(isQuickNavAllowed({ auth: 'inn', quotesOnly: 'true' })).toBe(false);
    expect(isQuickNavAllowed({ auth: 'inn', books: 'nei' })).toBe(false);
    expect(isQuickNavAllowed({ auth: 'inn', books: 'ja' })).toBe(true);
  });

  it('safeLocalStorage and safeSessionStorage tolerate throwing or missing window', () => {
    expect(safeLocalStorage()).toBeNull();
    expect(safeSessionStorage()).toBeNull();
    vi.stubGlobal('window', {
      get localStorage() {
        throw new Error('SecurityError');
      },
      get sessionStorage() {
        throw new Error('SecurityError');
      },
    });
    expect(safeLocalStorage()).toBeNull();
    expect(safeSessionStorage()).toBeNull();
  });

  it('tableCell handles plain text, numeric boolean, and explicit className strings', () => {
    vi.stubGlobal('document', { createElement: (tag: string) => makeStubEl(tag) });
    const plain = tableCell('Konto') as unknown as StubEl;
    expect(plain.tagName).toBe('TD');
    expect(plain.textContent).toBe('Konto');
    expect(plain.className).toBe('');

    const num = tableCell('1 250,00', true) as unknown as StubEl;
    expect(num.textContent).toBe('1 250,00');
    expect(num.className).toBe('num');

    const nonNum = tableCell('Tekst', false) as unknown as StubEl;
    expect(nonNum.className).toBe('');

    const classed = tableCell('12 %', 'num muted') as unknown as StubEl;
    expect(classed.className).toBe('num muted');

    const emptyClass = tableCell('Tom', '') as unknown as StubEl;
    expect(emptyClass.className).toBe('');
  });
});
