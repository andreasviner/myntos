import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  aarsregnskapDocumentFilename,
  aarsregnskapDocumentPath,
  aarsregnskapPdfFilename,
  aarsregnskapPdfPath,
  aarsregnskapReceiptToAutoPoll,
  aarsregnskapXmlFilename,
  aarsregnskapXmlPath,
  awaitingSignature,
  canResumeAarsregnskapSign,
  canResumeAarsregnskapStatus,
  computeDefaultAarsregnskapYear,
  documentTypeLabel,
  filingStatusLabel,
  filingStatusTone,
  findingActionForAarsregnskap,
  formatBoardMembersText,
  formatWholeKr,
  isAarsregnskapStatusFinal,
  parseBoardMembersText,
  parseWholeKrInput,
  submissionReadinessText,
  yearFromHash,
} from './aarsregnskap';
import {
  downloadAarsregnskapDocument,
  downloadAarsregnskapPdf,
  downloadAarsregnskapXml,
  normalizeNonNegativeDecimalOrPassThrough,
  parseIntNoteValue,
  wholeKrLabelFromString,
} from './aarsregnskap_form';
import { clearActiveCompany, setActiveCompany } from './tenant';

describe('formatWholeKr and parseWholeKrInput', () => {
  it('formats positive, negative, zero, and missing whole NOK amounts', () => {
    expect(formatWholeKr(0)).toBe('0');
    expect(formatWholeKr(125000)).toBe('125 000');
    expect(formatWholeKr(-45200)).toBe('-45 200');
    expect(formatWholeKr(null)).toBe('-');
    expect(formatWholeKr(Number.POSITIVE_INFINITY)).toBe('-');
    expect(formatWholeKr(Number.NEGATIVE_INFINITY)).toBe('-');
    expect(formatWholeKr(-0)).toBe('0');
  });

  it('parses Norwegian spaced integers, Unicode minus, normalizes -0, and refuses invalid strings', () => {
    expect(parseWholeKrInput('125 000')).toBe(125000);
    expect(parseWholeKrInput('-45 200')).toBe(-45200);
    expect(parseWholeKrInput('−45\u00a0200')).toBe(-45200);
    expect(parseWholeKrInput('+12 000')).toBe(12000);
    expect(Object.is(parseWholeKrInput('-0'), 0)).toBe(true);
    expect(parseWholeKrInput('')).toBeNull();
    expect(parseWholeKrInput('125.50')).toBeNull();
    expect(parseWholeKrInput('abc')).toBeNull();
  });

  it('parses note integers without silently coercing unreadable text to 0', () => {
    expect(parseIntNoteValue('')).toBe(0);
    expect(parseIntNoteValue('125 000')).toBe(125000);
    expect(parseIntNoteValue('45.000')).toBe(45000);
    expect(Object.is(parseIntNoteValue('-0'), 0)).toBe(true);
    expect(parseIntNoteValue('abc')).toBe('abc');
    expect(parseIntNoteValue('125,50')).toBe('125,50');

    expect(normalizeNonNegativeDecimalOrPassThrough('')).toBe('0');
    expect(normalizeNonNegativeDecimalOrPassThrough('-0,00')).toBe('0');
    expect(normalizeNonNegativeDecimalOrPassThrough('12 500,50')).toBe('12500.50');
    expect(normalizeNonNegativeDecimalOrPassThrough('abc')).toBe('abc');

    expect(wholeKrLabelFromString('125000.00')).toBe('125 000 kr');
    expect(wholeKrLabelFromString('+125000.00')).toBe('125 000 kr');
    expect(wholeKrLabelFromString('-0.00')).toBe('0 kr');
    expect(wholeKrLabelFromString('abc')).toBe('-');
    expect(wholeKrLabelFromString('99999999999999999.00')).toBe('99 999 999 999 999 999 kr');
  });
});

describe('status labels and workflow predicates', () => {
  it('maps filing statuses to bokmål labels and tones', () => {
    expect(filingStatusLabel('laast')).toContain('klar for signering');
    expect(filingStatusLabel('mottatt')).toBe('Mottatt med kvittering');
    expect(filingStatusTone('mottatt')).toBe('ok');
    expect(filingStatusTone('laast')).toBe('warn');
    expect(filingStatusTone('feilet')).toBe('err');
    expect(documentTypeLabel('kvittering_pdf')).toBe('Kvittering fra Altinn (PDF)');
  });

  it('identifies filings waiting for signature', () => {
    expect(awaitingSignature({ status: 'laast' })).toBe(true);
    expect(awaitingSignature({ status: 'klargjort' })).toBe(true);
    expect(awaitingSignature({ status: 'signert' })).toBe(false);
  });
});

