/**
 * Fetches the moving Mynt on the signed-in overview once the figures are in place.
 *
 * The page is finished without him: he stands there as a picture until then, and
 * goes on doing so for somebody who has asked for less motion.
 */

/** What the AI is doing: thinking, writing the answer, or nothing that will give one. */
export type KiWork = 'working' | 'answering' | 'stopped';

export interface HomeMynt {
  ki(work: KiWork): void;
  start(): void;
}

export function createHomeMynt(): HomeMynt {
  let work: KiWork = 'stopped';
  let tell: ((work: KiWork) => void) | null = null;
  let asked = false;

  return {
    ki(next) {
      work = next;
      tell?.(next);
    },
    start() {
      const welcome = document.querySelector<HTMLElement>('#ki-welcome');
      if (asked || welcome === null || welcome.hidden) return;
      if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
      asked = true;
      void import('./mynt_overview')
        .then(({ startOverviewMynt }) => {
          if (!welcome.isConnected || welcome.hidden) {
            asked = false;
            return;
          }
          tell = startOverviewMynt(welcome);
          if (work === 'working') tell(work);
        })
        .catch(() => {
          // He is decoration. Without the file he is the picture he already was.
        });
    },
  };
}
