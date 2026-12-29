import { afterEach, describe, expect, it, vi } from 'vitest';

import { createDriftScreenshotRegistry } from './drift_feedback_screenshot';

import {
  activityRows,
  bugReportsResolutionSummary,
  buildCompaniesOverTimeChart,
  cancelingLabel,
  companiesGrowthSummary,
  companiesNote,
  confirmedRateLabel,
  defaultThankYouMessage,
  earlierFeedbackButtonLabel,
  ehfReceivedNote,
  ehfSentNote,
  errorSourceLabel,
  errorsResolutionSummary,
  FEEDBACK_MAIL_SENDER,
  feedbackMailButtonLabel,
  feedbackMailHint,
  feedbackMailSentLabel,
  feedbackTallyLabel,
  forgetKey,
  formatCount,
  formatResolveDuration,
  frameLine,
  invoicesNote,
  isFrontendError,
  isSettledFeedback,
  journalCommand,
  keepKey,
  keyProblem,
  kiAnalysisRows,
  kiFailuresSummary,
  kiOutcomeLabel,
  kiPaginationSummary,
  kiQuestionsSummary,
  kiSurfaceLabel,
  kiTriageStatusLabel,
  kiTriageStatusTone,
  kiWindowKinds,
  kiWindowRows,
  kiWindowStatuses,
  loginMethodRows,
  loginMethodsMultiNote,
  loginMethodsSummary,
  loginMethodTotalRow,
  matchesErrorSource,
  openBankingRows,
  openBankingSummary,
  ownFrame,
  paidTiersSummary,
  sharePercent,
  sendsMailOnStatusChange,
  shortType,
  sliceCompanyHistory,
  splitFeedbackByDone,
  storedKey,
  tierCountLabel,
  timesLabel,
  visibleLoginMethods,
} from './drift';

class MemoryStorage implements Storage {
  private items = new Map<string, string>();
  get length(): number {
    return this.items.size;
  }
  clear(): void {
    this.items.clear();
  }
  getItem(key: string): string | null {
    return this.items.get(key) ?? null;
  }
  key(index: number): string | null {
    return [...this.items.keys()][index] ?? null;
  }
  removeItem(key: string): void {
    this.items.delete(key);
  }
  setItem(key: string, value: string): void {
    this.items.set(key, value);
  }
}

const KEY = 'myntos_op_' + 'a'.repeat(43);
const DIGEST = 'ab'.repeat(32);

describe('the operator key', () => {
  it('is kept for the tab and forgotten on «Lås»', () => {
    const storage = new MemoryStorage();
    expect(storedKey(storage)).toBeNull();
    keepKey(KEY, storage);
    expect(storedKey(storage)).toBe(KEY);
    forgetKey(storage);
    expect(storedKey(storage)).toBeNull();
  });

  it('survives storage that refuses to be used', () => {
    const refusing = new MemoryStorage();
    refusing.getItem = () => {
      throw new Error('SecurityError');
    };
    refusing.setItem = () => {
      throw new Error('QuotaExceededError');
    };
    expect(() => keepKey(KEY, refusing)).not.toThrow();
    expect(storedKey(refusing)).toBeNull();
    expect(storedKey(null)).toBeNull();
  });

  it('is told apart from the digest in .env before anything is sent', () => {
    expect(keyProblem(KEY)).toBeNull();
    expect(keyProblem(`  ${KEY}\n`)).toBeNull();
    expect(keyProblem(DIGEST)).toBe('digest');
    expect(keyProblem(DIGEST.toUpperCase())).toBe('digest');
    expect(keyProblem('')).toBe('empty');
    expect(keyProblem('myntos_ak_something')).toBe('not-a-key');
  });
});

