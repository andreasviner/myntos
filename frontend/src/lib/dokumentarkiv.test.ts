import { afterEach, describe, expect, it } from 'vitest';

import type { ArchiveDocument } from './api';
import {
  ARCHIVE_ACCEPT,
  documentKind,
  documentsButtonLabel,
  documentsFor,
  filingLabels,
  filterKey,
  isFiledUnder,
  matchesFilter,
  matchesSearch,
  newestFirst,
  replaceFiled,
  uploadedOn,
  uploaderCount,
} from './dokumentarkiv';
import { isoDate } from './format';
import { LANG_STORAGE_KEY } from './i18n';

function sampleDoc(overrides: Partial<ArchiveDocument> = {}): ArchiveDocument {
  return {
    id: 1,
    company_id: 10,
    title: 'Låneavtale aksjonærlån',
    filename: 'laneavtale.pdf',
    content_type: 'application/pdf',
    byte_size: 2048,
    sha256: 'a'.repeat(64),
    uploaded_at: '2026-03-01T10:00:00Z',
    uploaded_by_user_id: 7,
    uploaded_by_name: 'Kari Nordmann',
    party_id: null,
    party_name: null,
    loan_id: null,
    loan_name: null,
    contract_id: null,
    contract_title: null,
    ...overrides,
  };
}

function setEnglish(enabled: boolean): void {
  if (!enabled) {
    delete (globalThis as unknown as { window?: unknown }).window;
    return;
  }
  const store = new Map([[LANG_STORAGE_KEY, 'en']]);
  (globalThis as unknown as { window?: unknown }).window = {
    localStorage: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => store.set(k, v),
      removeItem: (k: string) => store.delete(k),
    },
  };
}

afterEach(() => {
  setEnglish(false);
});

