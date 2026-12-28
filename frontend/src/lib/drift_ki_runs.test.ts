import { afterEach, describe, expect, it, vi } from 'vitest';

import type { OperatorKiRun } from './api';
import {
  kiRunClock,
  kiRunEvent,
  kiRunFacts,
  kiRunKind,
  kiRunLineIsProblem,
  kiRunMillis,
  kiRunNumber,
  kiRunSpan,
  kiRunStatus,
  kiRunSummary,
} from './drift_ki_runs';

const RUN: OperatorKiRun = {
  number: 42,
  kind: 'revisor',
  status: 'failed',
  error_code: 'ki_unavailable',
  step: null,
  done: 2,
  total: 9,
  level: 'thinking',
  created_at: '2026-12-25T10:00:00Z',
  started_at: '2026-12-25T10:00:01Z',
  finished_at: null,
  last_sign_at: '2026-12-25T10:20:00Z',
  waited_seconds: 1.5,
  worked_seconds: 185,
  lines: 7,
  problem_lines: 2,
  stuck: false,
};

const inEnglish = (): void => {
  vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
};

afterEach(() => vi.unstubAllGlobals());

describe('the number a customer reads out', () => {
  it('is found with or without something in front', () => {
    for (const raw of ['42', ' 42 ', '#42', 'nummer 42', 'myntos#42', '/analyse/ · kjøring #42']) {
      expect(kiRunNumber(raw)).toBe(42);
    }
  });

  it('is nothing when it cannot be a run', () => {
    for (const raw of ['', 'abc', '0', '4.2', '42 a', '2147483648', '99999999999']) {
      expect(kiRunNumber(raw)).toBeNull();
    }
    expect(kiRunNumber('2147483647')).toBe(2147483647);
  });
});

describe('a run in words', () => {
  it('names what is known and shows the code of what is not', () => {
    expect([kiRunKind('revisor'), kiRunStatus('failed')]).toEqual(['KI-revisor', 'Feilet']);
    expect([kiRunKind('new_kind'), kiRunStatus('new_status')]).toEqual(['new_kind', 'new_status']);
    expect(kiRunEvent('document', 812)).toBe('Dokument 812');
    expect(kiRunEvent('ended', null)).toBe('Avsluttet');
    expect(kiRunEvent('new_event', null)).toBe('new_event');
  });

  it('says how far it came, how long it took and how much went wrong', () => {
    expect(kiRunSummary(RUN)).toBe(
      '2 av 9 gjort · ventet på tur i 1,5 s · modellen brukte 3 min 5 s · 2 av 7 linjer med problem',
    );
    const quiet = { ...RUN, waited_seconds: 0, worked_seconds: 0, lines: 0, problem_lines: 0 };
    expect(kiRunSummary(quiet)).toBe('2 av 9 gjort');
  });

  it('is English on an English page', () => {
    inEnglish();
    expect(kiRunSummary(RUN)).toBe(
      '2 of 9 done · waited its turn for 1.5 s · the model took 3 min 5 s · 2 of 7 lines with a problem',
    );
    expect([kiRunKind('lesing'), kiRunStatus('queued')]).toEqual(['Document reading', 'Queued']);
    expect(kiRunSpan(7800)).toBe('2 h 10 min');
  });
});

describe('a line of the trail', () => {
  it('is a problem only when something went wrong', () => {
    const fine = [
      ['started', 'again'],
      ['asked', 'ok'],
      ['asked', 'cancelled'],
      ['report', 'reused'],
      ['ended', 'done'],
    ] as const;
    const wrong = [
      ['asked', 'error'],
      ['document', 'uleselig'],
      ['vouchers', 'some_failed'],
      ['ended', 'ki_unavailable'],
    ] as const;
    for (const [event, outcome] of fine) {
      expect(kiRunLineIsProblem({ event, outcome })).toBe(false);
    }
    for (const [event, outcome] of wrong) {
      expect(kiRunLineIsProblem({ event, outcome })).toBe(true);
    }
  });

  it('writes its times and facts', () => {
    expect([kiRunMillis(null), kiRunMillis(840), kiRunMillis(42_000), kiRunMillis(7_800_000)]).toEqual(
      ['', '0,8 s', '42 s', '2 t 10 min'],
    );
    expect(kiRunFacts({ model: 'loynd-lite', backup: null, reasons: ['tomt', 'passord'] })).toBe(
      'model=loynd-lite · reasons=tomt, passord',
    );
    expect(kiRunFacts({ reasons: { invalid: 2 }, asked: 0 })).toBe('reasons=invalid: 2 · asked=0');
    expect(kiRunFacts({ reasons: [], pages: 2 })).toBe('pages=2');
    expect(kiRunFacts({})).toBe('');
    expect(kiRunClock('not a time')).toBe('not a time');
    expect(kiRunClock('2026-12-25T10:49:59Z')).toMatch(/2026.*:59$|26.*:59$/);
  });
});
