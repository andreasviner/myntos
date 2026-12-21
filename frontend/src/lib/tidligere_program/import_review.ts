/**
 * Server-side import state renderers for `/tidligere-program/`.
 *
 * Extracted from `tidligere-program.astro` to keep the page script modular
 * and pair the pre-posting review cleanly with `account_mapping.ts`.
 */

import type {
  Company,
  SaftAccountMappingUpdateItem,
  SaftArchive,
  SaftImport,
  SaftImportFinding,
  SaftMoveReview,
} from '../api';
import { isoDate, orgnummer } from '../format';
import {
  archiveLine,
  documentsIn,
  keepingDocuments,
  postLabel,
  postedSummary,
  skipReason,
  summary,
  yearsToClose,
} from '../saftimport';
import { canInCompany } from '../session';
import {
  importedBankAccounts,
  renderAccountMappingSection,
  splitBankCandidates,
} from './account_mapping';
import { startYearNote } from './start_year';
import { renderVatTerms } from './vat_terms';

const MONTHS = [
  'jan',
  'feb',
  'mar',
  'apr',
  'mai',
  'jun',
  'jul',
  'aug',
  'sep',
  'okt',
  'nov',
  'des',
];

export interface RenderReviewOptions {
  company: Company;
  job: SaftImport;
  review: SaftMoveReview;
  onPost: (job: SaftImport) => void;
  onDiscard: (job: SaftImport) => void;
  onSaveMappings: (job: SaftImport, mappings: SaftAccountMappingUpdateItem[]) => Promise<void>;
}

export interface RenderPostedOptions {
  company: Company;
  job: SaftImport;
  result: SaftMoveReview;
  onPost: (job: SaftImport) => void;
}

function node<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const made = document.createElement(tag);
  if (text !== undefined) made.textContent = text;
  if (className !== undefined) made.className = className;
  return made;
}

function link(href: string, text: string, className = 'btn btn-ghost'): HTMLAnchorElement {
  const made = node('a', text, className);
  made.href = href;
  return made;
}

function button(text: string, className: string, onClick: () => void): HTMLButtonElement {
  const made = node('button', text, className);
  made.type = 'button';
  made.addEventListener('click', onClick);
  return made;
}

function tag(text: string, tone?: 'accent' | 'gold'): HTMLSpanElement {
  const made = node('span', text, 'tag');
  if (tone !== undefined) made.dataset.tone = tone;
  return made;
}

function findingItem(finding: SaftImportFinding): HTMLLIElement {
  const item = node('li');
  if (finding.year !== null) item.append(node('span', String(finding.year), 'year-tag'));
  item.append(document.createTextNode(finding.message));
  return item;
}

/** Errors stay visible; notes fold into a `<details>` so the review stays scannable. */
export function findings(target: HTMLElement, all: SaftImportFinding[]): void {
  const errors = all.filter((f) => f.severity === 'feil');
  const notes = all.filter((f) => f.severity === 'merknad');
  if (errors.length > 0) {
    const list = node('ul', undefined, 'findings errors');
    list.append(...errors.map(findingItem));
    target.append(list);
  }
  if (notes.length > 0) {
    const details = node('details', undefined, 'notes');
    details.append(
      node('summary', `${notes.length} ${notes.length === 1 ? 'merknad' : 'merknader'} å lese`),
    );
    const list = node('ul', undefined, 'findings');
    list.append(...notes.map(findingItem));
    details.append(list);
    target.append(details);
  }
}

/** Count tile with a scrollable, filterable `<details>` list for added entities. */
export function addTile(
  count: number,
  what: string,
  rows: [string, string][],
): HTMLDetailsElement | null {
  if (count === 0) return null;
  const details = node('details');
  const head = node('summary');
  head.append(node('span', count.toLocaleString('nb-NO'), 'count'), node('span', what, 'what'));
  details.append(head);
  const list = node('ul');
  const items = rows.map(([main, sub]) => {
    const item = node('li');
    item.append(node('span', main), node('span', sub, 'sub'));
    return item;
  });
  list.append(...items);
  if (rows.length > 12) {
    const filter = node('input', undefined, 'filter');
    filter.type = 'search';
    filter.placeholder = 'Søk i listen';
    filter.setAttribute('aria-label', `Søk i ${what}`);
    filter.addEventListener('input', () => {
      const wanted = filter.value.trim().toLowerCase();
      items.forEach((item, index) => {
        item.hidden = wanted !== '' && !rows[index]!.join(' ').toLowerCase().includes(wanted);
      });
    });
    details.append(filter);
  }
  details.append(list);
  return details;
}

