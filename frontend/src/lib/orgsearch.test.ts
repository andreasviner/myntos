import { describe, expect, it } from 'vitest';
import {
  filterOrgSettings,
  parseOrgFocusParam,
  subAnchorIdForOrgHash,
  tabForOrgFocus,
  tabForOrgHash,
  type OrgSearchVisibility,
} from './orgsearch';

const ALL_VISIBLE: OrgSearchVisibility = {
  hasOrgnr: true,
  kiAvailable: true,
  altinnAvailable: true,
  efakturaAvailable: true,
  bankAvailable: true,
  canDeleteCompany: true,
  canManageIntegrations: true,
};

describe('tabForOrgHash', () => {
  it('routes moved legacy hashes to their new owning tabs', () => {
    expect(tabForOrgHash('#enhetsregisteret')).toBe('selskap');
    expect(tabForOrgHash('#register')).toBe('selskap');
    expect(tabForOrgHash('#efaktura')).toBe('tilkoblinger');
    expect(tabForOrgHash('#ki-epost')).toBe('tilkoblinger');
    expect(tabForOrgHash('#tredjepart')).toBe('tilkoblinger');
    expect(tabForOrgHash('#nettbutikk')).toBe('tilkoblinger');
    expect(tabForOrgHash('#kassasystem')).toBe('tilkoblinger');
    expect(tabForOrgHash('#shopify')).toBe('tilkoblinger');
    expect(tabForOrgHash('#stripe')).toBe('tilkoblinger');
    expect(tabForOrgHash('#ki')).toBe('tilpasning');
    expect(tabForOrgHash('#logo')).toBe('tilpasning');
    expect(tabForOrgHash('#selskap-logo')).toBe('tilpasning');
    expect(tabForOrgHash('#utseende')).toBe('tilpasning');
    expect(tabForOrgHash('#epost-utseende')).toBe('tilpasning');
    expect(tabForOrgHash('#nummerserie')).toBe('tilpasning');
    expect(tabForOrgHash('#kid')).toBe('tilpasning');
    expect(tabForOrgHash('#purreplan')).toBe('tilpasning');
    expect(tabForOrgHash('#landbruk')).toBe('tilpasning');
    expect(tabForOrgHash('#tilpasning')).toBe('tilpasning');
    expect(tabForOrgHash('#customisation')).toBe('tilpasning');
    expect(tabForOrgHash('#unknown')).toBeNull();
  });

  it('resolves sub-anchor DOM ids for deep scrolling', () => {
    expect(subAnchorIdForOrgHash('#enhetsregisteret')).toBe('register');
    expect(subAnchorIdForOrgHash('#logo')).toBe('selskap-logo');
    expect(subAnchorIdForOrgHash('#utseende')).toBe('utseende');
    expect(subAnchorIdForOrgHash('#epost-utseende')).toBe('epost-utseende');
    expect(subAnchorIdForOrgHash('#nummerserie')).toBe('nummerserie');
    expect(subAnchorIdForOrgHash('#kid')).toBe('kid');
    expect(subAnchorIdForOrgHash('#efaktura')).toBe('efaktura');
    expect(subAnchorIdForOrgHash('#ki-epost')).toBe('ki-epost');
    expect(subAnchorIdForOrgHash('#tredjepart')).toBe('tredjepart');
    expect(subAnchorIdForOrgHash('#shopify')).toBe('tredjepart');
    expect(subAnchorIdForOrgHash('#ki')).toBe('ki');
    expect(subAnchorIdForOrgHash('#bankgebyr')).toBe('bank-fee-panel');
    expect(subAnchorIdForOrgHash('#selskap')).toBeNull();
  });
});

describe('parseOrgFocusParam and tabForOrgFocus', () => {
  it('recognises ?focus=ki-invite regardless of case and extra params', () => {
    expect(parseOrgFocusParam('?focus=ki-invite')).toBe('ki-invite');
    expect(parseOrgFocusParam('?focus=KI-INVITE')).toBe('ki-invite');
    expect(parseOrgFocusParam('?foo=1&focus=ki-invite&bar=2')).toBe('ki-invite');
    expect(parseOrgFocusParam('?focus=other')).toBeNull();
    expect(parseOrgFocusParam('')).toBeNull();
  });

  it('routes ki-invite focus to the tilgang tab when no hash is given', () => {
    expect(tabForOrgFocus('ki-invite')).toBe('tilgang');
    expect(tabForOrgFocus(null)).toBeNull();
  });
});

