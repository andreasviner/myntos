/**
 * Invoice PDF style picker, logo layout picker, company logo upload/dropzone, number series, and tabs.
 */
import {
  ApiError,
  deleteFakturaLogo,
  fetchFakturaLogo,
  getInvoiceNumberSeries,
  updateFakturaPdfStyle,
  updateInvoiceNumberSeries,
  uploadFakturaLogo,
  type InvoiceNumberFormat,
  type InvoiceYearSeparator,
  type LogoLayout,
  type PdfStyle,
} from '../api';
import { syncUploadedCompanyLogo } from '../company';
import { blobToLogoDataUrl, MAX_LOGO_UPLOAD_BYTES, renderCompanyAvatar } from '../companylogo';
import { el, setStatus, show } from '../dom';
import {
  formatInvoicePreview,
  modeBounds,
  SEQUENTIAL_DIGIT_OPTIONS,
  validateSeriesInput,
  YEAR_DIGIT_OPTIONS,
} from '../faktura-series';
import { orgnummer } from '../format';
import { t } from '../i18n';
import { logoLayoutLabel, mountLogoLayoutPicker, normalizeLogoLayout } from '../logolayout';
import {
  mountCompanyPdfStylePicker,
  normalizePdfStyle,
  pdfStyleLabel,
  wirePdfStylePreview,
} from '../pdfstyle';
import type { FakturaContext, FakturaTab } from './state';

export function selectedFormPdfStyle(ctx: FakturaContext): PdfStyle {
  const checked = ctx.dom.form.querySelector<HTMLInputElement>('input[name="pdf_style"]:checked');
  return normalizePdfStyle(checked?.value);
}

export function syncAdvancedDefaultStyleAction(ctx: FakturaContext): void {
  const selected = selectedFormPdfStyle(ctx);
  const companyDefault = normalizePdfStyle(ctx.state.company?.invoice_pdf_style);
  const isDefault = selected === companyDefault;
  show(ctx.dom.advancedStyleSetDefaultBtn, ctx.state.mayWrite && !isDefault);
  show(ctx.dom.advancedStyleDefaultBadge, isDefault && selected !== 'standard');
}

export function setFormPdfStyle(ctx: FakturaContext, style: PdfStyle): void {
  const normalized = normalizePdfStyle(style);
  for (const radio of ctx.dom.form.querySelectorAll<HTMLInputElement>('input[name="pdf_style"]')) {
    radio.checked = radio.value === normalized;
  }
  syncAdvancedDefaultStyleAction(ctx);
}

export function logoLayoutSyncState(ctx: FakturaContext, dataUrl: string | null) {
  const orgnrText = ctx.state.company.orgnr
    ? t(`Org.nr. ${orgnummer(ctx.state.company.orgnr)}`, `Org. no. ${orgnummer(ctx.state.company.orgnr)}`)
    : t('Privatperson', 'Private individual');
  return {
    companyId: ctx.state.company.id,
    companyName: ctx.state.company.name,
    orgnrText,
    dataUrl,
    layout: ctx.state.company.logo_layout,
    writable: ctx.state.mayWrite,
  };
}

export function updateAdvancedLogoBadge(ctx: FakturaContext, dataUrl: string | null): void {
  if (dataUrl === null) {
    ctx.dom.advancedLogoCurrent.textContent = t('Ingen logo lastet opp', 'No logo uploaded');
    ctx.dom.advancedLogoCurrent.dataset.empty = 'true';
    return;
  }
  ctx.dom.advancedLogoCurrent.textContent = logoLayoutLabel(normalizeLogoLayout(ctx.state.company.logo_layout));
  delete ctx.dom.advancedLogoCurrent.dataset.empty;
}

export function handleLogoLayoutSaved(ctx: FakturaContext, nextLayout: LogoLayout, source: 'settings' | 'advanced'): void {
  ctx.state.company.logo_layout = nextLayout;
  updateAdvancedLogoBadge(ctx, ctx.state.currentLogoDataUrl);
  const state = logoLayoutSyncState(ctx, ctx.state.currentLogoDataUrl);
  if (source === 'settings') {
    ctx.widgets.advancedLogoLayoutPicker.sync(state);
  } else {
    ctx.widgets.logoLayoutPicker.sync(state);
  }
  ctx.widgets.previewDetail.clear();
}

