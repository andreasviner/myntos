/**
 * Mynt drawn with every part that moves in a group of its own.
 *
 * Everything is drawn from the tokens, faces and props in `mascot.ts`, so he can
 * never drift from the figure on the other pages. This module only runs when the
 * page is built. The joints are in `mynt_rig.ts`, and `mynt_stage.ts` moves them.
 */

import {
  COIN_GEOMETRY,
  MASCOT_EXPRESSIONS,
  MASCOT_PROPS,
  MASCOT_TOKENS,
  buildCoinChassis,
} from './mascot';
import { KEYS } from './mynt_acts';
import { CONFETTI } from './mynt_actor';
import { REST, draw, figure } from './mynt_rig';
import type { Pose } from './mynt_rig';

const t = MASCOT_TOKENS;

/** Replaces a piece of a drawing that has to be there, or stops the build. */
function swap(svg: string, piece: string | RegExp, by: string): string {
  const next = svg.replace(piece, by);
  if (next === svg) throw new Error(`The mascot no longer has the piece that moves: ${piece}`);
  return next;
}

/** A prop without the place and tilt it has in the still poses. */
const loose = (svg: string): string => swap(svg, /translate\([^)]*\) rotate\([^)]*\)/, '');

const limb = (part: string, d: string): string =>
  `<path data-mynt="${part}" d="${d}" stroke="${t.limb}" stroke-width="${COIN_GEOMETRY.limbStroke}" stroke-linecap="round" stroke-linejoin="round" />`;

function receipt(): string {
  // The check is drawn while he looks at it.
  return swap(
    loose(MASCOT_PROPS.bilag()),
    '<path d="M 10 17 L 15 22 L 25 11"',
    '<path data-mynt="check" pathLength="1" stroke-dasharray="1" stroke-dashoffset="1" opacity="0" d="M 10 17 L 15 22 L 25 11"',
  );
}

function calculator(): string {
  const lit = KEYS.map(({ x, y }, key) =>
    key < KEYS.length - 1
      ? `<circle data-mynt="key" cx="${x}" cy="${y}" r="3.4" fill="${t.mint}" opacity="0" />`
      : `<line data-mynt="key" x1="15" y1="${y}" x2="24" y2="${y}" stroke="${t.mint}" stroke-width="5.4" stroke-linecap="round" opacity="0" />`,
  ).join('');
  // Three figures on the display, and then a check when he presses the last key.
  const figures = [9, 12.6, 16.2]
    .map(
      (x) =>
        `<line data-mynt="figure" x1="${x}" y1="7.8" x2="${x}" y2="11.2" stroke="${t.ink}" stroke-width="2" stroke-linecap="round" opacity="0" />`,
    )
    .join('');
  const answer = `<path data-mynt="figure" d="M 19.8 9.6 L 21.3 11.1 L 24 7.7" stroke="${t.coin}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" opacity="0" />`;
  return loose(MASCOT_PROPS.calculator()) + lit + figures + answer;
}

/** The plane on its own. Its trail is drawn behind it while it flies. */
function plane(): string {
  const svg = MASCOT_PROPS.paperPlane();
  return loose(svg.slice(svg.indexOf('<g ')));
}

/** Thrown when the year is closed. Drawn first, so that it comes from behind him. */
export function confetti(): string {
  const colours = [t.mint, t.gold, t.coin];
  return CONFETTI.map((_, i) => {
    const colour = colours[i % colours.length];
    return i % 3 === 2
      ? `<circle data-mynt="piece" r="2.7" fill="${colour}" opacity="0" />`
      : `<line data-mynt="piece" y1="-4" y2="4" stroke="${colour}" stroke-width="3" stroke-linecap="round" opacity="0" />`;
  }).join('');
}

/** Where each «z» starts, and how big it is. They get bigger on their way up. */
const SLEEP_LETTERS = [
  { x: 154, y: 74, size: 8 },
  { x: 167, y: 58, size: 11 },
  { x: 184, y: 38, size: 14 },
] as const;

