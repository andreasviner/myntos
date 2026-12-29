/**
 * Lazy screenshot disclosure for feedback items in the operator `/drift/` view.
 *
 * Screenshots stay collapsed by default and are fetched only when the operator
 * expands a row, keeping `/drift/` light and avoiding unnecessary R2 reads.
 * Created `blob:` URLs are tracked so every re-render or lock revokes them.
 */

import { ApiError, fetchOperatorFeedbackScreenshot } from './api';
import { setStatus } from './dom';
import { t } from './i18n';

export interface DriftScreenshotBoxOptions {
  itemNumber: number;
  getKey: () => string | null;
  onAuthError: (error: unknown) => boolean;
}

export interface DriftScreenshotRegistry {
  buildBox: (options: DriftScreenshotBoxOptions) => HTMLDetailsElement;
  revokeAll: () => void;
}

export function createDriftScreenshotRegistry(): DriftScreenshotRegistry {
  const objectUrls = new Set<string>();
  // Incremented on revokeAll() so in-flight fetches started before lock or re-render
  // never allocate blob URLs or mutate detached DOM.
  let generation = 0;

  function revokeAll(): void {
    generation += 1;
    for (const url of objectUrls) {
      URL.revokeObjectURL(url);
    }
    objectUrls.clear();
  }

  function buildBox(options: DriftScreenshotBoxOptions): HTMLDetailsElement {
    const { itemNumber, getKey, onAuthError } = options;

    const details = document.createElement('details');
    details.className = 'feedback-shot-box';

    const summary = document.createElement('summary');
    summary.textContent = t('Vedlagt skjermbilde', 'Attached screenshot');
    details.append(summary);

    const body = document.createElement('div');
    body.className = 'feedback-shot-body';
    const statusEl = document.createElement('p');
    statusEl.className = 'status feedback-shot-status';
    statusEl.setAttribute('role', 'status');
    statusEl.hidden = true;
    body.append(statusEl);
    details.append(body);

    let state: 'idle' | 'loading' | 'loaded' = 'idle';

    details.addEventListener('toggle', () => {
      if (!details.open || state !== 'idle') return;
      const key = getKey();
      if (key === null) return;
      const gen = generation;
      state = 'loading';
      setStatus(statusEl, t('Laster skjermbilde …', 'Loading screenshot ...'), 'ok');

      void fetchOperatorFeedbackScreenshot(key, itemNumber)
        .then((blob) => {
          if (gen !== generation || getKey() === null) return;
          const url = URL.createObjectURL(blob);
          objectUrls.add(url);
          state = 'loaded';
          statusEl.textContent = '';
          statusEl.hidden = true;

          const link = document.createElement('a');
          link.className = 'feedback-shot-link';
          link.href = url;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';

          const img = document.createElement('img');
          img.className = 'feedback-shot-img';
          img.src = url;
          img.alt = t(
            `Vedlagt skjermbilde fra tilbakemelding #${itemNumber}`,
            `Attached screenshot from feedback #${itemNumber}`,
          );
          link.append(img);

          const openLink = document.createElement('a');
          openLink.className = 'feedback-shot-open';
          openLink.href = url;
          openLink.target = '_blank';
          openLink.rel = 'noopener noreferrer';
          openLink.textContent = t('Åpne full størrelse i ny fane', 'Open full size in new tab');

          body.replaceChildren(link, openLink);
        })
        .catch((error: unknown) => {
          state = 'idle';
          if (gen !== generation || getKey() === null) return;
          if (onAuthError(error)) return;
          setStatus(
            statusEl,
            error instanceof ApiError
              ? error.message
              : t('Klarte ikke å laste skjermbildet.', 'Could not load the screenshot.'),
          );
        });
    });

    return details;
  }

  return { buildBox, revokeAll };
}
