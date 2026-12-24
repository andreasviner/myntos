import { afterEach, describe, expect, it } from 'vitest';
import type { DuplicateDocumentMatch } from './api';
import { LANG_STORAGE_KEY } from './i18n';
import {
  formatVoucherRef,
  isDuplicateVoucherWarningLine,
  voucherDuplicateHref,
  voucherDuplicateRowConfirmMessage,
  voucherDuplicateSummary,
} from './voucher-ref';

function mockLang(lang: 'nb' | 'en'): void {
  const store = new Map<string, string>([[LANG_STORAGE_KEY, lang]]);
  const localStorage: Storage = {
    get length() {
      return store.size;
    },
    clear() {
      store.clear();
    },
    getItem(key: string) {
      return store.get(key) ?? null;
    },
    key(index: number) {
      return [...store.keys()][index] ?? null;
    },
    removeItem(key: string) {
      store.delete(key);
    },
    setItem(key: string, value: string) {
      store.set(key, value);
    },
  };
  (globalThis as unknown as { window?: { localStorage: Storage } }).window = { localStorage };
}

function sampleMatch(overrides: Partial<DuplicateDocumentMatch> = {}): DuplicateDocumentMatch {
  return {
    sha256: 'b'.repeat(64),
    attachment_id: 7,
    filename: 'faktura.pdf',
    uploaded_at: '2026-04-10T10:00:00Z',
    voucher_id: 99,
    voucher_no: '2026-0004',
    financial_year: 2026,
    occurred_on: '2026-04-10',
    description: 'Strøm mars',
    journal_id: 'KJOP',
    ...overrides,
  };
}

describe('voucher-ref cross-journal helpers', () => {
  afterEach(() => {
    delete (globalThis as unknown as { window?: unknown }).window;
  });

  it('includes journal code in references, summaries, and deep links', () => {
    const m = sampleMatch();
    expect(formatVoucherRef(m)).toBe('KJOP 2026-0004');
    expect(voucherDuplicateSummary(m)).toContain('Bilag KJOP 2026-0004');
    expect(voucherDuplicateHref(m)).toBe('/bilag/?aar=2026&journal=KJOP&sok=2026-0004');

    mockLang('en');
    expect(voucherDuplicateSummary(m)).toContain('Voucher KJOP 2026-0004');
    const confirm = voucherDuplicateRowConfirmMessage([
      { file: null, filename: 'faktura.pdf', matches: [m] },
    ]);
    expect(confirm).toContain('Voucher KJOP 2026-0004');
  });

  it('matches both journal-prefixed and bare backend duplicate warnings', () => {
    const m = sampleMatch();
    expect(
      isDuplicateVoucherWarningLine(
        '«faktura.pdf» er kanskje allerede lastet opp (bilag KJOP 2026-0004, 10.04.2026: Strøm).',
        [m],
      ),
    ).toBe(true);
    expect(
      isDuplicateVoucherWarningLine(
        '"faktura.pdf" may already have been uploaded (voucher KJOP 2026-0004, 2026-04-10: Power).',
        [m],
      ),
    ).toBe(true);
    expect(
      isDuplicateVoucherWarningLine(
        '«faktura.pdf» er kanskje allerede lastet opp (bilag 2026-0004, 10.04.2026).',
        [m],
      ),
    ).toBe(true);
    expect(isDuplicateVoucherWarningLine('Urelatert advarsel', [m])).toBe(false);
  });
});
