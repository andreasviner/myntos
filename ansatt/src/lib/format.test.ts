import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ABSENCE_KIND_LABELS,
  ABSENCE_STATUS_LABELS,
  CLAIM_STATUS_LABELS,
  ROLE_LABELS,
  SHIFT_STATUS_LABELS,
  SWAP_STATUS_LABELS,
  badgeClassForAbsenceStatus,
  badgeClassForClaimStatus,
  badgeClassForShiftStatus,
  badgeClassForSwapStatus,
  fmtDateNo,
  fmtDays,
  fmtHours,
  fmtNok,
  localizeMapLabel,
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

  it('localizes status/role maps safely in NB and EN without prototype fallback', () => {
    const docEl = { dataset: { lang: 'nb' } };
    vi.stubGlobal('document', { documentElement: docEl });

    expect(localizeMapLabel(ROLE_LABELS, 'regnskapsforer')).toBe('Regnskapsfører');
    expect(localizeMapLabel(ABSENCE_STATUS_LABELS, 'sokt')).toBe('Søkt (venter på svar)');
    expect(localizeMapLabel(ROLE_LABELS, 'toString')).toBe('toString');

    docEl.dataset.lang = 'en';
    expect(localizeMapLabel(ROLE_LABELS, 'regnskapsforer')).toBe('Accountant');
    expect(localizeMapLabel(ROLE_LABELS, 'revisor')).toBe('Auditor');
    expect(localizeMapLabel(ABSENCE_STATUS_LABELS, 'sokt')).toBe('Requested (pending approval)');
    expect(localizeMapLabel(ABSENCE_STATUS_LABELS, 'kansellert')).toBe('Cancelled');
    expect(localizeMapLabel(ABSENCE_KIND_LABELS, 'sykemelding')).toBe('Doctor-certified sick leave');
    expect(localizeMapLabel(CLAIM_STATUS_LABELS, 'reversert')).toBe('Reversed');
    expect(localizeMapLabel(SHIFT_STATUS_LABELS, 'avlyst')).toBe('Cancelled');
    expect(localizeMapLabel(SWAP_STATUS_LABELS, 'venter')).toBe('Awaiting manager');
  });

  it('assigns semantic badge classes and normalizes -0 display values', () => {
    expect(badgeClassForShiftStatus('avlyst')).toBe('badge-err');
    expect(badgeClassForShiftStatus('bytte_onsket')).toBe('badge-warn');
    expect(badgeClassForShiftStatus('publisert')).toBe('badge-ok');
    expect(badgeClassForSwapStatus('venter')).toBe('badge-warn');
    expect(badgeClassForSwapStatus('godkjent')).toBe('badge-ok');
    expect(badgeClassForSwapStatus('avslatt')).toBe('badge-err');
    expect(badgeClassForAbsenceStatus('kansellert')).toBe('');
    expect(badgeClassForClaimStatus('reversert')).toBe('badge-err');

    const docEl = { dataset: { lang: 'en' } };
    vi.stubGlobal('document', { documentElement: docEl });
    expect(fmtNok('-0.00')).toBe('NOK 0.00');
    expect(fmtNok('-0.001')).toBe('NOK 0.00');
    expect(fmtNok('1 250,50')).toBe('NOK 1,250.50');
    expect(fmtHours('-0.001')).toBe('0.00');
    expect(fmtDays('-0.001')).toBe('0');
  });
});