export function activateTab(ctx: FakturaContext, requested: FakturaTab): void {
  const tab: FakturaTab = requested === 'ny' && !ctx.state.mayWrite ? 'fakturaer' : requested;
  if (ctx.state.activeTab === 'ny' && tab !== 'ny' && !el('#done-card').hidden) {
    // Når brukeren går videre etter en utstedt faktura, skal «Ny faktura»
    // åpne med et klart skjema neste gang fanen velges.
    ctx.actions.showStep('form');
  }
  ctx.state.activeTab = tab;
  for (const btn of ctx.dom.fakturaTabButtons) {
    const selected = btn.dataset.fakturaTab === tab;
    btn.setAttribute('aria-selected', String(selected));
    btn.tabIndex = selected ? 0 : -1;
  }
  show(el('#ny-faktura-section'), tab === 'ny');
  show(el('#faktura-workspace'), tab === 'fakturaer');
  show(el('#recurring-section'), tab === 'faste');
  show(el('#logo-section'), tab === 'logo');
}

// --- Fakturanummerering ----------------------------------------------------------

export function selectedSeriesFormat(ctx: FakturaContext): InvoiceNumberFormat {
  return ctx.dom.seriesFmtSeq.checked ? 'sequential' : 'year_sequence';
}

export function selectedSeriesSeparator(ctx: FakturaContext): InvoiceYearSeparator {
  return ctx.dom.seriesSeparatorSelect.value === '' ? '' : '-';
}

export function populateSeriesDigitsOptions(ctx: FakturaContext, 
  fmt: InvoiceNumberFormat,
  year: number,
  sep: InvoiceYearSeparator,
  desiredDigits: number,
): void {
  const allowed = fmt === 'year_sequence' ? YEAR_DIGIT_OPTIONS : SEQUENTIAL_DIGIT_OPTIONS;
  ctx.dom.seriesDigitsSelect.replaceChildren();
  for (const count of allowed) {
    const opt = document.createElement('option');
    opt.value = String(count);
    if (fmt === 'sequential' && count === 1) {
      opt.textContent = t(
        'Ingen nullutfylling (1, 2, 3 …)',
        'No zero-padding (1, 2, 3 …)',
      );
    } else {
      const example = formatInvoicePreview(fmt, 1, year, { digits: count, separator: sep });
      opt.textContent = t(`${count} sifre (${example})`, `${count} digits (${example})`);
    }
    ctx.dom.seriesDigitsSelect.append(opt);
  }
  const valid = allowed.includes(desiredDigits as never)
    ? desiredDigits
    : fmt === 'year_sequence'
      ? 4
      : 1;
  ctx.dom.seriesDigitsSelect.value = String(valid);
}

export function syncSeparatorLabels(ctx: FakturaContext, year: number, digits: number): void {
  const hyphenOpt = ctx.dom.seriesSeparatorSelect.querySelector<HTMLOptionElement>('option[value="-"]');
  const noneOpt = ctx.dom.seriesSeparatorSelect.querySelector<HTMLOptionElement>('option[value=""]');
  if (hyphenOpt !== null) {
    const ex = formatInvoicePreview('year_sequence', 1, year, { digits, separator: '-' });
    hyphenOpt.textContent = t(`Bindestrek (${ex})`, `Hyphen (${ex})`);
  }
  if (noneOpt !== null) {
    const ex = formatInvoicePreview('year_sequence', 1, year, { digits, separator: '' });
    noneOpt.textContent = t(`Ingen skilletegn (${ex})`, `No separator (${ex})`);
  }
}