describe('a recorded failure', () => {
  const frames = [
    { file: 'starlette/routing.py', line: 74, function: 'app', code: 'await func()' },
    { file: 'myntos/saft/jobs.py', line: 610, function: 'read', code: 'raise ImportFailed()' },
    { file: 'sqlalchemy/engine/base.py', line: 1967, function: 'execute', code: null },
  ];

  it('is named by its type without the module', () => {
    expect(shortType('myntos.saft.jobs.ImportFailed')).toBe('ImportFailed');
    expect(shortType('KeyError')).toBe('KeyError');
    expect(shortType(null)).toBe('Logget uten unntak');
  });

  it('points at the innermost line of Myntos’s own code', () => {
    const own = ownFrame(frames);
    expect(own?.file).toBe('myntos/saft/jobs.py');
    expect(frameLine(own!)).toBe('myntos/saft/jobs.py:610 i read');
    expect(ownFrame(frames.filter((frame) => !frame.file.startsWith('myntos/')))?.function).toBe(
      'execute',
    );
    expect(ownFrame([])).toBeNull();
  });

  it('says how often without a stress accent', () => {
    expect(timesLabel(1)).toBe('1 gang');
    expect(timesLabel(3)).toBe('3 ganger');
  });

  it('gives the journal window around the latest occurrence, in UTC', () => {
    expect(journalCommand({ last_seen_at: '2026-10-28T19:47:30+00:00' })).toBe(
      'journalctl -u myntos-backend --since "2026-10-28 19:46 UTC" --until "2026-10-28 19:49 UTC"',
    );
    expect(journalCommand({ last_seen_at: 'not-a-timestamp' })).toBe(
      'journalctl -u myntos-backend',
    );
  });

  it('distinguishes frontend browser and mobile errors from server errors and recognises Astro frames', () => {
    const serverEntry = { logger: 'myntos.api.errors' };
    const webEntry = { logger: 'myntos.frontend.web' };
    const timeEntry = { logger: 'myntos.frontend.timelister' };
    const ansattEntry = { logger: 'myntos.frontend.ansatt' };
    const mobileEntry = { logger: 'myntos.frontend.mobile' };

    expect(isFrontendError(serverEntry)).toBe(false);
    expect(isFrontendError(webEntry)).toBe(true);
    expect(isFrontendError(mobileEntry)).toBe(true);
    expect(errorSourceLabel(serverEntry)).toBe('Server');
    expect(errorSourceLabel(webEntry)).toBe('Nettleser (myntos.no)');
    expect(errorSourceLabel(timeEntry)).toBe('Nettleser (timelister)');
    expect(errorSourceLabel(ansattEntry)).toBe('Nettleser (ansatt)');
    expect(errorSourceLabel(mobileEntry)).toBe('Mobilapp');
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    expect(errorSourceLabel(mobileEntry)).toBe('Mobile app');
    vi.unstubAllGlobals();

    expect(matchesErrorSource(serverEntry, 'all')).toBe(true);
    expect(matchesErrorSource(serverEntry, 'server')).toBe(true);
    expect(matchesErrorSource(serverEntry, 'client')).toBe(false);
    expect(matchesErrorSource(webEntry, 'client')).toBe(true);
    expect(matchesErrorSource(webEntry, 'server')).toBe(false);

    const browserFrames = [
      { file: '/_astro/faktura.CPaoaM5R.js', line: 42, function: 'render', code: null },
      { file: 'vendor/chunk.js', line: 10, function: 'call', code: null },
    ];
    expect(ownFrame(browserFrames)?.file).toBe('/_astro/faktura.CPaoaM5R.js');
  });
});

