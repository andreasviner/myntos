/**
 * Shared controller and helpers for choosing how a company's uploaded logo is
 * arranged with the seller's name on outgoing PDFs (invoices, credit notes,
 * quotes, packing slips, and payment reminders).
 *
 * Mounted collapsed by default on `/faktura/#logo` and `/organisasjon/#logo`,
 * and embedded inside the collapsed «Firmalogo på PDF» disclosure on `/faktura/`'s
 * review step so all three places stay compact while offering live white-paper
 * previews saved through `PATCH /api/v1/companies/{companyId}/faktura/logo`.
 */

import { ApiError, updateFakturaLogoLayout, type LogoLayout, type PdfStyle } from './api';
import { setStatus, show } from './dom';
import { t } from './i18n';
import { openLogoLayoutExampleDialog } from './pdfstyle';

export const DEFAULT_LOGO_LAYOUT: LogoLayout = 'side_by_side';

export const LOGO_LAYOUT_VALUES: readonly LogoLayout[] = [
  'side_by_side',
  'stacked',
  'compact_name',
  'none',
];

export function normalizeLogoLayout(value: string | null | undefined): LogoLayout {
  if (
    value === 'side_by_side' ||
    value === 'stacked' ||
    value === 'compact_name' ||
    value === 'none'
  ) {
    return value;
  }
  if (value === 'switcher_only') return 'none';
  return DEFAULT_LOGO_LAYOUT;
}

export function logoLayoutLabel(layout: LogoLayout): string {
  if (layout === 'stacked') return t('Over navn', 'Above name');
  if (layout === 'compact_name') return t('Kun logo øverst', 'Logo only at top');
  if (layout === 'none') return t('Ingen logo', 'No logo');
  return t('Ved siden av navn', 'Beside name');
}

export interface LogoLayoutSyncState {
  companyId: number;
  companyName: string;
  orgnrText: string;
  dataUrl: string | null;
  layout: LogoLayout | string | null | undefined;
  writable: boolean;
}

export interface LogoLayoutPickerHandle {
  sync: (state: LogoLayoutSyncState) => void;
}

export interface MountLogoLayoutPickerOptions {
  /** Return the active invoice PDF style when opening the dedicated logo-layout sample dialog. */
  getPreviewStyle?: () => PdfStyle;
}

export function mountLogoLayoutPicker(
  root: HTMLElement,
  onSaved: (layout: LogoLayout) => void,
  options?: MountLogoLayoutPickerOptions,
): LogoLayoutPickerHandle {
  const radios = [...root.querySelectorAll<HTMLInputElement>('input[type="radio"][data-logo-layout]')];
  const logoSlots = [...root.querySelectorAll<HTMLElement>('[data-logo-preview-slot]')];
  const nameNodes = [...root.querySelectorAll<HTMLElement>('[data-logo-preview-name]')];
  const metaNodes = [...root.querySelectorAll<HTMLElement>('[data-logo-preview-meta]')];
  const currentLabelEl = root.querySelector<HTMLElement>('[data-logo-layout-current]');
  const statusEl = root.querySelector<HTMLElement>('[data-logo-layout-status]');
  const previewBtn = root.querySelector<HTMLButtonElement>('[data-logo-layout-preview]');

  let currentCompanyId: number | null = null;
  let currentLayout: LogoLayout = DEFAULT_LOGO_LAYOUT;
  let currentWritable = false;
  let saving = false;

  function applyChecked(layout: LogoLayout): void {
    for (const radio of radios) {
      radio.checked = radio.value === layout;
    }
    if (currentLabelEl !== null) {
      currentLabelEl.textContent = logoLayoutLabel(layout);
    }
  }

  function applyDisabled(): void {
    const disabled = !currentWritable || saving;
    for (const radio of radios) {
      radio.disabled = disabled;
    }
  }

  function saveLayout(nextLayout: LogoLayout): void {
    if (!currentWritable || saving || currentCompanyId === null) return;
    if (nextLayout === currentLayout) return;

    const previousLayout = currentLayout;
    const companyId = currentCompanyId;
    saving = true;
    applyChecked(nextLayout);
    applyDisabled();
    if (statusEl !== null) setStatus(statusEl, '');

    void updateFakturaLogoLayout(companyId, nextLayout)
      .then((res) => {
        if (currentCompanyId !== companyId) return;
        currentLayout = normalizeLogoLayout(res.logo_layout ?? nextLayout);
        applyChecked(currentLayout);
        onSaved(currentLayout);
        if (statusEl !== null) {
          setStatus(
            statusEl,
            t('Utforming på PDF er lagret.', 'PDF header layout saved.'),
            'ok',
          );
        }
      })
      .catch((error: unknown) => {
        if (currentCompanyId !== companyId) return;
        currentLayout = previousLayout;
        applyChecked(previousLayout);
        if (statusEl !== null) {
          setStatus(
            statusEl,
            error instanceof ApiError
              ? error.message
              : t('Kunne ikke lagre utformingen på PDF.', 'Could not save the PDF layout.'),
          );
        }
      })
      .finally(() => {
        saving = false;
        applyDisabled();
      });
  }

  if (previewBtn !== null) {
    previewBtn.addEventListener('click', () => {
      if (currentCompanyId === null) return;
      openLogoLayoutExampleDialog({
        companyId: currentCompanyId,
        style: options?.getPreviewStyle?.() ?? 'standard',
        initialLayout: currentLayout,
        activeLayout: currentLayout,
        layoutValues: LOGO_LAYOUT_VALUES,
        layoutLabel: logoLayoutLabel,
        onChooseLayout: currentWritable ? (chosen) => saveLayout(chosen) : undefined,
      });
    });
  }

  function sync(state: LogoLayoutSyncState): void {
    const companyChanged = currentCompanyId !== state.companyId;
    currentCompanyId = state.companyId;
    currentLayout = normalizeLogoLayout(state.layout);
    currentWritable = state.writable;

    if (companyChanged) {
      if (root instanceof HTMLDetailsElement) root.open = false;
      if (statusEl !== null) setStatus(statusEl, '');
    }

    if (state.dataUrl === null) {
      for (const slot of logoSlots) slot.replaceChildren();
      if (root instanceof HTMLDetailsElement) root.open = false;
      if (previewBtn !== null) show(previewBtn, false);
      show(root, false);
      return;
    }

    for (const slot of logoSlots) {
      const img = document.createElement('img');
      img.alt = '';
      img.setAttribute('aria-hidden', 'true');
      img.src = state.dataUrl;
      slot.replaceChildren(img);
    }
    for (const node of nameNodes) {
      node.textContent = state.companyName;
    }
    for (const node of metaNodes) {
      node.textContent = state.orgnrText;
    }

    applyChecked(currentLayout);
    applyDisabled();
    if (previewBtn !== null) show(previewBtn, true);
    show(root, true);
  }

  for (const radio of radios) {
    radio.addEventListener('change', () => {
      if (!radio.checked) return;
      saveLayout(normalizeLogoLayout(radio.value));
    });
  }

  return { sync };
}
