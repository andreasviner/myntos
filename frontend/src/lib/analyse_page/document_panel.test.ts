import { afterEach, describe, expect, it, vi } from 'vitest';

const getAnalysisDocumentMock = vi.fn();
const confirmAnalysisDocumentMock = vi.fn();
const requestBlobMock = vi.fn();
const triggerBlobDownloadMock = vi.fn();

vi.mock('../api', () => ({
  ApiError: class ApiError extends Error {
    readonly status: number;
    readonly code: string | null;
    constructor(status: number, message: string, code: string | null) {
      super(message);
      this.status = status;
      this.code = code;
    }
  },
  getAnalysisDocument: (...args: unknown[]) => getAnalysisDocumentMock(...args),
  confirmAnalysisDocument: (...args: unknown[]) => confirmAnalysisDocumentMock(...args),
  requestBlob: (...args: unknown[]) => requestBlobMock(...args),
}));

vi.mock('../docpreview', () => ({
  createAttachmentPreview: () => ({
    kind: 'pdf',
    toggleButton: null,
    openTabButton: document.createElement('button'),
    downloadLink: Object.assign(document.createElement('a'), {
      href: 'https://api.myntos.no/api/v1/companies/12/dokument/77',
    }),
    errorNote: Object.assign(document.createElement('p'), { hidden: true }),
    pane: document.createElement('div'),
    setOpen: vi.fn(),
  }),
}));

vi.mock('../dom', () => ({
  clearStatus: vi.fn(),
  setStatus: vi.fn(),
  show: (node: { hidden: boolean }, visible: boolean) => {
    node.hidden = !visible;
  },
  triggerBlobDownload: (...args: unknown[]) => triggerBlobDownloadMock(...args),
}));

vi.mock('../mascot', () => ({
  createLoaderElement: () => document.createElement('div'),
}));

import { documentPanel } from './document_panel';

interface FakeNode {
  tagName: string;
  className: string;
  textContent: string;
  value: string;
  href?: string;
  hidden: boolean;
  disabled: boolean;
  isConnected: boolean;
  dataset: Record<string, string>;
  attributes: Record<string, string>;
  children: unknown[];
  append: (...nodes: unknown[]) => void;
  replaceChildren: (...nodes: unknown[]) => void;
  setAttribute: (k: string, v: string) => void;
  removeAttribute: (k: string) => void;
  addEventListener: (type: string, fn: (ev: unknown) => void) => void;
  dispatch: (type: string, ev?: unknown) => void;
  querySelector: () => null;
  querySelectorAll: () => FakeNode[];
  remove: () => void;
  focus: () => void;
}

function makeFakeEl(tag: string): FakeNode {
  const listeners = new Map<string, Array<(ev: unknown) => void>>();
  const node: FakeNode = {
    tagName: tag.toUpperCase(),
    className: '',
    textContent: '',
    value: '',
    hidden: false,
    disabled: false,
    isConnected: true,
    dataset: {},
    attributes: {},
    children: [],
    append: (...nodes: unknown[]) => {
      node.children.push(...nodes);
    },
    replaceChildren: (...nodes: unknown[]) => {
      node.children = [...nodes];
    },
    setAttribute: (k: string, v: string) => {
      node.attributes[k] = v;
    },
    removeAttribute: (k: string) => {
      delete node.attributes[k];
    },
    addEventListener: (type: string, fn: (ev: unknown) => void) => {
      const list = listeners.get(type) ?? [];
      list.push(fn);
      listeners.set(type, list);
    },
    dispatch: (type: string, ev: unknown = {}) => {
      for (const fn of listeners.get(type) ?? []) fn(ev);
    },
    querySelector: () => null,
    querySelectorAll: () => [],
    remove: vi.fn(),
    focus: vi.fn(),
  };
  return node;
}

function walkNodes(root: unknown, out: FakeNode[] = []): FakeNode[] {
  if (!root || typeof root !== 'object') return out;
  const node = root as FakeNode;
  if (typeof node.tagName === 'string') out.push(node);
  for (const child of node.children ?? []) walkNodes(child, out);
  return out;
}

