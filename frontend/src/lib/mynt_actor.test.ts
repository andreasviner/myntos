import { describe, expect, it } from 'vitest';

import { ACTS, IDLE_ACTS, JOBS, KEYS, PACE, STARTS, lengthOf, pickIdleAct } from './mynt_acts';
import type { Act, ActName } from './mynt_acts';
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

  it('really leaves the ground, never sinks into it, and does not wave after the jump', () => {
    let highest = 0;
    let peakWave = 0;
    perform('arsoppgjor', ({ legRight, waving }, _, mynt) => {
      const ankle = Number(/ (\S+)L/.exec(legRight)?.[1]);
      expect(ankle).toBeLessThanOrEqual(163);
      highest = Math.max(highest, 163 - ankle);
      peakWave = Math.max(peakWave, waving);
      expect(Math.abs(mynt.pose.tall - 1)).toBeLessThan(0.07);
    });
    expect(highest).toBeGreaterThan(12);
    expect(peakWave).toBeLessThan(0.01);
  });

  it('plays every spontaneous idle act cleanly back to rest without repeating back-to-back', () => {
    expect(IDLE_ACTS).toContain(ACTS.lonn);
    for (const idleAct of IDLE_ACTS) {
      const mynt = new Actor({});
      mynt.play(idleAct);
      for (let ms = 0; ms <= lengthOf(idleAct) + 900 / PACE; ms += FRAME_MS) {
        mynt.tick(FRAME_MS);
        const frame = mynt.frame();
        expect(JSON.stringify(frame)).not.toMatch(/NaN|null,null/);
        const ankle = Number(/ (\S+)L/.exec(frame.legRight)?.[1]);
        expect(ankle).toBeLessThanOrEqual(163);
        expect(Math.abs(mynt.pose.tall - 1)).toBeLessThan(0.07);
      }
      expect(mynt.busy).toBe(false);
      expect(mynt.prop).toBeNull();
      expect(mynt.inFront).toBe(false);
      for (const joint of ['r1', 'r2', 'l1', 'l2'] as const) {
        expect(Math.abs(mynt.pose[joint] - REST[joint])).toBeLessThan(12);
      }
    }

    for (const prev of IDLE_ACTS) {
      for (const roll of [0, 0.25, 0.5, 0.75, 0.999]) {
        const picked: Act = pickIdleAct(prev, roll);
        expect(picked).not.toBe(prev);
        expect(IDLE_ACTS).toContain(picked);
      }
    }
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

  it('breathes smoothly without stepping the coin or shadow scale', () => {
    const mynt = new Actor({});
    const wides = new Set<number>();
    const talls = new Set<number>();
    const shadows = new Set<number>();
    let prevWide: number | null = null;
    let prevTall: number | null = null;
    let prevShadow: number | null = null;
    for (let ms = 0; ms < 6000; ms += FRAME_MS) {
      mynt.tick(FRAME_MS);
      const { body, shadow } = mynt.frame();
      const bodyScale = /scale\(([\d.]+) ([\d.]+)\)/.exec(body);
      const shadowScale = /scale\(([\d.]+) 1\)/.exec(shadow);
      expect(bodyScale).not.toBeNull();
      expect(shadowScale).not.toBeNull();
      const wide = Number(bodyScale![1]);
      const tall = Number(bodyScale![2]);
      const sh = Number(shadowScale![1]);
      wides.add(wide);
      talls.add(tall);
      shadows.add(sh);
      if (prevWide !== null) expect(Math.abs(wide - prevWide)).toBeLessThan(0.001);
      if (prevTall !== null) expect(Math.abs(tall - prevTall)).toBeLessThan(0.001);
      if (prevShadow !== null) expect(Math.abs(sh - prevShadow)).toBeLessThan(0.001);
      prevWide = wide;
      prevTall = tall;
      prevShadow = sh;
    }
    expect(wides.size).toBeGreaterThan(40);
    expect(talls.size).toBeGreaterThan(40);
    expect(shadows.size).toBeGreaterThan(20);
  });

  it('is done with each job when the next phrase lights up', () => {
    expect(STARTS.bilag).toBeGreaterThanOrEqual(lengthOf(ACTS.wave));
    for (const [i, job] of JOBS.slice(0, -1).entries()) {
      expect(STARTS[JOBS[i + 1]!] - STARTS[job]).toBeGreaterThanOrEqual(lengthOf(ACTS[job]));
    }
  });
});
