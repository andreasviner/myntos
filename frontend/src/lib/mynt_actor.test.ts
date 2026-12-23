import { describe, expect, it } from 'vitest';

import { ACTS, JOBS, KEYS, PACE, PAUSE, STARTS, lengthOf } from './mynt_acts';
import type { ActName } from './mynt_acts';
import { Actor } from './mynt_actor';
import type { Frame } from './mynt_actor';
import { GRIPS, JOINTS, REST, figure, onProp } from './mynt_rig';

const FRAME_MS = 1000 / 60;

/** Plays one act from where he stands, and looks at him in every frame. */
function perform(name: ActName, look: (frame: Frame, ms: number, mynt: Actor) => void): Actor {
  const mynt = new Actor();
  mynt.play(ACTS.wave);
  for (let ms = 0; ms < lengthOf(ACTS.wave) + 900 / PACE; ms += FRAME_MS) mynt.tick(FRAME_MS);
  mynt.play(ACTS[name]);
  for (let ms = 0; ms <= lengthOf(ACTS[name]) + 900 / PACE; ms += FRAME_MS) {
    mynt.tick(FRAME_MS);
    look(mynt.frame(), ms, mynt);
  }
  return mynt;
}

describe('Mynt', () => {
  it.each(Object.keys(ACTS) as ActName[])('ends where he began after %s', (name) => {
    const mynt = perform(name, (frame) => expect(JSON.stringify(frame)).not.toMatch(/NaN|null,null/));
    expect(mynt.busy).toBe(false);
    expect(mynt.prop).toBeNull();
    expect(mynt.inFront).toBe(false);
    for (const joint of ['r1', 'r2', 'l1', 'l2'] as const) {
      expect(Math.abs(mynt.pose[joint] - REST[joint])).toBeLessThan(12);
    }
  });

  it.each(['bilag', 'faktura', 'lonn'] as const)('takes things from behind his back in %s', (name) => {
    let before: Frame['prop'] = null;
    let seen = 0;
    perform(name, ({ prop }, _, mynt) => {
      // Both when it appears and when it is gone again, the coin hides all of it.
      if (prop !== null && before === null) {
        const { held } = figure(mynt.pose, prop);
        const size = prop === 'receipt' ? [34, 42] : prop === 'plane' ? [32, 25] : [32, 40];
        for (const x of [2, size[0]! - 2]) {
          for (const y of [2, size[1]! - 2]) {
            const corner = onProp(prop, held, { x, y });
            expect(Math.hypot(corner.x - 114, corner.y - 96)).toBeLessThan(47);
          }
        }
        seen += 1;
      }
      before = prop;
    });
    expect(seen).toBe(1);
  });

  it('puts his finger on the key when it lights up', () => {
    let pressed = 0;
    perform('lonn', ({ figures }, _, mynt) => {
      if (figures === pressed) return;
      pressed = figures;
      const at = mynt.reach(KEYS[figures - 1]!);
      expect(Math.hypot(at!.finger.x - at!.key.x, at!.finger.y - at!.key.y)).toBeLessThan(3);
    });
    expect(pressed).toBe(KEYS.length);
  });

  it('keeps the calculator below his eyes, and in both hands when he shows it', () => {
    perform('lonn', ({ prop, inFront }, ms, mynt) => {
      if (prop === null || !inFront) return;
      const { held, left } = figure(mynt.pose, prop);
      const top = Math.min(onProp(prop, held, { x: 0, y: 0 }).y, onProp(prop, held, { x: 32, y: 0 }).y);
      if (onProp(prop, held, { x: 0, y: 0 }).x < 134) expect(top).toBeGreaterThan(98);
      if (ms < 1000 / PACE || ms > 1850 / PACE) return;
      const grip = onProp(prop, held, GRIPS.calculator.left);
      expect(Math.hypot(left.to.x - grip.x, left.to.y - grip.y)).toBeLessThan(1);
    });
  });

  it('really leaves the ground, and never sinks into it', () => {
    let highest = 0;
    perform('arsoppgjor', ({ legRight }, _, mynt) => {
      const ankle = Number(/ (\S+)L/.exec(legRight)?.[1]);
      expect(ankle).toBeLessThanOrEqual(163);
      highest = Math.max(highest, 163 - ankle);
      expect(Math.abs(mynt.pose.tall - 1)).toBeLessThan(0.07);
    });
    expect(highest).toBeGreaterThan(12);
  });

  it('puts away what he holds before he does something else', () => {
    for (const stop of [400, 700, 1200, 1700, 2150]) {
      const mynt = new Actor();
      mynt.play(ACTS.lonn);
      for (let ms = 0; ms < stop / PACE; ms += FRAME_MS) mynt.tick(FRAME_MS);
      mynt.play(ACTS.bilag);
      const held: Frame['prop'][] = [];
      for (let ms = 0; ms < 1500 / PACE; ms += FRAME_MS) {
        mynt.tick(FRAME_MS);
        if (held.at(-1) !== mynt.prop) held.push(mynt.prop);
      }
      expect(held.filter((prop) => prop !== null)).toEqual(['calculator', 'receipt']);
      expect(mynt.inFront).toBe(false);
    }
  });

  it('comes to rest when nobody touches the page', () => {
    const mynt = new Actor();
    let seconds = 0;
    while (mynt.tick(50) && seconds < 60) seconds += 0.05;
    expect(seconds).toBeGreaterThan(15);
    expect(seconds).toBeLessThan(25);
    for (const joint of JOINTS) expect(mynt.pose[joint]).toBeCloseTo(REST[joint], 0);
  });

  it('is done with each job and takes a calm breather before the next phrase lights up', () => {
    expect(STARTS.bilag - lengthOf(ACTS.wave)).toBeGreaterThanOrEqual(PAUSE);
    for (const [i, job] of JOBS.slice(0, -1).entries()) {
      expect(STARTS[JOBS[i + 1]!] - STARTS[job] - lengthOf(ACTS[job])).toBeGreaterThanOrEqual(PAUSE);
    }

    // Play the whole hero sequence in real time and check that he has settled to
    // rest (no prop, no plane still in flight, arms back at his side) for ~1 s
    // before each job starts.
    const mynt = new Actor();
    mynt.play(ACTS.wave);
    let clock = 0;
    for (const job of JOBS) {
      let calmMs = 0;
      const start = STARTS[job];
      while (clock + FRAME_MS <= start) {
        mynt.tick(FRAME_MS);
        clock += FRAME_MS;
        const frame = mynt.frame();
        const atRest =
          !mynt.busy &&
          mynt.prop === null &&
          frame.plane === null &&
          (['r1', 'r2', 'l1', 'l2', 'bx', 'by', 'tilt'] as const).every(
            (joint) => Math.abs(mynt.pose[joint] - REST[joint]) < 5,
          );
        calmMs = atRest ? calmMs + FRAME_MS : 0;
      }
      expect(calmMs).toBeGreaterThanOrEqual(PAUSE - 50);
      expect(calmMs).toBeLessThanOrEqual(PAUSE + 250);
      mynt.play(ACTS[job]);
    }
  });
});
