/**
 * Static AST SAST guardrails for `timelister.myntos.no` and `portal-shared/`.
 */

import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';
import { findUnsafeRuntimeSinks } from '../../../portal-shared/sast_check';

const LIB_DIR = dirname(fileURLToPath(import.meta.url));
const PORTAL_SRC = resolve(LIB_DIR, '..');
const PORTAL_ROOT = resolve(PORTAL_SRC, '..');
const REPO_ROOT = resolve(PORTAL_ROOT, '..');
const PORTAL_SHARED = resolve(REPO_ROOT, 'portal-shared');

describe('timelister SAST guardrails', () => {
  it('forbids raw HTML and dynamic code execution sinks across timelister/src and portal-shared/', () => {
    const violations = findUnsafeRuntimeSinks(ts, [
      { dir: PORTAL_SRC, baseDir: PORTAL_ROOT },
      { dir: PORTAL_SHARED, baseDir: REPO_ROOT, skipSubdirs: ['scripts'] },
    ]);
    expect(violations).toEqual([]);
  });
});
