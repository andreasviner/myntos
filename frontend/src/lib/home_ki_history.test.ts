import { afterEach, describe, expect, it, vi } from 'vitest';

import type { KiRouteDecision } from './api';
import {
  appendArchivedHomeTurn,
  buildHomeFollowupContext,
  clearHomeKiHistory,
  markArchivedInvoiceSuperseded,
  toInitialChatTurns,
  type HomeKiCompletedTurn,
} from './home_ki_history';

class FakeEl {
  tagName: string;
  className = '';
  textContent = '';
  title = '';
  hidden = true;
  open = false;
  dataset: Record<string, string> = {};
  attrs: Record<string, string> = {};
  children: FakeEl[] = [];
  parent: FakeEl | null = null;

  constructor(tagName: string) {
    this.tagName = tagName;
  }

  get childNodes(): FakeEl[] {
    return this.children;
  }

  setAttribute(name: string, value: string): void {
    this.attrs[name] = value;
  }

  append(...nodes: Array<FakeEl | string>): void {
    for (const node of nodes) {
      if (typeof node === 'string') {
        this.textContent += node;
      } else {
        if (node.parent !== null) {
          node.parent.children = node.parent.children.filter((c) => c !== node);
        }
        node.parent = this;
        this.children.push(node);
      }
    }
  }

  replaceChildren(...nodes: Array<FakeEl | string>): void {
    for (const child of this.children) child.parent = null;
    this.children = [];
    this.textContent = '';
    this.append(...nodes);
  }

  replaceWith(replacement: FakeEl): void {
    if (this.parent === null) return;
    const idx = this.parent.children.indexOf(this);
    if (idx < 0) return;
    replacement.parent = this.parent;
    this.parent.children.splice(idx, 1, replacement);
    this.parent = null;
  }

  querySelector(selector: string): FakeEl | null {
    for (const child of this.children) {
      if (
        (selector.startsWith('.') && child.className.split(' ').includes(selector.slice(1))) ||
        child.tagName.toLowerCase() === selector.toLowerCase()
      ) {
        return child;
      }
      const nested = child.querySelector(selector);
      if (nested !== null) return nested;
    }
    return null;
  }
}