export function renderWorking(importBody: HTMLElement, job: SaftImport): void {
  const posting = job.status === 'posting';
  const documents = keepingDocuments(job);
  importBody.append(
    node(
      'h2',
      documents
        ? 'Myntos tar vare på dokumentene'
        : posting
          ? 'Myntos fører regnskapet'
          : 'Myntos leser filene',
      'card-title',
    ),
  );
  importBody.append(node('p', job.step ?? 'Venter …', 'card-hint'));
  const progress = node('div', undefined, 'progress');
  const bar = node('div', undefined, 'bar');
  const fill = node('span');
  // Files are read one at a time and export documents are archived one at a
  // time; posting the books is a single atomic transaction with no substeps.
  const known = (!posting || documents) && job.total > 0;
  bar.dataset.indeterminate = String(!known);
  if (known) fill.style.width = `${Math.max(8, Math.round((job.done / job.total) * 100))}%`;
  bar.append(fill);
  progress.append(bar);
  importBody.append(progress);
  const note = node(
    'p',
    'Arbeidet skjer hos Myntos, ikke i nettleseren. Du kan lukke siden eller gjøre noe annet ' +
      'imens: når du kommer tilbake, står resultatet her.',
    'working-note',
  );
  importBody.append(note);
}

export function renderFailed(
  importBody: HTMLElement,
  job: SaftImport,
  onDiscard: (job: SaftImport) => void,
): void {
  importBody.append(node('h2', 'Filene kunne ikke leses', 'card-title'));
  importBody.append(
    node('p', 'Ingenting er ført. Rett det meldingen sier, og last opp på nytt over.', 'card-hint'),
  );
  const status = node('p', job.error ?? 'Ukjent feil.', 'status');
  status.dataset.tone = 'error';
  importBody.append(status);
  const actions = node('div', undefined, 'links');
  actions.append(button('Forkast', 'btn btn-ghost', () => onDiscard(job)));
  importBody.append(actions);
}

function yearsTable(review: SaftMoveReview): HTMLDivElement {
  const wrap = node('div', undefined, 'table-scroll');
  const table = node('table', undefined, 'years');
  const head = node('tr');
  for (const [text, numeric] of [
    ['År', false],
    ['Periode', false],
    ['Bilag', true],
    ['Måneder', false],
    ['', false],
  ] as const) {
    head.append(node('th', text, numeric ? 'num' : undefined));
  }
  const thead = node('thead');
  thead.append(head);
  const body = node('tbody');
  for (const year of review.years) {
    const row = node('tr');
    const status = node('td');
    if (year.opened) status.append(tag('Nytt år i Myntos', 'accent'), document.createTextNode(' '));
    if (!year.complete) status.append(tag('Ikke ferdig', 'gold'), document.createTextNode(' '));
    if (year.already_imported > 0) status.append(tag(`${year.already_imported} hentet før`));
    row.append(
      node('td', String(year.year)),
      node('td', `${isoDate(year.start_date)} – ${isoDate(year.through)}`),
      node('td', year.vouchers.toLocaleString('nb-NO'), 'num'),
      node('td', year.months.map((m) => MONTHS[m.month - 1]).join(' ')),
      status,
    );
    body.append(row);
  }
  table.append(thead, body);
  wrap.append(table);
  return wrap;
}

