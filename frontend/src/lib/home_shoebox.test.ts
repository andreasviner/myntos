import { describe, expect, it } from 'vitest';
import { withEyes } from './home_mynt_face';
import { follow, gazeAt, openingRange } from './home_shoebox';
import { receiptOutline, shoeboxBack, shoeboxFront } from './home_shoebox_art';
import { renderMascotSvg } from './mascot';

describe('openingRange', () => {
  it.each([
    ['desktop', 900, 273],
    ['small laptop', 720, 273],
    ['phone', 844, 160],
    ['short phone', 553, 156],
  ])('has the whole box on screen from start to finish: %s', (_, height, tall) => {
    const edge = 3000;
    const [start, end] = openingRange(edge, tall, height);
    expect(edge - start).toBeLessThan(height);
    expect(edge - tall - start).toBeGreaterThan(0);
    // The header covers the top 64 px.
    expect(edge - tall - end).toBeGreaterThan(64);
    expect(end - start).toBeGreaterThanOrEqual(height * 0.3);
  });

  it('still takes a while to open where the screen is lower than that', () => {
    const [start, end] = openingRange(3000, 190, 390);
    expect(end - start).toBeCloseTo(117);
  });
});

describe('follow', () => {
  it.each([
    [0, 1],
    [1, 0.2],
  ])('arrives from %s at %s without passing it', (from, to) => {
    let at = from;
    for (let frames = 0; at !== to && frames < 400; frames += 1) {
      const next = follow(at, to, 16);
      expect(Math.sign(to - next) * Math.sign(to - from)).toBeGreaterThanOrEqual(0);
      at = next;
    }
    expect(at).toBe(to);
  });

  it('shows a jump instead of skipping it', () => {
    expect(follow(0, 1, 16)).toBeLessThan(0.02);
  });
});

describe('where Mynt looks', () => {
  it('up at the visitor from below, straight ahead in the middle, down from above', () => {
    expect(gazeAt(1, 0.8).y).toBeLessThan(-3);
    expect(gazeAt(1, 0).y).toBeCloseTo(0);
    expect(gazeAt(1, -0.8).y).toBeGreaterThan(3);
  });

  it('after each receipt, over towards the window', () => {
    for (const leaves of [0.43, 0.555, 0.68]) {
      const before = gazeAt(leaves + 0.005, 0);
      const after = gazeAt(leaves + 0.12, 0);
      expect(before.x).toBeGreaterThan(0);
      expect(after.x).toBeGreaterThan(before.x);
      expect(after.y).toBeGreaterThan(before.y);
    }
  });
});

describe('the drawing', () => {
  it('uses colour tokens only, and is the same on every build', () => {
    const svg = shoeboxBack() + shoeboxFront();
    expect(svg).not.toMatch(/#[0-9a-f]{3,8}\b|\brgba?\(|NaN|undefined/i);
    expect(receiptOutline(48, 66, 11)).toBe(receiptOutline(48, 66, 11));
  });

  it('gives the eyes a group of their own and changes nothing else', () => {
    const svg = renderMascotSvg('levert', { clipId: 'test' });
    const grouped = withEyes(svg, 'celebrate');
    expect(grouped.match(/class="mynt-eyes"/g)).toHaveLength(1);
    expect(grouped).toHaveLength(svg.length + '<g class="mynt-eyes"></g>'.length);
  });
});