export function renderSeriesPreviewAndBounds(ctx: FakturaContext, syncControlsFromServer: boolean): void {
  if (ctx.state.currentSeries === null) {
    show(ctx.dom.seriesPreview, false);
    return;
  }
  const fmt = selectedSeriesFormat(ctx);
  const year = ctx.state.currentSeries.current_year;
  const bounds = modeBounds(ctx.state.currentSeries, fmt);

  if (syncControlsFromServer) {
    ctx.dom.seriesSeparatorSelect.value = ctx.state.currentSeries.year_separator === '' ? '' : '-';
    populateSeriesDigitsOptions(ctx, fmt, year, selectedSeriesSeparator(ctx), bounds.digits);
    ctx.dom.seriesNextInput.value = String(bounds.nextNumber);
  } else {
    const currentDigits = Number(ctx.dom.seriesDigitsSelect.value) || bounds.digits;
    populateSeriesDigitsOptions(ctx, fmt, year, selectedSeriesSeparator(ctx), currentDigits);
  }

  const activeDigits = Number(ctx.dom.seriesDigitsSelect.value) || bounds.digits;
  const activeSep = selectedSeriesSeparator(ctx);
  syncSeparatorLabels(ctx, year, fmt === 'year_sequence' ? activeDigits : ctx.state.currentSeries.year_digits);

  ctx.dom.seriesExampleYear.textContent = formatInvoicePreview('year_sequence', 1, year, {
    digits: fmt === 'year_sequence' ? activeDigits : ctx.state.currentSeries.year_digits,
    separator: fmt === 'year_sequence' ? activeSep : ctx.state.currentSeries.year_separator,
  });
  const seqPreviewDigits =
    fmt === 'sequential' ? activeDigits : ctx.state.currentSeries.sequential_digits;
  ctx.dom.seriesExampleSeq.textContent =
    seqPreviewDigits > 1
      ? `${formatInvoicePreview('sequential', 1, year, { digits: seqPreviewDigits })}, ${formatInvoicePreview('sequential', 2, year, { digits: seqPreviewDigits })} …`
      : '1, 2, 3 …';

  show(ctx.dom.seriesSeparatorField, fmt === 'year_sequence');
  ctx.dom.seriesNextLabel.textContent =
    fmt === 'year_sequence'
      ? t(`Neste løpenummer i ${year}`, `Next sequence number in ${year}`)
      : t('Neste fakturanummer', 'Next invoice number');
  ctx.dom.seriesNextInput.min = String(bounds.minimumNextNumber);
  ctx.dom.seriesNextInput.disabled = !ctx.state.mayWrite;
  ctx.dom.seriesFmtYear.disabled = !ctx.state.mayWrite;
  ctx.dom.seriesFmtSeq.disabled = !ctx.state.mayWrite;
  ctx.dom.seriesDigitsSelect.disabled = !ctx.state.mayWrite;
  ctx.dom.seriesSeparatorSelect.disabled = !ctx.state.mayWrite;
  show(ctx.dom.seriesActions, ctx.state.mayWrite);

  const formatOpts = { digits: activeDigits, separator: activeSep };
  const parsed = Number(ctx.dom.seriesNextInput.value.trim());
  const previewSeq =
    Number.isInteger(parsed) && parsed >= bounds.minimumNextNumber ? parsed : bounds.nextNumber;
  const formattedNext = formatInvoicePreview(fmt, previewSeq, year, formatOpts);
  ctx.dom.seriesPreviewNumber.textContent = formattedNext;
  const unchanged =
    fmt === ctx.state.currentSeries.number_format &&
    previewSeq === ctx.state.currentSeries.next_number &&
    activeDigits === ctx.state.currentSeries.sequence_digits &&
    (fmt === 'sequential' || activeSep === ctx.state.currentSeries.year_separator);
  ctx.dom.seriesPreviewKid.textContent = unchanged
    ? ctx.state.currentSeries.next_payment_reference
    : t('Beregnes ved lagring', 'Calculated on save');
  show(ctx.dom.seriesPreview, true);

  if (bounds.highestIssued !== null) {
    const highestText = formatInvoicePreview(fmt, bounds.highestIssued, year, formatOpts);
    ctx.dom.seriesNextHint.textContent =
      fmt === 'year_sequence'
        ? t(
            `Høyeste utstedte i ${year} er ${highestText}. Minste tillatte løpenummer er ${bounds.minimumNextNumber}.`,
            `Highest issued in ${year} is ${highestText}. Minimum allowed sequence number is ${bounds.minimumNextNumber}.`,
          )
        : t(
            `Høyeste utstedte nummer er ${highestText}. Minste tillatte nummer er ${bounds.minimumNextNumber}.`,
            `Highest issued number is ${highestText}. Minimum allowed number is ${bounds.minimumNextNumber}.`,
          );
  } else {
    ctx.dom.seriesNextHint.textContent =
      fmt === 'year_sequence'
        ? t(
            `Ingen dokumenter utstedt i ${year}-serien ennå. Minste tillatte løpenummer er ${bounds.minimumNextNumber}.`,
            `No documents issued in the ${year} series yet. Minimum allowed sequence number is ${bounds.minimumNextNumber}.`,
          )
        : t(
            `Ingen dokumenter utstedt i fortløpende serie ennå. Minste tillatte nummer er ${bounds.minimumNextNumber}.`,
            `No documents issued in the sequential series yet. Minimum allowed number is ${bounds.minimumNextNumber}.`,
          );
  }
}

