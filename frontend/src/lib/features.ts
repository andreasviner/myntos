/**
 * Runtime discovery of optional backend capabilities (``GET /api/v1/health``
 * and ``Session.features``).
 *
 * Public Myntos runs standalone without the private ``myntos-ki`` plugin; in
 * that mode the backend reports ``features: {}`` instead of ``{ ki: true }``.
 * Knowing this once per page load lets every page hide built-in KI chrome,
 * skip KI-only API calls (avoiding noisy 404s), and show self-hosted guidance
 * pointing to the core REST API and MCP server.
 *
 * A per-origin hint in ``sessionStorage`` lets BaseLayout's inline ``<head>``
 * script set ``html[data-ki="off"]`` before first paint on self-hosted
 * deployments while keeping hosted ``myntos.no`` flash-free on cold visits.
 */

import { getHealth } from './api';

export const FEATURES_EVENT = 'myntos:features';
const KI_HINT_KEY = 'myntos.features.ki';

let resolvedFeatures: Record<string, boolean> | null = null;
let healthPromise: Promise<Record<string, boolean>> | null = null;

function sessionStore(): Storage | null {
  try {
    return typeof window !== 'undefined' ? window.sessionStorage : null;
  } catch {
    return null;
  }
}

function readKiHint(): boolean | null {
  const raw = sessionStore()?.getItem(KI_HINT_KEY);
  if (raw === '0') return false;
  if (raw === '1') return true;
  return null;
}

function writeKiHint(available: boolean): void {
  try {
    sessionStore()?.setItem(KI_HINT_KEY, available ? '1' : '0');
  } catch {
    // Locked-down storage only costs one tick before the API answer arrives.
  }
}

/**
 * Apply feature flags reported by ``GET /api/v1/auth/me`` or ``GET /api/v1/health``.
 *
 * Updates ``html[data-ki]`` so CSS rules hide ``[data-ki-only]`` elements
 * immediately across the page without each widget polling the backend.
 */
export function applyFeatures(features: Record<string, boolean> | null | undefined): boolean {
  const normalized: Record<string, boolean> =
    features !== null && features !== undefined && typeof features === 'object' ? { ...features } : {};
  resolvedFeatures = normalized;
  const ki = normalized.ki === true;
  writeKiHint(ki);
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.ki = ki ? 'on' : 'off';
    document.dispatchEvent(new CustomEvent<Record<string, boolean>>(FEATURES_EVENT, { detail: normalized }));
  }
  return ki;
}

/**
 * Whether the connected backend has the built-in KI plugin installed.
 *
 * Defaults to ``true`` until the first backend answer or cached per-origin
 * hint says otherwise, so hosted ``myntos.no`` never flashes hidden chrome
 * while self-hosted instances stay ``false`` from the first response onward.
 */
export function isKiAvailable(): boolean {
  if (resolvedFeatures !== null) return resolvedFeatures.ki === true;
  if (typeof document !== 'undefined' && document.documentElement.dataset.ki === 'off') {
    return false;
  }
  const hint = readKiHint();
  if (hint !== null) return hint;
  return true;
}

/** True once either ``/auth/me`` or ``/health`` has confirmed the feature map in this page load. */
export function areFeaturesResolved(): boolean {
  return resolvedFeatures !== null;
}

/**
 * Fetch ``GET /api/v1/health`` once per page load and apply its feature flags.
 *
 * Safe to call from signed-out pages, ``/drift/``, or alongside ``loadSession()``.
 * Network errors keep the current state rather than throwing.
 */
export function loadFeatures(force = false): Promise<Record<string, boolean>> {
  if (!force && resolvedFeatures !== null) return Promise.resolve(resolvedFeatures);
  if (force || healthPromise === null) {
    healthPromise = getHealth()
      .then((res) => {
        applyFeatures(res.features);
        return res.features ?? {};
      })
      .catch(() => {
        // Keep whatever state we already know; never break page init over /health.
        healthPromise = null;
        return resolvedFeatures ?? {};
      });
  }
  return healthPromise;
}

/** Reset cached state (for unit tests only). */
export function resetFeaturesForTests(): void {
  resolvedFeatures = null;
  healthPromise = null;
  try {
    sessionStore()?.removeItem(KI_HINT_KEY);
  } catch {
    // Ignore.
  }
  if (typeof document !== 'undefined') {
    delete document.documentElement.dataset.ki;
  }
}
