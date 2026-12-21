# Myntos frontend

Astro + TypeScript, managed with [pnpm](https://pnpm.io), deployed to
Cloudflare Workers.

```bash
pnpm install
pnpm dev              # http://localhost:4321
pnpm test             # Vitest over src/lib (incl. company isolation)
pnpm check            # type-check (.astro + .ts)
pnpm build            # production build → dist/
pnpm check:seo        # crawler HTML, sitemap, and robots checks
pnpm check:i18n --strict  # 100% English translation coverage
pnpm run deploy       # build + wrangler deploy (requires Cloudflare login)
```

Run these from this `frontend/` directory: there is no package.json at the
repo root. Note `pnpm run deploy`, not `pnpm deploy`: pnpm reserves `deploy`
as a built-in workspace command and will not fall through to the script.

The site is static-first; pages that need server rendering opt in with
`export const prerender = false` (handled by the `@astrojs/cloudflare`
adapter, v14+). Local build/dev config lives in [wrangler.jsonc](wrangler.jsonc),
while `pnpm run deploy` publishes `dist/client/` together with
[src/worker.ts](src/worker.ts) via [wrangler.deploy.jsonc](wrangler.deploy.jsonc)
so non-cacheable 404 handling for `/_astro/*` and edge security headers stay
active in production.

**Every page must keep the legal disclaimer visible**: it renders in the
footer via `src/layouts/BaseLayout.astro`. Do not remove it.
