import { describe, expect, it } from 'vitest';

import type { AnalysisAnswer, AnalysisUnderstood } from '../api';
import { goesStraightToKi, isForKi, LONGEST_SEARCH } from './who_answers';

const TODAY = '2026-12-25';
const NONE = { bilag: 0, belop: '0.00' };

function answer(understood: Partial<AnalysisUnderstood>, hits = 3): AnalysisAnswer {
  return {
    periode: { fra: '2026-01-01', til: TODAY },
    forstatt: {
      side: null,
      ord: [],
      uten_ord: [],
      motparter: [],
      motpart_navn: null,
      prosjekter: [],
      dimensjoner: [],
      kontoer: [],
      kategorier: [],
      temaer: [],
      til_ki: false,
      ...understood,
    },
    nokkeltall: { inntekter: '0.00', kostnader: '600.00', resultat: '-600.00', forrige: null },
    antall_bilag: hits,
    maneder: [],
    fordeling: { side: 'kostnader', grupper: 'motpart', deler: [] },
    treff: [],
    antall_treff: hits,
    dekning: null,
    usikkert: NONE,
    nevner_motpart: NONE,
    ki: null,
  };
}

describe('what the books are asked about', () => {
  const typed = { length: 40, inConversation: false, hasFiles: false };

  it('is an ordinary question', () => {
    expect(goesStraightToKi(typed)).toBe(false);
    expect(goesStraightToKi({ ...typed, length: LONGEST_SEARCH })).toBe(false);
  });

  it.each([
    ['the next thing said in a conversation', { inConversation: true }],
    ['a file', { hasFiles: true }],
    ['more text than the search takes', { length: LONGEST_SEARCH + 1 }],
  ])('is not %s', (_, given) => {
    expect(goesStraightToKi({ ...typed, ...given })).toBe(true);
  });
});

describe('who answers after the books have looked', () => {
  it('is the books when they recognised something and found it', () => {
    expect(isForKi(answer({ ord: ['papir'] }), TODAY)).toBe(false);
  });

  it('is the KI when the question asks for more than a sum', () => {
    expect(isForKi(answer({ ord: ['papir'], til_ki: true }), TODAY)).toBe(true);
  });

  it('is the KI when nothing was found', () => {
    expect(isForKi(answer({ ord: ['papir'] }, 0), TODAY)).toBe(true);
  });

  it('is the KI when nothing in the question was recognised', () => {
    expect(isForKi(answer({}), TODAY)).toBe(true);
  });
});