describe('yearFromHash and board members parsing', () => {
  it('reads a valid four-digit year from the URL hash', () => {
    expect(yearFromHash('#2025', 2024)).toBe(2025);
    expect(yearFromHash('2026', 2024)).toBe(2026);
    expect(yearFromHash('#invalid', 2024)).toBe(2024);
  });

  it('round-trips board member lines', () => {
    const parsed = parseBoardMembersText('Kari Nordmann, Styreleder\nOla Hansen\n');
    expect(parsed).toEqual([
      { name: 'Kari Nordmann', role: 'Styreleder' },
      { name: 'Ola Hansen', role: 'Styremedlem' },
    ]);
    expect(formatBoardMembersText(parsed)).toBe(
      'Kari Nordmann, Styreleder\nOla Hansen, Styremedlem',
    );
  });
});

describe('submissionReadinessText', () => {
  const base = {
    submission_available: true,
    systembruker_available: true,
    systembruker_approved: false,
    id_porten_available: true,
    id_porten_logged_in: false,
    blocked: false,
  };

  it('explains unconfigured, blocked, systembruker, and ID-porten states clearly', () => {
    expect(submissionReadinessText({ ...base, submission_available: false })).toContain(
      'ikke satt opp',
    );
    expect(submissionReadinessText({ ...base, blocked: true })).toContain('Rett feilene');
    expect(submissionReadinessText({ ...base, systembruker_approved: true })).toContain(
      'Altinn-systembruker er godkjent',
    );
    expect(submissionReadinessText({ ...base, id_porten_logged_in: true })).toContain(
      'logget inn med ID-porten',
    );
    expect(submissionReadinessText(base)).toContain('innlogging skjer automatisk underveis');
  });
});

describe('årsregnskap receipt polling helpers', () => {
  it('recognizes final Altinn statuses and selects signed filings for auto-polling', () => {
    expect(isAarsregnskapStatusFinal('mottatt')).toBe(true);
    expect(isAarsregnskapStatusFinal('avvist')).toBe(true);
    expect(isAarsregnskapStatusFinal('feilet')).toBe(true);
    expect(isAarsregnskapStatusFinal('signert')).toBe(false);
    expect(isAarsregnskapStatusFinal('laast')).toBe(false);

    const signed = { id: 4, status: 'signert' as const, altinn_instance_id: '501/abc' };
    const received = { id: 5, status: 'mottatt' as const, altinn_instance_id: '501/def' };
    expect(
      aarsregnskapReceiptToAutoPoll(
        { submission_available: true, id_porten_logged_in: true, filings: [signed] },
        true,
      ),
    ).toEqual(signed);
    expect(
      aarsregnskapReceiptToAutoPoll(
        { submission_available: true, id_porten_logged_in: false, filings: [signed] },
        true,
      ),
    ).toBeNull();
    expect(
      aarsregnskapReceiptToAutoPoll(
        { submission_available: true, id_porten_logged_in: true, filings: [received, signed] },
        true,
      ),
    ).toBeNull();
    expect(
      aarsregnskapReceiptToAutoPoll(
        {
          submission_available: true,
          id_porten_logged_in: true,
          filings: [{ id: 6, status: 'signert', altinn_instance_id: null }],
        },
        true,
      ),
    ).toBeNull();
  });
});

describe('default year, finding actions, and fail-closed errand resume', () => {
  it('picks previous year when present, or current/first year for newly formed companies', () => {
    expect(
      computeDefaultAarsregnskapYear({ first_financial_year: 2024 }, [{ year: 2024 }, { year: 2025 }], 2026),
    ).toBe(2025);
    expect(
      computeDefaultAarsregnskapYear({ first_financial_year: 2026 }, [{ year: 2026 }], 2026),
    ).toBe(2026);
  });

  it('routes tomt_regnskap to previous-program import only when the year is missing', () => {
    expect(findingActionForAarsregnskap('tomt_regnskap', 2025, true)).toMatchObject({
      kind: 'link',
      href: '/tidligere-program/',
    });
    expect(findingActionForAarsregnskap('tomt_regnskap', 2025, false)).toMatchObject({
      kind: 'link',
      href: '/bilag/',
    });
    expect(findingActionForAarsregnskap('aar_ikke_avsluttet', 2025, false)).toMatchObject({
      kind: 'link',
      href: '/arsavslutning/#2025',
    });
  });

  it('fails closed on resumed ID-porten sign and status errands without write permission', () => {
    const overview = { submission_available: true, id_porten_available: true };
    const locked = { status: 'laast' as const, stale: false, altinn_instance_id: '501/abc' };
    expect(canResumeAarsregnskapSign(locked, overview, true, true)).toBe(true);
    expect(canResumeAarsregnskapSign(locked, overview, false, true)).toBe(false);
    expect(canResumeAarsregnskapSign({ ...locked, stale: true }, overview, true, true)).toBe(false);
    expect(canResumeAarsregnskapSign({ ...locked, stale: true }, overview, true, false)).toBe(true);
    expect(
      canResumeAarsregnskapSign(locked, { submission_available: false, id_porten_available: true }, true, true),
    ).toBe(false);

    expect(canResumeAarsregnskapStatus(locked, overview, true)).toBe(true);
    expect(canResumeAarsregnskapStatus(locked, overview, false)).toBe(false);
    expect(canResumeAarsregnskapStatus({ ...locked, status: 'mottatt' }, overview, true)).toBe(false);
  });
});

