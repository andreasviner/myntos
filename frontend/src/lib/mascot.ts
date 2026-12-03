/**
 * Parametric pure-SVG renderer for Myntos's «Mynt» mascot and «Kjerne» loader.
 *
 * One module owns every shape so static Astro components (`Mascot.astro`,
 * `Loader.astro`), client-side `<script>` blocks and future export scripts draw
 * the exact same coin with zero drift.
 *
 * Design invariants enforced by `mascot.test.ts`:
 * - **Tokens only, never hex.** Every fill and stroke references a `--mascot-*`
 *   or `--logo-*` custom property declared in `BaseLayout.astro`, so light/dark
 *   switching and a future palette tweak happen in one place.
 * - **Zero milled-edge overflow.** Gray rim notches are computed strictly inside
 *   the charcoal rim crescent AND clipped by a `<clipPath>` inset inside the rim
 *   radius beneath the green coin face.
 * - **Unique clip IDs.** Every call allocates its own `<clipPath id>` so two
 *   mascots on the same page never collide when one is `hidden`.
 */

/** CSS custom properties declared in `BaseLayout.astro` (`:root` + dark override). */
export const MASCOT_TOKENS = {
  coin: 'var(--mascot-coin)',
  mint: 'var(--mascot-mint)',
  mintSoft: 'var(--mascot-mint-soft)',
  ink: 'var(--mascot-ink)',
  eye: 'var(--mascot-eye)',
  eyeGlint: 'var(--mascot-glint)',
  limb: 'var(--mascot-limb)',
  rimFill: 'var(--mascot-rim)',
  rimNotch: 'var(--mascot-notch)',
  paper: 'var(--mascot-paper)',
  paperLine: 'var(--mascot-paper-line)',
  shadow: 'var(--mascot-shadow)',
  gold: 'var(--mascot-gold)',
  ring: 'var(--logo-ring)',
} as const;

/** Canonical proportions shared by every static pose and the orbiting loader. */
export const COIN_GEOMETRY = {
  viewBoxWidth: 220,
  viewBoxHeight: 190,
  defaultCoinCx: 114,
  defaultCy: 96,
  radius: 44,
  rimOffsetRatio: 0.25, // 11px rim depth at r=44
  innerRingRatio: 0.818, // r=36 at r=44
  notchOffsets: [-0.56, -0.28, 0, 0.28, 0.56] as const,
  notchOuterInset: 2.8,
  notchInnerOverlap: 1.5,
  rimClipInset: 2.2,
  limbStroke: 4.8,
  shadowY: 171,
} as const;

export interface MilledNotch {
  x1: number;
  x2: number;
  y: number;
}

/**
 * Compute horizontal milled-edge dashes inside the left rim crescent.
 *
 * The left endpoint sits strictly inside the rim circle (`outerInset` px inward
 * from the outer perimeter), while the right endpoint extends slightly under the
 * front green coin face so the circular face masks it with a clean edge.
 */
export function computeMilledNotches(
  rimCx: number,
  coinCx: number,
  cy: number,
  radius: number,
): MilledNotch[] {
  return COIN_GEOMETRY.notchOffsets.map((factor) => {
    const dy = factor * radius;
    const dx = Math.sqrt(radius * radius - dy * dy);
    return {
      x1: Number((rimCx - dx + COIN_GEOMETRY.notchOuterInset).toFixed(1)),
      x2: Number((coinCx - dx + COIN_GEOMETRY.notchInnerOverlap).toFixed(1)),
      y: Number((cy + dy).toFixed(1)),
    };
  });
}

export interface CoinChassisOptions {
  rimCx: number;
  coinCx: number;
  cy: number;
  radius: number;
  clipId: string;
}

/**
 * Render the canonical emerald coin chassis: clipped milled charcoal rim on the
 * left, full emerald face, complete 360° inner mint circle and soft blush cheeks.
 *
 * Shared by both static `Mynt` poses and the `Kjerne` loading mark so visual
 * updates to the coin stay unified across the entire product.
 */
export function buildCoinChassis({
  rimCx,
  coinCx,
  cy,
  radius,
  clipId,
}: CoinChassisOptions): string {
  const t = MASCOT_TOKENS;
  const clipR = Number((radius - COIN_GEOMETRY.rimClipInset).toFixed(1));
  const innerR = Number((radius * COIN_GEOMETRY.innerRingRatio).toFixed(1));
  const cheekDx = Number((radius * 0.5).toFixed(1));
  const cheekY = Number((cy + radius * 0.2).toFixed(1));
  const cheekRx = Number((radius * 0.118).toFixed(1));
  const cheekRy = Number((radius * 0.061).toFixed(1));

  const lines = computeMilledNotches(rimCx, coinCx, cy, radius)
    .map((n) => `<line x1="${n.x1}" y1="${n.y}" x2="${n.x2}" y2="${n.y}" />`)
    .join('');

  return (
    `<defs><clipPath id="${escapeAttr(clipId)}"><circle cx="${rimCx}" cy="${cy}" r="${clipR}" /></clipPath></defs>` +
    `<circle cx="${rimCx}" cy="${cy}" r="${radius}" fill="${t.rimFill}" />` +
    `<g clip-path="url(#${escapeAttr(clipId)})" stroke="${t.rimNotch}" stroke-width="2.35" stroke-linecap="round">${lines}</g>` +
    `<circle cx="${coinCx}" cy="${cy}" r="${radius}" fill="${t.coin}" />` +
    `<circle cx="${coinCx}" cy="${cy}" r="${innerR}" fill="none" stroke="${t.mint}" stroke-width="2" opacity="0.54" />` +
    `<ellipse cx="${coinCx - cheekDx}" cy="${cheekY}" rx="${cheekRx}" ry="${cheekRy}" fill="${t.mint}" opacity="0.45" />` +
    `<ellipse cx="${coinCx + cheekDx}" cy="${cheekY}" rx="${cheekRx}" ry="${cheekRy}" fill="${t.mint}" opacity="0.45" />`
  );
}

