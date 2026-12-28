/**
 * «Dyp analyse» and «KI-revisor»: what the page says while one runs, how a
 * finished report is stamped, and how a review's findings are laid out.
 */

import type {
  AnalysisReport,
  AnalysisReportSummary,
  AnalysisRun,
  DismissedFinding,
  RevisorArea,
  RevisorFinding,
} from './api';
import { countText } from './analyse_figures';
import { currentLocale, t } from './i18n';
import { isKiLevel, KI_LEVEL_NAMES } from './kiinput';
import { displayNavLabel, findNavItemByHref } from './quicknav';

export type HelperKind = 'dyp' | 'revisor';

/** How often the page asks about a run a person just started and is waiting for. */
export const DEEP_POLL_MS = 1500;

export function kindLabel(kind: AnalysisReportSummary['type']): string {
  return kind === 'revisor' ? t('KI-revisor', 'AI auditor') : t('Dyp analyse', 'Deep analysis');
}

/** What the review is not. The API sends the same text on every finished review. */
export function auditorNote(): string {
  return t(
    'KI-revisor er et dataprogram, ikke en statsautorisert revisor. Dette er en gjennomgang til eget bruk, ikke revisjon eller bekreftelse etter revisorloven, og den kan ta feil.',
    'KI-revisor is software, not a state-authorised public auditor. This is a review for your own use, not an audit or confirmation under the Norwegian Auditors Act, and it can make mistakes.',
  );
}

/** What a link to another page says: the page's own name in the menu, when it has one. */
export function pageLinkText(page: string): string {
  const item = findNavItemByHref(page);
  if (item === undefined) return t('Åpne siden', 'Open the page');
  const name = displayNavLabel(item);
  return t(`Åpne ${name}`, `Open ${name}`);
}

/** On a printed review, where the page around it no longer explains what it is. */
export function auditorPrintNote(): string {
  return t(
    'Rapporten kan ikke brukes der det kreves en revisjonsberetning eller revisorbekreftelse.',
    "This report cannot be used where an auditor's report or auditor's confirmation is required.",
  );
}

/** «Laget 26. nov. med Smart». */
export function stampText(createdAt: string, level: string): string {
  const day = new Intl.DateTimeFormat(currentLocale(), {
    day: 'numeric',
    month: 'short',
    timeZone: 'Europe/Oslo',
  }).format(new Date(createdAt));
  const name = isKiLevel(level) ? KI_LEVEL_NAMES[level] : level;
  return t(`Laget ${day} med ${name}`, `Made ${day} with ${name}`);
}

/** «Laget før 14 nye bilag». */
export function staleText(newVouchers: number): string {
  const count = countText(newVouchers);
  return newVouchers === 1
    ? t('Laget før 1 nytt bilag', 'Made before 1 new voucher')
    : t(`Laget før ${count} nye bilag`, `Made before ${count} new vouchers`);
}

/** Why a run ended without what it was started for. */
export function runErrorText(
  status: AnalysisRun['status'] | null,
  code: string | null,
  kind: HelperKind | 'lesing',
): string {
  if (code === 'ki_turned_off') {
    return t('KI ble slått av underveis, så arbeidet stoppet.', 'AI was turned off along the way, so the work stopped.');
  }
  if (code === 'ki_unavailable') {
    return t(
      'KI-en svarte ikke akkurat nå. Prøv igjen om litt.',
      'The AI did not answer right now. Try again in a little while.',
    );
  }
  const names = {
    dyp: t('Analysen', 'The analysis'),
    revisor: t('Gjennomgangen', 'The review'),
    lesing: t('Lesingen', 'The reading'),
  };
  return status === 'cancelled'
    ? t(`${names[kind]} ble avbrutt.`, `${names[kind]} was cancelled.`)
    : t(`${names[kind]} ble ikke ferdig. Prøv igjen om litt.`, `${names[kind]} did not finish. Try again in a little while.`);
}

/**
 * Link to `/bilag/` filtered to a voucher number. Uses the voucher's leading
 * four-digit year when present (`2026-0042`), falling back to the year of a
 * date the voucher lies near, so `/bilag/` opens the right financial year.
 */
