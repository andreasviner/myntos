/**
 * Mynt with joints: the numbers he is posed with, the springs that move them, and
 * the drawing that follows from them.
 *
 * Nothing here knows about time or about the page. `mynt_acts.ts` says what he
 * does, `mynt_actor.ts` plays it, and `mynt_stage.ts` puts the result on screen.
 * `mynt_art.ts` uses the same functions when the page is built, so the still
 * picture and the moving one are one drawing.
 *
 * Units are the mascot's own (`mascot.ts`). Angles are degrees, with 0 to the
 * right and 90 straight down. He is seen from the front, so «right» is to the
 * right on the screen.
 */

/** Every number that can move, as he stands when nothing happens. */
export const REST = {
  /** Body: sideways, down, how far the coin leans, and how tall it is (1 is round). */
  bx: 0,
  by: 0,
  tilt: -3,
  tall: 1,
  /** Right and left arm: the angle of the upper arm and of the forearm. */
  r1: 52,
  r2: 110,
  l1: 140,
  l2: 72,
  /** Feet: how far they are from where he stands, and how far the toes point down. */
  rfx: 0,
  rfy: 0,
  lfx: 0,
  lfy: 0,
  toe: 0,
  /** Eyes: where they look, and how closed they are (0 to 1). */
  ex: 0,
  ey: 0,
  lid: 0,
  /** Mouth: half its width, how deep it curves, and how far open it is. */
  mw: 9,
  md: 8,
  grin: 0,
  /** What he holds: its angle, and its own place (1) instead of in the right hand (0). */
  turn: 6,
  own: 0,
  px: 114,
  py: 155,
  /** How firmly each hand is on the thing itself, and where the right one is on it. */
  rOn: 0,
  lOn: 0,
  kx: 13,
  ky: 35,
};

export type Pose = typeof REST;
export type Joint = keyof Pose;

/** How fast (radians a second) and how damped (1 does not overshoot) each joint is. */
const SPRINGS: Record<Joint, readonly [number, number]> = {
  bx: [13, 0.8],
  by: [18, 0.66],
  tilt: [13, 0.6],
  tall: [24, 0.6],
  r1: [17, 0.74],
  r2: [19, 0.7],
  l1: [15, 0.66],
  l2: [16, 0.6],
  rfx: [20, 0.9],
  rfy: [23, 0.9],
  lfx: [20, 0.9],
  lfy: [23, 0.9],
  toe: [20, 0.9],
  // The eyes are quick, however calm the rest of him is.
  ex: [60, 1],
  ey: [60, 1],
  lid: [124, 1],
  mw: [22, 0.8],
  md: [22, 0.8],
  grin: [22, 0.9],
  turn: [15, 0.42],
  own: [16, 1],
  px: [15, 0.8],
  py: [15, 0.75],
  rOn: [22, 1],
  lOn: [18, 1],
  kx: [46, 1],
  ky: [52, 0.9],
};

export const JOINTS = Object.keys(REST) as Joint[];

/** One small step (in seconds) of every joint towards where it should be. */
export function spring(now: Pose, speed: Pose, goal: Pose, seconds: number): void {
  for (const joint of JOINTS) {
    const [pace, damping] = SPRINGS[joint];
    const pull = pace * pace * (goal[joint] - now[joint]) - 2 * damping * pace * speed[joint];
    speed[joint] += pull * seconds;
    now[joint] += speed[joint] * seconds;
  }
}

export interface Point {
  x: number;
  y: number;
}

const COIN = { x: 114, y: 96, radius: 44 };
const GROUND = 163;
/** Where the arms are fastened when the coin stands straight, and how long each half is. */
const SHOULDER = { right: { x: 154.8, y: 99.6 }, left: { x: 64.4, y: 100.7 } };
const BONE = { right: 20.3, left: 17 };
/** Longer when a hand holds something in front of him, so the arm goes round the coin and not across it. */
const ROUND = { right: 36, left: 38 };
const HIP = { right: { x: 124, y: 138.5 }, left: { x: 101, y: 138.5 } };
const SHIN = 12.3;

const rad = (degrees: number): number => (degrees * Math.PI) / 180;
const mix = (a: number, b: number, share: number): number => a + (b - a) * share;
const between = (a: Point, b: Point, share: number): Point => ({
  x: mix(a.x, b.x, share),
  y: mix(a.y, b.y, share),
});
const go = ({ x, y }: Point, degrees: number, length: number): Point => ({
  x: x + Math.cos(rad(degrees)) * length,
  y: y + Math.sin(rad(degrees)) * length,
});
const n = (value: number): string => String(Math.round(value * 100) / 100);
/** Scale factors apply to the whole coin (~88 units), so two decimals snaps by ~1% (3–4 px) per breath. */
const s = (value: number): string => String(Math.round(value * 10_000) / 10_000);

/** A point that sits on the coin, after the coin has moved and leaned. */
function onCoin(point: Point, { bx, by, tilt }: Pose): Point {
  const dx = point.x - COIN.x;
  const dy = point.y - COIN.y;
  const [c, s] = [Math.cos(rad(tilt)), Math.sin(rad(tilt))];
  return { x: COIN.x + bx + dx * c - dy * s, y: COIN.y + by + dx * s + dy * c };
}

/** The joint in the middle of a limb that has to reach from one point to another. */
function middleJoint(from: Point, to: Point, bone: number, side: 1 | -1): Point {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const length = Math.hypot(dx, dy) || 1;
  const out = Math.sqrt(Math.max(0, bone * bone - (length * length) / 4)) * side;
  return { x: (from.x + to.x) / 2 - (dy / length) * out, y: (from.y + to.y) / 2 + (dx / length) * out };
}

