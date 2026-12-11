/**
 * Client-side sniffing and routing helpers for /tidligere-program/.
 *
 * The backend auto-detector (`POST /api/v1/companies/{id}/import/gjenkjenn`)
 * inspects ZIP central directories, Excel sheets, CSV columns, SIE4/GBAT10
 * headers, and PDF cover pages with full fidelity. This module provides instant
 * local classification for very large files (> 40 MB, e.g. 500 MB Fiken
 * complete exports) so the browser never uploads a huge archive twice just to
 * identify it, plus format override options and Norwegian labels.
 */

import type { ImportTargetRoute, LedgerFormatOverride } from './api';
import { PROGRAMS, programBySlug, programFromSoftware, type Program } from './programs';

export type UploadKind =
  /** XML whose document element is AuditFile, and who made it if the header says so early. */
  | { kind: 'saft'; software: string | null; softwareId?: string | null }
  /** A ZIP: a zipped SAF-T file, a regnskapsdump, a complete export, Tripletex CSV dump, or bilag archive. */
  | { kind: 'zip'; fikenExport: boolean; tripletexDump?: boolean; kronelDump?: boolean; myntosDump?: boolean }
  /** A PDF: Tripletex printout of vouchers with attachments. */
  | { kind: 'printout' }
  /** Nordic SIE4 accounting file (.se / .si starting with #FLAGGA). */
  | { kind: 'sie4'; software: string | null }
  /** Norwegian GBAT10 voucher batch file (starting with GBAT10;). */
  | { kind: 'gbat10' }
  /** Excel workbook (.xlsx): hovedbok, saldobalanse, contacts, or products. */
  | { kind: 'spreadsheet' }
  /** CSV / tabular text file: Tripletex CSV, hovedbok, saldobalanse, contacts, or products. */
  | { kind: 'csv'; tripletexCsv: boolean }
  | { kind: 'other-xml'; element: string; namespace: string }
  | { kind: 'unknown' };

export type UploadBox = 'saft' | 'printout';

export interface Placement {
  /** Where the file goes, or null when it goes nowhere on this page. */
  box: UploadBox | null;
  /** What to tell the person, when the file did not stay where they put it. */
  note: string | null;
  /** The program the file says made it, when that is not the one chosen. */
  program: Program | null;
}

/** Explicit export format override choices for «Flere valg» on /tidligere-program/. */
export const LEDGER_FORMAT_OPTIONS: readonly { value: LedgerFormatOverride; label: string }[] = [
  { value: 'auto', label: 'Automatisk gjenkjenning (anbefalt)' },
  { value: 'kronel_dump', label: 'Kronel regnskapsdump (ZIP)' },
  { value: 'myntos_dump', label: 'Myntos regnskapsdump (ZIP)' },
  { value: 'saft', label: 'SAF-T Financial (XML / ZIP)' },
  { value: 'tripletex_csv', label: 'Tripletex Årsregnskap (CSV / ZIP)' },
  { value: 'sie4', label: 'Nordisk SIE4 (.se / .si)' },
  { value: 'gbat10', label: 'Norsk GBAT10' },
  { value: 'journal_csv', label: 'Hovedbok / bilagsjournal (CSV)' },
  { value: 'journal_xlsx', label: 'Hovedbok / bilagsjournal (Excel .xlsx)' },
];

/** Short Norwegian badge label for a backend-detected target route. */
export function routeLabel(route: ImportTargetRoute): string {
  switch (route) {
    case 'ledger_import':
      return 'Regnskap';
    case 'printout_vedlegg':
      return 'Tripletex-vedlegg';
    case 'bilag_zip':
      return 'Bilagsarkiv';
    case 'saldobalanse':
      return 'Saldobalanse';
    case 'parties':
      return 'Kunder / leverandører';
    case 'products':
      return 'Produkter';
    case 'invoices_csv':
      return 'Salgsfakturaer';
    case 'expenses_csv':
      return 'Utgifter';
    case 'bank':
      return 'Bank (camt.053)';
    case 'ehf':
      return 'EHF-faktura';
    case 'mva':
      return 'Mva-melding';
    case 'amelding':
      return 'A-melding (A07)';
    case 'unsupported':
      return 'Ikke gjenkjent';
  }
}

