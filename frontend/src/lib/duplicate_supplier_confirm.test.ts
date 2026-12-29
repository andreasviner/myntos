import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from './api';
import {
  confirmDuplicateSupplierInvoice,
  isDuplicateSupplierInvoiceError,
  postWithDuplicateConfirm,
} from './duplicate_supplier_confirm';

type Listener = (ev?: unknown) => void;

class FakeElement {
  tagName: string;
  id = '';
  className = '';
  type = '';
  textContent = '';
  children: FakeElement[] = [];
  attrs = new Map<string, string>();
  listeners = new Map<string, Listener[]>();
  focused = false;

  constructor(tagName: string) {
    this.tagName = tagName.toUpperCase();
  }
  setAttribute(name: string, value: string): void {
    this.attrs.set(name, value);
  }
  getAttribute(name: string): string | null {
    return this.attrs.get(name) ?? null;
  }
  append(...nodes: FakeElement[]): void {
    this.children.push(...nodes);
  }
  appendChild(node: FakeElement): FakeElement {
    this.children.push(node);
    return node;
  }
  replaceChildren(...nodes: FakeElement[]): void {
    this.children = [...nodes];
  }
  addEventListener(event: string, fn: Listener): void {
    const list = this.listeners.get(event) ?? [];
    list.push(fn);
    this.listeners.set(event, list);
  }
  click(): void {
    for (const fn of this.listeners.get('click') ?? []) fn({ target: this });
  }
  focus(): void {
    this.focused = true;
  }
  findAll(predicate: (el: FakeElement) => boolean): FakeElement[] {
    const out: FakeElement[] = [];
    if (predicate(this)) out.push(this);
    for (const child of this.children) out.push(...child.findAll(predicate));
    return out;
  }
}

class FakeDialogElement extends FakeElement {
  open = false;
  onclose: (() => void) | null = null;
  onclick: ((ev: { target: unknown }) => void) | null = null;

  constructor() {
    super('dialog');
  }
  showModal(): void {
    this.open = true;
  }
  close(): void {
    if (!this.open) return;
    this.open = false;
    this.onclose?.();
  }
}

function installFakeDom(): { dialog: () => FakeDialogElement | undefined } {
  const byId = new Map<string, FakeElement>();
  const origDoc = globalThis.document;
  const origDialog = globalThis.HTMLDialogElement;

  beforeEach(() => {
    byId.clear();
    const body = new FakeElement('body');
    Object.defineProperty(globalThis, 'HTMLDialogElement', {
      value: FakeDialogElement,
      configurable: true,
      writable: true,
    });
    Object.defineProperty(globalThis, 'document', {
      value: {
        body: {
          appendChild(node: FakeElement) {
            body.appendChild(node);
            if (node.id) byId.set(node.id, node);
            return node;
          },
        },
        getElementById(id: string) {
          return byId.get(id) ?? null;
        },
        createElement(tag: string) {
          return tag === 'dialog' ? new FakeDialogElement() : new FakeElement(tag);
        },
        documentElement: { lang: 'nb' },
      },
      configurable: true,
      writable: true,
    });
  });

  afterEach(() => {
    Object.defineProperty(globalThis, 'document', {
      value: origDoc,
      configurable: true,
      writable: true,
    });
    Object.defineProperty(globalThis, 'HTMLDialogElement', {
      value: origDialog,
      configurable: true,
      writable: true,
    });
  });

  return {
    dialog: () => byId.get('duplicate-supplier-confirm-dialog') as FakeDialogElement | undefined,
  };
}