describe('deployment statistics formatting', () => {
  it('computes rounded percentage shares safely when empty', () => {
    expect(sharePercent(0, 0)).toBe(0);
    expect(sharePercent(1, 4)).toBe(25);
    expect(sharePercent(2, 3)).toBe(67);
    expect(formatCount(0)).toBe('0');
  });

  it('summarises companies and omits closed count when zero', () => {
    expect(
      companiesNote({ active: 5, verified: 2, with_books: 3, closed: 0, users: 1 }),
    ).toBe('2 bekreftet · 3 med føringer · 1 bruker');
    expect(
      companiesNote({ active: 5, verified: 2, with_books: 3, closed: 2, users: 6 }),
    ).toBe('2 bekreftet · 3 med føringer · 6 brukere · 2 stengt');
  });

  it('summarises invoices with singular and plural kreditnota', () => {
    expect(
      invoicesNote({ issued: 10, credit_notes: 1, drafts: 2, issued_last_30_days: 4 }),
    ).toBe('4 siste 30 dager · 1 kreditnota · 2 utkast');
    expect(
      invoicesNote({ issued: 10, credit_notes: 3, drafts: 0, issued_last_30_days: 0 }),
    ).toBe('0 siste 30 dager · 3 kreditnotaer · 0 utkast');
  });

  it('summarises EHF sent and received, surfacing pending and failed only when non-zero', () => {
    expect(
      ehfSentNote({
        sent: 10,
        delivered: 10,
        pending: 0,
        failed: 0,
        sent_last_30_days: 3,
        received: 2,
        companies_sending: 1,
        companies_receiving: 1,
      }),
    ).toBe('10 levert · 3 siste 30 dager');
    expect(
      ehfSentNote({
        sent: 12,
        delivered: 10,
        pending: 2,
        failed: 1,
        sent_last_30_days: 5,
        received: 2,
        companies_sending: 4,
        companies_receiving: 2,
      }),
    ).toBe('10 levert · 5 siste 30 dager · 2 venter · 1 feilet');
    expect(
      ehfReceivedNote({
        sent: 0,
        delivered: 0,
        pending: 0,
        failed: 0,
        sent_last_30_days: 0,
        received: 2,
        companies_sending: 1,
        companies_receiving: 0,
      }),
    ).toBe('1 selskap sender · 0 mottar i ELMA');
  });

  it('summarises paid tiers and canceling badges', () => {
    const tiers = [
      { code: 'free', name: 'Gratis', companies: 8, canceling: 0 },
      { code: 'start', name: 'KI Start', companies: 1, canceling: 0 },
      { code: 'pro', name: 'KI Pro', companies: 1, canceling: 1 },
    ];
    expect(paidTiersSummary(tiers, 10)).toBe('2 betalte (20 %)');
    expect(
      paidTiersSummary(
        [
          { code: 'free', name: 'Gratis', companies: 4, canceling: 0 },
          { code: 'start', name: 'KI Start', companies: 1, canceling: 0 },
        ],
        5,
      ),
    ).toBe('1 betalt (20 %)');
    expect(paidTiersSummary([{ code: 'free', name: 'Gratis', companies: 4, canceling: 0 }], 4)).toBe(
      'Ingen betalte',
    );
    expect(tierCountLabel(tiers[0]!, 10)).toBe('8 (80 %)');
    expect(tierCountLabel(tiers[0]!, 0)).toBe('8');
    expect(cancelingLabel(0)).toBeNull();
    expect(cancelingLabel(2)).toBe('2 sagt opp');
  });

  it('builds the six bookkeeping and filing rows', () => {
    const rows = activityRows({
      vouchers: 12,
      bilag: 8,
      mva_filings: 2,
      skattemelding_filings: 1,
      aksjonaer_filings: 1,
      aarsregnskap_filings: 0,
    });
    expect(rows).toHaveLength(6);
    expect(rows[0]).toEqual({ label: 'Førte bilag', value: '12' });
    expect(rows[5]).toEqual({ label: 'Årsregnskap levert', value: '0' });
  });

  it('formats KI analysis rolling windows, tokens, dropped paragraphs and failure codes', () => {
    const emptyWindow = {
      total: 0,
      by_kind: { merking: 0, dyp: 0, revisor: 0, rydding: 0, lesing: 0 },
      by_status: { done: 0, failed: 0, cancelled: 0, running: 0, queued: 0 },
      tokens_total: 0,
      tokens_charged: 0,
    };
    const activeWindow = {
      total: 8,
      by_kind: { merking: 2, dyp: 1, revisor: 1, rydding: 1, lesing: 3 },
      by_status: { done: 6, failed: 1, cancelled: 1, running: 0, queued: 0 },
      tokens_total: 4200,
      tokens_charged: 1500,
    };
    expect(kiWindowKinds(emptyWindow)).toBe('Ingen');
    expect(kiWindowStatuses(emptyWindow)).toBe('Ingen');
    expect(kiWindowKinds(activeWindow)).toBe('2 Merking · 1 Dyp · 1 KI-revisor · 1 Rydding · 3 Lesing');
    expect(kiWindowStatuses(activeWindow)).toBe('6 ferdig · 1 feilet · 1 avbrutt');

    expect(kiFailuresSummary({})).toBe('Ingen feil');
    expect(kiFailuresSummary({ ki_unavailable: 2, internal_error: 1 })).toBe(
      'internal_error: 1 · ki_unavailable: 2',
    );

    const kiStats = {
      last_24h: activeWindow,
      last_7d: activeWindow,
      last_30d: activeWindow,
      tokens_total: 9000,
      tokens_charged: 3000,
      failures_by_code: { ki_unavailable: 2 },
      dropped_paragraphs: 4,
      dyp_reports: 6,
      revisor_reports: 3,
    };
    const windows = kiWindowRows(kiStats);
    expect(windows).toHaveLength(3);
    expect(windows[0]?.period).toBe('Siste 24 timer');
    expect(windows[0]?.total).toBe('8');

    const facts = kiAnalysisRows(kiStats);
    expect(facts).toHaveLength(5);
    expect(facts[2]).toEqual({ label: 'Lagrede rapporter', value: '6 dyp · 3 KI-revisor' });
    expect(facts[3]).toEqual({ label: 'Utelatte avsnitt i dype rapporter', value: '4' });
    expect(facts[4]).toEqual({ label: 'Feil etter feilkode', value: 'ki_unavailable: 2' });
  });

  it('formats login method counts split by Altinn confirmation', () => {
    const empty = {
      total: 0,
      confirmed: 0,
      unconfirmed: 0,
      multi_method: 0,
      methods: [
        { code: 'email', name: 'E-post', total: 0, confirmed: 0, unconfirmed: 0 },
        { code: 'google', name: 'Google', total: 0, confirmed: 0, unconfirmed: 0 },
        { code: 'microsoft', name: 'Microsoft', total: 0, confirmed: 0, unconfirmed: 0 },
        { code: 'bankid', name: 'BankID', total: 0, confirmed: 0, unconfirmed: 0 },
      ],
    };
    expect(loginMethodsSummary(empty)).toBe('Ingen brukere ennå');
    expect(visibleLoginMethods(empty).map((m) => m.code)).toEqual(['email', 'google', 'microsoft']);
    expect(confirmedRateLabel(0, 0)).toBe('–');
    expect(loginMethodTotalRow(empty)).toEqual({
      code: 'total',
      name: 'Totalt (unike brukere)',
      confirmed: '0',
      unconfirmed: '0',
      total: '0',
      confirmedRate: '–',
    });
    expect(loginMethodsMultiNote(empty)).toBeNull();

    const populated = {
      total: 10,
      confirmed: 4,
      unconfirmed: 6,
      multi_method: 2,
      methods: [
        { code: 'email', name: 'E-post', total: 6, confirmed: 3, unconfirmed: 3 },
        { code: 'google', name: 'Google', total: 4, confirmed: 1, unconfirmed: 3 },
        { code: 'microsoft', name: 'Microsoft', total: 1, confirmed: 0, unconfirmed: 1 },
        { code: 'bankid', name: 'BankID', total: 1, confirmed: 1, unconfirmed: 0 },
      ],
    };
    expect(loginMethodsSummary(populated)).toBe(
      '10 brukere · 4 bekreftet i Altinn · 6 ubekreftet',
    );
    expect(loginMethodsSummary({ total: 1, confirmed: 1, unconfirmed: 0 })).toBe(
      '1 bruker · 1 bekreftet i Altinn · 0 ubekreftet',
    );
    expect(visibleLoginMethods(populated).map((m) => m.code)).toEqual([
      'email',
      'google',
      'microsoft',
      'bankid',
    ]);
    expect(loginMethodRows(populated)).toEqual([
      {
        code: 'email',
        name: 'E-post',
        confirmed: '3',
        unconfirmed: '3',
        total: '6 (60 %)',
        confirmedRate: '50 %',
      },
      {
        code: 'google',
        name: 'Google',
        confirmed: '1',
        unconfirmed: '3',
        total: '4 (40 %)',
        confirmedRate: '25 %',
      },
      {
        code: 'microsoft',
        name: 'Microsoft',
        confirmed: '0',
        unconfirmed: '1',
        total: '1 (10 %)',
        confirmedRate: '0 %',
      },
      {
        code: 'bankid',
        name: 'BankID',
        confirmed: '1',
        unconfirmed: '0',
        total: '1 (10 %)',
        confirmedRate: '100 %',
      },
    ]);
    expect(loginMethodTotalRow(populated)).toEqual({
      code: 'total',
      name: 'Totalt (unike brukere)',
      confirmed: '4',
      unconfirmed: '6',
      total: '10',
      confirmedRate: '40 %',
    });
    expect(loginMethodsMultiNote({ multi_method: 1 })).toBe(
      '1 bruker har flere innloggingsmetoder og telles under hver metode.',
    );
    expect(loginMethodsMultiNote(populated)).toBe(
      '2 brukere har flere innloggingsmetoder og telles under hver metode.',
    );
  });
});