// ---------------------------------------------------------------------------
// Composable face expressions (parameterized around the coin face center)
// ---------------------------------------------------------------------------

function pillEyes(cx: number, cy: number, dx = 0, dy = 0, scale = 1): string {
  const t = MASCOT_TOKENS;
  const w = Number((7 * scale).toFixed(2));
  const h = Number((11 * scale).toFixed(2));
  const rx = Number((3.5 * scale).toFixed(2));
  const spread = 12 * scale;
  const lx = Number((cx - spread - w / 2 + dx).toFixed(2));
  const rxPos = Number((cx + spread - w / 2 + dx).toFixed(2));
  const ey = Number((cy - 9 * scale + dy).toFixed(2));
  const glintR = Number((1.4 * scale).toFixed(2));
  const glintDx = Number((2.3 * scale).toFixed(2));
  const glintDy = Number((3 * scale).toFixed(2));

  return (
    `<rect x="${lx}" y="${ey}" width="${w}" height="${h}" rx="${rx}" fill="${t.eye}" />` +
    `<circle cx="${Number((lx + glintDx).toFixed(2))}" cy="${Number((ey + glintDy).toFixed(2))}" r="${glintR}" fill="${t.eyeGlint}" />` +
    `<rect x="${rxPos}" y="${ey}" width="${w}" height="${h}" rx="${rx}" fill="${t.eye}" />` +
    `<circle cx="${Number((rxPos + glintDx).toFixed(2))}" cy="${Number((ey + glintDy).toFixed(2))}" r="${glintR}" fill="${t.eyeGlint}" />`
  );
}

function happyArcEyes(cx: number, cy: number, dy = 0): string {
  const t = MASCOT_TOKENS;
  const y = cy - 1 + dy;
  const peak = cy - 9 + dy;
  return (
    `<path d="M ${cx - 18} ${y} Q ${cx - 12} ${peak} ${cx - 6} ${y}" fill="none" stroke="${t.eye}" stroke-width="3.4" stroke-linecap="round" />` +
    `<path d="M ${cx + 6} ${y} Q ${cx + 12} ${peak} ${cx + 18} ${y}" fill="none" stroke="${t.eye}" stroke-width="3.4" stroke-linecap="round" />`
  );
}

export const MASCOT_EXPRESSIONS = {
  happy: (cx: number, cy: number) =>
    `${pillEyes(cx, cy)}<path d="M ${cx - 9} ${cy + 10} Q ${cx} ${cy + 18} ${cx + 9} ${cy + 10}" fill="none" stroke="${MASCOT_TOKENS.eye}" stroke-width="3.2" stroke-linecap="round" />`,

  glanceRight: (cx: number, cy: number) =>
    `${pillEyes(cx, cy, 1.5, 0)}<path d="M ${cx - 7} ${cy + 10} Q ${cx + 1} ${cy + 17} ${cx + 9} ${cy + 10}" fill="none" stroke="${MASCOT_TOKENS.eye}" stroke-width="3.2" stroke-linecap="round" />`,

  glanceUp: (cx: number, cy: number) =>
    `${pillEyes(cx, cy, 2, -2)}<path d="M ${cx - 8} ${cy + 9} Q ${cx + 1} ${cy + 17} ${cx + 10} ${cy + 8}" fill="none" stroke="${MASCOT_TOKENS.eye}" stroke-width="3.2" stroke-linecap="round" />`,

  glanceDown: (cx: number, cy: number) =>
    `${pillEyes(cx, cy, 0, 2)}<path d="M ${cx - 6} ${cy + 12} Q ${cx} ${cy + 17} ${cx + 6} ${cy + 12}" fill="none" stroke="${MASCOT_TOKENS.eye}" stroke-width="3" stroke-linecap="round" />`,

  curious: (cx: number, cy: number) =>
    `${pillEyes(cx, cy, 2.5, -1)}<path d="M ${cx - 6} ${cy + 10} Q ${cx + 1} ${cy + 15} ${cx + 8} ${cy + 10}" fill="none" stroke="${MASCOT_TOKENS.eye}" stroke-width="3" stroke-linecap="round" />`,

  thinking: (cx: number, cy: number) =>
    `${pillEyes(cx, cy, 2, -1.5)}<path d="M ${cx - 5} ${cy + 11.5} Q ${cx + 1} ${cy + 13.5} ${cx + 7} ${cy + 9.5}" fill="none" stroke="${MASCOT_TOKENS.eye}" stroke-width="3" stroke-linecap="round" />`,

  relaxed: (cx: number, cy: number) =>
    `${happyArcEyes(cx, cy)}<path d="M ${cx - 8} ${cy + 10} Q ${cx} ${cy + 17} ${cx + 8} ${cy + 10}" fill="none" stroke="${MASCOT_TOKENS.eye}" stroke-width="3.2" stroke-linecap="round" />`,

  celebrate: (cx: number, cy: number) =>
    `${happyArcEyes(cx, cy)}<path d="M ${cx - 10} ${cy + 9} Q ${cx} ${cy + 20} ${cx + 10} ${cy + 9}" fill="none" stroke="${MASCOT_TOKENS.eye}" stroke-width="3.4" stroke-linecap="round" />`,

  open: (cx: number, cy: number) =>
    `${pillEyes(cx, cy, -1, 0)}<path d="M ${cx - 7} ${cy + 10} Q ${cx} ${cy + 15} ${cx + 7} ${cy + 10}" fill="none" stroke="${MASCOT_TOKENS.eye}" stroke-width="3" stroke-linecap="round" />`,

  puzzled: (cx: number, cy: number) =>
    `${pillEyes(cx, cy, 0, -1)}` +
    `<path d="M ${cx + 7} ${cy - 15} Q ${cx + 12} ${cy - 18} ${cx + 17} ${cy - 14}" fill="none" stroke="${MASCOT_TOKENS.eye}" stroke-width="2.4" stroke-linecap="round" />` +
    `<circle cx="${cx}" cy="${cy + 13}" r="3.6" fill="none" stroke="${MASCOT_TOKENS.eye}" stroke-width="2.8" />`,
} as const;