describe('duplicate_supplier_confirm', () => {
  it('detects 409 duplicate_supplier_invoice ApiError only', () => {
    expect(
      isDuplicateSupplierInvoiceError(
        new ApiError(409, 'Faktura 42 er allerede registrert.', 'duplicate_supplier_invoice'),
      ),
    ).toBe(true);
    expect(
      isDuplicateSupplierInvoiceError(new ApiError(409, 'Allerede bokført.', 'already_booked')),
    ).toBe(false);
    expect(isDuplicateSupplierInvoiceError(new Error('network'))).toBe(false);
  });

  it('returns posted directly when the first attempt succeeds', async () => {
    const post = vi.fn(async () => ({ id: 10 }));
    const confirm = vi.fn(async () => true);

    const result = await postWithDuplicateConfirm(post, confirm);
    expect(result).toEqual({ status: 'posted', value: { id: 10 } });
    expect(post).toHaveBeenCalledTimes(1);
    expect(post).toHaveBeenCalledWith(false);
    expect(confirm).not.toHaveBeenCalled();
  });

  it('retries with allowDuplicate=true only after confirmation on duplicate_supplier_invoice', async () => {
    const duplicateMessage =
      'leverandørfaktura 42 fra Leverandør AS er allerede registrert (bilag KJOP 2026-0001).';
    const post = vi
      .fn()
      .mockRejectedValueOnce(new ApiError(409, duplicateMessage, 'duplicate_supplier_invoice'))
      .mockResolvedValueOnce({ id: 22 });
    const confirm = vi.fn(async () => true);

    const result = await postWithDuplicateConfirm(post, confirm);
    expect(result).toEqual({ status: 'posted', value: { id: 22 } });
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(confirm).toHaveBeenCalledWith(duplicateMessage);
    expect(post).toHaveBeenCalledTimes(2);
    expect(post).toHaveBeenNthCalledWith(1, false);
    expect(post).toHaveBeenNthCalledWith(2, true);
  });

  it('returns cancelled without retrying when the user cancels the duplicate prompt', async () => {
    const post = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiError(409, 'Allerede registrert.', 'duplicate_supplier_invoice'),
      );
    const confirm = vi.fn(async () => false);

    const result = await postWithDuplicateConfirm(post, confirm);
    expect(result).toEqual({ status: 'cancelled' });
    expect(post).toHaveBeenCalledTimes(1);
    expect(post).toHaveBeenCalledWith(false);
    expect(confirm).toHaveBeenCalledTimes(1);
  });

  it('rethrows non-duplicate errors without prompting', async () => {
    const other = new ApiError(422, 'Ugyldig dato.', 'invalid_date');
    const post = vi.fn().mockRejectedValueOnce(other);
    const confirm = vi.fn(async () => true);

    await expect(postWithDuplicateConfirm(post, confirm)).rejects.toBe(other);
    expect(confirm).not.toHaveBeenCalled();
  });

  describe('confirmDuplicateSupplierInvoice DOM safety & lifecycle', () => {
    const dom = installFakeDom();

    it('marks backend detail with data-no-translate, confirms, and clears DOM on close', async () => {
      const promise = confirmDuplicateSupplierInvoice('Faktura <script> er allerede registrert.');
      const dlg = dom.dialog()!;
      expect(dlg.open).toBe(true);
      const notice = dlg.findAll((n) => n.className.includes('psd2-pay-notice'))[0]!;
      expect(notice.getAttribute('data-no-translate')).toBe('');
      expect(notice.textContent).toBe('Faktura <script> er allerede registrert.');

      const confirmBtn = dlg.findAll(
        (n) => n.tagName === 'BUTTON' && n.className.includes('btn-primary'),
      )[0]!;
      confirmBtn.click();

      await expect(promise).resolves.toBe(true);
      expect(dlg.open).toBe(false);
      expect(dlg.children).toHaveLength(0);
      expect(dlg.onclose).toBeNull();
      expect(dlg.onclick).toBeNull();
    });

    it('resolves false on cancel/close and settles a prior open dialog when invoked concurrently', async () => {
      const first = confirmDuplicateSupplierInvoice('Faktura 1');
      const dlg = dom.dialog()!;
      expect(dlg.open).toBe(true);

      // Opening a second dialog while the first is open must settle the first to false.
      const second = confirmDuplicateSupplierInvoice('Faktura 2');
      await expect(first).resolves.toBe(false);
      expect(dlg.open).toBe(true);

      // Clicking Cancel resolves the second dialog to false and clears DOM.
      const cancelBtn = dlg.findAll(
        (n) => n.tagName === 'BUTTON' && n.className === 'btn btn-ghost',
      )[0]!;
      cancelBtn.click();
      await expect(second).resolves.toBe(false);
      expect(dlg.children).toHaveLength(0);
    });
  });
});