/** The things he can hold: the point the right hand holds it in, and the left. */
export const GRIPS = {
  receipt: { right: { x: 12, y: 37 }, left: { x: 0, y: 20 } },
  calculator: { right: { x: 13, y: 35 }, left: { x: 0.5, y: 27 } },
  plane: { right: { x: 14, y: 18 }, left: { x: 0, y: 14 } },
} as const;

export type Prop = keyof typeof GRIPS;

export interface Held extends Point {
  turn: number;
}

/** Where a point on the thing he holds ends up on the screen. */
export function onProp(prop: Prop, held: Held, point: Point): Point {
  const { right } = GRIPS[prop];
  const [c, s] = [Math.cos(rad(held.turn)), Math.sin(rad(held.turn))];
  const dx = point.x - right.x;
  const dy = point.y - right.y;
  return { x: held.x + dx * c - dy * s, y: held.y + dx * s + dy * c };
}

export interface Limb {
  from: Point;
  joint: Point;
  to: Point;
}

export interface Figure {
  right: Limb;
  left: Limb;
  held: Held;
}

/** Arms, hands and what he holds, for one pose. */
export function figure(pose: Pose, prop: Prop | null): Figure {
  const arm = (side: 'right' | 'left', upper: number, fore: number): Limb => {
    const from = onCoin(SHOULDER[side], pose);
    const joint = go(from, upper, BONE[side]);
    return { from, joint, to: go(joint, fore, BONE[side]) };
  };
  const right = arm('right', pose.r1, pose.r2);
  const left = arm('left', pose.l1, pose.l2);
  const place = between(right.to, { x: pose.px + pose.bx, y: pose.py + pose.by }, pose.own);
  const held = { ...place, turn: pose.turn };
  if (prop === null) return { right, left, held };

  // A hand that is on the thing goes where the thing is, whatever the arm would do.
  const hold = (limb: Limb, on: number, point: Point, side: 1 | -1, bone: number): Limb => {
    if (on < 0.001) return limb;
    const to = between(limb.to, onProp(prop, held, point), on);
    return { from: limb.from, joint: between(limb.joint, middleJoint(limb.from, to, bone, side), on), to };
  };
  return {
    right: hold(right, pose.rOn, { x: pose.kx, y: pose.ky }, -1, mix(BONE.right, ROUND.right, pose.own)),
    left: hold(left, pose.lOn, GRIPS[prop].left, 1, ROUND.left),
    held,
  };
}

const curve = ({ from, joint, to }: Limb): string =>
  `M${n(from.x)} ${n(from.y)}Q${n(joint.x)} ${n(joint.y)} ${n(to.x)} ${n(to.y)}`;

function leg(pose: Pose, side: 'right' | 'left'): string {
  const out = side === 'right' ? 1 : -1;
  const [fx, fy] = side === 'right' ? [pose.rfx, pose.rfy] : [pose.lfx, pose.lfy];
  const hip = { x: HIP[side].x + pose.bx, y: HIP[side].y + pose.by };
  // A foot can leave the ground, but it can not go through it.
  const ankle = { x: HIP[side].x + fx, y: GROUND + Math.min(0, fy) };
  const toe = go(ankle, out > 0 ? pose.toe : 180 - pose.toe, 7);
  const knee = middleJoint(hip, ankle, SHIN, out > 0 ? -1 : 1);
  return `${curve({ from: hip, joint: knee, to: ankle })}L${n(toe.x)} ${n(toe.y)}`;
}

/** The attributes of every part that moves, by the name it has in the drawing. */
export function draw(pose: Pose, { right, left, held }: Figure, prop: Prop | null) {
  const { bx, by, tilt, tall, ex, ey, lid, mw, md, grin } = pose;
  const foot = COIN.y + COIN.radius;
  const wide = 1 + (1 - tall) * 0.8;
  const mouth = COIN.x + ex * 0.35;
  const smile = `M${n(mouth - mw)} 106Q${n(mouth)} ${n(106 + md)} ${n(mouth + mw)} 106`;
  const grip = prop === null ? { x: 0, y: 0 } : GRIPS[prop].right;
  return {
    shadow: `translate(${n(112 + bx)} 165.5) scale(${s(1 + Math.min(0, by) / 55)} 1)`,
    legRight: leg(pose, 'right'),
    legLeft: leg(pose, 'left'),
    armRight: curve(right),
    armLeft: curve(left),
    body:
      `translate(${n(bx)} ${n(by)}) translate(${COIN.x} ${foot}) scale(${s(wide)} ${s(tall)}) ` +
      `translate(${-COIN.x} ${-foot}) rotate(${n(tilt)} ${COIN.x} ${COIN.y})`,
    eyes: `translate(${n(COIN.x + ex)} ${n(92.5 + ey)}) scale(1 ${s(1 - 0.92 * Math.max(0, Math.min(1, lid)))}) translate(${-COIN.x} -92.5)`,
    mouth: grin > 0.03 ? `${smile}Q${n(mouth)} ${n(106 + md * (1 - grin))} ${n(mouth - mw)} 106Z` : smile,
    held: `translate(${n(held.x)} ${n(held.y)}) rotate(${n(held.turn)}) translate(${-grip.x} ${-grip.y})`,
    waves: `translate(${n(right.to.x - 176)} ${n(right.to.y - 68)})`,
  };
}

export type Drawing = ReturnType<typeof draw>;
