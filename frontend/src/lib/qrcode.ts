/**
 * Pure TypeScript ISO/IEC 18004 QR Code encoder (Byte mode, ECC Level M, Versions 1..14).
 *
 * Used on /konto/ to render `otpauth://totp/...` provisioning URIs as inline SVG
 * entirely in the browser so TOTP secrets never leave the user's device or touch
 * a third-party image/CDN service.
 *
 * Versions 1..14 at Error Correction Level M hold up to 362 UTF-8 bytes, which
 * comfortably covers every `otpauth://totp/Myntos:<email>?secret=...` URI.
 */

interface VersionSpec {
  version: number;
  /** Maximum UTF-8 byte payload in Byte mode at ECC Level M. */
  maxBytes: number;
  ecPerBlock: number;
  g1Blocks: number;
  g1Data: number;
  g2Blocks: number;
  g2Data: number;
  alignment: readonly number[];
}

// ISO/IEC 18004 Table 9 (Error Correction Level M) and Annex E (alignment centers).
const VERSION_SPECS: readonly VersionSpec[] = [
  { version: 1, maxBytes: 14, ecPerBlock: 10, g1Blocks: 1, g1Data: 16, g2Blocks: 0, g2Data: 0, alignment: [] },
  { version: 2, maxBytes: 26, ecPerBlock: 16, g1Blocks: 1, g1Data: 28, g2Blocks: 0, g2Data: 0, alignment: [6, 18] },
  { version: 3, maxBytes: 42, ecPerBlock: 26, g1Blocks: 1, g1Data: 44, g2Blocks: 0, g2Data: 0, alignment: [6, 22] },
  { version: 4, maxBytes: 62, ecPerBlock: 18, g1Blocks: 2, g1Data: 32, g2Blocks: 0, g2Data: 0, alignment: [6, 26] },
  { version: 5, maxBytes: 84, ecPerBlock: 24, g1Blocks: 2, g1Data: 43, g2Blocks: 0, g2Data: 0, alignment: [6, 30] },
  { version: 6, maxBytes: 106, ecPerBlock: 16, g1Blocks: 4, g1Data: 27, g2Blocks: 0, g2Data: 0, alignment: [6, 34] },
  { version: 7, maxBytes: 122, ecPerBlock: 18, g1Blocks: 4, g1Data: 31, g2Blocks: 0, g2Data: 0, alignment: [6, 22, 38] },
  { version: 8, maxBytes: 152, ecPerBlock: 22, g1Blocks: 2, g1Data: 38, g2Blocks: 2, g2Data: 39, alignment: [6, 24, 42] },
  { version: 9, maxBytes: 180, ecPerBlock: 22, g1Blocks: 3, g1Data: 36, g2Blocks: 2, g2Data: 37, alignment: [6, 26, 46] },
  { version: 10, maxBytes: 213, ecPerBlock: 26, g1Blocks: 4, g1Data: 43, g2Blocks: 1, g2Data: 44, alignment: [6, 28, 50] },
  { version: 11, maxBytes: 251, ecPerBlock: 30, g1Blocks: 1, g1Data: 50, g2Blocks: 4, g2Data: 51, alignment: [6, 30, 54] },
  { version: 12, maxBytes: 287, ecPerBlock: 22, g1Blocks: 6, g1Data: 36, g2Blocks: 2, g2Data: 37, alignment: [6, 32, 58] },
  { version: 13, maxBytes: 331, ecPerBlock: 22, g1Blocks: 8, g1Data: 37, g2Blocks: 1, g2Data: 38, alignment: [6, 34, 62] },
  { version: 14, maxBytes: 362, ecPerBlock: 24, g1Blocks: 4, g1Data: 40, g2Blocks: 5, g2Data: 41, alignment: [6, 26, 46, 66] },
];

// GF(2^8) tables under primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11d).
const GF_EXP = new Uint8Array(512);
const GF_LOG = new Uint8Array(256);
{
  let x = 1;
  for (let i = 0; i < 255; i++) {
    GF_EXP[i] = x;
    GF_LOG[x] = i;
    x <<= 1;
    if ((x & 0x100) !== 0) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i++) {
    GF_EXP[i] = GF_EXP[i - 255]!;
  }
}

function gfMul(a: number, b: number): number {
  if (a === 0 || b === 0) return 0;
  return GF_EXP[GF_LOG[a]! + GF_LOG[b]!]!;
}

