import { describe, expect, it } from 'vitest';

import {
  areaCountText,
  areaGroupText,
  auditorNote,
  pageLinkText,
  findingFixActions,
  groupAreas,
  layoutReview,
  reviewFactsText,
  reviewOverview,
  reviewSteps,
  runErrorText,
  sharedText,
  staleText,
  stampText,
  voucherHref,
} from './analyse_reports';
import type { DismissedFinding, RevisorArea, RevisorFinding } from './api';

const finding = (over: Partial<RevisorFinding>): RevisorFinding => ({
  kode: 'bilag_uten_dokument',
  emne: 'bilag:KONTANT:2026-0001',
  kilde: 'kontroll',
  alvor: 'se-pa',
  min_alvor: 'se-pa',
  tittel: 'Mangler dokumentasjon',
  forklaring: 'Ingen vedlegg funnet.',
  hva_gjore: 'Last opp kvittering.',
  bilag: ['2026-0001'],
  avvist: false,
  avvist_merknad: null,
  avvist_tidspunkt: null,
  ...over,
});

const area = (kode: string, over: Partial<RevisorArea> = {}): RevisorArea => ({
  kode,
  navn: kode,
  status: 'i_orden',
  kontroller: 3,
  funn: 0,
  merknad: null,
  ...over,
});

describe('words around a report', () => {
  it('stamps in Oslo time with the level by name', () => {
    expect(stampText('2026-11-26T23:30:00Z', 'thinking')).toBe('Laget 27. nov. med Smart');
    expect(staleText(1)).toBe('Laget før 1 nytt bilag');
    expect(staleText(1400)).toBe('Laget før 1\u00a0400 nye bilag');
  });

  it('says why a run stopped', () => {
    expect(runErrorText('cancelled', 'ki_turned_off', 'dyp')).toContain('slått av');
    expect(runErrorText('cancelled', null, 'revisor')).toBe('Gjennomgangen ble avbrutt.');
    expect(runErrorText('failed', 'internal_error', 'dyp')).toBe('Analysen ble ikke ferdig. Prøv igjen om litt.');
    expect(runErrorText(null, null, 'dyp')).toBe('Analysen ble ikke ferdig. Prøv igjen om litt.');
  });

  it('never calls the review an audit', () => {
    expect(auditorNote()).toContain('ikke en statsautorisert revisor');
    expect(auditorNote()).toContain('ikke revisjon eller bekreftelse etter revisorloven');
  });

  it('links to a voucher in the right year', () => {
    expect(voucherHref('2026-0042')).toBe('/bilag/?aar=2026&sok=2026-0042');
    expect(voucherHref('F-104', '2025-01-01')).toBe('/bilag/?aar=2025&sok=F-104');
    expect(voucherHref('BILAG 7')).toBe('/bilag/?sok=BILAG+7');
  });
});

describe('the areas of a review', () => {
  it('keeps what was not checked apart from what was fine', () => {
    const groups = groupAreas([
      area('bilag', { status: 'funn', funn: 2 }),
      area('mva'),
      area('lonn', { status: 'ikke_aktuelt', merknad: 'Ingen lønn i perioden.' }),
      area('bank', { status: 'ikke_mulig', merknad: 'Ingen kontoutskrift.' }),
      area('nytt', { status: 'noe_nytt' as RevisorArea['status'] }),
    ]);
    expect(groups.found.map((one) => one.kode)).toEqual(['bilag']);
    expect(groups.clean.map((one) => one.kode)).toEqual(['mva']);
    expect(groups.notRelevant.map((one) => one.kode)).toEqual(['lonn']);
    expect(groups.notChecked.map((one) => one.kode)).toEqual(['bank', 'nytt']);
  });

  it('counts them in words', () => {
    expect(areaGroupText('clean', 11)).toBe('11 områder uten avvik');
    expect(areaGroupText('notRelevant', 2)).toBe('2 områder er ikke aktuelle');
    expect(areaGroupText('notChecked', 1)).toBe('1 område er ikke kontrollert');
    expect(areaCountText(area('mva', { status: 'funn', funn: 2 }))).toBe('2 ting å se på');
    expect(areaCountText(area('mva'))).toBe('3 kontroller');
    expect(areaCountText(area('mva', { status: 'ikke_mulig' }))).toBe('');
  });
});