export async function refreshNumberSeries(ctx: FakturaContext): Promise<void> {
  try {
    ctx.state.currentSeries = await getInvoiceNumberSeries(ctx.state.company.id);
    ctx.dom.seriesFmtYear.checked = ctx.state.currentSeries.number_format === 'year_sequence';
    ctx.dom.seriesFmtSeq.checked = ctx.state.currentSeries.number_format === 'sequential';
    renderSeriesPreviewAndBounds(ctx, true);
  } catch {
    ctx.state.currentSeries = null;
    show(ctx.dom.seriesPreview, false);
  }
}

// --- Firmalogo -------------------------------------------------------------------

export function setLogoStatuses(ctx: FakturaContext, message: string, tone?: 'ok' | 'error'): void {
  setStatus(ctx.dom.logoStatus, message, tone);
  setStatus(ctx.dom.advancedLogoStatus, message, tone);
}

export function setLogoControlsBusy(ctx: FakturaContext, busy: boolean): void {
  ctx.dom.logoUploadBtn.disabled = busy;
  ctx.dom.logoDeleteBtn.disabled = busy;
  ctx.dom.logoEmptyDrop.disabled = busy;
  ctx.dom.advancedLogoUploadBtn.disabled = busy;
  ctx.dom.advancedLogoDeleteBtn.disabled = busy;
  ctx.dom.advancedLogoEmptyDrop.disabled = busy;
}

