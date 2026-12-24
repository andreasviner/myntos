import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

import { DISC, renderHeroMynt, renderMilledDisc } from './home_hero_art';
import { JOBS, KEYS } from './mynt_acts';
import { CONFETTI } from './mynt_actor';

const HERO = readFileSync(
  join(dirname(fileURLToPath(import.meta.url)), '..', 'components', 'home', 'HomePublicHero.astro'),
  'utf8',
);

describe('front page hero artwork', () => {
  const mynt = renderHeroMynt();

  it('uses tokens only, never hex, in every drawing', () => {
    for (const svg of [renderMilledDisc(), mynt]) {
      expect(svg).not.toMatch(/#[0-9a-fA-F]{3,8}\b|NaN|undefined/);
      expect(svg).toContain('aria-hidden="true"');
    }
  });

  it('stands with his hand in the air and nothing in it before any script runs', () => {
    expect(mynt.match(/data-mynt-prop="\w+" display="none"/g)).toHaveLength(3);
    const hand = /data-mynt="armRight" d="M\S+ \S+Q\S+ \S+ (\S+) (\S+)"/.exec(mynt);
    expect(Number(hand?.[1])).toBeGreaterThan(165);
    expect(Number(hand?.[2])).toBeLessThan(75);
  });

  it('has a part for everything that moves', () => {
    expect(mynt.match(/data-mynt="key"/g)).toHaveLength(KEYS.length);
    expect(mynt.match(/data-mynt="figure"/g)).toHaveLength(KEYS.length);
    expect(mynt.match(/data-mynt="piece"/g)).toHaveLength(CONFETTI.length);
    expect(mynt.match(/class="mynt-z"/g)).toHaveLength(3);
  });

  it('draws a whole number of ticks, so a turned edge lands on the same picture', () => {
    expect(renderMilledDisc()).toContain(`pathLength="${DISC.ticks * 100}"`);
    expect(renderMilledDisc()).toContain('stroke-dasharray="26 74"');
    expect(360 % DISC.ticks).toBe(0);
  });

  it('has a phrase in the lead for each job', () => {
    for (const job of JOBS) {
      expect(HERO).toContain(`data-hero-does="${job}" style={\`--hero-at: \${STARTS.${job}}ms\`}`);
    }
  });
});
