/**
 * Structural and payload checks for the local ISO/IEC 18004 QR Code encoder.
 *
 * Verifies finder patterns, timing patterns, dark module, version sizing across
 * short and long otpauth:// URIs, and deterministic SVG path output so an
 * authenticator app can always scan what /konto/ renders.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import { encodeQrMatrix, qrToSvgPath, renderQrSvg } from './qrcode';

afterEach(() => {
  vi.unstubAllGlobals();
});

function assertFinderAt(matrix: boolean[][], top: number, left: number): void {
  for (let dr = 0; dr < 7; dr++) {
    for (let dc = 0; dc < 7; dc++) {
      const expected =
        dr === 0 || dr === 6 || dc === 0 || dc === 6 || (dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4);
      expect(matrix[top + dr]![left + dc]).toBe(expected);
    }
  }
}

describe('encodeQrMatrix', () => {
  it('encodes short payloads as Version 1 (21x21) with valid finder, timing and dark modules', () => {
    const matrix = encodeQrMatrix('Hello, world!');
    expect(matrix).toHaveLength(21);
    expect(matrix.every((row) => row.length === 21)).toBe(true);

    // Three 7x7 finder patterns.
    assertFinderAt(matrix, 0, 0);
    assertFinderAt(matrix, 0, 14);
    assertFinderAt(matrix, 14, 0);

    // Alternating timing patterns on row 6 and column 6 between separators.
    for (let i = 8; i <= 12; i++) {
      expect(matrix[6]![i]).toBe(i % 2 === 0);
      expect(matrix[i]![6]).toBe(i % 2 === 0);
    }

    // Fixed dark module at (size - 8, 8).
    expect(matrix[13]![8]).toBe(true);
  });

  it('encodes a typical Myntos otpauth:// URI into a scannable matrix and SVG path', () => {
    const uri =
      'otpauth://totp/Myntos:kari@example.no?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=Myntos&algorithm=SHA1&digits=6&period=30';
    const matrix = encodeQrMatrix(uri);
    // 124 bytes fits Version 8 (49x49, max 152 bytes at ECC Level M).
    expect(matrix).toHaveLength(49);
    assertFinderAt(matrix, 0, 0);
    assertFinderAt(matrix, 0, 42);
    assertFinderAt(matrix, 42, 0);
    expect(matrix[41]![8]).toBe(true);

    const { viewBoxSize, path } = qrToSvgPath(matrix, 4);
    expect(viewBoxSize).toBe(57);
    expect(path.startsWith('M4,4h7v1h-7z')).toBe(true);
  });

  it('handles long email addresses past Version 10 (16-bit byte-count header)', () => {
    const longEmail = `${'regnskapsforer'.repeat(12)}@eksempel-regnskap.no`;
    const uri = `otpauth://totp/Myntos:${longEmail}?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=Myntos&algorithm=SHA1&digits=6&period=30`;
    const matrix = encodeQrMatrix(uri);
    // > 213 bytes -> Version 11 or 12 (61x61 or 65x65).
    expect(matrix.length).toBeGreaterThanOrEqual(61);
    const size = matrix.length;
    assertFinderAt(matrix, 0, 0);
    assertFinderAt(matrix, 0, size - 7);
    assertFinderAt(matrix, size - 7, 0);
    expect(matrix[size - 8]![8]).toBe(true);
  });

  it('rejects payloads exceeding Version 14 Level M capacity including multi-byte UTF-8 and handles exact boundary', () => {
    // Exact V14 Level M boundary (362 bytes) succeeds cleanly.
    const maxMatrix = encodeQrMatrix('A'.repeat(362));
    expect(maxMatrix).toHaveLength(73);
    // 363 ASCII bytes overflows.
    expect(() => encodeQrMatrix('A'.repeat(363))).toThrow(RangeError);
    // 182 two-byte UTF-8 chars ('ø' = 2 bytes) = 364 bytes overflows even though string length < 362.
    expect(() => encodeQrMatrix('ø'.repeat(182))).toThrow(RangeError);
    // Empty string encodes cleanly as Version 1.
    expect(encodeQrMatrix('')).toHaveLength(21);
    // Invalid quietZone values are refused.
    expect(() => qrToSvgPath(maxMatrix, -1)).toThrow(RangeError);
    expect(() => qrToSvgPath(maxMatrix, 1.5)).toThrow(RangeError);
  });

  it('builds SVG safely via createElementNS without innerHTML and escapes arbitrary aria-label text', () => {
    interface FakeSvgNode {
      ns: string;
      tag: string;
      attrs: Record<string, string>;
      children: FakeSvgNode[];
      setAttribute: (k: string, v: string) => void;
      append: (...nodes: FakeSvgNode[]) => void;
    }
    const created: FakeSvgNode[] = [];
    vi.stubGlobal('document', {
      createElementNS(ns: string, tag: string): FakeSvgNode {
        const node: FakeSvgNode = {
          ns,
          tag,
          attrs: {},
          children: [],
          setAttribute(k, v) {
            this.attrs[k] = v;
          },
          append(...nodes) {
            this.children.push(...nodes);
          },
        };
        created.push(node);
        return node;
      },
    });

    const unsafeLabel = '"><script>alert(1)</script>';
    const svg = renderQrSvg('Myntos 2FA', unsafeLabel) as unknown as FakeSvgNode;
    expect(svg.ns).toBe('http://www.w3.org/2000/svg');
    expect(svg.tag).toBe('svg');
    expect(svg.attrs['aria-label']).toBe(unsafeLabel);
    expect(svg.attrs.role).toBe('img');
    expect(svg.children).toHaveLength(2);
    expect(svg.children[0]!.tag).toBe('rect');
    expect(svg.children[1]!.tag).toBe('path');
    expect(svg.children[1]!.attrs.d).toMatch(/^[Mhvz0-9,-]+$/);
    expect(created).toHaveLength(3);
  });

  it('round-trips format bits, version bits, Reed-Solomon syndromes, and payload bytes', () => {
    // Independent ISO/IEC 18004 verifier: extracts format info, unmasks data
    // modules along the zigzag path, checks every RS block syndrome is zero at
    // alpha^0..alpha^(ec-1), and decodes the Byte-mode UTF-8 payload.
    const gfExp = new Uint8Array(512);
    const gfLog = new Uint8Array(256);
    for (let i = 0, x = 1; i < 255; i++) {
      gfExp[i] = x;
      gfLog[x] = i;
      x <<= 1;
      if ((x & 0x100) !== 0) x ^= 0x11d;
    }
    for (let i = 255; i < 512; i++) gfExp[i] = gfExp[i - 255]!;
    const gfMul = (a: number, b: number): number =>
      a === 0 || b === 0 ? 0 : gfExp[gfLog[a]! + gfLog[b]!]!;

    const checkMask = (mask: number, r: number, c: number): boolean => {
      switch (mask) {
        case 0: return (r + c) % 2 === 0;
        case 1: return r % 2 === 0;
        case 2: return c % 3 === 0;
        case 3: return (r + c) % 3 === 0;
        case 4: return (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0;
        case 5: return ((r * c) % 2) + ((r * c) % 3) === 0;
        case 6: return (((r * c) % 2) + ((r * c) % 3)) % 2 === 0;
        case 7: return (((r + c) % 2) + ((r * c) % 3)) % 2 === 0;
        default: throw new Error(`bad mask ${mask}`);
      }
    };

    const verifyCase = (
      input: string,
      version: number,
      ecPerBlock: number,
      g1Blocks: number,
      g1Data: number,
      g2Blocks: number,
      g2Data: number,
      alignment: number[],
    ) => {
      const m = encodeQrMatrix(input);
      const size = 17 + 4 * version;
      expect(m).toHaveLength(size);

      // Read both copies of the 15-bit format info and assert they match & are Level M (00).
      const c1: [number, number][] = [
        [8, 0], [8, 1], [8, 2], [8, 3], [8, 4], [8, 5], [8, 7], [8, 8],
        [7, 8], [5, 8], [4, 8], [3, 8], [2, 8], [1, 8], [0, 8],
      ];
      const c2: [number, number][] = [
        [size - 1, 8], [size - 2, 8], [size - 3, 8], [size - 4, 8],
        [size - 5, 8], [size - 6, 8], [size - 7, 8],
        [8, size - 8], [8, size - 7], [8, size - 6], [8, size - 5],
        [8, size - 4], [8, size - 3], [8, size - 2], [8, size - 1],
      ];
      let f1 = 0;
      let f2 = 0;
      for (let i = 0; i < 15; i++) {
        f1 = (f1 << 1) | (m[c1[i]![0]]![c1[i]![1]] ? 1 : 0);
        f2 = (f2 << 1) | (m[c2[i]![0]]![c2[i]![1]] ? 1 : 0);
      }
      expect(f1).toBe(f2);
      const unmaskedFmt = f1 ^ 0x5412;
      const ecLevel = (unmaskedFmt >>> 13) & 0b11;
      const mask = (unmaskedFmt >>> 10) & 0b111;
      expect(ecLevel).toBe(0b00); // Level M

      // Verify version info bits for v >= 7.
      if (version >= 7) {
        let v1 = 0;
        let v2 = 0;
        for (let i = 0; i < 18; i++) {
          const a = Math.floor(i / 3);
          const b = i % 3;
          if (m[size - 11 + b]![a]) v1 |= 1 << i;
          if (m[a]![size - 11 + b]) v2 |= 1 << i;
        }
        expect(v1).toBe(v2);
        expect(v1 >>> 12).toBe(version);
      }

      // Build function-module mask to read out raw data+EC bits.
      const isFn = Array.from({ length: size }, () => Array<boolean>(size).fill(false));
      const mark = (r: number, c: number) => {
        if (r >= 0 && r < size && c >= 0 && c < size) isFn[r]![c] = true;
      };
      for (let i = 0; i < size; i++) {
        mark(6, i);
        mark(i, 6);
      }
      for (const [tr, tc] of [[0, 0], [0, size - 7], [size - 7, 0]] as const) {
        for (let dr = -1; dr <= 7; dr++) for (let dc = -1; dc <= 7; dc++) mark(tr + dr, tc + dc);
      }
      for (let i = 0; i < alignment.length; i++) {
        for (let j = 0; j < alignment.length; j++) {
          const corner =
            (i === 0 && j === 0) ||
            (i === 0 && j === alignment.length - 1) ||
            (i === alignment.length - 1 && j === 0);
          if (corner) continue;
          for (let dr = -2; dr <= 2; dr++) {
            for (let dc = -2; dc <= 2; dc++) mark(alignment[i]! + dr, alignment[j]! + dc);
          }
        }
      }
      for (const [r, c] of [...c1, ...c2]) mark(r, c);
      mark(size - 8, 8);
      if (version >= 7) {
        for (let i = 0; i < 18; i++) {
          const a = Math.floor(i / 3);
          const b = i % 3;
          mark(size - 11 + b, a);
          mark(a, size - 11 + b);
        }
      }

      const bits: number[] = [];
      let upward = true;
      for (let right = size - 1; right >= 1; right -= 2) {
        if (right === 6) right = 5;
        for (let step = 0; step < size; step++) {
          const row = upward ? size - 1 - step : step;
          for (let off = 0; off < 2; off++) {
            const col = right - off;
            if (isFn[row]![col]) continue;
            const raw = m[row]![col]!;
            const bit = checkMask(mask, row, col) ? !raw : raw;
            bits.push(bit ? 1 : 0);
          }
        }
        upward = !upward;
      }

      const totalCodewords =
        g1Blocks * (g1Data + ecPerBlock) + g2Blocks * (g2Data + ecPerBlock);
      const codewords = new Uint8Array(totalCodewords);
      for (let i = 0; i < totalCodewords; i++) {
        let byte = 0;
        for (let b = 0; b < 8; b++) byte = (byte << 1) | bits[i * 8 + b]!;
        codewords[i] = byte;
      }

      // De-interleave blocks and check every Reed-Solomon syndrome is 0.
      const numBlocks = g1Blocks + g2Blocks;
      const dataBlocks: number[][] = Array.from({ length: numBlocks }, () => []);
      const ecBlocks: number[][] = Array.from({ length: numBlocks }, () => []);
      let pos = 0;
      const maxData = Math.max(g1Data, g2Data);
      for (let i = 0; i < maxData; i++) {
        for (let b = 0; b < numBlocks; b++) {
          const cap = b < g1Blocks ? g1Data : g2Data;
          if (i < cap) dataBlocks[b]!.push(codewords[pos++]!);
        }
      }
      for (let i = 0; i < ecPerBlock; i++) {
        for (let b = 0; b < numBlocks; b++) {
          ecBlocks[b]!.push(codewords[pos++]!);
        }
      }
      for (let b = 0; b < numBlocks; b++) {
        const full = [...dataBlocks[b]!, ...ecBlocks[b]!];
        for (let root = 0; root < ecPerBlock; root++) {
          let evalVal = 0;
          const alpha = gfExp[root]!;
          for (const coeff of full) evalVal = gfMul(evalVal, alpha) ^ coeff;
          expect(evalVal).toBe(0);
        }
      }

      // Decode Byte-mode bit stream back to UTF-8 text.
      const dataBytes = dataBlocks.flat();
      let bitCursor = 0;
      const readBits = (count: number): number => {
        let val = 0;
        for (let i = 0; i < count; i++) {
          const byte = dataBytes[bitCursor >>> 3]!;
          val = (val << 1) | ((byte >>> (7 - (bitCursor & 7))) & 1);
          bitCursor++;
        }
        return val;
      };
      expect(readBits(4)).toBe(0b0100);
      const len = readBits(version <= 9 ? 8 : 16);
      const decoded = new Uint8Array(len);
      for (let i = 0; i < len; i++) decoded[i] = readBits(8);
      expect(new TextDecoder().decode(decoded)).toBe(input);
    };

    // Version 1
    verifyCase('Myntos 2FA', 1, 10, 1, 16, 0, 0, []);
    // Version 8 (typical otpauth:// URI with mixed g1/g2 block lengths + version info)
    verifyCase(
      'otpauth://totp/Myntos:kari@example.no?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=Myntos&algorithm=SHA1&digits=6&period=30',
      8,
      22,
      2,
      38,
      2,
      39,
      [6, 24, 42],
    );
    // Version 10 (16-bit byte-count indicator, 181..213 bytes)
    const v10Payload = `otpauth://totp/Myntos:${'a'.repeat(80)}@eksempel.no?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=Myntos&algorithm=SHA1&digits=6&period=30`;
    verifyCase(v10Payload, 10, 26, 4, 43, 1, 44, [6, 28, 50]);
    // Version 11 (214..251 bytes)
    const v11Payload = `otpauth://totp/Myntos:${'a'.repeat(110)}@eksempel.no?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=Myntos&algorithm=SHA1&digits=6&period=30`;
    verifyCase(v11Payload, 11, 30, 1, 50, 4, 51, [6, 30, 54]);
  });
});
