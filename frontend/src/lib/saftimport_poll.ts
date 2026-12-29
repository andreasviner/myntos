/**
 * Background status poller for `/tidligere-program/` (SAF-T & document imports).
 *
 * Pauses automatically while the browser tab is hidden (`document.hidden`),
 * resumes on `visibilitychange`, applies exponential backoff on transient
 * errors, stops immediately on terminal auth/tenant/not-found errors, cancels
 * on company switch, and enforces strict poll-count and wall-clock bounds so a
 * stuck server job can never poll forever and keep Neon awake.
 */

import {
  ApiError,
  WrongCompanyError,
  getDocumentImport,
  getSaftImport,
  type DocumentImport,
  type SaftImport,
} from './api';
import { createVisibilityPollController, type VisibilityPollController } from './async_guards';
import { t } from './i18n';
import { isWorking } from './saftimport';

export const DEFAULT_IMPORT_POLL_INTERVAL_MS = 1500;
/** Hard cap on polls per active job batch (~5 minutes at 1.5 s). */
export const DEFAULT_IMPORT_MAX_POLLS = 200;
/** Hard wall-clock cap per active job batch (10 minutes). */
export const DEFAULT_IMPORT_MAX_DURATION_MS = 10 * 60_000;

export interface ImportPollerHost {
  getCompanyId: () => number;
  getImportJob: () => SaftImport | null;
  getCompareJob: () => SaftImport | null;
  getDocumentJob: () => DocumentImport | null;
  onJobsUpdated: (freshSaft: SaftImport[], freshDocs: DocumentImport | null) => void;
  onError: (error: unknown) => void;
  onStopped: (message: string) => void;
  baseIntervalMs?: number;
  maxPolls?: number;
  maxDurationMs?: number;
  now?: () => number;
}

/**
 * Auth, permission, missing-resource, or tenant-mismatch errors will never
 * self-heal on retry, so polling stops immediately instead of hammering the API.
 */
export function isTerminalImportPollError(error: unknown): boolean {
  if (error instanceof WrongCompanyError) return true;
  if (error instanceof ApiError) {
    return error.status === 401 || error.status === 403 || error.status === 404;
  }
  return false;
}

export function createImportPoller(host: ImportPollerHost): VisibilityPollController {
  const maxPolls = host.maxPolls ?? DEFAULT_IMPORT_MAX_POLLS;
  const maxDurationMs = host.maxDurationMs ?? DEFAULT_IMPORT_MAX_DURATION_MS;
  const now = host.now ?? (() => Date.now());

  let activeSignature = '';
  let pollCount = 0;
  let startedAt = 0;

  const workingSignature = (): string => {
    const imp = host.getImportJob();
    const cmp = host.getCompareJob();
    const docs = host.getDocumentJob();
    const parts = [
      `c:${host.getCompanyId()}`,
      imp !== null && isWorking(imp) ? `i:${imp.id}` : '',
      cmp !== null && isWorking(cmp) ? `m:${cmp.id}` : '',
      docs !== null && isWorking(docs) ? `d:${docs.id}` : '',
    ].filter(Boolean);
    return parts.length > 1 ? parts.join('|') : '';
  };

  const resetBudget = (sig: string): void => {
    activeSignature = sig;
    pollCount = 0;
    startedAt = now();
  };

  let controller!: VisibilityPollController;

  const hasWork = (): boolean => workingSignature() !== '';

  controller = createVisibilityPollController({
    baseIntervalMs: host.baseIntervalMs ?? DEFAULT_IMPORT_POLL_INTERVAL_MS,
    maxIntervalMs: 30_000,
    maxConsecutiveErrors: 5,
    hasWork,
    poll: async () => {
      const sig = workingSignature();
      if (sig === '') {
        controller.stop();
        return;
      }
      if (sig !== activeSignature) {
        resetBudget(sig);
      }
      if (pollCount >= maxPolls || now() - startedAt >= maxDurationMs) {
        controller.stop();
        host.onStopped(
          t(
            'Innlesingen tar lengre tid enn vanlig. Last siden på nytt om litt for å se oppdatert status.',
            'The import is taking longer than usual. Reload the page in a moment to see updated status.',
          ),
        );
        return;
      }
      pollCount += 1;

      const companyId = host.getCompanyId();
      const impJob = host.getImportJob();
      const cmpJob = host.getCompareJob();
      const workingImportId = impJob !== null && isWorking(impJob) ? impJob.id : null;
      const workingCompareId = cmpJob !== null && isWorking(cmpJob) ? cmpJob.id : null;
      const working = [impJob, cmpJob].filter(
        (job): job is SaftImport => job !== null && isWorking(job),
      );
      const currentDocs = host.getDocumentJob();
      const docs = currentDocs !== null && isWorking(currentDocs) ? currentDocs : null;
      const workingDocsId = docs !== null ? docs.id : null;
      try {
        const [fresh, freshDocs] = await Promise.all([
          Promise.all(working.map((job) => getSaftImport(companyId, job.id))),
          docs === null ? Promise.resolve(null) : getDocumentImport(companyId, docs.id),
        ]);
        if (host.getCompanyId() !== companyId) {
          controller.stop();
          return;
        }
        // Discard stale responses for jobs that were discarded or replaced mid-flight.
        const activeImportId = host.getImportJob()?.id ?? null;
        const activeCompareId = host.getCompareJob()?.id ?? null;
        const activeDocsId = host.getDocumentJob()?.id ?? null;
        const validFresh = fresh.filter((job) =>
          job.purpose === 'import'
            ? workingImportId !== null && job.id === workingImportId && activeImportId === workingImportId
            : workingCompareId !== null && job.id === workingCompareId && activeCompareId === workingCompareId,
        );
        const validFreshDocs =
          freshDocs !== null && workingDocsId !== null && activeDocsId === workingDocsId
            ? freshDocs
            : null;
        if (validFresh.length > 0 || validFreshDocs !== null) {
          host.onJobsUpdated(validFresh, validFreshDocs);
        }
        if (!hasWork()) {
          activeSignature = '';
          pollCount = 0;
        }
      } catch (error: unknown) {
        if (isTerminalImportPollError(error)) {
          controller.stop();
          host.onError(error);
          host.onStopped(
            error instanceof ApiError
              ? error.message
              : t(
                  'Statussjekken ble stoppet. Last siden på nytt for å fortsette.',
                  'Status checking stopped. Reload the page to continue.',
                ),
          );
          return;
        }
        throw error;
      }
    },
    onError: (error) => host.onError(error),
    onStopped: () =>
      host.onStopped(
        t(
          'Mistet kontakten under statussjekk. Last siden på nytt for å se oppdatert status.',
          'Lost connection while checking import status. Reload the page to see updated status.',
        ),
      ),
  });

  return {
    schedule() {
      const sig = workingSignature();
      if (sig !== '' && sig !== activeSignature) {
        resetBudget(sig);
      }
      controller.schedule();
    },
    stop() {
      activeSignature = '';
      pollCount = 0;
      controller.stop();
    },
    triggerNow() {
      const sig = workingSignature();
      if (sig !== '') resetBudget(sig);
      controller.triggerNow();
    },
    destroy() {
      activeSignature = '';
      pollCount = 0;
      controller.destroy();
    },
  };
}
