// @ts-check
import cloudflare from '@astrojs/cloudflare';
import { defineConfig } from 'astro/config';

export default defineConfig({
  site: 'https://timelister.myntos.no',
  output: 'static',
  compressHTML: true,
  adapter: cloudflare({
    imageService: 'compile',
  }),
});
