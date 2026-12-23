/**
 * The shoebox of receipts on the signed-out front page, drawn as flat SVG by the
 * same hand as the mascot: same unit, same line weight, same tokens.
 *
 * It is drawn open, the way it ends up. Each part that moves has a class of its
 * own, and `styles/home-shoebox.css` holds the way there. Three layers, from the
 * back: what the loose receipts pass in front of, the receipts themselves (in
 * `HomeShoebox.astro`), and what they pass behind.
 */

import { withEyes } from './home_mynt_face';
import { COIN_GEOMETRY, MASCOT_EXPRESSIONS, MASCOT_TOKENS, buildCoinChassis } from './mascot';

/** Front wall: left edge, rim, width and the ground it stands on. */
const WALL = { x: 40, rim: 142, width: 240, ground: 240 };
/** Wider than the box, and tilted because the pile will not let it shut. */
const LID = { x: 18, y: 112, width: 262, height: 30, tilt: -12 };
/** `reach` is how high above his middle the arm that holds the lid goes. */
const MYNT = { cx: 146, cy: 112, tilt: 3, reach: 56 };

const n = (value: number): string => String(Number(value.toFixed(1)));

/**
 * The outline of a till receipt: two soft corners on top, and an edge torn
 * against the cutter at the bottom. The teeth are uneven on purpose, but the same
 * every time for the same `seed`, so a rebuild never changes the drawing.
 */
export function receiptOutline(width: number, height: number, seed = 1): string {
  const count = Math.max(4, Math.round(width / 6.4));
  const step = width / count;
  let random = seed;
  const next = (): number => {
    random = (random * 16807) % 2147483647;
    return (random % 1000) / 1000;
  };
  let edge = '';
  for (let i = 1; i <= count; i += 1) {
    const right = width - step * (i - 1);
    const last = i === count;
    const dip = height - 6.4 * (0.5 + next() * 0.24);
    const tip = height - (last ? 0 : 1.28 * next());
    edge += ` L ${n(right - step / 2)} ${n(dip)} L ${n(last ? 0 : right - step)} ${n(tip)}`;
  }
  return `M 0 2 Q 0 0 2 0 H ${n(width - 2)} Q ${n(width)} 0 ${n(width)} 2 V ${n(height)}${edge} Z`;
}

/** A receipt with item and amount as two strokes per line. Placed by its top left corner. */
export function receipt(width: number, height: number, lines: number, seed: number): string {
  let print = '';
  for (let i = 0; i < lines; i += 1) {
    const y = 13 + i * 9;
    const end = width * [0.58, 0.44, 0.52][i % 3]!;
    print += `M 8 ${y} H ${n(end)} M ${n(width - 17)} ${y} H ${n(width - 8)} `;
  }
  return (
    `<path class="shoebox-paper" d="${receiptOutline(width, height, seed)}" />` +
    `<path class="shoebox-print" d="${print.trim()}" />`
  );
}

/** The receipts that stay in the box: middle of the bottom edge, size and tilt. */
const STANDING = [
  { x: 113, y: 172, width: 54, height: 87, tilt: -24, lines: 5, seed: 5 },
  { x: 224, y: 168, width: 66, height: 101, tilt: 7, lines: 6, seed: 3 },
  { x: 241, y: 172, width: 54, height: 78, tilt: 23, lines: 5, seed: 9 },
];

const standing = STANDING.map(
  ({ x, y, width, height, tilt, lines, seed }) =>
    `<g class="shoebox-standing" style="transform-origin: ${x}px ${y}px; --upright: ${-tilt}deg">` +
    `<g transform="translate(${n(x - width / 2)} ${y - height}) rotate(${tilt} ${width / 2} ${height})">` +
    `${receipt(width, height, lines, seed)}</g></g>`,
).join('');

const limb = (d: string): string =>
  `<path d="${d}" stroke="${MASCOT_TOKENS.limb}" stroke-width="${COIN_GEOMETRY.limbStroke}" />`;

function mynt(): string {
  const { cx, cy, tilt, reach } = MYNT;
  const { radius, rimOffsetRatio } = COIN_GEOMETRY;
  const rimCx = cx - Math.round(radius * rimOffsetRatio);
  const coin =
    buildCoinChassis({ rimCx, coinCx: cx, cy, radius, clipId: 'mynt-shoebox' }) +
    MASCOT_EXPRESSIONS.happy(cx, cy);
  return (
    `<g class="shoebox-mynt">` +
    // The raised arm ends behind the lid: he is holding it open.
    limb(`M ${cx + 40} ${cy - 2} Q ${cx + 60} ${cy - 12} ${cx + 60} ${cy - reach}`) +
    `<g transform="rotate(${tilt} ${cx} ${cy})">${withEyes(coin, 'happy', cx, cy)}</g></g>`
  );
}

/** Bar widths and gaps, in units. Reads as a price label, encodes nothing. */
const BARCODE = [2, 1.6, 1, 1.4, 3, 1.6, 1, 1.2, 1, 2, 2, 1.4, 4, 1.6, 1, 1.4, 2, 1.6, 1, 1.2, 3];

function label(): string {
  let at = 0;
  let bars = '';
  BARCODE.forEach((size, i) => {
    if (i % 2 === 0) bars += `M ${n(at)} 0 h ${size} v 12 h ${-size} Z `;
    at += size;
  });
  return (
    `<g transform="translate(${WALL.x + 20} ${WALL.rim + 24})">` +
    `<rect class="shoebox-paper" width="96" height="54" rx="2.5" />` +
    `<text class="shoebox-label" x="11" y="23">Bilag</text>` +
    `<path class="shoebox-barcode" d="${bars.trim()}" transform="translate(11 32)" /></g>`
  );
}

/** What the loose receipts pass in front of on their way out. */
export function shoeboxBack(): string {
  const { x, rim, width } = WALL;
  const right = x + width;
  return (
    `<path class="shoebox-inside" d="M ${x} ${rim} L ${x + 14} ${rim - 17} H ${right - 14} L ${right} ${rim} Z" />` +
    standing +
    mynt()
  );
}

/** The front wall, what hangs on it, Mynt's other hand, and the lid. */
export function shoeboxFront(): string {
  const { x, rim, width, ground } = WALL;
  const { cx, cy } = MYNT;
  const right = x + width;
  return (
    `<path class="shoebox-wall" d="M ${x} ${rim} H ${right} L ${right - 3} ${ground - 3} Q ${right - 3} ${ground} ${right - 6} ${ground} H ${x + 6} Q ${x + 3} ${ground} ${x + 3} ${ground - 3} Z" />` +
    label() +
    `<g transform="translate(208 ${rim - 8}) rotate(-3 24 66)">${receipt(48, 66, 5, 11)}</g>` +
    `<g class="shoebox-hand">${limb(`M ${cx - 50} ${cy + 9} Q ${cx - 61} ${cy + 16} ${cx - 59} ${rim + 9}`)}</g>` +
    `<g class="shoebox-lid" style="transform-origin: ${LID.x}px ${LID.y}px">` +
    `<rect x="${LID.x}" y="${LID.y - LID.height}" width="${LID.width}" height="${LID.height}" rx="3" transform="rotate(${LID.tilt} ${LID.x} ${LID.y})" /></g>`
  );
}
