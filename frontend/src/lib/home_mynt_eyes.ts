/**
 * Mynt's eyes on the signed-out front page: a glance at something, and one blink
 * when he turns back to the visitor. The rest of him does not move.
 *
 * `withEyes` in `home_mynt_face.ts` gives the eyes the group this module moves.
 */

/** How far the eyes are moved, in the units he is drawn in. Zero is straight ahead. */
export interface Glance {
  x: number;
  y: number;
}

export interface Eyes {
  look(to: Glance): void;
  blink(): void;
}

const BLINK_MS = 170;
/** How far down the screen the middle of the last card is when he is met. */
const MET_AT = 0.55;

/** Returns what moves the eyes, or null when there are none to move. */
export function eyesIn(root: ParentNode | null): Eyes | null {
  const eyes = root?.querySelector<SVGGElement>('.mynt-eyes') ?? null;
  if (eyes === null) return null;
  return {
    look: ({ x, y }) => {
      eyes.style.translate = `${x.toFixed(1)}px ${y.toFixed(1)}px`;
    },
    blink: () => {
      if (typeof eyes.animate !== 'function') return;
      eyes.animate([{ scale: '1 1' }, { scale: '1 0.1' }, { scale: '1 1' }], {
        duration: BLINK_MS,
        delay: BLINK_MS,
        easing: 'ease-in-out',
      });
    },
  };
}

/** In the last card he looks up while it comes in from below, and then at the visitor. */
export function initLastCardGreeting(): void {
  const card = document.querySelector<HTMLElement>('#start');
  const eyes = eyesIn(card);
  if (card === null || eyes === null) return;
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  if (typeof IntersectionObserver === 'undefined') return;
  let up = false;
  new IntersectionObserver(
    (entries) => {
      const entry = entries.at(-1);
      if (entry === undefined || entry.boundingClientRect.height === 0) return;
      const below = !entry.isIntersecting && entry.boundingClientRect.top > 0;
      eyes.look({ x: 0, y: below ? -4 : 0 });
      if (up && !below) eyes.blink();
      up = below;
    },
    { rootMargin: `0px 0px ${(MET_AT - 1) * 100}% 0px`, threshold: 0.5 },
  ).observe(card);
}
