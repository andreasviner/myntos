/**
 * Pure helpers and shared controller for selecting visual styles on sales invoice PDFs,
 * plus the shared «Vis eksempel» modal preview rendering real sample PDFs via the API.
 *
 * Used in `/organisasjon/#tilpasning` and `/faktura/` (under Avansert and Innstillinger).
 */

import {
  ApiError,
  fakturaStyleExamplePdfUrl,
  fetchFakturaStyleExamplePdf,
  updateFakturaPdfStyle,
  type LogoLayout,
  type PdfStyle,
} from './api';
import { setInputsDisabled, setStatus, show } from './dom';
import { currentLanguage, t } from './i18n';
import { safePortalLinkUrl } from './links';

const PREVIEW_DIALOG_ID = 'myntos-pdf-style-preview-dialog';
let activeSamplePdfCleanup: (() => void) | null = null;

export const DEFAULT_PDF_STYLE: PdfStyle = 'standard';

export const PDF_STYLE_VALUES: readonly PdfStyle[] = [
  'standard',
  'moderne',
  'klassisk',
  'minimalistisk',
  'kontrast',
];

export function normalizePdfStyle(value: string | null | undefined): PdfStyle {
  if (
    value === 'standard' ||
    value === 'moderne' ||
    value === 'klassisk' ||
    value === 'minimalistisk' ||
    value === 'kontrast'
  ) {
    return value;
  }
  return DEFAULT_PDF_STYLE;
}

export function pdfStyleLabel(style: PdfStyle): string {
  if (style === 'moderne') return t('Moderne', 'Modern');
  if (style === 'klassisk') return t('Klassisk', 'Classic');
  if (style === 'minimalistisk') return t('Minimalistisk', 'Minimalist');
  if (style === 'kontrast') return t('Kontrast', 'Contrast');
  return t('Standard', 'Standard');
}

export interface OpenPdfStyleExampleOptions {
  companyId: number;
  initialStyle: PdfStyle;
  activeStyle?: PdfStyle;
  onChooseStyle?: (style: PdfStyle) => void;
  applyLabel?: (style: PdfStyle) => string;
}

interface ExampleDialogVariant<T extends string> {
  title: string;
  subtitle: string;
  switcherAriaLabel: string;
  values: readonly T[];
  initialValue: T;
  activeValue: T;
  labelOf: (value: T) => string;
  downloadUrl: (value: T) => string;
  fetchPdf: (value: T) => Promise<Blob | null>;
  frameTitle: (value: T) => string;
  onApply?: (value: T) => void;
  applyLabel?: (value: T) => string;
}

