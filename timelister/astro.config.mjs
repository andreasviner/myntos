// @ts-check
import { fileURLToPath } from 'node:url';

import cloudflare from '@astrojs/cloudflare';
import { defineConfig } from 'astro/config';

export default defineConfig({
  site: process.env.PUBLIC_SITE_URL || 'https://timelister.myntos.no',
  output: 'static',
  compressHTML: true,
  adapter: cloudflare({
    imageService: 'compile',
  }),
  vite: {
    server: {
      fs: {
        allow: [
          fileURLToPath(new URL('.', import.meta.url)),
          fileURLToPath(new URL('../portal-shared', import.meta.url)),
        ],
      },
    },
  },
});
