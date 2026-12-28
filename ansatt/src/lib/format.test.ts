import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  fmtDateNo,
  fmtDays,
  fmtHours,
  fmtNok,
  renderMarkdownFragment,
  safeFilenameSegment,
} from './format';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('ansattportal format helpers', () => {
  it('formats Norwegian dates, days, hours, and NOK without HTML double-escaping', () => {
    expect(fmtDateNo('2026-11-30')).toBe('30.11.2026');
    expect(fmtDateNo('A & B')).toBe('A & B');
    expect(fmtDays('12.5')).toBe('12,5');
    expect(fmtDays('25')).toBe('25');
    expect(fmtHours('37.5')).toBe('37,50');
    expect(fmtNok('1250.5')).toContain('1');
    expect(fmtNok('1250.5')).toContain('kr');
  });

  it('sanitizes download filename segments against path traversal and special characters', () => {
    expect(safeFilenameSegment('2026-05')).toBe('2026-05');
    expect(safeFilenameSegment('../../etc/passwd')).toBe('_.._etc_passwd');
    expect(safeFilenameSegment('...')).toBe('fil');
    expect(safeFilenameSegment(undefined, 'periode')).toBe('periode');
  });

  it('renders markdown into pure DOM nodes with XSS payloads kept strictly as text', () => {
    interface FakeNode {
      tag?: string;
      text?: string;
      textContent?: string;
      children: FakeNode[];
      appendChild: (node: FakeNode) => FakeNode;
    }
    const makeNode = (tag?: string): FakeNode => ({
      tag,
      children: [],
      appendChild(node: FakeNode) {
        this.children.push(node);
        return node;
      },
    });
    vi.stubGlobal('document', {
      createDocumentFragment: () => makeNode('#fragment'),
      createElement: (tag: string) => makeNode(tag),
      createTextNode: (text: string) => ({ text, children: [], appendChild: (n: FakeNode) => n }),
    });

    const frag = renderMarkdownFragment(
      'Hei **<img src=x onerror=alert(1)>** og `**literal**`\n- Punkt **en**\n- <a href="javascript:alert(1)">x</a>',
    ) as unknown as FakeNode;

    const tags: string[] = [];
    const texts: string[] = [];
    const walk = (n: FakeNode) => {
      if (n.tag) tags.push(n.tag);
      if (n.text !== undefined) texts.push(n.text);
      if (n.textContent !== undefined) texts.push(n.textContent);
      for (const c of n.children) walk(c);
    };
    walk(frag);

    expect(tags).toEqual(['#fragment', 'p', 'strong', 'code', 'ul', 'li', 'strong', 'li']);
    expect(texts).toContain('<img src=x onerror=alert(1)>');
    expect(texts).toContain('**literal**');
    expect(texts).toContain('<a href="javascript:alert(1)">x</a>');
  });
});
