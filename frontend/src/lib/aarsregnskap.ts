/**
 * Pure presentation and workflow helpers for `/aarsregnskap/`.
 *
 * Kept out of the page script so status copy, whole-krone formatting,
 * prior-year parsing, and signing preconditions are unit-tested without a DOM.
 */

import type {
  AarsregnskapFiling,
  AarsregnskapFilingStatus,
  AarsregnskapOverview,
  Company,
  FinancialYearStatus,
} from './api';
import { t } from './i18n';

const FILING_STATUS_LABELS: Record<AarsregnskapFilingStatus, string> = {
  klargjort: 'Klargjort i Altinn (ikke låst)',
  laast: 'Låst i Altinn, klar for signering',
  signert: 'Signert og sendt til Regnskapsregisteret',
  mottatt: 'Mottatt med kvittering',
  feilet: 'Feilet',
};

const DOC_TYPE_LABELS: Record<string, string> = {
  hovedskjema: 'Hovedskjema (XML)',
  underskjema: 'Selskapsregnskap (XML)',
  vedlegg_pdf: 'Vedlagt årsregnskap (PDF)',
  kvittering_pdf: 'Kvittering fra Altinn (PDF)',
  signatur_json: 'Signaturbevis (JSON)',
};

export function filingStatusLabel(status: AarsregnskapFilingStatus): string {
  return FILING_STATUS_LABELS[status] ?? status;
}

export function filingStatusTone(
  status: AarsregnskapFilingStatus,
): 'ok' | 'warn' | 'err' | 'neutral' {
  if (status === 'mottatt' || status === 'signert') return 'ok';
  if (status === 'laast' || status === 'klargjort') return 'warn';
  if (status === 'feilet') return 'err';
  return 'neutral';
}

export function documentTypeLabel(docType: string): string {
  return DOC_TYPE_LABELS[docType] ?? docType;
}

/** Format a whole NOK integer in Norwegian style (`125 000`, `-4 500`, or `-` for null). */
export function formatWholeKr(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '-';
  const sign = value < 0 ? '-' : '';
  const digits = Math.abs(Math.trunc(value)).toString();
  const grouped = digits.replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  return `${sign}${grouped}`;
}

/** Parse a Norwegian whole-krone input string (`"125 000"`, `"-4500"`, or `"−45 200"`) into an integer or null. */
export function parseWholeKrInput(raw: string): number | null {
  const cleaned = raw.replace(/[\s\u00a0\u202f]+/g, '').replace(/\u2212/g, '-').trim();
  if (!cleaned) return null;
  if (!/^[+-]?\d+$/.test(cleaned)) return null;
  const parsed = Number.parseInt(cleaned, 10);
  if (!Number.isSafeInteger(parsed)) return null;
  return parsed === 0 ? 0 : parsed;
}

/** Parse a year from `#2025`, falling back to `fallback`. */
export function yearFromHash(hash: string, fallback: number): number {
  const match = /^#?(\d{4})$/.exec(hash.trim());
  if (!match) return fallback;
  const yr = Number.parseInt(match[1], 10);
  return yr >= 1980 && yr <= 2100 ? yr : fallback;
}

/** Whether a filing is currently awaiting a board member's ID-porten signature. */
export function awaitingSignature(filing: Pick<AarsregnskapFiling, 'status'>): boolean {
  return filing.status === 'laast' || filing.status === 'klargjort';
}

/** True once an Altinn status poll has reached a final state (receipt received or failed/rejected). */
export function isAarsregnskapStatusFinal(status: string): boolean {
  return status === 'mottatt' || status === 'avvist' || status === 'feilet';
}

/**
 * Returns the latest signed årsregnskap filing to auto-poll for its Altinn
 * receipt PDF on load, or null when polling should not start automatically.
 */
export function aarsregnskapReceiptToAutoPoll<
  T extends Pick<AarsregnskapFiling, 'id' | 'status' | 'altinn_instance_id'>,
