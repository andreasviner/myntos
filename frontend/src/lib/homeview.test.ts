import { describe, expect, it } from 'vitest';

import {
  isPublicHomeRequest,
  PUBLIC_HOME_HREF,
  shouldExitPublicHomeOnHashChange,
} from './homeview';

describe('isPublicHomeRequest', () => {
  it('recognises the canonical public-home link and truthy ?forside variants on /', () => {
    const parsed = new URL(PUBLIC_HOME_HREF, 'https://myntos.no');
    expect(isPublicHomeRequest(parsed.pathname, parsed.search, parsed.hash)).toBe(true);
    expect(isPublicHomeRequest('/', '?forside')).toBe(true);
    expect(isPublicHomeRequest('/', '?forside=1')).toBe(true);
    expect(isPublicHomeRequest('/', '?forside=true')).toBe(true);
    expect(isPublicHomeRequest('/', '?lang=en&forside=1')).toBe(true);
    expect(isPublicHomeRequest('', '?forside=1')).toBe(true);
  });

  it('respects explicit opt-out values on ?forside', () => {
    expect(isPublicHomeRequest('/', '?forside=0')).toBe(false);
    expect(isPublicHomeRequest('/', '?forside=false')).toBe(false);
    expect(isPublicHomeRequest('/', '?forside=nei')).toBe(false);
    expect(isPublicHomeRequest('/', '?forside=0', '#kronel')).toBe(false);
  });

  it('opens the public front page when jumping to public front-page anchors like /#kronel', () => {
    expect(isPublicHomeRequest('/', '', '#kronel')).toBe(true);
    expect(isPublicHomeRequest('/', '', '#Kronel')).toBe(true);
  });

  it('keeps normal / visits and other routes on their default view', () => {
    expect(isPublicHomeRequest('/', '')).toBe(false);
    expect(isPublicHomeRequest('/', '?lang=en')).toBe(false);
    expect(isPublicHomeRequest('/', '', '#annet')).toBe(false);
    expect(isPublicHomeRequest('/faktura/', '?forside=1')).toBe(false);
    expect(isPublicHomeRequest('/priser/', '', '#kronel')).toBe(false);
  });
});

describe('shouldExitPublicHomeOnHashChange', () => {
  it('stays on the public front page when jumping to in-page fragments such as #innhold', () => {
    expect(shouldExitPublicHomeOnHashChange('/', '', '#innhold')).toBe(false);
    expect(shouldExitPublicHomeOnHashChange('/', '?forside=1', '#innhold')).toBe(false);
    expect(shouldExitPublicHomeOnHashChange('/', '?forside=1', '#kronel')).toBe(false);
    expect(shouldExitPublicHomeOnHashChange('/', '?forside=1', '')).toBe(false);
    expect(shouldExitPublicHomeOnHashChange('/', '?lang=en', '#innhold')).toBe(false);
  });

  it('exits public view only when both search and hash clear or ?forside explicitly disables it', () => {
    expect(shouldExitPublicHomeOnHashChange('/', '', '')).toBe(true);
    expect(shouldExitPublicHomeOnHashChange('/', '?forside=0', '')).toBe(true);
    expect(shouldExitPublicHomeOnHashChange('/', '?forside=false', '#innhold')).toBe(true);
    expect(shouldExitPublicHomeOnHashChange('/', '?forside=nei', '#kronel')).toBe(true);
  });
});
