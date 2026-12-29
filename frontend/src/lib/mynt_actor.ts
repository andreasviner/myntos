/**
 * Plays Mynt's acts (`mynt_acts.ts`) on his joints (`mynt_rig.ts`), one frame at a
 * time. It knows nothing about the page: `mynt_stage.ts` asks for a frame and puts
 * it on screen, and the tests can run a whole act without a browser.
 *
 * Between acts he breathes, blinks and looks around for a while, and then he
 * comes to rest, so that nothing runs on a page nobody touches.
 */

import { HAND_UP, PACE, PUT_AWAY } from './mynt_acts';
import type { Act, Cue } from './mynt_acts';
import { JOINTS, REST, draw, figure, onProp, spring } from './mynt_rig';
import type { Drawing, Held, Joint, Point, Pose, Prop } from './mynt_rig';

const STEP_MS = 1000 / 240;
const CHECK_MS = 240;
const KEY_MS = 170;
const FLIGHT_MS = 820;
const CONFETTI_MS = 1250;

export const CONFETTI = Array.from({ length: 14 }, (_, i) => ({
  /** Fanned out over him, a little uneven. */
  angle: -170 + i * 12.3 + ((i * 7) % 11) - 5,
  speed: 90 + ((i * 53) % 131),
  spin: (i % 2 === 0 ? 1 : -1) * (200 + ((i * 53) % 160)),
}));

export interface Piece extends Point {
  turn: number;
  shown: number;
}

/** A piece of confetti: thrown out from behind him, slowed by the air, and falling. */
export function confettiAt(index: number, ms: number): Piece {
  const { angle, speed, spin } = CONFETTI[index]!;
  const t = ms / 1000;
  const way = (speed * (1 - Math.exp(-2.6 * t))) / 2.6;
  const radians = (angle * Math.PI) / 180;
  return {
    x: 114 + Math.cos(radians) * (34 + way),
    y: 92 + Math.sin(radians) * (34 + way) + 46 * t * t,
    turn: angle + 90 + spin * t,
    shown: Math.min(1, ms / 60) * Math.min(1, Math.max(0, (CONFETTI_MS - ms) / 380)),
  };
}

export interface Plane extends Point {
  turn: number;
  size: number;
  shown: number;
}

/** The plane dips a little, then climbs away and gets smaller. */
export function planeAt(from: Held, share: number): Plane {
  const points = [from, { x: from.x + 36, y: from.y + 4 }, { x: 192, y: 40 }, { x: 196, y: 6 }];
  const at = (axis: 'x' | 'y', t: number): number => {
    const [a, b, c, d] = points.map((point) => point[axis]) as [number, number, number, number];
    const u = 1 - t;
    return u * u * u * a + 3 * u * u * t * b + 3 * u * t * t * c + t * t * t * d;
  };
  const t = share * (1.6 - 0.6 * share);
  const [x, y] = [at('x', t), at('y', t)];
  const heading = (Math.atan2(at('y', t + 0.01) - y, at('x', t + 0.01) - x) * 180) / Math.PI;
  // It is drawn with the nose 41 degrees up. It leaves the hand the way it was held.
  const settled = Math.min(1, share / 0.25);
  return {
    x,
    y,
    turn: from.turn + (heading + 41 - from.turn) * settled,
    size: 1 - 0.55 * t,
    shown: Math.min(1, (1 - share) / 0.22),
  };
}

export interface Frame extends Drawing {
  prop: Prop | null;
  inFront: boolean;
  /** Whether the right hand is on top of the thing in front of him, or under it. */
  finger: boolean;
  happy: boolean;
  /** Whether his eyelids are shut (blinking, yawning, or asleep), hiding the white eye glints. */
  closed: boolean;
  /** How strong the two lines beside a waving hand are. */
  waving: number;
  /** How much of the check on the receipt is drawn. */
  check: number;
  /** How lit each key is, and how many figures the display shows. The last is a check. */
  keys: number[];
  figures: number;
  plane: Plane | null;
  trail: string;
  confetti: Piece[] | null;
}

const putsAway = (act: Act | null): boolean =>
  act === PUT_AWAY.beside || act === PUT_AWAY.inFront;

