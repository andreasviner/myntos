/**
 * Invariants for the two scenes with Mynt on the analysis page
 * (`analyse_mynt_art.ts` and `styles/analyse-mynt.css`):
 *
 * - Tokens only, no words, and no id twice, however many are on the page.
 * - The arms are fastened to him in every pose he can be sent to.
 * - The drawing and the style sheet know the same parts and the same distances.
 * - Every movement ends where it began, so nothing jumps when it starts again.
 */

import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

import { bokPose, lupePose, myntLeserBok, myntMedLupe } from './analyse_mynt_art';
import { COIN_GEOMETRY, MASCOT_TOKENS } from './mascot';

const css = readFileSync(
  join(dirname(fileURLToPath(import.meta.url)), '..', 'styles', 'analyse-mynt.css'),
  'utf8',
).replace(/\/\*[\s\S]*?\*\//g, '');

const SCENES = { myntMedLupe, myntLeserBok };
const both = myntMedLupe() + myntLeserBok();

const all = (text: string, pattern: RegExp): string[] =>
  [...text.matchAll(pattern)].map((match) => match[1]!);

/** Each `@keyframes` by name, as a list of moments with what is set in them. */
const keyframes = new Map(
  [...css.matchAll(/@keyframes ([\w-]+) \{([\s\S]*?)\n\}/g)].map(([, name, body]) => [
    name!,
    [...body!.matchAll(/([\d.%,\s]+|from) \{([^}]*)\}/g)].map(([, at, set]) => ({
      at: at!.split(',').map((moment) => moment.trim()),
      set: set!.trim(),
    })),
  ]),
);

describe.each(Object.entries(SCENES))('%s', (_, draw) => {
  it('is a small decorative drawing in the colours of the mascot, without words', () => {
    const svg = draw();
    expect(svg.startsWith('<svg ')).toBe(true);
    expect(svg.endsWith('</svg>')).toBe(true);
    expect(svg).toContain('aria-hidden="true"');
    // Match balanced tags directly instead of stripping tags with `.replace`,
    // which triggers CodeQL `js/incomplete-multi-character-sanitization`.
    expect(svg).toMatch(/^(?:<[^<>]+>)+$/);
    expect(svg).not.toMatch(/NaN|undefined|<text/);
    expect(svg.length).toBeLessThan(8000);

    const tokens = new Set<string>(Object.values(MASCOT_TOKENS));
    for (const colour of all(svg, /(?:fill|stroke)="([^"]+)"/g)) {
      if (colour !== 'none') expect(tokens).toContain(colour);
    }
  });

  it('never shares an id with another drawing, and only points to its own', () => {
    const [one, two] = [draw(), draw()];
    const ids = all(one + two, / id="([^"]+)"/g);
    expect(new Set(ids).size).toBe(ids.length);
    for (const id of all(one, /url\(#([^)]+)\)/g)) expect(one).toContain(` id="${id}"`);
  });
});

describe('the poses', () => {
  it.each(['a', 'm', 'b', 'n', 'c'] as const)('hides the end of the arm behind the coin at %s', (stop) => {
    const { armEnd, middle } = lupePose(stop);
    const reach = COIN_GEOMETRY.radius - COIN_GEOMETRY.limbStroke / 2;
    expect(Math.hypot(armEnd.x - middle.x, armEnd.y - middle.y)).toBeLessThan(reach);
  });

  it.each(['l1', 'l2', 'l3', 'l4', 'g', 'o'] as const)('gets the pencil all the way to %s', (place) => {
    const { pencil, tip } = bokPose(place);
    expect(pencil.x).toBeCloseTo(tip.x, 3);
    expect(pencil.y).toBeCloseTo(tip.y, 3);
  });
});

describe('analyse-mynt.css', () => {
  it('uses the parts and the distances that the drawings have', () => {
    const classes = new Set(all(both, /class="([^"]+)"/g).flatMap((names) => names.split(' ')));
    for (const name of all(css, /\.((?:lupe|bok|mynt|analyse)-[\w-]+)/g)) expect(classes).toContain(name);

    const given = new Set([...all(both, /(--[\w-]+):/g), '--runde']);
    for (const name of all(css, /var\((--[\w-]+)\)/g)) expect(given).toContain(name);
  });

  it('only runs movements that exist, and moves nothing for those who want less motion', () => {
    const names = all(css, /animation-name: ([^;]+);/g).flatMap((list) => list.split(', '));
    expect(names.length).toBeGreaterThan(0);
    for (const name of names) expect(keyframes.has(name), name).toBe(true);

    const motion = css.indexOf('@media (prefers-reduced-motion: no-preference)');
    expect(motion).toBeGreaterThan(0);
    expect(css.slice(0, motion)).not.toContain('animation');
  });

  it('only animates what the browser can move without laying out the page', () => {
    for (const [name, moments] of keyframes) {
      const set = moments.flatMap((moment) => all(moment.set, /([\w-]+):/g));
      expect(
        set.filter((property) => !/^(translate|rotate|scale|transform|opacity|animation-timing-function)$/.test(property)),
        name,
      ).toEqual([]);
    }
  });

  it('ends every round where it began', () => {
    for (const [name, moments] of keyframes) {
      // The one that runs once, when he settles down.
      if (name === 'mynt-til-ro') continue;
      const start = moments.find(({ at }) => at.includes('0%'));
      const end = moments.find(({ at }) => at.includes('100%'));
      expect(start, name).toBeDefined();
      // The pages that turn are out of sight at both ends.
      if (name.startsWith('bok-blad')) {
        expect([start!.set, end!.set].every((set) => set.includes('opacity: 0;')), name).toBe(true);
      } else {
        expect(end, name).toBe(start);
      }
    }
  });

  it.each(['', '-rolig'])('keeps what is under the glass in step with it (lupe-flytt%s)', (state) => {
    const beat = (name: string) =>
      keyframes.get(name + state)!.map(({ at, set }) => [at, set.includes('linear')]);
    expect(beat('lupe-bilde')).toEqual(beat('lupe-flytt'));
  });
});