export type MascotExpression = keyof typeof MASCOT_EXPRESSIONS;

// ---------------------------------------------------------------------------
// Composable leg stances (anchored relative to coinCx)
// ---------------------------------------------------------------------------

export const MASCOT_LEGS = {
  standing: (cx: number) => {
    const s = COIN_GEOMETRY.limbStroke;
    const t = MASCOT_TOKENS;
    return (
      `<path d="M ${cx - 13} 139 L ${cx - 13} 163 L ${cx - 20} 163" fill="none" stroke="${t.limb}" stroke-width="${s}" stroke-linecap="round" stroke-linejoin="round" />` +
      `<path d="M ${cx + 10} 139 L ${cx + 10} 163 L ${cx + 17} 163" fill="none" stroke="${t.limb}" stroke-width="${s}" stroke-linecap="round" stroke-linejoin="round" />`
    );
  },

  stride: (cx: number) => {
    const s = COIN_GEOMETRY.limbStroke;
    const t = MASCOT_TOKENS;
    return (
      `<path d="M ${cx - 13} 139 Q ${cx - 19} 151 ${cx - 25} 162 L ${cx - 32} 162" fill="none" stroke="${t.limb}" stroke-width="${s}" stroke-linecap="round" stroke-linejoin="round" />` +
      `<path d="M ${cx + 10} 139 Q ${cx + 16} 151 ${cx + 21} 162 L ${cx + 28} 162" fill="none" stroke="${t.limb}" stroke-width="${s}" stroke-linecap="round" stroke-linejoin="round" />`
    );
  },

  hop: (cx: number) => {
    const s = COIN_GEOMETRY.limbStroke;
    const t = MASCOT_TOKENS;
    return (
      `<path d="M ${cx - 14} 138 Q ${cx - 22} 151 ${cx - 28} 156" fill="none" stroke="${t.limb}" stroke-width="${s}" stroke-linecap="round" />` +
      `<path d="M ${cx + 11} 138 Q ${cx + 19} 151 ${cx + 26} 156" fill="none" stroke="${t.limb}" stroke-width="${s}" stroke-linecap="round" />`
    );
  },
} as const;

export type MascotLegs = keyof typeof MASCOT_LEGS;

// ---------------------------------------------------------------------------
// Composable props (add new site moments here in a few lines)
// ---------------------------------------------------------------------------