/** Rising «z» marks shown by CSS (`[data-asleep] .mynt-z`) when he dozes off. */
export function sleepLetters(): string {
  const paths = SLEEP_LETTERS.map(
    ({ x, y, size }) =>
      `<path class="mynt-z" d="M ${x} ${y} H ${x + size} L ${x} ${y + size} H ${x + size}" stroke="${t.coin}" stroke-width="${size / 4 + 0.6}" stroke-linecap="round" stroke-linejoin="round" />`,
  ).join('');
  return `<g class="mynt-zs">${paths}</g>`;
}

export interface MyntOptions {
  /** The part of the mascot's own drawing that is shown, as an SVG `viewBox`. */
  viewBox: string;
  /** The name a script finds him by, as an attribute without a value. */
  hook: string;
  /** Has to be the only one of its kind in the document. */
  clipId: string;
  /** How he stands before any script runs, and without one. */
  pose?: Partial<Pose>;
  /** Drawn behind him, and drawn in front of him. */
  behind?: string;
  front?: string;
}

export function renderMynt({ viewBox, hook, clipId, pose: given, behind = '', front = '' }: MyntOptions): string {
  const { defaultCoinCx: cx, defaultCy: cy, radius, rimOffsetRatio } = COIN_GEOMETRY;
  const pose = { ...REST, ...given };
  const at = draw(pose, figure(pose, null), null);
  const face = MASCOT_EXPRESSIONS.happy(cx, cy);
  const eyes = face.slice(0, face.lastIndexOf('<path'));
  const joy = MASCOT_EXPRESSIONS.celebrate(cx, cy);
  /** Peaceful curved closed eyelids shown when blinking, yawning, or asleep (no eye glints). */
  const closed =
    `<path d="M ${cx - 17} ${cy - 4.5} Q ${cx - 12} ${cy + 1.5} ${cx - 7} ${cy - 4.5}" fill="none" stroke="${t.eye}" stroke-width="3.2" stroke-linecap="round" />` +
    `<path d="M ${cx + 7} ${cy - 4.5} Q ${cx + 12} ${cy + 1.5} ${cx + 17} ${cy - 4.5}" fill="none" stroke="${t.eye}" stroke-width="3.2" stroke-linecap="round" />`;
  const held = (name: string, svg: string): string =>
    `<g data-mynt-prop="${name}" display="none">${svg}</g>`;
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" class="myntos-mascot" viewBox="${viewBox}" fill="none" aria-hidden="true" focusable="false" ${hook}>` +
    `<ellipse data-mynt="shadow" rx="33" ry="5.5" fill="${t.shadow}" transform="${at.shadow}" />` +
    behind +
    `<path data-mynt="trail" stroke="${t.mint}" stroke-width="2.4" stroke-dasharray="4 4" stroke-linecap="round" />` +
    // What he reaches for behind his back is behind the coin, and so are his arms.
    `<g data-mynt-layer="behind">` +
    limb('legLeft', at.legLeft) +
    limb('legRight', at.legRight) +
    limb('armLeft', at.armLeft) +
    limb('armRight', at.armRight) +
    `<g data-mynt="held">${held('receipt', receipt())}${held('calculator', calculator())}${held('plane', plane())}</g>` +
    `</g>` +
    `<g data-mynt="body" transform="${at.body}">` +
    buildCoinChassis({
      rimCx: cx - Math.round(radius * rimOffsetRatio),
      coinCx: cx,
      cy,
      radius,
      clipId,
    }) +
    `<g data-mynt="eyes" transform="${at.eyes}">${eyes}</g>` +
    `<g data-mynt="closed" display="none">${closed}</g>` +
    `<g data-mynt="joy" display="none">${joy.slice(0, joy.lastIndexOf('<path'))}</g>` +
    `<path data-mynt="mouth" d="${at.mouth}" fill="${t.eye}" fill-opacity="0" stroke="${t.eye}" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round" />` +
    `</g>` +
    `<g data-mynt-layer="front"></g>` +
    `<g data-mynt="flying" display="none">${plane()}</g>` +
    `<g data-mynt="waves" transform="${at.waves}">${MASCOT_PROPS.wave()}</g>` +
    front +
    `</svg>`
  );
}
