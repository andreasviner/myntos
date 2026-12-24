import { describe, expect, it } from 'vitest';

import { renderOverviewMynt } from './home_mynt_art';
import { ACTS, KEYS, PACE, lengthOf } from './mynt_acts';
import type { Act } from './mynt_acts';
import { Actor } from './mynt_actor';
import type { Frame } from './mynt_actor';
import {
  ANSWER,
  ASLEEP,
  AT_EASE,
  CALCULATE,
  DOZE_OFF,
  FETCH_CALCULATOR,
  GREET,
  NOD,
  PEEK,
  WAKE_UP,
  leaning,
} from './mynt_overview_acts';
import { REST } from './mynt_rig';
import type { Joint } from './mynt_rig';

const FRAME_MS = 1000 / 60;
const AFTER = 900 / PACE;

function run(mynt: Actor, ms: number, look: (frame: Frame) => void = () => {}): void {
  for (let at = 0; at < ms; at += FRAME_MS) {
    mynt.tick(FRAME_MS);
    look(mynt.frame());
  }
}

function standsStill(mynt: Actor): void {
  expect(mynt.busy).toBe(false);
  expect(mynt.prop).toBeNull();
  expect(mynt.inFront).toBe(false);
  expect(mynt.finger).toBe(false);
  for (const joint of ['r1', 'r2', 'l1', 'l2', 'by', 'tilt', 'lid', 'rfx', 'lfy'] as Joint[]) {
    expect(Math.abs(mynt.pose[joint] - REST[joint])).toBeLessThan(8);
  }
}

/** He is counting, and the answer comes after this many milliseconds. */
function asked(ms: number): Actor {
  const mynt = new Actor({});
  mynt.keep(CALCULATE);
  mynt.play(FETCH_CALCULATOR);
  run(mynt, ms);
  return mynt;
}
const answered = (mynt: Actor): void => {
  mynt.keep(null);
  if (mynt.finger) mynt.play(ANSWER, true);
  else mynt.play(NOD);
};

