/**
 * The deadline rows: what each says, and which the overview card picks.
 *
 * See frister.ts for why: `done: null` read as «not sent» is a wrong «late»
 * that nothing on the screen would contradict.
 */

import { describe, expect, it } from 'vitest';

import type { Frist } from './api';
import {
  distance,
  nextUp,
  placeFor,
  shiftText,
  sourceLabel,
  statusText,
  toneOf,
} from './frister';

function frist(extra: Partial<Frist> = {}): Frist {
  return {
    kind: 'mva_melding',
    label: 'Mva-melding for 5. termin 2026 (september-oktober)',
    deadline: '2026-12-10',
    year: 2026,
    recipient: 'skatteetaten',
    files_from_myntos: true,
    done: false,
    done_by: null,
    is_overdue: false,
    note: null,
    termin: 5,
    naering: null,
    kilde: 'beregnet',
    opprinnelig_frist: null,
    flyttet_grunn: null,
    ...extra,
  };
}

describe('statusText and toneOf', () => {
  it('says late only when the backend does', () => {
    const late = frist({ is_overdue: true });
    expect(statusText(late)).toBe('Over fristen');
    expect(toneOf(late)).toBe('over');
  });

  it('says nothing about what Myntos cannot know', () => {
    const payment = frist({ kind: 'forskuddsskatt', done: null, files_from_myntos: false });
    expect(statusText(payment)).toBe('');
    expect(toneOf(payment)).toBe('unknown');
  });

  it('names who says it is met', () => {
    expect(statusText(frist({ done: true, done_by: 'myntos' }))).toBe('Sendt fra Myntos');
    expect(statusText(frist({ done: true, done_by: 'annet_program' }))).toBe(
      'Sendt fra et annet program',
    );
    expect(statusText(frist({ kind: 'arsregnskap', done: true, done_by: 'regnskapsregisteret' }))).toBe(
      'Mottatt i Regnskapsregisteret',
    );
    expect(statusText(frist({ done: true, done_by: 'skatteetaten' }))).toBe('Levert (Skatteetaten)');
    expect(statusText(frist({ done: false }))).toBe('Ikke sendt ennå');
  });

  it('distinguishes Skatteetaten dates from calculated dates', () => {
    expect(sourceLabel(frist({ kilde: 'beregnet' }))).toBe('Beregnet');
    expect(sourceLabel(frist({ kilde: 'skatteetaten' }))).toBe('Skatteetaten');
  });
});

describe('shiftText', () => {
  it('explains weekend and public holiday shifts clearly', () => {
    expect(
      shiftText(
        frist({
          kind: 'aksjonaerregisteroppgave',
          deadline: '2027-02-01',
          opprinnelig_frist: '2027-01-31',
          flyttet_grunn: 'søndag',
        }),
      ),
    ).toBe('Flyttet fra 31. jan. 2027 (søndag)');
    expect(
      shiftText(
        frist({
          kind: 'a_melding',
          deadline: '2026-04-07',
          opprinnelig_frist: '2026-04-05',
          flyttet_grunn: 'Første påskedag',
        }),
      ),
    ).toBe('Flyttet fra 05. apr. 2026 (Første påskedag)');
  });

  it('shows original date for Skatteetaten extensions and null when unshifted', () => {
    expect(
      shiftText(
        frist({
          kind: 'skattemelding',
          deadline: '2027-06-30',
          kilde: 'skatteetaten',
          opprinnelig_frist: '2027-05-31',
          flyttet_grunn: null,
        }),
      ),
    ).toBe('Opprinnelig 31. mai 2027');
    expect(shiftText(frist())).toBeNull();
  });
});

describe('distance', () => {
  it('counts calendar days from the backend’s today', () => {
    expect(distance('2026-11-06', '2026-11-06')).toBe('i dag');
    expect(distance('2026-11-07', '2026-11-06')).toBe('i morgen');
    expect(distance('2026-11-05', '2026-11-06')).toBe('i går');
    expect(distance('2026-12-10', '2026-11-06')).toBe('om 34 dager');
    expect(distance('2026-10-12', '2026-11-06')).toBe('25 dager siden');
  });

  it('is not thrown by a change to summer time', () => {
    expect(distance('2027-04-01', '2027-03-20')).toBe('om 12 dager');
  });
});

describe('placeFor', () => {
  it('points at the exact period or year where Myntos files it, and nowhere else', () => {
    expect(placeFor(frist())?.href).toBe('/mva/#2026-5');
    expect(placeFor(frist({ termin: 6, naering: 'alminnelig' }))?.href).toBe(
      '/mva/#alminnelig-2026-6',
    );
    expect(placeFor(frist({ termin: 2, naering: 'omvendtAvgiftsplikt' }))?.href).toBe(
      '/mva/#omvendtAvgiftsplikt-2026-2',
    );
    expect(placeFor(frist({ termin: 2, naering: '../bad' }))?.href).toBe('/mva/#2026-2');
    expect(placeFor(frist({ termin: null }))?.href).toBe('/mva/');
    expect(
      placeFor(frist({ kind: 'a_melding', year: 2026, termin: 11, files_from_myntos: true }))?.href,
    ).toBe('/amelding/#2026-11');
    expect(
      placeFor(frist({ kind: 'a_melding', termin: null, files_from_myntos: true }))?.href,
    ).toBe('/amelding/');
    expect(placeFor(frist({ kind: 'a_melding', files_from_myntos: false }))).toBeNull();
    expect(
      placeFor(frist({ kind: 'sammenstillingsoppgave', year: 2026, files_from_myntos: true }))
        ?.href,
    ).toBe('/amelding/?aar=2026#sammenstilling');
    expect(placeFor(frist({ kind: 'skattemelding', year: 2026 }))?.href).toBe(
      '/skattemelding/#2026',
    );
    expect(placeFor(frist({ kind: 'skattemelding', files_from_myntos: false }))).toBeNull();
    expect(
      placeFor(frist({ kind: 'aksjonaerregisteroppgave', year: 2026, files_from_myntos: true }))
        ?.href,
    ).toBe('/aksjonaer/#2026');
    expect(
      placeFor(frist({ kind: 'aksjonaerregisteroppgave', files_from_myntos: false })),
    ).toBeNull();
    expect(
      placeFor(frist({ kind: 'arsregnskap', year: 2026, files_from_myntos: true }))?.href,
    ).toBe('/aarsregnskap/#2026');
    expect(placeFor(frist({ kind: 'arsregnskap', files_from_myntos: false }))).toBeNull();
    expect(
      placeFor(frist({ kind: 'forskuddsskatt', files_from_myntos: false })),
    ).toBeNull();
    expect(
      placeFor(frist({ kind: 'annen_skattefrist', files_from_myntos: false })),
    ).toBeNull();
  });
});

describe('nextUp', () => {
  it('puts what is missed first, leaves out what is met, and stops at the limit', () => {
    const met = frist({ label: 'met', deadline: '2026-11-10', done: true, done_by: 'myntos' });
    const soon = frist({ label: 'soon', deadline: '2026-12-10' });
    const unknown = frist({ label: 'unknown', kind: 'forskuddsskatt', deadline: '2027-02-15', done: null });
    const later = frist({ label: 'later', deadline: '2027-05-31' });
    const missed = frist({ label: 'missed', deadline: '2026-10-12', is_overdue: true });
    const rows = [missed, met, soon, unknown, later];
    expect(nextUp(rows, 3).map((row) => row.label)).toEqual(['missed', 'soon', 'unknown']);
    expect(nextUp([met], 3)).toEqual([]);
  });
});
