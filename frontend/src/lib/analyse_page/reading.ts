/**
 * The quiet reading behind an answer: followed while somebody looks, shown
 * with how far it has come, and used as it comes in instead of at the end.
 */

import { getAnalysisRun, type AnalysisAnswer, type AnalysisFigures, type AnalysisReading } from '../api';
import { watchReading } from '../analyse_watch';
import { el, show } from '../dom';
import { t } from '../i18n';
import { linkTo, type PageContext } from './build';
import { mountProgress } from './progress_bar';

/** How often an answer is asked for again while more documents are being read. */
const FRESH_MS = 20_000;

export interface ReadingHandlers {
  /** More is read, so the answer may be better already. The page must not jump. */
  onMore(): Promise<void>;
  /** The reading is over. Gives back the answer as it is now, or null when it could not be fetched. */
  onEnd(): Promise<AnalysisAnswer | null>;
}

export interface Reading {
  /** Follow the reading this answer would be better for, if there is one. */
  draw(answer: AnalysisAnswer, figures: AnalysisFigures | null): void;
  /** A new question was asked: follow again, also after a reading that failed. */
  again(): void;
  /** Stop, and do not start by itself. */
  stop(): void;
}

export function mountReading(ctx: PageContext, handlers: ReadingHandlers): Reading {
  const byDocuments = el('#an-reading-documents');
  const byVouchers = el('#an-reading-vouchers');
  let watching: { runId: number; stop: () => void } | null = null;
  // Not again by itself after a reading that failed, or that brought nothing new:
  // the page would otherwise go round and round. The next question follows again.
  let follow = true;
  let cycle = 0;

  function end(): void {
    watching?.stop();
    watching = null;
    show(byDocuments, false);
    show(byVouchers, false);
  }

  function draw(given: AnalysisAnswer, figures: AnalysisFigures | null): void {
    // With words the documents are read, and the figure may go up. Without, it
    // is the vouchers, and only the categories get better.
    const byWords = given.dekning !== null;
    const run: AnalysisReading | null = byWords ? (given.ki?.dokumenter ?? null) : (figures?.ki?.lesing ?? given.ki?.bilag ?? null);
    if (run === null || !follow) {
      end();
      return;
    }
    if (watching?.runId === run.id) return;
    end();
    const host = byWords ? byDocuments : byVouchers;
    const bar = mountProgress(host, { mascot: true, note: byWords ? documentsNote() : vouchersNote() });
    const unread = given.dekning?.ikke_lest.bilag ?? null;
    let fresh = { done: run.done, at: Date.now() };
    bar.draw(run);
    show(host, true);
    watching = {
      runId: run.id,
      stop: watchReading({
        fetchRun: () => getAnalysisRun(ctx.companyId, run.id),
        onProgress: (now) => {
          bar.draw(now);
          if (!byWords || now.done <= fresh.done || Date.now() - fresh.at < FRESH_MS) return;
          fresh = { done: now.done, at: Date.now() };
          void handlers.onMore();
        },
        onEnd: (status) => {
          end();
          const endedCycle = cycle;
          follow = status === 'done';
          void handlers.onEnd().then((answer) => {
            if (endedCycle !== cycle) return;
            const left = answer?.dekning?.ikke_lest.bilag ?? null;
            if (unread !== null && left !== null && left >= unread) {
              follow = false;
              end();
            }
          });
        },
      }),
    };
  }

  return {
    draw,
    again: () => {
      cycle += 1;
      follow = true;
    },
    stop: () => {
      cycle += 1;
      follow = false;
      end();
    },
  };
}

function documentsNote(): string[] {
  return [
    t(
      'Svaret over oppdateres underveis, og du kan lukke siden imens.',
      'The answer above is updated along the way, and you can close the page meanwhile.',
    ),
  ];
}

function vouchersNote(): Array<Node | string> {
  return [
    t(
      'Når alt er lest, kan pengene også deles etter hva de gjelder. Du kan lukke siden imens. ',
      'When everything is read, the money can also be split by what it is for. You can close the page meanwhile. ',
    ),
    linkTo('/ki/about/#analyse', t('Slik bruker Myntos KI', 'How Myntos uses AI')),
  ];
}
