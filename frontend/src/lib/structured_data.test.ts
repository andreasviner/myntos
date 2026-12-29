import { describe, expect, it } from 'vitest';

import {
  APP_NAME,
  BRREG_ENTITY_URL,
  GITHUB_REPO_URL,
  LINKEDIN_URL,
  SAASHUB_URL,
  buildBaseStructuredData,
  isCoreSoftwareSchemaPath,
  serializeStructuredData,
} from './structured_data';

function collectNames(node: unknown, out: string[] = []): string[] {
  if (Array.isArray(node)) {
    for (const item of node) collectNames(item, out);
  } else if (node && typeof node === 'object') {
    const rec = node as Record<string, unknown>;
    if (typeof rec.name === 'string') out.push(rec.name);
    for (const val of Object.values(rec)) collectNames(val, out);
  }
  return out;
}

describe('buildBaseStructuredData', () => {
  it('keeps every base-graph name equal to APP_NAME for OAuth brand review', () => {
    for (const lang of ['nb', 'en'] as const) {
      const data = buildBaseStructuredData({
        canonical: 'https://myntos.no/',
        description: 'Test description',
        lang,
        kiFromPrice: '49',
        trustpilotUrl: 'https://no.trustpilot.com/review/myntos.no',
      });
      const names = collectNames(data);
      expect(names.length).toBeGreaterThan(0);
      expect(names.every((n) => n === APP_NAME)).toBe(true);
    }
  });

  it('keeps sameAs strictly scoped per entity without sister or corporate sites', () => {
    const trustpilotUrl = 'https://no.trustpilot.com/review/myntos.no';
    const data = buildBaseStructuredData({
      canonical: 'https://myntos.no/',
      description: 'Test',
      lang: 'nb',
      kiFromPrice: '49',
      trustpilotUrl,
    });
    const graph = data['@graph'] as Record<string, unknown>[];
    const org = graph.find((n) => n['@type'] === 'Organization')!;
    const site = graph.find((n) => n['@type'] === 'WebSite')!;
    const software = graph.find((n) => n['@type'] === 'SoftwareApplication')!;
    const source = graph.find((n) => n['@type'] === 'SoftwareSourceCode')!;

    expect(org.sameAs).toEqual([BRREG_ENTITY_URL, LINKEDIN_URL, trustpilotUrl]);
    expect(software.sameAs).toEqual([GITHUB_REPO_URL, LINKEDIN_URL, SAASHUB_URL, trustpilotUrl]);
    expect(site.alternateName).toBe('myntos.no');
    expect(source.codeRepository).toBe(GITHUB_REPO_URL);
    expect(source.targetProduct).toEqual({ '@id': 'https://myntos.no/#software' });
  });

  it('omits Trustpilot from sameAs when unset (self-hosted builds)', () => {
    const data = buildBaseStructuredData({
      canonical: 'https://myntos.no/',
      description: 'Test',
      lang: 'nb',
      kiFromPrice: '49',
      trustpilotUrl: null,
    });
    const graph = data['@graph'] as Record<string, unknown>[];
    const org = graph.find((n) => n['@type'] === 'Organization')!;
    const software = graph.find((n) => n['@type'] === 'SoftwareApplication')!;

    expect(org.sameAs).toEqual([BRREG_ENTITY_URL, LINKEDIN_URL]);
    expect(software.sameAs).toEqual([GITHUB_REPO_URL, LINKEDIN_URL, SAASHUB_URL]);
  });

  it('avoids em dashes and open-source wording in localized descriptions', () => {
    const nbData = buildBaseStructuredData({
      canonical: 'https://myntos.no/',
      description: 'Test',
      lang: 'nb',
      kiFromPrice: '49',
      trustpilotUrl: null,
    });
    const enData = buildBaseStructuredData({
      canonical: 'https://myntos.no/about/',
      description: 'Test',
      lang: 'en',
      kiFromPrice: '49',
      trustpilotUrl: null,
    });
    const nbSoftware = (nbData['@graph'] as Record<string, unknown>[]).find(
      (n) => n['@type'] === 'SoftwareApplication',
    )!;
    const enSoftware = (enData['@graph'] as Record<string, unknown>[]).find(
      (n) => n['@type'] === 'SoftwareApplication',
    )!;

    expect(String(nbSoftware.disambiguatingDescription)).not.toContain('\u2014');
    expect(String(nbSoftware.disambiguatingDescription)).toContain('938 193 045');
    expect(String(nbSoftware.disambiguatingDescription)).toContain('Trondheim');
    expect(String(nbSoftware.disambiguatingDescription).toLowerCase()).not.toContain('åpen kildekode');
    expect(String(enSoftware.disambiguatingDescription)).toContain('938 193 045');
    expect(String(enSoftware.disambiguatingDescription)).toContain('Trondheim');
    expect(String(enSoftware.disambiguatingDescription).toLowerCase()).not.toContain('open source');
    expect(typeof nbSoftware.keywords).toBe('string');
    expect(String(enSoftware.keywords)).toContain('bookkeeping Norway');
  });

  it('scopes broad SoftwareApplication keywords to / and /about/ to avoid cannibalization', () => {
    const compare = buildBaseStructuredData({
      canonical: 'https://myntos.no/gratis-regnskapsprogram/',
      description: 'Test',
      lang: 'nb',
      kiFromPrice: '49',
      trustpilotUrl: null,
      includeFullSoftware: true,
    });
    const software = (compare['@graph'] as Record<string, unknown>[]).find(
      (n) => n['@type'] === 'SoftwareApplication',
    )!;
    expect(software.keywords).toBeUndefined();
  });

  it('omits bulky software nodes on secondary pages when includeFullSoftware is false', () => {
    expect(isCoreSoftwareSchemaPath('/')).toBe(true);
    expect(isCoreSoftwareSchemaPath('/gratis-regnskapsprogram/')).toBe(true);
    expect(isCoreSoftwareSchemaPath('/regnskapsprogram/enk/')).toBe(true);
    expect(isCoreSoftwareSchemaPath('/sammenlign/easypeasy/')).toBe(true);
    expect(isCoreSoftwareSchemaPath('/ordbok/mva/')).toBe(false);
    expect(isCoreSoftwareSchemaPath('/kalkulator/mva/')).toBe(false);

    const compact = buildBaseStructuredData({
      canonical: 'https://myntos.no/ordbok/mva/',
      description: 'Test',
      lang: 'nb',
      kiFromPrice: '49',
      trustpilotUrl: null,
      includeFullSoftware: false,
    });
    const types = (compact['@graph'] as Record<string, unknown>[]).map((n) => n['@type']);
    expect(types).toContain('Organization');
    expect(types).toContain('WebSite');
    expect(types).toContain('WebPage');
    expect(types).not.toContain('SoftwareApplication');
    expect(types).not.toContain('SoftwareSourceCode');
  });

  it('rejects unsafe or non-HTTPS trustpilotUrl values from sameAs', () => {
    for (const bad of ['javascript:alert(1)', 'http://trustpilot.com/review/myntos.no', '   ', '']) {
      const data = buildBaseStructuredData({
        canonical: 'https://myntos.no/',
        description: 'Test',
        lang: 'nb',
        kiFromPrice: '49',
        trustpilotUrl: bad,
      });
      const graph = data['@graph'] as Record<string, unknown>[];
      const org = graph.find((n) => n['@type'] === 'Organization')!;
      const software = graph.find((n) => n['@type'] === 'SoftwareApplication')!;
      expect(org.sameAs).toEqual([BRREG_ENTITY_URL, LINKEDIN_URL]);
      expect(software.sameAs).toEqual([GITHUB_REPO_URL, LINKEDIN_URL, SAASHUB_URL]);
    }
  });

  it('escapes HTML/script breakout characters and Unicode line separators in serialized JSON-LD', () => {
    const payload = buildBaseStructuredData({
      canonical: 'https://myntos.no/',
      description: 'Test </script><script>alert(1)</script> <!-- a & b -->\u2028\u2029',
      lang: 'nb',
      kiFromPrice: '49',
      trustpilotUrl: null,
      schema: [{ '@type': 'Thing', name: 'x</script>y\u2028z\u2029&<>' }],
    });
    const serialized = serializeStructuredData(payload);
    expect(serialized).not.toContain('</script>');
    expect(serialized).not.toContain('<');
    expect(serialized).not.toContain('>');
    expect(serialized).not.toContain('&');
    expect(serialized).not.toContain('\u2028');
    expect(serialized).not.toContain('\u2029');
    expect(serialized).toContain('\\u003c/script\\u003e');
    expect(serialized).toContain('\\u2028');
    expect(serialized).toContain('\\u2029');
    expect(JSON.parse(serialized)).toEqual(payload);
  });
});