/** Generator polynomial for `degree` Reed-Solomon error-correction codewords. */
function rsGenerator(degree: number): Uint8Array {
  let poly = new Uint8Array([1]);
  for (let i = 0; i < degree; i++) {
    const next = new Uint8Array(poly.length + 1);
    const root = GF_EXP[i]!;
    for (let j = 0; j < poly.length; j++) {
      next[j] = (next[j] ?? 0) ^ poly[j]!;
      next[j + 1] = (next[j + 1] ?? 0) ^ gfMul(poly[j]!, root);
    }
    poly = next;
  }
  return poly;
}

/** Reed-Solomon remainder of `data(x) * x^degree mod gen(x)`. */
function rsRemainder(data: Uint8Array, degree: number): Uint8Array {
  const gen = rsGenerator(degree);
  const rem = new Uint8Array(degree);
  for (const byte of data) {
    const factor = byte ^ rem[0]!;
    for (let j = 0; j < degree - 1; j++) {
      rem[j] = rem[j + 1]!;
    }
    rem[degree - 1] = 0;
    if (factor !== 0) {
      for (let j = 0; j < degree; j++) {
        rem[j] = rem[j]! ^ gfMul(gen[j + 1]!, factor);
      }
    }
  }
  return rem;
}

class BitBuffer {
  private readonly bytes: number[] = [];
  private bitLength = 0;

  push(value: number, bits: number): void {
    for (let i = bits - 1; i >= 0; i--) {
      const bit = (value >>> i) & 1;
      const byteIndex = this.bitLength >>> 3;
      if (byteIndex >= this.bytes.length) this.bytes.push(0);
      if (bit === 1) {
        this.bytes[byteIndex] = this.bytes[byteIndex]! | (1 << (7 - (this.bitLength & 7)));
      }
      this.bitLength++;
    }
  }

  get length(): number {
    return this.bitLength;
  }

  toCodewords(totalDataCodewords: number): Uint8Array {
    const maxBits = totalDataCodewords * 8;
    const terminator = Math.min(4, maxBits - this.bitLength);
    this.push(0, terminator);
    const padBits = (8 - (this.bitLength & 7)) & 7;
    if (padBits > 0) this.push(0, padBits);

    const out = new Uint8Array(totalDataCodewords);
    out.set(this.bytes.slice(0, totalDataCodewords));
    let padToggle = 0;
    for (let i = this.bytes.length; i < totalDataCodewords; i++) {
      out[i] = padToggle === 0 ? 0xec : 0x11;
      padToggle ^= 1;
    }
    return out;
  }
}

function selectSpec(byteLength: number): VersionSpec {
  for (const spec of VERSION_SPECS) {
    if (byteLength <= spec.maxBytes) return spec;
  }
  throw new RangeError(`QR payload too long (${byteLength} bytes; max 362)`);
}

function buildInterleavedCodewords(payload: Uint8Array, spec: VersionSpec): Uint8Array {
  const totalData = spec.g1Blocks * spec.g1Data + spec.g2Blocks * spec.g2Data;
  const buf = new BitBuffer();
  // Byte mode indicator (0100) + 8-bit (V1..V9) or 16-bit (V10..V14) byte count.
  buf.push(0b0100, 4);
  buf.push(payload.length, spec.version <= 9 ? 8 : 16);
  for (const b of payload) buf.push(b, 8);
  const rawData = buf.toCodewords(totalData);

  const blocks: { data: Uint8Array; ec: Uint8Array }[] = [];
  let offset = 0;
  for (let i = 0; i < spec.g1Blocks; i++) {
    const slice = rawData.subarray(offset, offset + spec.g1Data);
    offset += spec.g1Data;
    blocks.push({ data: slice, ec: rsRemainder(slice, spec.ecPerBlock) });
  }
  for (let i = 0; i < spec.g2Blocks; i++) {
    const slice = rawData.subarray(offset, offset + spec.g2Data);
    offset += spec.g2Data;
    blocks.push({ data: slice, ec: rsRemainder(slice, spec.ecPerBlock) });
  }

  const totalCodewords =
    totalData + (spec.g1Blocks + spec.g2Blocks) * spec.ecPerBlock;
  const out = new Uint8Array(totalCodewords);
  let pos = 0;
  const maxDataLen = Math.max(spec.g1Data, spec.g2Data);
  for (let i = 0; i < maxDataLen; i++) {
    for (const block of blocks) {
      if (i < block.data.length) out[pos++] = block.data[i]!;
    }
  }
  for (let i = 0; i < spec.ecPerBlock; i++) {
    for (const block of blocks) {
      out[pos++] = block.ec[i]!;
    }
  }
  return out;
}