describe('companies over time chart', () => {
  function dailySeries(startIso: string, days: number) {
    const start = new Date(`${startIso}T00:00:00Z`).getTime();
    return Array.from({ length: days }, (_, index) => {
      const date = new Date(start + index * 86_400_000).toISOString().slice(0, 10);
      return {
        date,
        active: index + 1,
        verified: Math.floor((index + 1) / 2),
        created: 1,
        closed: 0,
      };
    });
  }

  it('handles empty history gracefully', () => {
    expect(companiesGrowthSummary([])).toBe('Ingen selskaper ennå');
    const chart = buildCompaniesOverTimeChart([], 'all', 'total');
    expect(chart.x?.labels).toEqual([]);
    expect(chart.series[0]?.values).toEqual([]);
  });

  it('summarises 30-day growth with and without closures', () => {
    const steady = [
      { date: '2026-11-29', active: 5, verified: 2, created: 0, closed: 0 },
      { date: '2026-11-30', active: 5, verified: 2, created: 0, closed: 0 },
    ];
    expect(companiesGrowthSummary(steady)).toBe('Ingen endring siste 30 dager');

    const growing = [
      { date: '2026-11-29', active: 3, verified: 1, created: 2, closed: 0 },
      { date: '2026-11-30', active: 4, verified: 1, created: 1, closed: 0 },
    ];
    expect(companiesGrowthSummary(growing)).toBe('+3 siste 30 dager');

    const churned = [
      { date: '2026-11-29', active: 3, verified: 1, created: 2, closed: 1 },
      { date: '2026-11-30', active: 4, verified: 1, created: 1, closed: 0 },
    ];
    expect(companiesGrowthSummary(churned)).toBe('+3 / −1 siste 30 dager');
  });

  it('slices to the chosen day window and builds a line chart with verified series when present', () => {
    const points = dailySeries('2026-09-01', 100);
    expect(sliceCompanyHistory(points, 'all')).toHaveLength(100);
    expect(sliceCompanyHistory(points, '90')).toHaveLength(90);
    expect(sliceCompanyHistory(points, '30')).toHaveLength(30);

    const chart = buildCompaniesOverTimeChart(points, '30', 'total');
    expect(chart.view).toBe('linje');
    expect(chart.unit).toBe('antall');
    expect(chart.x?.kind).toBe('dato');
    expect(chart.x?.labels).toHaveLength(30);
    expect(chart.series.map((s) => s.label)).toEqual(['Aktive selskaper', 'Bekreftet']);
    expect(chart.series[0]?.values.at(-1)).toBe('100');
    expect(chart.series[1]?.values.at(-1)).toBe('50');
    expect(chart.caption).toContain('100 aktive selskaper (50 bekreftet)');

    const unverified = [{ date: '2026-11-30', active: 1, verified: 0, created: 1, closed: 0 }];
    const single = buildCompaniesOverTimeChart(unverified, 'all', 'total');
    expect(single.series.map((s) => s.label)).toEqual(['Aktive selskaper']);
    expect(single.caption).toBe(
      '1 aktivt selskap per 30. november 2026 · 1 nytt 30. november 2026.',
    );
  });

  it('buckets new companies by day, ISO week, or month depending on range length', () => {
    const daily = buildCompaniesOverTimeChart(dailySeries('2026-11-01', 30), 'all', 'new');
    expect(daily.view).toBe('kolonner');
    expect(daily.x?.kind).toBe('dato');
    expect(daily.x?.labels).toHaveLength(30);
    expect(daily.caption).toContain('vist per dag');

    const weekly = buildCompaniesOverTimeChart(dailySeries('2026-09-07', 70), 'all', 'new');
    expect(weekly.view).toBe('kolonner');
    expect(weekly.x?.kind).toBe('kategori');
    expect(weekly.x?.labels).toHaveLength(10);
    expect(weekly.x?.labels[0]).toBe('Uke 37');
    expect(weekly.series[0]?.values).toEqual(Array(10).fill('7'));
    expect(weekly.caption).toContain('vist per uke');

    const monthly = buildCompaniesOverTimeChart(dailySeries('2026-01-01', 220), 'all', 'new');
    expect(monthly.view).toBe('kolonner');
    expect(monthly.x?.kind).toBe('maned');
    expect(monthly.x?.labels[0]).toBe('2026-01');
    expect(monthly.series[0]?.values[0]).toBe('31');
    expect(monthly.caption).toContain('vist per måned');
  });
});