export function voucherHref(number: string, near?: string): string {
  const trimmed = number.trim();
  const year = /^(\d{4})-/.exec(trimmed) ?? /^(\d{4})/.exec(near ?? '');
  const params = new URLSearchParams();
  if (year?.[1] !== undefined) params.set('aar', year[1]);
  params.set('sok', trimmed);
  return `/bilag/?${params.toString()}`;
}

// --- A review's findings --------------------------------------------------------------

export interface DismissedView {
  kode: string;
  emne: string;
  tittel: string;
  merknad: string | null;
  bilag: string[];
}

export interface FindingGroup {
  /** Area code, or null on a report from before the areas / ungrouped findings. */
  areaCode?: string | null;
  /** The audit area, or the severity on a report from before the areas. */
  title: string;
  findings: RevisorFinding[];
}

export interface ReviewStep {
  /** Zero-based position in the walkthrough sequence. */
  index: number;
  areaCode: string;
  areaTitle: string;
  finding: RevisorFinding;
}

export interface AreaFindingBar {
  areaCode: string;
  areaTitle: string;
  important: number;
  lookAt: number;
  minor: number;
  totalOpen: number;
}

export interface ReviewOverview {
  totalAreas: number;
  totalChecks: number;
  areaCounts: {
    found: number;
    clean: number;
    notChecked: number;
    notRelevant: number;
  };
  importantCount: number;
  lookAtCount: number;
  minorCount: number;
  dismissedCount: number;
  /** Open finding counts per area, ordered the same way as the walkthrough. */
  bars: AreaFindingBar[];
}

export interface FindingAction {
  href: string;
  label: string;
  kind: 'voucher' | 'page';
}

export interface ReviewLayout {
  areas: AreaGroups;
  /** Open findings, the ones to act on. */
  groups: FindingGroup[];
  /** Findings that are probably nothing, folded. */
  minor: RevisorFinding[];
  dismissed: DismissedView[];
}

const SEVERITY_ORDER = ['viktig', 'se-pa', 'trolig-ok'];

/**
 * Exact Myntos page where a person can inspect or fix each KI-revisor check.
 * Keys match `myntos_ki.analyse.revisor.checks`; every href is an allowlisted
 * route from `quicknav.ts` so `pageLinkText` gives its real menu name.
 */
const CHECK_FIX_PAGE: Readonly<Record<string, string>> = {
  bilag_uten_dokument: '/bilag/',
  kjop_uten_dokument: '/leverandorfaktura/',
  dokument_avviker_fra_bokfort: '/bilag/',
  mottatt_ikke_bokfort: '/innkommende/',
  kundefordring_forfalt: '/faktura/',
  kundereskontro_avvik: '/faktura/',
  kunde_til_gode: '/faktura/',
  salg_feil_aar: '/faktura/',
  fakturanummer_hull: '/faktura/',
  faktura_sendt_sent: '/faktura/',
  mulig_dobbeltforing: '/bilag/',
  leverandorfaktura_samme_nummer: '/leverandorfaktura/',
  leverandorreskontro_avvik: '/leverandorfaktura/',
  leverandor_forfalt: '/leverandorfaktura/',
  leverandor_til_gode: '/leverandorfaktura/',
  hva_passer_ikke_konto: '/bilag/',
  mulig_privat: '/bilag/',
  negativ_bank: '/bank/',
  bank_avvik: '/bank/',
  bank_ikke_avstemt: '/bank/',
  banksaldo_ved_arsslutt: '/bank/',
  representasjon_med_fradrag: '/mva/',
  utenlandsk_tjeneste_uten_omvendt_mva: '/mva/',
  mva_avvik: '/mva/',
  mva_over_grensen: '/mva-registrering/',
  lonn_avvik_amelding: '/amelding/',
  trekk_og_aga_ikke_betalt: '/lonn/',
  skattekort_mangler: '/lonn/',
  kostnad_kan_vaere_driftsmiddel: '/anlegg/',
  avskrivning_mangler: '/anlegg/',
  varelager_uten_telling: '/lager/',
  varelager_avvik: '/lager/',
  varer_tell_forst: '/lager/',
  vare_over_innkjopspris: '/lager/',
  laan_til_eier: '/laan/',
  utbytte_over_fri_egenkapital: '/laan/',
  ingen_skattekostnad: '/skattemelding/',
  tidligere_aar_aapent: '/arsavslutning/',
  periodisering_ikke_fort: '/periodisering/',
  laan_avvik: '/laan/',
  egenkapital_lav: '/regnskap/',
  stor_endring: '/regnskap/',
  frist_passert: '/frister/',
  bokfort_for_sent: '/frister/',
};