/** As much of a file as is read locally: the SAF-T header and CSV/SIE4 headers fit inside. */
const HEAD_BYTES = 64 * 1024;

export async function classify(file: File): Promise<UploadKind> {
  const head = new Uint8Array(await file.slice(0, HEAD_BYTES).arrayBuffer());
  return classifyHead(file.name, head);
}

export function classifyHead(name: string, head: Uint8Array): UploadKind {
  if (startsWith(head, [0x25, 0x50, 0x44, 0x46])) return { kind: 'printout' };
  if (startsWith(head, [0x50, 0x4b, 0x03, 0x04])) {
    if (/\.(xlsx|xlsm|ods)$/i.test(name)) return { kind: 'spreadsheet' };
    const kronelDump = /^kronel[-_]dump/i.test(name);
    const myntosDump = /^myntos[-_]dump/i.test(name);
    return {
      kind: 'zip',
      fikenExport: /^fiken-komplett/i.test(name),
      tripletexDump: /[åa]rsregnskap.*20\d{2}/i.test(name),
      ...(kronelDump ? { kronelDump: true } : {}),
      ...(myntosDump ? { myntosDump: true } : {}),
    };
  }
  const text = decode(head);
  const element = documentElement(text);
  if (element !== null) {
    if (element.local !== 'AuditFile') {
      return { kind: 'other-xml', element: element.local, namespace: element.namespace };
    }
    return { kind: 'saft', software: softwareIn(text), softwareId: softwareIdIn(text) };
  }
  const firstLine = text
    .replace(/^\uFEFF/, '')
    .split(/\r?\n/)
    .map((line) => line.trim())
    .find((line) => line.length > 0);
  if (firstLine === undefined) return { kind: 'unknown' };

  if (firstLine.toUpperCase().startsWith('#FLAGGA')) {
    return { kind: 'sie4', software: sieProgramIn(text) };
  }
  if (/^"?GBAT10"?[;\t]/i.test(firstLine)) {
    return { kind: 'gbat10' };
  }
  if (/\.csv$/i.test(name) || ((firstLine.includes(';') || firstLine.includes(',')) && text.includes('\n'))) {
    const low = firstLine.toLowerCase();
    const tripletexCsv =
      low.includes('bilagsnummer') && low.includes('kontonummer') && (low.includes('bilagsår') || low.includes('bilagsar'));
    return { kind: 'csv', tripletexCsv };
  }
  return { kind: 'unknown' };
}

/** Where a file goes when classified locally without hitting the server detector. */
export function place(
  name: string,
  kind: UploadKind,
  droppedOn: UploadBox,
  chosen: Program | null,
): Placement {
  const differs = (program: Program | null): Program | null =>
    program !== null && program.slug !== chosen?.slug ? program : null;
  switch (kind.kind) {
    case 'saft':
    case 'zip':
    case 'sie4':
    case 'gbat10':
    case 'spreadsheet':
    case 'csv': {
      let program: Program | null = null;
      if (kind.kind === 'saft') {
        program = programFromSoftware(kind.software, kind.softwareId);
      } else if (kind.kind === 'sie4') {
        program = programFromSoftware(kind.software);
      } else if (kind.kind === 'zip') {
        if (kind.kronelDump) program = programBySlug('kronel');
        else if (kind.myntosDump) program = programBySlug('myntos-dump');
        else if (kind.fikenExport) program = programBySlug('fiken');
        else if (kind.tripletexDump) program = programBySlug('tripletex');
      } else if (kind.kind === 'csv' && kind.tripletexCsv) {
        program = programBySlug('tripletex');
      }
      return {
        box: 'saft',
        note:
          droppedOn === 'printout'
            ? `«${name}» er en regnskapsfil, ikke en utskrift av bilag. Den er lagt til regnskapsfilene over.`
            : null,
        program: differs(program),
      };
    }
    case 'printout': {
      const printer = chosen?.printout === true ? chosen : PRINTER;
      if (chosen !== null && !chosen.printout) {
        return {
          box: null,
          note:
            `«${name}» er en PDF. Myntos leser samlet bilagsutskrift (PDF) fra ${PRINTER.name}. ` +
            `Har du bilagsvedlegg fra ${chosen.name} som ZIP-arkiv, kan du slippe ZIP-en rett i feltet over.`,
          program: null,
        };
      }
      return {
        box: 'printout',
        note:
          droppedOn === 'saft'
            ? `«${name}» er en utskrift av bilag, ikke en regnskapsfil. Den er lagt i «Vedlegg fra ${printer.name}» under.`
            : null,
        program: differs(printer),
      };
    }
    case 'other-xml':
      return refused(otherXml(name, kind.element, kind.namespace));
    case 'unknown':
      return refused(
        droppedOn === 'printout'
          ? `«${name}» er ikke en PDF. Last opp utskriften av bilagene som PDF.`
          : `«${name}» ble ikke gjenkjent som SAF-T, Tripletex CSV, SIE4, GBAT10, Excel/CSV eller PDF-utskrift.`,
      );
  }
}