export function setLogoPreviewData(ctx: FakturaContext, dataUrl: string | null): void {
  if (ctx.state.currentLogoUrl !== null) {
    URL.revokeObjectURL(ctx.state.currentLogoUrl);
    ctx.state.currentLogoUrl = null;
  }
  ctx.state.currentLogoDataUrl = dataUrl;
  show(ctx.dom.logoActions, ctx.state.mayWrite);
  show(ctx.dom.advancedLogoDisclosure, ctx.state.mayWrite || dataUrl !== null);
  show(ctx.dom.advancedLogoActions, ctx.state.mayWrite);
  ctx.dom.logoSelectorName.textContent = ctx.state.company.name;
  ctx.dom.logoSelectorOrgnr.textContent = ctx.state.company.orgnr
    ? orgnummer(ctx.state.company.orgnr)
    : t('Privatperson', 'Private individual');
  const syncState = logoLayoutSyncState(ctx, dataUrl);
  ctx.widgets.logoLayoutPicker.sync(syncState);
  ctx.widgets.advancedLogoLayoutPicker.sync(syncState);
  updateAdvancedLogoBadge(ctx, dataUrl);
  if (dataUrl === null) {
    ctx.dom.logoPreviewBox.replaceChildren();
    ctx.dom.advancedLogoThumb.replaceChildren();
    show(ctx.dom.logoPreviewWrap, false);
    show(ctx.dom.logoDropHint, false);
    show(ctx.dom.logoEmptyDrop, ctx.state.mayWrite);
    show(ctx.dom.logoEmptyHint, !ctx.state.mayWrite);
    show(ctx.dom.logoDeleteBtn, false);
    show(ctx.dom.advancedLogoBar, false);
    show(ctx.dom.advancedLogoEmptyDrop, ctx.state.mayWrite);
    show(ctx.dom.advancedLogoDeleteBtn, false);
    ctx.dom.logoUploadBtn.textContent = t('Last opp firmalogo', 'Upload company logo');
    ctx.dom.advancedLogoUploadBtn.textContent = t('Last opp firmalogo', 'Upload company logo');
    return;
  }
  const previewImg = document.createElement('img');
  previewImg.alt = t('Gjeldende firmalogo', 'Current company logo');
  previewImg.src = dataUrl;
  ctx.dom.logoPreviewBox.replaceChildren(previewImg);
  const advancedThumbImg = document.createElement('img');
  advancedThumbImg.alt = t('Gjeldende firmalogo', 'Current company logo');
  advancedThumbImg.src = dataUrl;
  ctx.dom.advancedLogoThumb.replaceChildren(advancedThumbImg);
  renderCompanyAvatar(ctx.dom.logoSelectorAvatar, {
    name: ctx.state.company.name,
    dataUrl,
    showInitialsFallback: true,
  });
  show(ctx.dom.logoPreviewWrap, true);
  show(ctx.dom.logoDropHint, ctx.state.mayWrite);
  show(ctx.dom.logoEmptyDrop, false);
  show(ctx.dom.logoEmptyHint, false);
  show(ctx.dom.logoDeleteBtn, ctx.state.mayWrite);
  show(ctx.dom.advancedLogoBar, true);
  show(ctx.dom.advancedLogoEmptyDrop, false);
  show(ctx.dom.advancedLogoDeleteBtn, ctx.state.mayWrite);
  ctx.dom.logoUploadBtn.textContent = t('Bytt logo', 'Replace logo');
  ctx.dom.advancedLogoUploadBtn.textContent = t('Bytt logo', 'Replace logo');
}

export async function refreshLogo(ctx: FakturaContext): Promise<string | null> {
  show(ctx.dom.logoActions, ctx.state.mayWrite);
  if (!ctx.state.company.has_logo) {
    setLogoPreviewData(ctx, null);
    return null;
  }
  const blob = await fetchFakturaLogo(ctx.state.company.id);
  const dataUrl = blob === null ? null : await blobToLogoDataUrl(blob);
  setLogoPreviewData(ctx, dataUrl);
  return dataUrl;
}

export async function doUploadFakturaLogo(ctx: FakturaContext, file: File): Promise<void> {
  setLogoStatuses(ctx, '');
  if (file.size > MAX_LOGO_UPLOAD_BYTES) {
    setLogoStatuses(ctx, 
      t('Firmalogoen kan være maks 2 MB.', 'The company logo can be at most 2 MB.'),
    );
    return;
  }
  setLogoControlsBusy(ctx, true);
  ctx.dom.logoUploadBtn.textContent = t('Laster opp …', 'Uploading …');
  ctx.dom.advancedLogoUploadBtn.textContent = t('Laster opp …', 'Uploading …');
  try {
    const status = await uploadFakturaLogo(ctx.state.company.id, file);
    ctx.state.company.has_logo = status.has_logo ?? true;
    ctx.state.company.logo_version = status.logo_version ?? ctx.state.company.logo_version ?? '1';
    if (status.logo_layout !== undefined) ctx.state.company.logo_layout = status.logo_layout;
    ctx.dom.logoFileInput.value = '';
    const dataUrl = await refreshLogo(ctx);
    syncUploadedCompanyLogo(ctx.state.company, ctx.state.company.logo_version ?? null, dataUrl);
    ctx.widgets.previewDetail.clear();
    setLogoStatuses(ctx, 
      t(
        'Firmalogoen er lastet opp og legges på nye faktura-PDF-er og i selskapsvelgeren.',
        'Company logo uploaded and will appear on new invoice PDFs and in the company switcher.',
      ),
      'ok',
    );
  } catch (error: unknown) {
    ctx.dom.logoFileInput.value = '';
    const label = ctx.state.company.has_logo
      ? t('Bytt logo', 'Replace logo')
      : t('Last opp firmalogo', 'Upload company logo');
    ctx.dom.logoUploadBtn.textContent = label;
    ctx.dom.advancedLogoUploadBtn.textContent = label;
    setLogoStatuses(ctx, 
      error instanceof ApiError
        ? error.message
        : t('Kunne ikke laste opp logoen.', 'Could not upload the logo.'),
    );
  } finally {
    setLogoControlsBusy(ctx, false);
  }
}