function openSamplePdfDialog<T extends string>(variant: ExampleDialogVariant<T>): void {
  activeSamplePdfCleanup?.();

  let existing = document.getElementById(PREVIEW_DIALOG_ID) as HTMLDialogElement | null;
  if (existing === null) {
    existing = document.createElement('dialog');
    existing.id = PREVIEW_DIALOG_ID;
    existing.className = 'pdf-style-preview-dialog';
    existing.setAttribute('aria-labelledby', `${PREVIEW_DIALOG_ID}-title`);
    const created = existing;
    created.addEventListener('click', (event) => {
      if (event.target === created) created.close();
    });
    document.body.append(created);
  }
  const dialog = existing;

  let currentValue: T = variant.initialValue;
  const activeValue: T = variant.activeValue;
  let objectUrl: string | null = null;
  let ticket = 0;

  const revokeUrl = (): void => {
    if (objectUrl !== null) {
      URL.revokeObjectURL(objectUrl);
      objectUrl = null;
    }
  };

  let frameRef: HTMLIFrameElement | null = null;

  const cleanup = (): void => {
    ticket += 1;
    if (frameRef !== null) {
      frameRef.src = 'about:blank';
    }
    revokeUrl();
    dialog.removeEventListener('close', cleanup);
    if (activeSamplePdfCleanup === cleanup) {
      activeSamplePdfCleanup = null;
    }
  };
  activeSamplePdfCleanup = cleanup;
  dialog.addEventListener('close', cleanup);

  // --- Header ---
  const head = document.createElement('div');
  head.className = 'pdf-style-preview-head';

  const titleWrap = document.createElement('div');
  const title = document.createElement('h2');
  title.id = `${PREVIEW_DIALOG_ID}-title`;
  title.className = 'pdf-style-preview-title';
  title.textContent = variant.title;
  const subtitle = document.createElement('p');
  subtitle.className = 'pdf-style-preview-sub';
  subtitle.textContent = variant.subtitle;
  titleWrap.append(title, subtitle);

  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'btn btn-ghost btn-small';
  closeBtn.textContent = t('Lukk', 'Close');
  closeBtn.addEventListener('click', () => dialog.close());
  head.append(titleWrap, closeBtn);

  // --- Switcher pills ---
  const tabs = document.createElement('div');
  tabs.className = 'pdf-style-preview-tabs';
  tabs.setAttribute('role', 'group');
  tabs.setAttribute('aria-label', variant.switcherAriaLabel);

  const pillButtons = new Map<T, HTMLButtonElement>();
  for (const val of variant.values) {
    const pill = document.createElement('button');
    pill.type = 'button';
    pill.className = 'pdf-style-preview-pill';
    pill.textContent = variant.labelOf(val);
    pill.setAttribute('aria-pressed', String(val === currentValue));
    pill.addEventListener('click', () => {
      if (val === currentValue) return;
      currentValue = val;
      syncControls();
      void loadSample(val);
    });
    tabs.append(pill);
    pillButtons.set(val, pill);
  }

  // --- Preview stage ---
  const stage = document.createElement('div');
  stage.className = 'pdf-style-preview-stage';

  const statusText = document.createElement('p');
  statusText.className = 'pdf-style-preview-state';

  const frame = document.createElement('iframe');
  frame.className = 'pdf-style-preview-frame';
  frame.setAttribute('referrerpolicy', 'no-referrer');
  frame.hidden = true;
  frameRef = frame;

  stage.append(statusText, frame);

  // --- Footer ---
  const footer = document.createElement('div');
  footer.className = 'pdf-style-preview-footer';

  const downloadLink = document.createElement('a');
  downloadLink.className = 'btn btn-ghost btn-small';
  downloadLink.target = '_blank';
  downloadLink.rel = 'noopener noreferrer';
  downloadLink.textContent = t('Last ned eksempel-PDF', 'Download sample PDF');

  const applyBtn = document.createElement('button');
  applyBtn.type = 'button';
  applyBtn.className = 'btn btn-primary btn-small';
  applyBtn.hidden = true;
  applyBtn.addEventListener('click', () => {
    variant.onApply?.(currentValue);
    dialog.close();
  });

  footer.append(downloadLink, applyBtn);
  dialog.replaceChildren(head, tabs, stage, footer);

  const syncControls = (): void => {
    for (const [val, btn] of pillButtons) {
      btn.setAttribute('aria-pressed', String(val === currentValue));
    }
    const safeHref = safePortalLinkUrl(variant.downloadUrl(currentValue));
    downloadLink.href = safeHref ?? '#';
    show(downloadLink, safeHref !== null);
    const canApply = variant.onApply !== undefined && currentValue !== activeValue;
    show(applyBtn, canApply);
    if (canApply) {
      applyBtn.textContent = variant.applyLabel
        ? variant.applyLabel(currentValue)
        : t(`Bruk «${variant.labelOf(currentValue)}»`, `Use "${variant.labelOf(currentValue)}"`);
    }
  };

  const pdfInlineSupported =
    typeof navigator === 'undefined' || navigator.pdfViewerEnabled !== false;

  const loadSample = async (val: T): Promise<void> => {
    const mine = ++ticket;
    if (!pdfInlineSupported) {
      show(frame, false);
      statusText.textContent = t(
        'Nettleseren din støtter ikke direkte PDF-visning her. Trykk «Last ned eksempel-PDF» nedenfor for å åpne eksempelet.',
        'Your browser does not support inline PDF viewing here. Press "Download sample PDF" below to open the example.',
      );
      show(statusText, true);
      return;
    }

    const reloading = objectUrl !== null && !frame.hidden;
    if (reloading) {
      frame.classList.add('is-reloading');
    } else {
      show(frame, false);
      statusText.textContent = t('Lager eksempelfaktura …', 'Generating sample invoice …');
      show(statusText, true);
    }

    try {
      const blob = await variant.fetchPdf(val);
      if (mine !== ticket || !dialog.open) return;
      const mimeType = (blob?.type ?? '').split(';')[0].trim().toLowerCase();
      if (blob === null || mimeType !== 'application/pdf') {
        frame.classList.remove('is-reloading');
        frame.src = 'about:blank';
        revokeUrl();
        show(frame, false);
        statusText.textContent = t(
          'Vi fikk ikke vist eksempelet her. Last ned eksempel-PDF i stedet.',
          'Could not display the sample here. Download the sample PDF instead.',
        );
        show(statusText, true);
        return;
      }
      const prev = objectUrl;
      objectUrl = URL.createObjectURL(blob);
      frame.title = variant.frameTitle(val);
      frame.src = `${objectUrl}#navpanes=0&view=Fit`;
      frame.classList.remove('is-reloading');
      show(statusText, false);
      show(frame, true);
      if (prev !== null) URL.revokeObjectURL(prev);
    } catch (error: unknown) {
      if (mine !== ticket || !dialog.open) return;
      frame.classList.remove('is-reloading');
      frame.src = 'about:blank';
      revokeUrl();
      show(frame, false);
      statusText.textContent =
        error instanceof ApiError
          ? error.message
          : t('Vi fikk ikke laget eksempelfakturaen.', 'Could not generate the sample invoice.');
      show(statusText, true);
    }
  };

  syncControls();
  if (!dialog.open) {
    dialog.showModal();
  }
  void loadSample(currentValue);
}

