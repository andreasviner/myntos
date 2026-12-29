import { afterEach, describe, expect, it, vi } from 'vitest';

const listMock = vi.fn();
const createMock = vi.fn();
const updateMock = vi.fn();
const deleteMock = vi.fn();

vi.mock('./api', () => ({
  listOperatorStatusIncidents: (...args: unknown[]) => listMock(...args),
  createOperatorStatusIncident: (...args: unknown[]) => createMock(...args),
  updateOperatorStatusIncident: (...args: unknown[]) => updateMock(...args),
  deleteOperatorStatusIncident: (...args: unknown[]) => deleteMock(...args),
}));

import { createDriftStatusIncidentsController } from './drift_status_incidents';

interface FakeNode {
  tagName: string;
  id: string;
  className: string;
  textContent: string;
  value: string;
  type: string;
  hidden: boolean;
  disabled: boolean;
  selected: boolean;
  checked: boolean;
  dataset: Record<string, string>;
  attributes: Record<string, string>;
  children: unknown[];
  append: (...nodes: unknown[]) => void;
  replaceChildren: (...nodes: unknown[]) => void;
  setAttribute: (k: string, v: string) => void;
  hasAttribute: (k: string) => boolean;
  addEventListener: (type: string, fn: (ev: unknown) => void) => void;
  dispatch: (type: string, ev?: unknown) => void;
  querySelectorAll: (sel: string) => FakeNode[];
  reset: () => void;
  focus: () => void;
}

function makeFakeEl(tag: string, init: Partial<FakeNode> = {}): FakeNode {
  const listeners = new Map<string, Array<(ev: unknown) => void>>();
  const node: FakeNode = {
    tagName: tag.toUpperCase(),
    id: '',
    className: '',
    textContent: '',
    value: '',
    type: '',
    hidden: false,
    disabled: false,
    selected: false,
    checked: false,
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
    hasAttribute: (k: string) => Object.prototype.hasOwnProperty.call(node.attributes, k),
    addEventListener: (type: string, fn: (ev: unknown) => void) => {
      const list = listeners.get(type) ?? [];
      list.push(fn);
      listeners.set(type, list);
    },
    dispatch: (type: string, ev: unknown = { preventDefault: () => {} }) => {
      for (const fn of listeners.get(type) ?? []) fn(ev);
    },
    querySelectorAll: () => [],
    reset: vi.fn(),
    focus: vi.fn(),
    ...init,
  };
  return node;
}

function setupDom() {
  const titleInput = makeFakeEl('input', { id: 'incident-title', value: 'Vedlikehold' });
  const bodyInput = makeFakeEl('textarea', { id: 'incident-body', value: 'Kort stopp kl 03.' });
  const statusSelect = makeFakeEl('select', { id: 'incident-status', value: 'scheduled' });
  const impactSelect = makeFakeEl('select', { id: 'incident-impact', value: 'maintenance' });
  const compCheckbox = makeFakeEl('input', { value: 'api', checked: true });
  const submitBtn = makeFakeEl('button', { id: 'incident-submit' });
  const form = makeFakeEl('form', {
    id: 'status-incident-form',
    querySelectorAll: () => [compCheckbox],
  });
  const statusEl = makeFakeEl('p', { id: 'status-incidents-status', hidden: true });
  const listEl = makeFakeEl('ul', { id: 'status-incidents-list' });
  const tallyEl = makeFakeEl('span', { id: 'status-incidents-tally' });
  const emptyEl = makeFakeEl('div', { id: 'status-incidents-empty', hidden: true });

  const bySelector: Record<string, FakeNode> = {
    '#status-incident-form': form,
    '#status-incidents-status': statusEl,
    '#status-incidents-list': listEl,
    '#status-incidents-tally': tallyEl,
    '#status-incidents-empty': emptyEl,
    '#incident-submit': submitBtn,
    '#incident-title': titleInput,
    '#incident-body': bodyInput,
    '#incident-status': statusSelect,
    '#incident-impact': impactSelect,
  };

  vi.stubGlobal('document', {
    documentElement: { dataset: {} },
    querySelector: (sel: string) => bySelector[sel] ?? null,
    createElement: (tag: string) => makeFakeEl(tag),
  });

  return { form, submitBtn, statusEl, listEl, titleInput, bodyInput };
}

