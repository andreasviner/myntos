/**
 * Tilpasning summary pills, company logo upload/dropzone, PDF style & logo layout pickers, and KID editor.
 */

import { ApiError, type Company, deleteFakturaLogo, fetchFakturaLogo, type InvoiceNumberSeries, uploadFakturaLogo } from '../api';
import { syncUploadedCompanyLogo } from '../company';
import { blobToLogoDataUrl, isSafeLogoDataUrl, MAX_LOGO_UPLOAD_BYTES, readCachedCompanyLogo, renderCompanyAvatar } from '../companylogo';
import { el, setStatus, show } from '../dom';
import { mountCompanyEmailLogoPicker, mountCompanyEmailStylePicker } from '../emailstyle';
import { orgnummer } from '../format';
import { t } from '../i18n';
import {
  applySettingsSummaryBadge,
  invoiceEmailStyleSummaryBadge,
  invoiceKidSummaryBadge,
  invoiceLogoSummaryBadge,
  invoiceSeriesSummaryBadge,
  invoiceStyleSummaryBadge,
} from '../invoice-settings-summary';
import { mountLogoLayoutPicker } from '../logolayout';
import { mountKidSettingsEditor } from '../ocr_kid_settings';
import { mountCompanyPdfStylePicker, normalizePdfStyle } from '../pdfstyle';
import { canInCompany, setActiveCompany } from '../session';
import { type OrgContext } from './state';

