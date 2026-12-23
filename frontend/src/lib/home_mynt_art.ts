/**
 * Mynt beside the question box on the signed-in overview, drawn when the page is
 * built: the figure with joints, his sparkles, and the letters for when he sleeps.
 */

import { COIN_GEOMETRY, MASCOT_PROPS, MASCOT_TOKENS } from './mascot';
import { renderMynt } from './mynt_art';

/** Where each «z» starts, and how big it is. They get bigger on their way up. */
const LETTERS = [
  { x: 154, y: 74, size: 8 },
  { x: 167, y: 58, size: 11 },
  { x: 184, y: 38, size: 14 },
] as const;

const letters = LETTERS.map(
  ({ x, y, size }) =>
    `<path class="mynt-z" d="M ${x} ${y} H ${x + size} L ${x} ${y + size} H ${x + size}" stroke="${MASCOT_TOKENS.coin}" stroke-width="${size / 4 + 0.6}" stroke-linecap="round" stroke-linejoin="round" />`,
).join('');

export const renderOverviewMynt = (): string =>
  renderMynt({
    viewBox: `0 0 ${COIN_GEOMETRY.viewBoxWidth} ${COIN_GEOMETRY.viewBoxHeight}`,
    hook: 'data-mynt-overview',
    clipId: 'overview-mynt',
    behind: `<g class="mynt-sparkles">${MASCOT_PROPS.kiSparkles()}</g>${letters}`,
  });
