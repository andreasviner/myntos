import { createHash } from 'node:crypto';
import { afterEach, describe, expect, it } from 'vitest';
import type { DuplicateDocumentMatch } from './api';
import {
  duplicateRowConfirmMessage,
  duplicateVoucherSummary,
  duplicateWarningHeading,
  groupDuplicateFiles,
  isDuplicateWarningLine,
  sha256Hex,
} from './bilag-duplicates';
import { LANG_STORAGE_KEY } from './i18n';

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

function match(overrides: Partial<DuplicateDocumentMatch> = {}): DuplicateDocumentMatch {
  return {
    sha256: 'a'.repeat(64),
    attachment_id: 11,
    filename: 'faktura.pdf',
    uploaded_at: '2026-12-11T10:00:00Z',
    voucher_id: 42,
    voucher_no: '2026-0014',
    financial_year: 2026,
    occurred_on: '2026-12-11',
    description: 'Strømregning november',
    journal_id: 'BET',
    ...overrides,
  };
}

describe('sha256Hex', () => {
  it('computes lowercase 64-character SHA-256 hex matching Node crypto', async () => {
    const payload = 'hello myntos';
    const blob = new Blob([payload], { type: 'application/pdf' });
    const digest = await sha256Hex(blob);
    const expected = createHash('sha256').update(payload).digest('hex');
    expect(digest).toMatch(/^[0-9a-f]{64}$/);
    expect(digest).toBe(expected);
  });
});

describe('groupDuplicateFiles', () => {
  it('pairs matching chosen files by SHA-256 and deduplicates vouchers', () => {
    const f1 = new File(['a'], 'strom-kopi.pdf', { type: 'application/pdf' });
    const f2 = new File(['b'], 'ny.pdf', { type: 'application/pdf' });
    const digests = new Map<File, string | null>([
      [f1, 'a'.repeat(64)],
      [f2, 'b'.repeat(64)],
    ]);
    const groups = groupDuplicateFiles(
      [f1, f2],
      digests,
      [
        match({ voucher_id: 42, voucher_no: '2026-0014' }),
        match({ voucher_id: 42, voucher_no: '2026-0014', attachment_id: 12 }),
        match({ voucher_id: 39, voucher_no: '2026-0011', description: 'Tidligere' }),
      ],
    );
    expect(groups).toHaveLength(1);
    expect(groups[0]!.file).toBe(f1);
    expect(groups[0]!.filename).toBe('strom-kopi.pdf');
    expect(groups[0]!.matches.map((m) => m.voucher_id)).toEqual([42, 39]);
  });

  it('falls back to server matches when local hashing was unavailable', () => {
    const f1 = new File(['a'], 'faktura-ny.pdf', { type: 'application/pdf' });
    const digests = new Map<File, string | null>([[f1, null]]);
    const groups = groupDuplicateFiles([f1], digests, [match()]);
    expect(groups).toHaveLength(1);
    expect(groups[0]!.file).toBe(f1);
    expect(groups[0]!.filename).toBe('faktura-ny.pdf');
  });

  it('returns empty when no files are chosen', () => {
    expect(groupDuplicateFiles([], new Map(), [match()])).toEqual([]);
  });
});

describe('duplicate warning helpers', () => {
  afterEach(() => {
    delete (globalThis as unknown as { window?: unknown }).window;
  });

  it('detects backend duplicate warning sentences in both nb and en (prefixed and legacy)', () => {
    const m = match({ voucher_no: '2026-0014', journal_id: 'BET' });
    expect(
      isDuplicateWarningLine(
        '«faktura.pdf» er kanskje allerede lastet opp (bilag BET 2026-0014, 11.12.2026: Strøm).',
        [m],
      ),
    ).toBe(true);
    expect(
      isDuplicateWarningLine(
        '"faktura.pdf" may already have been uploaded (voucher BET 2026-0014, 2026-12-11: Power).',
        [m],
      ),
    ).toBe(true);
    expect(
      isDuplicateWarningLine(
        '«faktura.pdf» er kanskje allerede lastet opp (bilag 2026-0014, 11.12.2026: Strøm).',
        [m],
      ),
    ).toBe(true);
    expect(
      isDuplicateWarningLine(
        '"faktura.pdf" may already have been uploaded (voucher 2026-0014, 2026-12-11: Power).',
        [m],
      ),
    ).toBe(true);
    expect(isDuplicateWarningLine('Selskapet er ikke mva-registrert.', [m])).toBe(false);
  });

  it('formats Norwegian and English headings, summaries, and row confirmations', () => {
    const m = match();
    expect(duplicateWarningHeading(1)).toBe('Denne filen er kanskje allerede lastet opp');
    expect(duplicateWarningHeading(2)).toBe('Disse filene er kanskje allerede lastet opp');
    expect(duplicateVoucherSummary(m)).toContain('Bilag BET 2026-0014');
    expect(duplicateVoucherSummary(m)).toContain('Strømregning november');

    const nbConfirm = duplicateRowConfirmMessage([
      { file: null, filename: 'faktura.pdf', matches: [m] },
    ]);
    expect(nbConfirm).toContain('Denne filen er kanskje allerede lastet opp:');
    expect(nbConfirm).toContain('«faktura.pdf»');
    expect(nbConfirm).toContain('Vil du legge ved filen likevel?');

    mockLang('en');
    expect(duplicateWarningHeading(1)).toBe('This file may already have been uploaded');
    expect(duplicateWarningHeading(2)).toBe('These files may already have been uploaded');
    expect(duplicateVoucherSummary(m)).toContain('Voucher BET 2026-0014');
    const enConfirm = duplicateRowConfirmMessage([
      { file: null, filename: 'faktura.pdf', matches: [m] },
    ]);
    expect(enConfirm).toContain('This file may already have been uploaded:');
    expect(enConfirm).toContain('Do you want to attach the file anyway?');
  });
});
