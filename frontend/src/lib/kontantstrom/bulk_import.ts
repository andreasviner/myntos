import {
  ApiError,
  downloadCashFlowImportTemplate,
  importCashFlowRows,
  listParties,
  previewCashFlowImport,
  previewCashFlowImportRows,
  type CashFlowImportResponse,
} from '../api';
import { refreshFailedNotice } from '../async_guards';
import { el, setStatus, show, triggerBlobDownload } from '../dom';
import { fileSize } from '../format';
import { currentLanguage, t } from '../i18n';
import { canInCompany } from '../session';
import { renderBulkRows } from './bulk_import_rows';
import {
  draftFromOutcome,
  draftToRowInput,
  isBulkPreviewMode,
  renderBulkSummaryAndActions,
  type BulkDom,
  type BulkState,
} from './bulk_import_summary';
import type { KontantstromContext } from './state';

export interface BulkImportController {
  setBulkPanelOpen(open: boolean, focusHeading?: boolean): void;
  setBulkToggleVisible(visible: boolean): void;
}

export function createBulkImport(ctx: KontantstromContext): BulkImportController {
  const dom: BulkDom = {
    bulkCard: el<HTMLElement>('#bulk-import-card'),
    bulkTitle: el<HTMLHeadingElement>('#bulk-import-title'),
    bulkToggle: el<HTMLButtonElement>('#bulk-import-toggle'),
    bulkInlineOpen: el<HTMLButtonElement>('#bulk-import-inline-open'),
    bulkClose: el<HTMLButtonElement>('#bulk-import-close'),
    bulkTemplateBtn: el<HTMLButtonElement>('#bulk-template-btn'),
    bulkTemplateLabel: el<HTMLSpanElement>('#bulk-template-label'),
    bulkDropzone: el<HTMLDivElement>('#bulk-dropzone'),
    bulkFileInput: el<HTMLInputElement>('#bulk-file-input'),
    bulkCreateParties: el<HTMLInputElement>('#bulk-create-parties'),
    bulkPicked: el<HTMLParagraphElement>('#bulk-picked'),
    bulkStatus: el<HTMLParagraphElement>('#bulk-status'),
    bulkPreview: el<HTMLDivElement>('#bulk-preview'),
    bulkSummary: el<HTMLDivElement>('#bulk-summary'),
    bulkDupNote: el<HTMLParagraphElement>('#bulk-dup-note'),
    bulkHighVatNote: el<HTMLParagraphElement>('#bulk-high-vat-note'),
    bulkReverseChargeNote: el<HTMLParagraphElement>('#bulk-reverse-charge-note'),
    bulkBilagNote: el<HTMLParagraphElement>('#bulk-bilag-note'),
    bulkFilterBar: el<HTMLDivElement>('#bulk-filter-bar'),
    bulkColCheck: el<HTMLTableCellElement>('#bulk-col-check'),
    bulkSelectAll: el<HTMLInputElement>('#bulk-select-all'),
    bulkRowsBody: el<HTMLTableSectionElement>('#bulk-rows'),
    bulkPostBtn: el<HTMLButtonElement>('#bulk-post-btn'),
    bulkAgainBtn: el<HTMLButtonElement>('#bulk-again-btn'),
    bulkPickOtherBtn: el<HTMLButtonElement>('#bulk-pick-other-btn'),
    bulkCancelBtn: el<HTMLButtonElement>('#bulk-cancel-btn'),
    bulkLegalNote: el<HTMLParagraphElement>('#bulk-legal-note'),
  };

  const state: BulkState = {
    result: null,
    drafts: [],
    nextKey: 1,
    editingKey: null,
    filter: 'all',
    busy: false,
  };

  function resetBulkState(): void {
    state.result = null;
    state.drafts = [];
    state.editingKey = null;
    state.filter = 'all';
    dom.bulkFileInput.value = '';
    dom.bulkPicked.textContent = '';
    show(dom.bulkPicked, false);
    setStatus(dom.bulkStatus, '');
    show(dom.bulkPreview, false);
    show(dom.bulkDupNote, false);
    show(dom.bulkHighVatNote, false);
    show(dom.bulkReverseChargeNote, false);
    show(dom.bulkBilagNote, false);
    show(dom.bulkFilterBar, false);
    show(dom.bulkPostBtn, false);
    show(dom.bulkAgainBtn, false);
    show(dom.bulkLegalNote, false);
    show(dom.bulkPickOtherBtn, true);
    show(dom.bulkCancelBtn, true);
    show(dom.bulkColCheck, true);
    dom.bulkSelectAll.checked = true;
    dom.bulkSelectAll.indeterminate = false;
    dom.bulkRowsBody.replaceChildren();
    dom.bulkSummary.replaceChildren();
  }

  function setBulkPanelOpen(open: boolean, focusHeading = false): void {
    if (open && !canInCompany(ctx.company, 'ledger:write')) return;
    show(dom.bulkCard, open);
    dom.bulkToggle.setAttribute('aria-expanded', String(open));
    if (open) {
      dom.bulkCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
      if (focusHeading) dom.bulkTitle.focus({ preventScroll: true });
    }
  }

  function setBulkToggleVisible(visible: boolean): void {
    show(dom.bulkToggle, visible);
  }

  function applyBulkResult(
    res: CashFlowImportResponse,
    options: { preserveDraftMeta?: boolean; nextEditingKey?: number | null } = {},
  ): void {
    state.result = res;
    if (options.preserveDraftMeta && state.drafts.length === res.rows.length) {
      state.drafts = res.rows.map((row, idx) => draftFromOutcome(state, row, state.drafts[idx]));
    } else {
      state.drafts = res.rows.map((row) => draftFromOutcome(state, row));
      state.filter = 'all';
    }
    state.editingKey = res.dry_run ? (options.nextEditingKey ?? null) : null;
    renderBulkSummaryAndActions(dom, state);
    renderBulkRows(ctx, dom, state, recheckBulkDrafts);
    show(dom.bulkPreview, true);
  }

  async function recheckBulkDrafts(nextEditingKey: number | null): Promise<void> {
    if (!canInCompany(ctx.company, 'ledger:write') || state.drafts.length === 0 || state.busy) {
      return;
    }
    state.busy = true;
    dom.bulkPostBtn.disabled = true;
    setStatus(dom.bulkStatus, 'Kontrollerer endringene …');
    try {
      const res = await previewCashFlowImportRows(ctx.company.id, {
        create_missing_parties: dom.bulkCreateParties.checked,
        rows: state.drafts.map((draft) => draftToRowInput(ctx.catalogue, draft)),
      });
      applyBulkResult(res, { preserveDraftMeta: true, nextEditingKey });
      const included = state.drafts.filter((d) => d.included);
      const readyCount = included.filter((d) => d.outcome.status !== 'error').length;
      const errCount = included.length - readyCount;
      if (readyCount === 0 && errCount > 0) {
        setStatus(
          dom.bulkStatus,
          `Ingen valgte rader kan bokføres (${errCount} feil). Klikk «Rett» på en rad for å justere den.`,
          'error',
        );
      } else if (errCount > 0) {
        setStatus(
          dom.bulkStatus,
          `Oppdatert: ${readyCount} av ${included.length} valgte rader kan bokføres (${errCount} feil).`,
          'error',
        );
      } else {
        setStatus(
          dom.bulkStatus,
          `Oppdatert: ${readyCount} av ${included.length} valgte rader er klare for bokføring.`,
          'ok',
        );
      }
    } catch (error: unknown) {
      setStatus(
        dom.bulkStatus,
        error instanceof ApiError ? error.message : 'Kunne ikke kontrollere endringene.',
        'error',
      );
    } finally {
      state.busy = false;
      renderBulkSummaryAndActions(dom, state);
      renderBulkRows(ctx, dom, state, recheckBulkDrafts);
    }
  }

  async function runBulkPreview(file: File): Promise<void> {
    if (!canInCompany(ctx.company, 'ledger:write') || state.busy) return;
    dom.bulkPicked.textContent = `Valgt fil: ${file.name} (${fileSize(file.size)})`;
    show(dom.bulkPicked, true);
    state.busy = true;
    dom.bulkPostBtn.disabled = true;
    dom.bulkCancelBtn.textContent = 'Avbryt';
    setStatus(dom.bulkStatus, 'Kontrollerer filen …');
    try {
      const res = await previewCashFlowImport(ctx.company.id, file, {
        createMissingParties: dom.bulkCreateParties.checked,
      });
      applyBulkResult(res);
      if (res.valid_count === 0) {
        setStatus(
          dom.bulkStatus,
          t(
            `Ingen rader kan bokføres ennå (${res.error_count} feil). Klikk «Rett» på en rad for å tilpasse den direkte her, eller last opp en ny fil.`,
            `No rows are ready to post yet (${res.error_count} errors). Click 'Fix' on a row to edit it directly here, or upload a new file.`,
          ),
          'error',
        );
      } else if (res.error_count > 0) {
        setStatus(
          dom.bulkStatus,
          t(
            `Forhåndsvisning klar: ${res.valid_count} av ${res.total_rows} rader kan bokføres (${res.error_count} feil). Klikk «Rett» eller «Tilpass» på hver rad.`,
            `Preview ready: ${res.valid_count} of ${res.total_rows} rows can be posted (${res.error_count} errors). Click 'Fix' or 'Edit' on any row.`,
          ),
          'error',
        );
      } else {
        setStatus(
          dom.bulkStatus,
          t(
            `Forhåndsvisning klar: ${res.valid_count} av ${res.total_rows} rader kan bokføres. Klikk «Tilpass» hvis du vil justere en rad før bokføring.`,
            `Preview ready: ${res.valid_count} of ${res.total_rows} rows can be posted. Click 'Edit' if you want to adjust any row before posting.`,
          ),
          'ok',
        );
      }
    } catch (error: unknown) {
      state.result = null;
      state.drafts = [];
      state.editingKey = null;
      show(dom.bulkPreview, false);
      setStatus(
        dom.bulkStatus,
        error instanceof ApiError ? error.message : 'Kunne ikke lese regnearket.',
        'error',
      );
    } finally {
      state.busy = false;
      renderBulkSummaryAndActions(dom, state);
    }
  }

  async function runBulkPost(): Promise<void> {
    if (!canInCompany(ctx.company, 'ledger:write') || state.busy) return;
    const selected = state.drafts.filter((d) => d.included);
    if (selected.length === 0) return;
    state.busy = true;
    dom.bulkPostBtn.disabled = true;
    dom.bulkPickOtherBtn.disabled = true;
    setStatus(dom.bulkStatus, 'Bokfører betalingene …');
    try {
      const res = await importCashFlowRows(ctx.company.id, {
        create_missing_parties: dom.bulkCreateParties.checked,
        rows: selected.map((draft) => draftToRowInput(ctx.catalogue, draft)),
      });
      applyBulkResult(res);
      const bookedMsg =
        res.error_count > 0
          ? `Bokførte ${res.booked_count} ${res.booked_count === 1 ? 'betaling' : 'betalinger'} i registeret (${res.error_count} rader ble hoppet over pga. feil).`
          : `Bokførte ${res.booked_count} ${res.booked_count === 1 ? 'betaling' : 'betalinger'} i registeret.`;
      const bookedTone = res.booked_count > 0 ? 'ok' : 'error';
      setStatus(dom.bulkStatus, bookedMsg, bookedTone);
      if (res.booked_count > 0) {
        const createdAnyParty = res.rows.some((r) => r.party_action === 'created');
        const reloads: Promise<unknown>[] = [ctx.actions.refresh()];
        if (createdAnyParty) {
          reloads.push(
            listParties(ctx.company.id).then((loaded) => {
              ctx.parties = loaded;
              ctx.actions.fillParties();
            }),
          );
        }
        const settled = await Promise.allSettled(reloads);
        if (settled[0]?.status === 'rejected') {
          setStatus(dom.bulkStatus, refreshFailedNotice(bookedMsg), bookedTone);
        }
      }
    } catch (error: unknown) {
      setStatus(
        dom.bulkStatus,
        error instanceof ApiError ? error.message : 'Kunne ikke bokføre betalingene.',
        'error',
      );
    } finally {
      state.busy = false;
      dom.bulkPickOtherBtn.disabled = false;
      renderBulkSummaryAndActions(dom, state);
    }
  }

  dom.bulkSelectAll.addEventListener('change', () => {
    if (state.busy || !isBulkPreviewMode(state)) return;
    const checked = dom.bulkSelectAll.checked;
    for (const draft of state.drafts) {
      draft.included = checked;
    }
    renderBulkSummaryAndActions(dom, state);
    renderBulkRows(ctx, dom, state, recheckBulkDrafts);
  });

  dom.bulkToggle.addEventListener('click', () => {
    setBulkPanelOpen(dom.bulkCard.hidden, true);
  });

  dom.bulkInlineOpen.addEventListener('click', () => {
    setBulkPanelOpen(true, true);
  });

  dom.bulkClose.addEventListener('click', () => {
    setBulkPanelOpen(false);
  });

  dom.bulkCancelBtn.addEventListener('click', () => {
    if (state.busy) return;
    resetBulkState();
    setBulkPanelOpen(false);
  });

  dom.bulkPickOtherBtn.addEventListener('click', () => {
    if (state.busy) return;
    dom.bulkFileInput.value = '';
    dom.bulkFileInput.click();
  });

  dom.bulkAgainBtn.addEventListener('click', () => {
    if (state.busy) return;
    resetBulkState();
    dom.bulkFileInput.click();
  });

  dom.bulkPostBtn.addEventListener('click', () => {
    void runBulkPost();
  });

  dom.bulkTemplateBtn.addEventListener('click', async () => {
    if (dom.bulkTemplateBtn.disabled) return;
    dom.bulkTemplateBtn.disabled = true;
    dom.bulkTemplateLabel.textContent = 'Laster ned mal …';
    try {
      const lang = currentLanguage();
      const blob = await downloadCashFlowImportTemplate(ctx.company.id, lang);
      triggerBlobDownload(
        blob,
        lang === 'en' ? 'myntos-in-and-out-template.xlsx' : 'myntos-inn-og-ut-mal.xlsx',
        4000,
      );
    } catch (error: unknown) {
      setStatus(
        dom.bulkStatus,
        error instanceof ApiError ? error.message : 'Kunne ikke laste ned importmalen.',
        'error',
      );
    } finally {
      dom.bulkTemplateBtn.disabled = false;
      dom.bulkTemplateLabel.textContent = 'Last ned importmal (.xlsx)';
    }
  });

  dom.bulkFileInput.addEventListener('change', () => {
    const picked = dom.bulkFileInput.files?.[0] ?? null;
    if (picked !== null) void runBulkPreview(picked);
  });

  dom.bulkCreateParties.addEventListener('change', () => {
    if (isBulkPreviewMode(state) && state.drafts.length > 0) {
      void recheckBulkDrafts(state.editingKey);
    }
  });

  dom.bulkDropzone.addEventListener('dragover', (event) => {
    event.preventDefault();
    dom.bulkDropzone.dataset.drag = 'true';
  });

  dom.bulkDropzone.addEventListener('dragleave', () => {
    delete dom.bulkDropzone.dataset.drag;
  });

  dom.bulkDropzone.addEventListener('drop', (event) => {
    event.preventDefault();
    delete dom.bulkDropzone.dataset.drag;
    const dropped = event.dataTransfer?.files?.[0] ?? null;
    if (dropped !== null) void runBulkPreview(dropped);
  });

  for (const btn of dom.bulkFilterBar.querySelectorAll<HTMLButtonElement>('.bulk-filter-btn')) {
    btn.addEventListener('click', () => {
      const next = btn.dataset.filter;
      if (next !== 'all' && next !== 'ready' && next !== 'error') return;
      state.filter = next;
      for (const other of dom.bulkFilterBar.querySelectorAll<HTMLButtonElement>(
        '.bulk-filter-btn',
      )) {
        other.setAttribute('aria-pressed', String(other === btn));
      }
      renderBulkRows(ctx, dom, state, recheckBulkDrafts);
    });
  }

  return {
    setBulkPanelOpen,
    setBulkToggleVisible,
  };
}
