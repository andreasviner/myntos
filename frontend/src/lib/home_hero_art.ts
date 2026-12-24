/**
 * Artwork for the signed-out front page hero: the coin-edge disc, and Mynt on it.
 * This module only runs when the page is built.
 */

import { HAND_UP } from './mynt_acts';
import { confetti, renderMynt, sleepLetters } from './mynt_art';

/** The disc's own drawing: the ticks run from the outer edge and 11 units in. */
export const DISC = { size: 400, edge: 199, tickDepth: 11, ticks: 120 } as const;

/**
 * The mint disc with a milled edge: short, even ticks all the way round.
 *
 * One dashed circle draws every tick. `pathLength` makes the pattern an exact
 * whole number of ticks, so there is no seam, and turning the ring a whole
 * number of ticks lands on the same picture.
 */
export function renderMilledDisc(): string {
  const c = DISC.size / 2;
  const r = DISC.edge - DISC.tickDepth / 2;
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" class="hero-disc" viewBox="0 0 ${DISC.size} ${DISC.size}" fill="none" aria-hidden="true" focusable="false">` +
    `<circle class="hero-disc-face" cx="${c}" cy="${c}" r="${DISC.edge}" />` +
    `<circle class="hero-disc-ticks" data-hero-ticks="${DISC.ticks}" cx="${c}" cy="${c}" r="${r}" stroke-width="${DISC.tickDepth}" pathLength="${DISC.ticks * 100}" stroke-dasharray="26 74" />` +
    `</svg>`
  );
}

/**
 * The square of the mascot's own drawing that fills the disc exactly. It is
 * centred between the resting arm and the waving hand, which puts the hand on the
 * rim of the disc.
 */
const FRAME = { cx: 116, cy: 112, half: 78 };

/** Mynt with his hand in the air. Without a script this is all of him. */
export const renderHeroMynt = (): string =>
  renderMynt({
    viewBox: `${FRAME.cx - FRAME.half} ${FRAME.cy - FRAME.half} ${FRAME.half * 2} ${FRAME.half * 2}`,
    hook: 'data-hero-mynt',
    clipId: 'hero-mynt',
    pose: HAND_UP,
    behind: confetti() + sleepLetters(),
  });
