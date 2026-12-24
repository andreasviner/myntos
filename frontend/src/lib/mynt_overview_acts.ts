/**
 * What Mynt does on the signed-in overview. Somebody works here, many times a day,
 * so these are small answers to what they do and never a show. They are made of the
 * pieces in `mynt_acts.ts`.
 */

import {
  BEHIND,
  HAND_UP,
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

export { ASLEEP, AT_EASE, DOZE_OFF, WAKE_UP } from './mynt_acts';

/** He leans a little towards the question box while somebody writes in it. */
export const leaning = (towards: number): Partial<Pose> => ({
  tilt: REST.tilt + 6 * towards,
  bx: 2.5 * towards,
});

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
