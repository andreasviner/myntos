/**
 * Mynt beside the question box on the signed-in overview, drawn when the page is
 * built: the figure with joints, his sparkles, and the letters for when he sleeps.
 */

import { COIN_GEOMETRY, MASCOT_PROPS } from './mascot';
import { renderMynt, sleepLetters } from './mynt_art';

export const renderOverviewMynt = (): string =>
  renderMynt({
    viewBox: `0 0 ${COIN_GEOMETRY.viewBoxWidth} ${COIN_GEOMETRY.viewBoxHeight}`,
    hook: 'data-mynt-overview',
    clipId: 'overview-mynt',
    behind: `<g class="mynt-sparkles">${MASCOT_PROPS.kiSparkles()}</g>${sleepLetters()}`,
  });