function createGrid(size: number): boolean[][] {
  return Array.from({ length: size }, () => Array<boolean>(size).fill(false));
}

function setFunctionModule(
  modules: boolean[][],
  isFunction: boolean[][],
  row: number,
  col: number,
  dark: boolean,
): void {
  modules[row]![col] = dark;
  isFunction[row]![col] = true;
}

function drawFinder(modules: boolean[][], isFunction: boolean[][], top: number, left: number): void {
  const size = modules.length;
  for (let dr = -1; dr <= 7; dr++) {
    for (let dc = -1; dc <= 7; dc++) {
      const r = top + dr;
      const c = left + dc;
      if (r < 0 || r >= size || c < 0 || c >= size) continue;
      const inOuter = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
      const onOuterBorder = dr === 0 || dr === 6 || dc === 0 || dc === 6;
      const inCenter = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
      setFunctionModule(modules, isFunction, r, c, inOuter && (onOuterBorder || inCenter));
    }
  }
}

function drawAlignment(
  modules: boolean[][],
  isFunction: boolean[][],
  centerRow: number,
  centerCol: number,
): void {
  for (let dr = -2; dr <= 2; dr++) {
    for (let dc = -2; dc <= 2; dc++) {
      const dist = Math.max(Math.abs(dr), Math.abs(dc));
      setFunctionModule(modules, isFunction, centerRow + dr, centerCol + dc, dist !== 1);
    }
  }
}

/** 15-bit format information for ECC Level M (indicator 00) and `mask` (0..7). */
function formatBitsLevelM(mask: number): number {
  // Level M indicator is 0b00, so the 5 data bits are just `mask`.
  let rem = mask << 10;
  for (let i = 4; i >= 0; i--) {
    if (((rem >>> (i + 10)) & 1) !== 0) rem ^= 0x537 << i;
  }
  return ((mask << 10) | rem) ^ 0x5412;
}

function drawFormatBits(modules: boolean[][], isFunction: boolean[][], mask: number): void {
  const size = modules.length;
  const bits = formatBitsLevelM(mask);

  // Copy 1 around top-left finder: bits 14..0 from left-to-right then bottom-to-top.
  const copy1: readonly [number, number][] = [
    [8, 0], [8, 1], [8, 2], [8, 3], [8, 4], [8, 5], [8, 7], [8, 8],
    [7, 8], [5, 8], [4, 8], [3, 8], [2, 8], [1, 8], [0, 8],
  ];
  // Copy 2 along bottom-left and top-right finders: bits 14..0.
  const copy2: readonly [number, number][] = [
    [size - 1, 8], [size - 2, 8], [size - 3, 8], [size - 4, 8],
    [size - 5, 8], [size - 6, 8], [size - 7, 8],
    [8, size - 8], [8, size - 7], [8, size - 6], [8, size - 5],
    [8, size - 4], [8, size - 3], [8, size - 2], [8, size - 1],
  ];
  for (let idx = 0; idx < 15; idx++) {
    const dark = ((bits >>> (14 - idx)) & 1) === 1;
    const [r1, c1] = copy1[idx]!;
    const [r2, c2] = copy2[idx]!;
    setFunctionModule(modules, isFunction, r1, c1, dark);
    setFunctionModule(modules, isFunction, r2, c2, dark);
  }
  // Always-dark module at (4 * version + 9, 8) = (size - 8, 8).
  setFunctionModule(modules, isFunction, size - 8, 8, true);
}

function drawVersionBits(modules: boolean[][], isFunction: boolean[][], version: number): void {
  if (version < 7) return;
  const size = modules.length;
  let rem = version << 12;
  for (let i = 5; i >= 0; i--) {
    if (((rem >>> (i + 12)) & 1) !== 0) rem ^= 0x1f25 << i;
  }
  const bits = (version << 12) | rem;
  for (let i = 0; i < 18; i++) {
    const dark = ((bits >>> i) & 1) === 1;
    const a = Math.floor(i / 3);
    const b = i % 3;
    setFunctionModule(modules, isFunction, size - 11 + b, a, dark);
    setFunctionModule(modules, isFunction, a, size - 11 + b, dark);
  }
}

