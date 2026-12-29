/**
 * The token in a mailed link lives in the fragment, and reading the query
 * string instead would make every link look invalid without an error anywhere.
 */

import { describe, expect, it } from 'vitest';

import {
  safeExternalHttpsUrl,
  safeInternalPath,
  safeJsonForScript,
  safePortalLinkUrl,
  safeRedirectPath,
  tokenFromFragment,
} from './links';

describe('tokenFromFragment', () => {
  it('reads the token from the fragment', () => {
    expect(tokenFromFragment('#token=abc_DEF-123')).toBe('abc_DEF-123');
  });

  it('accepts a fragment without its hash sign', () => {
    expect(tokenFromFragment('token=abc')).toBe('abc');
  });

  it('answers null for no fragment, an empty token and an unrelated fragment', () => {
    expect(tokenFromFragment('')).toBeNull();
    expect(tokenFromFragment('#token=')).toBeNull();
    expect(tokenFromFragment('#innhold')).toBeNull();
  });

  it('trims whitespace a mail client wrapped onto the link', () => {
    expect(tokenFromFragment('#token=abc%20')).toBe('abc');
  });
});

describe('safeExternalHttpsUrl', () => {
  it('accepts valid https URLs', () => {
    expect(safeExternalHttpsUrl('https://altinn.no/accessmanagement/confirm?id=1')).toBe(
      'https://altinn.no/accessmanagement/confirm?id=1',
    );
    expect(safeExternalHttpsUrl('  https://skatt.skatteetaten.no/web/skattemeldingen/2025  ')).toBe(
      'https://skatt.skatteetaten.no/web/skattemeldingen/2025',
    );
  });

  it('rejects javascript, data, http, relative, credentialed, and empty URLs', () => {
    expect(safeExternalHttpsUrl('javascript:alert(1)')).toBeNull();
    expect(safeExternalHttpsUrl('data:text/html,<script>alert(1)</script>')).toBeNull();
    expect(safeExternalHttpsUrl('http://altinn.no/confirm')).toBeNull();
    expect(safeExternalHttpsUrl('//evil.example/phish')).toBeNull();
    expect(safeExternalHttpsUrl('/relative/path')).toBeNull();
    expect(safeExternalHttpsUrl('https://user:pass@altinn.no/confirm')).toBeNull();
    expect(safeExternalHttpsUrl('https:evil.example')).toBeNull();
    expect(safeExternalHttpsUrl('https://altinn.no\\evil')).toBeNull();
    expect(safeExternalHttpsUrl('')).toBeNull();
    expect(safeExternalHttpsUrl(null)).toBeNull();
    expect(safeExternalHttpsUrl(undefined)).toBeNull();
  });
});

describe('safePortalLinkUrl', () => {
  it('accepts https, http, and safe site-relative paths', () => {
    expect(safePortalLinkUrl('https://myntos.no/vis-dokument/abc')).toBe(
      'https://myntos.no/vis-dokument/abc',
    );
    expect(safePortalLinkUrl('http://localhost:4321/vis-dokument/abc')).toBe(
      'http://localhost:4321/vis-dokument/abc',
    );
    expect(safePortalLinkUrl('/tilbakemelding/#ref=123')).toBe('/tilbakemelding/#ref=123');
  });

  it('rejects javascript, data, credentials, control chars, and protocol-relative origins', () => {
    expect(safePortalLinkUrl('javascript:alert(1)')).toBeNull();
    expect(safePortalLinkUrl('data:text/html,hi')).toBeNull();
    expect(safePortalLinkUrl('https://user:pass@myntos.no/')).toBeNull();
    expect(safePortalLinkUrl('//evil.example/path')).toBeNull();
    expect(safePortalLinkUrl('/\\evil.example/path')).toBeNull();
    expect(safePortalLinkUrl('/foo\\bar')).toBeNull();
    expect(safePortalLinkUrl('/.//evil.example/path')).toBeNull();
    expect(safePortalLinkUrl('/a/..//evil.example/path')).toBeNull();
    expect(safePortalLinkUrl('/%2fevil.example/path')).toBeNull();
    expect(safePortalLinkUrl('/%5cevil.example/path')).toBeNull();
    expect(safePortalLinkUrl('https:evil.example')).toBeNull();
    expect(safePortalLinkUrl('https://myntos.no/\nfoo')).toBeNull();
  });
});

describe('safeInternalPath', () => {
  it('accepts valid site-relative paths with query and hash', () => {
    expect(safeInternalPath('/voec-og-importmva/')).toBe('/voec-og-importmva/');
    expect(safeInternalPath('/llms/help/faktura/ny.md')).toBe('/llms/help/faktura/ny.md');
    expect(safeInternalPath('/innkommende/?f=1#top')).toBe('/innkommende/?f=1#top');
  });

  it('normalizes traversal so prefix checks cannot be bypassed', () => {
    expect(safeInternalPath('/llms/help/../../secret')).toBe('/secret');
  });

  it('rejects backslash, control-char, protocol-relative, and external URLs', () => {
    expect(safeInternalPath('/\\evil.example')).toBeNull();
    expect(safeInternalPath('/\\/evil.example')).toBeNull();
    expect(safeInternalPath('/foo\\bar')).toBeNull();
    expect(safeInternalPath('/\t/evil.example')).toBeNull();
    expect(safeInternalPath('/\n/evil.example')).toBeNull();
    expect(safeInternalPath('/\r/evil.example')).toBeNull();
    expect(safeInternalPath('//evil.example/phish')).toBeNull();
    expect(safeInternalPath('/.//evil.example/phish')).toBeNull();
    expect(safeInternalPath('/a/..//evil.example/phish')).toBeNull();
    expect(safeInternalPath('/%2f/evil.example/phish')).toBeNull();
    expect(safeInternalPath('/%5cevil.example/phish')).toBeNull();
    expect(safeInternalPath('/konto/%5cevil')).toBeNull();
    expect(safeInternalPath('/konto/%0d%0aSet-Cookie:a=1')).toBeNull();
    expect(safeInternalPath('/konto/%00null')).toBeNull();
    expect(safeInternalPath('/%09/evil.example')).toBeNull();
    expect(safeInternalPath(' /faktura/')).toBeNull();
    expect(safeInternalPath('javascript:alert(1)')).toBeNull();
    expect(safeInternalPath('https://evil.example/')).toBeNull();
    expect(safeInternalPath('')).toBeNull();
    expect(safeInternalPath(null)).toBeNull();
    expect(safeInternalPath(undefined)).toBeNull();
    expect(safeRedirectPath('/.//evil.example/', '/home/')).toBe('/home/');
  });
});

describe('safeJsonForScript', () => {
  it('escapes HTML script/comment breakout characters and Unicode line separators while preserving JSON semantics', () => {
    const payload = {
      name: 'Acme </script><!-- --> & Sons',
      note: 'line1\u2028line2\u2029line3',
    };
    const serialized = safeJsonForScript(payload);
    expect(serialized).not.toContain('<');
    expect(serialized).not.toContain('>');
    expect(serialized).not.toContain('&');
    expect(serialized).not.toContain('\u2028');
    expect(serialized).not.toContain('\u2029');
    expect(JSON.parse(serialized)).toEqual(payload);
  });
});
