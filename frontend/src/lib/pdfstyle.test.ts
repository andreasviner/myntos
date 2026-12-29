import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  DEFAULT_PDF_STYLE,
  PDF_STYLE_VALUES,
  normalizePdfStyle,
  openLogoLayoutExampleDialog,
  openPdfStyleExampleDialog,
  pdfStyleLabel,
} from './pdfstyle';

type Listener = (event: unknown) => void;

class FakeEl {
  tagName: string;
  id = '';
  className = '';
  value = '';
  type = '';
  href = '';
  src = '';
  title = '';
  target = '';
  rel = '';
  checked = false;
  disabled = false;
  hidden = false;
  open = false;
  textContent = '';
  style: Record<string, string> = {};
  dataset: Record<string, string> = {};
  attributes = new Map<string, string>();
  children: FakeEl[] = [];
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

  getAttribute(name: string): string | null {
    return this.attributes.get(name) ?? null;
  }

  setAttribute(name: string, value: string): void {
    this.attributes.set(name, value);
  }

  append(...nodes: FakeEl[]): void {
    this.children.push(...nodes);
  }

  replaceChildren(...nodes: FakeEl[]): void {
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
      out.push(...child.findAll(predicate));
    }
    return out;
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('pdfstyle helpers', () => {
  it('accepts all five supported styles and falls back to standard for unknown values', () => {
    for (const style of PDF_STYLE_VALUES) {
      expect(normalizePdfStyle(style)).toBe(style);
    }
    expect(normalizePdfStyle(null)).toBe(DEFAULT_PDF_STYLE);
    expect(normalizePdfStyle(undefined)).toBe(DEFAULT_PDF_STYLE);
    expect(normalizePdfStyle('neon')).toBe(DEFAULT_PDF_STYLE);
  });

  it('returns Norwegian labels for every style preset', () => {
    expect(pdfStyleLabel('standard')).toBe('Standard');
    expect(pdfStyleLabel('moderne')).toBe('Moderne');
    expect(pdfStyleLabel('klassisk')).toBe('Klassisk');
    expect(pdfStyleLabel('minimalistisk')).toBe('Minimalistisk');
    expect(pdfStyleLabel('kontrast')).toBe('Kontrast');
  });
});

describe('openPdfStyleExampleDialog blob MIME and lifecycle safety', () => {
  function setupDialogDom() {
    const byId = new Map<string, FakeEl>();
    const body = new FakeEl('body');
    const origAppend = body.append.bind(body);
    body.append = (...nodes: FakeEl[]) => {
      origAppend(...nodes);
      for (const n of nodes) {
        if (n.id) byId.set(n.id, n);
      }
    };
    const doc = {
      body,
      documentElement: { dataset: {} },
      getElementById: (id: string) => byId.get(id) ?? null,
      createElement: (tag: string) => new FakeEl(tag),
    };
    const createdUrls: string[] = [];
    const revokedUrls: string[] = [];
    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => {
      const next = `blob:https://myntos.no/sample-${createdUrls.length + 1}`;
      createdUrls.push(next);
      return next;
    });
    URL.revokeObjectURL = vi.fn((u: string) => {
      revokedUrls.push(u);
    });
    vi.stubGlobal('document', doc);
    vi.stubGlobal('navigator', { pdfViewerEnabled: true });
    vi.stubGlobal('window', {
      localStorage: {
        getItem: (k: string) =>
          k === 'myntos.company'
            ? JSON.stringify({ id: 7, name: 'Test AS', verified: true })
            : null,
        setItem: () => undefined,
        removeItem: () => undefined,
      },
    });
    return {
      byId,
      createdUrls,
      revokedUrls,
      restoreUrls: () => {
        URL.createObjectURL = origCreate;
        URL.revokeObjectURL = origRevoke;
      },
    };
  }

  it('rejects non-PDF responses without creating same-origin blob URLs and revokes valid PDFs on close', async () => {
    const env = setupDialogDom();
    try {
      // 1) Server returns text/html: must never create a blob URL
      vi.stubGlobal(
        'fetch',
        vi.fn(
          async () =>
            new Response('<html><script>alert(1)</script></html>', {
              status: 200,
              headers: { 'Content-Type': 'text/html' },
            }),
        ),
      );
      openPdfStyleExampleDialog({ companyId: 7, initialStyle: 'standard' });
      await new Promise((r) => setTimeout(r, 10));
      expect(env.createdUrls).toEqual([]);

      // 2) Reopening with a valid PDF creates a blob URL and revokes it cleanly on close
      vi.stubGlobal(
        'fetch',
        vi.fn(
          async () =>
            new Response('%PDF-1.7', {
              status: 200,
              headers: { 'Content-Type': 'application/pdf' },
            }),
        ),
      );
      openPdfStyleExampleDialog({ companyId: 7, initialStyle: 'moderne' });
      await new Promise((r) => setTimeout(r, 10));
      expect(env.createdUrls).toEqual(['blob:https://myntos.no/sample-1']);

      const dialog = env.byId.get('myntos-pdf-style-preview-dialog')!;
      const iframe = dialog.findAll((n) => n.tagName === 'IFRAME')[0];
      expect(iframe?.getAttribute('referrerpolicy')).toBe('no-referrer');
      expect(iframe?.src).toBe('blob:https://myntos.no/sample-1#navpanes=0&view=Fit');

      // 3) Switching to another pill that returns a server error revokes stale blob URL and clears src
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => new Response('Server error', { status: 500 })),
      );
      const klassiskBtn = dialog.findAll(
        (n) => n.tagName === 'BUTTON' && n.textContent === 'Klassisk',
      )[0];
      klassiskBtn?.dispatch('click');
      await new Promise((r) => setTimeout(r, 10));
      expect(env.revokedUrls).toEqual(['blob:https://myntos.no/sample-1']);
      expect(iframe?.src).toBe('about:blank');

      dialog.close();
      expect(env.revokedUrls).toEqual(['blob:https://myntos.no/sample-1']);
    } finally {
      env.restoreUrls();
    }
  });

  it('normalizes legacy logo layout values when opening openLogoLayoutExampleDialog', async () => {
    const env = setupDialogDom();
    try {
      vi.stubGlobal(
        'fetch',
        vi.fn(
          async () =>
            new Response('%PDF-1.7', {
              status: 200,
              headers: { 'Content-Type': 'application/pdf' },
            }),
        ),
      );
      openLogoLayoutExampleDialog({
        companyId: 7,
        style: 'standard',
        initialLayout: 'switcher_only' as never,
        layoutValues: ['side_by_side', 'stacked', 'compact_name', 'none'],
        layoutLabel: (v) => v,
      });
      await new Promise((r) => setTimeout(r, 10));
      const dialog = env.byId.get('myntos-pdf-style-preview-dialog')!;
      const pressed = dialog.findAll(
        (n) => n.tagName === 'BUTTON' && n.getAttribute('aria-pressed') === 'true',
      );
      expect(pressed.map((b) => b.textContent)).toEqual(['side_by_side']);
      dialog.close();
    } finally {
      env.restoreUrls();
    }
  });
});

