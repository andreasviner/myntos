/**
 * Mynt at work on the analysis page: with a magnifying glass over a year of bars
 * (deep analysis), and on a pile of books with a ledger in his lap (KI auditor).
 *
 * Every angle and distance is worked out here, from the same coin, face and
 * tokens as the rest of the mascot. A scene is drawn in its resting pose. What the
 * parts have to move to get to another pose is given to
 * `styles/analyse-mynt.css` as custom properties, and that file only says when.
 * Without motion he simply stays in the resting pose.
 */

import { COIN_GEOMETRY, MASCOT_EXPRESSIONS, MASCOT_TOKENS, buildCoinChassis } from './mascot';

const t = MASCOT_TOKENS;

/** Both scenes have the same size and the same floor, so they can stand side by side. */
const VIEW = { width: 208, height: 172, floor: 163 };

interface Point {
  x: number;
  y: number;
}

const n = (value: number): string => String(Number(value.toFixed(1)));
const rad = (degrees: number): number => (degrees * Math.PI) / 180;
const go = ({ x, y }: Point, degrees: number, length: number): Point => ({
  x: x + Math.cos(rad(degrees)) * length,
  y: y + Math.sin(rad(degrees)) * length,
});
const angle = (from: Point, to: Point): number =>
  (Math.atan2(to.y - from.y, to.x - from.x) * 180) / Math.PI;
/** The shorter way round, so that nothing spins on its way to the next pose. */
const turn = (degrees: number): number => ((((degrees + 180) % 360) + 360) % 360) - 180;

let drawn = 0;
/** Two drawings on one page never share a clip, also when one of them is hidden. */
const nextId = (name: string): string => `analyse-${name}-${(drawn += 1)}`;

const line = (d: string, colour: string, width: number, extra = ''): string =>
  `<path d="${d}" stroke="${colour}" stroke-width="${width}"${extra} />`;
const limb = (d: string): string => line(d, t.limb, COIN_GEOMETRY.limbStroke);
const sheet = (d: string): string => `<path d="${d}" fill="${t.paper}" stroke="${t.ink}" stroke-width="2.4" />`;

/** The coin with the face he has when he looks down. The eyes can move, and look `gaze` to begin with. */
function coin({ x, y }: Point, gaze: Point, clipId: string): string {
  const { radius, rimOffsetRatio } = COIN_GEOMETRY;
  const chassis = buildCoinChassis({
    rimCx: x - Math.round(radius * rimOffsetRatio),
    coinCx: x,
    cy: y,
    radius,
    clipId,
  });
  const face = MASCOT_EXPRESSIONS.glanceDown(x, y);
  const mouth = face.lastIndexOf('<path');
  return (
    `${chassis}<g transform="translate(${n(gaze.x)} ${n(gaze.y)})"><g class="mynt-blikk">${face.slice(0, mouth)}</g></g>` +
    face.slice(mouth)
  );
}