afterEach(() => {
  listMock.mockReset();
  createMock.mockReset();
  updateMock.mockReset();
  deleteMock.mockReset();
  vi.unstubAllGlobals();
});

describe('createDriftStatusIncidentsController', () => {
  it('re-enables #incident-submit after publishing an incident triggers load()', async () => {
    const { form, submitBtn } = setupDom();
    createMock.mockResolvedValue({ id: 1 });
    listMock.mockResolvedValue([]);

    const controller = createDriftStatusIncidentsController({
      getKey: () => 'myntos_op_test',
      failed: vi.fn(),
    });
    controller.load();
    await new Promise((r) => setTimeout(r, 10));

    form.dispatch('submit', { preventDefault: vi.fn() });
    expect(submitBtn.disabled).toBe(true);
    await new Promise((r) => setTimeout(r, 10));

    expect(createMock).toHaveBeenCalledTimes(1);
    expect(listMock).toHaveBeenCalledTimes(2);
    expect(submitBtn.disabled).toBe(false);

    // Submitting a second notice works without locking/reloading the page.
    form.dispatch('submit', { preventDefault: vi.fn() });
    await new Promise((r) => setTimeout(r, 10));
    expect(createMock).toHaveBeenCalledTimes(2);
    expect(submitBtn.disabled).toBe(false);
  });

  it('drops stale submit completion when reset() locks the console mid-flight', async () => {
    const { form, submitBtn } = setupDom();
    let resolveCreate: ((value: unknown) => void) | null = null;
    createMock.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveCreate = resolve;
        }),
    );
    listMock.mockResolvedValue([]);

    let key: string | null = 'myntos_op_test';
    const controller = createDriftStatusIncidentsController({
      getKey: () => key,
      failed: vi.fn(),
    });

    form.dispatch('submit', { preventDefault: vi.fn() });
    expect(submitBtn.disabled).toBe(true);

    key = null;
    controller.reset();
    expect(submitBtn.disabled).toBe(false);

    resolveCreate!({ id: 2 });
    await new Promise((r) => setTimeout(r, 10));
    expect(listMock).not.toHaveBeenCalled();
    expect(submitBtn.disabled).toBe(false);
  });

  it('re-enables row status select even if the follow-up list reload fails', async () => {
    const { listEl } = setupDom();
    listMock
      .mockResolvedValueOnce([
        {
          id: 9,
          title: 'Bankforsinkelse',
          body: 'Undersøker.',
          status: 'investigating',
          impact: 'minor',
          affected_components: ['api'],
          started_at: '2026-12-20T10:00:00Z',
          resolved_at: null,
          updated_at: '2026-12-20T10:00:00Z',
          created_at: '2026-12-20T10:00:00Z',
        },
      ])
      .mockRejectedValueOnce(new Error('network'));
    updateMock.mockResolvedValue({});

    const controller = createDriftStatusIncidentsController({
      getKey: () => 'myntos_op_test',
      failed: vi.fn(),
    });
    controller.load();
    await new Promise((r) => setTimeout(r, 10));

    const findSelect = (node: unknown): FakeNode | null => {
      if (!node || typeof node !== 'object') return null;
      const el = node as FakeNode;
      if (el.tagName === 'SELECT') return el;
      for (const child of el.children ?? []) {
        const hit = findSelect(child);
        if (hit !== null) return hit;
      }
      return null;
    };

    const rowSelect = findSelect(listEl);
    expect(rowSelect).not.toBeNull();
    rowSelect!.value = 'resolved';
    rowSelect!.dispatch('change');
    await new Promise((r) => setTimeout(r, 10));

    expect(updateMock).toHaveBeenCalledWith('myntos_op_test', 9, { status: 'resolved' });
    expect(rowSelect!.disabled).toBe(false);
  });
});
