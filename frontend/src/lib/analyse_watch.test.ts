import { describe, expect, it } from 'vitest';

import { pollPause, READING_POLL_GIVE_UP, watchReading, type Timers, type Visibility } from './analyse_watch';
import type { AnalysisRun } from './api';

type Run = Pick<AnalysisRun, 'status' | 'done' | 'total'>;

/** Timers the test moves by hand, and a page it hides and shows. */
function harness(answers: Array<Run | Error>) {
  let pending: Array<{ id: number; callback: () => void }> = [];
  let next = 1;
  const timers: Timers = {
    set: (callback) => {
      const id = next++;
      pending.push({ id, callback });
      return id;
    },
    clear: (handle) => {
      pending = pending.filter((entry) => entry.id !== handle);
    },
  };
  let hidden = false;
  const listeners = new Set<() => void>();
  const visibility: Visibility = {
    hidden: () => hidden,
    onChange: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
  const asked: number[] = [];
  const progress: Run[] = [];
  const ended: Array<Run['status'] | null> = [];
  const fetchRun = async (): Promise<Run> => {
    asked.push(asked.length);
    const answer = answers.shift();
    if (answer === undefined) throw new Error('asked once too often');
    if (answer instanceof Error) throw answer;
    return answer;
  };
  const stop = watchReading({
    fetchRun,
    onProgress: (run) => progress.push(run),
    onEnd: (status) => ended.push(status),
    timers,
    visibility,
  });
  return {
    stop,
    asked,
    progress,
    ended,
    listeners,
    pending: () => pending.length,
    /** Fires the timer that is due and lets its request answer. */
    async fire() {
      const due = pending.shift();
      due?.callback();
      await new Promise((resolve) => setTimeout(resolve, 0));
    },
    async setHidden(value: boolean) {
      hidden = value;
      for (const listener of [...listeners]) listener();
      await new Promise((resolve) => setTimeout(resolve, 0));
    },
  };
}

describe('watchReading', () => {
  const going = (done: number): Run => ({ status: 'running', done, total: 10 });

  it('asks every few seconds while the run goes, then stops for good and says how it ended', async () => {
    const page = harness([going(3), going(7), { status: 'done', done: 10, total: 10 }]);
    expect(page.asked).toHaveLength(0);
    await page.fire();
    await page.fire();
    expect(page.progress.map((run) => run.done)).toEqual([3, 7]);
    await page.fire();
    expect(page.ended).toEqual(['done']);
    expect(page.pending()).toBe(0);
    expect(page.listeners.size).toBe(0);
  });

  it('ends on a failed run without asking again', async () => {
    const page = harness([{ status: 'failed', done: 0, total: 10 }]);
    await page.fire();
    expect(page.ended).toEqual(['failed']);
    expect(page.pending()).toBe(0);
  });

  it('pauses while the page is hidden and asks at once when it is shown', async () => {
    const page = harness([going(1), going(2)]);
    await page.setHidden(true);
    expect(page.pending()).toBe(0);
    expect(page.asked).toHaveLength(0);
    await page.setHidden(false);
    expect(page.asked).toHaveLength(1);
    expect(page.pending()).toBe(1);
    await page.fire();
    expect(page.progress.map((run) => run.done)).toEqual([1, 2]);
    page.stop();
  });

  it('gives up quietly after several failed requests in a row', async () => {
    const page = harness(Array.from({ length: READING_POLL_GIVE_UP }, () => new Error('offline')));
    for (let i = 0; i < READING_POLL_GIVE_UP; i++) await page.fire();
    expect(page.ended).toEqual([null]);
    expect(page.pending()).toBe(0);
  });

  it('a request that fails once is asked again, and the count starts over', async () => {
    const page = harness([new Error('blip'), going(4), { status: 'done', done: 10, total: 10 }]);
    await page.fire();
    expect(page.ended).toEqual([]);
    await page.fire();
    await page.fire();
    expect(page.ended).toEqual(['done']);
  });

  it('stopped from outside, it asks nothing more and calls nothing', async () => {
    const page = harness([going(1)]);
    page.stop();
    expect(page.pending()).toBe(0);
    await page.setHidden(false);
    expect(page.asked).toHaveLength(0);
    expect(page.ended).toEqual([]);
  });

  it('passes the final run payload to onEnd so a deep run can open its report_id', async () => {
    type DeepRun = Pick<AnalysisRun, 'status' | 'done' | 'total' | 'report_id' | 'notices'>;
    const pending: Array<() => void> = [];
    const ended: Array<{ status: AnalysisRun['status'] | null; run?: DeepRun }> = [];
    watchReading<DeepRun>({
      fetchRun: async () => ({
        status: 'done',
        done: 4,
        total: 4,
        report_id: 99,
        notices: ['Fallback-merknad'],
      }),
      onProgress: () => undefined,
      onEnd: (status, run) => ended.push({ status, run }),
      timers: {
        set: (cb) => {
          pending.push(cb);
          return pending.length;
        },
        clear: () => {
          pending.length = 0;
        },
      },
      visibility: { hidden: () => false, onChange: () => () => undefined },
    });
    expect(pending).toHaveLength(1);
    pending.shift()?.();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(ended).toHaveLength(1);
    expect(ended[0]?.status).toBe('done');
    expect(ended[0]?.run?.report_id).toBe(99);
    expect(ended[0]?.run?.notices).toEqual(['Fallback-merknad']);
  });
});

describe('how often it asks', () => {
  it('asks more seldom the longer it takes, and never faster than it was told', () => {
    expect([0, 39, 40, 119, 120, 5000].map((answers) => pollPause(1500, answers))).toEqual([1500, 1500, 3000, 3000, 6000, 6000]);
    expect(pollPause(10_000, 500)).toBe(10_000);
  });
});
