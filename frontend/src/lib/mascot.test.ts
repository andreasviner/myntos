/**
 * Structural and geometric invariants for the Myntos «Mynt» mascot and «Kjerne»
 * loader SVG generators (`src/lib/mascot.ts`).
 *
 * Keeps future pose additions and refactors safe:
 * - Every fill/stroke stays on CSS custom properties declared in BaseLayout.
 * - Gray milled rim notches never overflow outside the charcoal rim circle.
 * - Multiple mascots on one page never share a `<clipPath>` id.
 * - Accessible labels escape XML characters safely.
 */

import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

import {
  COIN_GEOMETRY,
  MASCOT_POSE_NAMES,
  MASCOT_POSES,
  MASCOT_TOKENS,
  computeMilledNotches,
  createLoaderElement,
  renderLoaderSvg,
  renderMascotSvg,
} from './mascot';

const BASE_LAYOUT_PATH = join(
  dirname(fileURLToPath(import.meta.url)),
  '..',
  'layouts',
  'BaseLayout.astro',
);

describe('MASCOT_TOKENS', () => {
  it('references only CSS custom properties declared in both light and dark BaseLayout palettes', () => {
    const css = readFileSync(BASE_LAYOUT_PATH, 'utf8');
    const darkMarker = ":root[data-theme='dark']";
    const splitIdx = css.indexOf(darkMarker);
    expect(splitIdx).toBeGreaterThan(0);

    const lightBlock = css.slice(0, splitIdx);
    const darkBlock = css.slice(splitIdx);

    for (const value of Object.values(MASCOT_TOKENS)) {
      const match = /^var\((--[a-z0-9-]+)\)$/.exec(value);
      expect(match, `expected CSS var() token, got ${value}`).not.toBeNull();
      const token = match![1]!;
      expect(lightBlock, `missing ${token} in :root`).toContain(`${token}:`);
      expect(darkBlock, `missing ${token} in dark theme`).toContain(`${token}:`);
    }
  });
});

describe('computeMilledNotches', () => {
  it('keeps every gray milled notch strictly inside the charcoal rim perimeter', () => {
    for (const [rimCx, coinCx, cy, radius] of [
      [103, 114, 96, 44],
      [97, 108, 96, 44],
      [96, 104, 95, 40],
    ] as const) {
      const notches = computeMilledNotches(rimCx, coinCx, cy, radius);
      expect(notches).toHaveLength(COIN_GEOMETRY.notchOffsets.length);

      for (const n of notches) {
        const dy = n.y - cy;
        const outerLeftX = rimCx - Math.sqrt(radius * radius - dy * dy);
        // Left endpoint sits strictly inward from the outer rim edge (even with round stroke cap).
        expect(n.x1).toBeGreaterThanOrEqual(outerLeftX + 2.5);
        // Right endpoint runs horizontally past x1 under the front emerald coin face.
        expect(n.x2).toBeGreaterThan(n.x1);
      }
    }
  });
});

describe('renderMascotSvg', () => {
  it('renders all registered poses with zero hardcoded hex colours and a clipped milled rim', () => {
    expect(MASCOT_POSE_NAMES.length).toBeGreaterThanOrEqual(12);

    const seenClips = new Set<string>();
    for (const pose of MASCOT_POSE_NAMES) {
      const svg = renderMascotSvg(pose);
      expect(svg.startsWith('<svg ')).toBe(true);
      expect(svg.endsWith('</svg>')).toBe(true);
      expect(svg).toContain('class="myntos-mascot"');
      // Never embed hex values; BaseLayout owns the theme palette.
      expect(svg).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
      expect(svg).toContain('<clipPath id="');
      expect(svg).toContain('aria-hidden="true"');

      const clipMatch = /<clipPath id="([^"]+)"/.exec(svg);
      expect(clipMatch).not.toBeNull();
      expect(seenClips.has(clipMatch![1]!)).toBe(false);
      seenClips.add(clipMatch![1]!);
    }
  });

  it('keeps the SAF-T box clear of the right coin edge on flytting', () => {
    const spec = MASCOT_POSES.flytting;
    const coinRightEdge = (spec.coinCx ?? COIN_GEOMETRY.defaultCoinCx) + COIN_GEOMETRY.radius;
    const svg = renderMascotSvg('flytting');
    const boxMatch = /translate\((\d+),\s*\d+\)/.exec(svg);
    expect(boxMatch).not.toBeNull();
    const boxLeftX = Number(boxMatch![1]);
    expect(boxLeftX).toBeGreaterThan(coinRightEdge);
  });

  it('supports dynamic overrides (expression, prop removal, flip, shadow, label)', () => {
    const svg = renderMascotSvg('velkommen', {
      expression: 'celebrate',
      prop: null,
      flip: true,
      shadow: false,
      width: 160,
      className: 'hero-mascot',
      label: 'Myntos "velkommen" & klar',
      clipId: 'fixed-clip',
    });

    expect(svg).toContain('class="myntos-mascot hero-mascot"');
    expect(svg).toContain('width="160"');
    expect(svg).toContain('scale(-1 1)');
    expect(svg).not.toContain('fill="var(--mascot-shadow)"');
    expect(svg).toContain('id="fixed-clip"');
    expect(svg).toContain('role="img"');
    expect(svg).toContain('aria-label="Myntos &quot;velkommen&quot; &amp; klar"');
    expect(svg).not.toContain('aria-hidden="true"');
  });
});