export const MASCOT_PROPS = {
  wave: () =>
    `<path d="M 185 59 Q 190 66 187 74" fill="none" stroke="${MASCOT_TOKENS.mint}" stroke-width="2.6" stroke-linecap="round" />` +
    `<path d="M 192 63 Q 195 68 193 73" fill="none" stroke="${MASCOT_TOKENS.mint}" stroke-width="2.2" stroke-linecap="round" opacity="0.6" />`,

  bilag: () => {
    const t = MASCOT_TOKENS;
    return (
      `<g transform="translate(163, 64) rotate(7)">` +
      `<path d="M 0 3 Q 0 0 3 0 L 31 0 Q 34 0 34 3 L 34 42 L 29 38 L 24 42 L 19 38 L 14 42 L 9 38 L 4 42 L 0 39 Z" fill="${t.paper}" stroke="${t.ink}" stroke-width="2.4" stroke-linejoin="round" />` +
      `<path d="M 10 17 L 15 22 L 25 11" fill="none" stroke="${t.coin}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />` +
      `<line x1="8" y1="29" x2="26" y2="29" stroke="${t.paperLine}" stroke-width="2.2" stroke-linecap="round" />` +
      `<line x1="8" y1="34" x2="20" y2="34" stroke="${t.paperLine}" stroke-width="2.2" stroke-linecap="round" />` +
      `</g>`
    );
  },

  paperPlane: () => {
    const t = MASCOT_TOKENS;
    return (
      `<path d="M 164 68 Q 171 57 180 48" fill="none" stroke="${t.mint}" stroke-width="2.4" stroke-dasharray="4 4" stroke-linecap="round" />` +
      `<g transform="translate(174, 24) rotate(-8)">` +
      `<path d="M 0 14 L 32 0 L 19 25 L 12 17 Z" fill="${t.paper}" stroke="${t.ink}" stroke-width="2.3" stroke-linejoin="round" />` +
      `<path d="M 32 0 L 12 17" stroke="${t.coin}" stroke-width="2.1" stroke-linecap="round" />` +
      `</g>`
    );
  },

  calculator: () => {
    const t = MASCOT_TOKENS;
    return (
      `<g transform="translate(163, 66) rotate(6)">` +
      `<rect x="0" y="0" width="32" height="40" rx="5" fill="${t.paper}" stroke="${t.ink}" stroke-width="2.4" />` +
      `<rect x="5" y="5" width="22" height="9" rx="2" fill="${t.mintSoft}" stroke="${t.coin}" stroke-width="1.5" />` +
      `<circle cx="9" cy="21" r="2" fill="${t.ink}" /><circle cx="16" cy="21" r="2" fill="${t.ink}" /><circle cx="23" cy="21" r="2" fill="${t.ink}" />` +
      `<circle cx="9" cy="28" r="2" fill="${t.ink}" /><circle cx="16" cy="28" r="2" fill="${t.ink}" /><circle cx="23" cy="28" r="2" fill="${t.coin}" />` +
      `<circle cx="9" cy="34.5" r="2" fill="${t.ink}" /><line x1="15" y1="34.5" x2="24" y2="34.5" stroke="${t.coin}" stroke-width="3" stroke-linecap="round" />` +
      `</g>`
    );
  },

  ledger: () => {
    const t = MASCOT_TOKENS;
    return (
      `<g transform="translate(86, 118)">` +
      `<path d="M 28 6 Q 14 1 0 5 L 0 30 Q 14 26 28 31 Q 42 26 56 30 L 56 5 Q 42 1 28 6 Z" fill="${t.paper}" stroke="${t.ink}" stroke-width="2.4" stroke-linejoin="round" />` +
      `<line x1="28" y1="6" x2="28" y2="31" stroke="${t.ink}" stroke-width="2" />` +
      `<line x1="7" y1="13" x2="21" y2="14" stroke="${t.paperLine}" stroke-width="2" stroke-linecap="round" />` +
      `<line x1="7" y1="20" x2="19" y2="21" stroke="${t.paperLine}" stroke-width="2" stroke-linecap="round" />` +
      `<line x1="35" y1="14" x2="49" y2="13" stroke="${t.paperLine}" stroke-width="2" stroke-linecap="round" />` +
      `<line x1="35" y1="21" x2="46" y2="20" stroke="${t.coin}" stroke-width="2" stroke-linecap="round" />` +
      `<path d="M 42 3 L 42 12 L 45 9.5 L 48 12 L 48 3 Z" fill="${t.mint}" />` +
      `</g>`
    );
  },

  magnifier: () => {
    const t = MASCOT_TOKENS;
    return (
      `<g transform="translate(176, 70) rotate(20)">` +
      `<line x1="0" y1="13" x2="0" y2="27" stroke="${t.ink}" stroke-width="4.4" stroke-linecap="round" />` +
      `<circle cx="0" cy="0" r="13.5" fill="${t.mintSoft}" stroke="${t.ink}" stroke-width="3" />` +
      `<path d="M -6 -5 A 8 8 0 0 1 3 -7" fill="none" stroke="${t.eyeGlint}" stroke-width="2.2" stroke-linecap="round" />` +
      `</g>`
    );
  },

  saftBox: () => {
    const t = MASCOT_TOKENS;
    // Positioned cleanly outside the coin edge (coinCx=108 -> right edge at 152; box starts at 159).
    return (
      `<g transform="translate(159, 77) rotate(-4)">` +
      `<rect x="0" y="0" width="42" height="33" rx="4" fill="${t.paper}" stroke="${t.ink}" stroke-width="2.5" />` +
      `<line x1="0" y1="10" x2="42" y2="10" stroke="${t.ink}" stroke-width="2" />` +
      `<rect x="16" y="0" width="10" height="14" fill="${t.mint}" stroke="${t.ink}" stroke-width="1.8" />` +
      `<rect x="7" y="18" width="14" height="8" rx="1.5" fill="${t.mintSoft}" stroke="${t.coin}" stroke-width="1.4" />` +
      `</g>`
    );
  },

  coffee: () => {
    const t = MASCOT_TOKENS;
    return (
      `<g transform="translate(173, 84)">` +
      `<path d="M 0 6 Q -7 6 -7 12 Q -7 18 0 18" fill="none" stroke="${t.ink}" stroke-width="2.5" stroke-linecap="round" />` +
      `<path d="M 0 3 Q 0 0 3 0 L 19 0 Q 22 0 22 3 L 22 17 Q 22 23 16 23 L 6 23 Q 0 23 0 17 Z" fill="${t.paper}" stroke="${t.ink}" stroke-width="2.5" />` +
      `<rect x="1.5" y="9" width="19" height="5" fill="${t.mint}" />` +
      `<path d="M 8 -6 Q 5 -11 9 -16" fill="none" stroke="${t.mint}" stroke-width="2.2" stroke-linecap="round" />` +
      `<path d="M 15 -8 Q 12 -13 16 -18" fill="none" stroke="${t.mint}" stroke-width="2.2" stroke-linecap="round" opacity="0.65" />` +
      `</g>`
    );
  },

  kiSparkles: () => {
    const t = MASCOT_TOKENS;
    return (
      `<circle cx="164" cy="60" r="3" fill="${t.mint}" />` +
      `<circle cx="174" cy="49" r="4.5" fill="${t.mint}" opacity="0.85" />` +
      `<path d="M 185 28 L 187.5 35.5 L 195 38 L 187.5 40.5 L 185 48 L 182.5 40.5 L 175 38 L 182.5 35.5 Z" fill="${t.coin}" />`
    );
  },

  emptySlot: () => {
    const t = MASCOT_TOKENS;
    return (
      `<g transform="translate(166, 44) rotate(8)">` +
      `<rect x="0" y="0" width="26" height="32" rx="4" fill="none" stroke="${t.coin}" stroke-width="2" stroke-dasharray="4 3" opacity="0.75" />` +
      `<line x1="13" y1="11" x2="13" y2="21" stroke="${t.coin}" stroke-width="2.2" stroke-linecap="round" opacity="0.8" />` +
      `<line x1="8" y1="16" x2="18" y2="16" stroke="${t.coin}" stroke-width="2.2" stroke-linecap="round" opacity="0.8" />` +
      `</g>`
    );
  },

  confetti: () => {
    const t = MASCOT_TOKENS;
    return (
      `<line x1="78" y1="30" x2="73" y2="22" stroke="${t.mint}" stroke-width="3" stroke-linecap="round" />` +
      `<line x1="114" y1="24" x2="114" y2="15" stroke="${t.gold}" stroke-width="3" stroke-linecap="round" />` +
      `<line x1="150" y1="30" x2="155" y2="22" stroke="${t.mint}" stroke-width="3" stroke-linecap="round" />` +
      `<circle cx="60" cy="42" r="3" fill="${t.gold}" />` +
      `<circle cx="168" cy="42" r="3" fill="${t.coin}" />`
    );
  },

  questionMark: () => {
    const t = MASCOT_TOKENS;
    return (
      `<g transform="translate(174, 42)">` +
      `<path d="M 0 6 C 0 0 11 0 11 6 C 11 10 5.5 11 5.5 15" fill="none" stroke="${t.gold}" stroke-width="3.2" stroke-linecap="round" />` +
      `<circle cx="5.5" cy="21" r="2.1" fill="${t.gold}" />` +
      `</g>`
    );
  },

  shield: () => {
    const t = MASCOT_TOKENS;
    return (
      `<g transform="translate(161, 63) rotate(5)">` +
      `<path d="M 17 0 L 34 6 L 34 19 C 34 31 25.5 39.5 17 44 C 8.5 39.5 0 31 0 19 L 0 6 Z" fill="${t.paper}" stroke="${t.ink}" stroke-width="2.4" stroke-linejoin="round" />` +
      `<path d="M 17 5 L 29 9.5 L 29 19 C 29 28 22.8 34.8 17 38.5 C 11.2 34.8 5 28 5 19 L 5 9.5 Z" fill="${t.mintSoft}" stroke="${t.coin}" stroke-width="1.5" stroke-linejoin="round" />` +
      `<path d="M 11.5 21.5 L 15.5 25.5 L 23.5 15.5" fill="none" stroke="${t.coin}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />` +
      `</g>` +
      `<circle cx="198" cy="54" r="2.6" fill="${t.mint}" opacity="0.9" />`
    );
  },
} as const;

