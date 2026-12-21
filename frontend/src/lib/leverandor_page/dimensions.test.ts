import { describe, expect, it } from 'vitest';
import type { Dimension } from '../api';
import {
  activeDimensionsForSupplier,
  dimensionValueLookup,
  formatLineDimensionTags,
} from './dimensions';

const PROSJEKT_DIM: Dimension = {
  id: 1,
  code: 'PROSJEKT',
  description: 'Prosjekt',
  is_active: true,
  kind: 'PROSJEKT',
  without_label: 'Uten prosjekt',
  values: [
    { id: 10, value: 'P-UK', description: 'UK Advisory', is_active: true, lines: 2 },
    { id: 11, value: 'P-OLD', description: 'Avsluttet', is_active: false, lines: 4 },
  ],
};

const AVDELING_DIM: Dimension = {
  id: 2,
  code: 'AVDELING',
  description: 'Avdeling',
  is_active: true,
  kind: 'AVDELING',
  without_label: 'Uten avdeling',
  values: [{ id: 20, value: '10', description: 'Rådgivning', is_active: true, lines: 0 }],
};

const EMPTY_DIM: Dimension = {
  id: 3,
  code: 'TOM',
  description: 'Tom',
  is_active: true,
  kind: null,
  without_label: 'Uten tom',
  values: [{ id: 30, value: 'X', description: 'Av', is_active: false, lines: 0 }],
};

describe('leverandor_page/dimensions', () => {
  it('filters to active dimensions with at least one active value', () => {
    const inactive: Dimension = { ...AVDELING_DIM, id: 4, is_active: false };
    const result = activeDimensionsForSupplier([PROSJEKT_DIM, inactive, EMPTY_DIM, AVDELING_DIM]);
    expect(result.map((d) => d.id)).toEqual([1, 2]);
  });

  it('formats concise labels without prefix for single dimension and with prefix for multiple', () => {
    const single = dimensionValueLookup([PROSJEKT_DIM]);
    expect(formatLineDimensionTags([10, 11, 999], single)).toEqual([
      'P-UK UK Advisory',
      'P-OLD Avsluttet',
    ]);

    const multi = dimensionValueLookup([PROSJEKT_DIM, AVDELING_DIM]);
    expect(formatLineDimensionTags([10, 20], multi)).toEqual([
      'Prosjekt: P-UK UK Advisory',
      'Avdeling: 10 Rådgivning',
    ]);
  });

  it('returns an empty list when no dimension values are attached', () => {
    const lookup = dimensionValueLookup([PROSJEKT_DIM]);
    expect(formatLineDimensionTags([], lookup)).toEqual([]);
    expect(formatLineDimensionTags(undefined, lookup)).toEqual([]);
  });
});
