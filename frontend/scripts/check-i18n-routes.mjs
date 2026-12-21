/**
 * Route-to-English-translation-bundle mapping shared by `scripts/check-i18n.mjs`.
 */

export function bundleForPath(pathname) {
  const path =
    !pathname || pathname === '/' ? '/' : pathname.endsWith('/') ? pathname : `${pathname}/`;
  if (path === '/about/' || /^\/google[0-9a-f]+\.html\/?$/.test(path)) return null;
  if (
    path === '/' ||
    path === '/funksjoner/' ||
    path === '/gratis-regnskapsprogram/' ||
    path === '/priser/' ||
    path === '/betalte-tillegg/' ||
    path === '/planer/' ||
    path === '/bankpriser/' ||
    path === '/kid-og-ocr/' ||
    path === '/voec-og-importmva/' ||
    path === '/ki/about/' ||
    path === '/ki/selvhosting/' ||
    path === '/llms/' ||
    path === '/selvhosting/' ||
    path === '/datadeling/' ||
    path === '/personvern/' ||
    path === '/databehandleravtale/' ||
    path === '/sikkerhet/' ||
    path === '/kvantesikkerhet/' ||
    path === '/status/' ||
    path === '/vilkar/' ||
    path === '/ansvar/' ||
    path === '/tilbakemelding/' ||
    path === '/404/' ||
    path === '/404.html/' ||
    path.startsWith('/kalkulator/') ||
    path.startsWith('/kom-i-gang/') ||
    path.startsWith('/ordbok/') ||
    path.startsWith('/regnskapsprogram/') ||
    path.startsWith('/sammenlign/')
  ) {
    return 'public';
  }
  if (
    path === '/logg-inn/' ||
    path === '/registrer/' ||
    path === '/glemt-passord/' ||
    path === '/nytt-passord/' ||
    path === '/bekreft-epost/' ||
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