function drawFunctionPatterns(spec: VersionSpec): { modules: boolean[][]; isFunction: boolean[][] } {
  const size = 17 + 4 * spec.version;
  const modules = createGrid(size);
  const isFunction = createGrid(size);

  // Timing patterns first so finders and alignments overwrite them cleanly where needed.
  for (let i = 0; i < size; i++) {
    setFunctionModule(modules, isFunction, 6, i, i % 2 === 0);
    setFunctionModule(modules, isFunction, i, 6, i % 2 === 0);
  }

  drawFinder(modules, isFunction, 0, 0);
  drawFinder(modules, isFunction, 0, size - 7);
  drawFinder(modules, isFunction, size - 7, 0);

  const centers = spec.alignment;
  for (let i = 0; i < centers.length; i++) {
    for (let j = 0; j < centers.length; j++) {
      // Skip the three corners occupied by finder patterns.
      const isCorner =
        (i === 0 && j === 0) ||
        (i === 0 && j === centers.length - 1) ||
        (i === centers.length - 1 && j === 0);
      if (!isCorner) drawAlignment(modules, isFunction, centers[i]!, centers[j]!);
    }
  }

  // Reserve format and version areas before placing data bits.
  drawFormatBits(modules, isFunction, 0);
  drawVersionBits(modules, isFunction, spec.version);
  return { modules, isFunction };
}

function placeDataBits(
  modules: boolean[][],
  isFunction: boolean[][],
  codewords: Uint8Array,
): void {
  const size = modules.length;
  const totalBits = codewords.length * 8;
  let bitIndex = 0;
  let upward = true;

  for (let right = size - 1; right >= 1; right -= 2) {
    if (right === 6) right = 5; // Column 6 is the vertical timing pattern.
    for (let step = 0; step < size; step++) {
      const row = upward ? size - 1 - step : step;
      for (let offset = 0; offset < 2; offset++) {
        const col = right - offset;
        if (isFunction[row]![col]) continue;
        let dark = false;
        if (bitIndex < totalBits) {
          const byte = codewords[bitIndex >>> 3]!;
          dark = ((byte >>> (7 - (bitIndex & 7))) & 1) === 1;
          bitIndex++;
        }
        modules[row]![col] = dark;
      }
    }
    upward = !upward;
  }
}

function maskMatches(mask: number, row: number, col: number): boolean {
  switch (mask) {
    case 0:
      return (row + col) % 2 === 0;
    case 1:
      return row % 2 === 0;
    case 2:
      return col % 3 === 0;
    case 3:
      return (row + col) % 3 === 0;
    case 4:
      return (Math.floor(row / 2) + Math.floor(col / 3)) % 2 === 0;
    case 5:
      return ((row * col) % 2) + ((row * col) % 3) === 0;
    case 6:
      return (((row * col) % 2) + ((row * col) % 3)) % 2 === 0;
    case 7:
      return (((row + col) % 2) + ((row * col) % 3)) % 2 === 0;
    default:
      return false;
  }
}

function applyMask(
  base: boolean[][],
  isFunction: boolean[][],
  mask: number,
): boolean[][] {
  const size = base.length;
  const masked = base.map((row) => [...row]);
  for (let r = 0; r < size; r++) {
    for (let c = 0; c < size; c++) {
      if (!isFunction[r]![c] && maskMatches(mask, r, c)) {
        masked[r]![c] = !masked[r]![c];
      }
    }
  }
  drawFormatBits(masked, createGrid(size), mask);
  return masked;
}

function penaltyRunLength(line: readonly boolean[]): number {
  let score = 0;
  let runColor = line[0];
  let runLen = 1;
  for (let i = 1; i < line.length; i++) {
    if (line[i] === runColor) {
      runLen++;
    } else {
      if (runLen >= 5) score += 3 + (runLen - 5);
      runColor = line[i];
      runLen = 1;
    }
  }
  if (runLen >= 5) score += 3 + (runLen - 5);
  return score;
}

function penaltyFinderLike(line: readonly boolean[]): number {
  let score = 0;
  // Pattern 1011101 with 4 light modules on either side (11 modules).
  for (let i = 0; i <= line.length - 11; i++) {
    const p1 =
      line[i] && !line[i + 1] && line[i + 2] && line[i + 3] && line[i + 4] && !line[i + 5] &&
      line[i + 6] && !line[i + 7] && !line[i + 8] && !line[i + 9] && !line[i + 10];
    const p2 =
      !line[i] && !line[i + 1] && !line[i + 2] && !line[i + 3] && line[i + 4] && !line[i + 5] &&
      line[i + 6] && line[i + 7] && line[i + 8] && !line[i + 9] && line[i + 10];
    if (p1 || p2) score += 40;
  }
  return score;
}

