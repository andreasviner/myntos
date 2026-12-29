/**
 * File auto-detection, main upload form (`#upload-form`), and parallel-run
 * comparison upload (`#compare-form`) for `/tidligere-program/`.
 *
 * Extracted from `tidligere-program.astro` to keep the page modular and enforce
 * fail-closed permission checks + `data-no-translate` on filenames.
 */

import {
  ApiError,
  detectImportFiles,
  uploadSaftFiles,
  type Company,
  type DetectedImportFile,
  type LedgerFormatOverride,
  type SaftImport,
} from '../api';
import { createButton as button, createNode as node, el, setStatus, show } from '../dom';
import { fileSize } from '../format';
import { programBySlug, switchedNote, type Program } from '../programs';
import { canInCompany } from '../session';
import { classify, place, type UploadBox } from '../uploadkind';
import type { ExtraFilesController } from './extra_files';
import type { PrintoutsImportController } from './printouts_import';
import { collectDetectedYears, parseStartYear, syncStartYearOptions } from './start_year';

/** Filer over 40 MB (f.eks. Fiken komplett eksport på 500 MB) gjenkjennes lokalt
    så nettleseren slipper å laste opp arkivet to ganger. */
const MAX_SERVER_DETECT_BYTES = 40 * 1024 * 1024;

export interface FileUploadDeps {
  getCompany: () => Company;
  getProgram: () => Program | null;
  chooseProgram: (next: Program | null) => void;
  printoutsImport: PrintoutsImportController;
  extraFiles: ExtraFilesController;
  fileKey: (file: File) => string;
  onImportUploaded: (job: SaftImport) => void;
  onCompareUploaded: (job: SaftImport) => void;
}

export interface FileUploadController {
  addFiles: (files: File[], droppedOn: UploadBox) => Promise<void>;
}

