/**
 * The programs a person can say they are moving from on /tidligere-program/,
 * and which one the page picks before they say.
 *
 * Every program's books come over through the same atomic review and posting
 * flow (via SAF-T Financial, Tripletex Årsregnskap CSV dumps, Nordic SIE4,
 * Norwegian GBAT10, or Hovedbok CSV/Excel), so choosing a program only adds
 * tailored guidance: the export path for that program, its move guide link,
 * and for Tripletex the card for its PDF printout of vouchers with attachments.
 */

import type { DocumentImport, SaftImport } from './api';

export interface Program {
  /** In `?fra=`. A program with its own move guide shares the guide's slug. */
  slug: string;
  /** In the dropdown and in running text. */
  name: string;
  /** The move guide under /kom-i-gang/ that says where its exports are. */
  guide: string;
  /** Whether Myntos reads this program's printout of the vouchers with their attachments. */
  printout: boolean;
  /**
   * The program's own export with every year's SAF-T file (and documents) in
   * one ZIP, and its name, when there is one: the upload reads such a ZIP as
   * it is (backend `saft/intake.py`).
   */
  completeExport?: string;
  /** Whether the complete export is a portable regnskap-dump ZIP whose bilag PDFs/images attach straight onto vouchers. */
  isDump?: boolean;
  /**
   * Lower case tokens matched against SAF-T SoftwareCompanyName / SIE #PROGRAM
   * when the vendor name alone identifies the product. Left out where the
   * vendor name is shared across products (Visma, Unimicro).
   */
  software?: string;
  /**
   * Lower case tokens matched against SAF-T SoftwareID (and more specific
   * program strings) to distinguish products sharing a vendor platform.
   */
  softwareId?: readonly string[];
  /** Concise Norwegian hint listing supported export options for this program. */
  exportSummary: string;
}

/** The program for everything not in the list: its guide says how to find the file anywhere. */
export const OTHER = 'annet-program';