export type MascotProp = keyof typeof MASCOT_PROPS;

// ---------------------------------------------------------------------------
// Declarative pose registry — adding a new pose is one config object
// ---------------------------------------------------------------------------

export interface MascotPoseSpec {
  /** Short Norwegian description of where the pose fits best. */
  usage: string;
  /** Default accessible alt label when used non-decoratively. */
  defaultLabel: string;
  tilt: number;
  dy?: number;
  coinCx?: number;
  shadowRx?: number;
  expression: MascotExpression;
  legs: MascotLegs;
  /** Arm paths rendered behind the coin face. */
  backArms?: readonly string[];
  /** Arm paths rendered in front of the coin face (e.g. holding a book or chin). */
  frontArms?: readonly string[];
  prop?: MascotProp;
}

export const MASCOT_POSES = {
  velkommen: {
    usage: 'Forside / Hero',
    defaultLabel: 'Myntos-maskoten vinker velkommen',
    tilt: -5,
    expression: 'happy',
    legs: 'standing',
    backArms: ['M 65 105 Q 52 116 57 131', 'M 155 96 Q 174 88 176 68'],
    prop: 'wave',
  },
  bilag: {
    usage: 'Kontantstrøm & kvittering',
    defaultLabel: 'Myntos-maskoten holder et godkjent bilag',
    tilt: -2,
    expression: 'glanceRight',
    legs: 'standing',
    backArms: ['M 64 104 Q 53 114 59 128', 'M 156 103 Q 168 106 172 98'],
    prop: 'bilag',
  },
  faktura: {
    usage: 'Fakturering / Peppol EHF',
    defaultLabel: 'Myntos-maskoten sender en EHF-faktura',
    tilt: 4,
    expression: 'glanceUp',
    legs: 'stride',
    backArms: ['M 64 100 Q 50 96 47 82', 'M 156 93 Q 170 84 174 71'],
    prop: 'paperPlane',
  },
  mva: {
    usage: 'Mva-melding / kalkulator',
    defaultLabel: 'Myntos-maskoten holder en kalkulator',
    tilt: -2,
    expression: 'glanceRight',
    legs: 'standing',
    backArms: ['M 64 105 Q 52 115 58 128', 'M 156 104 Q 168 106 171 98'],
    prop: 'calculator',
  },
  skatt: {
    usage: 'Skattemelding / offentlig kildekode',
    defaultLabel: 'Myntos-maskoten leser i regnskapsboken',
    tilt: 2,
    expression: 'glanceDown',
    legs: 'standing',
    frontArms: ['M 65 108 Q 70 132 86 134', 'M 156 108 Q 152 132 142 134'],
    prop: 'ledger',
  },
  bank: {
    usage: 'Bankavstemming & revisor',
    defaultLabel: 'Myntos-maskoten sjekker detaljer med forstørrelsesglass',
    tilt: 4,
    expression: 'curious',
    legs: 'standing',
    backArms: ['M 64 105 Q 52 115 59 128', 'M 156 104 Q 168 103 171 94'],
    prop: 'magnifier',
  },
  flytting: {
    usage: 'Flytteguide med SAF-T (/kom-i-gang/)',
    defaultLabel: 'Myntos-maskoten bærer en SAF-T-flytteeske',
    tilt: 2,
    coinCx: 108,
    expression: 'glanceRight',
    legs: 'stride',
    backArms: ['M 58 104 Q 46 115 53 128', 'M 150 105 Q 162 118 178 113'],
    prop: 'saftBox',
  },
  kaffe: {
    usage: 'FAQ / ro i regnskapet',
    defaultLabel: 'Myntos-maskoten nyter en kaffepause',
    tilt: -3,
    expression: 'relaxed',
    legs: 'standing',
    backArms: ['M 64 105 Q 52 116 58 129', 'M 156 104 Q 164 104 168 96'],
    prop: 'coffee',
  },
  ki: {
    usage: 'Analyse, KI-assistent & Kontohjelp',
    defaultLabel: 'Myntos-maskoten tenker på et svar',
    tilt: 5,
    expression: 'thinking',
    legs: 'standing',
    backArms: ['M 64 104 Q 49 113 61 126'],
    frontArms: ['M 155 108 Q 163 125 134 122'],
    prop: 'kiSparkles',
  },
  tom: {
    usage: 'Tom tilstand / ingen bilag ennå',
    defaultLabel: 'Myntos-maskoten er klar for første bilag',
    tilt: -4,
    expression: 'open',
    legs: 'standing',
    backArms: ['M 64 102 Q 48 106 46 92', 'M 156 102 Q 172 106 174 92'],
    prop: 'emptySlot',
  },
  levert: {
    usage: 'Ferdig levert / CTA-kort',
    defaultLabel: 'Myntos-maskoten feirer at oppgaven er levert',
    tilt: 0,
    dy: -14,
    shadowRx: 24,
    expression: 'celebrate',
    legs: 'hop',
    backArms: ['M 67 92 Q 49 82 46 62', 'M 154 92 Q 172 82 175 62'],
    prop: 'confetti',
  },
  feil: {
    usage: '404 / noe mangler',
    defaultLabel: 'Myntos-maskoten lurer på hvor siden ble av',
    tilt: -8,
    expression: 'puzzled',
    legs: 'standing',
    backArms: ['M 64 102 Q 49 90 66 64', 'M 155 104 Q 168 113 162 127'],
    prop: 'questionMark',
  },
  skjold: {
    usage: 'Personvern, EØS-sikkerhet & datakontroll',
    defaultLabel: 'Myntos-maskoten holder et personvernskjold',
    tilt: -2,
    expression: 'glanceRight',
    legs: 'standing',
    backArms: ['M 64 105 Q 52 115 58 128', 'M 156 103 Q 168 104 171 95'],
    prop: 'shield',
  },
} as const satisfies Record<string, MascotPoseSpec>;

