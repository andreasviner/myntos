import { describe, expect, it } from 'vitest';

import { levelNames, placeText, shown, timeLeftText, waitedText, waitingText, type Shown } from './analyse_progress';

const PARTS: Shown['deler'] = [
  { navn: 'Lese nye bilag', status: 'ferdig' },
  { navn: 'Gå gjennom kontrollene', status: 'ferdig' },
  { navn: 'Vurdere funnene', status: 'na' },
  { navn: 'Sjekke svaret mot regnskapet', status: 'venter' },
];

const at = (over: Partial<Shown> = {}): Shown => ({
  prosent: 34,
  na: 'Vurderer funn 13 av 48',
  deler: PARTS,
  igjen_sekunder: null,
  venter: null,
  ...over,
});

describe('what is shown of a run', () => {
  it('is what the server says', () => {
    const framdrift = { ...at(), prosent: 34 };
    expect(shown({ step: 'Vurderer funnene', teller: null, framdrift })).toBe(framdrift);
  });

  it('has something to say before the server has', () => {
    expect(shown(null)).toMatchObject({ prosent: null, na: 'Gjør klart', deler: [] });
    expect(shown({ step: 'Leser bilagene', teller: 'bilag' })).toMatchObject({ prosent: null, na: 'Leser bilagene' });
  });
});

describe('the place among the parts, and the time', () => {
  it('says which part it is on and how long is left', () => {
    expect(placeText(at())).toBe('Del 3 av 4');
    expect(placeText(at({ igjen_sekunder: 130 }))).toBe('Del 3 av 4, omtrent 2 minutter igjen');
  });

  it('says how long it has waited instead, while it waits', () => {
    expect(placeText(at({ igjen_sekunder: 130, venter: { grunn: 'tur', sekunder: 43, foran: 2 } }))).toBe('Del 3 av 4, har ventet i 40 sekunder');
  });

  it('leaves the part out of a job with only one', () => {
    const one = at({ deler: PARTS.slice(2, 3), igjen_sekunder: 700 });
    expect(placeText(one)).toBe('Omtrent 10 minutter igjen');
    expect(placeText({ ...one, igjen_sekunder: null })).toBe('');
  });

  it('is said more roughly the longer it is', () => {
    const minutes = (count: number): string => timeLeftText(count * 60);
    expect(minutes(0.4)).toBe('under et minutt igjen');
    expect(minutes(0.8)).toBe('omtrent et minutt igjen');
    expect(minutes(7.4)).toBe('omtrent 7 minutter igjen');
    expect(minutes(12)).toBe('omtrent 10 minutter igjen');
    expect(minutes(58)).toBe('omtrent en time igjen');
    expect(minutes(170)).toBe('omtrent 3 timer igjen');
    expect(waitedText(7)).toBe('har ventet i 5 sekunder');
    expect(waitedText(59)).toBe('har ventet i 55 sekunder');
    expect(waitedText(190)).toBe('har ventet i 3 minutter');
  });
});

describe('waiting for Lite', () => {
  it('says why, and that it goes on by itself', () => {
    expect(waitingText({ grunn: 'i_bruk', foran: null })).toContain('er i bruk akkurat nå');
    expect(waitingText({ grunn: 'tur', foran: 1 })).toContain('En jobb er foran i køen');
    expect(waitingText({ grunn: 'tur', foran: 3 })).toContain('3 jobber er foran i køen');
    expect(waitingText({ grunn: 'tur', foran: null })).toContain('tas etter tur');
    for (const grunn of ['tur', 'i_bruk'] as const) {
      expect(waitingText({ grunn, foran: 2 })).toContain('Vi fortsetter av oss selv');
    }
  });

  it('names the levels there is no queue for, to somebody who has them', () => {
    expect(levelNames([])).toBeNull();
    expect(levelNames(['medium'])).toBe('Medium');
    expect(levelNames(['medium', 'thinking', 'ultra'])).toBe('Medium, Smart eller Ultra');
    expect(waitingText({ grunn: 'i_bruk', foran: null }, 'Medium')).toContain('eller du kan avbryte og velge Medium.');
  });
});
