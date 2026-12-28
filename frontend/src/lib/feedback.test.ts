import { describe, expect, it } from 'vitest';

import {
  currentFeedbackPage,
  feedbackLink,
  feedbackPageWithContext,
  kindFromWord,
  pageFromReferrer,
  prefillFromFragment,
  shouldShowFeedbackFab,
} from './feedback';

describe('the prefilled link an AI hands a person', () => {
  it('opens the form with the kind, the text and the page filled in', () => {
    const link = feedbackLink('https://myntos.no/', {
      kind: 'bug',
      text: 'Knappen «Lagre» gjør ingenting & ingenting skjer',
      page: '/faktura/',
    });

    expect(link.startsWith('https://myntos.no/tilbakemelding/#')).toBe(true);
    expect(prefillFromFragment(new URL(link).hash)).toEqual({
      kind: 'bug',
      text: 'Knappen «Lagre» gjør ingenting & ingenting skjer',
      page: '/faktura/',
      context: null,
      reference: null,
    });
  });

  it('supports hidden debugging context without prefilling visible message text', () => {
    const link = feedbackLink('https://myntos.no/', {
      kind: 'bug',
      page: '/analyse/',
      context: 'kjøring #124',
    });

    expect(prefillFromFragment(new URL(link).hash)).toEqual({
      kind: 'bug',
      text: null,
      page: '/analyse/',
      context: 'kjøring #124',
      reference: null,
    });
  });

  it('reads the bokmål words a person or an AI is likely to write', () => {
    expect(kindFromWord('feil')).toBe('bug');
    expect(kindFromWord('Ønske')).toBe('request');
    expect(kindFromWord('onske')).toBe('request');
    expect(kindFromWord('forbedring')).toBe('improvement');
    expect(kindFromWord('improvement')).toBe('improvement');
    expect(kindFromWord('klage')).toBeNull();
    expect(kindFromWord(null)).toBeNull();
  });

  it('treats blank fields as missing rather than as empty answers', () => {
    expect(prefillFromFragment('#type=&tekst=%20&side=&kontekst=%20')).toEqual({
      kind: null,
      text: null,
      page: null,
      context: null,
      reference: null,
    });
  });

  it('finds the reference the API linked to', () => {
    expect(prefillFromFragment('#ref=abc123DEF_-xyz').reference).toBe('abc123DEF_-xyz');
  });
});

describe('hidden debugging context attached to feedback page', () => {
  it('appends hidden context to the submitted page without duplicating or exceeding 300 chars', () => {
    expect(feedbackPageWithContext('/analyse/', 'kjøring #124')).toBe('/analyse/ · kjøring #124');
    expect(feedbackPageWithContext('/analyse/ · kjøring #124', 'kjøring #124')).toBe(
      '/analyse/ · kjøring #124',
    );
    expect(feedbackPageWithContext(null, 'kjøring #124')).toBe('kjøring #124');
    expect(feedbackPageWithContext('/analyse/', null)).toBe('/analyse/');
    expect(feedbackPageWithContext('   ', '   ')).toBeNull();

    const longPage = `/${'a'.repeat(300)}`;
    const combined = feedbackPageWithContext(longPage, 'kjøring #124');
    expect(combined).not.toBeNull();
    expect(combined!.length).toBeLessThanOrEqual(300);
    expect(combined!.endsWith(' · kjøring #124')).toBe(true);
  });
});

describe('the page somebody came from', () => {
  const origin = 'https://myntos.no';

  it('is the path of a page on the site, without its query or fragment', () => {
    expect(pageFromReferrer('https://myntos.no/faktura/?id=12#token=x', origin)).toBe('/faktura/');
  });

  it('is nothing for another site, for this page, or for no referrer', () => {
    expect(pageFromReferrer('https://example.com/faktura/', origin)).toBeNull();
    expect(pageFromReferrer('https://myntos.no/tilbakemelding/', origin)).toBeNull();
    expect(pageFromReferrer('', origin)).toBeNull();
    expect(pageFromReferrer('not a url', origin)).toBeNull();
  });
});

describe('floating feedback button and current page helper', () => {
  it('hides the floating button on /tilbakemelding/ and /drift/, and shows it elsewhere', () => {
    expect(shouldShowFeedbackFab('/tilbakemelding/')).toBe(false);
    expect(shouldShowFeedbackFab('/tilbakemelding')).toBe(false);
    expect(shouldShowFeedbackFab('/drift/')).toBe(false);
    expect(shouldShowFeedbackFab('/')).toBe(true);
    expect(shouldShowFeedbackFab('/faktura/')).toBe(true);
    expect(shouldShowFeedbackFab('/priser/')).toBe(true);
  });

  it('captures the clean pathname without query or hash and supports portal prefixes', () => {
    expect(currentFeedbackPage('/faktura/?utkast=42#top')).toBe('/faktura/');
    expect(currentFeedbackPage('/tilbakemelding/')).toBeNull();
    expect(currentFeedbackPage('/drift/')).toBeNull();
    expect(currentFeedbackPage('/vakter/?uke=48', 'ansatt.myntos.no')).toBe(
      'ansatt.myntos.no/vakter/',
    );
    expect(currentFeedbackPage('/', 'timelister.myntos.no/')).toBe('timelister.myntos.no/');
  });
});
