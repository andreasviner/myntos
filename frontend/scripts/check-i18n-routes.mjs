/**
 * Route-to-English-translation-bundle mapping shared by `scripts/check-i18n.mjs`.
 */

export const BUNDLE_NAMES = [
  'public_home_bundle',
  'public_product',
  'public_legal',
  'public_dpa',
  'public_security',
  'public_guides',
  'public_ocr',
  'public_voec',
  'public_llms',
  'public_ordbok',
  'public_kalkulator',
  'public_landing_geo',
  'public_compare',
  'auth_account',
  'company_admin',
  'bookkeeping',
  'invoicing_sales',
  'bank_finance',
  'tax_yearend',
  'payroll_hr',
  'ai_extended',
];

export function bundleForPath(pathname) {
  const path =
    !pathname || pathname === '/' ? '/' : pathname.endsWith('/') ? pathname : `${pathname}/`;
  if (path === '/about/' || /^\/google[0-9a-f]+\.html\/?$/.test(path)) return null;
  if (path === '/') return 'public_home_bundle';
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
    return 'public_product';
  }
  if (path === '/personvern/' || path === '/vilkar/' || path === '/ansvar/') return 'public_legal';
  if (path === '/databehandleravtale/') return 'public_dpa';
  if (path === '/status/' || path === '/sikkerhet/' || path === '/kvantesikkerhet/') {
    return 'public_security';
  }
  if (
    path === '/bankpriser/' ||
    path === '/selvhosting/' ||
    path === '/ki/selvhosting/' ||
    path.startsWith('/kom-i-gang/')
  ) {
    return 'public_guides';
  }
  if (path === '/kid-og-ocr/') return 'public_ocr';
  if (path === '/voec-og-importmva/') return 'public_voec';
  if (path === '/llms/') return 'public_llms';
  if (path.startsWith('/ordbok/')) return 'public_ordbok';
  if (path.startsWith('/kalkulator/')) return 'public_kalkulator';
  if (path === '/gratis-regnskapsprogram/' || path.startsWith('/regnskapsprogram/')) {
    return 'public_landing_geo';
  }
  if (path.startsWith('/sammenlign/')) return 'public_compare';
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
    return 'auth_account';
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
    return 'company_admin';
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
    return 'bookkeeping';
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
    return 'invoicing_sales';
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
    return 'bank_finance';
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
    return 'tax_yearend';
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
    return 'payroll_hr';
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
    return 'ai_extended';
  }
  return 'UNMAPPED';
}

