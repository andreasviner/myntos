/**
 * What Mynt does on the signed-out front page: he waves, and does the four jobs in
 * the lead sentence. What he does on the signed-in overview is made of the same
 * pieces, in `mynt_overview_acts.ts`.
 *
 * An act is a list of moments. Each one says where some of his joints should go
 * from then on. The springs in `mynt_rig.ts` do the rest, so the numbers here are
 * where he is heading and never where he is. Joints that are not named stay on
 * their way to where they were last sent.
 */

import { GRIPS, REST } from './mynt_rig';
import type { Pose, Prop } from './mynt_rig';

export type Cue =
  | { take: Prop }
  | { drop: true }
  | { throwPlane: true }
  | { approve: true }
  | { press: number }
  | { clear: true }
  | { front: boolean }
  | { finger: boolean }
  | { happy: boolean }
  | { confetti: true }
  | { waving: boolean };

export interface Moment {
  /** Milliseconds from the start of the act. */
  at: number;
  to?: Partial<Pose>;
  cue?: Cue;
}

export type Act = readonly Moment[];

/**
 * How fast he plays them. The times in the acts are written for 1, so this is the
 * one number to change to make him calmer or quicker. The lead sentence follows.
 */
export const PACE = 0.5;

/** Every joint back to where he stands, except those that are given. */
export const stand = (rest: Partial<Pose> = {}): Pose => ({ ...REST, ...rest });

/** The hand in the air. This is also the still picture of him. */
export const HAND_UP: Partial<Pose> = { r1: -22, r2: -84, tilt: -5 };
/** The hand behind his back, where he keeps his things. */
export const BEHIND: Partial<Pose> = { r1: 112, r2: 204 };
/** Something held up beside him, and something held out at his side. */
export const HOLD_UP: Partial<Pose> = { r1: 30, r2: -76 };
const HOLD_OUT: Partial<Pose> = { r1: 8, r2: 60 };
/** The right hand under the calculator, where it holds it on the way in and out. */
const UNDER: Partial<Pose> = { kx: GRIPS.calculator.right.x, ky: GRIPS.calculator.right.y };

export const blink = (at: number): Act => [
  { at, to: { lid: 1 } },
  { at: at + 85, to: { lid: 0 } },
];

export const inOrder = (...parts: (Moment | Act)[]): Act =>
  parts.flat().sort((a, b) => a.at - b.at) as Act;

/** The hand swings from the elbow, and the rest of him leans a little against it. */
export const swings = (from: number, sizes: readonly number[]): Act =>
  sizes.map((size, i) => {
    const way = i % 2 === 0 ? -1 : 1;
    return {
      at: from + i * 160,
      to: { r2: -84 + way * size, r1: -22 + way * size * 0.18, tilt: -5 - way * size * 0.05 },
    };
  });

export const wave: Act = inOrder(
  { at: 0, to: stand({ ...HAND_UP, md: 9 }), cue: { waving: true } },
  swings(60, [40, 42, 38, 26]),
  blink(480),
  { at: 710, to: { ...HAND_UP } },
  { at: 840, cue: { waving: false } },
  { at: 920, to: stand() },
);

/** Pulls a receipt from behind his back, looks it over and approves it. */
const bilag: Act = inOrder(
  { at: 0, to: stand({ ...BEHIND, tilt: 4, by: 2, bx: 1, ex: 2.6, ey: 1.5, md: 5, mw: 7, turn: -10 }) },
  { at: 270, cue: { take: 'receipt' } },
  { at: 280, to: { ...HOLD_UP, tilt: -6, by: -2, bx: -1, ex: 2.8, ey: -0.6, turn: 9 } },
  { at: 560, to: { turn: 0 } },
  { at: 660, to: { turn: 8, by: 0, tilt: -3 } },
  { at: 780, cue: { approve: true } },
  { at: 820, to: { by: 2.4, tilt: 1, ey: 0.4 } },
  { at: 960, to: { by: -1, tilt: -3, ex: 0, ey: 0, md: 9, mw: 10 } },
  blink(1100),
  { at: 1330, to: { ...BEHIND, tilt: 2, ex: 1.6, ey: 0.8, turn: -6 } },
  { at: 1580, cue: { drop: true } },
  { at: 1600, to: stand() },
);

/** Pulls out a paper plane, takes aim, and throws it. */
const faktura: Act = inOrder(
  { at: 0, to: stand({ ...BEHIND, tilt: 3, by: 2, ex: 2.6, ey: 1.4, md: 5, mw: 7, turn: -20 }) },
  { at: 230, cue: { take: 'plane' } },
  { at: 240, to: { r1: 2, r2: -80, tilt: -4, by: -1.5, ex: 2.8, ey: -2, turn: -6, md: 7, mw: 8 } },
  // Back with the arm, and down in the knees.
  { at: 560, to: { r1: -48, r2: -138, l1: 176, l2: 120, tilt: -11, bx: -4, by: 3.5, ey: -2.6, turn: -16, md: 3, mw: 6 } },
  { at: 800, to: { r1: -20, r2: -26, l1: 118, l2: 62, tilt: 9, bx: 4, by: -2.5, rfx: 6, turn: -10, md: 8, mw: 9 } },
  { at: 865, cue: { throwPlane: true } },
  { at: 1010, to: { r1: 6, r2: -34, ex: 4, ey: -3 } },
  { at: 1200, to: { ...REST, r1: 26, r2: 40, tilt: 1, by: -1.5, ex: 3.8, ey: -4.2, md: 9, mw: 10 } },
  { at: 1540, to: stand() },
  blink(1560),
);