function scene(name: string, moves: Record<string, string>, parts: string): string {
  const style = Object.entries(moves)
    .map(([key, value]) => `--${key}:${value}`)
    .join(';');
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" class="myntos-mascot analyse-mynt ${name}" viewBox="0 0 ${VIEW.width} ${VIEW.height}" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false" style="${style}">` +
    `${parts}</svg>`
  );
}

// ---------------------------------------------------------------------------
// The magnifying glass
// ---------------------------------------------------------------------------

/** The table with the year on it. */
const TABLE = { left: 9, right: 199, top: 98, bottom: 150 };
/** Twelve months. The middle of the first bar, the way to the next, and where they stand. */
const BARS = { first: 27, step: 14, base: 143, heights: [13, 18, 15, 21, 27, 22, 17, 24, 20, 26, 33, 29] };
/** How much bigger things are under the glass. */
const ZOOM = 1.8;
const GLASS = { radius: 21, hand: 36 };
/** He leans from the hip, which is behind the table. */
const LEANER = { coin: { x: 104, y: 57 }, hip: { x: 104, y: 137 } };
/** Where the right arm goes in behind the coin, seen from the middle of the coin. */
const SHOULDER = { x: 33, y: 8 };
const ARM = 50;

/**
 * Where the glass stops: which bar is in the middle of it, how high it is held,
 * which way the handle points, and how far he leans. `b` is the resting pose.
 */
const STOPS = {
  a: { bar: 1, y: 128, handle: 8, lean: -8 },
  m: { bar: 4, y: 124, handle: -8, lean: -2 },
  b: { bar: 7, y: 123, handle: -28, lean: 5 },
  n: { bar: 8, y: 124, handle: -36, lean: 7 },
  c: { bar: 10, y: 120, handle: -62, lean: 11 },
} as const;

type Stop = keyof typeof STOPS;

/** Everything that follows from where the glass is. */
export function lupePose(stop: Stop) {
  const { bar, y, handle, lean } = STOPS[stop];
  const { coin: rest, hip } = LEANER;
  const glass = { x: BARS.first + bar * BARS.step, y };
  const hand = go(glass, handle, GLASS.hand);
  const middle = go(hip, angle(hip, rest) + lean, hip.y - rest.y);
  const [c, s] = [Math.cos(rad(lean)), Math.sin(rad(lean))];
  const shoulder = {
    x: middle.x + SHOULDER.x * c - SHOULDER.y * s,
    y: middle.y + SHOULDER.x * s + SHOULDER.y * c,
  };
  const arm = angle(hand, shoulder);
  // The eyes are part of what leans, so the way to the glass is seen from there.
  const gaze = go({ x: 0, y: 0 }, angle(middle, glass) - lean, 1);
  const eyes = { x: gaze.x * 4.6, y: gaze.y * 3.6 };
  return { glass, handle, lean, middle, arm, armEnd: go(hand, arm, ARM), eyes };
}

function lupeMoves(): Record<string, string> {
  const rest = lupePose('b');
  const moves: Record<string, string> = { zoom: `${-ZOOM}` };
  for (const stop of ['a', 'm', 'c', 'n'] as const) {
    const to = lupePose(stop);
    moves[`x${stop}`] = `${n(to.glass.x - rest.glass.x)}px`;
    moves[`y${stop}`] = `${n(to.glass.y - rest.glass.y)}px`;
    moves[`h${stop}`] = `${n(to.handle - rest.handle)}deg`;
    moves[`k${stop}`] = `${n(turn(to.arm - to.handle - rest.arm + rest.handle))}deg`;
    moves[`l${stop}`] = `${n(to.lean - rest.lean)}deg`;
    moves[`e${stop}`] = `${n(to.eyes.x - rest.eyes.x)}px`;
    moves[`f${stop}`] = `${n(to.eyes.y - rest.eyes.y)}px`;
  }
  return moves;
}

/** The sheet with the bars: four quarters, which get their colour when he has seen them. He has not seen the last. */
function year(): string {
  const { left, right, top, bottom } = TABLE;
  const quarter = (from: number): string =>
    BARS.heights
      .slice(from, from + 3)
      .map((height, i) => `M${BARS.first + (from + i) * BARS.step} ${BARS.base}v${-height}`)
      .join('');
  const bars = [0, 3, 6, 9]
    .map((from, i) => {
      const d = quarter(from);
      return (
        line(d, t.mint, 7, ' opacity="0.45"') +
        line(d, t.coin, 7, ` class="lupe-sett-${i + 1}"${i === 3 ? ' opacity="0"' : ''}`)
      );
    })
    .join('');
  return (
    sheet(`M${left + 4} ${top}H${right - 4}q4 0 4 4V${bottom - 4}q0 4-4 4H${left + 4}q-4 0-4-4V${top + 4}q0-4 4-4z`) +
    `<g stroke-linecap="butt">${bars}</g>` +
    line(`M${left + 9} ${BARS.base}H${right - 9}`, t.ink, 2)
  );
}

export function myntMedLupe(): string {
  const clip = nextId('lupe');
  const { glass, handle, arm, lean, eyes } = lupePose('b');
  const { coin: middle, hip } = LEANER;
  const { left, right, bottom } = TABLE;
  const { floor } = VIEW;
  /** Something that goes where the glass goes. */
  const along = (parts: string): string =>
    `<g class="lupe-flytt"><g transform="translate(${glass.x} ${glass.y})">${parts}</g></g>`;
  const paper = year();

  return scene(
    'mynt-lupe',
    lupeMoves(),
    `<ellipse cx="${middle.x}" cy="${floor + 2.5}" rx="88" ry="5" fill="${t.shadow}" />` +
      limb(`M${middle.x - 13} ${bottom - 6}V${floor}h-7M${middle.x + 10} ${bottom - 6}V${floor}h7`) +
      line(`M${left + 16} ${bottom}l-5 ${floor - bottom}M${right - 16} ${bottom}l5 ${floor - bottom}`, t.ink, 3.4) +
      paper +
      // Both arms go in behind the coin, so they are still on him when he leans.
      limb('M31 104Q36 78 80 66') +
      along(
        `<g class="lupe-skaft"><g transform="rotate(${n(handle)}) translate(${GLASS.hand})">` +
          `<g class="lupe-arm"><g transform="rotate(${n(arm - handle)})">${limb(`M0 0Q${ARM / 2} 8 ${ARM} 0`)}</g></g></g></g>`,
      ) +
      `<g transform="translate(${hip.x} ${hip.y})"><g class="lupe-kropp"><g transform="rotate(${lean}) translate(${-hip.x} ${-hip.y})">` +
      `${coin(middle, eyes, nextId('mynt'))}</g></g></g>` +
      // The same sheet once more, bigger, and moved the other way while the glass moves.
      along(
        `<g class="lupe-skaft"><g transform="rotate(${n(handle)})">` +
          line(`M${GLASS.radius} 0H${GLASS.hand + 3}`, t.ink, 5) +
          `<circle cx="${GLASS.hand}" r="3.7" fill="${t.limb}" /></g></g>` +
          `<clipPath id="${clip}"><circle r="${GLASS.radius}" /></clipPath>` +
          `<g clip-path="url(#${clip})"><circle r="${GLASS.radius}" fill="${t.mintSoft}" />` +
          `<g class="lupe-bilde"><g transform="translate(${n(-ZOOM * glass.x)} ${n(-ZOOM * glass.y)}) scale(${ZOOM})">${paper}</g></g>` +
          `<circle r="${GLASS.radius}" fill="${t.mint}" opacity="0.14" /></g>` +
          `<circle r="${GLASS.radius}" stroke="${t.ink}" stroke-width="3.6" />` +
          line('M-14.5-3.5A15 15 0 0 1-4-14.5', t.eyeGlint, 2.6),
      ),
  );
}

// ---------------------------------------------------------------------------
// The ledger
// ---------------------------------------------------------------------------

/**
 * One open ledger page seen from the top of the spine; the left page is its mirror.
 * Kept crisp and gently arched so the open book reads cleanly on the auditor's desk.
 */
const PAGE = { width: 54, shape: 'M0 2C16 -1 38 -1 54 1V38C38 36 16 36 0 39Z' };
const DESK = { left: 10, right: 198, top: 141, bottom: 150 };
const BOOK = { x: 82, y: 98 };
const READER = { x: 82, y: 56 };
/** The lines he reads, and the margin where every other line gets a small pencil tick. */
const LINES = { from: 8, to: 35, tick: 43, first: 9, step: 7.5, count: 4 };
/** The upper arm, and from the elbow to the tip of the pencil. */
const REACH = { shoulder: { x: 118, y: 65 }, upper: 31, fore: 39 };

/** Where the pencil is when he is at a line, counted from the top. */
const lineAt = (i: number): Point => ({
  x: BOOK.x + LINES.tick + 2,
  y: BOOK.y + LINES.first + i * LINES.step - 1.5,
});
/** The tip of the pencil: by each line, at the edge of the page, and halfway over with it. `l3` is the resting pose. */
const TIPS = {
  // The first line gets no tick, so he does not have to fold the arm all the way up to it.
  l1: lineAt(0.7),
  l2: lineAt(1),
  l3: lineAt(2),
  l4: lineAt(3),
  g: { x: BOOK.x + PAGE.width - 4, y: BOOK.y + 24 },
  o: { x: BOOK.x + 16, y: BOOK.y + 7 },
};

/** The angles of the upper arm and the forearm that put the pencil there, with the elbow out to the side. */
export function bokPose(place: keyof typeof TIPS) {
  const { shoulder, upper: bone, fore: reach } = REACH;
  const tip = TIPS[place];
  const away = Math.hypot(tip.x - shoulder.x, tip.y - shoulder.y);
  const inner = Math.acos((bone * bone + away * away - reach * reach) / (2 * bone * away));
  const upper = angle(shoulder, tip) - (inner * 180) / Math.PI;
  const elbow = go(shoulder, upper, bone);
  const fore = angle(elbow, tip);
  return { tip, upper, fore, pencil: go(elbow, fore, reach) };
}

function bokMoves(): Record<string, string> {
  const rest = bokPose('l3');
  const moves: Record<string, string> = { linje: `${LINES.step}px` };
  for (const place of ['l1', 'l2', 'l4', 'g', 'o'] as const) {
    const to = bokPose(place);
    moves[`u${place}`] = `${n(turn(to.upper - rest.upper))}deg`;
    moves[`v${place}`] = `${n(turn(to.fore - to.upper - rest.fore + rest.upper))}deg`;
  }
  return moves;
}

const text = (): string =>
  Array.from({ length: LINES.count }, (_, i) => {
    const y = n(LINES.first + i * LINES.step);
    return `M${LINES.from} ${y}H${LINES.to - (i % 3) * 4}`;
  }).join('');
const tick = (i: number): string => `M${LINES.tick - 2} ${n(LINES.first + i * LINES.step)}l1.6 1.8 3-3.8`;

/** A page he has been through. It is the same one before, during and after it is turned. */
const readPage = (mirrored: boolean): string => {
  const marks = line(text(), t.paperLine, 2.2) + line(tick(1) + tick(3), t.ink, 1.5);
  return (
    `<g${mirrored ? ' transform="scale(-1 1)"' : ''}>${sheet(PAGE.shape)}</g>` +
    (mirrored ? `<g transform="translate(${-PAGE.width + 2})">${marks}</g>` : marks)
  );
};

export function myntLeserBok(): string {
  const { floor } = VIEW;
  const { left, right, top, bottom } = DESK;
  const { shoulder, upper } = REACH;
  const { upper: up, fore } = bokPose('l3');
  /** Half the bend of the elbow. Both halves of the arm leave it the same way, so it is round. */
  const bend = go({ x: 0, y: 0 }, (fore - up) / 2, 11);

  const ledger = (x: number, y: number, width: number, height: number, fill: string, stripe: string): string =>
    `<rect x="${x}" y="${y}" width="${width}" height="${height}" rx="2.2" fill="${fill}" stroke="${t.ink}" stroke-width="2.2" />` +
    line(`M${x + 6} ${n(y + height / 2)}h${n(width * 0.24)}`, stripe, 2.4);

  const stack =
    ledger(151, top - 11, 41, 11, t.coin, t.mint) +
    ledger(153, top - 21, 37, 10, t.mintSoft, t.coin) +
    `<rect x="156" y="${top - 27}" width="31" height="6" rx="1.6" fill="${t.paper}" stroke="${t.ink}" stroke-width="2" />`;

  return scene(
    'mynt-bok',
    bokMoves(),
    `<ellipse cx="104" cy="${floor + 2.5}" rx="88" ry="5" fill="${t.shadow}" />` +
      // Legs stand cleanly under the desk, matching myntMedLupe.
      limb(`M${READER.x - 12} ${bottom - 4}V${floor}h-7M${READER.x + 11} ${bottom - 4}V${floor}h7`) +
      // Matching auditor's desk legs and crisp tabletop slab.
      line(`M${left + 16} ${bottom}l-5 ${floor - bottom}M${right - 16} ${bottom}l5 ${floor - bottom}`, t.ink, 3.4) +
      sheet(
        `M${left + 4} ${top}H${right - 4}q4 0 4 4V${bottom - 4}q0 4-4 4H${left + 4}q-4 0-4-4V${top + 4}q0-4 4-4z`,
      ) +
      // Tidy stack of audited ledgers on the right edge of the desk.
      stack +
      // Left arm reaches smoothly from behind the coin to steady the left page.
      limb(`M${READER.x - 36} ${READER.y + 12}Q24 80 28 104`) +
      // Mynt's coin sits cleanly above the open ledger with full face clarity.
      `<g class="bok-kropp">${coin(READER, { x: 1.8, y: 2.6 }, nextId('mynt'))}</g>` +
      // Open hardcover ledger book resting squarely on the tabletop.
      `<g transform="translate(${BOOK.x} ${BOOK.y})">` +
      `<path d="M-58 3Q-58 0 -55 0H-2L0 2L2 0H55Q58 0 58 3V41Q58 43 55 43H3Q0 45 -3 43H-55Q-58 43 -58 41Z" fill="${t.coin}" stroke="${t.ink}" stroke-width="2.4" />` +
      // Subtle paper-block edge under the open spread for crisp 3D book volume.
      `<path d="M-54 38C-38 39 -16 39 0 41C16 39 38 39 54 38V41C38 41.5 16 41.5 0 43C-16 41.5 -38 41.5 -54 41Z" fill="${t.mintSoft}" stroke="${t.ink}" stroke-width="1.8" />` +
      readPage(true) +
      sheet(PAGE.shape) +
      line('M0 2V39', t.ink, 2) +
      `<path class="bok-linje" d="M${LINES.from - 1} ${n(LINES.first + 2 * LINES.step)}H${LINES.to + 1}" stroke="${t.mint}" stroke-width="5.8" opacity="0.55" />` +
      line(text(), t.paperLine, 2.2) +
      line(tick(1), t.ink, 1.5, ' class="bok-hake-2"') +
      line(tick(3), t.ink, 1.5, ' class="bok-hake-4" opacity="0"') +
      `<g class="bok-blad-opp" opacity="0">${readPage(false)}</g>` +
      `<g class="bok-blad-ned" opacity="0">${readPage(true)}</g>` +
      `</g>` +
      // Left hand resting neatly on the page edge.
      `<circle cx="29" cy="105" r="3.6" fill="${t.limb}" />` +
      // Right arm with articulated elbow and auditor's pencil.
      `<g transform="translate(${shoulder.x} ${shoulder.y})"><g class="bok-overarm"><g transform="rotate(${n(up)})">` +
      limb(`M0 0Q${n(upper - bend.x)} ${n(-bend.y)} ${upper} 0`) +
      `<g transform="translate(${upper})"><g class="bok-underarm"><g transform="rotate(${n(fore - up)})">` +
      line('M18 13L35 2', t.gold, 4.2) +
      line('M35 2L39 0', t.ink, 2.4) +
      limb(`M0 0Q${n(bend.x)} ${n(-bend.y)} 25 8`) +
      `</g></g></g></g></g></g>`,
  );
}