function installFakeDom(lang: 'nb' | 'en' = 'nb'): void {
  vi.stubGlobal('document', {
    documentElement: { dataset: { lang } },
    createElement: (tag: string) => new FakeEl(tag),
    createElementNS: (_ns: string, tag: string) => new FakeEl(tag),
  });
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

function makeTurn(overrides: Partial<HomeKiCompletedTurn> = {}): HomeKiCompletedTurn {
  return {
    kind: 'inline',
    promptText: 'Hvilken månede hadde jeg mest inntekt i 2026?',
    answerText: 'Du hadde mest inntekt i november 2026, med 220 000,00 kr.',
    titleText: 'Svar',
    decision: makeDecision(),
    chosenLevel: 'free',
    resolvedLevel: 'free',
    thinkingText: null,
    proposals: [],
    ...overrides,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('home_ki_history', () => {
  it('archives user prompt and assistant answer without wiping previous turns or live cards', () => {
    installFakeDom('nb');
    const threadEl = new FakeEl('div');
    const historyEl = new FakeEl('div');
    const thinkingEl = new FakeEl('div');
    const details = new FakeEl('details');
    details.open = true;
    thinkingEl.append(details);
    const bodyEl = new FakeEl('div');
    bodyEl.hidden = false;
    const p = new FakeEl('p');
    p.textContent = 'Du hadde mest inntekt i november 2026, med 220 000,00 kr.';
    bodyEl.append(p);
    const proposalsEl = new FakeEl('div');
    proposalsEl.hidden = false;
    const liveCard = new FakeEl('div');
    liveCard.className = 'action-card-live';
    proposalsEl.append(liveCard);
    const noticesEl = new FakeEl('ul');
    noticesEl.hidden = true;

    const turn = makeTurn();
    appendArchivedHomeTurn(historyEl as unknown as HTMLElement, turn, {
      thinkingEl: thinkingEl as unknown as HTMLElement,
      bodyEl: bodyEl as unknown as HTMLElement,
      proposalsEl: proposalsEl as unknown as HTMLElement,
      noticesEl: noticesEl as unknown as HTMLUListElement,
    });

    expect(historyEl.hidden).toBe(false);
    expect(historyEl.children).toHaveLength(1);
    // Older thinking details collapse automatically; live action card DOM node moved intact.
    expect(details.open).toBe(false);
    expect(proposalsEl.children).toHaveLength(0);
    expect(historyEl.querySelector('.action-card-live')).toBe(liveCard);
    expect(historyEl.querySelector('.ki-home-prompt-bubble')?.textContent).toBe(
      'Hvilken månede hadde jeg mest inntekt i 2026?',
    );
    expect(historyEl.querySelector('.ki-home-answer-level')?.textContent).toBe('Lite');

    threadEl.dataset.multiTurn = 'true';
    threadEl.hidden = false;
    clearHomeKiHistory(threadEl as unknown as HTMLElement, historyEl as unknown as HTMLElement);
    expect(historyEl.children).toHaveLength(0);
    expect(historyEl.hidden).toBe(true);
    expect(threadEl.hidden).toBe(true);
    expect(threadEl.dataset.multiTurn).toBeUndefined();
  });

  it('replaces a superseded archived invoice card with a localized note', () => {
    installFakeDom('en');
    const historyEl = new FakeEl('div');
    const empty = new FakeEl('div');
    const proposalsEl = new FakeEl('div');
    proposalsEl.hidden = false;
    proposalsEl.append(new FakeEl('div'));
    const noticesEl = new FakeEl('ul');

    const turn = makeTurn({ kind: 'invoice', titleText: 'Invoice draft', invoiceDraftId: 7 });
    appendArchivedHomeTurn(historyEl as unknown as HTMLElement, turn, {
      thinkingEl: empty as unknown as HTMLElement,
      bodyEl: empty as unknown as HTMLElement,
      proposalsEl: proposalsEl as unknown as HTMLElement,
      noticesEl: noticesEl as unknown as HTMLUListElement,
    });
    markArchivedInvoiceSuperseded(turn);
    expect(historyEl.querySelector('.ki-home-answer-proposals')).toBeNull();
    expect(historyEl.querySelector('.ki-home-history-note')?.textContent).toBe(
      'The invoice draft was updated below.',
    );
  });

  it('builds single-turn and multi-turn follow-up contexts and initial_turns for /ki/ handoff', () => {
    expect(buildHomeFollowupContext([])).toBeNull();

    const first = makeTurn();
    const single = buildHomeFollowupContext([first]);
    expect(single).toEqual({
      previous_question: first.promptText,
      previous_answer: first.answerText,
    });

    const second = makeTurn({
      promptText: 'Hvor mange inntekter var det?',
      answerText: 'Det var 3 bokførte inntekter i november 2026.',
    });
    const multi = buildHomeFollowupContext([first, second]);
    expect(multi).toEqual({
      previous_question: second.promptText,
      previous_answer: second.answerText,
      history: [
        { question: first.promptText, answer: first.answerText },
        { question: second.promptText, answer: second.answerText },
      ],
    });

    const routeTurn = makeTurn({ kind: 'route' });
    const seeded = toInitialChatTurns([first, routeTurn, second]);
    expect(seeded).toHaveLength(2);
    expect(seeded.map((item) => item.user_content)).toEqual([first.promptText, second.promptText]);
  });

  it('forwards multi-turn history on streamRouteKiIntent and initial_turns on createKiChatThread', async () => {
    const store = new Map<string, string>([
      [
        'myntos.selectedCompany',
        JSON.stringify({
          id: 12,
          name: 'Test AS',
          org_number: '999999999',
          role: 'owner',
          entity_type: 'AS',
        }),
      ],
    ]);
    const localStorage = {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => {
        store.set(key, value);
      },
      removeItem: (key: string) => {
        store.delete(key);
      },
    };
    const sse = `event: ferdig\ndata: ${JSON.stringify(makeDecision({ prompt: 'Og oktober?', answer: 'Oktober hadde 10 000,00 kr.' }))}\n\n`;
    const threadDetail = {
      id: 42,
      company_id: 12,
      title: 'Inntekter',
      created_at: '2026-12-25T10:00:00Z',
      updated_at: '2026-12-25T10:00:00Z',
      messages: [],
    };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(sse, {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(threadDetail), {
          status: 201,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    vi.stubGlobal('window', { localStorage });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();
    const api = await import('./api');

    const history = [
      {
        question: 'Hvilken månede hadde jeg mest inntekt i 2026?',
        answer: 'Du hadde mest inntekt i november 2026.',
      },
      {
        question: 'Hvor mange inntekter var det?',
        answer: 'Det var 3 inntekter i november.',
      },
    ];
    await api.streamRouteKiIntent(12, 'Og oktober?', 'free', {}, undefined, {
      previous_question: history[1]!.question,
      previous_answer: history[1]!.answer,
      history,
    });
    const [, routeInit] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(routeInit.body))).toEqual({
      text: 'Og oktober?',
      level: 'free',
      previous_question: history[1]!.question,
      previous_answer: history[1]!.answer,
      history,
    });

    const initialTurns = toInitialChatTurns([
      makeTurn(),
      makeTurn({
        promptText: history[1]!.question,
        answerText: history[1]!.answer,
      }),
    ]);
    await api.createKiChatThread(12, { initial_turns: initialTurns });
    const [, threadInit] = fetchMock.mock.calls[1] as unknown as [string, RequestInit];
    expect(JSON.parse(String(threadInit.body))).toEqual({ initial_turns: initialTurns });
  });
});