/** The one program Myntos reads a printout from: Tripletex. */
const PRINTER: Program = PROGRAMS.find((program) => program.printout) ?? PROGRAMS[0];

function refused(note: string): Placement {
  return { box: null, note, program: null };
}

function otherXml(name: string, element: string, namespace: string): string {
  if (element === 'Document' && namespace.includes('camt.05')) {
    return `«${name}» er en kontoutskrift fra banken (camt.053). Importer den under Bank.`;
  }
  if (element === 'Invoice' || element === 'CreditNote') {
    return `«${name}» er en EHF-faktura. Importer den under Innkommende.`;
  }
  return `«${name}» er en XML-fil, men ikke en SAF-T-fil.`;
}

function startsWith(head: Uint8Array, magic: number[]): boolean {
  return magic.every((byte, index) => head[index] === byte);
}

function decode(head: Uint8Array): string {
  if (head[0] === 0xff && head[1] === 0xfe) return new TextDecoder('utf-16le').decode(head);
  if (head[0] === 0xfe && head[1] === 0xff) return new TextDecoder('utf-16be').decode(head);
  return new TextDecoder('utf-8').decode(head);
}

/** The document element's local name and namespace, past the declaration and any comments. */
function documentElement(text: string): { local: string; namespace: string } | null {
  let rest = text.replace(/^\uFEFF/, '');
  for (;;) {
    rest = rest.trimStart();
    const skip = rest.startsWith('<?')
      ? rest.indexOf('?>') + 2
      : rest.startsWith('<!--')
        ? rest.indexOf('-->') + 3
        : rest.startsWith('<!')
          ? rest.indexOf('>') + 1
          : 0;
    if (skip === 0) break;
    if (skip < 3) return null;
    rest = rest.slice(skip);
  }
  const match = /^<(?:([A-Za-z_][\w.-]*):)?([A-Za-z_][\w.-]*)([^>]*)>/.exec(rest);
  if (match === null) return null;
  const [, prefix, local, attributes] = match;
  const attribute = prefix === undefined ? 'xmlns' : `xmlns:${prefix}`;
  const escaped = attribute.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const declared = new RegExp(`${escaped}\\s*=\\s*["']([^"']*)["']`).exec(attributes);
  return { local, namespace: declared?.[1] ?? '' };
}

/** SoftwareCompanyName from the SAF-T header, which comes before anything large. */
function softwareIn(text: string): string | null {
  const match = /<(?:[\w.-]+:)?SoftwareCompanyName>\s*([^<]*?)\s*</.exec(text);
  return match === null || match[1] === '' ? null : match[1];
}

/** SoftwareID from the SAF-T header (distinguishes Visma eAccounting, DNB, SB1, Uni). */
function softwareIdIn(text: string): string | null {
  const match = /<(?:[\w.-]+:)?SoftwareID>\s*([^<]*?)\s*</.exec(text);
  return match === null || match[1] === '' ? null : match[1];
}

/** #PROGRAM name from a SIE4 header. */
function sieProgramIn(text: string): string | null {
  const match = /^#PROGRAM\s+"([^"]+)"/im.exec(text) ?? /^#PROGRAM\s+(\S+)/im.exec(text);
  return match === null || match[1] === '' ? null : match[1];
}