function openingLine(review: SaftMoveReview): HTMLParagraphElement | null {
  const opening = review.opening;
  if (opening === null) return null;
  const text =
    opening.action === 'none'
      ? `Filen for ${opening.year} har ingen saldoer per 1. januar, så regnskapet starter på null` +
        (opening.replaces !== null
          ? `. Inngående balanse for ${opening.replaces_year} (bilag ${opening.replaces}) reverseres.`
          : '.')
      : opening.action === 'keep'
        ? `Inngående balanse per 1. januar ${opening.year} er ført fra før og blir stående.`
        : opening.action === 'replace'
          ? `Inngående balanse føres per 1. januar ${opening.year} fra filen for ${opening.year}, ` +
            `${opening.lines} linjer. Den som er ført for ${opening.replaces_year} (bilag ` +
            `${opening.replaces}), reverseres.`
          : `Inngående balanse føres per 1. januar ${opening.year} fra filen for ${opening.year}, ` +
            `${opening.lines} linjer.`;
  return node('p', text);
}

/** Documents in a complete export archive: counts, folders, and skipped files. */
function archivesSection(archives: SaftArchive[]): HTMLElement[] {
  if (archives.length === 0) return [];
  const parts: HTMLElement[] = [node('h3', 'Dokumentene i eksporten')];
  const hasDump = archives.some((a) => Boolean(a.dump_source));
  for (const archive of archives) {
    parts.push(node('p', archiveLine(archive)));
    const tiles = [
      addTile(
        archive.voucher_attachments ?? 0,
        'bilagsvedlegg legges rett på bilagene',
        [['PDF-er og kvitteringsbilder', 'Kobles automatisk til hvert bilag']],
      ),
      addTile(
        archive.products_count ?? 0,
        'produkter i dumpen',
        [['Produktregister', 'Nye produkter legges til automatisk']],
      ),
      addTile(
        archive.documents,
        'dokumenter tas vare på',
        archive.folders.map((folder) => [
          folder.name === '' ? 'Øverst i eksporten' : folder.name,
          `${folder.documents.toLocaleString('nb-NO')} ${folder.documents === 1 ? 'dokument' : 'dokumenter'}`,
        ]),
      ),
      addTile(
        archive.skipped_count,
        archive.skipped_count === 1 ? 'fil tas ikke vare på' : 'filer tas ikke vare på',
        archive.skipped.map((file) => [file.path, skipReason(file.reason)]),
      ),
    ].filter((tile): tile is HTMLDetailsElement => tile !== null);
    if (tiles.length > 0) {
      const adds = node('div', undefined, 'adds');
      adds.append(...tiles);
      parts.push(adds);
    }
  }
  parts.push(
    node(
      'p',
      hasDump
        ? 'Bilagsvedleggene (PDF og bilder) kobles automatisk rett på hvert bilag i bilagsarkivet. ' +
          'Øvrige dokumenter som fakturaer, rapporter og vedlegg tas vare på under «Dokumenter fra eksporten» på denne siden.'
        : 'Dokumentene legges ikke på bilagene, fordi eksporten ikke sier hvilket bilag hvert av dem ' +
          'hører til. De tas vare på med mappen de lå i, og du finner dem under «Dokumenter fra ' +
          'eksporten» på denne siden.',
      'card-hint',
    ),
  );
  return parts;
}