describe('anonymous AI question log formatting', () => {
  it('labels surfaces and outcomes cleanly with safe fallbacks', () => {
    expect(kiSurfaceLabel('frontpage')).toBe('Forside');
    expect(kiSurfaceLabel('help')).toBe('Hjelp');
    expect(kiSurfaceLabel('unknown_surface')).toBe('unknown_surface');
    expect(kiOutcomeLabel('inline_answer')).toBe('Direktesvar');
    expect(kiOutcomeLabel('answered')).toBe('Besvart');
    expect(kiOutcomeLabel(null)).toBeNull();
    expect(kiSurfaceLabel('analyse')).toBe('Analyse');
    expect(kiOutcomeLabel('not_understood')).toBe('Ikke forstått');
    expect(kiOutcomeLabel('nothing_found')).toBe('Ingen treff');
  });

  it('summarises 7d/30d counts and surface breakdown', () => {
    expect(
      kiQuestionsSummary({
        total_7d: 5,
        total_30d: 14,
        by_surface: { frontpage: 8, chat: 4, help: 2 },
      }),
    ).toBe('5 siste 7 dager · 14 siste 30 dager · 8 Forside · 4 KI-chat · 2 Hjelp');
    expect(
      kiQuestionsSummary({
        total_7d: 5,
        total_30d: 14,
        by_surface: { chat: 14 },
        by_client: { web: 11, app: 3 },
      }),
    ).toBe('5 siste 7 dager · 14 siste 30 dager · 3 fra mobilapp · 14 KI-chat');
    expect(
      kiQuestionsSummary({ total_7d: 0, total_30d: 0, by_surface: {} }),
    ).toBe('0 siste 7 dager · 0 siste 30 dager');
  });
});

