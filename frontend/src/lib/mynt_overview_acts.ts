/**
 * What Mynt does on the signed-in overview. Somebody works here, many times a day,
 * so these are small answers to what they do and never a show. They are made of the
 * pieces in `mynt_acts.ts`.
 */

import {
  ARMS_UP,
  BEHIND,
  HAND_UP,
  ON_THE_GROUND,
  blink,
  inOrder,
  lonn,
  press,
  stand,
  swings,
} from './mynt_acts';
import type { Act } from './mynt_acts';
import { REST } from './mynt_rig';
import type { Pose } from './mynt_rig';

/** He leans a little towards the question box while somebody writes in it. */
export const leaning = (towards: number): Partial<Pose> => ({
  tilt: REST.tilt + 6 * towards,
  bx: 2.5 * towards,
});

/** Back to where he stands. */
export const AT_EASE: Act = [{ at: 0, to: stand() }];

/** Half a wave: up, three small swings, and down. */
export const GREET: Act = inOrder(
  { at: 0, to: stand({ ...HAND_UP, md: 9 }), cue: { waving: true } },
  swings(90, [26, 28, 22]),
  blink(420),
  { at: 600, to: { ...HAND_UP } },
  { at: 680, cue: { waving: false } },
  { at: 800, to: stand() },
);

/** A receipt held up at his side, just under the sparkles. */
const HOLD_BESIDE: Partial<Pose> = { r1: 62, r2: -34 };

/** Somebody attached a file: he finds a receipt of his own and reads down it. */
export const PEEK: Act = inOrder(
  { at: 0, to: stand({ ...BEHIND, tilt: 4, by: 2, bx: 1, ex: 2.6, ey: 1.5, md: 5, mw: 7, turn: -10 }) },
  { at: 270, cue: { take: 'receipt' } },
  { at: 280, to: { ...HOLD_BESIDE, tilt: -4, by: -2, bx: -1, ex: 3, ey: -0.8, turn: 9 } },
  { at: 560, to: { turn: 0 } },
  { at: 700, to: { ey: 0.2, turn: 5, tilt: -3, by: 0 } },
  { at: 860, to: { ey: 1.2 } },
  { at: 1000, to: { ey: 2.2 } },
  { at: 1120, to: { by: 2, tilt: 0, md: 9, mw: 9 } },
  { at: 1240, to: { by: 0, tilt: -3, ex: 0, ey: 0 } },
  blink(1290),
  { at: 1460, to: { ...BEHIND, tilt: 2, ex: 1.6, ey: 0.8, turn: -6 } },
  { at: 1710, cue: { drop: true } },
  { at: 1730, to: stand() },
);

const upTo = (act: Act, end: number): Act => act.filter(({ at }) => at <= end);
const from = (act: Act, start: number, at: number): Act =>
  act.filter((moment) => moment.at >= start).map((moment) => ({ ...moment, at: moment.at - start + at }));

/** The AI has started: he gets the calculator out and puts a finger on it. */
export const FETCH_CALCULATOR: Act = upTo(lonn, 790);

const EYES_ON_KEYS: Partial<Pose> = { ex: 0.6, ey: 2.8, tilt: 2, md: 4, mw: 6 };
const FINGER_OFF: Partial<Pose> = { kx: 31, ky: 25 };

/** Three figures, a look into the air, three more. Played again until the answer comes. */
export const CALCULATE: Act = inOrder(
  { at: 0, to: EYES_ON_KEYS, cue: { clear: true } },
  press(0, 160),
  press(1, 330),
  press(2, 640),
  { at: 760, to: FINGER_OFF },
  { at: 900, to: { ex: 2.4, ey: -2.6, tilt: -5, md: 5 } },
  blink(1330),
  { at: 1650, to: EYES_ON_KEYS, cue: { clear: true } },
  press(0, 1830),
  press(1, 2080),
  press(2, 2260),
  { at: 2380, to: FINGER_OFF },
  { at: 2500, to: { ex: -2.2, ey: -2.4, tilt: 3 } },
  blink(2900),
  { at: 3200 },
);

/** The answer is here while he has a finger on the keys: «=», a smile, and away with it. */
export const ANSWER: Act = inOrder(
  { at: 0, to: EYES_ON_KEYS },
  press(3, 170),
  from(lonn, 1440, 330),
);

/** The answer is here, and he had not got as far as the keys. */
export const NOD: Act = inOrder(
  { at: 0, to: stand({ by: 2.8, tilt: 0, ey: 1, md: 10, mw: 10 }) },
  { at: 160, to: { by: -1.2, tilt: -4, ey: 0 } },
  { at: 300, to: { by: 1.6 } },
  { at: 430, to: { by: 0 } },
  blink(460),
  { at: 900, to: stand() },
);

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
  // Not quite shut, or the line that is left is too thin to see.
  lid: 0.84,
  mw: 5,
  md: 4,
};

/** Nobody has touched anything for minutes: heavy eyes, a yawn, and down he goes. */
export const DOZE_OFF: Act = inOrder(
  { at: 0, to: stand({ lid: 0.45, ey: 1.4, md: 5, mw: 7 }) },
  { at: 420, to: { lid: 0.15 } },
  { at: 620, to: { lid: 0.6, tilt: 2 } },
  { at: 900, to: { ...ARMS_UP, lid: 1, tall: 1.03, by: -3, tilt: -5, grin: 0.95, mw: 6, md: 12, ey: 0 } },
  { at: 1650, to: { r1: 60, r2: 112, l1: 130, l2: 68, lid: 0.5, tall: 0.985, by: 2, tilt: 0, grin: 0, mw: 7, md: 5 } },
  { at: 2050, to: { ...stand(ASLEEP), lid: 0.6, tilt: 0 } },
  { at: 2600, to: { tilt: 6, lid: 0.85 } },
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
