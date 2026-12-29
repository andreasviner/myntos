import { afterEach, describe, expect, it, vi } from 'vitest';

const apiMocks = vi.hoisted(() => ({
  getKiChatThread: vi.fn(),
  compactKiChatThread: vi.fn(),
  createKiChatThread: vi.fn(),
  streamKiChatMessage: vi.fn(),
}));

const contextWarningHooks = vi.hoisted(() => ({
  lastOptions: null as { onCompact?: () => Promise<void> } | null,
}));

vi.mock('../api', () => ({
  ApiError: class ApiError extends Error {
    status: number;
    code: string | null;
    constructor(status: number, message: string, code: string | null) {
      super(message);
      this.status = status;
      this.code = code;
    }
  },
  compactKiChatThread: apiMocks.compactKiChatThread,
  createKiChatThread: apiMocks.createKiChatThread,
  getKiChatThread: apiMocks.getKiChatThread,
  streamKiChatMessage: apiMocks.streamKiChatMessage,
}));

vi.mock('../ki_context_warning', () => ({
  createKiContextWarning: (opts: { onCompact?: () => Promise<void> }) => {
    contextWarningHooks.lastOptions = opts;
    return {
      element: makeNode('div'),
      update: vi.fn(),
      rerender: vi.fn(),
      reset: vi.fn(),
      destroy: vi.fn(),
    };
  },
}));

vi.mock('../chat_cards/inline_batch_stack', () => ({
  renderChatActionGroup: () => makeNode('div'),
}));

vi.mock('../charts', () => ({
  renderChart: () => makeNode('figure'),
}));

vi.mock('../ki_chat_action_card', () => ({
  forwardRecurringPrefillFromChat: vi.fn(() => false),
}));

import type { Company, KiChatThreadDetail } from '../api';
import { mountConversation } from './conversation';

interface FakeNode {
  tagName: string;
  className: string;
  textContent: string;
  hidden: boolean;
  disabled: boolean;
  dataset: Record<string, string>;
  attributes: Record<string, string>;
  children: FakeNode[];
  readonly childElementCount: number;
  append: (...nodes: Array<FakeNode | string>) => void;
  replaceChildren: (...nodes: Array<FakeNode | string>) => void;
  setAttribute: (name: string, value: string) => void;
  removeAttribute: (name: string) => void;
  addEventListener: () => void;
  after: () => void;
  scrollIntoView: () => void;
  remove: () => void;
}

