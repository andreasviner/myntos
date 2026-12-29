/**
 * Which import the page shows, and the words it uses about one.
 *
 * A person who leaves the page while the server reads their files comes back
 * to whatever the newest import is, so «which one is current» decides what
 * they find: the half-done one if there is one, never a finished one hiding it.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, WrongCompanyError } from './api/core';
import type { MvaPeriodRow, SaftArchive, SaftImport, SaftMoveReview } from './api';
import * as saftImportApi from './api/saft_import';
import {
  archiveLine,
  currentComparison,
  currentImport,
  defaultFiledOn,
  dumpExportFilename,
  excelExportFilename,
  fullExportFilename,
  isWorking,
  keepingDocuments,
  keptSummary,
  postLabel,
  postedSummary,
  saftExportFilename,
  section75Filename,
  skipReason,
  summary,
  termsToConfirm,
  yearsToClose,
} from './saftimport';
import { createImportPoller, isTerminalImportPollError } from './saftimport_poll';

function review(overrides: Partial<SaftMoveReview> = {}): SaftMoveReview {
  const year = (value: number, complete: boolean) => ({
    year: value,
    file_name: `${value}.zip`,
    software: 'Tripletex',
    start_date: `${value}-01-01`,
    end_date: complete ? `${value}-12-31` : `${value}-09-30`,
    complete,
    through: complete ? `${value}-12-31` : `${value}-09-30`,
    opened: true,
    vouchers: 300,
    lines: 900,
    first_date: `${value}-01-03`,
    last_date: `${value}-09-30`,
    already_imported: 0,
    later: 0,
    months: [],
  });
  return {
    kind: 'import',
    postable: true,
    vouchers: 600,
    first_year_before: 2026,
    first_year_after: 2025,
    years_opened: [2025],
    years: [year(2025, true), year(2026, false)],
    opening: { year: 2025, action: 'post', replaces: null, replaces_year: null, lines: 24, total: '1000.00' },
    accounts_to_add: [],
    parties_to_add: [],
    dimensions_to_add: [],
    findings: [],
    archives: [],
    ...overrides,
  };
}

function archive(overrides: Partial<SaftArchive> = {}): SaftArchive {
  return {
    file_name: 'fiken-komplett-gard.zip',
    documents: 1204,
    bytes: 512 * 1024 * 1024,
    folders: [{ name: 'Bilag', documents: 1204 }],
    skipped: [],
    skipped_count: 0,
    kept: null,
    already_kept: null,
    ...overrides,
  };
}

function job(id: number, overrides: Partial<SaftImport> = {}): SaftImport {
  return {
    company_id: 1,
    id,
    purpose: 'import',
    status: 'ready',
    til: null,
    created_at: '2026-10-13T10:00:00Z',
    updated_at: '2026-10-13T10:00:00Z',
    posted_at: null,
    step: null,
    done: 0,
    total: 1,
    running: false,
    files_kept: true,
    files: [],
    review: null,
    result: null,
    error: null,
    error_code: null,
    may_post: false,
    ...overrides,
  };
}

describe('the import on screen', () => {
  it('is the newest one not posted, ahead of a posted one', () => {
    const jobs = [job(3, { status: 'posted' }), job(2, { status: 'ready' }), job(1)];
    expect(currentImport(jobs)?.id).toBe(2);
  });

  it('is the newest posted one when every import is done', () => {
    expect(currentImport([job(5, { status: 'posted' }), job(4, { status: 'posted' })])?.id).toBe(5);
  });

  it('leaves comparisons to their own card', () => {
    const jobs = [job(7, { purpose: 'sammenligning' }), job(6, { status: 'posted' })];
    expect(currentImport(jobs)?.id).toBe(6);
    expect(currentComparison(jobs)?.id).toBe(7);
  });

  it('is polled while the server reads or posts it', () => {
    expect(isWorking(job(1, { status: 'reading' }))).toBe(true);
    expect(isWorking(job(1, { status: 'posting' }))).toBe(true);
    expect(isWorking(job(1, { status: 'failed' }))).toBe(false);
  });
});

describe('the words about a review', () => {
  it('names the number on the button, or the balance when there are no vouchers', () => {
    expect(postLabel(review())).toBe('Før 600 bilag');
    expect(postLabel(review({ vouchers: 0 }))).toBe('Før inngående balanse');
    expect(postLabel(review({ vouchers: 0, opening: null }))).toBe('Ingenting nytt å føre');
  });

  it('says where the books start when the files reach before them', () => {
    expect(summary(review())).toBe(
      'Filene fra Tripletex gir 600 nye bilag for 2025–2026. ' +
        'Regnskapet i Myntos starter da i 2025, ikke i 2026.',
    );
  });

  it('sums up what a post did', () => {
    expect(
      postedSummary(review({ accounts_to_add: [{} as never, {} as never] })),
    ).toBe(
      'Ført 600 bilag for 2025–2026. Inngående balanse er ført per 1. januar 2025. La til 2 kontoer.',
    );
  });

  it('points at the earlier years that are whole, and not the running one', () => {
    expect(yearsToClose(review())).toEqual([2025]);
  });
});

describe('the documents in an old program’s export', () => {
  it('are on the button when they are all that is left, the books being in Myntos', () => {
    const left = review({ postable: false, vouchers: 0, opening: null, archives: [archive()] });
    expect(postLabel(left)).toBe('Ta vare på 1\u00a0204 dokumenter');
    // With books to post, the button still says what is posted.
    expect(postLabel(review({ archives: [archive()] }))).toBe('Før 600 bilag');
  });

  it('are counted in the review, and what is not kept says why', () => {
    expect(archiveLine(archive())).toBe(
      '«fiken-komplett-gard.zip» har 1\u00a0204 dokumenter (512,0 MB) som tas vare på i Myntos.',
    );
    expect(skipReason('encrypted')).toBe('låst med passord');
    expect(skipReason('broken')).toBe('kunne ikke pakkes ut');
  });

  it('are summed up once kept, and not before', () => {
    expect(keptSummary([archive()])).toBeNull();
    expect(keptSummary([])).toBeNull();
    expect(keptSummary([archive({ kept: 1200, already_kept: 4, skipped_count: 1 })])).toBe(
      'Tok vare på 1\u00a0200 dokumenter fra eksporten. 4 dokumenter var tatt vare på fra før. ' +
        '1 fil i eksporten ble ikke tatt vare på.',
    );
  });

  it('are all a post of the documents alone says it did', () => {
    const alone = review({ postable: false, vouchers: 0, archives: [archive({ kept: 3, already_kept: 0 })] });
    expect(postedSummary(alone)).toBe('Tok vare på 3 dokumenter fra eksporten.');
  });

  it('summarizes voucher attachments and products for portable regnskap-dumps', () => {
    const dumpArchive = archive({
      file_name: 'kronel-dump-999888777.zip',
      documents: 3,
      bytes: 2 * 1024 * 1024,
      dump_source: 'kronel',
      voucher_attachments: 12,
      products_count: 4,
    });
    expect(archiveLine(dumpArchive)).toContain('12 bilagsvedlegg');
    expect(archiveLine(dumpArchive)).toContain('3 andre dokumenter');
    expect(archiveLine(dumpArchive)).toContain('4 produkter');
    expect(
      keptSummary([
        archive({
          file_name: 'kronel-dump-999888777.zip',
          dump_source: 'kronel',
          attached: 12,
          already_attached: 0,
          products_added: 4,
          kept: 3,
          already_kept: 0,
        }),
      ]),
    ).toBe('La 12 vedlegg rett på bilagene. La til 4 produkter. Tok vare på 3 dokumenter fra eksporten.');
  });

  it('are being kept once the books are posted, and only then has the bar a count', () => {
    expect(keepingDocuments(job(1, { status: 'posting' }))).toBe(false);
    expect(keepingDocuments(job(1, { status: 'posting', posted_at: '2026-10-27T10:00:00Z' }))).toBe(true);
    expect(keepingDocuments(job(1, { status: 'posted', posted_at: '2026-10-27T10:00:00Z' }))).toBe(false);
  });
});

describe('the VAT terms the old program filed', () => {
  function term(termin: number, overrides: Partial<MvaPeriodRow> = {}): MvaPeriodRow {
    return {
      year: 2025,
      termin,
      label: `${termin}. termin 2025`,
      name: '',
      start: '2025-01-01',
      end: '2025-02-28',
      deadline: '2025-04-10',
      is_over: true,
      fastsatt_merverdiavgift: '100.00',
      line_count: 1,
      status: null,
      filed_id: null,
      filed_fastsatt: null,
      changed_since_filed: false,
      unpaid: null,
      paid_by: null,
      is_overdue: true,
      filed_elsewhere: false,
      filed_elsewhere_amount: null,
      elsewhere_difference: null,
      elsewhere_proposal: null,
      ...overrides,
    };
  }

  it('asks about the terms that are over and not filed or marked', () => {
    const asked = termsToConfirm([
      term(1),
      term(2, { status: 'mottatt' }),
      term(3, { filed_elsewhere: true, status: 'annet_program' }),
      term(4, { is_over: false }),
      term(5, { status: 'validert' }),
    ]);
    expect(asked.map((t) => t.termin)).toEqual([1, 5]);
  });

  it('records the deadline once it has passed, and today before then', () => {
    expect(defaultFiledOn(term(1), '2026-10-15')).toBe('2025-04-10');
    expect(defaultFiledOn(term(1), '2025-03-20')).toBe('2025-03-20');
  });
});

describe('SAF-T import poller bounds, terminal errors, and company isolation', () => {
  const origWindow = globalThis.window;
  const origDocument = globalThis.document;

  beforeEach(() => {
    vi.useFakeTimers();
    (globalThis as { window?: unknown }).window = {
      setTimeout: globalThis.setTimeout.bind(globalThis),
      clearTimeout: globalThis.clearTimeout.bind(globalThis),
    };
    const listeners = new Map<string, Set<() => void>>();
    (globalThis as { document?: unknown }).document = {
      hidden: false,
      addEventListener: (name: string, fn: () => void) => {
        const set = listeners.get(name) ?? new Set();
        set.add(fn);
        listeners.set(name, set);
      },
      removeEventListener: (name: string, fn: () => void) => {
        listeners.get(name)?.delete(fn);
      },
      _emit: (name: string) => {
        for (const fn of listeners.get(name) ?? []) fn();
      },
    };
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
    (globalThis as { window?: unknown }).window = origWindow;
    (globalThis as { document?: unknown }).document = origDocument;
  });

  it('classifies auth, permission, 404, and tenant errors as terminal', () => {
    expect(isTerminalImportPollError(new ApiError(401, 'unauth', null))).toBe(true);
    expect(isTerminalImportPollError(new ApiError(403, 'forbidden', null))).toBe(true);
    expect(isTerminalImportPollError(new ApiError(404, 'missing', null))).toBe(true);
    expect(isTerminalImportPollError(new WrongCompanyError('wrong company', 1, 2))).toBe(true);
    expect(isTerminalImportPollError(new ApiError(503, 'unavailable', null))).toBe(false);
    expect(isTerminalImportPollError(new Error('network'))).toBe(false);
  });

  it('stops polling after maxPolls so a stuck job never keeps Neon awake', async () => {
    const stuckJob = job(10, { status: 'reading' });
    const spy = vi.spyOn(saftImportApi, 'getSaftImport').mockResolvedValue(stuckJob);
    const onStopped = vi.fn();
    const onUpdated = vi.fn();

    const poller = createImportPoller({
      baseIntervalMs: 100,
      maxPolls: 2,
      getCompanyId: () => 1,
      getImportJob: () => stuckJob,
      getCompareJob: () => null,
      getDocumentJob: () => null,
      onJobsUpdated: onUpdated,
      onError: vi.fn(),
      onStopped,
    });

    poller.schedule();
    await vi.advanceTimersByTimeAsync(100);
    await vi.advanceTimersByTimeAsync(100);
    await vi.advanceTimersByTimeAsync(100);
    await vi.advanceTimersByTimeAsync(500);

    expect(spy).toHaveBeenCalledTimes(2);
    expect(onStopped).toHaveBeenCalledTimes(1);
    poller.destroy();
  });

  it('stops immediately on terminal 403/401/WrongCompanyError without retrying', async () => {
    const workingJob = job(11, { status: 'posting' });
    const spy = vi
      .spyOn(saftImportApi, 'getSaftImport')
      .mockRejectedValue(new ApiError(403, 'Ingen tilgang', null));
    const onError = vi.fn();
    const onStopped = vi.fn();

    const poller = createImportPoller({
      baseIntervalMs: 100,
      getCompanyId: () => 1,
      getImportJob: () => workingJob,
      getCompareJob: () => null,
      getDocumentJob: () => null,
      onJobsUpdated: vi.fn(),
      onError,
      onStopped,
    });

    poller.schedule();
    await vi.advanceTimersByTimeAsync(100);
    await vi.advanceTimersByTimeAsync(5000);

    expect(spy).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onStopped).toHaveBeenCalledWith('Ingen tilgang');
    poller.destroy();
  });

  it('cancels and discards stale poll results when active company changes mid-flight', async () => {
    let activeCompanyId = 1;
    const workingJob = job(12, { status: 'reading' });
    let resolvePoll!: (value: SaftImport) => void;
    vi.spyOn(saftImportApi, 'getSaftImport').mockImplementation(
      () =>
        new Promise<SaftImport>((resolve) => {
          resolvePoll = resolve;
        }),
    );
    const onUpdated = vi.fn();

    const poller = createImportPoller({
      baseIntervalMs: 100,
      getCompanyId: () => activeCompanyId,
      getImportJob: () => workingJob,
      getCompareJob: () => null,
      getDocumentJob: () => null,
      onJobsUpdated: onUpdated,
      onError: vi.fn(),
      onStopped: vi.fn(),
    });

    poller.schedule();
    await vi.advanceTimersByTimeAsync(100);
    activeCompanyId = 2;
    resolvePoll(job(12, { status: 'ready' }));
    await Promise.resolve();
    await Promise.resolve();

    expect(onUpdated).not.toHaveBeenCalled();
    poller.destroy();
  });

  it('stops polling when maxDurationMs is exceeded', async () => {
    let clock = 1_000;
    const stuckJob = job(13, { status: 'reading' });
    const spy = vi.spyOn(saftImportApi, 'getSaftImport').mockResolvedValue(stuckJob);
    const onStopped = vi.fn();

    const poller = createImportPoller({
      baseIntervalMs: 100,
      maxPolls: 100,
      maxDurationMs: 500,
      now: () => clock,
      getCompanyId: () => 1,
      getImportJob: () => stuckJob,
      getCompareJob: () => null,
      getDocumentJob: () => null,
      onJobsUpdated: vi.fn(),
      onError: vi.fn(),
      onStopped,
    });

    poller.schedule();
    clock += 600;
    await vi.advanceTimersByTimeAsync(100);

    expect(spy).toHaveBeenCalledTimes(0);
    expect(onStopped).toHaveBeenCalledTimes(1);
    poller.destroy();
  });

  it('discards stale poll responses if the job was discarded or replaced mid-flight', async () => {
    let activeImport: SaftImport | null = job(20, { status: 'reading' });
    let resolvePoll!: (value: SaftImport) => void;
    vi.spyOn(saftImportApi, 'getSaftImport').mockImplementation(
      () =>
        new Promise<SaftImport>((resolve) => {
          resolvePoll = resolve;
        }),
    );
    const onUpdated = vi.fn();

    const poller = createImportPoller({
      baseIntervalMs: 100,
      getCompanyId: () => 1,
      getImportJob: () => activeImport,
      getCompareJob: () => null,
      getDocumentJob: () => null,
      onJobsUpdated: onUpdated,
      onError: vi.fn(),
      onStopped: vi.fn(),
    });

    poller.schedule();
    await vi.advanceTimersByTimeAsync(100);
    // User discards job 20 while GET /innlesing/20 is still in flight.
    activeImport = null;
    resolvePoll(job(20, { status: 'ready' }));
    await Promise.resolve();
    await Promise.resolve();

    expect(onUpdated).not.toHaveBeenCalled();
    poller.destroy();
  });
});

describe('SAF-T and export download filenames', () => {
  it('builds RF-1363 Oslo-time SAF-T filenames and sanitized export names', () => {
    const company = { id: 4, orgnr: '912 345 678' };
    const fixedDate = new Date('2026-06-15T12:30:45Z'); // CEST = UTC+2 -> 14:30:45
    expect(saftExportFilename(company, fixedDate)).toBe(
      'SAF-T Financial_912345678_20260615143045_1_1.xml',
    );
    expect(excelExportFilename(company, 2026)).toBe('regnskap_912345678_2026.xlsx');
    expect(dumpExportFilename(company, undefined, '2026-06-15')).toBe(
      'myntos-dump-912345678-20260615.zip',
    );
    expect(dumpExportFilename(company, 2025, '2026-06-15')).toBe(
      'myntos-dump-912345678-2025-20260615.zip',
    );
    expect(fullExportFilename(company, '2026-06-15')).toBe(
      'myntos-eksport-912345678-20260615.zip',
    );
    expect(section75Filename(company, 'pdf')).toBe('melding-paragraf-7-5-912345678.pdf');
    expect(section75Filename({ id: 4, orgnr: null }, 'txt')).toBe(
      'melding-paragraf-7-5-privat-4.txt',
    );
  });
});
