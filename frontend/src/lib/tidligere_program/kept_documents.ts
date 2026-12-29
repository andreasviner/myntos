/**
 * Kept export documents browser (`#kept-card`) for `/tidligere-program/`.
 *
 * Extracted from `tidligere-program.astro` to keep the page module modular
 * and clean up the search debounce timer on `pagehide`.
 */

import {
  importedDocumentPath,
  listImportedDocuments,
  type Company,
  type ImportedDocument,
  type ImportedDocumentPage,
} from '../api';
import { createNode as node, el, maybe, show } from '../dom';
import { createDownloadButton, downloadCompanyBlob } from '../faktura/downloads';
import { fileSize } from '../format';
import { t } from '../i18n';
import { canInCompany } from '../session';

export interface KeptDocumentsController {
  load: (more?: boolean) => Promise<void>;
  destroy: () => void;
}

export function mountKeptDocuments(getCompany: () => Company): KeptDocumentsController {
  const keptSearch = el<HTMLInputElement>('#kept-search');
  let kept: ImportedDocument[] = [];
  let keptTotal = 0;
  let keptAsked = 0;
  let keptTimer: number | undefined;

  function renderKept(sok: string): void {
    const company = getCompany();
    const statusEl = maybe<HTMLParagraphElement>('#kept-status');
    // Kortet står når det er noe i det, og blir stående under et søk uten treff.
    show(el('#kept-card'), keptTotal > 0 || sok !== '');
    el('#kept-list').replaceChildren(
      ...kept.map((item) => {
        const row = node('li');
        // Stien er tekst fra eksporten, og vises som tekst.
        const name = node('span', undefined, 'path');
        const pathText = node('span', item.path);
        pathText.dataset.noTranslate = 'true';
        name.append(pathText, node('span', fileSize(item.byte_size), 'size'));
        const downloadBtn = createDownloadButton(
          t('Last ned', 'Download'),
          'btn btn-ghost btn-small',
          (btn) => {
            const active = getCompany();
            if (!canInCompany(active, 'ledger:read')) return Promise.resolve();
            return downloadCompanyBlob({
              path: importedDocumentPath(active.id, item.id),
              filename: item.filename,
              fallbackFilename: `dokument-${item.id}`,
              fallbackError: t(
                'Vi fikk ikke lastet ned dokumentet.',
                'Could not download the document.',
              ),
              trigger: btn,
              statusEl,
            });
          },
        );
        row.append(name, downloadBtn);
        return row;
      }),
    );
    el('#kept-count').textContent =
      keptTotal === 0
        ? 'Ingen dokumenter passer søket.'
        : kept.length < keptTotal
          ? `Viser ${kept.length.toLocaleString('nb-NO')} av ${keptTotal.toLocaleString('nb-NO')}.`
          : `${keptTotal.toLocaleString('nb-NO')} ${keptTotal === 1 ? 'dokument' : 'dokumenter'}.`;
    show(el('#kept-more'), kept.length < keptTotal);
  }

  async function load(more = false): Promise<void> {
    const company = getCompany();
    if (!canInCompany(company, 'ledger:read')) return;
    keptAsked += 1;
    const asked = keptAsked;
    const sok = keptSearch.value.trim();
    let page: ImportedDocumentPage;
    try {
      page = await listImportedDocuments(company.id, { sok, fra: more ? kept.length : 0 });
    } catch {
      // Et oppslag ved siden av innlesingen: neste søk eller neste besøk spør igjen.
      return;
    }
    if (asked !== keptAsked) return;
    kept = more ? [...kept, ...page.documents] : page.documents;
    keptTotal = page.total_count;
    renderKept(sok);
  }

  keptSearch.addEventListener('input', () => {
    window.clearTimeout(keptTimer);
    keptTimer = window.setTimeout(() => void load(), 250);
  });
  el<HTMLButtonElement>('#kept-more').addEventListener('click', () => void load(true));

  return {
    load,
    destroy(): void {
      window.clearTimeout(keptTimer);
      keptTimer = undefined;
    },
  };
}
