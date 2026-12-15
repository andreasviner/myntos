import { describe, expect, it } from 'vitest';
import {
  filterOrgSettings,
  subAnchorIdForOrgHash,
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
    expect(tabForOrgHash('#ki')).toBe('tilpasning');
    expect(tabForOrgHash('#logo')).toBe('tilpasning');
    expect(tabForOrgHash('#selskap-logo')).toBe('tilpasning');
    expect(tabForOrgHash('#utseende')).toBe('tilpasning');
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
    expect(subAnchorIdForOrgHash('#nummerserie')).toBe('nummerserie');
    expect(subAnchorIdForOrgHash('#kid')).toBe('kid');
    expect(subAnchorIdForOrgHash('#efaktura')).toBe('efaktura');
    expect(subAnchorIdForOrgHash('#ki-epost')).toBe('ki-epost');
    expect(subAnchorIdForOrgHash('#ki')).toBe('ki');
    expect(subAnchorIdForOrgHash('#bankgebyr')).toBe('bank-fee-panel');
    expect(subAnchorIdForOrgHash('#selskap')).toBeNull();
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
  });
});
