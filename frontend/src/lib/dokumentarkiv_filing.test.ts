import { afterEach, describe, expect, it, vi } from 'vitest';

const apiMocks = vi.hoisted(() => ({
  requestBlob: vi.fn(),
}));
const domMocks = vi.hoisted(() => ({
  triggerBlobDownload: vi.fn(),
}));

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return {
    ...actual,
    requestBlob: (...args: unknown[]) => apiMocks.requestBlob(...args),
  };
});

vi.mock('./dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./dom')>();
  return {
    ...actual,
    triggerBlobDownload: (...args: unknown[]) => domMocks.triggerBlobDownload(...args),
  };
});

import type { ArchiveDocument } from './api';
import {
  archiveUploaderLabel,
  buildArchiveTableRow,
  downloadArchiveDocument,
  fillFilingSelect,
  populateArchiveFilterSelect,
} from './dokumentarkiv';
import { LANG_STORAGE_KEY } from './i18n';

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

interface FakeEl {
  tagName: string;
  type: string;
  className: string;
  value: string;
  label: string;
  title: string;
  href: string;
  disabled: boolean;
  textContent: string;
  selected: boolean;
  dataset: Record<string, string>;
  attributes: Record<string, string>;
  children: FakeEl[];
  listeners: Record<string, Array<() => void>>;
  append: (...nodes: Array<FakeEl | string>) => void;
  setAttribute: (name: string, value: string) => void;
  getAttribute: (name: string) => string | null;
  removeAttribute: (name: string) => void;
  addEventListener: (event: string, fn: () => void) => void;
  click: () => void;
}

function makeFakeElement(tag: string): FakeEl {
  const el: FakeEl = {
    tagName: tag.toUpperCase(),
    type: '',
    className: '',
    value: '',
    label: '',
    title: '',
    href: '',
    disabled: false,
    textContent: '',
    selected: false,
    dataset: {},
    attributes: {},
    children: [],
    listeners: {},
    append(...nodes) {
      for (const n of nodes) {
        if (typeof n !== 'string') el.children.push(n);
      }
    },
    setAttribute(name, value) {
      el.attributes[name] = value;
    },
    getAttribute(name) {
      return el.attributes[name] ?? null;
    },
    removeAttribute(name) {
      delete el.attributes[name];
    },
    addEventListener(event, fn) {
      (el.listeners[event] ??= []).push(fn);
    },
    click() {
      for (const fn of el.listeners['click'] ?? []) fn();
    },
  };
  return el;
}

afterEach(() => {
  setEnglish(false);
  delete (globalThis as unknown as { document?: unknown }).document;
  apiMocks.requestBlob.mockReset();
  domMocks.triggerBlobDownload.mockReset();
});