afterEach(() => {
  getAnalysisDocumentMock.mockReset();
  confirmAnalysisDocumentMock.mockReset();
  requestBlobMock.mockReset();
  triggerBlobDownloadMock.mockReset();
  vi.unstubAllGlobals();
});

describe('analyse documentPanel tenant-walled downloads', () => {
  it('routes attachment downloads through requestBlob with sanitized filename and zero raw API hrefs', async () => {
    vi.stubGlobal('document', {
      documentElement: { dataset: {} },
      createElement: (tag: string) => makeFakeEl(tag),
    });

    getAnalysisDocumentMock.mockResolvedValue({
      id: 5,
      bilag_id: 100,
      bilagsnr: '2026-0001',
      vedlegg_id: 77,
      filnavn: '..\\evil/path:faktura?.pdf',
      tekst: 'Test',
      merknader: null,
      fakta: {},
      linjer: [],
      sikkerhet: 'usikker',
      grunner: [],
      kilde: 'bilde',
      niva: 'free',
      lest: '2026-12-01',
      bekreftet: null,
    });
    const blob = new Blob([new Uint8Array([1, 2, 3])], { type: 'application/pdf' });
    requestBlobMock.mockResolvedValue(blob);

    const handle = documentPanel(
      {
        companyId: 12,
        today: '2026-12-20',
        canWrite: true,
        canManage: false,
        go: vi.fn(),
        refresh: vi.fn(),
      },
      5,
      { onSaved: vi.fn(), onClose: vi.fn() },
    );

    await new Promise((r) => setTimeout(r, 10));

    const nodes = walkNodes(handle.element);
    const rawAnchors = nodes.filter(
      (n) => n.tagName === 'A' && (n.href ?? n.attributes.href ?? '').includes('/dokument/'),
    );
    expect(rawAnchors).toHaveLength(0);

    const downloadBtn = nodes.find(
      (n) => n.tagName === 'BUTTON' && n.children.includes('Last ned'),
    );
    expect(downloadBtn).toBeDefined();

    downloadBtn!.dispatch('click');
    await new Promise((r) => setTimeout(r, 10));

    expect(requestBlobMock).toHaveBeenCalledWith(
      '/api/v1/companies/12/dokument/77',
      expect.objectContaining({ cache: 'no-store' }),
    );
    expect(triggerBlobDownloadMock).toHaveBeenCalledWith(blob, '_evil_pathfaktura.pdf', 4000);
    expect(downloadBtn!.disabled).toBe(false);
  });

  it('aborts and suppresses download trigger if panel is destroyed while requestBlob is in flight', async () => {
    vi.stubGlobal('document', {
      documentElement: { dataset: {} },
      createElement: (tag: string) => makeFakeEl(tag),
    });

    getAnalysisDocumentMock.mockResolvedValue({
      id: 6,
      bilag_id: 101,
      bilagsnr: '2026-0002',
      vedlegg_id: 88,
      filnavn: 'kvittering.pdf',
      tekst: 'Test',
      merknader: null,
      fakta: {},
      linjer: [],
      sikkerhet: 'usikker',
      grunner: [],
      kilde: 'bilde',
      niva: 'free',
      lest: '2026-12-01',
      bekreftet: null,
    });

    let resolveBlob: ((b: Blob) => void) | null = null;
    requestBlobMock.mockImplementation(
      () =>
        new Promise<Blob>((resolve) => {
          resolveBlob = resolve;
        }),
    );

    const handle = documentPanel(
      {
        companyId: 12,
        today: '2026-12-20',
        canWrite: true,
        canManage: false,
        go: vi.fn(),
        refresh: vi.fn(),
      },
      6,
      { onSaved: vi.fn(), onClose: vi.fn() },
    );

    await new Promise((r) => setTimeout(r, 10));
    const downloadBtn = walkNodes(handle.element).find(
      (n) => n.tagName === 'BUTTON' && n.children.includes('Last ned'),
    );
    expect(downloadBtn).toBeDefined();

    downloadBtn!.dispatch('click');
    handle.destroy();
    resolveBlob!(new Blob([new Uint8Array([9])], { type: 'application/pdf' }));
    await new Promise((r) => setTimeout(r, 10));

    expect(triggerBlobDownloadMock).not.toHaveBeenCalled();
  });
});
