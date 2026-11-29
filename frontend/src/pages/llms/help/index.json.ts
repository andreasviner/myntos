/**
 * Prerendered lightweight metadata index of all Myntos help articles.
 *
 * Served at `/llms/help/index.json` so `/kontohjelp/` and the contextual help
 * drawer can search every help article instantaneously on the same origin,
 * fetching the full markdown prose from `/llms/help/<area>/<topic>.md` only
 * when the user clicks an article to read it.
 */

import type { APIRoute } from 'astro';

import { ALL_HELP_ARTICLES } from '../../../lib/helpindex';

export const prerender = true;

export const GET: APIRoute = () =>
  new Response(JSON.stringify(ALL_HELP_ARTICLES), {
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
  });
