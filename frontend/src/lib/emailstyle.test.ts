import { afterEach, describe, expect, it, vi } from 'vitest';

import { openEmailLogoLayoutExampleDialog, openEmailStyleExampleDialog } from './emailstyle';
import { LANG_STORAGE_KEY } from './i18n';
import {
  EMAIL_LOGO_LAYOUT_VALUES,
  LOGO_LAYOUT_VALUES,
  emailLogoLayoutLabel,
  mountLogoLayoutPicker,
  normalizeEmailLogoLayout,
  normalizeLogoLayout,
} from './logolayout';
import { PDF_STYLE_VALUES } from './pdfstyle';

type Listener = (event: unknown) => void;

class FakeEl {
  tagName: string;
  id = '';
  className = '';
  value = '';
  type = '';
  title = '';
  alt = '';
  src = '';
  srcdoc = '';
  checked = false;
  disabled = false;
  hidden = false;
  open = false;
  textContent = '';
  style: Record<string, string> = {};
  dataset: Record<string, string> = {};
  attributes = new Map<string, string>();
  children: Array<FakeEl | { text: string }> = [];
  classList = {
    classes: new Set<string>(),
    add(c: string) {
      this.classes.add(c);
    },
    remove(c: string) {
      this.classes.delete(c);
    },
  };
  private listeners = new Map<string, Listener[]>();

  constructor(tag: string) {
    this.tagName = tag.toUpperCase();
  }

  hasAttribute(name: string): boolean {
    return this.attributes.has(name);
  }

  setAttribute(name: string, value: string): void {
    this.attributes.set(name, value);
  }

  getAttribute(name: string): string | null {
    return this.attributes.get(name) ?? null;
  }

  append(...nodes: Array<FakeEl | { text: string }>): void {
    this.children.push(...nodes);
  }

  replaceChildren(...nodes: Array<FakeEl | { text: string }>): void {
    this.children = [...nodes];
  }

  addEventListener(type: string, fn: Listener): void {
    const list = this.listeners.get(type) ?? [];
    list.push(fn);
    this.listeners.set(type, list);
  }

  removeEventListener(type: string, fn: Listener): void {
    const list = this.listeners.get(type) ?? [];
    this.listeners.set(
      type,
      list.filter((item) => item !== fn),
    );
  }

  showModal(): void {
    this.open = true;
  }

  close(): void {
    this.open = false;
    this.dispatch('close');
  }

  dispatch(type: string): void {
    for (const fn of [...(this.listeners.get(type) ?? [])]) {
      fn({ type, target: this });
    }
  }

  findAll(predicate: (node: FakeEl) => boolean): FakeEl[] {
    const out: FakeEl[] = [];
    if (predicate(this)) out.push(this);
    for (const child of this.children) {
      if (child instanceof FakeEl) out.push(...child.findAll(predicate));
    }
    return out;
  }
}

function setEnglish(enabled: boolean): void {
  if (!enabled) {
    delete (globalThis as unknown as { window?: unknown }).window;
    return;
  }
  const store = new Map([[LANG_STORAGE_KEY, 'en']]);
  (globalThis as unknown as { window?: unknown }).window = {
    localStorage: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => store.set(k, v),
      removeItem: (k: string) => store.delete(k),
    },
  };
}