export type MascotPose = keyof typeof MASCOT_POSES;

export const MASCOT_POSE_NAMES = Object.keys(MASCOT_POSES) as MascotPose[];

export interface RenderMascotOptions {
  /** Override the pose's default face expression without inventing a new preset. */
  expression?: MascotExpression;
  /** Override or remove (`null`) the pose's prop. */
  prop?: MascotProp | null;
  /** Override tilt angle in degrees. */
  tilt?: number;
  /** Show the soft oval ground shadow (default `true`). */
  shadow?: boolean;
  /** Mirror horizontally (useful when placing the mascot on the left edge of a card). */
  flip?: boolean;
  /** Optional width attribute (pixels or CSS length); height scales automatically. */
  width?: number | string;
  /** Extra CSS classes added alongside `myntos-mascot`. */
  className?: string;
  /** Accessible label. Omit for purely decorative illustrations (`aria-hidden="true"`). */
  label?: string;
  /** Custom `viewBox` (e.g. tight crop or zoomed inspection). */
  viewBox?: string;
  /** Explicit `<clipPath>` id (deterministic for snapshot tests). */
  clipId?: string;
}

let clipCounter = 0;
function nextClipId(prefix: string): string {
  clipCounter += 1;
  return `${prefix}-${clipCounter}`;
}

function escapeAttr(value: string): string {
  return value
    .replaceAll('&', '&amp;')
    .replaceAll('"', '&quot;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;');
}

