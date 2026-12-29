/**
 * Tripletex voucher printout PDF controller (`#docs-card`) for `/tidligere-program/`.
 *
 * Handles dropzone/file-picker selection, upload progress, review tiles,
 * archiving into the append-only bilag archive, and discard for Tripletex
 * PDF voucher printouts.
 */

import {
  ApiError,
  archiveDocumentImport,
  discardDocumentImport,
  listDocumentImports,
  uploadPrintouts,
  type Company,
  type DocumentImport,
  type DocumentReview,
  type PrintedVoucher,
} from '../api';
import { createButton as button, createLink as link, createNode as node, el, setStatus, show } from '../dom';
import { fileSize, isoDate } from '../format';
import { showsPrintouts, type Program } from '../programs';
import { canInCompany } from '../session';
import {
  archiveLabel,
  archivedSummary,
  currentDocumentImport,
  documentsSummary,
  documentsYear,
} from '../vedlegg';
import { addTile, findings } from './import_review';

export interface PrintoutsImportDeps {
  getCompany: () => Company;
  getProgram: () => Program | null;
  pageStatus: HTMLParagraphElement;
  onAddFiles: (files: File[]) => void;
  onSchedule: () => void;
}

export interface PrintoutsImportController {
  getJob: () => DocumentImport | null;
  setJob: (job: DocumentImport | null) => void;
  addChosen: (file: File) => void;
  renderChosen: () => void;
  render: () => void;
}

function voucherRows(vouchers: PrintedVoucher[], sub: (v: PrintedVoucher) => string): [string, string][] {
  return vouchers.map((voucher) => [`Bilag ${voucher.number}`, sub(voucher)]);
}

