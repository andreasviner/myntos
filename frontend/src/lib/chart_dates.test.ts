import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ChartAxis } from './api';
import { axisSpan, dateLong, dateShort, monthLong, monthShort } from './chart_dates';

const axis = (kind: ChartAxis['kind'], ...labels: string[]): ChartAxis => ({ kind, labels });

function readEnglish(): void {
  vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
}

afterEach(() => vi.unstubAllGlobals());

describe('names under and around a chart', () => {
  it('are Norwegian by default', () => {
    expect([monthShort('2026-01'), monthLong('2026-03')]).toEqual(['jan.', 'mars 2026']);
    expect([dateShort('2026-10-05'), dateLong('2026-10-05')]).toEqual(['5. okt.', '5. oktober 2026']);
  });

  it('are English for someone who reads English', () => {
    readEnglish();
    expect([monthShort('2026-01'), monthLong('2026-03')]).toEqual(['Jan', 'March 2026']);
    expect([dateShort('2026-10-05'), dateLong('2026-10-05')]).toEqual(['5 Oct', '5 October 2026']);
  });

  it('leave a label that is not a date alone', () => {
    expect([monthShort('Husleie'), monthLong('2026-13'), dateLong('Annet')]).toEqual(['Husleie', '2026-13', 'Annet']);
  });
});

describe('what the axis covers', () => {
  it('names the year once when it is the same', () => {
    expect(axisSpan(axis('maned', '2026-01', '2026-02', '2026-03'))).toBe('januar til mars 2026');
    expect(axisSpan(axis('maned', '2025-11', '2026-03'))).toBe('november 2025 til mars 2026');
    expect(axisSpan(axis('dato', '2026-10-05', '2026-11-02'))).toBe('5. oktober til 2. november 2026');
  });

  it('is one name for one month or one day', () => {
    expect(axisSpan(axis('maned', '2026-03'))).toBe('mars 2026');
    expect(axisSpan(axis('dato', '2026-10-05'))).toBe('5. oktober 2026');
  });

  it('is nothing when the axis is not time, or empty', () => {
    expect(axisSpan(axis('maned'))).toBe('');
    expect(axisSpan({ kind: 'kategori', labels: ['Mat', 'Reise'] } as ChartAxis)).toBe('');
  });

  it('reads as English too', () => {
    readEnglish();
    expect(axisSpan(axis('maned', '2026-01', '2026-03'))).toBe('January to March 2026');
  });
});