describe('dokumentarkiv helpers', () => {
  it('lists accepted extensions for PDF, images and office files', () => {
    for (const ext of ['.pdf', '.png', '.jpg', '.heic', '.docx', '.xlsx', '.pptx', '.odt', '.ods']) {
      expect(ARCHIVE_ACCEPT).toContain(ext);
    }
  });

  it('names document formats in Norwegian and English', () => {
    expect(documentKind('application/pdf')).toBe('PDF');
    expect(
      documentKind('application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
    ).toBe('Word');
    expect(
      documentKind('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
    ).toBe('Excel');
    expect(
      documentKind('application/vnd.openxmlformats-officedocument.presentationml.presentation'),
    ).toBe('PowerPoint');
    expect(documentKind('application/vnd.oasis.opendocument.text')).toBe('Tekstdokument');
    expect(documentKind('application/vnd.oasis.opendocument.spreadsheet')).toBe('Regneark');
    expect(documentKind('image/webp')).toBe('Bilde');
    expect(documentKind('application/octet-stream')).toBe('Fil');

    setEnglish(true);
    expect(documentKind('application/vnd.oasis.opendocument.text')).toBe('Text document');
    expect(documentKind('application/vnd.oasis.opendocument.spreadsheet')).toBe('Spreadsheet');
    expect(documentKind('image/png')).toBe('Image');
    expect(documentKind('application/octet-stream')).toBe('File');
  });

  it('converts UTC upload instants to the Norwegian calendar day', () => {
    // 23:30 UTC on 28 Feb is 00:30 CET on 1 Mar in Europe/Oslo.
    expect(uploadedOn('2026-02-28T23:30:00Z')).toBe(isoDate('2026-03-01'));
    expect(uploadedOn('not-a-timestamp')).toBe('not-a-timestamp');
  });

  it('matches filings, filters documents, and replaces one filing slice in place', () => {
    const a = sampleDoc({ id: 1, loan_id: 5, uploaded_at: '2026-03-01T08:00:00Z' });
    const b = sampleDoc({ id: 2, loan_id: 5, party_id: 3, uploaded_at: '2026-03-02T08:00:00Z' });
    const c = sampleDoc({ id: 3, contract_id: 2, uploaded_at: '2026-03-03T08:00:00Z' });

    expect(isFiledUnder(a, { loan_id: 5 })).toBe(true);
    expect(isFiledUnder(a, { loan_id: 5, party_id: 3 })).toBe(false);
    expect(isFiledUnder(b, { loan_id: 5, party_id: 3 })).toBe(true);
    expect(isFiledUnder(c, { contract_id: 2 })).toBe(true);
    expect(isFiledUnder(c, { contract_id: 9 })).toBe(false);

    expect(documentsFor([a, b, c], { loan_id: 5 }).map((d) => d.id)).toEqual([1, 2]);

    const added = sampleDoc({ id: 4, loan_id: 5, uploaded_at: '2026-03-04T08:00:00Z' });
    const replaced = replaceFiled([a, b, c], { loan_id: 5 }, [added]);
    expect(replaced.map((d) => d.id)).toEqual([4, 3]);
  });

  it('builds filter keys and matches all, unfiled, linked, and unknown filter values', () => {
    expect(filterKey({ loan_id: 5 })).toBe('loan-5');
    expect(filterKey({ contract_id: 2 })).toBe('contract-2');
    expect(filterKey({ party_id: 3 })).toBe('party-3');
    expect(filterKey({})).toBe('');

    const unfiled = sampleDoc({ id: 1 });
    const onLoan = sampleDoc({ id: 2, loan_id: 5 });
    const onParty = sampleDoc({ id: 3, party_id: 3 });
    const onContract = sampleDoc({ id: 4, contract_id: 2 });

    expect(matchesFilter(unfiled, '')).toBe(true);
    expect(matchesFilter(unfiled, 'none')).toBe(true);
    expect(matchesFilter(onLoan, 'none')).toBe(false);
    expect(matchesFilter(onLoan, 'loan-5')).toBe(true);
    expect(matchesFilter(onLoan, 'loan-6')).toBe(false);
    expect(matchesFilter(onParty, 'party-3')).toBe(true);
    expect(matchesFilter(onContract, 'contract-2')).toBe(true);
    // An unknown or stale key hides nothing.
    expect(matchesFilter(unfiled, 'stale-key')).toBe(true);
    expect(matchesFilter(onLoan, 'unknown-99')).toBe(true);
  });

  it('sorts newest first and breaks timestamp ties by higher id', () => {
    const older = sampleDoc({ id: 10, uploaded_at: '2026-03-01T10:00:00Z' });
    const sameA = sampleDoc({ id: 2, uploaded_at: '2026-03-02T10:00:00Z' });
    const sameB = sampleDoc({ id: 9, uploaded_at: '2026-03-02T10:00:00Z' });
    expect([older, sameA, sameB].sort(newestFirst).map((d) => d.id)).toEqual([9, 2, 10]);
  });

  it('formats button labels and filing badges in Norwegian and English', () => {
    expect(documentsButtonLabel(0)).toBe('Dokumenter');
    expect(documentsButtonLabel(3)).toBe('Dokumenter (3)');

    const filed = sampleDoc({
      party_id: 3,
      party_name: 'Kunde AS',
      loan_id: 5,
      loan_name: 'Aksjonærlån',
      contract_id: 2,
      contract_title: 'Husleie',
    });
    expect(filingLabels(filed)).toEqual([
      { kind: 'party', label: 'Kunde AS' },
      { kind: 'loan', label: 'Lån: Aksjonærlån' },
      { kind: 'contract', label: 'Avtale: Husleie' },
    ]);
    expect(filingLabels(sampleDoc({ party_id: 3, party_name: null }))).toEqual([
      { kind: 'party', label: 'Kunde eller leverandør' },
    ]);

    setEnglish(true);
    expect(documentsButtonLabel(0)).toBe('Documents');
    expect(documentsButtonLabel(2)).toBe('Documents (2)');
    expect(filingLabels(filed)).toEqual([
      { kind: 'party', label: 'Kunde AS' },
      { kind: 'loan', label: 'Loan: Aksjonærlån' },
      { kind: 'contract', label: 'Contract: Husleie' },
    ]);
    expect(filingLabels(sampleDoc({ party_id: 3, party_name: null }))).toEqual([
      { kind: 'party', label: 'Customer or supplier' },
    ]);
  });

  it('counts distinct uploaders and treats null as one uploader', () => {
    expect(uploaderCount([])).toBe(0);
    expect(uploaderCount([sampleDoc({ uploaded_by_user_id: 7 })])).toBe(1);
    expect(
      uploaderCount([
        sampleDoc({ id: 1, uploaded_by_user_id: null }),
        sampleDoc({ id: 2, uploaded_by_user_id: null }),
      ]),
    ).toBe(1);
    expect(
      uploaderCount([
        sampleDoc({ id: 1, uploaded_by_user_id: 7 }),
        sampleDoc({ id: 2, uploaded_by_user_id: null }),
      ]),
    ).toBe(2);
    expect(
      uploaderCount([
        sampleDoc({ id: 1, uploaded_by_user_id: 7 }),
        sampleDoc({ id: 2, uploaded_by_user_id: 8 }),
      ]),
    ).toBe(2);
  });

  it('matches search case-insensitively across Norwegian letters æøå and linked names', () => {
    const doc = sampleDoc({
      title: 'Aksjonærlån Østfold Ås',
      filename: 'avtale_2026.pdf',
      party_name: 'Sørensen & Åkre AS',
      loan_name: 'Hovedlån',
      contract_title: 'Leieavtale Ås',
    });
    expect(matchesSearch(doc, '')).toBe(true);
    expect(matchesSearch(doc, '   ')).toBe(true);
    expect(matchesSearch(doc, 'AKSJONÆRLÅN')).toBe(true);
    expect(matchesSearch(doc, 'østfold')).toBe(true);
    expect(matchesSearch(doc, 'åkre')).toBe(true);
    expect(matchesSearch(doc, 'hovedlån')).toBe(true);
    expect(matchesSearch(doc, 'avtale_2026')).toBe(true);
    expect(matchesSearch(doc, 'finnes-ikke')).toBe(false);
  });
});