describe('renderLoaderSvg', () => {
  it('renders the complete static-style coin inside the orbiting 4-segment logo ring', () => {
    const svg = renderLoaderSvg({ size: 128, clipId: 'loader-clip' });

    expect(svg).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(svg).toContain('class="myntos-loader"');
    expect(svg).toContain('class="myntos-loader-ring"');
    expect(svg).toContain('stroke="var(--logo-ring)"');
    // Complete 360° inner mint circle + clipped milled rim matching static «Mynt».
    expect(svg).toContain('id="loader-clip"');
    expect(svg).toContain('<circle cx="104" cy="95" r="32.7"');
    expect(svg).toContain('class="myntos-loader-shadow"');
    expect(svg).toContain('role="status" aria-label="Laster"');
  });

  it('omits the ground shadow automatically at compact icon sizes and escapes labels', () => {
    const small = renderLoaderSvg({ size: 32, label: 'Leser <bilag> & mva' });
    expect(small).not.toContain('myntos-loader-shadow');
    expect(small).toContain('viewBox="25 22 150 146"');
    expect(small).toContain('aria-label="Leser &lt;bilag&gt; &amp; mva"');

    const silent = renderLoaderSvg({ size: 48, label: '' });
    expect(silent).toContain('aria-hidden="true"');
    expect(silent).not.toContain('role="status"');
  });

  it('places the inline progress bar inside .myntos-loader-copy matching Loader.astro', () => {
    class FakeSvg {}
    interface FakeEl {
      tag: string;
      className: string;
      textContent: string;
      children: FakeEl[];
      setAttribute: (k: string, v: string) => void;
      appendChild: (c: FakeEl) => FakeEl;
    }
    const makeEl = (tag: string): FakeEl => ({
      tag,
      className: '',
      textContent: '',
      children: [],
      setAttribute() {},
      appendChild(c: FakeEl) {
        this.children.push(c);
        return c;
      },
    });
    const prevDoc = globalThis.document;
    const prevParser = globalThis.DOMParser;
    const prevSvg = globalThis.SVGSVGElement;
    try {
      (globalThis as unknown as { SVGSVGElement: unknown }).SVGSVGElement = FakeSvg;
      (globalThis as unknown as { DOMParser: unknown }).DOMParser = class {
        parseFromString() {
          return { documentElement: new FakeSvg() };
        }
      };
      (globalThis as unknown as { document: unknown }).document = {
        createElement: (tag: string) => makeEl(tag),
        importNode: () => makeEl('svg'),
      };

      const inlineEl = createLoaderElement({
        variant: 'inline',
        label: 'Leser bilag …',
        progress: true,
      }) as unknown as FakeEl;
      const copy = inlineEl.children.find((c) => c.className === 'myntos-loader-copy');
      expect(copy).toBeDefined();
      expect(copy!.children.some((c) => c.className === 'myntos-loader-bar')).toBe(true);
      expect(inlineEl.children.some((c) => c.className === 'myntos-loader-bar')).toBe(false);
    } finally {
      (globalThis as unknown as { document: unknown }).document = prevDoc;
      (globalThis as unknown as { DOMParser: unknown }).DOMParser = prevParser;
      (globalThis as unknown as { SVGSVGElement: unknown }).SVGSVGElement = prevSvg;
    }
  });
});
