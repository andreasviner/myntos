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

import {
  ApiError,
  updateFakturaLogoLayout,
  type EmailLogoLayout,
  type LogoLayout,
  type PdfStyle,
} from './api';
import { isSafeLogoDataUrl } from './companylogo';
import { setInputsDisabled, setStatus, show } from './dom';
import { t } from './i18n';
import { openLogoLayoutExampleDialog } from './pdfstyle';

export const DEFAULT_LOGO_LAYOUT: LogoLayout = 'side_by_side';

export const LOGO_LAYOUT_VALUES: readonly LogoLayout[] = [
  'side_by_side',
  'stacked',
  'compact_name',
  'none',
];

export const EMAIL_LOGO_LAYOUT_VALUES: readonly EmailLogoLayout[] = [
  'side_by_side',
  'stacked',
  'compact_name',
  'top_right',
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

export function normalizeEmailLogoLayout(value: string | null | undefined): EmailLogoLayout {
  if (value === 'top_right') return 'top_right';
  return normalizeLogoLayout(value);
}

export function logoLayoutLabel(layout: LogoLayout): string {
  if (layout === 'stacked') return t('Over navn', 'Above name');
  if (layout === 'compact_name') return t('Kun logo øverst', 'Logo only at top');
  if (layout === 'none') return t('Ingen logo', 'No logo');
  return t('Ved siden av navn', 'Beside name');
}

export function emailLogoLayoutLabel(layout: EmailLogoLayout): string {
  if (layout === 'top_right') return t('Logo øverst til høyre', 'Logo top right');
  return logoLayoutLabel(layout);
}

export interface LogoLayoutSyncState {
  companyId: number;
  companyName: string;
  orgnrText: string;
  dataUrl: string | null;
  layout: EmailLogoLayout | string | null | undefined;
  writable: boolean;
}

export interface LogoLayoutPickerHandle {
  sync: (state: LogoLayoutSyncState) => void;
}

export interface MountLogoLayoutPickerOptions<T extends EmailLogoLayout = LogoLayout> {
  /** Return the active invoice PDF/email style when opening the dedicated logo-layout sample dialog. */
  getPreviewStyle?: () => PdfStyle;
  /** Optional normalizer override (defaults to PDF `normalizeLogoLayout`). */
  normalize?: (value: string | null | undefined) => T;
  /** Optional display label override (defaults to `logoLayoutLabel`). */
  labelOf?: (layout: T) => string;
  /** Optional persistence override (defaults to `updateFakturaLogoLayout` for PDFs). */
  saveLayout?: (companyId: number, layout: T) => Promise<T>;
  /** Optional success status copy override after saving. */
  savedMessage?: () => string;
  /** Optional custom preview modal opener (defaults to the sample invoice PDF dialog). */
  onPreview?: (args: {
    companyId: number;
    style: PdfStyle;
    currentLayout: T;
    writable: boolean;
    onChooseLayout?: (layout: T) => void;
  }) => void;
}

export function mountLogoLayoutPicker<T extends EmailLogoLayout = LogoLayout>(
  root: HTMLElement,
  onSaved: (layout: T) => void,
  options?: MountLogoLayoutPickerOptions<T>,
): LogoLayoutPickerHandle {
  const radios = [...root.querySelectorAll<HTMLInputElement>('input[type="radio"][data-logo-layout]')];
  const logoSlots = [...root.querySelectorAll<HTMLElement>('[data-logo-preview-slot]')];
  const nameNodes = [...root.querySelectorAll<HTMLElement>('[data-logo-preview-name]')];
  const metaNodes = [...root.querySelectorAll<HTMLElement>('[data-logo-preview-meta]')];
  const currentLabelEl = root.querySelector<HTMLElement>('[data-logo-layout-current]');
  const statusEl = root.querySelector<HTMLElement>('[data-logo-layout-status]');
  const previewBtn = root.querySelector<HTMLButtonElement>('[data-logo-layout-preview]');

  const normalizeValue = (value: string | null | undefined): T =>
    options?.normalize ? options.normalize(value) : (normalizeLogoLayout(value) as T);
  const labelFor = (layout: T): string =>
    options?.labelOf ? options.labelOf(layout) : emailLogoLayoutLabel(layout);

  let currentCompanyId: number | null = null;
  let currentLayout: T = normalizeValue(DEFAULT_LOGO_LAYOUT);
  let currentWritable = false;
  let saveSeq = 0;
  let inFlightSeq: number | null = null;

  const isSaving = (): boolean => inFlightSeq !== null;

  function syncBusyState(): void {
    const busy = isSaving();
    setInputsDisabled(radios, !currentWritable || busy);
    if (previewBtn !== null) previewBtn.disabled = busy;
  }

  function applyChecked(layout: T): void {
    for (const radio of radios) {
      radio.checked = radio.value === layout;
    }
    if (currentLabelEl !== null) {
      currentLabelEl.textContent = labelFor(layout);
    }
  }

  function saveLayout(nextLayout: T): void {
    if (!currentWritable || isSaving() || currentCompanyId === null) return;
    if (nextLayout === currentLayout) return;

    const previousLayout = currentLayout;
    const companyId = currentCompanyId;
    const seq = ++saveSeq;
    inFlightSeq = seq;
    applyChecked(nextLayout);
    syncBusyState();
    if (statusEl !== null) setStatus(statusEl, '');

    const persist: Promise<T> = options?.saveLayout
      ? options.saveLayout(companyId, nextLayout)
      : updateFakturaLogoLayout(companyId, normalizeLogoLayout(nextLayout)).then((res) =>
          normalizeValue(res.logo_layout ?? nextLayout),
        );

    void persist
      .then((savedLayout) => {
        if (seq !== saveSeq || currentCompanyId !== companyId) return;
        currentLayout = normalizeValue(savedLayout);
        applyChecked(currentLayout);
        onSaved(currentLayout);
        if (statusEl !== null) {
          setStatus(
            statusEl,
            options?.savedMessage
              ? options.savedMessage()
              : t('Utforming på PDF er lagret.', 'PDF header layout saved.'),
            'ok',
          );
        }
      })
      .catch((error: unknown) => {
        if (seq !== saveSeq || currentCompanyId !== companyId) return;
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
        if (inFlightSeq !== seq) return;
        inFlightSeq = null;
        syncBusyState();
      });
  }

  if (previewBtn !== null) {
    previewBtn.addEventListener('click', () => {
      if (currentCompanyId === null || isSaving()) return;
      const openedCompanyId = currentCompanyId;
      const previewStyle = options?.getPreviewStyle?.() ?? 'standard';
      const onChoose = currentWritable
        ? (chosen: T) => {
            if (currentCompanyId === openedCompanyId) saveLayout(chosen);
          }
        : undefined;
      if (options?.onPreview !== undefined) {
        options.onPreview({
          companyId: openedCompanyId,
          style: previewStyle,
          currentLayout,
          writable: currentWritable,
          onChooseLayout: onChoose,
        });
        return;
      }
      const pdfLayout = normalizeLogoLayout(currentLayout);
      openLogoLayoutExampleDialog({
        companyId: openedCompanyId,
        style: previewStyle,
        initialLayout: pdfLayout,
        activeLayout: pdfLayout,
        layoutValues: LOGO_LAYOUT_VALUES,
        layoutLabel: logoLayoutLabel,
        onChooseLayout: onChoose ? (chosen) => onChoose(chosen as T) : undefined,
      });
    });
  }

  function sync(state: LogoLayoutSyncState): void {
    const companyChanged = currentCompanyId !== state.companyId;
    currentCompanyId = state.companyId;
    currentLayout = normalizeValue(state.layout);
    currentWritable = state.writable;

    if (companyChanged) {
      saveSeq += 1;
      inFlightSeq = null;
      if (root instanceof HTMLDetailsElement) root.open = false;
      if (statusEl !== null) setStatus(statusEl, '');
    }

    const safeDataUrl = isSafeLogoDataUrl(state.dataUrl) ? state.dataUrl : null;
    if (safeDataUrl === null) {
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
      img.src = safeDataUrl;
      slot.replaceChildren(img);
    }
    for (const node of nameNodes) {
      node.textContent = state.companyName;
    }
    for (const node of metaNodes) {
      node.textContent = state.orgnrText;
    }

    applyChecked(currentLayout);
    syncBusyState();
    if (previewBtn !== null) show(previewBtn, true);
    show(root, true);
  }

  for (const radio of radios) {
    radio.addEventListener('change', () => {
      if (!radio.checked) return;
      saveLayout(normalizeValue(radio.value));
    });
  }

  return { sync };
}