const still = (): Pose => Object.fromEntries(JOINTS.map((joint) => [joint, 0])) as Pose;

export class Actor {
  static readonly AWAKE_MS = 20_000;

  pose: Pose;
  prop: Prop | null = null;
  inFront = false;
  /** Whether his finger is on the thing in front of him. */
  finger = false;
  /** How he stands when he has nothing to do, where that is not `REST`. */
  base: Partial<Pose> = {};
  /** How long he keeps breathing after the last thing that happened. */
  awakeMs: number = Actor.AWAKE_MS;

  private speed = still();
  private goal: Pose;
  private act: Act | null = null;
  private next: Act | null = null;
  private steady: Act | null = null;
  private moment = 0;
  private clock = 0;
  private rest = 0;
  private idle = 0;
  private blinkAt = 2400;
  private left = 0;
  private gaze: Point | null = null;

  private happy = false;
  private waves = false;
  private waving = 0;
  private approved: number | null = null;
  private pressed: number[] = [];
  private flight: { from: Held; ms: number } | null = null;
  private burst: number | null = null;

  constructor(pose: Partial<Pose> = HAND_UP) {
    this.pose = { ...REST, ...pose };
    this.goal = { ...this.pose };
  }

  /** Whether he is in the middle of something. */
  get busy(): boolean {
    return this.act !== null;
  }

  /**
   * Starts an act. He puts away what he holds first, unless the act goes on with
   * the thing he already has in his hands.
   */
  play(act: Act, goesOn = false): void {
    this.rest = 0;
    if (this.act === act || this.next === act) return;
    if (this.prop === null || goesOn) return this.start(act);
    this.next = act;
    if (putsAway(this.act)) return;
    this.start(this.inFront ? PUT_AWAY.inFront : PUT_AWAY.beside);
  }

  /** What he does over and over when he is done with everything else, until it is null. */
  keep(act: Act | null): void {
    this.steady = act;
    if (act !== null && this.act === null) this.start(act);
  }

  /** Something to look at while he has nothing to do: from -1 to 1 each way, or nothing. */
  look(at: Point | null): void {
    this.gaze = at;
    if (at !== null) this.rest = 0;
  }

  /** Moves everything on. Returns false when he has come to rest. */
  tick(ms: number): boolean {
    if (Number.isFinite(ms) && ms > 0) {
      this.left += ms;
      while (this.left >= STEP_MS) {
        this.left -= STEP_MS;
        this.step(STEP_MS);
      }
    }
    return (
      this.act !== null ||
      this.rest < this.awakeMs + 3000 ||
      this.flight !== null ||
      this.burst !== null
    );
  }

  frame(): Frame {
    const { pose, prop } = this;
    const shape = figure(pose, prop);
    return {
      ...draw(pose, shape, prop),
      prop,
      inFront: this.inFront,
      finger: this.finger,
      happy: this.happy,
      closed: !this.happy && pose.lid >= 0.75,
      waving: this.waving,
      check: this.approved === null ? 0 : Math.min(1, this.approved / CHECK_MS),
      keys: [0, 1, 2, 3].map((key) => {
        const ms = this.pressed[key];
        return ms === undefined ? 0 : Math.max(0, 1 - ms / KEY_MS);
      }),
      figures: this.pressed.length,
      plane: this.flight === null ? null : planeAt(this.flight.from, this.flight.ms / FLIGHT_MS),
      trail: this.trail(),
      confetti: this.burst === null ? null : CONFETTI.map((_, i) => confettiAt(i, this.burst!)),
    };
  }

  /** Where the finger is, and where the middle of a key is. The tests hold them together. */
  reach(key: Point): { finger: Point; key: Point } | null {
    if (this.prop === null) return null;
    const shape = figure(this.pose, this.prop);
    return { finger: shape.right.to, key: onProp(this.prop, shape.held, key) };
  }

  private start(act: Act): void {
    this.act = act;
    if (!putsAway(act)) this.next = null;
    this.moment = 0;
    this.clock = 0;
    this.waves = false;
    this.happy = false;
  }

