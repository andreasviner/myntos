import { describe, expect, it } from 'vitest';
import { safeNext } from './session';

describe('safeNext (ansatt)', () => {
  it('accepts safe relative paths on the portal origin', () => {
    expect(safeNext('/')).toBe('/');
    expect(safeNext('/lonn/')).toBe('/lonn/');
    expect(safeNext('/vakter/?uke=2026-05-01#mine')).toBe('/vakter/?uke=2026-05-01#mine');
  });

  it('rejects protocol-relative, backslash, control-char, and external redirects', () => {
    for (const bad of [
      null,
      undefined,
      '',
      '//evil.example/steal',
      '/\\evil.example/steal',
      '/\t/evil.example/steal',
      '/\n/evil.example/steal',
      'https://evil.example/steal',
      'javascript:alert(1)',
    ]) {
      expect(safeNext(bad)).toBe('/');
    }
  });
});