>(
  data: Pick<AarsregnskapOverview, 'submission_available' | 'id_porten_logged_in'> & {
    filings: readonly T[];
  },
  mayWrite: boolean,
): T | null {
  if (!mayWrite || !data.submission_available || !data.id_porten_logged_in) return null;
  const latest = data.filings[0];
  if (latest === undefined || latest.status !== 'signert' || !latest.altinn_instance_id) return null;
  return latest;
}

/**
 * Plain-language summary of which submission path is ready right now.
 *
 * Explains both the two-step systembruker + ID-porten flow and the direct
 * ID-porten flow without promising anything that is not configured.
 */
export function submissionReadinessText(
  data: Pick<
    AarsregnskapOverview,
    | 'submission_available'
    | 'systembruker_available'
    | 'systembruker_approved'
    | 'id_porten_available'
    | 'id_porten_logged_in'
    | 'blocked'
  >,
): string {
  if (!data.submission_available) {
    return 'Innsending til Brønnøysundregistrene er ikke satt opp i denne installasjonen ennå. Du kan fortsatt laste ned XML og PDF.';
  }
  if (data.blocked) {
    return 'Rett feilene øverst på siden før årsregnskapet kan sendes til Altinn.';
  }
  if (data.systembruker_approved && data.id_porten_logged_in) {
    return 'Altinn-systembruker og ID-porten er klare. Du kan klargjøre med systembruker eller sende og signere direkte med ID-porten.';
  }
  if (data.systembruker_approved) {
    return 'Altinn-systembruker er godkjent for klargjøring. Selve signeringen krever ID-porten fra styremedlem eller daglig leder.';
  }
  if (data.id_porten_logged_in) {
    return 'Du er logget inn med ID-porten og kan både klargjøre og signere årsregnskapet direkte i Altinn.';
  }
  if (data.id_porten_available) {
    return 'Du kan sende og signere årsregnskapet direkte med ID-porten (innlogging skjer automatisk underveis), eller koble til Altinn-systembruker under Innstillinger for å klargjøre først.';
  }
  return 'Verken Altinn-systembruker eller ID-porten er tilgjengelig i denne installasjonen.';
}

/** Format a list of board members into newline-separated `Navn, Rolle` text for editing. */
export function formatBoardMembersText(
  members: readonly { name: string; role: string }[],
): string {
  return members.map((m) => `${m.name}, ${m.role}`).join('\n');
}

/** Parse newline-separated `Navn, Rolle` lines into board member objects. */
export function parseBoardMembersText(raw: string): { name: string; role: string }[] {
  const out: { name: string; role: string }[] = [];
  for (const line of raw.split('\n')) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    const comma = trimmed.indexOf(',');
    if (comma === -1) {
      out.push({ name: trimmed, role: 'Styremedlem' });
    } else {
      const name = trimmed.slice(0, comma).trim();
      const role = trimmed.slice(comma + 1).trim() || 'Styremedlem';
      if (name) out.push({ name, role });
    }
  }
  return out;
}

export type AarsregnskapWorkspaceTab = 'oversikt' | 'selskap' | 'noter' | 'innsending';

export type AarsregnskapFindingAction =
  | { kind: 'link'; href: string; label: string }
  | { kind: 'tab'; tab: AarsregnskapWorkspaceTab; focusSelector?: string; label: string };

/** Pick the default financial year to open on `/aarsregnskap/`. */
export function computeDefaultAarsregnskapYear(
  activeCompany: Pick<Company, 'first_financial_year'>,
  years: readonly Pick<FinancialYearStatus, 'year'>[] | null,
  currentYear = new Date().getFullYear(),
): number {
  const previousYear = currentYear - 1;
  const availableYears = years ? years.map((fy) => fy.year).sort((a, b) => a - b) : [];
  const fySet = new Set(availableYears);

  if (fySet.has(previousYear)) return previousYear;

  const firstFy =
    activeCompany.first_financial_year ?? (availableYears.length > 0 ? availableYears[0]! : null);
  if (firstFy !== null && previousYear < firstFy) {
    if (fySet.has(currentYear)) return currentYear;
    if (availableYears.length > 0) return availableYears[0]!;
    return firstFy;
  }

  if (availableYears.length > 0) {
    if (fySet.has(currentYear)) return currentYear;
    return availableYears[availableYears.length - 1]!;
  }
  return previousYear;
}