  private step(ms: number): void {
    if (this.act === null) this.breathe(ms);
    ms *= PACE;
    if (this.act !== null) this.perform(this.act, ms);
    spring(this.pose, this.speed, this.goal, ms / 1000);

    const lively = this.waves ? Math.min(1, Math.abs(this.speed.r2) / 380) : 0;
    this.waving += (lively - this.waving) * Math.min(1, ms / 70);
    if (this.approved !== null) this.approved += ms;
    this.pressed = this.pressed.map((since) => since + ms);
    if (this.flight !== null && (this.flight.ms += ms) >= FLIGHT_MS) this.flight = null;
    if (this.burst !== null && (this.burst += ms) >= CONFETTI_MS) this.burst = null;
  }

  private perform(act: Act, ms: number): void {
    while (this.moment < act.length && act[this.moment]!.at <= this.clock) {
      const { to, cue } = act[this.moment]!;
      if (to !== undefined) Object.assign(this.goal, to);
      if (cue !== undefined) this.follow(cue);
      this.moment += 1;
    }
    this.clock += ms;
    if (this.moment < act.length) return;
    this.act = null;
    this.idle = 0;
    this.blinkAt = 1800;
    const then = this.next ?? this.steady;
    if (then !== null) this.start(then);
  }

  private follow(cue: Cue): void {
    if ('take' in cue) {
      this.prop = cue.take;
      this.approved = null;
      this.pressed = [];
    } else if ('drop' in cue) this.prop = null;
    else if ('front' in cue) this.inFront = cue.front;
    else if ('finger' in cue) this.finger = cue.finger;
    else if ('approve' in cue) this.approved = 0;
    else if ('press' in cue) this.pressed[cue.press] = 0;
    else if ('clear' in cue) this.pressed = [];
    else if ('happy' in cue) this.happy = cue.happy;
    else if ('waving' in cue) this.waves = cue.waving;
    else if ('confetti' in cue) this.burst = 0;
    else {
      this.flight = { from: figure(this.pose, this.prop).held, ms: 0 };
      this.prop = null;
    }
  }

  /** Standing still, the way nobody really does. */
  private breathe(ms: number): void {
    this.rest += ms;
    this.idle += ms;
    const awake = this.rest < this.awakeMs;
    const t = awake ? this.idle / 1000 : 0;
    const grow = Math.min(1, this.idle / 1800);
    const breath = awake ? Math.sin(t * 1.4) * grow : 0;
    const shift = awake ? Math.sin(t * 0.45) * grow : 0;
    const set = (joint: Joint, by: number): void => {
      this.goal[joint] = (this.base[joint] ?? REST[joint]) + by;
    };
    set('by', breath * 0.8);
    set('tall', breath * -0.006);
    set('bx', shift * 1.4);
    set('tilt', shift * 1.8);
    set('r1', breath * -2.2);
    set('r2', breath * -3 - shift * 3);
    set('l1', breath * 2.2);
    set('l2', breath * 3 - shift * 3);
    // While asleep his eyes stay still and shut instead of darting side to side.
    if (this.base.lid !== undefined) {
      set('ex', 0);
      set('ey', 0);
      return set('lid', 0);
    }
    // He looks at the pointer when there is one, and else to where he leans.
    const at = this.gaze ?? { x: Math.abs(shift) > 0.75 ? Math.sign(shift) * 0.6 : 0, y: 0 };
    set('ex', awake ? at.x * 3 : 0);
    set('ey', awake ? at.y * 3 : 0);
    if (!awake) return set('lid', 0);
    set('lid', this.idle > this.blinkAt && this.idle < this.blinkAt + 85 ? 1 : 0);
    if (this.idle > this.blinkAt + 85) this.blinkAt = this.idle + 1900 + Math.random() * 2900;
  }

  /** The dashes behind the plane. They hang still in the air while it flies. */
  private trail(): string {
    if (this.flight === null) return '';
    const share = this.flight.ms / FLIGHT_MS;
    const from = Math.max(0, share - 0.42);
    return Array.from({ length: 9 }, (_, i) => {
      const { x, y } = planeAt(this.flight!.from, from + ((share - from) * i) / 8);
      return `${i === 0 ? 'M' : 'L'}${x.toFixed(1)} ${y.toFixed(1)}`;
    }).join('');
  }
}