describe('årsregnskap requestBlob download paths, tenant wall, and MIME neutralization', () => {
  afterEach(() => {
    clearActiveCompany();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('builds safe relative paths and default filenames while rejecting malformed IDs', () => {
    expect(aarsregnskapPdfPath(12, 2025, 'aarsregnskap')).toBe(
      '/api/v1/companies/12/aarsregnskap/pdf?aar=2025&dokument=aarsregnskap',
    );
    expect(aarsregnskapXmlPath(12, 2025, 'hovedskjema')).toBe(
      '/api/v1/companies/12/aarsregnskap/xml?aar=2025&del=hovedskjema',
    );
    expect(aarsregnskapDocumentPath(12, 9, 'kvittering_pdf')).toBe(
      '/api/v1/companies/12/aarsregnskap/innsendinger/9/dokument?type=kvittering_pdf',
    );
    expect(() => aarsregnskapPdfPath(0, 2025, 'aarsregnskap')).toThrow();
    expect(() => aarsregnskapXmlPath(12, 1900, 'underskjema')).toThrow();
    expect(() => aarsregnskapDocumentPath(12, -1, 'hovedskjema')).toThrow();
    expect(() => aarsregnskapDocumentPath(12, 9, '   ')).toThrow();

    expect(aarsregnskapPdfFilename(2025, 'styreprotokoll')).toBe('styreprotokoll-2025.pdf');
    expect(aarsregnskapPdfFilename(2025, 'generalforsamling')).toBe(
      'generalforsamlingsprotokoll-2025.pdf',
    );
    expect(aarsregnskapXmlFilename(2025, 'underskjema')).toBe(
      'aarsregnskap-2025-selskapsregnskap.xml',
    );
    expect(aarsregnskapDocumentFilename(2025, 'signatur_json', '')).toBe(
      'aarsregnskap-2025-signatur_json.json',
    );
  });

  it('enforces active-company wall and neutralizes scriptable XML MIME types on download', async () => {
    setActiveCompany({ id: 12, name: 'Aktiv AS', verified: true } as Parameters<
      typeof setActiveCompany
    >[0]);
    const fetchMock = vi.fn(
      async () =>
        new Response('<xml/>', { status: 200, headers: { 'Content-Type': 'application/xml' } }),
    );
    vi.stubGlobal('fetch', fetchMock);

    const statusEl = {
      textContent: '',
      dataset: {} as Record<string, string>,
      hidden: true,
    } as unknown as HTMLElement;

    // Cross-company download must be refused by assertActiveCompany() before fetch().
    await downloadAarsregnskapPdf(99, 2025, 'aarsregnskap', null, statusEl);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(statusEl.textContent).toContain('annet selskap');

    // Same-company XML download passes through requestBlob() (coercing XML -> octet-stream)
    // and sanitizes any traversal/control characters from the filename.
    const createdBlobs: Blob[] = [];
    const anchorClicks: { download: string }[] = [];
    vi.stubGlobal('URL', {
      createObjectURL: vi.fn((blob: Blob) => {
        createdBlobs.push(blob);
        return 'blob:https://myntos.no/test';
      }),
      revokeObjectURL: vi.fn(),
    });
    vi.stubGlobal('document', {
      createElement: () => {
        const node = {
          href: '',
          download: '',
          rel: '',
          click() {
            anchorClicks.push({ download: node.download });
          },
          remove() {},
        };
        return node;
      },
      body: { append() {} },
    });

    await downloadAarsregnskapXml(12, 2025, 'hovedskjema', null, statusEl);
    await downloadAarsregnskapDocument(
      12,
      7,
      2025,
      { document_type: 'hovedskjema', filename: '../../evil\r\n.xml' },
      null,
      statusEl,
    );

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(createdBlobs.map((b) => b.type)).toEqual([
      'application/octet-stream',
      'application/octet-stream',
    ]);
    expect(anchorClicks.map((a) => a.download)).toEqual([
      'aarsregnskap-2025-hovedskjema.xml',
      '_.._evil.xml',
    ]);
  });
});
