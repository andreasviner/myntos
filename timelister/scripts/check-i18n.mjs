/**
 * Verify 100% English UI translation coverage across the built Timelister portal
 * and its dynamic `<script>` / `src/lib/*.ts` / `portal-shared/*.ts` DOM sinks.
 *
 * Usage:
 *   pnpm build && pnpm check:i18n
 */

import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';
import { runPortalI18nCheck } from '../../portal-shared/scripts/check-i18n.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');

await runPortalI18nCheck({
  ts,
  rootDir: ROOT,
  portalLabel: 'Timelister',
  portalSlug: 'timelister',
});