/** Alphabetical, so a name is found where it is looked for, and «Et annet program» last. */
export const PROGRAMS: readonly Program[] = [
  {
    slug: '24sevenoffice',
    name: '24SevenOffice / Finago',
    guide: OTHER,
    printout: false,
    software: '24sevenoffice',
    softwareId: ['finago', '24sevenoffice'],
    exportSummary: 'SAF-T (XML/ZIP), SIE4, hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).',
  },
  {
    slug: 'agro-okonomi',
    name: 'Agro Økonomi / Matrix / Centiga',
    guide: OTHER,
    printout: false,
    software: 'agro',
    softwareId: ['agro', 'matrix', 'centiga'],
    exportSummary: 'SAF-T (XML/ZIP), GBAT10, hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).',
  },
  {
    slug: 'conta',
    name: 'Conta',
    guide: 'conta',
    printout: false,
    software: 'conta',
    exportSummary:
      'SAF-T v1.30/v1.40 (ZIP/XML), hovedbok/saldobalanse (CSV/Excel), kontakt-/produktlister og bilagsarkiv (ZIP).',
  },
  {
    slug: 'dnb-regnskap',
    name: 'DNB Regnskap',
    guide: OTHER,
    printout: false,
    softwareId: ['dnb regnskap', 'dnb_regnskap'],
    exportSummary: 'SAF-T (ZIP/XML fra Importsentral), hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).',
  },
  {
    slug: 'duett',
    name: 'Duett',
    guide: OTHER,
    printout: false,
    software: 'duett',
    exportSummary: 'SAF-T (ZIP/XML), GBAT10, hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).',
  },
  {
    slug: 'fiken',
    name: 'Fiken',
    guide: 'fiken',
    printout: false,
    software: 'fiken',
    completeExport: 'fiken-komplett-….zip',
    exportSummary: 'Komplett eksport (ZIP med SAF-T og vedlegg), SAF-T per år, Excel-eksport og bilags-ZIP.',
  },
  {
    slug: 'fortnox',
    name: 'Fortnox / Bokio (SIE4)',
    guide: OTHER,
    printout: false,
    software: 'fortnox',
    softwareId: ['fortnox', 'bokio', 'björn lundén', 'bjorn lunden'],
    exportSummary: 'Nordisk SIE4 (.se/.si), hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).',
  },
  {
    slug: 'kronel',
    name: 'Kronel',
    guide: 'kronel',
    printout: false,
    completeExport: 'kronel-dump-….zip',
    isDump: true,
    software: 'kronel',
    softwareId: ['kronel'],
    exportSummary: 'Regnskapsdump (ZIP med PDF-er, bilder, fakturaer og regnskapsdata) eller SAF-T (ZIP/XML).',
  },
  {
    slug: 'luca-regnskap',
    name: 'Luca Regnskap',
    guide: OTHER,
    printout: false,
    software: 'luca',
    exportSummary: 'SAF-T (ZIP/XML), Excel-eksport (hovedbok/saldobalanse), lister og bilagsarkiv (ZIP).',
  },
  {
    slug: 'myntos-dump',
    name: 'Myntos (regnskapsdump)',
    guide: OTHER,
    printout: false,
    completeExport: 'myntos-dump-….zip',
    isDump: true,
    software: 'myntos',
    softwareId: ['myntos'],
    exportSummary: 'Myntos regnskapsdump (ZIP med PDF-er, bilder, fakturaer, produkter og regnskapsdata).',
  },
  {
    slug: 'poweroffice-go',
    name: 'PowerOffice Go',
    guide: 'poweroffice-go',
    printout: false,
    software: 'poweroffice',
    exportSummary: 'SAF-T (ZIP/XML), hovedbok/saldobalanse (Excel/CSV), kontakt-/produktlister og bilags-ZIP.',
  },
  {
    slug: 'quickbooks',
    name: 'QuickBooks',
    guide: OTHER,
    printout: false,
    software: 'quickbooks',
    exportSummary: 'General Ledger og Trial Balance (CSV/Excel), kunde-/leverandør- og produktlister.',
  },
  {
    slug: 'sparebank1-regnskap',
    name: 'SpareBank 1 Regnskap',
    guide: OTHER,
    printout: false,
    softwareId: ['sparebank 1', 'sparebank1', 'sb1 regnskap'],
    exportSummary: 'SAF-T (ZIP/XML fra Importsentral), hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).',
  },
  {
    slug: 'systima',
    name: 'Systima',
    guide: OTHER,
    printout: false,
    software: 'systima',
    exportSummary: 'SAF-T (ZIP/XML), GBAT10, hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).',
  },
  {
    slug: 'tripletex',
    name: 'Tripletex',
    guide: 'tripletex',
    printout: true,
    software: 'tripletex',
    exportSummary:
      'SAF-T (ZIP/XML), Årsregnskap CSV-eksport (ZIP eller løse CSV-er), bilagsutskrift (PDF), GBAT10 og lister.',
  },
  {
    slug: 'uni-economy',
    name: 'Uni Economy (Unimicro)',
    guide: OTHER,
    printout: false,
    softwareId: ['uni economy', 'uni v3', 'soft rig'],
    exportSummary: 'SAF-T (ZIP/XML fra Importsentral), hovedbok/saldobalanse (Excel/CSV) og bilagsarkiv (ZIP).',
  },
  {
    slug: 'visma-business',
    name: 'Visma Business / Global / .net / Mamut',
    guide: OTHER,
    printout: false,
    softwareId: ['visma business', 'visma global', 'visma.net', 'vismanet', 'mamut'],
    exportSummary: 'SAF-T (XML/ZIP), GBAT10, SIE4, hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).',
  },
  {
    slug: 'visma-eaccounting',
    name: 'Visma eAccounting (Spiris)',
    guide: OTHER,
    printout: false,
    completeExport: 'Eksport av firma og regnskapsdata (.zip)',
    softwareId: ['eaccounting', 'spiris'],
    exportSummary: 'Komplett firmaeksport (ZIP med SAF-T og vedlegg), SAF-T per år, SIE4 (.se) og Excel/CSV.',
  },
  {
    slug: 'xero',
    name: 'Xero',
    guide: OTHER,
    printout: false,
    software: 'xero',
    exportSummary: 'Account Transactions og Trial Balance (CSV/Excel), kontakter (Contacts) og produkter (Items).',
  },
  {
    slug: 'xledger',
    name: 'Xledger',
    guide: OTHER,
    printout: false,
    software: 'xledger',
    exportSummary: 'SAF-T (XML/ZIP), hovedbok/saldobalanse (Excel/CSV), lister og bilagsarkiv (ZIP).',
  },
  {
    slug: OTHER,
    name: 'Et annet program',
    guide: OTHER,
    printout: false,
    exportSummary: 'SAF-T (XML/ZIP), SIE4 (.se/.si), GBAT10, hovedbok/saldobalanse (CSV/Excel), lister og bilags-ZIP.',
  },
];

const BY_SLUG = new Map(PROGRAMS.map((program) => [program.slug, program]));

export function programBySlug(slug: string | null | undefined): Program | null {
  return (slug && BY_SLUG.get(slug)) || null;
}

/**
 * The program an export says made it, from SoftwareCompanyName and/or SoftwareID.
 * Checks product-specific `softwareId` tokens first so «Visma Software AS» +
 * «Visma eAccounting» resolves cleanly while ambiguous «Visma Software AS» alone
 * stays null.
 */