export function openFakturaLogoPicker(ctx: FakturaContext): void {
  if (!ctx.state.mayWrite || ctx.dom.logoUploadBtn.disabled) return;
  ctx.dom.logoFileInput.click();
}

export function wireLogoDropzone(ctx: FakturaContext, zone: HTMLElement): void {
  zone.addEventListener('dragover', (event) => {
    if (!ctx.state.mayWrite) return;
    event.preventDefault();
    zone.dataset.dragover = 'true';
  });
  zone.addEventListener('dragleave', (event) => {
    if (!zone.contains(event.relatedTarget as Node | null)) {
      delete zone.dataset.dragover;
    }
  });
  zone.addEventListener('drop', (event) => {
    if (!ctx.state.mayWrite) return;
    event.preventDefault();
    delete zone.dataset.dragover;
    const dropped = event.dataTransfer?.files?.[0];
    if (dropped !== undefined) {
      void doUploadFakturaLogo(ctx, dropped);
    }
  });
}

export function deleteCurrentFakturaLogo(ctx: FakturaContext): void {
  if (
    !window.confirm(
      t(
        'Fjerne firmalogoen fra fremtidige faktura-PDF-er og selskapsvelgeren?',
        'Remove the company logo from future invoice PDFs and the company switcher?',
      ),
    )
  ) {
    return;
  }
  setLogoControlsBusy(ctx, true);
  setLogoStatuses(ctx, '');
  void deleteFakturaLogo(ctx.state.company.id)
    .then(() => {
      ctx.state.company.has_logo = false;
      ctx.state.company.logo_version = null;
      setLogoPreviewData(ctx, null);
      syncUploadedCompanyLogo(ctx.state.company, null, null);
      ctx.widgets.previewDetail.clear();
      setLogoStatuses(ctx, t('Firmalogoen er fjernet.', 'Company logo removed.'), 'ok');
    })
    .catch((error: unknown) => {
      setLogoStatuses(ctx, 
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke fjerne logoen.', 'Could not remove the logo.'),
      );
    })
    .finally(() => {
      setLogoControlsBusy(ctx, false);
    });
}

export function createSettingsWidgets(ctx: FakturaContext) {
  const advancedStylePreview = wirePdfStylePreview(ctx.dom.advancedStylePickerRoot, () => ({
  companyId: ctx.state.company?.id ?? null,
  selectedStyle: selectedFormPdfStyle(ctx),
  activeStyle: selectedFormPdfStyle(ctx),
  onChooseStyle: (chosen) => {
    setFormPdfStyle(ctx, chosen);
    ctx.actions.updateAdvancedSummary();
  },
  applyLabel: (chosen) =>
    t(`Bruk «${pdfStyleLabel(chosen)}» på fakturaen`, `Use "${pdfStyleLabel(chosen)}" on invoice`),
}));
  const settingsPdfStylePicker = mountCompanyPdfStylePicker(
  el<HTMLElement>('#settings-style-picker'),
  (nextStyle) => {
    ctx.state.company.invoice_pdf_style = nextStyle;
    if (ctx.state.editing === null) {
      setFormPdfStyle(ctx, nextStyle);
      ctx.actions.updateAdvancedSummary();
    } else {
      syncAdvancedDefaultStyleAction(ctx);
    }
    if (ctx.dom.advancedStyleStatus !== null) setStatus(ctx.dom.advancedStyleStatus, '');
  },
);
  const logoLayoutPicker = mountLogoLayoutPicker(
  el<HTMLElement>('#faktura-logo-layout-picker'),
  (nextLayout) => handleLogoLayoutSaved(ctx, nextLayout, 'settings'),
  { getPreviewStyle: () => normalizePdfStyle(ctx.state.company.invoice_pdf_style) },
);
  const advancedLogoLayoutPicker = mountLogoLayoutPicker(
  el<HTMLElement>('#advanced-logo-layout-picker'),
  (nextLayout) => handleLogoLayoutSaved(ctx, nextLayout, 'advanced'),
  { getPreviewStyle: () => selectedFormPdfStyle(ctx) },
);
  return {
    advancedStylePreview,
    settingsPdfStylePicker,
    logoLayoutPicker,
    advancedLogoLayoutPicker,
  };
}