describe('dokumentarkiv filing preservation and filter helpers', () => {
  it('preserves an existing filing link when reference options are empty or omit the linked id', () => {
    (globalThis as unknown as { document?: unknown }).document = {
      createElement: (tag: string) => makeFakeElement(tag),
    };
    const options: FakeEl[] = [];
    const select = {
      replaceChildren(...nodes: FakeEl[]) {
        options.length = 0;
        options.push(...nodes);
      },
      append(...nodes: FakeEl[]) {
        options.push(...nodes);
      },
    } as unknown as HTMLSelectElement;

    fillFilingSelect(select, [{ label: '', choices: [] }], 42, 'Billån Nordea');
    expect(options).toHaveLength(2);
    expect(options[0]?.value).toBe('');
    expect(options[1]?.value).toBe('42');
    expect(options[1]?.textContent).toBe('Billån Nordea');
    expect(options[1]?.selected).toBe(true);
    expect(options[1]?.dataset.noTranslate).toBe('');
  });

  it('trims blank uploader names to Ukjent / Unknown and marks known names', () => {
    expect(archiveUploaderLabel({ uploaded_by_name: '  Kari Nordmann  ' })).toEqual({
      text: 'Kari Nordmann',
      isKnown: true,
    });
    expect(archiveUploaderLabel({ uploaded_by_name: '   ' })).toEqual({
      text: 'Ukjent',
      isKnown: false,
    });
    setEnglish(true);
    expect(archiveUploaderLabel({ uploaded_by_name: null })).toEqual({
      text: 'Unknown',
      isKnown: false,
    });
  });

  it('populates filter optgroups with non-empty fallbacks when linked names are null', () => {
    (globalThis as unknown as { document?: unknown }).document = {
      createElement: (tag: string) => makeFakeElement(tag),
    };
    const topNodes: FakeEl[] = [];
    const flatOptions = (): FakeEl[] =>
      topNodes.flatMap((n) => (n.tagName === 'OPTGROUP' ? n.children : [n]));
    const select = {
      value: '',
      get options() {
        return flatOptions();
      },
      replaceChildren(...nodes: FakeEl[]) {
        topNodes.length = 0;
        topNodes.push(...nodes);
      },
    } as unknown as HTMLSelectElement;

    const doc: ArchiveDocument = {
      id: 1,
      company_id: 10,
      title: 'Avtale',
      filename: 'avtale.pdf',
      content_type: 'application/pdf',
      byte_size: 1024,
      sha256: 'a'.repeat(64),
      uploaded_at: '2026-03-01T10:00:00Z',
      uploaded_by_user_id: 1,
      uploaded_by_name: 'Kari',
      party_id: 5,
      party_name: null,
      loan_id: 7,
      loan_name: '',
      contract_id: 9,
      contract_title: null,
    };

    populateArchiveFilterSelect(select, [doc], 'loan-7');
    expect(select.value).toBe('loan-7');
    const opts = flatOptions();
    expect(opts.find((o) => o.value === 'party-5')?.textContent).toBe('Kunde eller leverandør');
    expect(opts.find((o) => o.value === 'loan-7')?.textContent).toBe('Lån #7');
    expect(opts.find((o) => o.value === 'contract-9')?.textContent).toBe('Avtale #9');
  });

  it('routes archive row downloads through requestBlob() and sanitizes filenames without raw API hrefs', async () => {
    (globalThis as unknown as { document?: unknown }).document = {
      createElement: (tag: string) => makeFakeElement(tag),
    };
    const blob = new Blob(['%PDF-1.7'], { type: 'application/pdf' });
    apiMocks.requestBlob.mockResolvedValue(blob);
    const onDownloadError = vi.fn();

    const doc: ArchiveDocument = {
      id: 33,
      company_id: 10,
      title: 'Leieavtale 2026',
      filename: '../leie\r\navtale.pdf',
      content_type: 'application/pdf',
      byte_size: 2048,
      sha256: 'b'.repeat(64),
      uploaded_at: '2026-03-01T10:00:00Z',
      uploaded_by_user_id: 1,
      uploaded_by_name: 'Kari',
      party_id: null,
      party_name: null,
      loan_id: null,
      loan_name: null,
      contract_id: null,
      contract_title: null,
    };

    const row = buildArchiveTableRow({
      companyId: 10,
      doc,
      showUploader: false,
      canWrite: false,
      onEdit: vi.fn(),
      onDelete: vi.fn(),
      onDownloadError,
    }) as unknown as FakeEl;

    const btn = row.children[0]?.children[0]?.children[0];
    expect(btn?.tagName).toBe('BUTTON');
    expect(btn?.href).toBe('');
    expect(btn?.textContent).toBe('Leieavtale 2026');
    expect(btn?.dataset.noTranslate).toBe('');

    btn?.click();
    await vi.waitFor(() => expect(domMocks.triggerBlobDownload).toHaveBeenCalledTimes(1));
    expect(apiMocks.requestBlob).toHaveBeenCalledWith(
      '/api/v1/companies/10/dokumentarkiv/33/fil',
      { cache: 'no-store' },
    );
    expect(domMocks.triggerBlobDownload).toHaveBeenCalledWith(blob, '_leieavtale.pdf', 4000);
    expect(onDownloadError).not.toHaveBeenCalled();

    // Invalid IDs fail closed without firing a fetch.
    await downloadArchiveDocument({
      companyId: -1,
      documentId: 33,
      filename: 'bad.pdf',
      onError: onDownloadError,
    });
    expect(apiMocks.requestBlob).toHaveBeenCalledTimes(1);
    expect(onDownloadError).toHaveBeenCalledTimes(1);
  });
});
