import { afterEach, describe, expect, it, vi } from 'vitest';
import { applyOrgFocus, buildOrgUrl, clearOrgFocus, dismissOrgFocusPulse } from './focus';

interface FakeButton {
  hidden: boolean;
  dataset: Record<string, string | undefined>;
  offsetWidth: number;
  classList: {
    add: (...names: string[]) => void;
    remove: (...names: string[]) => void;
    contains: (name: string) => boolean;
  };
  scrollIntoView: ReturnType<typeof vi.fn>;
  focus: ReturnType<typeof vi.fn>;
}

function createFakeButton(initialClasses: string[], hidden = false): FakeButton {
  const classes = new Set(initialClasses);
  return {
    hidden,
    dataset: {},
    offsetWidth: 120,
    classList: {
      add: (...names: string[]) => {
        for (const name of names) classes.add(name);
      },
      remove: (...names: string[]) => {
        for (const name of names) classes.delete(name);
      },
      contains: (name: string) => classes.has(name),
    },
    scrollIntoView: vi.fn(),
    focus: vi.fn(),
  };
}

function stubBrowser(href: string, button: FakeButton | null, reducedMotion = false): void {
  vi.stubGlobal('window', {
    location: { href },
    matchMedia: () => ({ matches: reducedMotion }),
  });
  vi.stubGlobal('document', {
    querySelector: (selector: string) => (selector === '#agent-vis' ? button : null),
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('buildOrgUrl', () => {
  it('adds or removes ?focus while preserving unrelated query parameters', () => {
    stubBrowser('https://myntos.no/organisasjon/?keep=1#ki', null);
    expect(buildOrgUrl('#tilgang', 'ki-invite')).toBe('/organisasjon/?keep=1&focus=ki-invite#tilgang');

    stubBrowser('https://myntos.no/organisasjon/?keep=1&focus=ki-invite#tilgang', null);
    expect(buildOrgUrl('selskap', null)).toBe('/organisasjon/?keep=1#selskap');
  });
});

describe('applyOrgFocus / dismissOrgFocusPulse / clearOrgFocus', () => {
  it('promotes visible #agent-vis to primary green with spotlight ring and focuses it', () => {
    const button = createFakeButton(['btn', 'btn-ghost', 'btn-small'], false);
    stubBrowser('https://myntos.no/organisasjon/?focus=ki-invite#tilgang', button, false);

    expect(applyOrgFocus('ki-invite', { instant: false })).toBe(true);
    expect(button.classList.contains('btn-primary')).toBe(true);
    expect(button.classList.contains('btn-ghost')).toBe(false);
    expect(button.classList.contains('org-agent-spotlight')).toBe(true);
    expect(button.dataset.focusHighlight).toBe('true');
    expect(button.scrollIntoView).toHaveBeenCalledWith({ behavior: 'smooth', block: 'center' });
    expect(button.focus).toHaveBeenCalledWith({ preventScroll: true });

    dismissOrgFocusPulse();
    expect(button.classList.contains('org-agent-spotlight')).toBe(false);
    expect(button.classList.contains('btn-primary')).toBe(true);

    clearOrgFocus();
    expect(button.classList.contains('btn-primary')).toBe(false);
    expect(button.classList.contains('btn-ghost')).toBe(true);
    expect(button.dataset.focusHighlight).toBeUndefined();
  });

  it('respects prefers-reduced-motion when scrolling and skips hidden buttons', () => {
    const visibleBtn = createFakeButton(['btn', 'btn-ghost', 'btn-small'], false);
    stubBrowser('https://myntos.no/organisasjon/?focus=ki-invite#tilgang', visibleBtn, true);

    expect(applyOrgFocus('ki-invite')).toBe(true);
    expect(visibleBtn.scrollIntoView).toHaveBeenCalledWith({ behavior: 'auto', block: 'center' });

    const hiddenBtn = createFakeButton(['btn', 'btn-ghost', 'btn-small'], true);
    stubBrowser('https://myntos.no/organisasjon/?focus=ki-invite#tilgang', hiddenBtn, false);
    expect(applyOrgFocus('ki-invite')).toBe(false);
    expect(hiddenBtn.classList.contains('btn-primary')).toBe(false);
  });
});