/**
 * Open a native `<dialog>` showing a real sample invoice PDF for the company,
 * with quick style pills so all five looks can be compared side-by-side without
 * closing the dialog.
 */
export function openPdfStyleExampleDialog(options: OpenPdfStyleExampleOptions): void {
  const initialStyle = normalizePdfStyle(options.initialStyle);
  const activeStyle = normalizePdfStyle(options.activeStyle ?? options.initialStyle);
  openSamplePdfDialog<PdfStyle>({
    title: t('Eksempel på faktura-PDF', 'Sample invoice PDF'),
    subtitle: t(
      'Viser en eksempelfaktura med selskapets opplysninger og firmalogo. Ingenting lagres eller sendes.',
      'Shows a sample invoice with your company details and logo. Nothing is saved or sent.',
    ),
    switcherAriaLabel: t('Velg stil å forhåndsvise', 'Choose style to preview'),
    values: PDF_STYLE_VALUES,
    initialValue: initialStyle,
    activeValue: activeStyle,
    labelOf: pdfStyleLabel,
    downloadUrl: (style) => fakturaStyleExamplePdfUrl(options.companyId, style, currentLanguage()),
    fetchPdf: (style) => fetchFakturaStyleExamplePdf(options.companyId, style, currentLanguage()),
    frameTitle: (style) =>
      t(`Eksempelfaktura (${pdfStyleLabel(style)})`, `Sample invoice (${pdfStyleLabel(style)})`),
    onApply: options.onChooseStyle,
    applyLabel: options.applyLabel,
  });
}

export interface OpenLogoLayoutExampleOptions {
  companyId: number;
  style: PdfStyle;
  initialLayout: LogoLayout;
  activeLayout?: LogoLayout;
  layoutValues: readonly LogoLayout[];
  layoutLabel: (layout: LogoLayout) => string;
  onChooseLayout?: (layout: LogoLayout) => void;
}

/**
 * Open a dedicated `<dialog>` for comparing the four company-logo header
 * layouts (`side_by_side`, `stacked`, `compact_name`, `none`) on a real sample
 * invoice PDF without crowding the modal with invoice-style switches.
 */
export function openLogoLayoutExampleDialog(options: OpenLogoLayoutExampleOptions): void {
  const style = normalizePdfStyle(options.style);
  const fallback = options.layoutValues[0] ?? 'side_by_side';
  const safeInitial = options.layoutValues.includes(options.initialLayout)
    ? options.initialLayout
    : fallback;
  const rawActive = options.activeLayout ?? safeInitial;
  const activeLayout = options.layoutValues.includes(rawActive) ? rawActive : fallback;
  openSamplePdfDialog<LogoLayout>({
    title: t('Eksempel på firmalogo på faktura-PDF', 'Sample company logo on invoice PDF'),
    subtitle: t(
      'Sammenlign plasseringen av logo og selskapsnavn på en ekte eksempelfaktura. Ingenting lagres eller sendes.',
      'Compare logo and company name placement on a real sample invoice. Nothing is saved or sent.',
    ),
    switcherAriaLabel: t('Velg logoplassering å forhåndsvise', 'Choose logo placement to preview'),
    values: options.layoutValues,
    initialValue: safeInitial,
    activeValue: activeLayout,
    labelOf: options.layoutLabel,
    downloadUrl: (layout) =>
      fakturaStyleExamplePdfUrl(options.companyId, style, currentLanguage(), layout),
    fetchPdf: (layout) =>
      fetchFakturaStyleExamplePdf(options.companyId, style, currentLanguage(), layout),
    frameTitle: (layout) =>
      t(
        `Eksempelfaktura (${options.layoutLabel(layout)})`,
        `Sample invoice (${options.layoutLabel(layout)})`,
      ),
    onApply: options.onChooseLayout,
  });
}

export interface PdfStylePreviewContext {
  companyId: number | null;
  selectedStyle: PdfStyle;
  activeStyle?: PdfStyle;
  onChooseStyle?: (style: PdfStyle) => void;
  applyLabel?: (style: PdfStyle) => string;
}

/**
 * Wire the «Vis eksempel» button inside a `<PdfStylePicker />` root so clicking
 * it opens the live sample invoice preview dialog.
 */
