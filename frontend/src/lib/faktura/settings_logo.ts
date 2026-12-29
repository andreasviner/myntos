/**
 * Invoice PDF style picker, email style picker, logo layout pickers, company logo upload/dropzone, and tabs.
 */
import {
  ApiError,
  deleteFakturaLogo,
  fetchFakturaLogo,
  updateFakturaPdfStyle,
  uploadFakturaLogo,
  type LogoLayout,
  type PdfStyle,
} from '../api';
import { syncUploadedCompanyLogo } from '../company';
import {
  blobToLogoDataUrl,
  isSafeLogoDataUrl,
  MAX_LOGO_UPLOAD_BYTES,
  renderCompanyAvatar,
} from '../companylogo';
import { el, setStatus, show } from '../dom';
import { mountCompanyEmailLogoPicker, mountCompanyEmailStylePicker } from '../emailstyle';
import { orgnummer } from '../format';
import { t } from '../i18n';
import {
  applySettingsSummaryBadge,
  invoiceEmailStyleSummaryBadge,
  invoiceLogoSummaryBadge,
  invoiceStyleSummaryBadge,
} from '../invoice-settings-summary';
import { logoLayoutLabel, mountLogoLayoutPicker, normalizeLogoLayout } from '../logolayout';
import {
  mountCompanyPdfStylePicker,
  normalizePdfStyle,
  pdfStyleLabel,
  wirePdfStylePreview,
} from '../pdfstyle';
import { setActiveCompany } from '../session';
import { clearRecurringPreview } from './recurring_preview';
import { bindSeriesEvents, refreshNumberSeries } from './settings_series';
import type { FakturaContext, FakturaTab } from './state';

export { refreshNumberSeries };

export function selectedFormPdfStyle(ctx: FakturaContext): PdfStyle {
  const checked = ctx.dom.form.querySelector<HTMLInputElement>('input[name="pdf_style"]:checked');
  return normalizePdfStyle(checked?.value);
}

