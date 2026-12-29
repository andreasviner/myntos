// @ts-check
import { fileURLToPath } from 'node:url';

import cloudflare from '@astrojs/cloudflare';
import sitemap from '@astrojs/sitemap';
import { defineConfig } from 'astro/config';

import { SJEKKET as BANKPRISER_SJEKKET } from './src/data/bankpriser.ts';
import { SJEKKET as FLYTTING_SJEKKET } from './src/data/flytting.ts';
import { SJEKKET as GRATIS_SJEKKET } from './src/data/gratisRegnskap.ts';
import { SJEKKET as KALKULATOR_SJEKKET } from './src/data/kalkulatorer.ts';
import { SJEKKET as SAMMENLIGN_SJEKKET } from './src/data/sammenligning.ts';
import { SJEKKET as SELSKAPSFORMER_SJEKKET } from './src/data/selskapsformer.ts';
import { isIndexable } from './src/lib/indexing.ts';

const KID_OCR_SJEKKET = '2026-12-13';
const VOEC_SJEKKET = '2026-12-17';
const SIKKERHET_SJEKKET = '2026-12-18';
const PRISER_SJEKKET = '2026-12-18';
const KVANTESIKKERHET_SJEKKET = '2026-12-18';
const API_SJEKKET = '2026-12-18';
const BETALTE_TILLEGG_SJEKKET = '2026-12-18';
const LLMS_DOCS_SJEKKET = '2026-12-21';
const PLANER_SJEKKET = '2026-12-21';
const DPA_SJEKKET = '2026-12-21';
const STATUS_SJEKKET = '2026-12-24';
const FUNKSJONER_SJEKKET = '2026-12-26';
const ABOUT_SJEKKET = '2026-12-26';
const SELVHOSTING_SJEKKET = '2026-12-28';

/**
 * Verifiable `lastmod` dates for pages backed by a dated primary-source table.
 * Unlisted pages intentionally omit `lastmod` rather than stamping build time:
 * Google and Bing ignore `lastmod` when every unchanged URL moves on each deploy.
 *
 * @param {string} pathname
 */
function verifiedLastmod(pathname) {
  if (pathname === '/gratis-regnskapsprogram/') return GRATIS_SJEKKET;
  if (pathname.startsWith('/kalkulator/')) return KALKULATOR_SJEKKET;
  if (pathname.startsWith('/regnskapsprogram/')) return SELSKAPSFORMER_SJEKKET;
  if (pathname.startsWith('/sammenlign/')) return SAMMENLIGN_SJEKKET;
  if (pathname.startsWith('/kom-i-gang/')) return FLYTTING_SJEKKET;
  if (pathname === '/bankpriser/') return BANKPRISER_SJEKKET;
  if (pathname === '/kid-og-ocr/') return KID_OCR_SJEKKET;
  if (pathname === '/voec-og-importmva/') return VOEC_SJEKKET;
  if (pathname === '/sikkerhet/') return SIKKERHET_SJEKKET;
  if (pathname === '/priser/') return PRISER_SJEKKET;
  if (pathname === '/kvantesikkerhet/') return KVANTESIKKERHET_SJEKKET;
  if (pathname === '/api/') return API_SJEKKET;
  if (pathname === '/betalte-tillegg/') return BETALTE_TILLEGG_SJEKKET;
  if (pathname === '/llms/') return LLMS_DOCS_SJEKKET;
  if (pathname === '/planer/') return PLANER_SJEKKET;
  if (pathname === '/databehandleravtale/') return DPA_SJEKKET;
  if (pathname === '/status/') return STATUS_SJEKKET;
  if (pathname === '/funksjoner/') return FUNKSJONER_SJEKKET;
  if (pathname === '/about/') return ABOUT_SJEKKET;
  if (pathname === '/selvhosting/') return SELVHOSTING_SJEKKET;
  return undefined;
}

const OWN_COPY = '?oversikt';

/**
 * Gives Mynt on the signed-in overview (`mynt_overview.ts`) his own copy of the
 * `mynt_*` files. Code that two scripts share becomes a file of its own, and then
 * the hero on the front page would have to fetch it before it could move.
 */
const myntOwnCopy = {
  name: 'mynt-own-copy',
  apply: /** @type {const} */ ('build'),
  enforce: /** @type {const} */ ('pre'),
  /**
   * @this {{ resolve: Function }}
   * @param {string} source
   * @param {string | undefined} importer
   */
  async resolveId(source, importer) {
    if (importer === undefined || !source.startsWith('./mynt_')) return null;
    if (!importer.endsWith(OWN_COPY) && !importer.endsWith('/mynt_overview.ts')) return null;
    const found = await this.resolve(source, importer.replace(OWN_COPY, ''), { skipSelf: true });
    return found === null ? null : `${found.id}${OWN_COPY}`;
  },
};

/**
 * `site` is what makes the sitemap emit absolute URLs, so it has to match the
 * canonical host exactly; a mismatch there is silently accepted by the build
 * and rejected by Search Console.
 */
export default defineConfig({
  site: process.env.PUBLIC_SITE_URL || 'https://myntos.no',
  output: 'static',
  /**
   * Astro 7 made `'jsx'` the default, which applies React's whitespace rules:
   * a run of whitespace that holds a line break, at the edge of a text node, is
   * deleted. Every paragraph here wraps its source before a link, a <strong> or
   * a comment in braces, so the front page read
   * «under<a>Mva-melding</a>.SAF-T-filen» with no error anywhere. `true` is the lossless mode the site was written
   * for: it still strips whitespace, but never the space between two words.
   */
  compressHTML: true,
  adapter: cloudflare({
    // Cloudflare cannot run sharp at runtime; optimize images at build time.
    imageService: 'compile',
  }),
  vite: {
    plugins: [myntOwnCopy],
    build: {
      // The hero on the front page moves from the first picture, so its script is
      // part of the page and not one more file to wait for. The rest as usual.
      assetsInlineLimit: (file) => (file.includes('HomePublicHero') ? true : undefined),
    },
    server: {
      fs: {
        // /llms.txt and /llms/<skill>.md are read from docs/agents at build
        // time (src/pages/llms*), which is outside this project, so the dev
        // server has to be allowed to read it. That folder and nothing wider:
        // allowing the repository root would let the dev server hand out the
        // repo's .env and secrets/ to anything that can reach it.
        allow: [
          fileURLToPath(new URL('.', import.meta.url)),
          fileURLToPath(new URL('../docs/agents', import.meta.url)),
        ],
      },
    },
  },
  integrations: [
    sitemap({
      // The public site only. The application pages send a signed-out visitor
      // (and Google's renderer) to the login, and the pages a mailed link lands
      // on say nothing without its token. Which is which is decided in
      // src/lib/indexing.ts, the same list that writes the robots meta, because
      // the hand list that used to stand here named five pages and let every
      // later one into the sitemap.
      filter: (page) => isIndexable(new URL(page).pathname),
      serialize: (item) => {
        const lastmod = verifiedLastmod(new URL(item.url).pathname);
        return lastmod ? { ...item, lastmod } : item;
      },
    }),
  ],
});