describe('saying a thing once', () => {
  it('is only for what every area says', () => {
    expect(sharedText(['Regnskapet', 'Regnskapet'])).toBe('Regnskapet');
    expect(sharedText(['Regnskapet', 'Banken'])).toBeNull();
    expect(sharedText(['Regnskapet', null])).toBeNull();
    expect(sharedText(['Regnskapet'])).toBeNull();
    expect(sharedText([])).toBeNull();
  });
});

describe('layoutReview', () => {
  const prior: DismissedFinding[] = [
    { kode: 'bilag_uten_dokument', emne: 'e4', tittel: 'Dobbel', merknad: 'I perm', avvist_tidspunkt: '', bilag: [] },
    { kode: 'mulig_privat', emne: 'e9', tittel: 'Mulig privat', merknad: null, avvist_tidspunkt: '', bilag: ['2026-0009'] },
  ];

  it('puts findings under their area, the most important first', () => {
    const laid = layoutReview({
      omrader: [area('bilag', { status: 'funn', funn: 2 }), area('mva')],
      funn: [
        finding({ emne: 'e1', omrade: 'bilag' }),
        finding({ emne: 'e2', omrade: 'bilag', alvor: 'viktig' }),
        finding({ emne: 'e3', omrade: null }),
      ],
    });
    expect(laid.areas.found.map((one) => one.kode)).toEqual(['bilag']);
    expect(laid.groups.map((group) => [group.title, group.findings.map((one) => one.emne)])).toEqual([
      ['bilag', ['e2', 'e1']],
      ['Annet', ['e3']],
    ]);
  });

  it('still lays out a report from before the areas', () => {
    const laid = layoutReview({
      funn: [
        finding({ emne: 'e2' }),
        finding({ emne: 'e1', alvor: 'viktig' }),
        finding({ emne: 'e3', alvor: 'trolig-ok' }),
        finding({ emne: 'e4', avvist: true, avvist_merknad: 'Kvittering i perm' }),
      ],
      avviste_funn: prior,
    });
    expect(laid.areas.found).toEqual([]);
    expect(laid.groups.map((group) => group.title)).toEqual(['Viktig', 'Se på']);
    expect(laid.minor.map((one) => one.emne)).toEqual(['e3']);
    expect(laid.dismissed.map((one) => [one.emne, one.merknad])).toEqual([
      ['e4', 'Kvittering i perm'],
      ['e9', null],
    ]);
  });
});

describe('pageLinkText', () => {
  it('names the page it opens', () => {
    expect(pageLinkText('/lager/')).toBe('Åpne Lager og innkjøp');
    expect(pageLinkText('/bank/')).toBe('Åpne Bankavstemming');
    expect(pageLinkText('/finnes-ikke/')).toBe('Åpne siden');
  });
});

describe('findingFixActions', () => {
  it('opens the bank reconciliation page when there are no single vouchers', () => {
    const actions = findingFixActions(finding({ kode: 'bank_ikke_avstemt', omrade: 'bank', bilag: [] }), '2026-01-01');
    expect(actions).toEqual([{ href: '/bank/', label: 'Åpne Bankavstemming', kind: 'page' }]);
  });

  it('pairs a single voucher button with the relevant VAT page without duplicating /bilag/', () => {
    const vat = findingFixActions(
      finding({ kode: 'utenlandsk_tjeneste_uten_omvendt_mva', omrade: 'mva', bilag: ['2026-0003'] }),
      '2026-01-01',
    );
    expect(vat).toEqual([
      { href: '/bilag/?aar=2026&sok=2026-0003', label: 'Åpne bilag 2026-0003', kind: 'voucher' },
      { href: '/mva/', label: 'Åpne Mva-melding', kind: 'page' },
    ]);

    const doc = findingFixActions(
      finding({ kode: 'bilag_uten_dokument', omrade: 'dokumentasjon', bilag: ['2026-0010'] }),
      '2026-01-01',
    );
    expect(doc).toEqual([{ href: '/bilag/?aar=2026&sok=2026-0010', label: 'Åpne bilag 2026-0010', kind: 'voucher' }]);
  });

  it('falls back to the area page for future or AI-only observations', () => {
    const obs = findingFixActions(
      finding({ kode: 'ki_observasjon', kilde: 'ki', omrade: 'mva', bilag: ['2026-0001', '2026-0002'] }),
      '2026-01-01',
    );
    expect(obs).toEqual([{ href: '/mva/', label: 'Åpne Mva-melding', kind: 'page' }]);
  });
});