/** Map an årsregnskap finding code to the link or workspace tab that fixes it. */
export function findingActionForAarsregnskap(
  code: string,
  year: number,
  yearMissing: boolean,
): AarsregnskapFindingAction | null {
  switch (code) {
    case 'organisasjonsform_ikke_stottet':
      return {
        kind: 'link',
        href: '/organisasjon/#selskap',
        label: t('Gå til selskapsopplysninger', 'Go to company details'),
      };
    case 'aar_ikke_avsluttet':
      return {
        kind: 'link',
        href: `/arsavslutning/#${year}`,
        label: t('Gå til årsavslutning', 'Go to year-end close'),
      };
    case 'balanse_stemmer_ikke':
      return {
        kind: 'link',
        href: `/regnskap/#${year}`,
        label: t('Åpne hovedbok og saldobalanse', 'Open ledger and trial balance'),
      };
    case 'tomt_regnskap':
      return yearMissing
        ? {
            kind: 'link',
            href: '/tidligere-program/',
            label: t('Importer fra tidligere program', 'Import from previous program'),
          }
        : {
            kind: 'link',
            href: '/bilag/',
            label: t('Registrer bilag', 'Record voucher'),
          };
    case 'mangler_fastsettelsedato':
      return {
        kind: 'tab',
        tab: 'selskap',
        focusSelector: '#d-approval-date',
        label: t('Fyll inn fastsettelsesdato', 'Fill in approval date'),
      };
    case 'fastsettelsedato_for_tidlig':
      return {
        kind: 'tab',
        tab: 'selskap',
        focusSelector: '#d-approval-date',
        label: t('Rett fastsettelsesdato', 'Fix approval date'),
      };
    case 'mangler_bekreftende_representant':
      return {
        kind: 'tab',
        tab: 'selskap',
        focusSelector: '#d-rep',
        label: t('Fyll inn representant', 'Fill in representative'),
      };
    case 'negativt_aarsverk':
      return {
        kind: 'tab',
        tab: 'noter',
        focusSelector: '#n-aarsverk',
        label: t('Rett årsverk i Noter', 'Fix FTEs in Notes'),
      };
    case 'mangler_fortsatt_drift_beskrivelse':
      return {
        kind: 'tab',
        tab: 'noter',
        focusSelector: '#n-usikker-tekst',
        label: t('Beskriv i Note 1', 'Describe in Note 1'),
      };
    case 'lav_aksjekapital':
      return {
        kind: 'link',
        href: '/aksjonaer/',
        label: t('Åpne aksjeeierbok', 'Open shareholder register'),
      };
    case 'revisjonsplikt_terskel':
    case 'revisjonsberetning_kreves':
      return {
        kind: 'tab',
        tab: 'selskap',
        focusSelector: '#d-no-audit',
        label: t('Kontroller revisjonsvalg', 'Check audit setting'),
      };
    case 'mangler_sammenligningstall':
      return {
        kind: 'tab',
        tab: 'oversikt',
        focusSelector: '#fetch-brreg-btn',
        label: t('Hent eller legg inn fjorårstall', 'Fetch or enter prior-year figures'),
      };
    case 'negativ_egenkapital':
      return {
        kind: 'tab',
        tab: 'noter',
        focusSelector: '#n-usikker-drift',
        label: t('Vurder fortsatt drift i Note 1', 'Review going concern in Note 1'),
      };
    default:
      return null;
  }
}

/**
 * Fail-closed check before resuming an ID-porten signing errand after redirect.
 * Requires write permission and submission availability in addition to filing state.
 */
export function canResumeAarsregnskapSign(
  filing: Pick<AarsregnskapFiling, 'status' | 'stale'> | undefined,
  overview: Pick<AarsregnskapOverview, 'submission_available' | 'id_porten_available'>,
  mayWrite: boolean,
  sjekkEndringer: unknown,
): boolean {
  if (!mayWrite || !overview.submission_available || !overview.id_porten_available) return false;
  if (filing === undefined || !awaitingSignature(filing)) return false;
  return !filing.stale || sjekkEndringer === false;
}