describe('filterOrgSettings', () => {
  it('returns empty for blank queries', () => {
    expect(filterOrgSettings('', ALL_VISIBLE)).toEqual([]);
    expect(filterOrgSettings('   ', ALL_VISIBLE)).toEqual([]);
  });

  it('finds customisation items by Norwegian and English terms', () => {
    expect(filterOrgSettings('kid', ALL_VISIBLE)[0]?.item.id).toBe('kid');
    expect(filterOrgSettings('mod11', ALL_VISIBLE)[0]?.item.id).toBe('kid');
    expect(filterOrgSettings('fakturanummer', ALL_VISIBLE)[0]?.item.id).toBe('nummerserie');
    expect(filterOrgSettings('moderne', ALL_VISIBLE)[0]?.item.id).toBe('utseende');
    expect(filterOrgSettings('logo', ALL_VISIBLE).map((m) => m.item.id)).toContain('logo');
    expect(filterOrgSettings('invoice pdf style', ALL_VISIBLE)[0]?.item.id).toBe('utseende');
    expect(filterOrgSettings('epostutseende', ALL_VISIBLE)[0]?.item.id).toBe('epost-utseende');
    expect(filterOrgSettings('email style', ALL_VISIBLE)[0]?.item.id).toBe('epost-utseende');
    expect(filterOrgSettings('purreplan', ALL_VISIBLE)[0]?.item.id).toBe('purreplan');
    expect(filterOrgSettings('landbruk', ALL_VISIBLE)[0]?.item.id).toBe('landbruk');
  });

  it('finds moved Enhetsregisteret, E-faktura, and KI items under their new tabs', () => {
    const reg = filterOrgSettings('enhetsregisteret', ALL_VISIBLE)[0];
    expect(reg?.item.tab).toBe('selskap');
    expect(reg?.item.anchorId).toBe('register');

    const ehf = filterOrgSettings('peppol', ALL_VISIBLE)[0];
    expect(ehf?.item.tab).toBe('tilkoblinger');
    expect(ehf?.item.anchorId).toBe('efaktura');

    const mail = filterOrgSettings('outlook', ALL_VISIBLE)[0];
    expect(mail?.item.tab).toBe('tilkoblinger');
    expect(mail?.item.anchorId).toBe('ki-epost');

    const ki = filterOrgSettings('kronel', ALL_VISIBLE)[0];
    expect(ki?.item.tab).toBe('tilpasning');
    expect(ki?.item.anchorId).toBe('ki');

    const shopify = filterOrgSettings('shopify', ALL_VISIBLE)[0];
    expect(shopify?.item.tab).toBe('tilkoblinger');
    expect(shopify?.item.anchorId).toBe('tredjepart');

    const pos = filterOrgSettings('zettle', ALL_VISIBLE)[0];
    expect(pos?.item.tab).toBe('tilkoblinger');
    expect(pos?.item.anchorId).toBe('tredjepart');

    const folio = filterOrgSettings('folio', ALL_VISIBLE)[0];
    expect(folio?.item.tab).toBe('tilkoblinger');
    expect(folio?.item.anchorId).toBe('tredjepart');
    // Visible connector title/subtitle stay provider-agnostic; provider names live in keywords only.
    for (const brand of ['Shopify', 'WooCommerce', 'Stripe', 'Vipps', 'Klarna', 'Zettle', 'SumUp', 'Folio']) {
      expect(folio?.item.titleNb).not.toContain(brand);
      expect(folio?.item.titleEn).not.toContain(brand);
      expect(folio?.item.subtitleNb).not.toContain(brand);
      expect(folio?.item.subtitleEn).not.toContain(brand);
    }
  });

  it('respects visibility flags for KI, integrations, and private profiles', () => {
    const minimal: OrgSearchVisibility = {
      hasOrgnr: false,
      kiAvailable: false,
      altinnAvailable: false,
      efakturaAvailable: false,
      bankAvailable: false,
      canDeleteCompany: false,
      canManageIntegrations: false,
    };
    expect(filterOrgSettings('outlook', minimal)).toEqual([]);
    expect(filterOrgSettings('kronel', minimal)).toEqual([]);
    expect(filterOrgSettings('peppol', minimal)).toEqual([]);
    expect(filterOrgSettings('altinn', minimal)).toEqual([]);
    expect(filterOrgSettings('bankintegrasjon', minimal)).toEqual([]);
    expect(filterOrgSettings('slett selskap', minimal)).toEqual([]);
    expect(filterOrgSettings('integrasjonsnøkkel', minimal)).toEqual([]);
    expect(filterOrgSettings('landbruk', minimal)).toEqual([]);
    expect(filterOrgSettings('enhetsregisteret', minimal)).toEqual([]);
    // Core customisation items stay searchable for private profiles too.
    expect(filterOrgSettings('kid', minimal)[0]?.item.id).toBe('kid');
    expect(filterOrgSettings('fakturanummer', minimal)[0]?.item.id).toBe('nummerserie');
    expect(filterOrgSettings('faste fakturaer', minimal)[0]?.item.href).toBe(
      '/faktura/#innstillinger-faste',
    );
    expect(filterOrgSettings('blindkopi', minimal)[0]?.item.href).toBe(
      '/faktura/#innstillinger-faste',
    );
  });

  it('hides tilkoblinger, register, and datadeling when isTestCompany is true', () => {
    const testVis: OrgSearchVisibility = { ...ALL_VISIBLE, isTestCompany: true };
    expect(filterOrgSettings('enhetsregisteret', testVis)).toEqual([]);
    expect(filterOrgSettings('stiftet kommune', testVis)).toEqual([]);
    expect(filterOrgSettings('datadeling', testVis)).toEqual([]);
    expect(filterOrgSettings('altinn', testVis).map((m) => m.item.id)).not.toContain('altinn');
    expect(filterOrgSettings('peppol', testVis)).toEqual([]);
    expect(filterOrgSettings('bankintegrasjon', testVis)).toEqual([]);
    expect(filterOrgSettings('bankgebyr', testVis)).toEqual([]);
    expect(filterOrgSettings('outlook', testVis)).toEqual([]);
    expect(filterOrgSettings('shopify', testVis)).toEqual([]);

    // Non-connection settings and ownership explanation remain searchable on test companies.
    expect(filterOrgSettings('selskap navn', testVis).map((m) => m.item.id)).toContain(
      'selskap-detaljer',
    );
    expect(filterOrgSettings('eierskap', testVis).map((m) => m.item.id)).toContain('eierskap');
    expect(filterOrgSettings('ki-agent', testVis).map((m) => m.item.id)).toContain('agenter');

    // Even custom tilkoblinger items without their own isVisible gate are filtered out.
    expect(
      filterOrgSettings('custom', testVis, [
        {
          id: 'custom-conn',
          titleNb: 'Custom',
          titleEn: 'Custom',
          subtitleNb: 'Custom',
          subtitleEn: 'Custom',
          tab: 'tilkoblinger',
          keywordsNb: 'custom',
          keywordsEn: 'custom',
        },
      ]),
    ).toEqual([]);
  });

  it('hides agenter when canSeeAgents is false while keeping omission backwards-compatible', () => {
    expect(filterOrgSettings('ki-agent', ALL_VISIBLE).map((m) => m.item.id)).toContain('agenter');
    const noAgents: OrgSearchVisibility = { ...ALL_VISIBLE, canSeeAgents: false };
    expect(filterOrgSettings('ki-agent', noAgents).map((m) => m.item.id)).not.toContain('agenter');
    expect(filterOrgSettings('medlemmer', noAgents).map((m) => m.item.id)).toContain('medlemmer');
    expect(filterOrgSettings('integrasjonsnøkkel', noAgents).map((m) => m.item.id)).toContain(
      'integrasjoner',
    );
  });
});
