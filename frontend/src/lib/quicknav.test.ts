import { describe, expect, it } from 'vitest';

import {
  ALL_QUICK_NAV_ITEMS,
  APP_MODULE_GROUPS,
  filterQuickNav,
  findNavItemByHref,
  isActiveNavPath,
  isSpecialtyCompacted,
} from './quicknav';

describe('quicknav module directory and filtering', () => {
  it('filters across Norwegian labels, keywords, and paths', () => {
    const mva = filterQuickNav(ALL_QUICK_NAV_ITEMS, 'mva');
    expect(mva.some((item) => item.href === '/mva/')).toBe(true);

    const rf1086 = filterQuickNav(ALL_QUICK_NAV_ITEMS, 'rf-1086');
    expect(rf1086.map((item) => item.href)).toEqual(['/aksjonaer/']);

    const camt = filterQuickNav(ALL_QUICK_NAV_ITEMS, 'camt');
    expect(camt.map((item) => item.href)).toEqual(['/bank/', '/betalinger/']);

    // /firmakort/ uses DEFAULT_CARD_LIABILITY_ACCOUNT = 2385 (not legacy 2490).
    const cardAccount = filterQuickNav(ALL_QUICK_NAV_ITEMS, '2385');
    expect(cardAccount.map((item) => item.href)).toEqual(['/firmakort/']);
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, '2490').some((i) => i.href === '/firmakort/')).toBe(
      false,
    );
  });

  it('ranks direct label matches ahead of keyword and group matches while keeping tie order', () => {
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'mva')[0]?.href).toBe('/mva/');
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'bank')[0]?.href).toBe('/bank/');
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'ki')[0]?.href).toBe('/ki/');
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'lønn')[0]?.href).toBe('/lonn/');

    const custom = [
      { href: '/a/', label: 'Annet', group: 'Test', keywords: 'faktura' },
      { href: '/a2/', label: 'Tillegg', group: 'Test', keywords: 'faktura' },
      { href: '/b/', label: 'Leverandørfaktura', group: 'Test', keywords: '' },
      { href: '/c/', label: 'Ny faktura', group: 'Test', keywords: '' },
      { href: '/d/', label: 'Fakturaoversikt', group: 'Test', keywords: '' },
      { href: '/e/', label: 'Faktura', group: 'Test', keywords: '' },
      { href: '/faktura-logg/', label: 'Hendelser', group: 'Test', keywords: '' },
    ] as const;

    expect(filterQuickNav(custom, 'faktura').map((i) => i.href)).toEqual([
      '/e/',
      '/d/',
      '/c/',
      '/b/',
      '/faktura-logg/',
      '/a/',
      '/a2/',
    ]);
  });

  it('returns every item when query is blank and requires all space-separated tokens', () => {
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, '   ')).toHaveLength(ALL_QUICK_NAV_ITEMS.length);
    const multi = filterQuickNav(ALL_QUICK_NAV_ITEMS, 'lønn a02');
    expect(multi.map((item) => item.href)).toEqual(['/amelding/']);
  });

  it('includes /byraa/ in Regnskap og kontroll and newly added routes + Norwegian synonyms', () => {
    const regnskap = APP_MODULE_GROUPS.find((g) => g.id === 'regnskap');
    expect(regnskap?.items.some((i) => i.href === '/byraa/')).toBe(true);

    const byHref = new Map(ALL_QUICK_NAV_ITEMS.map((item) => [item.href, item]));
    expect(byHref.has('/nytt-selskap/')).toBe(true);
    expect(byHref.has('/mva-justeringer/')).toBe(true);
    expect(byHref.has('/godkjenning/')).toBe(true);
    expect(byHref.has('/buskap/')).toBe(true);
    expect(byHref.get('/private-uttak/')?.label).toBe('Private uttak (landbruk)');

    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'forskuddsskatt').length).toBeGreaterThan(0);
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'skatteoppgjør').length).toBeGreaterThan(0);
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'tap på krav').some((i) => i.href === '/mva-justeringer/')).toBe(true);
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'excel').length).toBeGreaterThan(0);
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'backup').some((i) => i.href === '/saft/')).toBe(true);
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'sikkerhetskopi').some((i) => i.href === '/saft/')).toBe(true);
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'jordbrukskonto').length).toBeGreaterThan(0);
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'tilbakemelding')[0]?.href).toBe('/tilbakemelding/');
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'feedback').some((i) => i.href === '/tilbakemelding/')).toBe(true);
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'innboks')[0]?.href).toBe('/innkommende/');
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'mottatt').some((i) => i.href === '/innkommende/')).toBe(true);
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'bokfør')[0]?.href).toBe('/kontantstrom/');
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'betaling').some((i) => i.href === '/kontantstrom/')).toBe(true);
  });

  it('has unique hrefs inside APP_MODULE_GROUPS and across ALL_QUICK_NAV_ITEMS', () => {
    const groupHrefs = APP_MODULE_GROUPS.flatMap((g) => g.items.map((i) => i.href));
    expect(new Set(groupHrefs).size).toBe(groupHrefs.length);

    const allHrefs = ALL_QUICK_NAV_ITEMS.map((i) => i.href);
    expect(new Set(allHrefs).size).toBe(allHrefs.length);
  });

  it('detects active top-level routes cleanly', () => {
    expect(isActiveNavPath('/', '/')).toBe(true);
    expect(isActiveNavPath('/mva/', '/')).toBe(false);
    expect(isActiveNavPath('/faktura/', '/faktura/')).toBe(true);
    expect(isActiveNavPath('/kom-i-gang/fiken/', '/kom-i-gang/')).toBe(true);
    expect(isActiveNavPath('/ki/about/', '/ki/')).toBe(true);
    expect(isActiveNavPath('/priser', '/priser/')).toBe(true);
    expect(isActiveNavPath('/mva-registrering/', '/mva')).toBe(false);
    expect(isActiveNavPath('/', '/?forside=1')).toBe(false);
  });

  it('finds modules using English labels and keywords as well as Norwegian', () => {
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'payroll')[0]?.href).toBe('/lonn/');
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'vat return')[0]?.href).toBe('/mva/');
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'bank reconciliation')[0]?.href).toBe('/bank/');
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'chart of accounts')[0]?.href).toBe('/kontoplan/');
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'tax return')[0]?.href).toBe('/skattemelding/');
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'offentlig forside')[0]?.href).toBe('/?forside=1');
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'public front page')[0]?.href).toBe('/?forside=1');
    expect(filterQuickNav(ALL_QUICK_NAV_ITEMS, 'myntos.no').some((i) => i.href === '/?forside=1')).toBe(true);
  });

  it('auto-compacts specialty modules based on company form, VAT, count, active route, and favorites (#46)', () => {
    const aksjonaer = findNavItemByHref('/aksjonaer/')!;
    const forening = findNavItemByHref('/forening/')!;
    const byraa = findNavItemByHref('/byraa/')!;
    const mvaReg = findNavItemByHref('/mva-registrering/')!;
    const konsern = findNavItemByHref('/konsern/')!;
    const firmakort = findNavItemByHref('/firmakort/')!;
    const bank = findNavItemByHref('/bank/')!;

    expect(bank.specialty).toBeUndefined();
    expect(isSpecialtyCompacted(bank, { orgForm: 'ENK' })).toBe(false);

    // ENK compacts AS-only, association, bureau (1 company), group, and always-specialty modules.
    expect(isSpecialtyCompacted(aksjonaer, { orgForm: 'ENK', companyCount: 1 })).toBe(true);
    expect(isSpecialtyCompacted(forening, { orgForm: 'ENK', companyCount: 1 })).toBe(true);
    expect(isSpecialtyCompacted(byraa, { orgForm: 'ENK', companyCount: 1 })).toBe(true);
    expect(isSpecialtyCompacted(konsern, { orgForm: 'ENK', companyCount: 1 })).toBe(true);
    expect(isSpecialtyCompacted(firmakort, { orgForm: 'ENK', companyCount: 1 })).toBe(true);

    // AS promotes AS-only (aksjonaer) while still compacting forening and single-company byraa.
    expect(isSpecialtyCompacted(aksjonaer, { orgForm: 'AS', companyCount: 1 })).toBe(false);
    expect(isSpecialtyCompacted(forening, { orgForm: 'AS', companyCount: 1 })).toBe(true);

    // FLI / STI promotes forening; multi-company (>= 2) promotes byraa & konsern.
    expect(isSpecialtyCompacted(forening, { orgForm: 'FLI', companyCount: 1 })).toBe(false);
    expect(isSpecialtyCompacted(byraa, { orgForm: 'AS', companyCount: 3 })).toBe(false);
    expect(isSpecialtyCompacted(konsern, { orgForm: 'AS', companyCount: 2 })).toBe(false);

    // VAT-registered company compacts /mva-registrering/; non-VAT keeps it visible.
    expect(isSpecialtyCompacted(mvaReg, { orgForm: 'AS', vatRegistered: true })).toBe(true);
    expect(isSpecialtyCompacted(mvaReg, { orgForm: 'AS', vatRegistered: false })).toBe(false);

    // Starred favorite or currently active route is NEVER compacted.
    expect(
      isSpecialtyCompacted(firmakort, {
        orgForm: 'ENK',
        favoritePaths: new Set(['/firmakort/']),
      }),
    ).toBe(false);
    expect(
      isSpecialtyCompacted(firmakort, {
        orgForm: 'ENK',
        currentPathname: '/firmakort/',
      }),
    ).toBe(false);
  });

  it('finds nav items by exact allowlisted href', () => {
    expect(findNavItemByHref('/bank/')?.label).toBe('Bankavstemming');
    expect(findNavItemByHref('/organisasjon/#bankintegrasjon')?.label).toBe('Bankintegrasjon');
    expect(findNavItemByHref('/bank')).toBeUndefined();
    expect(findNavItemByHref('/does-not-exist/')).toBeUndefined();
  });
});
