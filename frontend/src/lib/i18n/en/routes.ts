/**
 * Dynamic per-route English bundle loader.
 *
 * Splits page-specific English translations into domain chunks so each page
 * downloads only the strings it actually renders (and Norwegian users download
 * zero English translation bytes).
 */

import type { TranslationBundle } from '../types';

function cleanPath(pathname: string): string {
  if (!pathname || pathname === '/') return '/';
  return pathname.endsWith('/') ? pathname : `${pathname}/`;
}

export async function loadRouteBundle(pathname: string): Promise<TranslationBundle | null> {
  const path = cleanPath(pathname);

  if (path === '/') {
    const mod = await import('./pages/public_home_bundle');
    return mod.default;
  }

  if (
    path === '/funksjoner/' ||
    path === '/priser/' ||
    path === '/betalte-tillegg/' ||
    path === '/planer/' ||
    path === '/ki/about/' ||
    path === '/datadeling/' ||
    path === '/tilbakemelding/' ||
    path === '/404/' ||
    path === '/404.html/'
  ) {
    const mod = await import('./pages/public_product');
    return mod.default;
  }

  if (path === '/personvern/' || path === '/vilkar/' || path === '/ansvar/') {
    const mod = await import('./pages/public_legal');
    return mod.default;
  }

  if (path === '/databehandleravtale/') {
    const mod = await import('./pages/public_dpa');
    return mod.default;
  }

  if (path === '/status/' || path === '/sikkerhet/' || path === '/kvantesikkerhet/') {
    const mod = await import('./pages/public_security');
    return mod.default;
  }

  if (
    path === '/bankpriser/' ||
    path === '/selvhosting/' ||
    path === '/ki/selvhosting/' ||
    path.startsWith('/kom-i-gang/')
  ) {
    const mod = await import('./pages/public_guides');
    return mod.default;
  }

  if (path === '/kid-og-ocr/') {
    const mod = await import('./pages/public_ocr');
    return mod.default;
  }

  if (path === '/voec-og-importmva/') {
    const mod = await import('./pages/public_voec');
    return mod.default;
  }

  if (path === '/llms/') {
    const mod = await import('./pages/public_llms');
    return mod.default;
  }

  if (path.startsWith('/ordbok/')) {
    const mod = await import('./pages/public_ordbok');
    return mod.default;
  }

  if (path.startsWith('/kalkulator/')) {
    const mod = await import('./pages/public_kalkulator');
    return mod.default;
  }

  if (path === '/gratis-regnskapsprogram/' || path.startsWith('/regnskapsprogram/')) {
    const mod = await import('./pages/public_landing_geo');
    return mod.default;
  }

  if (path.startsWith('/sammenlign/')) {
    const mod = await import('./pages/public_compare');
    return mod.default;
  }

  if (
    path === '/logg-inn/' ||
    path === '/registrer/' ||
    path === '/glemt-passord/' ||
    path === '/nytt-passord/' ||
    path === '/bekreft-epost/' ||
    path === '/bekreft-epostbytte/' ||
    path === '/frigjor-epost/' ||
    path === '/bytt-til-epost/' ||
    path === '/fullfor-registrering/' ||
    path === '/invitasjon/' ||
    path === '/konto/' ||
    path === '/oauth-godkjenn/'
  ) {
    const mod = await import('./pages/auth_account');
    return mod.default;
  }

  if (
    path === '/nytt-selskap/' ||
    path === '/organisasjon/' ||
    path === '/slett-selskap/' ||
    path === '/klienter/' ||
    path === '/byraa/' ||
    path === '/utvikler/' ||
    path === '/webhooks/' ||
    path === '/api/' ||
    path === '/drift/' ||
    path === '/godkjenning/' ||
    path === '/kontohjelp/'
  ) {
    const mod = await import('./pages/company_admin');
    return mod.default;
  }

  if (
    path === '/kontantstrom/' ||
    path === '/bilag/' ||
    path === '/dokumentarkiv/' ||
    path === '/manuelt-bilag/' ||
    path === '/regnskap/' ||
    path === '/kontoplan/' ||
    path === '/avdelinger/' ||
    path === '/perioder/' ||
    path === '/periodisering/' ||
    path === '/anlegg/' ||
    path === '/avstemming/' ||
    path === '/inngaende-balanse/' ||
    path === '/tidligere-program/'
  ) {
    const mod = await import('./pages/bookkeeping');
    return mod.default;
  }

  if (
    path === '/faktura/' ||
    path === '/tilbud/' ||
    path === '/massefakturering/' ||
    path === '/vis-dokument/' ||
    path === '/parter/' ||
    path === '/produkter/' ||
    path === '/innkommende/' ||
    path === '/leverandorfaktura/' ||
    path === '/attestering/' ||
    path === '/autopost/'
  ) {
    const mod = await import('./pages/invoicing_sales');
    return mod.default;
  }

  if (
    path === '/bank/' ||
    path === '/betalinger/' ||
    path === '/firmakort/' ||
    path === '/oppgjor/' ||
    path === '/budsjett/' ||
    path === '/likviditet/' ||
    path === '/laan/' ||
    path === '/verdipapirer/'
  ) {
    const mod = await import('./pages/bank_finance');
    return mod.default;
  }

  if (
    path === '/mva/' ||
    path === '/mva-registrering/' ||
    path === '/mva-justeringer/' ||
    path === '/toll-og-mva/' ||
    path === '/skattemelding/' ||
    path === '/arsavslutning/' ||
    path === '/aksjonaer/' ||
    path === '/aarsregnskap/' ||
    path === '/saft/' ||
    path === '/frister/' ||
    path === '/meldinger/' ||
    path === '/buskap/' ||
    path === '/private-uttak/'
  ) {
    const mod = await import('./pages/tax_yearend');
    return mod.default;
  }

  if (
    path === '/lonn/' ||
    path === '/amelding/' ||
    path === '/min-lonn/' ||
    path === '/reise/' ||
    path === '/timer/' ||
    path === '/timelister/' ||
    path === '/fravaer/' ||
    path === '/vaktplan/' ||
    path === '/hr/'
  ) {
    const mod = await import('./pages/payroll_hr');
    return mod.default;
  }

  if (
    path === '/analyse/' ||
    path === '/ki/' ||
    path === '/crm/' ||
    path === '/lager/' ||
    path === '/avtaler/' ||
    path === '/forening/' ||
    path === '/klimaregnskap/' ||
    path === '/konsern/' ||
    path === '/avvikling/'
  ) {
    const mod = await import('./pages/ai_extended');
    return mod.default;
  }

  return null;
}