export function renderReview(importBody: HTMLElement, options: RenderReviewOptions): void {
  const { company, job, review, onPost, onDiscard, onSaveMappings } = options;
  importBody.append(node('h2', 'Dette blir ført', 'card-title'));
  if (job.error !== null) {
    const status = node('p', job.error, 'status');
    status.dataset.tone = 'error';
    importBody.append(status);
  }
  importBody.append(node('p', summary(review)));
  const startNote = startYearNote(job.fra_aar);
  if (startNote !== null) importBody.append(node('p', startNote, 'card-hint'));
  importBody.append(yearsTable(review));
  const opening = openingLine(review);
  if (opening !== null) importBody.append(opening);

  const hasBankCollisions = splitBankCandidates(review.source_accounts ?? []).length > 0;
  const mappingHost = node('div');
  if (hasBankCollisions) importBody.append(mappingHost);

  const adds = node('div', undefined, 'adds');
  const tiles = [
    addTile(
      review.accounts_to_add.length,
      'kontoer legges til i kontoplanen',
      review.accounts_to_add.map((add) => [
        `${add.number} ${add.description}`,
        add.source_accounts.join(', '),
      ]),
    ),
    addTile(
      review.parties_to_add.length,
      'kunder og leverandører legges til',
      review.parties_to_add.map((add) => [
        add.name,
        `${add.party_type === 'kunde' ? 'kunde' : 'leverandør'}${add.orgnr ? `, ${orgnummer(add.orgnr)}` : ''}`,
      ]),
    ),
    addTile(
      review.dimensions_to_add.length,
      'avdelinger og produkter legges til',
      review.dimensions_to_add.map((add) => [
        `${add.value} ${add.description}`,
        add.dimension_description,
      ]),
    ),
  ].filter((tile): tile is HTMLDetailsElement => tile !== null);
  if (tiles.length > 0) {
    importBody.append(node('h3', 'Legges til i Myntos'));
    adds.append(...tiles);
    importBody.append(adds);
  }

  // Single-bank imports keep the above-the-fold review identical and place the
  // collapsed-by-default account disclosures quietly below «Legges til i Myntos».
  if (!hasBankCollisions) importBody.append(mappingHost);

  importBody.append(...archivesSection(review.archives));
  findings(importBody, review.findings);

  const confirm = node('div', undefined, 'confirm');
  if (review.postable) {
    confirm.append(
      node(
        'p',
        'Alt føres samlet, og bilagene kan ikke endres etterpå. Rettelser gjøres i det gamle ' +
          'programmet.',
        'card-hint',
      ),
    );
  } else if (documentsIn(review) > 0) {
    confirm.append(
      node(
        'p',
        'Bilagene er hentet fra før, så bare dokumentene tas vare på. Det som tas vare på, kan ' +
          'ikke slettes: bokføringsloven krever at dokumentasjonen oppbevares i fem år etter ' +
          'regnskapsåret.',
        'card-hint',
      ),
    );
  }

  const unsavedHint = node(
    'p',
    'Lagre endringer i kontokoblingen før du fører regnskapet.',
    'card-hint map-unsaved-hint',
  );
  unsavedHint.hidden = true;
  confirm.append(unsavedHint);

  const actions = node('div', undefined, 'links');
  const post = button(postLabel(review), 'btn btn-primary', () => onPost(job));
  post.disabled = !job.may_post;
  actions.append(post, button('Forkast', 'btn btn-ghost', () => onDiscard(job)));
  confirm.append(actions);

  if (
    review.postable &&
    !job.may_post &&
    (review.accounts_to_add.length > 0 || review.dimensions_to_add.length > 0)
  ) {
    confirm.append(
      node(
        'p',
        'Bare en administrator eller eier kan legge til kontoer i kontoplanen og avdelinger, og ' +
          'dermed føre dette.',
        'card-hint',
      ),
    );
  }
  if (!job.files_kept) {
    confirm.append(
      node('p', 'Filene er slettet etter 14 dager. Forkast og last dem opp på nytt.', 'card-hint'),
    );
  }
  importBody.append(confirm);

  const mayEdit = canInCompany(company, 'ledger:write') && job.files_kept && job.status === 'ready';
  renderAccountMappingSection(mappingHost, {
    company,
    job,
    review,
    mayEdit,
    onDirtyChange: (dirty) => {
      post.disabled = !job.may_post || dirty;
      unsavedHint.hidden = !dirty;
    },
    onSave: (mappings) => onSaveMappings(job, mappings),
  });
}

function shortBankLinkLabel(number: string, description: string): string {
  const clean = description.trim();
  if (clean === '') return number;
  const max = 24;
  const shown = clean.length > max ? `${clean.slice(0, max - 1).trimEnd()}…` : clean;
  return `${number} ${shown}`;
}