const AREA_FIX_PAGE: Readonly<Record<string, string>> = {
  dokumentasjon: '/bilag/',
  salg: '/faktura/',
  kjop: '/leverandorfaktura/',
  bank: '/bank/',
  lonn: '/lonn/',
  mva: '/mva/',
  eiendeler: '/anlegg/',
  varelager: '/lager/',
  eiere: '/laan/',
  skatt: '/skattemelding/',
  arsavslutning: '/arsavslutning/',
  laan: '/laan/',
  fortsatt_drift: '/regnskap/',
  orden: '/frister/',
  utvikling: '/regnskap/',
};

/** Direct links to inspect and fix one finding: its single voucher first, then the relevant Myntos page. */
export function findingFixActions(finding: Pick<RevisorFinding, 'kode' | 'omrade' | 'bilag'>, near?: string): FindingAction[] {
  const actions: FindingAction[] = [];
  const seenHrefs = new Set<string>();

  if (finding.bilag.length === 1 && finding.bilag[0] !== undefined) {
    const number = finding.bilag[0].trim();
    if (number !== '') {
      const href = voucherHref(number, near);
      actions.push({
        href,
        label: t(`Åpne bilag ${number}`, `Open voucher ${number}`),
        kind: 'voucher',
      });
      seenHrefs.add('/bilag/');
    }
  }

  const page = CHECK_FIX_PAGE[finding.kode] ?? (finding.omrade != null ? AREA_FIX_PAGE[finding.omrade] : undefined);
  if (page !== undefined && !seenHrefs.has(page)) {
    actions.push({
      href: page,
      label: pageLinkText(page),
      kind: 'page',
    });
  }

  return actions;
}

export function severityLabel(severity: RevisorFinding['alvor']): string {
  if (severity === 'viktig') return t('Viktig', 'Important');
  return severity === 'se-pa' ? t('Se på', 'Have a look') : t('Trolig greit', 'Probably fine');
}

/** The areas of a review by what became of them, the ones to act on first. */
export interface AreaGroups {
  found: RevisorArea[];
  notChecked: RevisorArea[];
  clean: RevisorArea[];
  notRelevant: RevisorArea[];
}

/** An outcome this page does not know counts as not checked, never as fine. */
export function groupAreas(areas: RevisorArea[]): AreaGroups {
  const groups: AreaGroups = { found: [], notChecked: [], clean: [], notRelevant: [] };
  for (const area of areas) {
    if (area.status === 'funn') groups.found.push(area);
    else if (area.status === 'i_orden') groups.clean.push(area);
    else if (area.status === 'ikke_aktuelt') groups.notRelevant.push(area);
    else groups.notChecked.push(area);
  }
  return groups;
}

/** What became of a group of areas. Says what the checks saw, never that the accounts are right. */
export function areaGroupText(group: keyof AreaGroups, count: number): string {
  const areas = count === 1 ? t('1 område', '1 area') : t(`${count} områder`, `${count} areas`);
  switch (group) {
    case 'found':
      return t(`${areas} med noe å se på`, `${areas} with something to look at`);
    case 'notChecked':
      return count === 1 ? t(`${areas} er ikke kontrollert`, `${areas} was not checked`) : t(`${areas} er ikke kontrollert`, `${areas} were not checked`);
    case 'clean':
      return t(`${areas} uten avvik`, `${areas} with nothing found`);
    case 'notRelevant':
      return count === 1 ? t(`${areas} er ikke aktuelt`, `${areas} does not apply`) : t(`${areas} er ikke aktuelle`, `${areas} do not apply`);
  }
}

