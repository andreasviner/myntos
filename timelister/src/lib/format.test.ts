import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  addDaysIso,
  computeRangeSeconds,
  fmtDateNo,
  fmtDurationClock,
  fmtHours,
  fmtShortDateNo,
  fmtSignedHours,
  formatDuration,
  formatGridCellDuration,
  isValidIsoDate,
  parseDurationInput,
  renderMarkdownFragment,
  resolveDurationSeconds,
  safeFilenameSegment,
} from './format';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('timelister format helpers', () => {
  it('formats Norwegian hours and signed flexitime without negative zero', () => {
    expect(fmtHours('7.5')).toBe('7,50');
    expect(fmtHours(0)).toBe('0,00');
    expect(fmtHours('-0.00')).toBe('0,00');
    expect(fmtHours(-0.001)).toBe('0,00');
    expect(fmtSignedHours('1.25')).toBe('+1,25');
    expect(fmtSignedHours('-0.5')).toBe('-0,50');
    expect(fmtSignedHours('-0.001')).toBe('0,00');
  });

  it('parses H:MM and decimal durations cleanly with optional zero', () => {
    expect(parseDurationInput('1:20')).toEqual({
      ok: true,
      kind: 'hhmm',
      durationMinutes: 80,
      durationSeconds: 4800,
    });
    expect(parseDurationInput('0:45')).toEqual({
      ok: true,
      kind: 'hhmm',
      durationMinutes: 45,
      durationSeconds: 2700,
    });
    expect(parseDurationInput('7,5')).toEqual({
      ok: true,
      kind: 'decimal',
      hours: '7.50',
      durationSeconds: 27000,
    });
    expect(parseDurationInput('0', { allowZero: true })).toEqual({ ok: true, kind: 'zero' });
    expect(parseDurationInput('0:00', { allowZero: true })).toEqual({ ok: true, kind: 'zero' });
    expect(parseDurationInput('0:00')).toEqual({ ok: false, reason: 'range' });
    expect(parseDurationInput('1:60')).toEqual({ ok: false, reason: 'minutes_range' });
    expect(parseDurationInput('24:01')).toEqual({ ok: false, reason: 'range' });
    expect(parseDurationInput('-1:00')).toEqual({ ok: false, reason: 'format' });
  });

  it('formats exact durations in Norwegian and English and preserves H:MM in grid cells', () => {
    expect(formatDuration(4800, 'nb')).toBe('1 t 20 min');
    expect(formatDuration(4800, 'en')).toBe('1 h 20 min');
    expect(formatDuration(14400, 'nb')).toBe('4 t 00 min');
    expect(formatDuration(4788, 'nb')).toBe('1,33 t');
    expect(formatDuration(4788, 'en')).toBe('1.33 h');
    expect(formatGridCellDuration(4800)).toBe('1:20');
    expect(formatGridCellDuration(27000)).toBe('7,50');
    expect(formatGridCellDuration(10)).toBe('0,01');
    expect(formatGridCellDuration(0)).toBe('');
    expect(resolveDurationSeconds(4800, '1.33')).toBe(4800);
    expect(resolveDurationSeconds(undefined, '1.50')).toBe(5400);
  });

  it('computes exact net seconds from HH:MM range minus break and rejects NaN or invalid times', () => {
    expect(computeRangeSeconds('08:00', '16:00', 30)).toBe(27000);
    expect(computeRangeSeconds('08:00', '09:20', 0)).toBe(4800);
    expect(formatDuration(computeRangeSeconds('08:00', '09:20', 0)!, 'nb')).toBe('1 t 20 min');
    expect(computeRangeSeconds('16:00', '08:00', 0)).toBeNull();
    expect(computeRangeSeconds('08:00', '16:00', Number.NaN)).toBeNull();
    expect(computeRangeSeconds('08:00', '16:00', -10)).toBeNull();
    expect(computeRangeSeconds('25:00', '26:00', 0)).toBeNull();
    expect(computeRangeSeconds('08:99', '10:00', 0)).toBeNull();
  });

  it('validates ISO calendar dates and adds days in DST-safe UTC calendar math', () => {
    expect(isValidIsoDate('2026-05-04')).toBe(true);
    expect(isValidIsoDate('2024-02-29')).toBe(true);
    expect(isValidIsoDate('2026-02-29')).toBe(false);
    expect(isValidIsoDate('2026-02-31')).toBe(false);
    expect(isValidIsoDate('2026-99-99')).toBe(false);
    expect(isValidIsoDate('not-a-date')).toBe(false);
    expect(addDaysIso('2026-03-28', 7)).toBe('2026-04-04');
    expect(addDaysIso('2026-10-24', 7)).toBe('2026-10-31');
    expect(addDaysIso('2026-01-02', -7)).toBe('2025-12-26');
  });

  it('formats elapsed stopwatch seconds as HH:MM:SS', () => {
    expect(fmtDurationClock(0)).toBe('00:00:00');
    expect(fmtDurationClock(3665)).toBe('01:01:05');
  });

  it('returns plain non-ISO dates without double-escaping and sanitizes filename segments', () => {
    expect(fmtDateNo('A & B')).toBe('A & B');
    expect(fmtShortDateNo('A & B')).toBe('A & B');
    expect(safeFilenameSegment('2026-05-01')).toBe('2026-05-01');
    expect(safeFilenameSegment('../../evil')).toBe('_.._evil');
    expect(safeFilenameSegment('...', 'fra')).toBe('fra');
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
