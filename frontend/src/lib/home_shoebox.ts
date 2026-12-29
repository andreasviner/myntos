/**
 * The shoebox on top of the conversation with Myntos KI on the signed-out front
 * page. It opens as the visitor scrolls, and closes again on the way back up.
 *
 * The movement itself is paused CSS animations on a timeline of 1000 ms
 * (`styles/home-shoebox.css`). This module decides where on that timeline a
 * scroll position is, and where Mynt looks meanwhile. With reduced motion there
 * are no animations to move, and the box is simply open.
 */

import { eyesIn } from './home_mynt_eyes';
import type { Glance } from './home_mynt_eyes';

const TIMELINE_MS = 1000;
/** One notch of a mouse wheel is a jerk. This spreads it over about a quarter of a second. */
const PACE = { settle: 90, fastest: 1 / 1100 };
/** How far Mynt's eyes go, in the units he is drawn in. */
const GLANCE = 4;
/** When each receipt leaves and lands, and when he turns back. See the stylesheet. */
const HOPS = { first: 0.43, every: 0.125, takes: 0.205, done: 0.9 };
/** Height of the page's header and a little air. */
const HEADER = 88;

const clamp = (value: number, low: number, high: number): number =>
  Math.max(low, Math.min(high, value));

/**
 * The scroll positions where the box starts to open and where it is finished.
 * `edge` is how far down the page the edge it stands on is, and `tall` its height
 * with the lid open. It waits until the whole box is in, and has all of it on
 * screen when the last receipt lands, also where the screen is low.
 */
export function openingRange(edge: number, tall: number, height: number): [number, number] {
  const start = edge - height * 0.9;
  const end = edge - Math.max(height * 0.45, tall + HEADER);
  return [start, Math.max(end, start + height * 0.3)];
}

/** A step from `current` towards `goal`, never faster than the eye can follow. */
export function follow(current: number, goal: number, elapsed: number): number {
  const step = (goal - current) * (1 - Math.exp(-elapsed / PACE.settle));
  const most = PACE.fastest * elapsed;
  const next = current + clamp(step, -most, most);
  return Math.abs(goal - next) < 0.0005 ? goal : next;
}

/**
 * Where he looks. While receipts are leaving he follows each one from the box
 * over to the window. Otherwise he looks at the visitor, who is in the middle of
 * the screen: `face` is how far below the middle he is himself, from -1 to 1.
 */
export function gazeAt(shown: number, face: number): Glance {
  if (shown < HOPS.first || shown >= HOPS.done) {
    return { x: 0, y: -GLANCE * Math.sin((clamp(face, -1, 1) * Math.PI) / 2) };
  }
  const way = Math.min(1, ((shown - HOPS.first) % HOPS.every) / HOPS.takes / 0.6);
  return { x: GLANCE * (0.45 + 0.55 * way), y: GLANCE * (0.55 * way - 0.3) };
}

export function initHomeShoebox(): void {
  const scene = document.querySelector<SVGSVGElement>('[data-shoebox]');
  if (scene === null) return;
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const mynt = scene.querySelector<SVGGElement>('.shoebox-mynt');
  const eyes = eyesIn(mynt);

  let range: [number, number] = [0, 1];
  /** Middle of his face on the page. */
  let face = 0;
  let parts: Animation[] = [];
  let shown = -1;
  let near = false;
  let frame = 0;
  let last = 0;

  const stopFrame = (): void => {
    if (frame !== 0) {
      cancelAnimationFrame(frame);
      frame = 0;
    }
    last = 0;
  };

  const draw = (now: number): void => {
    frame = 0;
    if (document.hidden || parts.length === 0 || range[1] <= range[0]) {
      last = 0;
      return;
    }
    const elapsed = last === 0 ? 16 : Math.min(now - last, 50);
    const goal = clamp((window.scrollY - range[0]) / (range[1] - range[0]), 0, 1);
    const before = shown;
    // Whoever jumps past it and comes back from below finds it open.
    shown = near && shown >= 0 ? follow(shown, goal, elapsed) : goal;
    for (const part of parts) part.currentTime = shown * TIMELINE_MS;
    if (near) {
      const half = window.innerHeight / 2;
      if (half > 0) eyes?.look(gazeAt(shown, (face - window.scrollY - half) / half));
      if (before >= 0 && before < HOPS.done && shown >= HOPS.done) eyes?.blink();
    }
    last = shown === goal ? 0 : now;
    if (shown !== goal) frame = requestAnimationFrame(draw);
  };
  const wake = (): void => {
    if (frame !== 0 || document.hidden || parts.length === 0) return;
    frame = requestAnimationFrame(draw);
  };

  // Everything above the box can change height: a font arrives, the language is
  // switched, the window is resized. A phone's browser bars do not, so the box
  // does not leap when they slide away in the middle of a scroll.
  if (typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(() => {
      const { bottom, height } = scene.getBoundingClientRect();
      if (height <= 0) return;
      const edge = bottom + window.scrollY;
      range = openingRange(edge, height, window.innerHeight);
      face = edge - height * 0.56;
      parts = scene.getAnimations({ subtree: true });
      wake();
    }).observe(document.body);
  }

  if (typeof IntersectionObserver !== 'undefined') {
    new IntersectionObserver(
      (entries) => {
        near = entries.at(-1)?.isIntersecting === true;
        if (!near) {
          stopFrame();
          if (scene.getBoundingClientRect().height <= 0) return;
        }
        // On its way in or out it is off screen, so it goes straight into place.
        shown = -1;
        wake();
      },
      { rootMargin: '10% 0px' },
    ).observe(scene);
  }

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stopFrame();
    else if (near) wake();
  });
  window.addEventListener('scroll', () => near && wake(), { passive: true });
}