describe('feedback done collapsing', () => {
  const sample = [
    { number: 5, status: 'new' },
    { number: 4, status: 'done' },
    { number: 3, status: 'planned' },
    { number: 2, status: 'done' },
    { number: 1, status: 'declined' },
  ];

  it('splits done items out of the default all view while preserving order', () => {
    const split = splitFeedbackByDone(sample, 'all');
    expect(split.active.map((i) => i.number)).toEqual([5, 3, 1]);
    expect(split.done.map((i) => i.number)).toEqual([4, 2]);
  });

  it('keeps everything directly visible when filtered to a specific status including done', () => {
    const doneOnly = sample.filter((i) => i.status === 'done');
    const splitDone = splitFeedbackByDone(doneOnly, 'done');
    expect(splitDone.active.map((i) => i.number)).toEqual([4, 2]);
    expect(splitDone.done).toEqual([]);

    const splitNew = splitFeedbackByDone([sample[0]!], 'new');
    expect(splitNew.active.map((i) => i.number)).toEqual([5]);
    expect(splitNew.done).toEqual([]);
  });

  it('formats feedback tally and earlier-feedback button labels', () => {
    expect(feedbackTallyLabel(3, 0)).toBe('(3)');
    expect(feedbackTallyLabel(3, 2)).toBe('(3 · 2 ferdig)');
    expect(feedbackTallyLabel(0, 4)).toBe('(0 · 4 ferdig)');
    expect(earlierFeedbackButtonLabel(2, false)).toBe('Vis tidligere tilbakemeldinger (2)');
    expect(earlierFeedbackButtonLabel(2, true)).toBe('Skjul tidligere tilbakemeldinger (2)');
  });
});