export function programFromSoftware(
  software: string | null,
  softwareId?: string | null,
): Program | null {
  const combined = `${softwareId ?? ''} ${software ?? ''}`.trim().toLowerCase();
  if (!combined) return null;
  for (const program of PROGRAMS) {
    if (program.softwareId?.some((token) => combined.includes(token))) return program;
  }
  if (software === null) return null;
  const name = software.toLowerCase();
  return PROGRAMS.find((program) => program.software !== undefined && name.includes(program.software)) ?? null;
}

/**
 * The program the page starts with, before the person chooses.
 */
export function initialProgram(options: {
  requested: string | null;
  printouts: DocumentImport[];
  imports: SaftImport[];
}): Program | null {
  const requested = programBySlug(options.requested);
  if (requested !== null) return requested;
  if (options.printouts.length > 0) return PROGRAMS.find((program) => program.printout) ?? null;
  for (const job of options.imports) {
    const program = programFromImport(job);
    if (program !== null) return program;
  }
  return null;
}

/** The program an import's files say made them, once they are read. */
export function programFromImport(job: SaftImport): Program | null {
  if (job.purpose !== 'import') return null;
  const review = job.result ?? (job.review?.kind === 'import' ? job.review : null);
  for (const year of review?.years ?? []) {
    const program = programFromSoftware(year.software, year.software_id);
    if (program !== null) return program;
  }
  return null;
}

/** Said when the page changed the choice because the files named another program. */
export function switchedNote(program: Program): string {
  return `Filene er fra ${program.name}, så ${program.name} er valgt som programmet du kommer fra.`;
}

/**
 * The line under the upload for a program whose complete export the upload
 * reads as it is, or null.
 */
export function exportNote(program: Program | null): string | null {
  if (program?.completeExport === undefined) return null;
  if (program.isDump) {
    return (
      `Fra ${program.name} kan du laste opp regnskapsdumpen (${program.completeExport}) slik den er, ` +
      'helt uten SAF-T. Myntos leser kontoplan, parter, produkter og bilag, legger bilagsbilder og ' +
      'PDF-er rett på hvert bilag, og tar vare på fakturaer og resten av arkivet.'
    );
  }
  return (
    `Fra ${program.name} kan du laste opp den komplette eksporten (${program.completeExport}) ` +
    'slik den er. Myntos tar ut SAF-T-filen for hvert år, og når du fører, tar Myntos vare på ' +
    'kvitteringene, fakturaene og resten av filene i den, med mappen de lå i.'
  );
}

/** Whether the Tripletex printout card is shown on the page. */
export function showsPrintouts(program: Program | null): boolean {
  return program?.printout === true;
}

/** The program in running text: «Fiken», or «det gamle programmet» for the rest. */
function called(program: Program): string {
  return program.slug === OTHER ? 'det gamle programmet' : program.name;
}

/** The link to the move guide, which says where the exports are. */
export function guideLink(program: Program): { href: string; text: string } {
  const text =
    program.guide === OTHER
      ? `Slik finner du eksportfilene i ${called(program)}`
      : `Slik tar du filene ut av ${program.name}`;
  return { href: `/kom-i-gang/${program.guide}/`, text };
}

/** What becomes of the documents behind the vouchers and what exports work for this program. */
export function documentsNote(program: Program): string {
  if (program.printout) {
    return (
      'Myntos leser både SAF-T og Tripletex Årsregnskap (ZIP/CSV). ' +
      'Kvitteringene og fakturaene bak bilagene henter du fra utskriften av bilagene i ' +
      `${program.name}, i kortet «Vedlegg fra ${program.name}» under, eller som bilags-ZIP.`
    );
  }
  if (program.isDump) {
    return (
      `Regnskapsdumpen fra ${program.name} inneholder både bilag, kontoplan, parter, produkter og ` +
      'alle PDF-er og bilder. Myntos kobler bilagsvedleggene rett på hvert bilag automatisk og ' +
      'tar vare på resten av arkivet.'
    );
  }
  if (program.completeExport !== undefined) {
    return (
      'Kvitteringene og fakturaene bak bilagene er med i den komplette eksporten fra ' +
      `${program.name}. Laster du opp den, tar Myntos vare på dem med mappen de lå i. ` +
      'Du kan også slippe et separat bilagsarkiv (ZIP) rett på siden.'
    );
  }
  return (
    `Støttede eksporter for ${called(program)}: ${program.exportSummary} ` +
    'Har du et bilagsarkiv (ZIP med PDF/bilder), kan du slippe det rett i opplastingsfeltet.'
  );
}