describe('reviewSteps and reviewOverview', () => {
  it('puts areas with important findings first and keeps unchecked areas separate from clean ones', () => {
    const layout = layoutReview({
      omrader: [
        area('kjop', { navn: 'Kjøp og leverandørgjeld', status: 'funn', kontroller: 5, funn: 2 }),
        area('bank', { navn: 'Bank og kontanter', status: 'funn', kontroller: 4, funn: 2 }),
        area('mva', { navn: 'Merverdiavgift', status: 'funn', kontroller: 3, funn: 1 }),
        area('salg', { navn: 'Salg', status: 'i_orden', kontroller: 6, funn: 0 }),
        area('fortsatt_drift', { navn: 'Fortsatt drift', status: 'ikke_mulig', kontroller: 0, funn: 0, merknad: 'Mangler aksjekapital.' }),
        area('lonn', { navn: 'Lønn', status: 'ikke_aktuelt', kontroller: 0, funn: 0, merknad: 'Ingen ansatte.' }),
      ],
      funn: [
        finding({ kode: 'hva_passer_ikke_konto', emne: 'k1', omrade: 'kjop', alvor: 'trolig-ok' }),
        finding({ kode: 'hva_passer_ikke_konto', emne: 'k2', omrade: 'kjop', alvor: 'trolig-ok' }),
        finding({ kode: 'utenlandsk_tjeneste_uten_omvendt_mva', emne: 'm1', omrade: 'mva', alvor: 'se-pa' }),
        finding({ kode: 'bank_avvik', emne: 'b1', omrade: 'bank', alvor: 'viktig' }),
        finding({ kode: 'negativ_bank', emne: 'b2', omrade: 'bank', alvor: 'se-pa' }),
      ],
    });

    const steps = reviewSteps(layout);
    expect(steps.map((step) => [step.index, step.areaCode, step.finding.emne])).toEqual([
      [0, 'bank', 'b1'],
      [1, 'bank', 'b2'],
      [2, 'mva', 'm1'],
    ]);

    const overview = reviewOverview(layout);
    expect(overview.totalAreas).toBe(6);
    expect(overview.totalChecks).toBe(18);
    expect(overview.areaCounts).toEqual({ found: 3, clean: 1, notChecked: 1, notRelevant: 1 });
    expect(overview.importantCount).toBe(1);
    expect(overview.lookAtCount).toBe(2);
    expect(overview.minorCount).toBe(2);
    expect(overview.bars).toEqual([
      { areaCode: 'bank', areaTitle: 'Bank og kontanter', important: 1, lookAt: 1, minor: 0, totalOpen: 2 },
      { areaCode: 'mva', areaTitle: 'Merverdiavgift', important: 0, lookAt: 1, minor: 0, totalOpen: 1 },
    ]);
    expect(reviewFactsText(overview)).toBe('3 punkter å se på (1 viktig) · 6 områder (18 kontroller) · 1 ikke kontrollert');
  });

  it('formats a quiet factual summary when no open points or unchecked areas remain', () => {
    const cleanOverview = reviewOverview(
      layoutReview({
        omrader: [area('salg', { status: 'i_orden', kontroller: 6 })],
        funn: [],
      }),
    );
    expect(reviewFactsText(cleanOverview)).toBe('Ingen åpne punkter · 1 område (6 kontroller)');
  });
});