/** What several areas all say, so it can be said once. Null when they do not agree, or there is only one. */
export function sharedText(texts: Array<string | null | undefined>): string | null {
  const [first] = texts;
  return texts.length > 1 && first !== undefined && first !== '' && texts.every((text) => text === first) ? first : null;
}

/** Beside an area's name: how many things were found, or how many checks ran. */
export function areaCountText(area: RevisorArea): string {
  if (area.status === 'funn') {
    return area.funn === 1 ? t('1 ting å se på', '1 thing to look at') : t(`${area.funn} ting å se på`, `${area.funn} things to look at`);
  }
  if (area.status !== 'i_orden') return '';
  return area.kontroller === 1 ? t('1 kontroll', '1 check') : t(`${area.kontroller} kontroller`, `${area.kontroller} checks`);
}

/**
 * A review laid out: areas, then findings under their area, then what is
 * probably fine, then what a person has said is right. A report from before
 * the areas is grouped by severity instead. Findings dismissed before the
 * review ran are merged with the ones dismissed since, without doubles.
 */
export function layoutReview(
  report: Pick<AnalysisReport, 'funn' | 'avviste_funn' | 'omrader'>,
): ReviewLayout {
  const areas = report.omrader ?? [];
  const open = (report.funn ?? []).filter((finding) => !finding.avvist);
  const minor = open.filter((finding) => finding.alvor === 'trolig-ok');
  const main = open
    .filter((finding) => finding.alvor !== 'trolig-ok')
    .sort((a, b) => SEVERITY_ORDER.indexOf(a.alvor) - SEVERITY_ORDER.indexOf(b.alvor));

  const groups: FindingGroup[] = [];
  if (areas.length > 0) {
    for (const area of areas) {
      groups.push({ areaCode: area.kode, title: area.navn, findings: main.filter((finding) => finding.omrade === area.kode) });
    }
    const known = new Set(areas.map((area) => area.kode));
    groups.push({
      areaCode: 'annet',
      title: t('Annet', 'Other'),
      findings: main.filter((finding) => !known.has(finding.omrade ?? '')),
    });
  } else {
    for (const severity of ['viktig', 'se-pa'] as const) {
      groups.push({ areaCode: severity, title: severityLabel(severity), findings: main.filter((finding) => finding.alvor === severity) });
    }
  }

  const dismissed = new Map<string, DismissedView>();
  const add = (one: RevisorFinding | DismissedFinding, note: string | null): void => {
    const key = `${one.kode}\u0000${one.emne}`;
    if (dismissed.has(key)) return;
    dismissed.set(key, { kode: one.kode, emne: one.emne, tittel: one.tittel, merknad: note, bilag: one.bilag });
  };
  for (const finding of report.funn ?? []) if (finding.avvist) add(finding, finding.avvist_merknad);
  for (const finding of report.avviste_funn ?? []) add(finding, finding.merknad);

  return {
    areas: groupAreas(areas),
    groups: groups.filter((group) => group.findings.length > 0),
    minor,
    dismissed: [...dismissed.values()],
  };
}

/**
 * Order area groups for the point-by-point walkthrough: areas with `viktig`
 * findings come first (most important ones first), then areas with `se-pa`,
 * keeping the original area order on ties. That way the user handles the most
 * urgent issues first without bouncing back and forth between areas.
 */
function orderedGroups(groups: FindingGroup[]): FindingGroup[] {
  return [...groups]
    .map((group, order) => ({
      group,
      order,
      important: group.findings.filter((finding) => finding.alvor === 'viktig').length,
    }))
    .sort((a, b) => {
      if (a.important > 0 !== b.important > 0) return b.important - a.important;
      if (a.important !== b.important) return b.important - a.important;
      return a.order - b.order;
    })
    .map((entry) => entry.group);
}