function penaltyScore(modules: boolean[][]): number {
  const size = modules.length;
  let score = 0;

  // N1 (runs of 5+) and N3 (finder-like 1:1:3:1:1 patterns) across rows & columns.
  for (let r = 0; r < size; r++) {
    score += penaltyRunLength(modules[r]!);
    score += penaltyFinderLike(modules[r]!);
  }
  const colBuf = new Array<boolean>(size);
  for (let c = 0; c < size; c++) {
    for (let r = 0; r < size; r++) colBuf[r] = modules[r]![c]!;
    score += penaltyRunLength(colBuf);
    score += penaltyFinderLike(colBuf);
  }

  // N2: 2x2 same-colour blocks.
  for (let r = 0; r < size - 1; r++) {
    for (let c = 0; c < size - 1; c++) {
      const color = modules[r]![c];
      if (
        color === modules[r]![c + 1] &&
        color === modules[r + 1]![c] &&
        color === modules[r + 1]![c + 1]
      ) {
        score += 3;
      }
    }
  }

  // N4: balance of dark modules against 50%.
  let dark = 0;
  for (let r = 0; r < size; r++) {
    for (let c = 0; c < size; c++) {
      if (modules[r]![c]) dark++;
    }
  }
  const percent = (dark * 100) / (size * size);
  const deviation = Math.floor(Math.abs(percent - 50) / 5);
  score += deviation * 10;
  return score;
}

/** Encode a UTF-8 string into a square boolean matrix (true = dark module). */
export function encodeQrMatrix(text: string): boolean[][] {
  const payload = new TextEncoder().encode(text);
  const spec = selectSpec(payload.length);
  const codewords = buildInterleavedCodewords(payload, spec);
  const { modules, isFunction } = drawFunctionPatterns(spec);
  placeDataBits(modules, isFunction, codewords);

  let bestMatrix = applyMask(modules, isFunction, 0);
  let bestScore = penaltyScore(bestMatrix);
  for (let mask = 1; mask < 8; mask++) {
    const candidate = applyMask(modules, isFunction, mask);
    const score = penaltyScore(candidate);
    if (score < bestScore) {
      bestScore = score;
      bestMatrix = candidate;
    }
  }
  return bestMatrix;
}

/** Convert a QR matrix into an SVG path string with a quiet zone border. */
export function qrToSvgPath(
  matrix: readonly (readonly boolean[])[],
  quietZone = 4,
): { viewBoxSize: number; path: string } {
  if (!Number.isInteger(quietZone) || quietZone < 0) {
    throw new RangeError(`Invalid QR quiet zone: ${quietZone}`);
  }
  const size = matrix.length;
  const parts: string[] = [];
  for (let r = 0; r < size; r++) {
    const row = matrix[r]!;
    let c = 0;
    while (c < size) {
      if (!row[c]) {
        c++;
        continue;
      }
      const start = c;
      while (c < size && row[c]) c++;
      const width = c - start;
      // Merge horizontally adjacent dark modules into one rectangle sub-path.
      parts.push(`M${start + quietZone},${r + quietZone}h${width}v1h-${width}z`);
    }
  }
  return { viewBoxSize: size + quietZone * 2, path: parts.join('') };
}

/**
 * Build a crisp inline SVG element for `text` using safe DOM APIs (never innerHTML).
 *
 * Always uses white background and black modules regardless of dark theme so
 * every phone camera and authenticator app scans reliably.
 */
export function renderQrSvg(text: string, label = 'QR-kode for tofaktorautentisering'): SVGSVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const matrix = encodeQrMatrix(text);
  const { viewBoxSize, path } = qrToSvgPath(matrix, 4);

  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', `0 0 ${viewBoxSize} ${viewBoxSize}`);
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', label);
  svg.setAttribute('shape-rendering', 'crispEdges');

  const bg = document.createElementNS(ns, 'rect');
  bg.setAttribute('width', String(viewBoxSize));
  bg.setAttribute('height', String(viewBoxSize));
  bg.setAttribute('fill', '#ffffff');

  const modules = document.createElementNS(ns, 'path');
  modules.setAttribute('d', path);
  modules.setAttribute('fill', '#000000');

  svg.append(bg, modules);
  return svg;
}