/** Where the keys he presses are on the calculator, and the last one is «=». */
export const KEYS = [
  { x: 9, y: 21 },
  { x: 23, y: 21 },
  { x: 16, y: 28 },
  { x: 19.5, y: 34.5 },
] as const;

const FIRST_PRESS = 900;
const PRESS_EVERY = 165;

/** The finger is over the key, goes down on it at the time given, and comes up again. */
export const press = (key: number, at: number): Act => {
  const { x, y } = KEYS[key]!;
  return [
    { at: at - 100, to: { kx: x + 2, ky: y - 4 } },
    { at: at - 45, to: { kx: x + 1, ky: y + 1, by: 1.2 } },
    { at, cue: { press: key } },
    { at: at + 40, to: { by: 0.2 } },
  ];
};
const presses: Act = KEYS.flatMap((_, key) => press(key, FIRST_PRESS + key * PRESS_EVERY));

/** Pulls out a calculator, holds it in front of him with one hand and uses the other. */
export const lonn: Act = inOrder(
  { at: 0, to: stand({ ...BEHIND, tilt: 4, by: 2, ex: 2.6, ey: 1.5, md: 5, mw: 7, turn: -8, ...UNDER }) },
  { at: 240, cue: { take: 'calculator' } },
  { at: 250, to: { ...HOLD_OUT, tilt: -5, by: -2, ex: 3, ey: 0.6, turn: 10 } },
  { at: 500, cue: { front: true } },
  { at: 510, to: { own: 1, px: 115, py: 157, turn: -5, lOn: 1, rOn: 1, tilt: 2, by: 0, ex: 0.6, ey: 2.8, md: 4, mw: 6 } },
  // The hand comes round the edge, and the finger on top.
  { at: 700, to: { kx: 32, ky: 26 } },
  { at: 790, cue: { finger: true } },
  presses,
  { at: 1440, to: { kx: 31, ky: 24, ex: 0, ey: 0, md: 9, mw: 10, tilt: -5, by: -2, py: 153, turn: 4 } },
  blink(1560),
  { at: 1870, cue: { finger: false } },
  { at: 1880, to: { ...HOLD_OUT, ...UNDER, own: 0, lOn: 0, tilt: -2, by: 0, turn: 8, ex: 2 } },
  { at: 2100, cue: { front: false } },
  { at: 2110, to: { ...BEHIND, rOn: 0, tilt: 2, ey: 0.8, turn: -6 } },
  { at: 2340, cue: { drop: true } },
  { at: 2350, to: stand() },
);

export const ARMS_UP: Partial<Pose> = { r1: -30, r2: -82, l1: 210, l2: 262 };
const IN_THE_AIR: Partial<Pose> = { rfx: 9, rfy: -17, lfx: -9, lfy: -17, toe: 42 };
export const ON_THE_GROUND: Partial<Pose> = { rfx: 0, rfy: 0, lfx: 0, lfy: 0, toe: 0 };

/** Down in the knees, and up with everything he has. Then a smaller one, and back to rest. */
const arsoppgjor: Act = inOrder(
  { at: 0, to: stand({ r1: 62, r2: 128, l1: 128, l2: 58, by: 9, tall: 0.965, tilt: 0, ey: -1.5, md: 4, mw: 7 }) },
  { at: 300, to: { ...ARMS_UP, ...IN_THE_AIR, by: -21, tall: 1.03, ey: 0, md: 11, mw: 10, grin: 0.85 } },
  { at: 330, cue: { happy: true } },
  { at: 380, cue: { confetti: true } },
  { at: 610, to: { ...ON_THE_GROUND, by: 6, tall: 0.97 } },
  { at: 780, to: { ...IN_THE_AIR, rfy: -8, lfy: -8, toe: 25, by: -10, tall: 1.015, tilt: 5 } },
  { at: 970, to: { ...ON_THE_GROUND, by: 3, tall: 0.985, tilt: -2 } },
  { at: 1120, to: { by: 0, tall: 1 } },
  { at: 1380, to: stand(), cue: { happy: false } },
  blink(1540),
);

/** Looks curiously to one side, then the other, as if reading along on the page. */
const curious: Act = inOrder(
  { at: 0, to: stand({ bx: -3, tilt: -8, ex: -3.2, ey: -0.6, md: 6, mw: 7 }) },
  blink(460),
  { at: 640, to: { bx: 3, tilt: 5, ex: 3.2, ey: -1.4, md: 8, mw: 9, r1: 44, r2: 96 } },
  { at: 1180, to: stand() },
  blink(1260),
);

