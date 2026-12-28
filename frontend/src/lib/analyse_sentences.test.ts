import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  answerSentence,
  caveatsOf,
  hoursSentence,
  isUnsure,
  mayLack,
  sideOf,
  whyText,
  yearBeforeSentence,
} from './analyse_sentences';
import type { AnalysisAnswer, AnalysisHit, AnalysisUnderstood } from './api';

const TODAY = '2026-11-27';
const NONE = { bilag: 0, belop: '0.00' };

afterEach(() => vi.unstubAllGlobals());

function english(): void {
  vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
}

/** The text with ordinary spaces, so the expectations are readable. */
const plain = (text: string | null): string | null => text?.replaceAll('\u00a0', ' ') ?? null;

const hit = (over: Partial<AnalysisHit> = {}): AnalysisHit => ({
  id: 'vare:1',
  bilag_id: 1,
  bilagsnr: '2025-0001',
  dato: '2025-03-01',
  side: 'kostnader',
  tekst: 'Kopipapir A4',
  motpart: 'Staples',
  konto: '6800',
  kontonavn: 'Kontorrekvisita',
  kategori: null,
  prosjekter: [],
  belop: '4210.00',
  antall: null,
  enhet: null,
  treff: 'varelinje',
  kilde: 'dokument',
  sikkerhet: 'sikker',
  dokument_id: 1,
  ...over,
});

function answer(said: Partial<AnalysisUnderstood>, over: Partial<AnalysisAnswer> = {}): AnalysisAnswer {
  return {
    periode: { fra: '2025-01-01', til: '2025-12-31' },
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
      ...said,
    },
    nokkeltall: { inntekter: '0.00', kostnader: '4210.00', resultat: '-4210.00', forrige: null },
    antall_bilag: 12,
    maneder: [],
    fordeling: { side: 'kostnader', grupper: 'motpart', deler: [] },
    treff: [hit()],
    antall_treff: 12,
    dekning: { med_varelinjer: NONE, ikke_lest: NONE, uten_dokument: NONE },
    usikkert: NONE,
    nevner_motpart: NONE,
    ki: null,
    ...over,
  };
}

const STAPLES = [{ key: '12', label: 'Staples', active: true }];
const HYTTA = [{ key: '3', label: 'Hytta', active: true }];
const say = (one: AnalysisAnswer): string | null => plain(answerSentence(one, TODAY));

describe('answerSentence', () => {
  it('says what was bought, from whom and when', () => {
    expect(say(answer({ ord: ['papir'], motparter: STAPLES }))).toBe(
      'Dere kjøpte papir for 4 210 kr fra Staples i 2025, fordelt på 12 bilag.',
    );
  });

  it('says «brukte» about what is not goods on a document', () => {
    expect(say(answer({ ord: ['husleie'] }, { treff: [hit({ treff: 'konto', kilde: null })] }))).toBe(
      'Dere brukte 4 210 kr på husleie i 2025, fordelt på 12 bilag.',
    );
    expect(say(answer({ kontoer: [{ key: '6800', label: '6800 Kontorrekvisita', active: true }] }))).toBe(
      'Dere brukte 4 210 kr på kontorrekvisita i 2025, fordelt på 12 bilag.',
    );
    expect(say(answer({ motparter: STAPLES }, { antall_bilag: 1 }))).toBe('Dere brukte 4 210 kr hos Staples i 2025, på ett bilag.');
  });

  it('never gives a figure as complete when documents are unread', () => {
    const one = answer(
      { ord: ['papir'], motparter: STAPLES },
      { dekning: { med_varelinjer: NONE, ikke_lest: { bilag: 3, belop: '900.00' }, uten_dokument: NONE } },
    );
    expect(mayLack(one)).toBe(true);
    expect(say(one)).toBe('Så langt finner vi 4 210 kr til papir fra Staples i 2025, fordelt på 12 bilag.');
    expect(say({ ...one, antall_treff: 0 })).toBe('Vi har ikke funnet papir fra Staples i 2025 ennå.');
  });

  it('gives income, costs and what is left for a project', () => {
    const project = answer(
      { prosjekter: HYTTA },
      { nokkeltall: { inntekter: '120000.00', kostnader: '80000.00', resultat: '40000.00', forrige: null } },
    );
    expect(sideOf(project)).toBeNull();
    expect(say(project)).toBe(
      'Prosjektet Hytta hadde 120 000 kr i inntekter og 80 000 kr i kostnader i 2025, fordelt på 12 bilag. Det er 40 000 kr i pluss.',
    );
    const loss = { ...project, nokkeltall: { inntekter: '10.00', kostnader: '30.00', resultat: '-20.00', forrige: null } };
    expect(say(loss)).toContain('Det er 20 kr i minus.');
  });

  it('speaks of income as income', () => {
    const sold = { nokkeltall: { inntekter: '9000.00', kostnader: '0.00', resultat: '9000.00', forrige: null } };
    expect(say(answer({ side: 'inntekter' }, sold))).toBe('Dere hadde 9 000 kr i inntekter i 2025, fordelt på 12 bilag.');
    expect(say(answer({ ord: ['ved'], motparter: STAPLES }, sold))).toBe(
      'Dere solgte ved for 9 000 kr til Staples i 2025, fordelt på 12 bilag.',
    );
  });

  it('says plainly when there is nothing', () => {
    expect(say(answer({ ord: ['papir'], motpart_navn: 'Ukjent AS' }, { antall_treff: 0 }))).toBe('Vi fant ikke papir fra Ukjent AS i 2025.');
    expect(say(answer({}, { antall_treff: 0 }))).toBe('Vi fant ikke noe i 2025.');
  });

  it('names a few words, not twelve', () => {
    expect(say(answer({ ord: ['papir', 'a4', 'kopi', 'ark', 'blokk'] }))).toContain('kjøpte papir, a4, kopi eller 2 til for');
  });

  it('is a whole English sentence in English', () => {
    english();
    expect(say(answer({ ord: ['papir'], motparter: STAPLES }))).toBe(
      'You bought papir for NOK 4,210 from Staples in 2025, across 12 vouchers.',
    );
    expect(say(answer({ prosjekter: HYTTA }))).toBe('You spent NOK 4,210 on the project Hytta in 2025, across 12 vouchers.');
  });
});