function makeNode(tag: string): FakeNode {
  const node: FakeNode = {
    tagName: tag.toUpperCase(),
    className: '',
    textContent: '',
    hidden: false,
    disabled: false,
    dataset: {},
    attributes: {},
    children: [],
    get childElementCount() {
      return node.children.length;
    },
    append(...nodes) {
      for (const child of nodes) {
        if (typeof child !== 'string') node.children.push(child);
      }
    },
    replaceChildren(...nodes) {
      node.children = [];
      node.append(...nodes);
    },
    setAttribute(name, value) {
      node.attributes[name] = value;
    },
    removeAttribute(name) {
      delete node.attributes[name];
    },
    addEventListener: () => undefined,
    after: () => undefined,
    scrollIntoView: () => undefined,
    remove: () => undefined,
  };
  return node;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const COMPANY = {
  id: 12,
  name: 'Test AS',
  orgnr: '999999999',
  verified: true,
  role: 'owner',
  permissions: ['ledger:write'],
} as unknown as Company;

function sampleThread(id: number, content: string): KiChatThreadDetail {
  return {
    id,
    title: `Tråd ${id}`,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-01T10:00:00Z',
    messages: [
      {
        id: id * 10,
        role: 'user',
        content,
        level: null,
        requested_level: null,
        notices: [],
        charts: [],
        created_at: '2026-12-01T10:00:00Z',
      },
    ],
    context_usage: null,
  };
}

function setupConversation() {
  vi.stubGlobal('document', {
    documentElement: { dataset: {} },
    createElement: (tag: string) => makeNode(tag),
    createElementNS: (_ns: string, tag: string) => makeNode(tag),
    createDocumentFragment: () => makeNode('#fragment'),
    createTextNode: (text: string) => ({ text }),
  });
  vi.stubGlobal('window', {
    matchMedia: () => ({ matches: true }),
  });
  vi.stubGlobal('URL', {
    createObjectURL: () => 'blob:test',
    revokeObjectURL: vi.fn(),
  });

  const list = makeNode('div');
  const send = makeNode('button');
  const error = makeNode('p');
  let draft = '';
  const composer = {
    get text() {
      return draft;
    },
    set(next: string) {
      draft = next;
    },
    sent: vi.fn(),
    answered: vi.fn(),
  };

  const conv = mountConversation({
    composer,
    send: send as unknown as HTMLButtonElement,
    sendLabel: () => 'Send',
    inputId: 'ki-chat',
    inputs: () => null,
    company: () => COMPANY,
    list: list as unknown as HTMLElement,
    error: error as unknown as HTMLElement,
  });

  return { conv, list, send, error, composer };
}

afterEach(() => {
  vi.clearAllMocks();
  vi.unstubAllGlobals();
  contextWarningHooks.lastOptions = null;
});

describe('mountConversation monotonic-gen and concurrency guards', () => {
  it('clears stale messages during open(), blocks ask() while loading, and drops superseded opens', async () => {
    const { conv, list, send } = setupConversation();

    // Load thread 1 first so list is populated.
    apiMocks.getKiChatThread.mockResolvedValueOnce(sampleThread(1, 'Melding i tråd 1'));
    expect(await conv.open(1)).toBe(true);
    expect(conv.threadId()).toBe(1);
    expect(list.childElementCount).toBe(1);

    // Start opening thread 2; stale thread 1 messages must clear immediately and ask() must block.
    const load2 = deferred<KiChatThreadDetail>();
    apiMocks.getKiChatThread.mockReturnValueOnce(load2.promise);
    const open2Promise = conv.open(2);

    expect(list.childElementCount).toBe(0);
    expect(send.disabled).toBe(true);

    // Attempting to send while thread 2 is loading must not create a new thread.
    await conv.ask('Skal blokkeres mens tråd åpnes');
    expect(apiMocks.createKiChatThread).not.toHaveBeenCalled();

    // Switching to thread 3 supersedes thread 2.
    const load3 = deferred<KiChatThreadDetail>();
    apiMocks.getKiChatThread.mockReturnValueOnce(load3.promise);
    const open3Promise = conv.open(3);

    load3.resolve(sampleThread(3, 'Melding i tråd 3'));
    expect(await open3Promise).toBe(true);
    expect(conv.threadId()).toBe(3);
    expect(list.childElementCount).toBe(1);
    expect(send.disabled).toBe(false);

    // Late resolution of thread 2 must be ignored.
    load2.resolve(sampleThread(2, 'Foreldet tråd 2'));
    expect(await open2Promise).toBe(false);
    expect(conv.threadId()).toBe(3);
    expect(list.childElementCount).toBe(1);
  });

  it('marks conversation busy while compacting so ask() cannot race compaction', async () => {
    const { conv, list, send } = setupConversation();

    apiMocks.getKiChatThread.mockResolvedValueOnce(sampleThread(7, 'Lang samtale'));
    expect(await conv.open(7)).toBe(true);

    const compactReq = deferred<{ summary: string; context_usage: null }>();
    apiMocks.compactKiChatThread.mockReturnValueOnce(compactReq.promise);

    const compactPromise = contextWarningHooks.lastOptions?.onCompact?.();
    expect(conv.isBusy()).toBe(true);
    expect(send.disabled).toBe(true);

    // Sending a message while compaction is running must be ignored.
    await conv.ask('Samtidig melding');
    expect(apiMocks.streamKiChatMessage).not.toHaveBeenCalled();

    compactReq.resolve({ summary: 'Oppsummert kontekst', context_usage: null });
    await compactPromise;

    expect(conv.isBusy()).toBe(false);
    expect(send.disabled).toBe(false);
    expect(list.childElementCount).toBe(2);
  });
});