/** A small stretch upward and a happy settle back down. */
const stretch: Act = inOrder(
  { at: 0, to: stand({ r1: 60, r2: 120, l1: 132, l2: 64, by: 3, tall: 0.985, tilt: 0, md: 6, mw: 7 }) },
  { at: 260, to: { ...ARMS_UP, by: -4, tall: 1.03, tilt: -4, ey: -1.6, md: 10, mw: 10 } },
  { at: 720, to: { r1: 42, r2: 96, l1: 148, l2: 86, by: 1.5, tall: 0.99, tilt: 2, ey: 0 } },
  { at: 960, to: stand() },
  blink(1080),
);

/** Back to where he stands. */
export const AT_EASE: Act = [{ at: 0, to: stand() }];

/** Sitting on the ground with his feet out, leaning a little, with his eyes shut. */
export const ASLEEP: Partial<Pose> = {
  by: 18,
  tilt: 9,
  r1: 66,
  r2: 38,
  l1: 116,
  l2: 146,
  rfx: 22,
  lfx: -22,
  toe: -74,
  lid: 1,
  mw: 5,
  md: 4,
};

/** Nobody has touched anything for a while: heavy eyes, a yawn, and down he goes. */
export const DOZE_OFF: Act = inOrder(
  { at: 0, to: stand({ lid: 0.45, ey: 1.4, md: 5, mw: 7 }) },
  { at: 420, to: { lid: 0.15 } },
  { at: 620, to: { lid: 0.6, tilt: 2 } },
  { at: 900, to: { ...ARMS_UP, lid: 1, tall: 1.03, by: -3, tilt: -5, grin: 0.95, mw: 6, md: 12, ey: 0 } },
  { at: 1650, to: { r1: 60, r2: 112, l1: 130, l2: 68, lid: 0.5, tall: 0.985, by: 2, tilt: 0, grin: 0, mw: 7, md: 5 } },
  { at: 2050, to: { ...stand(ASLEEP), lid: 0.6, tilt: 0 } },
  { at: 2600, to: { tilt: 6, lid: 1 } },
  { at: 2900, to: { tilt: 0, lid: 0.55 } },
  { at: 3250, to: stand(ASLEEP) },
  { at: 3800 },
);

/** Something moved: up with a start, a look to each side, and as if nothing had happened. */
export const WAKE_UP: Act = inOrder(
  { at: 0, to: stand({ r1: -8, r2: -58, l1: 188, l2: 238, by: -9, tall: 1.035, tilt: 0, rfx: 5, rfy: -9, lfx: -5, lfy: -9, toe: 24, mw: 4, md: 6, grin: 0.7 }) },
  { at: 210, to: { ...ON_THE_GROUND, by: 4, tall: 0.975, r1: 40, r2: 90, l1: 150, l2: 92, grin: 0, mw: 6, md: 4 } },
  { at: 380, to: { by: 0, tall: 1, ex: -3.2 } },
  { at: 620, to: { ex: 3.2 } },
  { at: 860, to: stand({ md: 10, mw: 10 }) },
  blink(900),
  { at: 1250, to: stand() },
);

export const ACTS = { wave, bilag, faktura, lonn, arsoppgjor } as const;
export type ActName = keyof typeof ACTS;

/** Things he does on his own while the visitor reads, so he is not just breathing. */
export const IDLE_ACTS: readonly Act[] = [lonn, bilag, faktura, curious, stretch];

/** Picks the next idle act at random without doing the same one twice in a row. */
export function pickIdleAct(previous: Act | null, roll = Math.random()): Act {
  const choices = previous === null ? IDLE_ACTS : IDLE_ACTS.filter((act) => act !== previous);
  const index = Math.min(choices.length - 1, Math.floor(Math.max(0, roll) * choices.length));
  return choices[index]!;
}

/** Puts away whatever he holds when he is asked to do something else half way. */
export const PUT_AWAY = {
  beside: inOrder({ at: 0, to: { ...BEHIND, turn: -6 } }, { at: 240, cue: { drop: true } }),
  inFront: inOrder(
    { at: 0, to: { ...HOLD_OUT, ...UNDER, own: 0, lOn: 0, turn: 8 }, cue: { finger: false } },
    { at: 200, cue: { front: false } },
    { at: 210, to: { ...BEHIND, rOn: 0, turn: -6 } },
    { at: 430, cue: { drop: true } },
  ),
} as const;

/** How long an act takes on screen, in milliseconds. */
export const lengthOf = (act: Act): number => (act.at(-1)?.at ?? 0) / PACE;

export const JOBS = ['bilag', 'faktura', 'lonn', 'arsoppgjor'] as const;

/** When each phrase in the lead lights up: after the wave, and when he is done with the one before. */
export const STARTS = (() => {
  let free = lengthOf(wave);
  const starts = JOBS.map((job) => {
    const at = Math.ceil(free / 50) * 50;
    free = at + lengthOf(ACTS[job]) + 50;
    return [job, at] as const;
  });
  return Object.fromEntries(starts) as Record<(typeof JOBS)[number], number>;
})();
