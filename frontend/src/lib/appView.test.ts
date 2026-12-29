import { describe, expect, it } from 'vitest';

import {
  classifyAppViewLink,
  isAppLegalView,
  isAppViewQuery,
  normalizeAppViewPath,
} from './appView';

describe('appView chromeless legal mode', () => {
  it('detects ?app=1 only when explicitly set to 1', () => {
    expect(isAppViewQuery('')).toBe(false);
    expect(isAppViewQuery('?app=0')).toBe(false);
    expect(isAppViewQuery('?app=true')).toBe(false);
    expect(isAppViewQuery('?app=1')).toBe(true);
    expect(isAppViewQuery('?theme=dark&app=1')).toBe(true);
  });

  it('activates only on Myntos legal pages', () => {
    expect(isAppLegalView('/personvern', '?app=1')).toBe(true);
    expect(isAppLegalView('/personvern/', '?app=1')).toBe(true);
    expect(isAppLegalView('/vilkar/', '?app=1&theme=dark')).toBe(true);
    expect(isAppLegalView('/databehandleravtale/', '?app=1')).toBe(true);
    expect(isAppLegalView('/ansvar/', '?app=1')).toBe(true);
    expect(isAppLegalView('/personvern/', '')).toBe(false);
    expect(isAppLegalView('/', '?app=1')).toBe(false);
    expect(isAppLegalView('/priser/', '?app=1')).toBe(false);
    expect(isAppLegalView('/registrer/', '?app=1')).toBe(false);
  });

  it('keeps anchors, mailto, and third-party references; preserves app=1, theme, and lang on legal pages; delinks commercial/app pages', () => {
    expect(normalizeAppViewPath('/vilkar')).toBe('/vilkar/');
    expect(normalizeAppViewPath('/personvern///')).toBe('/personvern/');
    expect(normalizeAppViewPath('///')).toBe('/');
    expect(isAppLegalView('/personvern///', '?app=1')).toBe(true);

    expect(classifyAppViewLink('#pris')).toEqual({ kind: 'keep' });
    expect(classifyAppViewLink('mailto:kontakt@myntos.no')).toEqual({ kind: 'keep' });
    expect(classifyAppViewLink('https://www.datatilsynet.no/')).toEqual({ kind: 'keep' });
    expect(
      classifyAppViewLink('https://github.com/andreasviner/myntos/blob/main/LICENSE'),
    ).toEqual({ kind: 'keep' });

    expect(
      classifyAppViewLink('/databehandleravtale/#sikkerhet', {
        currentSearch: '?app=1&theme=dark&lang=en',
      }),
    ).toEqual({
      kind: 'legal',
      href: '/databehandleravtale/?app=1&theme=dark&lang=en#sikkerhet',
    });
    expect(classifyAppViewLink('/ansvar/')).toEqual({
      kind: 'legal',
      href: '/ansvar/?app=1',
    });

    expect(classifyAppViewLink('/priser/')).toEqual({ kind: 'delink' });
    expect(classifyAppViewLink('/planer/')).toEqual({ kind: 'delink' });
    expect(classifyAppViewLink('/registrer/')).toEqual({ kind: 'delink' });
    expect(classifyAppViewLink('/konto/')).toEqual({ kind: 'delink' });
    expect(classifyAppViewLink('/organisasjon/#ki')).toEqual({ kind: 'delink' });
    expect(classifyAppViewLink('/funksjoner/')).toEqual({ kind: 'delink' });
    expect(classifyAppViewLink('https://myntos.no/priser/')).toEqual({ kind: 'delink' });
  });

  it('delinks unsafe non-HTTP(S) schemes such as javascript:, data:, blob:, and vbscript:', () => {
    expect(classifyAppViewLink('javascript:alert(1)')).toEqual({ kind: 'delink' });
    expect(classifyAppViewLink('JavaScript:alert(1)')).toEqual({ kind: 'delink' });
    expect(classifyAppViewLink('data:text/html,<script>alert(1)</script>')).toEqual({
      kind: 'delink',
    });
    expect(classifyAppViewLink('blob:https://myntos.no/abc')).toEqual({ kind: 'delink' });
    expect(classifyAppViewLink('vbscript:msgbox(1)')).toEqual({ kind: 'delink' });
  });
});