describe('thanking a sender', () => {
  it('fills in a thank-you that fits the kind and stays in Bokmål without em dashes', () => {
    expect(defaultThankYouMessage('bug')).toMatch(/^Tusen takk for at du meldte fra om feilen\. /);
    expect(defaultThankYouMessage('improvement')).toMatch(/^Tusen takk for forslaget ditt\. /);
    expect(defaultThankYouMessage('request')).toMatch(/^Tusen takk for ønsket ditt\. /);
    for (const kind of ['bug', 'improvement', 'request'] as const) {
      expect(defaultThankYouMessage(kind)).not.toContain('\u2014');
      expect(defaultThankYouMessage(kind).length).toBeLessThan(5000);
    }
  });

  it('sends on «Ferdig» only when a message is written', () => {
    expect(sendsMailOnStatusChange('done', 'Takk!')).toBe(true);
    expect(sendsMailOnStatusChange('done', '   \n ')).toBe(false);
    expect(sendsMailOnStatusChange('done', '')).toBe(false);
    expect(sendsMailOnStatusChange('planned', 'Takk!')).toBe(false);
  });

  it('closes an open item with the mail and leaves a settled one as it is', () => {
    expect(isSettledFeedback('done')).toBe(true);
    expect(isSettledFeedback('declined')).toBe(true);
    expect(isSettledFeedback('new')).toBe(false);
    expect(isSettledFeedback('planned')).toBe(false);
    expect(feedbackMailButtonLabel('read')).toBe('Send og merk som ferdig');
    expect(feedbackMailButtonLabel('declined')).toBe('Send e-post');
  });

  it('says where the mail goes from and to before it is sent', () => {
    expect(FEEDBACK_MAIL_SENDER).toBe('kontakt@myntos.no');
    expect(feedbackMailHint('kari@example.no', 'new')).toBe(
      'Sendes fra kontakt@myntos.no til kari@example.no når du trykker på knappen eller setter status til Ferdig. Teksten lagres ikke.',
    );
    expect(feedbackMailHint('kari@example.no', 'done')).toBe(
      'Sendes fra kontakt@myntos.no til kari@example.no. Teksten lagres ikke.',
    );
  });

  it('says what happened after a send, with the sender the server used', () => {
    expect(feedbackMailSentLabel(12, 'kari@example.no', 'kontakt@myntos.no', true)).toBe(
      '#12 er merket som ferdig, og e-posten er sendt fra kontakt@myntos.no til kari@example.no.',
    );
    expect(feedbackMailSentLabel(12, 'kari@example.no', 'no-reply@regnskap.example', false)).toBe(
      'E-posten er sendt fra no-reply@regnskap.example til kari@example.no.',
    );
  });
});

afterEach(() => vi.unstubAllGlobals());

describe('bug and error resolution duration formatting', () => {
  it('formats elapsed seconds in concise Norwegian Bokmål without em dashes', () => {
    expect(formatResolveDuration(null)).toBeNull();
    expect(formatResolveDuration(-5)).toBeNull();
    expect(formatResolveDuration(12)).toBe('< 1 min');
    expect(formatResolveDuration(840)).toBe('14 min');
    expect(formatResolveDuration(3600)).toBe('1 t');
    expect(formatResolveDuration(3 * 3600 + 20 * 60)).toBe('3 t 20 min');
    expect(formatResolveDuration(48 * 3600)).toBe('2 d');
    expect(formatResolveDuration(52 * 3600)).toBe('2 d 4 t');
  });

  it('builds resolution summary lines only when solved items exist', () => {
    expect(
      bugReportsResolutionSummary({
        bug_reports_resolved: 0,
        bug_reports_avg_resolve_seconds: null,
      }),
    ).toBeNull();
    expect(
      bugReportsResolutionSummary({
        bug_reports_resolved: 4,
        bug_reports_avg_resolve_seconds: 10800,
      }),
    ).toBe('Snitt tid til feilretting: 3 t (4 løst)');
    expect(
      errorsResolutionSummary({
        errors_resolved: 12,
        errors_avg_resolve_seconds: 4500,
      }),
    ).toBe('Snitt løsningstid: 1 t 15 min (12 løst)');
  });

  it('formats zero-PII Open Banking (PSD2) operator summary and fact rows', () => {
    const ob = {
      environment: 'production' as const,
      configured: true,
      webhook_configured: true,
      onboarded_companies_accepted: 8,
      onboardings_in_progress: 2,
      active_consents: 11,
      expiring_consents: 3,
      connected_accounts: 14,
      payments_last_30d_total: 25,
      payments_last_30d_completed: 20,
      payments_last_30d_failed: 1,
      payments_pending_now: 4,
      inbound_webhooks_last_24h: 67,
    };
    expect(openBankingSummary(ob)).toBe('Produksjon · API konfigurert · Webhook konfigurert');
    expect(openBankingRows(ob)).toEqual([
      { label: 'Bedrifter godkjent (onboarding)', value: '8 godkjent · 2 pågår' },
      { label: 'Aktive samtykker og kontoer', value: '11 samtykker (3 utløper snart) · 14 kontoer' },
      { label: 'Betalinger (siste 30 dager)', value: '25 totalt · 20 fullført · 1 feilet' },
      { label: 'Ventende betalinger nå', value: '4' },
      { label: 'Innkommende ZTL-webhooks (siste 24 t)', value: '67' },
    ]);
  });

  it('formats KI triage status labels, tones, and pagination ranges', () => {
    expect(kiTriageStatusLabel(0)).toBe('0 · Ubehandlet');
    expect(kiTriageStatusLabel(3)).toBe('3 · Mangler funksjon');
    expect(kiTriageStatusLabel(5)).toBe('5 · Spam / test');
    expect(kiTriageStatusLabel(8)).toBe('8 · Modell for svak');
    expect(kiTriageStatusLabel(23)).toBe('23 · Mangler funksjon (behandlet)');
    expect(kiTriageStatusTone(1)).toBe('ok');
    expect(kiTriageStatusTone(2)).toBe('danger');
    expect(kiTriageStatusTone(3)).toBe('warn');
    expect(kiTriageStatusTone(4)).toBe('accent');
    expect(kiTriageStatusTone(5)).toBe('neutral');
    expect(kiTriageStatusTone(8)).toBe('warn');
    expect(kiTriageStatusTone(22)).toBe('ok');
    expect(kiTriageStatusTone(28)).toBe('ok');
    expect(kiPaginationSummary(0, 0, 0)).toBe('Ingen treff');
    expect(kiPaginationSummary(53, 0, 20)).toBe('Viser 1–20 av 53');
    expect(kiPaginationSummary(53, 40, 13)).toBe('Viser 41–53 av 53');
  });
});