function renderArmPaths(paths: readonly string[] | undefined): string {
  if (!paths || paths.length === 0) return '';
  const s = COIN_GEOMETRY.limbStroke;
  return paths
    .map(
      (d) =>
        `<path d="${d}" fill="none" stroke="${MASCOT_TOKENS.limb}" stroke-width="${s}" stroke-linecap="round" />`,
    )
    .join('');
}

/**
 * Render a Myntos «Mynt» mascot SVG string.
 *
 * Works identically in Astro build-time rendering, Node scripts, Vitest and the
 * browser.
 */
export function renderMascotSvg(pose: MascotPose, options: RenderMascotOptions = {}): string {
  const spec: MascotPoseSpec = MASCOT_POSES[pose];
  const r = COIN_GEOMETRY.radius;
  const coinCx = spec.coinCx ?? COIN_GEOMETRY.defaultCoinCx;
  const rimCx = coinCx - Math.round(r * COIN_GEOMETRY.rimOffsetRatio);
  const cy = COIN_GEOMETRY.defaultCy;
  const dy = spec.dy ?? 0;
  const tilt = options.tilt ?? spec.tilt;
  const shadowRx = spec.shadowRx ?? 33;
  const showShadow = options.shadow ?? true;
  const expressionKey = options.expression ?? spec.expression;
  const propKey = options.prop === undefined ? spec.prop : options.prop;
  const clipId = options.clipId ?? nextClipId(`mynt-${pose}`);
  const viewBox =
    options.viewBox ?? `0 0 ${COIN_GEOMETRY.viewBoxWidth} ${COIN_GEOMETRY.viewBoxHeight}`;

  const chassis = buildCoinChassis({ rimCx, coinCx, cy, radius: r, clipId });
  const face = MASCOT_EXPRESSIONS[expressionKey](coinCx, cy);
  const legs = MASCOT_LEGS[spec.legs](coinCx);
  const backArms = renderArmPaths(spec.backArms);
  const frontArms = renderArmPaths(spec.frontArms);
  const prop = propKey ? MASCOT_PROPS[propKey]() : '';

  const shadowEl = showShadow
    ? `<ellipse cx="${coinCx - 2}" cy="${COIN_GEOMETRY.shadowY}" rx="${shadowRx}" ry="5.5" fill="${MASCOT_TOKENS.shadow}" />`
    : '';

  const innerBody =
    shadowEl +
    `<g transform="translate(0 ${dy})">` +
    legs +
    backArms +
    `<g transform="rotate(${tilt} ${coinCx} ${cy})">${chassis}${face}</g>` +
    prop +
    frontArms +
    `</g>`;

  const content = options.flip
    ? `<g transform="translate(${COIN_GEOMETRY.viewBoxWidth} 0) scale(-1 1)">${innerBody}</g>`
    : innerBody;

  const classes = options.className ? `myntos-mascot ${options.className}` : 'myntos-mascot';
  const widthAttr =
    options.width !== undefined ? ` width="${escapeAttr(String(options.width))}"` : '';
  const a11y = options.label
    ? ` role="img" aria-label="${escapeAttr(options.label)}"`
    : ` aria-hidden="true" focusable="false"`;

  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${escapeAttr(viewBox)}" class="${escapeAttr(classes)}"${widthAttr} fill="none"${a11y}>${content}</svg>`;
}

// ---------------------------------------------------------------------------
// «Kjerne» animated loading mark — «Roterende ring»
// Uses the exact same canonical coin chassis inside the orbiting 4-segment
// Myntos logo ring. All motion lives in BaseLayout.astro CSS keyframes and
// turns off automatically under `prefers-reduced-motion: reduce`.
// ---------------------------------------------------------------------------

export interface RenderLoaderOptions {
  /** Square display size in CSS pixels (default `136`). */
  size?: number;
  /** Show the breathing ground shadow; defaults to `true` when `size >= 64`. */
  shadow?: boolean;
  /** Extra CSS classes added alongside `myntos-loader`. */
  className?: string;
  /** Accessible status label (default `'Laster'`). Pass `''` when a sibling caption already announces status. */
  label?: string;
  /** Explicit `<clipPath>` id (deterministic for tests). */
  clipId?: string;
}

/**
 * Render the animated Myntos «Kjerne» loading mark (`Roterende ring`).
 *
 * The coin itself matches static «Mynt» (complete 360° inner mint ring, clipped
 * milled left rim, blush cheeks and blinking face) centered optically inside the
 * orbiting 4-segment charcoal logo ring (`var(--logo-ring)`).
 */