export function syncAdvancedDefaultStyleAction(ctx: FakturaContext): void {
  const selected = selectedFormPdfStyle(ctx);
  const companyDefault = normalizePdfStyle(ctx.state.company?.invoice_pdf_style);
  const isDefault = selected === companyDefault;
  show(ctx.dom.advancedStyleSetDefaultBtn, ctx.state.mayWriteBooks && !isDefault);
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
    writable: ctx.state.mayWriteBooks,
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

export function paintSettingsSummaryLogoAndStyle(ctx: FakturaContext): void {
  applySettingsSummaryBadge('settings-summary-logo', invoiceLogoSummaryBadge(ctx.state.company));
  applySettingsSummaryBadge('settings-summary-utseende', invoiceStyleSummaryBadge(ctx.state.company));
  applySettingsSummaryBadge(
    'settings-summary-epost-utseende',
    invoiceEmailStyleSummaryBadge(ctx.state.company),
  );
}

/** Open a collapsed accordion row inside `/faktura/#innstillinger` and scroll to it. */
export function openSettingsAccordion(id: string, behavior: ScrollBehavior = 'auto'): void {
  const target = document.getElementById(id);
  if (target === null) return;
  if (target instanceof HTMLDetailsElement) {
    target.open = true;
  } else {
    const ancestor = target.closest('details');
    if (ancestor instanceof HTMLDetailsElement) ancestor.open = true;
  }
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  target.scrollIntoView({ behavior: reduced ? 'auto' : behavior, block: 'start' });
}

export function handleLogoLayoutSaved(ctx: FakturaContext, nextLayout: LogoLayout, source: 'settings' | 'advanced'): void {
  ctx.state.company.logo_layout = nextLayout;
  setActiveCompany(ctx.state.company);
  paintSettingsSummaryLogoAndStyle(ctx);
  updateAdvancedLogoBadge(ctx, ctx.state.currentLogoDataUrl);
  const state = logoLayoutSyncState(ctx, ctx.state.currentLogoDataUrl);
  if (source === 'settings') {
    ctx.widgets.advancedLogoLayoutPicker.sync(state);
  } else {
    ctx.widgets.logoLayoutPicker.sync(state);
  }
  if (ctx.state.company.email_logo_layout == null) {
    ctx.widgets.emailLogoLayoutPicker.sync({ ...state, layout: nextLayout });
    ctx.widgets.settingsEmailStylePicker.sync({
      companyId: ctx.state.company.id,
      style: ctx.state.company.invoice_email_style ?? ctx.state.company.invoice_pdf_style,
      logoLayout: nextLayout,
      writable: ctx.state.mayWriteBooks,
    });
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
  if (ctx.state.activeTab === 'faste' && tab !== 'faste') {
    clearRecurringPreview();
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

let logoPreviewSeq = 0;

export function setLogoPreviewData(ctx: FakturaContext, dataUrl: string | null): void {
  logoPreviewSeq += 1;
  const safeDataUrl = dataUrl !== null && isSafeLogoDataUrl(dataUrl) ? dataUrl : null;
  ctx.state.currentLogoDataUrl = safeDataUrl;
  show(ctx.dom.logoActions, ctx.state.mayWriteBooks);
  show(ctx.dom.advancedLogoDisclosure, ctx.state.mayWriteBooks || safeDataUrl !== null);
  show(ctx.dom.advancedLogoActions, ctx.state.mayWriteBooks);
  ctx.dom.logoSelectorName.textContent = ctx.state.company.name;
  ctx.dom.logoSelectorOrgnr.textContent = ctx.state.company.orgnr
    ? orgnummer(ctx.state.company.orgnr)
    : t('Privatperson', 'Private individual');
  const syncState = logoLayoutSyncState(ctx, safeDataUrl);
  ctx.widgets.logoLayoutPicker.sync(syncState);
  ctx.widgets.advancedLogoLayoutPicker.sync(syncState);
  ctx.widgets.emailLogoLayoutPicker.sync({
    ...syncState,
    layout: ctx.state.company.email_logo_layout ?? ctx.state.company.logo_layout,
  });
  updateAdvancedLogoBadge(ctx, safeDataUrl);
  paintSettingsSummaryLogoAndStyle(ctx);
  if (safeDataUrl === null) {
    ctx.dom.logoPreviewBox.replaceChildren();
    ctx.dom.advancedLogoThumb.replaceChildren();
    show(ctx.dom.logoPreviewWrap, false);
    show(ctx.dom.logoDropHint, false);
    show(ctx.dom.logoEmptyDrop, ctx.state.mayWriteBooks);
    show(ctx.dom.logoEmptyHint, !ctx.state.mayWriteBooks);
    show(ctx.dom.logoDeleteBtn, false);
    show(ctx.dom.advancedLogoBar, false);
    show(ctx.dom.advancedLogoEmptyDrop, ctx.state.mayWriteBooks);
    show(ctx.dom.advancedLogoDeleteBtn, false);
    ctx.dom.logoUploadBtn.textContent = t('Last opp firmalogo', 'Upload company logo');
    ctx.dom.advancedLogoUploadBtn.textContent = t('Last opp firmalogo', 'Upload company logo');
    return;
  }
  const previewImg = document.createElement('img');
  previewImg.alt = t('Gjeldende firmalogo', 'Current company logo');
  previewImg.src = safeDataUrl;
  ctx.dom.logoPreviewBox.replaceChildren(previewImg);
  const advancedThumbImg = document.createElement('img');
  advancedThumbImg.alt = t('Gjeldende firmalogo', 'Current company logo');
  advancedThumbImg.src = safeDataUrl;
  ctx.dom.advancedLogoThumb.replaceChildren(advancedThumbImg);
  renderCompanyAvatar(ctx.dom.logoSelectorAvatar, {
    name: ctx.state.company.name,
    dataUrl: safeDataUrl,
    showInitialsFallback: true,
  });
  show(ctx.dom.logoPreviewWrap, true);
  show(ctx.dom.logoDropHint, ctx.state.mayWriteBooks);
  show(ctx.dom.logoEmptyDrop, false);
  show(ctx.dom.logoEmptyHint, false);
  show(ctx.dom.logoDeleteBtn, ctx.state.mayWriteBooks);
  show(ctx.dom.advancedLogoBar, true);
  show(ctx.dom.advancedLogoEmptyDrop, false);
  show(ctx.dom.advancedLogoDeleteBtn, ctx.state.mayWriteBooks);
  ctx.dom.logoUploadBtn.textContent = t('Bytt logo', 'Replace logo');
  ctx.dom.advancedLogoUploadBtn.textContent = t('Bytt logo', 'Replace logo');
}

export async function refreshLogo(ctx: FakturaContext): Promise<string | null> {
  show(ctx.dom.logoActions, ctx.state.mayWriteBooks);
  const ticket = ++logoPreviewSeq;
  const companyId = ctx.state.company.id;
  if (!ctx.state.company.has_logo) {
    setLogoPreviewData(ctx, null);
    return null;
  }
  const blob = await fetchFakturaLogo(companyId);
  if (ticket !== logoPreviewSeq || ctx.state.company.id !== companyId) return ctx.state.currentLogoDataUrl;
  const dataUrl = blob === null ? null : await blobToLogoDataUrl(blob);
  if (ticket !== logoPreviewSeq || ctx.state.company.id !== companyId) return ctx.state.currentLogoDataUrl;
  setLogoPreviewData(ctx, dataUrl);
  return dataUrl;
}

export async function doUploadFakturaLogo(ctx: FakturaContext, file: File): Promise<void> {
  if (!ctx.state.mayWriteBooks || ctx.dom.logoUploadBtn.disabled) return;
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
    const dataUrl = await refreshLogo(ctx).catch(() => null);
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
  if (!ctx.state.mayWriteBooks || ctx.dom.logoUploadBtn.disabled) return;
  ctx.dom.logoFileInput.click();
}

export function wireLogoDropzone(ctx: FakturaContext, zone: HTMLElement): void {
  zone.addEventListener('dragover', (event) => {
    if (!ctx.state.mayWriteBooks) return;
    event.preventDefault();
    zone.dataset.dragover = 'true';
  });
  zone.addEventListener('dragleave', (event) => {
    if (!zone.contains(event.relatedTarget as Node | null)) {
      delete zone.dataset.dragover;
    }
  });
  zone.addEventListener('drop', (event) => {
    if (!ctx.state.mayWriteBooks) return;
    event.preventDefault();
    delete zone.dataset.dragover;
    const dropped = event.dataTransfer?.files?.[0];
    if (dropped !== undefined) {
      void doUploadFakturaLogo(ctx, dropped);
    }
  });
}

export function deleteCurrentFakturaLogo(ctx: FakturaContext): void {
  if (!ctx.state.mayWriteBooks || ctx.dom.logoDeleteBtn.disabled) return;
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
      setActiveCompany(ctx.state.company);
      if (ctx.state.company.invoice_email_style == null) {
        ctx.widgets.settingsEmailStylePicker.sync({
          companyId: ctx.state.company.id,
          style: nextStyle,
          logoLayout: ctx.state.company.email_logo_layout ?? ctx.state.company.logo_layout,
          writable: ctx.state.mayWriteBooks,
        });
      }
      paintSettingsSummaryLogoAndStyle(ctx);
      if (ctx.state.editing === null) {
        setFormPdfStyle(ctx, nextStyle);
        ctx.actions.updateAdvancedSummary();
      } else {
        syncAdvancedDefaultStyleAction(ctx);
      }
      if (ctx.dom.advancedStyleStatus !== null) setStatus(ctx.dom.advancedStyleStatus, '');
    },
  );
  const settingsEmailStylePicker = mountCompanyEmailStylePicker(
    el<HTMLElement>('#settings-email-style-picker'),
    (nextStyle) => {
      ctx.state.company.invoice_email_style = nextStyle;
      setActiveCompany(ctx.state.company);
      paintSettingsSummaryLogoAndStyle(ctx);
    },
  );
  const logoLayoutPicker = mountLogoLayoutPicker(
    el<HTMLElement>('#faktura-logo-layout-picker'),
    (nextLayout) => handleLogoLayoutSaved(ctx, nextLayout, 'settings'),
    { getPreviewStyle: () => normalizePdfStyle(ctx.state.company.invoice_pdf_style) },
  );
  const emailLogoLayoutPicker = mountCompanyEmailLogoPicker(
    el<HTMLElement>('#faktura-email-logo-layout-picker'),
    (nextLayout) => {
      ctx.state.company.email_logo_layout = nextLayout;
      setActiveCompany(ctx.state.company);
      ctx.widgets.settingsEmailStylePicker.sync({
        companyId: ctx.state.company.id,
        style: ctx.state.company.invoice_email_style ?? ctx.state.company.invoice_pdf_style,
        logoLayout: nextLayout,
        writable: ctx.state.mayWriteBooks,
      });
      paintSettingsSummaryLogoAndStyle(ctx);
    },
    {
      getPreviewStyle: () =>
        normalizePdfStyle(ctx.state.company.invoice_email_style ?? ctx.state.company.invoice_pdf_style),
    },
  );
  const advancedLogoLayoutPicker = mountLogoLayoutPicker(
    el<HTMLElement>('#advanced-logo-layout-picker'),
    (nextLayout) => handleLogoLayoutSaved(ctx, nextLayout, 'advanced'),
    { getPreviewStyle: () => selectedFormPdfStyle(ctx) },
  );
  return {
    advancedStylePreview,
    settingsPdfStylePicker,
    settingsEmailStylePicker,
    logoLayoutPicker,
    emailLogoLayoutPicker,
    advancedLogoLayoutPicker,
  };
}

export function bindSettingsLogoEvents(ctx: FakturaContext): void {
  ctx.dom.advancedStyleSetDefaultBtn.addEventListener('click', () => {
    if (!ctx.state.mayWriteBooks || ctx.dom.advancedStyleSetDefaultBtn.disabled) return;
    const nextStyle = selectedFormPdfStyle(ctx);
    ctx.dom.advancedStyleSetDefaultBtn.disabled = true;
    if (ctx.dom.advancedStyleStatus !== null) setStatus(ctx.dom.advancedStyleStatus, '');
    void updateFakturaPdfStyle(ctx.state.company.id, nextStyle)
      .then((res) => {
        ctx.state.company.invoice_pdf_style = normalizePdfStyle(res.invoice_pdf_style ?? nextStyle);
        setActiveCompany(ctx.state.company);
        paintSettingsSummaryLogoAndStyle(ctx);
        ctx.widgets.settingsPdfStylePicker.sync({
          companyId: ctx.state.company.id,
          style: ctx.state.company.invoice_pdf_style,
          writable: ctx.state.mayWriteBooks,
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

  bindSeriesEvents(ctx);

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

  // «Endre logo» inne i Utseende på faktura-PDF åpner Firmalogo-raden selv om ankeret allerede står i URL-en.
  for (const jump of el('#logo-section').querySelectorAll<HTMLAnchorElement>('a[data-org-jump]')) {
    jump.addEventListener('click', (event) => {
      const targetHash = jump.dataset.orgJump;
      if (!targetHash || !targetHash.startsWith('#')) return;
      event.preventDefault();
      openSettingsAccordion(targetHash.slice(1), 'smooth');
    });
  }
}