export function createTilpasningLogo(ctx: OrgContext) {
  // --- Firmalogo -------------------------------------------------------------------

  const orgLogoStatus = el<HTMLParagraphElement>('#org-logo-status');
  const orgLogoActions = el<HTMLDivElement>('#org-logo-actions');
  const orgLogoDropzone = el<HTMLDivElement>('#org-logo-dropzone');
  const orgLogoPreview = el<HTMLDivElement>('#org-logo-preview');
  const orgLogoRamme = el<HTMLDivElement>('#org-logo-ramme');
  const orgLogoVelgerAvatar = el<HTMLSpanElement>('#org-logo-velger-avatar');
  const orgLogoVelgerNavn = el<HTMLElement>('#org-logo-velger-navn');
  const orgLogoVelgerOrgnr = el<HTMLElement>('#org-logo-velger-orgnr');
  const orgLogoDropHint = el<HTMLSpanElement>('#org-logo-drop-hint');
  const orgLogoEmptyDrop = el<HTMLButtonElement>('#org-logo-empty-drop');
  const orgLogoTom = el<HTMLParagraphElement>('#org-logo-tom');
  const orgLogoFile = el<HTMLInputElement>('#org-logo-file');
  const orgLogoUploadBtn = el<HTMLButtonElement>('#org-logo-upload');
  const orgLogoDeleteBtn = el<HTMLButtonElement>('#org-logo-delete');
  let currentLogoCompanyId: number | null = null;
  let currentLogoDataUrl: string | null = null;

  const orgLogoLayoutPicker = mountLogoLayoutPicker(
    el<HTMLElement>('#org-logo-layout-picker'),
    (nextLayout) => {
      if (ctx.state.selskap === null) return;
      ctx.state.selskap.logo_layout = nextLayout;
      ctx.state.companies = ctx.state.companies.map((item) =>
        item.id === ctx.state.selskap!.id ? { ...item, logo_layout: nextLayout } : item,
      );
      setActiveCompany(ctx.state.selskap);
      if (ctx.state.selskap.email_logo_layout == null) {
        const safeLogo =
          currentLogoCompanyId === ctx.state.selskap.id && isSafeLogoDataUrl(currentLogoDataUrl)
            ? currentLogoDataUrl
            : null;
        orgEmailLogoLayoutPicker.sync({
          companyId: ctx.state.selskap.id,
          companyName: ctx.state.selskap.name,
          orgnrText: ctx.state.selskap.orgnr
            ? `Org.nr. ${orgnummer(ctx.state.selskap.orgnr)}`
            : 'Privatperson',
          dataUrl: safeLogo,
          layout: nextLayout,
          writable: ctx.mayWrite(),
        });
        orgEmailStylePicker.sync({
          companyId: ctx.state.selskap.id,
          style: ctx.state.selskap.invoice_email_style ?? ctx.state.selskap.invoice_pdf_style,
          logoLayout: nextLayout,
          writable: ctx.mayWrite(),
        });
      }
      paintTilpasningSummaryStyle(ctx.state.selskap);
    },
    { getPreviewStyle: () => normalizePdfStyle(ctx.state.selskap?.invoice_pdf_style) },
  );
  const orgEmailLogoLayoutPicker = mountCompanyEmailLogoPicker(
    el<HTMLElement>('#org-email-logo-layout-picker'),
    (nextLayout) => {
      if (ctx.state.selskap === null) return;
      ctx.state.selskap.email_logo_layout = nextLayout;
      ctx.state.companies = ctx.state.companies.map((item) =>
        item.id === ctx.state.selskap!.id ? { ...item, email_logo_layout: nextLayout } : item,
      );
      setActiveCompany(ctx.state.selskap);
      orgEmailStylePicker.sync({
        companyId: ctx.state.selskap.id,
        style: ctx.state.selskap.invoice_email_style ?? ctx.state.selskap.invoice_pdf_style,
        logoLayout: nextLayout,
        writable: ctx.mayWrite(),
      });
      paintTilpasningSummaryStyle(ctx.state.selskap);
    },
    {
      getPreviewStyle: () =>
        normalizePdfStyle(
          ctx.state.selskap?.invoice_email_style ?? ctx.state.selskap?.invoice_pdf_style,
        ),
    },
  );

  function setTilpasningSummary(id: string, text: string, active: boolean): void {
    applySettingsSummaryBadge(id, { text, active });
  }

  function paintTilpasningSummaryLogo(company: Company): void {
    applySettingsSummaryBadge('tilpasning-summary-logo', invoiceLogoSummaryBadge(company));
  }

  function paintTilpasningSummaryStyle(company: Company): void {
    applySettingsSummaryBadge('tilpasning-summary-utseende', invoiceStyleSummaryBadge(company));
    applySettingsSummaryBadge(
      'tilpasning-summary-epost-utseende',
      invoiceEmailStyleSummaryBadge(company),
    );
  }

  function paintTilpasningSummaryKid(company: Company): void {
    applySettingsSummaryBadge('tilpasning-summary-kid', invoiceKidSummaryBadge(company));
  }

  function paintTilpasningSummarySeries(series: InvoiceNumberSeries | null): void {
    applySettingsSummaryBadge('tilpasning-summary-nummerserie', invoiceSeriesSummaryBadge(series));
  }

  function paintTilpasningSummaryPurreplan(plan: {
    enabled: boolean;
    reminder_days_after_due: number;
    purring_days_after_due: number;
    inkassovarsel_days_after_due: number;
  }): void {
    if (!plan.enabled) {
      setTilpasningSummary('tilpasning-summary-purreplan', t('Av', 'Off'), false);
      return;
    }
    setTilpasningSummary(
      'tilpasning-summary-purreplan',
      t(
        `Aktiv · ${plan.reminder_days_after_due}/${plan.purring_days_after_due}/${plan.inkassovarsel_days_after_due} d`,
        `Active · ${plan.reminder_days_after_due}/${plan.purring_days_after_due}/${plan.inkassovarsel_days_after_due} d`,
      ),
      true,
    );
  }

  let orgLogoLoadSeq = 0;
  let logoBusy = false;

  function paintOrgLogo(company: Company, dataUrl: string | null): void {
    const safeDataUrl = isSafeLogoDataUrl(dataUrl) ? dataUrl : null;
    currentLogoCompanyId = company.id;
    currentLogoDataUrl = safeDataUrl;
    paintTilpasningSummaryLogo(company);
    paintTilpasningSummaryStyle(company);
    const canEdit = ctx.mayWrite();
    show(orgLogoActions, canEdit);
    orgLogoVelgerNavn.textContent = company.name;
    const orgnrText = company.orgnr ? `Org.nr. ${orgnummer(company.orgnr)}` : 'Privatperson';
    orgLogoVelgerOrgnr.textContent = company.orgnr
      ? orgnummer(company.orgnr)
      : 'Privatperson';
    orgLogoLayoutPicker.sync({
      companyId: company.id,
      companyName: company.name,
      orgnrText,
      dataUrl: safeDataUrl,
      layout: company.logo_layout,
      writable: canEdit,
    });
    orgEmailLogoLayoutPicker.sync({
      companyId: company.id,
      companyName: company.name,
      orgnrText,
      dataUrl: safeDataUrl,
      layout: company.email_logo_layout ?? company.logo_layout,
      writable: canEdit,
    });
    if (safeDataUrl === null) {
      orgLogoRamme.replaceChildren();
      show(orgLogoPreview, false);
      show(orgLogoDropHint, false);
      show(orgLogoEmptyDrop, canEdit);
      show(orgLogoTom, !canEdit);
      show(orgLogoDeleteBtn, false);
      orgLogoUploadBtn.textContent = t('Last opp firmalogo', 'Upload company logo');
      return;
    }
    const previewImg = document.createElement('img');
    previewImg.alt = t('Gjeldende firmalogo', 'Current company logo');
    previewImg.src = safeDataUrl;
    orgLogoRamme.replaceChildren(previewImg);
    renderCompanyAvatar(orgLogoVelgerAvatar, {
      name: company.name,
      dataUrl: safeDataUrl,
      showInitialsFallback: true,
    });
    show(orgLogoPreview, true);
    show(orgLogoDropHint, canEdit);
    show(orgLogoEmptyDrop, false);
    show(orgLogoTom, false);
    show(orgLogoDeleteBtn, canEdit);
    orgLogoUploadBtn.textContent = t('Bytt logo', 'Replace logo');
  }

  function showLogo(company: Company): void {
    const seq = ++orgLogoLoadSeq;
    if (
      !company.has_logo ||
      (!canInCompany(company, 'ledger:read') && !canInCompany(company, 'quotes:read'))
    ) {
      paintOrgLogo(company, null);
      return;
    }
    const cached =
      company.logo_version != null
        ? readCachedCompanyLogo(company.id, company.logo_version)
        : null;
    if (cached !== null) {
      paintOrgLogo(company, cached);
      return;
    }
    paintOrgLogo(company, null);
    void fetchFakturaLogo(company.id)
      .then((blob) => (blob === null ? null : blobToLogoDataUrl(blob)))
      .then((dataUrl) => {
        if (seq !== orgLogoLoadSeq || ctx.state.selskap?.id !== company.id) return;
        paintOrgLogo(company, dataUrl);
      })
      .catch(() => undefined);
  }

  async function doUploadOrgLogo(file: File): Promise<void> {
    if (logoBusy || !ctx.mayWrite() || ctx.state.selskap === null) return;
    const company = ctx.state.selskap;
    const companyId = company.id;
    setStatus(orgLogoStatus, '');
    if (file.size > MAX_LOGO_UPLOAD_BYTES) {
      setStatus(
        orgLogoStatus,
        t('Firmalogoen kan være maks 2 MB.', 'The company logo may be at most 2 MB.'),
      );
      return;
    }
    logoBusy = true;
    orgLogoUploadBtn.disabled = true;
    orgLogoDeleteBtn.disabled = true;
    orgLogoEmptyDrop.disabled = true;
    orgLogoUploadBtn.textContent = t('Laster opp …', 'Uploading …');
    try {
      const uploaded = await uploadFakturaLogo(companyId, file);
      // Upload succeeded; never report a follow-up preview GET failure as a
      // failed upload (`docs/frontend-conventions.md`).
      const dataUrl = await fetchFakturaLogo(companyId)
        .then((blob) => (blob === null ? null : blobToLogoDataUrl(blob)))
        .catch(() => null);
      const latestCompany =
        ctx.state.companies.find((item) => item.id === companyId) ?? company;
      const version = uploaded.logo_version ?? latestCompany.logo_version ?? '1';
      const updatedCompany: Company = {
        ...latestCompany,
        has_logo: uploaded.has_logo ?? true,
        logo_version: version,
        ...(uploaded.logo_layout !== undefined ? { logo_layout: uploaded.logo_layout } : {}),
      };
      ctx.nyttSelskap(updatedCompany);
      orgLogoFile.value = '';
      if (ctx.state.selskap?.id !== companyId) return;
      orgLogoLoadSeq += 1;
      syncUploadedCompanyLogo(updatedCompany, version, dataUrl);
      paintOrgLogo(updatedCompany, dataUrl);
      void ctx.actions.loadOppsett(updatedCompany, true);
      setStatus(
        orgLogoStatus,
        t(
          'Firmalogoen er lastet opp og vises på nye fakturaer og i selskapsvelgeren.',
          'The company logo has been uploaded and will appear on new invoices and in the company selector.',
        ),
        'ok',
      );
    } catch (error: unknown) {
      orgLogoFile.value = '';
      if (ctx.state.selskap?.id !== companyId) return;
      orgLogoUploadBtn.textContent = company.has_logo
        ? t('Bytt logo', 'Replace logo')
        : t('Last opp firmalogo', 'Upload company logo');
      setStatus(
        orgLogoStatus,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke laste opp logoen.', 'Could not upload the logo.'),
      );
    } finally {
      logoBusy = false;
      orgLogoUploadBtn.disabled = false;
      orgLogoDeleteBtn.disabled = false;
      orgLogoEmptyDrop.disabled = false;
    }
  }

  function openOrgLogoPicker(): void {
    if (logoBusy || !ctx.mayWrite() || orgLogoUploadBtn.disabled) return;
    orgLogoFile.click();
  }

  orgLogoUploadBtn.addEventListener('click', openOrgLogoPicker);
  orgLogoEmptyDrop.addEventListener('click', openOrgLogoPicker);

  orgLogoFile.addEventListener('change', () => {
    const file = orgLogoFile.files?.[0];
    if (file !== undefined) {
      void doUploadOrgLogo(file);
    }
  });

  orgLogoDropzone.addEventListener('dragover', (event) => {
    if (logoBusy || !ctx.mayWrite()) return;
    event.preventDefault();
    orgLogoDropzone.dataset.dragover = 'true';
  });
  orgLogoDropzone.addEventListener('dragleave', (event) => {
    if (!orgLogoDropzone.contains(event.relatedTarget as Node | null)) {
      delete orgLogoDropzone.dataset.dragover;
    }
  });
  orgLogoDropzone.addEventListener('drop', (event) => {
    if (logoBusy || !ctx.mayWrite()) return;
    event.preventDefault();
    delete orgLogoDropzone.dataset.dragover;
    const dropped = event.dataTransfer?.files?.[0];
    if (dropped !== undefined) {
      void doUploadOrgLogo(dropped);
    }
  });

  orgLogoDeleteBtn.addEventListener('click', () => {
    if (logoBusy || !ctx.mayWrite() || ctx.state.selskap === null) return;
    const company = ctx.state.selskap;
    const companyId = company.id;
    if (
      !window.confirm(
        t(
          'Fjerne firmalogoen fra fremtidige fakturaer og selskapsvelgeren?',
          'Remove the company logo from future invoices and the company switcher?',
        ),
      )
    ) {
      return;
    }
    logoBusy = true;
    orgLogoDeleteBtn.disabled = true;
    orgLogoUploadBtn.disabled = true;
    orgLogoEmptyDrop.disabled = true;
    setStatus(orgLogoStatus, '');
    void deleteFakturaLogo(companyId)
      .then(() => {
        const latestCompany =
          ctx.state.companies.find((item) => item.id === companyId) ?? company;
        const updatedCompany: Company = {
          ...latestCompany,
          has_logo: false,
          logo_version: null,
        };
        ctx.nyttSelskap(updatedCompany);
        if (ctx.state.selskap?.id !== companyId) return;
        orgLogoLoadSeq += 1;
        syncUploadedCompanyLogo(updatedCompany, null, null);
        paintOrgLogo(updatedCompany, null);
        void ctx.actions.loadOppsett(updatedCompany, true);
        setStatus(orgLogoStatus, t('Firmalogoen er fjernet.', 'The company logo has been removed.'), 'ok');
      })
      .catch((error: unknown) => {
        if (ctx.state.selskap?.id !== companyId) return;
        setStatus(
          orgLogoStatus,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke fjerne logoen.', 'Could not remove the logo.'),
        );
      })
      .finally(() => {
        logoBusy = false;
        orgLogoDeleteBtn.disabled = false;
        orgLogoUploadBtn.disabled = false;
        orgLogoEmptyDrop.disabled = false;
      });
  });

  // --- Tilpasning (PDF-stil, KID/OCR, fakturanummerering, purreplan, landbruk) ---

  const orgPdfStylePicker = mountCompanyPdfStylePicker(
    el<HTMLElement>('#org-style-picker'),
    (nextStyle) => {
      if (ctx.state.selskap === null) return;
      ctx.state.selskap.invoice_pdf_style = nextStyle;
      ctx.state.companies = ctx.state.companies.map((item) =>
        item.id === ctx.state.selskap!.id ? { ...item, invoice_pdf_style: nextStyle } : item,
      );
      setActiveCompany(ctx.state.selskap);
      if (ctx.state.selskap.invoice_email_style == null) {
        orgEmailStylePicker.sync({
          companyId: ctx.state.selskap.id,
          style: nextStyle,
          logoLayout: ctx.state.selskap.email_logo_layout ?? ctx.state.selskap.logo_layout,
          writable: ctx.mayWrite(),
        });
      }
      paintTilpasningSummaryStyle(ctx.state.selskap);
    },
  );
  const orgEmailStylePicker = mountCompanyEmailStylePicker(
    el<HTMLElement>('#org-email-style-picker'),
    (nextStyle) => {
      if (ctx.state.selskap === null) return;
      ctx.state.selskap.invoice_email_style = nextStyle;
      ctx.state.companies = ctx.state.companies.map((item) =>
        item.id === ctx.state.selskap!.id ? { ...item, invoice_email_style: nextStyle } : item,
      );
      setActiveCompany(ctx.state.selskap);
      paintTilpasningSummaryStyle(ctx.state.selskap);
    },
  );


  function syncTilpasningFromCompany(company: Company): void {
    paintTilpasningSummaryLogo(company);
    paintTilpasningSummaryStyle(company);
    paintTilpasningSummaryKid(company);
    orgPdfStylePicker.sync({
      companyId: company.id,
      style: company.invoice_pdf_style,
      writable: ctx.mayWrite(),
    });
    orgEmailStylePicker.sync({
      companyId: company.id,
      style: company.invoice_email_style ?? company.invoice_pdf_style,
      logoLayout: company.email_logo_layout ?? company.logo_layout,
      writable: ctx.mayWrite(),
    });
    const kidHost = el<HTMLElement>('#org-kid-editor');
    if (ctx.state.orgKidController === null) {
      ctx.state.orgKidController = mountKidSettingsEditor(kidHost, {
        company,
        nextDocumentNumber: ctx.state.orgCurrentSeries?.next_document_number ?? null,
        prefix: ctx.state.orgCurrentSeries?.prefix ?? '',
        mode: 'inline',
        showGuideLink: true,
        showManageAccountsLink: false,
        onSaved: async (saved) => {
          ctx.nyttSelskap(saved);
          ctx.actions.showKontoer(saved);
          void ctx.actions.loadOppsett(saved, true);
          if (ctx.state.selskap?.id === saved.id) {
            await ctx.actions.loadOrgNumberSeries(saved, true);
          }
        },
      });
    } else {
      ctx.state.orgKidController.updateCompany(company);
    }
  }

  return {
    setTilpasningSummary,
    paintTilpasningSummarySeries,
    paintTilpasningSummaryPurreplan,
    showLogo,
    syncTilpasningFromCompany,
  };
}