describe('Mynt on the overview', () => {
  it.each<[string, Act]>([
    ['a wave', GREET],
    ['a look at a receipt', PEEK],
    ['a nod', NOD],
    ['waking up', WAKE_UP],
  ])('stands where he stood after %s', (_, act) => {
    const mynt = new Actor({});
    mynt.play(act);
    run(mynt, lengthOf(act) + AFTER, (frame) => expect(JSON.stringify(frame)).not.toContain('NaN'));
    standsStill(mynt);
  });

  it('has a small answer to everything', () => {
    for (const act of [GREET, NOD]) expect(lengthOf(act)).toBeLessThan(2000);
    expect(lengthOf(PEEK)).toBeLessThan(3600);
  });

  it('counts for as long as the AI thinks, and shows the check only with the answer', () => {
    const mynt = asked(30_000);
    expect(mynt.prop).toBe('calculator');
    const seen = new Set<number>();
    run(mynt, lengthOf(CALCULATE), ({ figures }) => seen.add(figures));
    expect([...seen].sort()).toEqual([0, 1, 2, 3]);
    answered(mynt);
    let most = 0;
    run(mynt, lengthOf(ANSWER) + AFTER, ({ figures }) => (most = Math.max(most, figures)));
    expect(most).toBe(KEYS.length);
    standsStill(mynt);
  });

  it('is done with the calculator whenever the answer comes', () => {
    for (let ms = 0; ms < 9000; ms += 350) {
      const mynt = asked(ms);
      answered(mynt);
      run(mynt, lengthOf(ANSWER) + 2 * AFTER);
      standsStill(mynt);
    }
  });

  it('puts the calculator away when there is no answer, and gets it out for the next one', () => {
    for (const ms of [200, 900, 1800, 5000]) {
      const mynt = asked(ms);
      mynt.keep(null);
      mynt.play(AT_EASE);
      run(mynt, 300);
      mynt.keep(CALCULATE);
      mynt.play(FETCH_CALCULATOR);
      run(mynt, 6000);
      expect(mynt.prop).toBe('calculator');
      expect(mynt.finger).toBe(true);
      mynt.keep(null);
      mynt.play(AT_EASE);
      run(mynt, 3 * AFTER);
      standsStill(mynt);
    }
  });

  it('puts his finger on the keys he presses while he counts', () => {
    const mynt = asked(lengthOf(FETCH_CALCULATOR));
    let before = 0;
    let presses = 0;
    run(mynt, lengthOf(CALCULATE), ({ figures }) => {
      if (figures > before) {
        const at = mynt.reach(KEYS[figures - 1]!);
        expect(Math.hypot(at!.finger.x - at!.key.x, at!.finger.y - at!.key.y)).toBeLessThan(3);
        presses += 1;
      }
      before = figures;
    });
    expect(presses).toBeGreaterThanOrEqual(5);
  });

  it('leans towards the question box, and not when it is left', () => {
    const mynt = new Actor({});
    mynt.base = leaning(1);
    mynt.look({ x: 1, y: 0 });
    run(mynt, 2000);
    expect(mynt.pose.tilt).toBeGreaterThan(REST.tilt + 3);
    expect(mynt.pose.ex).toBeGreaterThan(2);
    mynt.base = {};
    mynt.look(null);
    run(mynt, 2000);
    standsStill(mynt);
  });

  it('sits asleep with his eyes shut until he is woken, and then rests completely', () => {
    const mynt = new Actor({});
    mynt.base = ASLEEP;
    mynt.play(DOZE_OFF);
    run(mynt, lengthOf(DOZE_OFF) + 8000);
    expect(mynt.pose.lid).toBeCloseTo(ASLEEP.lid!, 1);
    expect(mynt.frame().closed).toBe(true);
    expect(Math.abs(mynt.pose.ex)).toBeLessThan(0.1);
    let seconds = 0;
    while (mynt.tick(50) && seconds < 60) {
      seconds += 0.05;
      expect(Math.abs(mynt.pose.ex)).toBeLessThan(0.1);
    }
    expect(seconds).toBeLessThan(30);
    expect(mynt.pose.lid).toBeCloseTo(ASLEEP.lid!, 1);
    expect(mynt.frame().closed).toBe(true);
    expect(mynt.pose.by).toBeCloseTo(ASLEEP.by!, 0);
    mynt.base = {};
    mynt.play(WAKE_UP);
    run(mynt, lengthOf(WAKE_UP) + AFTER);
    expect(mynt.frame().closed).toBe(false);
    standsStill(mynt);
  });

  it('never sinks into the ground or stretches, awake or asleep', () => {
    const mynt = new Actor({});
    mynt.base = ASLEEP;
    mynt.play(DOZE_OFF);
    const look = ({ legRight }: Frame): void => {
      expect(Number(/ (\S+)L/.exec(legRight)?.[1])).toBeLessThanOrEqual(163);
      expect(Math.abs(mynt.pose.tall - 1)).toBeLessThan(0.07);
      expect(mynt.pose.by).toBeLessThan(21);
    };
    run(mynt, lengthOf(DOZE_OFF) + AFTER, look);
    mynt.base = {};
    mynt.play(WAKE_UP);
    run(mynt, lengthOf(WAKE_UP) + AFTER, look);
  });

  it('finds the plane he throws when he is bored among his things', () => {
    const mynt = new Actor({});
    mynt.play(ACTS.faktura);
    let flew = false;
    run(mynt, lengthOf(ACTS.faktura) + AFTER, ({ plane }) => (flew ||= plane !== null));
    expect(flew).toBe(true);
    standsStill(mynt);
  });

  it('is drawn from tokens, with his sparkles and everything he needs', () => {
    const svg = renderOverviewMynt();
    expect(svg).not.toMatch(/#[0-9a-fA-F]{3,8}\b|NaN|undefined/);
    expect(svg).toContain('mynt-sparkles');
    expect(svg.match(/class="mynt-z"/g)).toHaveLength(3);
    expect(svg.match(/data-mynt-prop="\w+" display="none"/g)).toHaveLength(3);
    expect(svg).not.toContain('hero-mynt');
  });
});