describe('mountCompanyPdfStylePicker company-switch race safety', () => {
  it('clears the in-flight save lock when switching companies so the new company stays interactive', async () => {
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
      if (sel.includes('data-pdf-style-status')) return statusEl;
      if (sel.includes('data-pdf-style-preview')) return previewBtn;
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

    const { mountCompanyPdfStylePicker: mountFresh } = await import('./pdfstyle');
    const saved: string[] = [];
    const handle = mountFresh(root as unknown as HTMLElement, (s) => saved.push(s));
    handle.sync({ companyId: 1, style: 'standard', writable: true });

    radios[1].checked = true;
    radios[1].dispatch('change');
    expect(radios.every((r) => r.disabled)).toBe(true);
    expect(previewBtn.disabled).toBe(true);

    // Switch to company 2 while company 1 save is pending
    handle.sync({ companyId: 2, style: 'klassisk', writable: true });
    expect(radios.every((r) => !r.disabled)).toBe(true);
    expect(previewBtn.disabled).toBe(false);
    expect(radios.find((r) => r.value === 'klassisk')?.checked).toBe(true);

    resolveFetch(
      new Response(JSON.stringify({ company_id: 1, invoice_pdf_style: 'moderne' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    await new Promise((r) => setTimeout(r, 10));
    expect(saved).toEqual([]);
    expect(radios.find((r) => r.value === 'klassisk')?.checked).toBe(true);
  });
});