export function mountPrintoutsImport(deps: PrintoutsImportDeps): PrintoutsImportController {
  const docsBody = el<HTMLDivElement>('#docs-body');
  const docsInput = el<HTMLInputElement>('#docs-files');
  const docsDropzone = el<HTMLLabelElement>('#docs-dropzone');
  let docsChosen: File[] = [];
  let docsJob: DocumentImport | null = null;
  let actionBusy = false;

  function renderChosen(): void {
    const list = el<HTMLUListElement>('#docs-chosen');
    list.replaceChildren(
      ...docsChosen.map((file, index) => {
        const item = node('li');
        const name = node('span');
        const filename = node('span', file.name);
        filename.dataset.noTranslate = 'true';
        name.append(filename, node('span', fileSize(file.size), 'size'));
        item.append(
          name,
          button('Fjern', 'btn btn-ghost btn-small', () => {
            docsChosen = docsChosen.filter((_, i) => i !== index);
            renderChosen();
          }),
        );
        return item;
      }),
    );
    show(list, docsChosen.length > 0);
  }

  function renderWorking(job: DocumentImport): void {
    const archiving = job.status === 'posting';
    docsBody.append(
      node('h3', archiving ? 'Myntos legger dokumentene i bilagsarkivet' : 'Myntos leser utskriftene'),
    );
    docsBody.append(node('p', job.step ?? 'Venter …', 'card-hint'));
    const progress = node('div', undefined, 'progress');
    const bar = node('div', undefined, 'bar');
    const fill = node('span');
    const known = !archiving && job.total > 0;
    bar.dataset.indeterminate = String(!known);
    if (known) fill.style.width = `${Math.max(8, Math.round((job.done / job.total) * 100))}%`;
    bar.append(fill);
    progress.append(bar);
    docsBody.append(progress);
    docsBody.append(
      node(
        'p',
        'Arbeidet skjer hos Myntos, ikke i nettleseren. Du kan lukke siden imens: når du kommer ' +
          'tilbake, står resultatet her.',
        'working-note',
      ),
    );
  }

  function renderFailed(job: DocumentImport): void {
    docsBody.append(node('h3', 'Utskriftene kunne ikke leses'));
    const status = node('p', job.error ?? 'Ukjent feil.', 'status');
    status.dataset.tone = 'error';
    docsBody.append(status);
    const actions = node('div', undefined, 'links');
    const discardBtn = button('Forkast', 'btn btn-ghost', () => void discardDocs(job, discardBtn));
    discardBtn.disabled = !canInCompany(deps.getCompany(), 'ledger:write');
    actions.append(discardBtn);
    docsBody.append(actions);
  }

  function renderReview(job: DocumentImport, review: DocumentReview): void {
    docsBody.append(node('h3', 'Dette legges i bilagsarkivet'));
    if (job.error !== null) {
      const status = node('p', job.error, 'status');
      status.dataset.tone = 'error';
      docsBody.append(status);
    }
    docsBody.append(node('p', documentsSummary(review)));
    const by = (action: PrintedVoucher['action']) => review.vouchers.filter((v) => v.action === action);
    const tiles = [
      addTile(
        review.to_attach,
        'bilag får vedleggene sine',
        voucherRows(by('attach'), (v) => v.targets.map((t) => t.voucher_no).join(', ')),
      ),
      addTile(
        review.no_attachments,
        'bilag har ingen vedlegg',
        voucherRows(by('no_attachments'), (v) => (v.printed_on === null ? '' : isoDate(v.printed_on))),
      ),
      addTile(
        review.not_in_books,
        'bilag finnes ikke i Myntos',
        voucherRows(by('not_in_books'), (v) => (v.printed_on === null ? '' : isoDate(v.printed_on))),
      ),
      addTile(
        review.already_attached,
        'bilag har dokumentet fra før',
        voucherRows(by('already_attached'), (v) => v.targets.map((t) => t.voucher_no).join(', ')),
      ),
      addTile(
        review.too_large,
        'bilag er for store',
        voucherRows(by('too_large'), (v) => fileSize(v.byte_size ?? 0)),
      ),
    ].filter((tile): tile is HTMLDetailsElement => tile !== null);
    if (tiles.length > 0) {
      const adds = node('div', undefined, 'adds');
      adds.append(...tiles);
      docsBody.append(adds);
    }
    findings(docsBody, review.findings);

    const confirm = node('div', undefined, 'confirm');
    if (review.postable) {
      confirm.append(
        node(
          'p',
          'Hvert bilag blir en PDF med Tripletex-siden først og vedleggene etter, slik Tripletex ' +
            'skrev dem ut. Det som legges i bilagsarkivet, kan ikke tas ut igjen: bokføringsloven ' +
            'krever at dokumentasjonen oppbevares i fem år etter regnskapsåret.',
          'card-hint',
        ),
      );
    }
    const actions = node('div', undefined, 'links');
    const archive = button(archiveLabel(review), 'btn btn-primary', () => void startArchiving(job, archive));
    archive.disabled = !job.may_post || !canInCompany(deps.getCompany(), 'ledger:write');
    const discardBtn = button('Forkast', 'btn btn-ghost', () => void discardDocs(job, discardBtn));
    discardBtn.disabled = !canInCompany(deps.getCompany(), 'ledger:write');
    actions.append(archive, discardBtn);
    confirm.append(actions);
    if (!job.files_kept) {
      confirm.append(
        node('p', 'Utskriftene er slettet etter 14 dager. Forkast og last dem opp på nytt.', 'card-hint'),
      );
    }
    docsBody.append(confirm);
  }

  function renderArchived(result: DocumentReview): void {
    docsBody.append(node('h3', 'Vedleggene er lagt i bilagsarkivet'));
    const done = node('p', archivedSummary(result), 'status');
    done.dataset.tone = 'ok';
    docsBody.append(done);
    docsBody.append(
      node(
        'p',
        'Du finner dem under Bilag, der «Bare bilag med dokument» viser dem alene: trykk på et ' +
          'bilagsnummer for å se linjene og dokumentet. Har du flere måneder, laster du opp neste ' +
          'utskrift over.',
        'card-hint',
      ),
    );
    const year = documentsYear(result);
    const links = node('div', undefined, 'links');
    links.append(
      link(
        year === null
          ? '/bilag/?journal=IMPORT&dokument=1'
          : `/bilag/?aar=${year}&journal=IMPORT&dokument=1`,
        'Se bilagene med dokument',
        'btn btn-primary',
      ),
    );
    docsBody.append(links);
  }

  function render(): void {
    const job = docsJob;
    docsBody.replaceChildren();
    const settled = job === null || job.status === 'posted' || job.status === 'failed';
    const may = canInCompany(deps.getCompany(), 'ledger:write');
    show(el('#docs-form'), may && settled);
    show(el('#docs-card'), showsPrintouts(deps.getProgram()) && (may || job !== null));
    if (job === null) return;
    if (job.status === 'reading' || job.status === 'posting') {
      renderWorking(job);
    } else if (job.status === 'failed') {
      renderFailed(job);
    } else if (job.status === 'ready' && job.review !== null) {
      renderReview(job, job.review);
    } else if (job.status === 'posted' && job.result !== null) {
      renderArchived(job.result);
    }
  }

  async function discardDocs(job: DocumentImport, trigger?: HTMLButtonElement): Promise<void> {
    const company = deps.getCompany();
    if (!canInCompany(company, 'ledger:write') || actionBusy) return;
    actionBusy = true;
    if (trigger) trigger.disabled = true;
    try {
      await discardDocumentImport(company.id, job.id);
      docsJob = currentDocumentImport(await listDocumentImports(company.id).catch(() => []));
      render();
    } catch (error: unknown) {
      setStatus(
        deps.pageStatus,
        error instanceof ApiError ? error.message : 'Vi fikk ikke forkastet utskriftene.',
      );
      if (trigger) trigger.disabled = false;
    } finally {
      actionBusy = false;
    }
  }

  async function startArchiving(job: DocumentImport, trigger?: HTMLButtonElement): Promise<void> {
    const company = deps.getCompany();
    if (!canInCompany(company, 'ledger:write') || actionBusy) return;
    actionBusy = true;
    if (trigger) trigger.disabled = true;
    try {
      docsJob = await archiveDocumentImport(company.id, job.id);
      render();
      deps.onSchedule();
    } catch (error: unknown) {
      setStatus(
        deps.pageStatus,
        error instanceof ApiError ? error.message : 'Vi fikk ikke lagt vedleggene i bilagsarkivet.',
      );
      if (trigger) trigger.disabled = false;
    } finally {
      actionBusy = false;
    }
  }

  docsInput.addEventListener('change', () => {
    const files = Array.from(docsInput.files ?? []);
    docsInput.value = '';
    deps.onAddFiles(files);
  });
  docsDropzone.addEventListener('dragover', (event) => {
    event.preventDefault();
    docsDropzone.dataset.over = 'true';
  });
  docsDropzone.addEventListener('dragleave', () => delete docsDropzone.dataset.over);
  docsDropzone.addEventListener('drop', (event) => {
    event.preventDefault();
    delete docsDropzone.dataset.over;
    deps.onAddFiles(Array.from(event.dataTransfer?.files ?? []));
  });

  el<HTMLFormElement>('#docs-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const company = deps.getCompany();
    const submit = el<HTMLButtonElement>('#docs-button');
    if (!canInCompany(company, 'ledger:write') || submit.disabled) return;
    const status = el<HTMLParagraphElement>('#docs-status');
    if (docsChosen.length === 0) {
      setStatus(status, 'Velg utskriften fra Tripletex først.');
      return;
    }
    submit.disabled = true;
    setStatus(status, '');
    const progress = el('#docs-progress');
    show(progress, true);
    const text = el('#docs-progress-text');
    text.textContent = 'Laster opp …';
    uploadPrintouts(company.id, docsChosen, (sent, total) => {
      el<HTMLSpanElement>('#docs-bar').style.width = `${Math.round((sent / total) * 100)}%`;
      text.textContent =
        sent < total
          ? `Laster opp … ${fileSize(sent)} av ${fileSize(total)}. Hold siden åpen til utskriftene er oppe.`
          : 'Lastet opp. Myntos leser utskriftene nå.';
    })
      .then((job) => {
        docsChosen = [];
        renderChosen();
        docsJob = job;
        render();
        deps.onSchedule();
      })
      .catch((error: unknown) => {
        setStatus(
          status,
          error instanceof ApiError ? error.message : 'Vi fikk ikke lastet opp utskriftene.',
        );
      })
      .finally(() => {
        submit.disabled = false;
        show(progress, false);
        el<HTMLSpanElement>('#docs-bar').style.width = '0';
      });
  });

  return {
    getJob: () => docsJob,
    setJob: (job: DocumentImport | null) => {
      docsJob = job;
    },
    addChosen(file: File): void {
      if (!docsChosen.some((known) => known.name === file.name && known.size === file.size)) {
        docsChosen.push(file);
      }
    },
    renderChosen,
    render,
  };
}