afterEach(() => {
  setEnglish(false);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('email logo layout helpers', () => {
  it('exposes all five outbound email logo placements including top_right', () => {
    expect(EMAIL_LOGO_LAYOUT_VALUES).toEqual([
      'side_by_side',
      'stacked',
      'compact_name',
      'top_right',
      'none',
    ]);
  });

  it('accepts top_right for emails while keeping PDF layout normalization strict', () => {
    expect(normalizeEmailLogoLayout('top_right')).toBe('top_right');
    expect(normalizeEmailLogoLayout('side_by_side')).toBe('side_by_side');
    expect(normalizeEmailLogoLayout('stacked')).toBe('stacked');
    expect(normalizeEmailLogoLayout('compact_name')).toBe('compact_name');
    expect(normalizeEmailLogoLayout('none')).toBe('none');
    expect(normalizeEmailLogoLayout('switcher_only')).toBe('none');
    expect(normalizeEmailLogoLayout('unknown')).toBe('side_by_side');
    expect(normalizeLogoLayout('top_right')).toBe('side_by_side');
  });

  it('returns bilingual labels for top_right and shared placements', () => {
    expect(emailLogoLayoutLabel('top_right')).toBe('Logo øverst til høyre');
    expect(emailLogoLayoutLabel('none')).toBe('Ingen logo');

    setEnglish(true);
    expect(emailLogoLayoutLabel('top_right')).toBe('Logo top right');
    expect(emailLogoLayoutLabel('none')).toBe('No logo');
  });
});

describe('openEmailStyleExampleDialog sandboxing and cleanup', () => {
  it('renders preview HTML inside a strict sandboxed no-referrer iframe and clears srcdoc on close', async () => {
    const byId = new Map<string, FakeEl>();
    const body = new FakeEl('body');
    const origAppend = body.append.bind(body);
    body.append = (...nodes: Array<FakeEl | { text: string }>) => {
      origAppend(...nodes);
      for (const n of nodes) {
        if (n instanceof FakeEl && n.id) byId.set(n.id, n);
      }
    };
    vi.stubGlobal('document', {
      body,
      documentElement: { dataset: {} },
      getElementById: (id: string) => byId.get(id) ?? null,
      createElement: (tag: string) => new FakeEl(tag),
      createTextNode: (text: string) => ({ text }),
    });
    vi.stubGlobal('window', {
      localStorage: {
        getItem: (k: string) =>
          k === 'myntos.company'
            ? JSON.stringify({ id: 9, name: 'Nord AS', verified: true })
            : null,
        setItem: () => undefined,
        removeItem: () => undefined,
      },
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({
              subject: 'Faktura 2026-0001',
              reply_to: 'post@nord.no',
              html_body: '<html><body><p>Hei</p></body></html>',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
      ),
    );

    openEmailStyleExampleDialog({ companyId: 9, initialStyle: 'moderne' });
    await new Promise((r) => setTimeout(r, 10));

    const dialog = byId.get('myntos-email-style-preview-dialog')!;
    const iframe = dialog.findAll((n) => n.tagName === 'IFRAME')[0];
    expect(iframe?.getAttribute('sandbox')).toBe('');
    expect(iframe?.getAttribute('referrerpolicy')).toBe('no-referrer');
    expect(iframe?.srcdoc).toContain('<p>Hei</p>');

    // Switching to another pill that fails clears stale srcdoc immediately
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('fail', { status: 500 })),
    );
    const klassiskBtn = dialog.findAll(
      (n) => n.tagName === 'BUTTON' && n.textContent === 'Klassisk',
    )[0];
    klassiskBtn?.dispatch('click');
    await new Promise((r) => setTimeout(r, 10));
    expect(iframe?.srcdoc).toBe('');

    dialog.close();
    expect(iframe?.srcdoc).toBe('');

    // Legacy layout value is normalized when opening email logo layout preview dialog
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({
              subject: 'Faktura',
              reply_to: null,
              html_body: '<html><body><p>Ok</p></body></html>',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
      ),
    );
    openEmailLogoLayoutExampleDialog({
      companyId: 9,
      style: 'standard',
      initialLayout: 'switcher_only' as never,
    });
    await new Promise((r) => setTimeout(r, 10));
    const pressed = dialog.findAll(
      (n) => n.tagName === 'BUTTON' && n.getAttribute('aria-pressed') === 'true',
    );
    expect(pressed.map((b) => b.textContent)).toEqual(['Ingen logo']);
    dialog.close();
  });
});

describe('mountCompanyEmailStylePicker company-switch race safety', () => {
  it('clears the in-flight save lock when switching companies', async () => {
    vi.resetModules();
    const radios = PDF_STYLE_VALUES.map((val) => {
      const r = new FakeEl('input');
      r.value = val;
      return r;
    });
    const statusEl = new FakeEl('p');
    const previewBtn = new FakeEl('button');
    const root = new FakeEl('div');
    (root as unknown as Record<string, unknown>).querySelectorAll = () => radios;
    (root as unknown as Record<string, unknown>).querySelector = (sel: string) => {
      if (sel.includes('data-email-style-status')) return statusEl;
      if (sel.includes('data-email-style-preview')) return previewBtn;
      return null;
    };

    let resolveFetch!: (res: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            resolveFetch = resolve;
          }),
      ),
    );
    vi.stubGlobal('window', {
      localStorage: {
        getItem: (k: string) =>
          k === 'myntos.company'
            ? JSON.stringify({ id: 1, name: 'Alfa AS', verified: true })
            : null,
        setItem: () => undefined,
        removeItem: () => undefined,
      },
    });

    const { mountCompanyEmailStylePicker: mountFresh } = await import('./emailstyle');
    const saved: string[] = [];
    const handle = mountFresh(root as unknown as HTMLElement, (s) => saved.push(s));
    handle.sync({ companyId: 1, style: 'standard', writable: true });

    radios[1].checked = true;
    radios[1].dispatch('change');
    expect(radios.every((r) => r.disabled)).toBe(true);
    expect(previewBtn.disabled).toBe(true);

    handle.sync({ companyId: 2, style: 'kontrast', writable: true });
    expect(radios.every((r) => !r.disabled)).toBe(true);
    expect(previewBtn.disabled).toBe(false);
    expect(radios.find((r) => r.value === 'kontrast')?.checked).toBe(true);

    resolveFetch(
      new Response(JSON.stringify({ company_id: 1, invoice_email_style: 'moderne' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    await new Promise((r) => setTimeout(r, 10));
    expect(saved).toEqual([]);
    expect(radios.find((r) => r.value === 'kontrast')?.checked).toBe(true);
  });
});

describe('mountLogoLayoutPicker dataUrl validation and company-switch race safety', () => {
  const SAFE_PNG = 'data:image/png;base64,iVBORw0KGgo=';

  function makeLogoLayoutRoot() {
    const radios = LOGO_LAYOUT_VALUES.map((val) => {
      const r = new FakeEl('input');
      r.value = val;
      return r;
    });
    const slot = new FakeEl('span');
    const nameNode = new FakeEl('strong');
    const metaNode = new FakeEl('span');
    const currentLabel = new FakeEl('span');
    const statusEl = new FakeEl('p');
    const previewBtn = new FakeEl('button');
    const root = new FakeEl('div');
    (root as unknown as Record<string, unknown>).querySelectorAll = (sel: string) => {
      if (sel.includes('data-logo-layout')) return radios;
      if (sel.includes('data-logo-preview-slot')) return [slot];
      if (sel.includes('data-logo-preview-name')) return [nameNode];
      if (sel.includes('data-logo-preview-meta')) return [metaNode];
      return [];
    };
    (root as unknown as Record<string, unknown>).querySelector = (sel: string) => {
      if (sel.includes('data-logo-layout-current')) return currentLabel;
      if (sel.includes('data-logo-layout-status')) return statusEl;
      if (sel.includes('data-logo-layout-preview')) return previewBtn;
      return null;
    };
    return { root, radios, slot, previewBtn };
  }

  it('rejects scriptable and untrusted URLs before assigning img.src', () => {
    vi.stubGlobal('HTMLDetailsElement', class {});
    vi.stubGlobal('document', { createElement: (tag: string) => new FakeEl(tag) });
    const { root, slot, previewBtn } = makeLogoLayoutRoot();
    const handle = mountLogoLayoutPicker(root as unknown as HTMLElement, () => undefined);

    for (const badUrl of [
      'javascript:alert(1)',
      'data:image/svg+xml;base64,PHN2Zz4=',
      'data:text/html;base64,PHNjcmlwdD4=',
      'https://evil.example/logo.png',
    ]) {
      handle.sync({
        companyId: 1,
        companyName: 'Alfa AS',
        orgnrText: 'Org.nr. 999 888 777',
        dataUrl: badUrl,
        layout: 'side_by_side',
        writable: true,
      });
      expect(root.hidden).toBe(true);
      expect(previewBtn.hidden).toBe(true);
      expect(slot.children).toHaveLength(0);
    }

    handle.sync({
      companyId: 1,
      companyName: 'Alfa AS',
      orgnrText: 'Org.nr. 999 888 777',
      dataUrl: SAFE_PNG,
      layout: 'stacked',
      writable: true,
    });
    expect(root.hidden).toBe(false);
    expect(slot.children).toHaveLength(1);
    const renderedImg = slot.children[0];
    expect(renderedImg instanceof FakeEl ? renderedImg.src : '').toBe(SAFE_PNG);
  });

  it('cancels stale in-flight save lock when switching companies', async () => {
    vi.stubGlobal('HTMLDetailsElement', class {});
    vi.stubGlobal('document', { createElement: (tag: string) => new FakeEl(tag) });
    const { root, radios, previewBtn } = makeLogoLayoutRoot();
    let resolveCompany1!: (value: 'stacked') => void;
    const saved: string[] = [];
    const handle = mountLogoLayoutPicker(
      root as unknown as HTMLElement,
      (layout) => saved.push(layout),
      {
        saveLayout: () =>
          new Promise<'stacked'>((resolve) => {
            resolveCompany1 = resolve;
          }),
      },
    );

    handle.sync({
      companyId: 1,
      companyName: 'Alfa AS',
      orgnrText: 'Org.nr. 111 222 333',
      dataUrl: SAFE_PNG,
      layout: 'side_by_side',
      writable: true,
    });

    radios[1].checked = true;
    radios[1].dispatch('change');
    expect(radios.every((r) => r.disabled)).toBe(true);
    expect(previewBtn.disabled).toBe(true);

    handle.sync({
      companyId: 2,
      companyName: 'Beta AS',
      orgnrText: 'Org.nr. 444 555 666',
      dataUrl: SAFE_PNG,
      layout: 'compact_name',
      writable: true,
    });
    expect(radios.every((r) => !r.disabled)).toBe(true);
    expect(previewBtn.disabled).toBe(false);
    expect(radios.find((r) => r.value === 'compact_name')?.checked).toBe(true);

    resolveCompany1('stacked');
    await Promise.resolve();
    await Promise.resolve();
    expect(saved).toEqual([]);
    expect(radios.find((r) => r.value === 'compact_name')?.checked).toBe(true);
  });
});