/** Flat ordered steps for the point-by-point KI-revisor walkthrough. */
export function reviewSteps(layout: ReviewLayout): ReviewStep[] {
  const steps: ReviewStep[] = [];
  for (const group of orderedGroups(layout.groups)) {
    const areaCode = group.areaCode ?? group.title;
    for (const finding of group.findings) {
      steps.push({
        index: steps.length,
        areaCode,
        areaTitle: group.title,
        finding,
      });
    }
  }
  return steps;
}

/**
 * Factual counts for a KI-revisor report: open findings, areas, checks, and
 * per-area filter counts. Keeps all four area outcomes separate so unchecked
 * areas are never blended with areas that had no findings.
 */
export function reviewOverview(layout: ReviewLayout): ReviewOverview {
  const allAreas = [
    ...layout.areas.found,
    ...layout.areas.clean,
    ...layout.areas.notChecked,
    ...layout.areas.notRelevant,
  ];
  const minorByArea = new Map<string, number>();
  for (const finding of layout.minor) {
    const key = finding.omrade ?? 'annet';
    minorByArea.set(key, (minorByArea.get(key) ?? 0) + 1);
  }

  let importantCount = 0;
  let lookAtCount = 0;
  const bars: AreaFindingBar[] = [];
  for (const group of orderedGroups(layout.groups)) {
    const areaCode = group.areaCode ?? group.title;
    const important = group.findings.filter((finding) => finding.alvor === 'viktig').length;
    const lookAt = group.findings.length - important;
    importantCount += important;
    lookAtCount += lookAt;
    bars.push({
      areaCode,
      areaTitle: group.title,
      important,
      lookAt,
      minor: minorByArea.get(areaCode) ?? 0,
      totalOpen: group.findings.length,
    });
  }

  return {
    totalAreas: allAreas.length,
    totalChecks: allAreas.reduce((sum, item) => sum + item.kontroller, 0),
    areaCounts: {
      found: layout.areas.found.length,
      clean: layout.areas.clean.length,
      notChecked: layout.areas.notChecked.length,
      notRelevant: layout.areas.notRelevant.length,
    },
    importantCount,
    lookAtCount,
    minorCount: layout.minor.length,
    dismissedCount: layout.dismissed.length,
    bars,
  };
}

/** One quiet factual line under the KI-revisor summary (no decorative charts). */
export function reviewFactsText(overview: ReviewOverview): string {
  const parts: string[] = [];
  const openTotal = overview.importantCount + overview.lookAtCount;

  if (openTotal === 0) {
    parts.push(t('Ingen åpne punkter', 'No open points'));
  } else {
    const base =
      openTotal === 1
        ? t('1 punkt å se på', '1 point to look at')
        : t(`${countText(openTotal)} punkter å se på`, `${countText(openTotal)} points to look at`);
    if (overview.importantCount > 0) {
      const important =
        overview.importantCount === 1
          ? t('1 viktig', '1 important')
          : t(`${countText(overview.importantCount)} viktige`, `${countText(overview.importantCount)} important`);
      parts.push(`${base} (${important})`);
    } else {
      parts.push(base);
    }
  }

  if (overview.totalAreas > 0) {
    const areas =
      overview.totalAreas === 1
        ? t('1 område', '1 area')
        : t(`${countText(overview.totalAreas)} områder`, `${countText(overview.totalAreas)} areas`);
    if (overview.totalChecks > 0) {
      const checks =
        overview.totalChecks === 1
          ? t('1 kontroll', '1 check')
          : t(`${countText(overview.totalChecks)} kontroller`, `${countText(overview.totalChecks)} checks`);
      parts.push(`${areas} (${checks})`);
    } else {
      parts.push(areas);
    }
  }

  if (overview.areaCounts.notChecked > 0) {
    parts.push(
      t(
        `${countText(overview.areaCounts.notChecked)} ikke kontrollert`,
        `${countText(overview.areaCounts.notChecked)} not checked`,
      ),
    );
  }

  return parts.join(' · ');
}