export function wirePdfStylePreview(
  root: HTMLElement,
  getContext: () => PdfStylePreviewContext,
): { syncVisibility: (hasCompany: boolean) => void } {
  const btn = root.querySelector<HTMLButtonElement>('[data-pdf-style-preview]');
  if (btn !== null) {
    btn.addEventListener('click', () => {
      const ctx = getContext();
      if (ctx.companyId === null) return;
      openPdfStyleExampleDialog({
        companyId: ctx.companyId,
        initialStyle: ctx.selectedStyle,
        activeStyle: ctx.activeStyle ?? ctx.selectedStyle,
        onChooseStyle: ctx.onChooseStyle,
        applyLabel: ctx.applyLabel,
      });
    });
  }
  return {
    syncVisibility(hasCompany: boolean) {
      if (btn !== null) show(btn, hasCompany);
    },
  };
}

export interface PdfStyleSyncState {
  companyId: number;
  style: PdfStyle | string | null | undefined;
  writable: boolean;
}

export interface CompanyPdfStylePickerHandle {
  sync: (state: PdfStyleSyncState) => void;
}

export function mountCompanyPdfStylePicker(
  root: HTMLElement,
  onSaved: (style: PdfStyle) => void,
): CompanyPdfStylePickerHandle {
  const radios = [...root.querySelectorAll<HTMLInputElement>('input[type="radio"][data-pdf-style]')];
  const statusEl = root.querySelector<HTMLElement>('[data-pdf-style-status]');
  const previewBtn = root.querySelector<HTMLButtonElement>('[data-pdf-style-preview]');

  let currentCompanyId: number | null = null;
  let currentStyle: PdfStyle = DEFAULT_PDF_STYLE;
  let currentWritable = false;
  let saveSeq = 0;
  let inFlightSeq: number | null = null;

  const isSaving = (): boolean => inFlightSeq !== null;

  function syncBusyState(): void {
    const busy = isSaving();
    setInputsDisabled(radios, !currentWritable || busy);
    if (previewBtn !== null) previewBtn.disabled = busy;
  }

  function applyChecked(style: PdfStyle): void {
    for (const radio of radios) {
      radio.checked = radio.value === style;
    }
  }

  function saveStyle(nextStyle: PdfStyle): void {
    if (!currentWritable || isSaving() || currentCompanyId === null) return;
    if (nextStyle === currentStyle) return;

    const previousStyle = currentStyle;
    const companyId = currentCompanyId;
    const seq = ++saveSeq;
    inFlightSeq = seq;
    applyChecked(nextStyle);
    syncBusyState();
    if (statusEl !== null) setStatus(statusEl, '');

    void updateFakturaPdfStyle(companyId, nextStyle)
      .then((res) => {
        if (seq !== saveSeq || currentCompanyId !== companyId) return;
        currentStyle = normalizePdfStyle(res.invoice_pdf_style ?? nextStyle);
        applyChecked(currentStyle);
        onSaved(currentStyle);
        if (statusEl !== null) {
          setStatus(
            statusEl,
            t('Standard fakturautseende er lagret.', 'Default invoice style saved.'),
            'ok',
          );
        }
      })
      .catch((error: unknown) => {
        if (seq !== saveSeq || currentCompanyId !== companyId) return;
        currentStyle = previousStyle;
        applyChecked(previousStyle);
        if (statusEl !== null) {
          setStatus(
            statusEl,
            error instanceof ApiError
              ? error.message
              : t(
                  'Kunne ikke lagre standard fakturautseende.',
                  'Could not save the default invoice style.',
                ),
          );
        }
      })
      .finally(() => {
        if (inFlightSeq !== seq) return;
        inFlightSeq = null;
        syncBusyState();
      });
  }

  const previewHandle = wirePdfStylePreview(root, () => {
    const openedCompanyId = currentCompanyId;
    return {
      companyId: openedCompanyId,
      selectedStyle: currentStyle,
      activeStyle: currentStyle,
      onChooseStyle: currentWritable
        ? (chosen) => {
            if (currentCompanyId === openedCompanyId) saveStyle(chosen);
          }
        : undefined,
      applyLabel: (chosen) =>
        t(
          `Bruk «${pdfStyleLabel(chosen)}» som standard`,
          `Set "${pdfStyleLabel(chosen)}" as default`,
        ),
    };
  });

  function sync(state: PdfStyleSyncState): void {
    const companyChanged = currentCompanyId !== state.companyId;
    currentCompanyId = state.companyId;
    currentStyle = normalizePdfStyle(state.style);
    currentWritable = state.writable;
    if (companyChanged) {
      saveSeq += 1;
      inFlightSeq = null;
      if (statusEl !== null) setStatus(statusEl, '');
    }
    applyChecked(currentStyle);
    syncBusyState();
    previewHandle.syncVisibility(true);
  }

  for (const radio of radios) {
    radio.addEventListener('change', () => {
      if (!radio.checked) return;
      saveStyle(normalizePdfStyle(radio.value));
    });
  }

  return { sync };
}