describe('drift screenshot registry race guard', () => {
  it('does not create a blob URL if revoked or locked while the screenshot fetch is in flight', async () => {
    const makeFakeEl = (tag: string) => {
      const listeners = new Map<string, Array<() => void>>();
      const elObj = {
        tagName: tag.toUpperCase(),
        className: '',
        textContent: '',
        hidden: false,
        open: false,
        dataset: {} as Record<string, string>,
        children: [] as unknown[],
        setAttribute: vi.fn(),
        hasAttribute: vi.fn(() => false),
        append: (...nodes: unknown[]) => {
          elObj.children.push(...nodes);
        },
        replaceChildren: (...nodes: unknown[]) => {
          elObj.children = [...nodes];
        },
        addEventListener: (type: string, fn: () => void) => {
          const list = listeners.get(type) ?? [];
          list.push(fn);
          listeners.set(type, list);
        },
        dispatch: (type: string) => {
          for (const fn of listeners.get(type) ?? []) fn();
        },
      };
      return elObj;
    };

    vi.stubGlobal('document', {
      documentElement: { dataset: {} },
      createElement: (tag: string) => makeFakeEl(tag),
    });

    let resolveFetch: ((res: Response) => void) | null = null;
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            resolveFetch = resolve;
          }),
      ),
    );
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;
    const createSpy = vi.fn(() => 'blob:leaked');
    const revokeSpy = vi.fn();
    URL.createObjectURL = createSpy;
    URL.revokeObjectURL = revokeSpy;

    try {
      let currentKey: string | null = KEY;
      const registry = createDriftScreenshotRegistry();
      const box = registry.buildBox({
        itemNumber: 42,
        getKey: () => currentKey,
        onAuthError: () => false,
      }) as unknown as ReturnType<typeof makeFakeEl>;

      box.open = true;
      box.dispatch('toggle');

      // Simulate operator locking / re-rendering before the screenshot fetch finishes.
      currentKey = null;
      registry.revokeAll();

      expect(resolveFetch).not.toBeNull();
      resolveFetch!(
        new Response(new Blob([new Uint8Array([1, 2, 3])], { type: 'image/png' }), {
          status: 200,
          headers: { 'Content-Type': 'image/png' },
        }),
      );
      await new Promise((resolve) => setTimeout(resolve, 20));

      expect(createSpy).not.toHaveBeenCalled();
    } finally {
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
      vi.unstubAllGlobals();
    }
  });
});