describe('yearBeforeSentence', () => {
  const withBefore = (kostnader: string): AnalysisAnswer =>
    answer(
      { ord: ['papir'] },
      {
        nokkeltall: {
          inntekter: '0.00',
          kostnader: '4210.00',
          resultat: '-4210.00',
          forrige: { inntekter: '0.00', kostnader, resultat: '0.00' },
        },
      },
    );

  it('compares when there is something to compare with', () => {
    expect(plain(yearBeforeSentence(withBefore('3900.00'), TODAY))).toBe('Året før var det 3 900 kr. Det er 8 % mer nå.');
    expect(plain(yearBeforeSentence(withBefore('8420.00'), TODAY))).toBe('Året før var det 8 420 kr. Det er 50 % mindre nå.');
    expect(plain(yearBeforeSentence(withBefore('0.00'), TODAY))).toBe('Året før var det ingenting.');
    expect(yearBeforeSentence(answer({ ord: ['papir'] }), TODAY)).toBeNull();
  });
});

describe('caveatsOf', () => {
  const unread = { med_varelinjer: NONE, ikke_lest: { bilag: 3, belop: '900.00' }, uten_dokument: NONE };
  const texts = (one: AnalysisAnswer): Array<string | null> => caveatsOf(one).map((caveat) => plain(caveat.text));

  it('says nothing when nothing is missing', () => {
    expect(texts(answer({ ord: ['papir'] }))).toEqual([]);
  });

  it('says why documents are unread, and whether that is about to change', () => {
    const run = { id: 1, status: 'running' as const, step: null, done: 0, total: 3, teller: null, venter: null };
    expect(texts(answer({}, { dekning: unread, ki: { bilag: null, dokumenter: run } }))[0]).toBe(
      'KI leser 3 bilag nå, så tallet kan bli høyere.',
    );
    expect(texts(answer({}, { dekning: unread, ki: { bilag: null, dokumenter: null } }))[0]).toBe(
      '3 bilag er ikke lest ennå, så tallet kan bli høyere.',
    );
    expect(texts(answer({}, { dekning: unread }))[0]).toBe(
      'Dokumentet på 3 bilag er ikke lest, siden KI er av. Tallet kan derfor være for lavt.',
    );
  });

  it('says what is unsure and what was left out', () => {
    expect(
      texts(
        answer({ motparter: STAPLES }, { usikkert: { bilag: 1, belop: '450.00' }, nevner_motpart: { bilag: 2, belop: '900.00' } }),
      ),
    ).toEqual([
      '450 kr av dette er vi ikke helt sikre på. Linjene er merket under.',
      '2 bilag til (900 kr) nevner Staples i teksten eller på dokumentet, men er ført på en annen eller uten navn. De er ikke regnet med.',
    ]);
  });
});

describe('hoursSentence', () => {
  it('keeps the hours apart from the booked figures', () => {
    expect(plain(hoursSentence({ timer: '12.50', fakturerbare: '10.00', intern_kostnad: '6250.00' }))).toBe(
      'I tillegg er det ført 12,5 timer på prosjektet, 10 av dem fakturerbare. De har kostet 6 250 kr internt, som ikke er med i tallene over.',
    );
    expect(plain(hoursSentence({ timer: '3.00', fakturerbare: '0.00', intern_kostnad: null }))).toBe(
      'I tillegg er det ført 3 timer på prosjektet. Timene er ikke med i tallene over.',
    );
  });

  it('says nothing without hours', () => {
    expect(hoursSentence(undefined)).toBeNull();
    expect(hoursSentence(null)).toBeNull();
    expect(hoursSentence({ timer: '0.00', fakturerbare: '0.00', intern_kostnad: null })).toBeNull();
  });
});

describe('why a line counted', () => {
  it('is in plain words', () => {
    expect(whyText(hit())).toBe('Linje KI leste på dokumentet');
    expect(whyText(hit({ treff: 'konto', kilde: null }))).toBe('Ført på Kontorrekvisita');
    expect(whyText(hit({ treff: 'filter', kilde: null }))).toBeNull();
    expect(isUnsure(hit({ sikkerhet: 'trenger_menneske' }))).toBe(true);
    expect(isUnsure(hit({ sikkerhet: 'bekreftet' }))).toBe(false);
  });
});