export function renderLoaderSvg(options: RenderLoaderOptions = {}): string {
  const size = options.size ?? 136;
  const showShadow = options.shadow ?? size >= 64;
  const clipId = options.clipId ?? nextClipId('kjerne-loader');
  const t = MASCOT_TOKENS;

  // Optical centering inside the r=56 orbiting ring around (100, 95):
  // rim left edge = 96 - 40 = 56, coin right edge = 104 + 40 = 144 -> 8.4px equal gap on both sides.
  const coinRadius = 40;
  const rimCx = 96;
  const coinCx = 104;
  const cy = 95;
  const chassis = buildCoinChassis({ rimCx, coinCx, cy, radius: coinRadius, clipId });
  const eyes = pillEyes(coinCx, cy, 0, 0, 0.92);
  const smile = `<path d="M ${coinCx - 8} ${cy + 9.5} Q ${coinCx} ${cy + 16.5} ${coinCx + 8} ${cy + 9.5}" fill="none" stroke="${t.eye}" stroke-width="3" stroke-linecap="round" />`;

  const shadowEl = showShadow
    ? `<ellipse class="myntos-loader-shadow" cx="100" cy="168" rx="32" ry="5" fill="${t.shadow}" />`
    : '';
  const viewBox = showShadow ? '0 0 200 185' : '25 22 150 146';
  const height = showShadow ? Math.round(size * 0.925) : size;
  const classes = options.className ? `myntos-loader ${options.className}` : 'myntos-loader';
  const label = options.label === undefined ? 'Laster' : options.label;
  const a11y = label
    ? ` role="status" aria-label="${escapeAttr(label)}"`
    : ` aria-hidden="true" focusable="false"`;

  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${viewBox}" width="${size}" height="${height}" class="${escapeAttr(classes)}" fill="none"${a11y}>` +
    shadowEl +
    `<g class="myntos-loader-body">` +
    `<g class="myntos-loader-ring" stroke="${t.ring}" stroke-width="6.8" stroke-linecap="butt" fill="none">` +
    `<path d="M 98 39 A 56 56 0 0 0 59 56" />` +
    `<path d="M 54 63 A 56 56 0 0 0 44 91" />` +
    `<path d="M 44 99 A 56 56 0 0 0 54 127" />` +
    `<path d="M 59 134 A 56 56 0 0 0 98 151" />` +
    `</g>` +
    chassis +
    `<g class="myntos-loader-face"><g class="myntos-loader-eyes">${eyes}</g>${smile}</g>` +
    `<path class="myntos-loader-spark" d="M 153 38 L 155.5 44 L 161.5 46.5 L 155.5 49 L 153 55 L 150.5 49 L 144.5 46.5 L 150.5 44 Z" fill="${t.mint}" />` +
    `</g>` +
    `</svg>`
  );
}

// ---------------------------------------------------------------------------
// Safe browser DOM helpers for client-side `<script>` blocks
// ---------------------------------------------------------------------------

function parseSvgElement(markup: string): SVGSVGElement {
  const doc = new DOMParser().parseFromString(markup, 'image/svg+xml');
  const root = doc.documentElement;
  if (!(root instanceof SVGSVGElement)) {
    throw new Error('Could not parse mascot SVG element');
  }
  return document.importNode(root, true);
}

/** Build a live `<svg>` DOM node for a «Mynt» mascot pose inside a page script. */
export function createMascotElement(
  pose: MascotPose,
  options: RenderMascotOptions = {},
): SVGSVGElement {
  return parseSvgElement(renderMascotSvg(pose, options));
}

/** Build a live `<svg>` DOM node for the animated «Kjerne» mascot loader mark. */
export function createLoaderMarkSvg(options: RenderLoaderOptions = {}): SVGSVGElement {
  return parseSvgElement(renderLoaderSvg(options));
}

export interface LoaderElementOptions {
  /** Visual layout: bare mark, horizontal inline row, or centered screen block. */
  variant?: 'mark' | 'inline' | 'screen';
  /** Visible Norwegian status text (written with `textContent`, never HTML). */
  label?: string;
  /** Optional quieter second line below `label`. */
  hint?: string;
  /** Show the subtle indeterminate progress track below the text. */
  progress?: boolean;
  /** Explicit mark size in px (defaults: `128` for screen, `48` for inline, `84` for mark). */
  size?: number;
  shadow?: boolean;
  className?: string;
}

/**
 * Build a live Myntos loading element for client-side async states (Altinn
 * checks, KI reading, initial fetches). Uses `textContent` for text so API or
 * file names can never inject markup.
 */
export function createLoaderElement(options: LoaderElementOptions = {}): HTMLElement {
  const variant = options.variant ?? 'screen';
  const defaultSize = variant === 'screen' ? 128 : variant === 'inline' ? 48 : 84;
  const size = options.size ?? defaultSize;
  const hasVisibleText = Boolean(options.label || options.hint);

  const wrap = document.createElement('div');
  wrap.className = [
    'myntos-loader-wrap',
    `myntos-loader-${variant}`,
    options.className ?? '',
  ]
    .filter(Boolean)
    .join(' ');
  wrap.setAttribute('role', 'status');
  wrap.setAttribute('aria-live', 'polite');

  const svg = parseSvgElement(
    renderLoaderSvg({
      size,
      shadow: options.shadow,
      // Avoid announcing «Laster» twice when visible text already names the wait.
      label: hasVisibleText ? '' : (options.label ?? 'Laster'),
    }),
  );
  wrap.appendChild(svg);

  if (hasVisibleText) {
    const copy = document.createElement('div');
    copy.className = 'myntos-loader-copy';
    if (options.label) {
      const title = document.createElement('p');
      title.className = 'myntos-loader-text';
      title.textContent = options.label;
      copy.appendChild(title);
    }
    if (options.hint) {
      const hint = document.createElement('p');
      hint.className = 'myntos-loader-hint';
      hint.textContent = options.hint;
      copy.appendChild(hint);
    }
    wrap.appendChild(copy);
  }

  if (options.progress) {
    const bar = document.createElement('div');
    bar.className = 'myntos-loader-bar';
    bar.setAttribute('aria-hidden', 'true');
    const fill = document.createElement('div');
    fill.className = 'myntos-loader-bar-fill';
    bar.appendChild(fill);
    wrap.appendChild(bar);
  }

  return wrap;
}