/** Fail-closed check before resuming an ID-porten status refresh errand after redirect. */
export function canResumeAarsregnskapStatus(
  filing: Pick<AarsregnskapFiling, 'status' | 'altinn_instance_id'> | undefined,
  overview: Pick<AarsregnskapOverview, 'submission_available' | 'id_porten_available'>,
  mayWrite: boolean,
): boolean {
  if (!mayWrite || !overview.submission_available || !overview.id_porten_available) return false;
  return (
    filing !== undefined &&
    typeof filing.altinn_instance_id === 'string' &&
    filing.altinn_instance_id.length > 0 &&
    filing.status !== 'mottatt'
  );
}

export type AarsregnskapPdfKind = 'aarsregnskap' | 'styreprotokoll' | 'generalforsamling';
export type AarsregnskapXmlPart = 'hovedskjema' | 'underskjema';

function assertSafePositiveInt(value: number, label: string): void {
  if (!Number.isSafeInteger(value) || value < 1) {
    throw new RangeError(`Invalid ${label}`);
  }
}

function assertSafeYear(year: number): void {
  if (!Number.isSafeInteger(year) || year < 1980 || year > 2100) {
    throw new RangeError('Invalid financial year');
  }
}

/** Relative API path for downloading an årsregnskap PDF through `requestBlob()`. */
export function aarsregnskapPdfPath(
  companyId: number,
  year: number,
  doc: AarsregnskapPdfKind,
): string {
  assertSafePositiveInt(companyId, 'companyId');
  assertSafeYear(year);
  return `/api/v1/companies/${companyId}/aarsregnskap/pdf?aar=${year}&dokument=${encodeURIComponent(doc)}`;
}

/** Relative API path for downloading RR-0002 / RR-0002-U XML through `requestBlob()`. */
export function aarsregnskapXmlPath(
  companyId: number,
  year: number,
  part: AarsregnskapXmlPart,
): string {
  assertSafePositiveInt(companyId, 'companyId');
  assertSafeYear(year);
  return `/api/v1/companies/${companyId}/aarsregnskap/xml?aar=${year}&del=${encodeURIComponent(part)}`;
}

/** Relative API path for downloading an archived filing document through `requestBlob()`. */
export function aarsregnskapDocumentPath(
  companyId: number,
  filingId: number,
  documentType: string,
): string {
  assertSafePositiveInt(companyId, 'companyId');
  assertSafePositiveInt(filingId, 'filingId');
  const trimmedType = documentType.trim();
  if (!trimmedType) throw new RangeError('Invalid documentType');
  return `/api/v1/companies/${companyId}/aarsregnskap/innsendinger/${filingId}/dokument?type=${encodeURIComponent(trimmedType)}`;
}

export function aarsregnskapPdfFilename(year: number, doc: AarsregnskapPdfKind): string {
  if (doc === 'styreprotokoll') return `styreprotokoll-${year}.pdf`;
  if (doc === 'generalforsamling') return `generalforsamlingsprotokoll-${year}.pdf`;
  return `aarsregnskap-${year}.pdf`;
}

export function aarsregnskapXmlFilename(year: number, part: AarsregnskapXmlPart): string {
  return part === 'hovedskjema'
    ? `aarsregnskap-${year}-hovedskjema.xml`
    : `aarsregnskap-${year}-selskapsregnskap.xml`;
}

export function aarsregnskapDocumentFilename(
  year: number,
  documentType: string,
  filename?: string | null,
): string {
  if (filename && filename.trim() !== '') return filename.trim();
  const safeType = documentType.replace(/[^A-Za-z0-9_-]+/g, '-') || 'dokument';
  const ext = documentType.endsWith('_pdf')
    ? 'pdf'
    : documentType.endsWith('_json')
      ? 'json'
      : 'xml';
  return `aarsregnskap-${year}-${safeType}.${ext}`;
}
