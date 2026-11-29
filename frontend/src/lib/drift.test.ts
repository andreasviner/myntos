import { describe, expect, it } from 'vitest';

import {
  activityRows,
  cancelingLabel,
  companiesNote,
  ehfReceivedNote,
  ehfSentNote,
  forgetKey,
  formatCount,
  frameLine,
  invoicesNote,
  journalCommand,
  keepKey,
  keyProblem,
  kiAnalysisRows,
  kiFailuresSummary,
  kiWindowKinds,
  kiWindowRows,
  kiWindowStatuses,
  ownFrame,
  paidTiersSummary,
  sharePercent,
  shortType,
  storedKey,
  tierCountLabel,
  timesLabel,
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
      by_kind: { merking: 0, dyp: 0, revisor: 0, rydding: 0 },
      by_status: { done: 0, failed: 0, cancelled: 0, running: 0, queued: 0 },
      tokens_total: 0,
      tokens_charged: 0,
    };
    const activeWindow = {
      total: 5,
      by_kind: { merking: 2, dyp: 1, revisor: 1, rydding: 1 },
      by_status: { done: 3, failed: 1, cancelled: 1, running: 0, queued: 0 },
      tokens_total: 4200,
      tokens_charged: 1500,
    };
    expect(kiWindowKinds(emptyWindow)).toBe('Ingen');
    expect(kiWindowStatuses(emptyWindow)).toBe('Ingen');
    expect(kiWindowKinds(activeWindow)).toBe('2 Merking · 1 Dyp · 1 KI-revisor · 1 Rydding');
    expect(kiWindowStatuses(activeWindow)).toBe('3 ferdig · 1 feilet · 1 avbrutt');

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
    expect(windows[0]?.total).toBe('5');

    const facts = kiAnalysisRows(kiStats);
    expect(facts).toHaveLength(5);
    expect(facts[2]).toEqual({ label: 'Lagrede rapporter', value: '6 dyp · 3 KI-revisor' });
    expect(facts[3]).toEqual({ label: 'Utelatte avsnitt i dype rapporter', value: '4' });
    expect(facts[4]).toEqual({ label: 'Feil etter feilkode', value: 'ki_unavailable: 2' });
  });
});