export function renderPosted(importBody: HTMLElement, options: RenderPostedOptions): void {
  const { company, job, result, onPost } = options;
  importBody.append(
    node('h2', result.postable ? 'Regnskapet er hentet' : 'Dokumentene fra eksporten', 'card-title'),
  );
  const said = postedSummary(result);
  if (said !== '') {
    const done = node('p', said, 'status');
    done.dataset.tone = 'ok';
    importBody.append(done);
  }
  if (job.error_code === 'documents_not_kept') {
    // Books are posted; only the remaining documents are left, and files stay
    // kept until they are archived (backend saft/jobs.py).
    const stopped = node('p', job.error ?? 'Ikke alle dokumentene ble tatt vare på.', 'status');
    stopped.dataset.tone = 'error';
    importBody.append(stopped);
    if (job.may_post) {
      const again = node('div', undefined, 'links');
      again.append(
        button('Ta vare på resten av dokumentene', 'btn btn-primary', () => onPost(job)),
      );
      importBody.append(again);
    }
  }
  if (!result.postable) return;
  importBody.append(
    node(
      'p',
      'Bilagene står i journalen «Bilag fra tidligere regnskapsprogram». De vises under Bilag, ' +
        'ikke under Bokfør, og teller i saldoene, mva-meldingen og årsoppgjøret.',
      'card-hint',
    ),
  );
  const links = node('div', undefined, 'links');
  const last = Math.max(...result.years.map((year) => year.year));
  links.append(link(`/bilag/?aar=${last}&journal=IMPORT`, 'Se bilagene', 'btn btn-primary'));
  const banks = importedBankAccounts(result);
  if (banks.length >= 2) {
    for (const bank of banks.slice(0, 4)) {
      links.append(
        link(
          `/bilag/?aar=${last}&konto=${encodeURIComponent(bank.number)}`,
          shortBankLinkLabel(bank.number, bank.description),
        ),
      );
    }
  } else {
    const bankAccount = banks[0]?.number ?? '1920';
    links.append(link(`/bilag/?aar=${last}&konto=${encodeURIComponent(bankAccount)}`, 'Inn og ut av banken'));
  }
  const toClose = yearsToClose(result);
  if (toClose.length > 0) links.append(link('/arsavslutning/', `Avslutt ${toClose[0]}`));
  importBody.append(links);
  if (toClose.length > 0) {
    importBody.append(
      node(
        'p',
        `${toClose.join(', ')} er ferdig i det gamle programmet, men åpent i Myntos. Avslutt ` +
          'årene under Årsavslutning, eldste først.',
        'card-hint',
      ),
    );
  }

  if (banks.length >= 2) {
    const bankHint = node('div', undefined, 'vat-terms');
    bankHint.append(
      node('h3', 'Flere bankkontoer i regnskapet?'),
      node(
        'p',
        'Vil du hente kontoutskrifter eller bruke automatisk bankkobling på de nye bankkontoene, legger du inn kontonumrene under Selskapet og kobler dem til riktig regnskapskonto før du åpner Bank.',
        'card-hint',
      ),
    );
    const bankLinks = node('div', undefined, 'links');
    bankLinks.append(
      link('/organisasjon/#selskap', 'Legg til bankkontoer under Selskapet →', 'btn btn-ghost btn-small'),
      link('/bank/', 'Åpne Bank →', 'btn btn-ghost btn-small'),
    );
    bankHint.append(bankLinks);
    importBody.append(bankHint);
  }

  const terms = node('div', undefined, 'vat-terms');
  importBody.append(terms);
  void renderVatTerms(
    company,
    terms,
    result.years.map((year) => year.year),
  );

  const ameldingHint = node('div', undefined, 'vat-terms');
  ameldingHint.append(
    node('h3', 'Har du hatt lønn i det gamle programmet?'),
    node(
      'p',
      'For å unngå falske varsler på Frister og dobbeltrapportering kan du hente A07 fra Skatteetaten, laste opp a-melding PDF eller merke leverte måneder under A-melding.',
      'card-hint',
    ),
    link('/amelding/', 'Gå til A-melding og avstemming →', 'btn btn-ghost btn-small'),
  );
  importBody.append(ameldingHint);
}
