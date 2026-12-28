import { afterEach, describe, expect, it, vi } from 'vitest';

import type { KiChatAttachmentSummary } from './api';
import { clearHomeKiPrompt, showHomeKiPrompt } from './home_ki_prompt';

class FakeEl {
  tagName: string;
  className = '';
  textContent = '';
  title = '';
  hidden = true;
  attrs: Record<string, string> = {};
  children: FakeEl[] = [];

  constructor(tagName: string) {
    this.tagName = tagName;
  }

  setAttribute(name: string, value: string): void {
    this.attrs[name] = value;
  }

  append(...nodes: Array<FakeEl | string>): void {
    for (const node of nodes) {
      if (typeof node === 'string') {
        this.textContent += node;
      } else {
        this.children.push(node);
      }
    }
  }

  replaceChildren(...nodes: Array<FakeEl | string>): void {
    this.children = [];
    this.textContent = '';
    this.append(...nodes);
  }
}

function installFakeDom(lang: 'nb' | 'en' = 'nb'): void {
  vi.stubGlobal('document', {
    documentElement: { dataset: { lang } },
    createElement: (tag: string) => new FakeEl(tag),
    createElementNS: (_ns: string, tag: string) => new FakeEl(tag),
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('home_ki_prompt', () => {
  it('renders the user question as plain text inside a visible bubble and clears cleanly', () => {
    installFakeDom('nb');
    const container = new FakeEl('div');

    showHomeKiPrompt(container as unknown as HTMLElement, '  Hvilken måned tjente vi mest i 2026?  ');

    expect(container.hidden).toBe(false);
    expect(container.children).toHaveLength(1);
    const article = container.children[0]!;
    expect(article.tagName).toBe('article');
    expect(article.className).toBe('ki-home-prompt-msg');
    expect(article.attrs['aria-label']).toBe('Spørsmålet ditt');
    expect(article.children).toHaveLength(1);
    const bubble = article.children[0]!;
    expect(bubble.className).toBe('ki-home-prompt-bubble');
    expect(bubble.textContent).toBe('Hvilken måned tjente vi mest i 2026?');
    expect(bubble.children).toHaveLength(0);

    clearHomeKiPrompt(container as unknown as HTMLElement);
    expect(container.hidden).toBe(true);
    expect(container.children).toHaveLength(0);
  });

  it('keeps HTML and markdown payloads as plain text and localizes aria-label for English', () => {
    installFakeDom('en');
    const container = new FakeEl('div');
    const payload = '<img src=x onerror=alert(1)> og [lenke](javascript:alert(1))';

    showHomeKiPrompt(container as unknown as HTMLElement, payload);

    const article = container.children[0]!;
    expect(article.attrs['aria-label']).toBe('Your question');
    const bubble = article.children[0]!;
    expect(bubble.textContent).toBe(payload);
    expect(bubble.children).toHaveLength(0);
  });

  it('renders attachment pills alongside the user question and supports attachment-only turns', () => {
    installFakeDom('nb');
    const container = new FakeEl('div');
    const attachments: KiChatAttachmentSummary[] = [
      {
        filename: 'faktura-2026.pdf',
        content_type: 'application/pdf',
        page_count: 2,
        char_count: 1400,
        truncated: false,
      },
    ];

    showHomeKiPrompt(container as unknown as HTMLElement, 'Hva står i denne?', attachments);
    const withText = container.children[0]!;
    expect(withText.children.map((c) => c.className)).toEqual([
      'ki-msg-attachments',
      'ki-home-prompt-bubble',
    ]);
    expect(withText.children[1]!.textContent).toBe('Hva står i denne?');

    showHomeKiPrompt(container as unknown as HTMLElement, '   ', attachments);
    const attachmentsOnly = container.children[0]!;
    expect(attachmentsOnly.children.map((c) => c.className)).toEqual(['ki-msg-attachments']);
    expect(container.hidden).toBe(false);
  });

  it('hides the container when both text and attachments are empty', () => {
    installFakeDom('nb');
    const container = new FakeEl('div');
    showHomeKiPrompt(container as unknown as HTMLElement, 'Spørsmål');
    expect(container.hidden).toBe(false);

    showHomeKiPrompt(container as unknown as HTMLElement, '   ', []);
    expect(container.hidden).toBe(true);
    expect(container.children).toHaveLength(0);
  });
});