export function bindSettingsLogoEvents(ctx: FakturaContext): void {
  ctx.dom.advancedStyleSetDefaultBtn.addEventListener('click', () => {
    if (!ctx.state.mayWrite || ctx.dom.advancedStyleSetDefaultBtn.disabled) return;
    const nextStyle = selectedFormPdfStyle(ctx);
    ctx.dom.advancedStyleSetDefaultBtn.disabled = true;
    if (ctx.dom.advancedStyleStatus !== null) setStatus(ctx.dom.advancedStyleStatus, '');
    void updateFakturaPdfStyle(ctx.state.company.id, nextStyle)
      .then((res) => {
        ctx.state.company.invoice_pdf_style = normalizePdfStyle(res.invoice_pdf_style ?? nextStyle);
        ctx.widgets.settingsPdfStylePicker.sync({
          companyId: ctx.state.company.id,
          style: ctx.state.company.invoice_pdf_style,
          writable: ctx.state.mayWrite,
        });
        syncAdvancedDefaultStyleAction(ctx);
        if (ctx.dom.advancedStyleStatus !== null) {
          setStatus(
            ctx.dom.advancedStyleStatus,
            t('Standard fakturautseende er lagret.', 'Default invoice style saved.'),
            'ok',
          );
        }
      })
      .catch((error: unknown) => {
        if (ctx.dom.advancedStyleStatus !== null) {
          setStatus(
            ctx.dom.advancedStyleStatus,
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
        ctx.dom.advancedStyleSetDefaultBtn.disabled = false;
      });
  });

  for (const btn of ctx.dom.fakturaTabButtons) {
    btn.addEventListener('click', () => {
      const target = btn.dataset.fakturaTab;
      if (target === 'ny' || target === 'fakturaer' || target === 'faste' || target === 'logo') {
        activateTab(ctx, target);
      }
    });
  }

  el('.faktura-tabs').addEventListener('keydown', (event: KeyboardEvent) => {
    const visibleTabs = ctx.dom.fakturaTabButtons.filter((btn) => !btn.hidden);
    if (visibleTabs.length === 0) return;
    const currentIndex = visibleTabs.indexOf(document.activeElement as HTMLButtonElement);
    if (currentIndex === -1) return;
    let nextIndex: number | null = null;
    if (event.key === 'ArrowRight') nextIndex = (currentIndex + 1) % visibleTabs.length;
    else if (event.key === 'ArrowLeft')
      nextIndex = (currentIndex - 1 + visibleTabs.length) % visibleTabs.length;
    else if (event.key === 'Home') nextIndex = 0;
    else if (event.key === 'End') nextIndex = visibleTabs.length - 1;
    if (nextIndex === null) return;
    event.preventDefault();
    const nextBtn = visibleTabs[nextIndex];
    const target = nextBtn.dataset.fakturaTab;
    if (target === 'ny' || target === 'fakturaer' || target === 'faste' || target === 'logo') {
      activateTab(ctx, target);
      nextBtn.focus();
    }
  });

  ctx.dom.seriesFmtYear.addEventListener('change', () => {
    setStatus(ctx.dom.seriesStatus, '');
    renderSeriesPreviewAndBounds(ctx, true);
  });

  ctx.dom.seriesFmtSeq.addEventListener('change', () => {
    setStatus(ctx.dom.seriesStatus, '');
    renderSeriesPreviewAndBounds(ctx, true);
  });

  ctx.dom.seriesDigitsSelect.addEventListener('change', () => {
    setStatus(ctx.dom.seriesStatus, '');
    renderSeriesPreviewAndBounds(ctx, false);
  });

  ctx.dom.seriesSeparatorSelect.addEventListener('change', () => {
    setStatus(ctx.dom.seriesStatus, '');
    renderSeriesPreviewAndBounds(ctx, false);
  });

  ctx.dom.seriesNextInput.addEventListener('input', () => {
    renderSeriesPreviewAndBounds(ctx, false);
  });

  ctx.dom.seriesForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!ctx.state.mayWrite || ctx.state.currentSeries === null) return;
    setStatus(ctx.dom.seriesStatus, '');
    const fmt = selectedSeriesFormat(ctx);
    const bounds = modeBounds(ctx.state.currentSeries, fmt);
    const activeDigits = Number(ctx.dom.seriesDigitsSelect.value) || bounds.digits;
    const activeSep = selectedSeriesSeparator(ctx);
    const checked = validateSeriesInput(
      ctx.dom.seriesNextInput.value,
      bounds.minimumNextNumber,
      fmt,
      ctx.state.currentSeries.current_year,
      { digits: activeDigits, separator: activeSep },
    );
    if (!checked.ok) {
      setStatus(ctx.dom.seriesStatus, checked.message);
      ctx.dom.seriesNextInput.focus();
      return;
    }
    const defaultLabel =
      ctx.dom.seriesSubmit.textContent ?? t('Lagre fakturanummerering', 'Save invoice numbering');
    ctx.dom.seriesSubmit.disabled = true;
    ctx.dom.seriesSubmit.textContent = t('Lagrer …', 'Saving …');
    const payload =
      fmt === 'year_sequence'
        ? {
            number_format: fmt,
            next_number: checked.value,
            sequence_digits: activeDigits,
            year_separator: activeSep,
          }
        : {
            number_format: fmt,
            next_number: checked.value,
            sequence_digits: activeDigits,
          };
    void updateInvoiceNumberSeries(ctx.state.company.id, payload)
      .then(async (updated) => {
        ctx.state.currentSeries = updated;
        ctx.dom.seriesFmtYear.checked = updated.number_format === 'year_sequence';
        ctx.dom.seriesFmtSeq.checked = updated.number_format === 'sequential';
        renderSeriesPreviewAndBounds(ctx, true);
        await ctx.actions.refreshKidPreview();
        setStatus(
          ctx.dom.seriesStatus,
          t(
            `Fakturanummereringen er oppdatert. Neste dokument får nummer ${updated.next_document_number}.`,
            `Invoice numbering updated. The next document will be numbered ${updated.next_document_number}.`,
          ),
          'ok',
        );
      })
      .catch((error: unknown) => {
        setStatus(
          ctx.dom.seriesStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Kunne ikke oppdatere fakturanummereringen.',
                'Could not update invoice numbering.',
              ),
        );
      })
      .finally(() => {
        ctx.dom.seriesSubmit.textContent = defaultLabel;
        ctx.dom.seriesSubmit.disabled = false;
      });
  });

  ctx.dom.logoUploadBtn.addEventListener('click', () => openFakturaLogoPicker(ctx));

  ctx.dom.logoEmptyDrop.addEventListener('click', () => openFakturaLogoPicker(ctx));

  ctx.dom.advancedLogoUploadBtn.addEventListener('click', () => openFakturaLogoPicker(ctx));

  ctx.dom.advancedLogoEmptyDrop.addEventListener('click', () => openFakturaLogoPicker(ctx));

  ctx.dom.logoFileInput.addEventListener('change', () => {
    const file = ctx.dom.logoFileInput.files?.[0];
    if (file !== undefined) {
      void doUploadFakturaLogo(ctx, file);
    }
  });

  wireLogoDropzone(ctx, ctx.dom.logoDropzone);

  wireLogoDropzone(ctx, ctx.dom.advancedLogoDropzone);

  ctx.dom.logoDeleteBtn.addEventListener('click', () => deleteCurrentFakturaLogo(ctx));

  ctx.dom.advancedLogoDeleteBtn.addEventListener('click', () => deleteCurrentFakturaLogo(ctx));
}