export function mountFileUpload(deps: FileUploadDeps): FileUploadController {
  const uploadStatus = el<HTMLParagraphElement>('#upload-status');
  const compareStatus = el<HTMLParagraphElement>('#compare-status');
  const compareBody = el<HTMLDivElement>('#compare-body');
  const fileInput = el<HTMLInputElement>('#upload-files');
  const formatSelect = el<HTMLSelectElement>('#upload-format');
  const fraAarInput = el<HTMLInputElement>('#upload-fra-aar');
  const fraAarOptions = el<HTMLDataListElement>('#upload-fra-aar-options');
  const uploadMore = el<HTMLDetailsElement>('#upload-more');

  let chosen: File[] = [];
  let lastUploadRefusal = '';
  const detectedByKey = new Map<string, DetectedImportFile>();

  function renderChosen(): void {
    const list = el<HTMLUListElement>('#chosen');
    list.replaceChildren(
      ...chosen.map((file, index) => {
        const item = node('li');
        const info = node('div');
        const name = node('span');
        const filename = node('span', file.name);
        filename.dataset.noTranslate = 'true';
        name.append(filename, node('span', fileSize(file.size), 'size'));
        info.append(name);
        const det = detectedByKey.get(deps.fileKey(file));
        if (det !== undefined) {
          const meta = node('div', undefined, 'detect-meta');
          const badge = node('span', det.export_type_label, 'detect-badge');
          meta.append(badge);
          if (det.program_name) meta.append(node('span', det.program_name));
          if (det.years.length > 0) {
            meta.append(
              node(
                'span',
                det.years.length === 1
                  ? `${det.years[0]}`
                  : `${det.years[0]}-${det.years[det.years.length - 1]}`,
              ),
            );
          }
          if (det.orgnr_matches === false) {
            const warn = node('span', `Feil org.nr. (${det.orgnr})`, 'detect-badge');
            warn.dataset.tone = 'warn';
            meta.append(warn);
          }
          info.append(meta);
        }
        item.append(
          info,
          button('Fjern', 'btn btn-ghost btn-small', () => {
            chosen = chosen.filter((_, i) => i !== index);
            renderChosen();
          }),
        );
        return item;
      }),
    );
    show(list, chosen.length > 0);
    syncStartYearOptions(fraAarOptions, collectDetectedYears(chosen, detectedByKey, deps.fileKey));
  }

  /**
   * Gjenkjenner og plasserer filer automatisk uansett hvor de slippes.
   * Normale filer (<= 40 MB) inspiseres på serveren (POST .../import/gjenkjenn) for full
   * nøyaktighet på ZIP, Excel, CSV, SIE4, GBAT10 og PDF; store arkiver (> 40 MB) klassifiseres
   * lokalt så nettleseren aldri laster opp et stort arkiv to ganger.
   */
  async function addFiles(files: File[], droppedOn: UploadBox): Promise<void> {
    const company = deps.getCompany();
    if (!canInCompany(company, 'ledger:write') || files.length === 0) return;
    const prevChosenCount = chosen.length;
    const notes: string[] = [];
    let refused = false;
    const addUnique = (list: File[], file: File): void => {
      if (!list.some((known) => known.name === file.name && known.size === file.size)) {
        list.push(file);
      }
    };

    const forServer: File[] = [];
    const forLocal: File[] = [];
    for (const file of files) {
      if (droppedOn === 'saft' && file.size > 0 && file.size <= MAX_SERVER_DETECT_BYTES) {
        forServer.push(file);
      } else {
        forLocal.push(file);
      }
    }

    if (forServer.length > 0) {
      show(el('#detect-busy'), true);
      try {
        const response = await detectImportFiles(company.id, forServer);
        for (let i = 0; i < forServer.length; i++) {
          const file = forServer[i]!;
          const det = response.files[i];
          if (det === undefined) {
            forLocal.push(file);
            continue;
          }
          detectedByKey.set(deps.fileKey(file), det);
          const detectedProgram = programBySlug(det.program_slug);
          if (detectedProgram !== null && detectedProgram.slug !== deps.getProgram()?.slug) {
            deps.chooseProgram(detectedProgram);
            notes.push(switchedNote(detectedProgram));
          }
          const route = det.target_route;
          if (route === 'ledger_import') {
            addUnique(chosen, file);
            if (det.orgnr_matches === false) {
              refused = true;
              notes.push(det.summary);
            }
          } else if (route === 'printout_vedlegg') {
            const ttx = programBySlug('tripletex');
            if (ttx !== null && deps.getProgram()?.slug !== ttx.slug) {
              deps.chooseProgram(ttx);
              notes.push(switchedNote(ttx));
            }
            deps.printoutsImport.addChosen(file);
            notes.push(
              `«${file.name}» ble gjenkjent som bilagsutskrift fra Tripletex og lagt i «Vedlegg fra Tripletex» under.`,
            );
          } else if (
            route === 'bilag_zip' ||
            route === 'saldobalanse' ||
            route === 'parties' ||
            route === 'products' ||
            route === 'invoices_csv' ||
            route === 'expenses_csv'
          ) {
            const suggested = det.details.suggested_party_type;
            deps.extraFiles.enqueue({
              file,
              detected: det,
              partyDefault: suggested === 'leverandor' ? 'leverandor' : 'kunde',
              invoiceMode: 'utkast',
              expenseStatus: 'betalt',
              statusText: '',
              statusTone: '',
              doneLinks: [],
              busy: false,
            });
            notes.push(`«${file.name}» ble gjenkjent som ${det.export_type_label.toLowerCase()} (se under).`);
          } else if (route === 'bank' || route === 'ehf' || route === 'mva' || route === 'amelding') {
            const routeTarget: Record<string, { href: string; label: string }> = {
              bank: { href: '/bank/', label: 'Åpne Bankavstemming →' },
              ehf: { href: '/innkommende/', label: 'Åpne Innboks →' },
              mva: { href: '/mva/', label: 'Åpne Mva-melding →' },
              amelding: { href: '/amelding/', label: 'Åpne A-melding →' },
            };
            const target = routeTarget[route]!;
            deps.extraFiles.enqueue({
              file,
              detected: det,
              partyDefault: 'kunde',
              invoiceMode: 'utkast',
              expenseStatus: 'betalt',
              statusText: det.summary,
              statusTone: 'ok',
              doneLinks: [target],
              busy: false,
            });
            notes.push(`«${file.name}» hører hjemme på en annen side (lenke under).`);
          } else {
            refused = true;
            notes.push(`«${file.name}»: ${det.summary}`);
          }
        }
      } catch {
        // Fallback til lokal klassifisering hvis nettverket glapp under gjenkjenning.
        forLocal.push(...forServer);
      } finally {
        show(el('#detect-busy'), false);
      }
    }

    for (const file of forLocal) {
      const placed = place(file.name, await classify(file), droppedOn, deps.getProgram());
      if (placed.program !== null) {
        deps.chooseProgram(placed.program);
        notes.push(switchedNote(placed.program));
      }
      if (placed.box === 'saft') addUnique(chosen, file);
      else if (placed.box === 'printout') deps.printoutsImport.addChosen(file);
      else refused = true;
      if (placed.note !== null) notes.push(placed.note);
    }

    renderChosen();
    deps.printoutsImport.renderChosen();
    deps.extraFiles.render();
    const statusText = notes.join(' ');
    if (droppedOn === 'saft') {
      if (refused && chosen.length === 0) {
        lastUploadRefusal = statusText;
      } else if (chosen.length > prevChosenCount || !refused) {
        lastUploadRefusal = '';
      }
    }
    const status = droppedOn === 'saft' ? uploadStatus : el<HTMLParagraphElement>('#docs-status');
    setStatus(status, statusText, refused ? 'error' : 'ok');
  }

  fileInput.addEventListener('change', () => {
    // Kopiert før feltet tømmes: filene leses etterpå.
    const files = Array.from(fileInput.files ?? []);
    fileInput.value = '';
    void addFiles(files, 'saft');
  });
  const dropzone = el<HTMLLabelElement>('#dropzone');
  dropzone.addEventListener('dragover', (event) => {
    event.preventDefault();
    dropzone.dataset.over = 'true';
  });
  dropzone.addEventListener('dragleave', () => delete dropzone.dataset.over);
  dropzone.addEventListener('drop', (event) => {
    event.preventDefault();
    delete dropzone.dataset.over;
    void addFiles(Array.from(event.dataTransfer?.files ?? []), 'saft');
  });

  el<HTMLFormElement>('#upload-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const company = deps.getCompany();
    const submit = el<HTMLButtonElement>('#upload-button');
    if (!canInCompany(company, 'ledger:write') || submit.disabled) return;
    if (chosen.length === 0) {
      setStatus(
        uploadStatus,
        lastUploadRefusal || 'Velg regnskapsfilene fra det gamle programmet først.',
        'error',
      );
      return;
    }
    const tilValue = el<HTMLInputElement>('#upload-til').value || null;
    const parsedStart = parseStartYear(fraAarInput.value, tilValue);
    if (!parsedStart.ok) {
      uploadMore.open = true;
      fraAarInput.focus();
      setStatus(uploadStatus, parsedStart.error, 'error');
      return;
    }
    submit.disabled = true;
    setStatus(uploadStatus, '');
    const progress = el('#upload-progress');
    show(progress, true);
    const text = el('#upload-progress-text');
    text.textContent = 'Laster opp …';
    const chosenFormat = (formatSelect.value || 'auto') as LedgerFormatOverride;
    const filesToUpload = [...chosen];
    uploadSaftFiles(
      company.id,
      filesToUpload,
      {
        fraAar: parsedStart.year,
        til: tilValue,
        format: chosenFormat,
        program: deps.getProgram()?.slug ?? null,
      },
      (sent, total) => {
        el<HTMLSpanElement>('#upload-bar').style.width = `${Math.round((sent / total) * 100)}%`;
        text.textContent =
          sent < total
            ? `Laster opp … ${fileSize(sent)} av ${fileSize(total)}. Hold siden åpen til filene er oppe.`
            : 'Lastet opp. Myntos leser filene nå.';
      },
    )
      .then((job) => {
        for (const uploaded of filesToUpload) detectedByKey.delete(deps.fileKey(uploaded));
        chosen = [];
        renderChosen();
        deps.onImportUploaded(job);
      })
      .catch((error: unknown) => {
        setStatus(uploadStatus, error instanceof ApiError ? error.message : 'Vi fikk ikke lastet opp filene.');
      })
      .finally(() => {
        submit.disabled = false;
        show(progress, false);
        el<HTMLSpanElement>('#upload-bar').style.width = '0';
      });
  });

  el<HTMLFormElement>('#compare-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const company = deps.getCompany();
    const submit = el<HTMLButtonElement>('#compare-button');
    if (!canInCompany(company, 'ledger:read') || submit.disabled) return;
    const file = el<HTMLInputElement>('#compare-file').files?.[0];
    if (file === undefined) {
      setStatus(compareStatus, 'Velg en ny eksportfil fra det gamle programmet.');
      return;
    }
    submit.disabled = true;
    setStatus(compareStatus, '');
    const placed = place(file.name, await classify(file), 'saft', deps.getProgram());
    if (placed.box !== 'saft') {
      setStatus(compareStatus, placed.note ?? 'Velg en ny eksportfil fra det gamle programmet.');
      submit.disabled = false;
      return;
    }
    compareBody.replaceChildren(node('p', 'Laster opp …', 'card-hint'));
    uploadSaftFiles(
      company.id,
      [file],
      {
        compare: true,
        til: el<HTMLInputElement>('#compare-til').value || null,
        program: deps.getProgram()?.slug ?? null,
      },
      (sent, total) => {
        compareBody.replaceChildren(
          node('p', `Laster opp … ${Math.round((sent / total) * 100)} %`, 'card-hint'),
        );
      },
    )
      .then((job) => {
        deps.onCompareUploaded(job);
      })
      .catch((error: unknown) => {
        compareBody.replaceChildren();
        setStatus(compareStatus, error instanceof ApiError ? error.message : 'Vi fikk ikke sammenlignet.');
      })
      .finally(() => {
        submit.disabled = false;
      });
  });

  return { addFiles };
}
