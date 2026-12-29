import { describe, expect, it } from 'vitest';
import {
  buildTestCompanyName,
  nextTestCompanyName,
  swapSuggestedOrgForm,
} from './test_names';

describe('test company name suggestions', () => {
  it('generates valid AS and ENK suggestions avoiding existing names', () => {
    const first = nextTestCompanyName('AS', ['Nordlys Test AS']);
    expect(first).not.toBe('Nordlys Test AS');
    expect(first.endsWith(' Test AS')).toBe(true);
    expect(swapSuggestedOrgForm(first, 'ENK')).toBe(first.replace(/ AS$/, ' ENK'));

    const second = nextTestCompanyName('ENK', [], first);
    expect(second.endsWith(' Test ENK')).toBe(true);
  });

  it('swaps org-form suffix only for suggested names, preserving custom user input', () => {
    expect(swapSuggestedOrgForm(buildTestCompanyName('Nordlys', 'AS'), 'ENK')).toBe(
      'Nordlys Test ENK',
    );
    expect(swapSuggestedOrgForm('Mitt eget øvingsfirma AS', 'ENK')).toBeNull();
  });
});
