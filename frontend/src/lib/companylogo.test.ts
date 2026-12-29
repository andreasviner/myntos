import { beforeEach, describe, expect, it, vi } from 'vitest';

const SAMPLE_JPEG = 'data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/';
const SAMPLE_JPEG_V2 = 'data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEAYABgAAD/';

function fakeStorage(initial: Record<string, string> = {}) {
  const items = new Map(Object.entries(initial));
  return {
    items,
    getItem: (key: string) => items.get(key) ?? null,
    setItem: (key: string, value: string) => void items.set(key, value),
    removeItem: (key: string) => void items.delete(key),
    clear: () => items.clear(),
    key: (index: number) => [...items.keys()][index] ?? null,
    get length() {
      return items.size;
    },
  };
}

function setupEnv(
  sessionInitial: Record<string, string> = {},
  localInitial: Record<string, string> = {},
) {
  const sessionStorage = fakeStorage(sessionInitial);
  const localStorage = fakeStorage(localInitial);
  const fetchMock = vi.fn();
  vi.stubGlobal('window', { sessionStorage, localStorage });
  vi.stubGlobal('fetch', fetchMock);
  return { sessionStorage, localStorage, fetchMock };
}

beforeEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
});

describe('companyInitials', () => {
  it('strips trailing Norwegian legal forms and keeps two meaningful initials', async () => {
    const { companyInitials } = await import('./companylogo');
    expect(companyInitials('Lindeman Technologies AS')).toBe('LT');
    expect(companyInitials('DIALGA AS')).toBe('DI');
    expect(companyInitials('Nordmann Bygg og Anlegg ENK')).toBe('NB');
    expect(companyInitials('Ære & Økonomi DA')).toBe('ÆØ');
    expect(companyInitials('Ås')).toBe('ÅS');
    expect(companyInitials('   ')).toBe('?');
  });
});

describe('isSafeLogoDataUrl', () => {
  it('accepts raster JPEG/PNG base64 data URLs and rejects scriptable types', async () => {
    const { isSafeLogoDataUrl } = await import('./companylogo');
    expect(isSafeLogoDataUrl(SAMPLE_JPEG)).toBe(true);
    expect(isSafeLogoDataUrl('data:image/png;base64,iVBORw0KGgo=')).toBe(true);
    expect(isSafeLogoDataUrl('data:image/svg+xml;base64,PHN2Zz4=')).toBe(false);
    expect(isSafeLogoDataUrl('data:text/html;base64,PHNjcmlwdD4=')).toBe(false);
    expect(isSafeLogoDataUrl('javascript:alert(1)')).toBe(false);
    expect(isSafeLogoDataUrl(null)).toBe(false);
  });
});

describe('sessionStorage logo cache', () => {
  it('reads matching versions, invalidates stale versions, and scrubs on clear', async () => {
    const { sessionStorage } = setupEnv({ 'unrelated.key': 'keep' });
    const mod = await import('./companylogo');

    mod.writeCachedCompanyLogo(12, 'abc123def456', SAMPLE_JPEG);
    expect(mod.readCachedCompanyLogo(12, 'abc123def456')).toBe(SAMPLE_JPEG);
    expect(mod.readCachedCompanyLogo(12, 'different999')).toBeNull();

    mod.evictCachedCompanyLogo(12);
    expect(mod.readCachedCompanyLogo(12, 'abc123def456')).toBeNull();

    mod.writeCachedCompanyLogo(1, 'v1', SAMPLE_JPEG);
    mod.writeCachedCompanyLogo(2, 'v2', SAMPLE_JPEG_V2);
    mod.clearCompanyLogoCache();
    expect(mod.readCachedCompanyLogo(1, 'v1')).toBeNull();
    expect(mod.readCachedCompanyLogo(2, 'v2')).toBeNull();
    expect(sessionStorage.getItem('unrelated.key')).toBe('keep');
  });

  it('refuses to cache or return unsafe data URLs', async () => {
    const { sessionStorage } = setupEnv({
      'myntos.logo.7': JSON.stringify({ v: 'v1', d: 'data:image/svg+xml;base64,PHN2Zz4=' }),
    });
    const mod = await import('./companylogo');

    expect(mod.readCachedCompanyLogo(7, 'v1')).toBeNull();
    mod.writeCachedCompanyLogo(8, 'v1', 'data:image/svg+xml;base64,PHN2Zz4=');
    expect(sessionStorage.getItem('myntos.logo.8')).toBeNull();
  });
});

describe('ensureCompanyLogos', () => {
  it('serves cached entries without fetching and batches only missing logos', async () => {
    const { fetchMock } = setupEnv(
      {
        'myntos.logo.1': JSON.stringify({ v: 'ver1', d: SAMPLE_JPEG }),
        'myntos.logo.3': JSON.stringify({ v: 'old', d: SAMPLE_JPEG }),
      },
      { 'myntos.company': JSON.stringify({ id: 1, name: 'Alfa AS', verified: true }) },
    );

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          logos: [
            {
              company_id: 2,
              logo_version: 'ver2',
              content_type: 'image/jpeg',
              data_url: SAMPLE_JPEG_V2,
            },
          ],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );

    const mod = await import('./companylogo');
    const result = await mod.ensureCompanyLogos([
      { id: 1, has_logo: true, logo_version: 'ver1' },
      { id: 2, has_logo: true, logo_version: 'ver2' },
      { id: 3, has_logo: false, logo_version: null },
    ]);

    expect(fetchMock).toHaveBeenCalledOnce();
    const [calledUrl] = fetchMock.mock.calls[0] as [string];
    expect(calledUrl).toContain('/api/v1/companies/logos?company_ids=2');

    expect(result.get(1)).toBe(SAMPLE_JPEG);
    expect(result.get(2)).toBe(SAMPLE_JPEG_V2);
    expect(result.has(3)).toBe(false);
    // Company 3 lost its logo, so its stale cache entry was evicted.
    expect(mod.readCachedCompanyLogo(3)).toBeNull();
    // Company 2 was cached for future page loads.
    expect(mod.readCachedCompanyLogo(2, 'ver2')).toBe(SAMPLE_JPEG_V2);
  });
});

describe('blobToLogoDataUrl', () => {
  it('rejects empty, oversized, and non-raster blobs and strips MIME parameters in fallback mode', async () => {
    const mod = await import('./companylogo');
    expect(await mod.blobToLogoDataUrl(new Blob([], { type: 'image/png' }))).toBeNull();
    expect(
      await mod.blobToLogoDataUrl(
        new Blob([new Uint8Array(mod.MAX_LOGO_UPLOAD_BYTES + 1)], { type: 'image/png' }),
      ),
    ).toBeNull();
    expect(
      await mod.blobToLogoDataUrl(new Blob(['<svg></svg>'], { type: 'image/svg+xml' })),
    ).toBeNull();
    expect(
      await mod.blobToLogoDataUrl(new Blob(['<html></html>'], { type: 'text/html' })),
    ).toBeNull();

    const valid = await mod.blobToLogoDataUrl(
      new Blob([new Uint8Array([137, 80, 78, 71])], { type: 'image/png; charset=binary' }),
    );
    expect(valid).toBe('data:image/png;base64,iVBORw==');
  });
});
