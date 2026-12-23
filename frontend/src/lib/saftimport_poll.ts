/**
 * Background status poller for `/tidligere-program/` (SAF-T & document imports).
 *
 * Pauses automatically while the browser tab is hidden (`document.hidden`),
 * resumes on `visibilitychange`, applies exponential backoff on transient
 * errors, and stops after repeated consecutive errors instead of hammering the
 * API every 1.5 s.
 */

import {
  getDocumentImport,
  getSaftImport,
  type DocumentImport,
  type SaftImport,
} from './api';
import { createVisibilityPollController, type VisibilityPollController } from './async_guards';
import { t } from './i18n';
import { isWorking } from './saftimport';

export interface ImportPollerHost {
  getCompanyId: () => number;
  getImportJob: () => SaftImport | null;
  getCompareJob: () => SaftImport | null;
  getDocumentJob: () => DocumentImport | null;
  onJobsUpdated: (freshSaft: SaftImport[], freshDocs: DocumentImport | null) => void;
  onError: (error: unknown) => void;
  onStopped: (message: string) => void;
  baseIntervalMs?: number;
}

export function createImportPoller(host: ImportPollerHost): VisibilityPollController {
  return createVisibilityPollController({
    baseIntervalMs: host.baseIntervalMs ?? 1500,
    maxIntervalMs: 30_000,
    maxConsecutiveErrors: 5,
    hasWork: () => {
      const imp = host.getImportJob();
      const cmp = host.getCompareJob();
      const docs = host.getDocumentJob();
      return (
        (imp !== null && isWorking(imp)) ||
        (cmp !== null && isWorking(cmp)) ||
        (docs !== null && isWorking(docs))
      );
    },
    poll: async () => {
      const companyId = host.getCompanyId();
      const working = [host.getImportJob(), host.getCompareJob()].filter(
        (job): job is SaftImport => job !== null && isWorking(job),
      );
      const currentDocs = host.getDocumentJob();
      const docs = currentDocs !== null && isWorking(currentDocs) ? currentDocs : null;
      const [fresh, freshDocs] = await Promise.all([
        Promise.all(working.map((job) => getSaftImport(companyId, job.id))),
        docs === null ? Promise.resolve(null) : getDocumentImport(companyId, docs.id),
      ]);
      host.onJobsUpdated(fresh, freshDocs);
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
}
