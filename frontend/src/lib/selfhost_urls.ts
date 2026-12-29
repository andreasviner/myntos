/**
 * Build-time and runtime URL helpers for self-hosted Myntos deployments.
 *
 * When built for hosted `myntos.no` (`PUBLIC_SITE_URL` unset or
 * `https://myntos.no`), `rewriteSelfHostDocUrls` returns documentation byte-for-byte
 * unchanged so CI and agent-surface invariants match the repository docs verbatim.
 *
 * When built for a self-hosted origin (`PUBLIC_SITE_URL=https://regnskap.example.no`
 * or `http://localhost:8080`), rewrites `https://api.myntos.no` and
 * `https://myntos.no` to the deployment's own API and web origins so AI agents
 * reading `/llms.txt` or `/llms/skills/myntos-connect.md` never send self-hosted
 * `myntos_ck_*` connection keys to hosted `api.myntos.no`.
 */

import { API_BASE_URL } from './api';

const HOSTED_SITE_ORIGIN = 'https://myntos.no';
const HOSTED_API_ORIGIN = 'https://api.myntos.no';

/** Resolve the build-time canonical site origin (without trailing slash). */
export function buildSiteOrigin(): string {
  const configured = (import.meta.env.SITE ?? HOSTED_SITE_ORIGIN).trim().replace(/\/+$/, '');
  return configured || HOSTED_SITE_ORIGIN;
}

/** Resolve the build-time API origin (same origin as site when `PUBLIC_API_BASE_URL=""`). */
export function buildApiOrigin(): string {
  const siteOrigin = buildSiteOrigin();
  if (API_BASE_URL) return API_BASE_URL;
  return siteOrigin;
}

/**
 * Rewrite hosted `myntos.no` / `api.myntos.no` references in agent docs at
 * build time when targeting a self-hosted `PUBLIC_SITE_URL`.
 */
export function rewriteSelfHostDocUrls(text: string): string {
  const siteOrigin = buildSiteOrigin();
  if (siteOrigin === HOSTED_SITE_ORIGIN) return text;
  const apiOrigin = buildApiOrigin();
  return text
    .replaceAll(HOSTED_API_ORIGIN, apiOrigin)
    .replaceAll(HOSTED_SITE_ORIGIN, siteOrigin);
}

/** Resolve the live API origin in the browser (`API_BASE_URL` or same origin). */
export function runtimeApiOrigin(): string {
  if (API_BASE_URL) return API_BASE_URL;
  if (typeof window !== 'undefined' && window.location?.origin) {
    return window.location.origin.replace(/\/+$/, '');
  }
  return buildApiOrigin();
}

/** Human-readable hostname of the live API origin (for status/security banners). */
export function runtimeApiHost(): string {
  try {
    return new URL(runtimeApiOrigin()).host;
  } catch {
    return 'api.myntos.no';
  }
}
