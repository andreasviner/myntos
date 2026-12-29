/**
 * Gives Mynt's eyes a group of their own in a drawing of him, so that he can
 * look at something (`home_mynt_eyes.ts`). He is drawn exactly as before.
 *
 * Used when the page is built. The browser only gets the finished drawing.
 */

import { COIN_GEOMETRY, MASCOT_EXPRESSIONS } from './mascot';

export function withEyes(
  svg: string,
  expression: keyof typeof MASCOT_EXPRESSIONS,
  cx: number = COIN_GEOMETRY.defaultCoinCx,
  cy: number = COIN_GEOMETRY.defaultCy,
): string {
  const face = MASCOT_EXPRESSIONS[expression](cx, cy);
  // In the faces used here the mouth is the last path, and the eyes come before it.
  const mouthIdx = face.lastIndexOf('<path');
  const eyes = mouthIdx > 0 ? face.slice(0, mouthIdx) : '';
  if (eyes === '' || !svg.includes(eyes)) throw new Error(`Found no ${expression} eyes to move`);
  return svg.replace(eyes, `<g class="mynt-eyes">${eyes}</g>`);
}
