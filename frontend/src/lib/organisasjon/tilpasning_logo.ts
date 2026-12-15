/**
 * Tilpasning summary pills, company logo upload/dropzone, PDF style & logo layout pickers, and KID editor.
 */

import { ApiError, type Company, deleteFakturaLogo, fetchFakturaLogo, type InvoiceNumberSeries, uploadFakturaLogo } from '../api';
import { syncUploadedCompanyLogo } from '../company';
import { blobToLogoDataUrl, MAX_LOGO_UPLOAD_BYTES, readCachedCompanyLogo, renderCompanyAvatar } from '../companylogo';
import { el, setStatus, show } from '../dom';
import { orgnummer } from '../format';
import { t } from '../i18n';
import { effectiveKidLength, normalizeKidFormat, normalizeKidModulus } from '../kid';
import { logoLayoutLabel, mountLogoLayoutPicker, normalizeLogoLayout } from '../logolayout';
import { mountKidSettingsEditor } from '../ocr_kid_settings';
import { mountCompanyPdfStylePicker, normalizePdfStyle, pdfStyleLabel } from '../pdfstyle';
import { setActiveCompany } from '../session';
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
  const orgLogoLayoutPicker = mountLogoLayoutPicker(
    el<HTMLElement>('#org-logo-layout-picker'),
    (nextLayout) => {
      if (ctx.state.selskap === null) return;
      ctx.state.selskap.logo_layout = nextLayout;
      ctx.state.companies = ctx.state.companies.map((item) =>
        item.id === ctx.state.selskap!.id ? { ...item, logo_layout: nextLayout } : item,
      );
      paintTilpasningSummaryStyle(ctx.state.selskap);
    },
    { getPreviewStyle: () => normalizePdfStyle(ctx.state.selskap?.invoice_pdf_style) },
  );

  function setTilpasningSummary(id: string, text: string, active: boolean): void {
    const badge = document.getElementById(id);
    if (badge === null) return;
    badge.textContent = text;
    if (active) badge.dataset.tone = 'active';
    else delete badge.dataset.tone;
  }

  function paintTilpasningSummaryLogo(company: Company): void {
    if (!company.has_logo) {
      setTilpasningSummary('tilpasning-summary-logo', t('Ingen logo', 'No logo'), false);
      return;
    }
    setTilpasningSummary('tilpasning-summary-logo', t('Lastet opp', 'Uploaded'), true);
  }

  function paintTilpasningSummaryStyle(company: Company): void {
    const style = normalizePdfStyle(company.invoice_pdf_style);
    const styleText = pdfStyleLabel(style);
    if (!company.has_logo) {
      setTilpasningSummary('tilpasning-summary-utseende', styleText, style !== 'standard');
      return;
    }
    const layout = normalizeLogoLayout(company.logo_layout);
    const layoutText = logoLayoutLabel(layout);
    setTilpasningSummary(
      'tilpasning-summary-utseende',
      `${styleText} · ${layoutText}`,
      style !== 'standard' || layout !== 'side_by_side',
    );
  }

  function paintTilpasningSummaryKid(company: Company): void {
    const accounts = company.bank_accounts;
    if (accounts.length === 0) {
      setTilpasningSummary('tilpasning-summary-kid', t('Ingen bankkonto', 'No bank account'), false);
      return;
    }
    const primary = accounts.find((konto) => konto.is_primary) ?? accounts[0]!;
    if (primary.ocr_enabled) {
      const fmt = normalizeKidFormat(primary.ocr_kid_format);
      const effLen = effectiveKidLength(fmt, primary.ocr_kid_length);
      const modLabel = normalizeKidModulus(primary.ocr_kid_modulus) === 'mod11' ? 'MOD11' : 'MOD10';
      const label =
        effLen !== null
          ? t(`OCR aktiv · ${effLen} siffer · ${modLabel}`, `OCR active · ${effLen} digits · ${modLabel}`)
          : t(`OCR aktiv · ${modLabel}`, `OCR active · ${modLabel}`);
      setTilpasningSummary('tilpasning-summary-kid', label, true);
      return;
    }
    const activeCount = accounts.filter((konto) => konto.ocr_enabled).length;
    if (activeCount > 0) {
      setTilpasningSummary(
        'tilpasning-summary-kid',
        activeCount === 1
          ? t('OCR aktiv på 1 konto', 'OCR active on 1 account')
          : t(`OCR aktiv på ${activeCount} kontoer`, `OCR active on ${activeCount} accounts`),
        true,
      );
      return;
    }
    setTilpasningSummary('tilpasning-summary-kid', t('OCR av', 'OCR off'), false);
  }

  function paintTilpasningSummarySeries(series: InvoiceNumberSeries | null): void {
    if (series === null) {
      setTilpasningSummary('tilpasning-summary-nummerserie', '–', false);
      return;
    }
    setTilpasningSummary(
      'tilpasning-summary-nummerserie',
      t(`Neste: ${series.next_document_number}`, `Next: ${series.next_document_number}`),
      false,
    );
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

  function paintOrgLogo(company: Company, dataUrl: string | null): void {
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
      dataUrl,
      layout: company.logo_layout,
      writable: canEdit,
    });
    if (dataUrl === null) {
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
    previewImg.src = dataUrl;
    orgLogoRamme.replaceChildren(previewImg);
    renderCompanyAvatar(orgLogoVelgerAvatar, {
      name: company.name,
      dataUrl,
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
    if (!company.has_logo) {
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
      });
  }

  async function doUploadOrgLogo(file: File): Promise<void> {
    const company = ctx.bokene();
    setStatus(orgLogoStatus, '');
    if (file.size > MAX_LOGO_UPLOAD_BYTES) {
      setStatus(
        orgLogoStatus,
        t('Firmalogoen kan være maks 2 MB.', 'The company logo may be at most 2 MB.'),
      );
      return;
    }
    orgLogoUploadBtn.disabled = true;
    orgLogoDeleteBtn.disabled = true;
    orgLogoEmptyDrop.disabled = true;
    orgLogoUploadBtn.textContent = t('Laster opp …', 'Uploading …');
    try {
      const uploaded = await uploadFakturaLogo(company.id, file);
      const blob = await fetchFakturaLogo(company.id);
      const dataUrl = blob === null ? null : await blobToLogoDataUrl(blob);
      const version = uploaded.logo_version ?? company.logo_version ?? '1';
      company.has_logo = uploaded.has_logo ?? true;
      company.logo_version = version;
      if (uploaded.logo_layout !== undefined) company.logo_layout = uploaded.logo_layout;
      ctx.state.companies = ctx.state.companies.map((item) =>
        item.id === company.id
          ? {
              ...item,
              has_logo: company.has_logo,
              logo_version: company.logo_version,
              logo_layout: company.logo_layout,
            }
          : item,
      );
      orgLogoFile.value = '';
      syncUploadedCompanyLogo(company, version, dataUrl);
      paintOrgLogo(company, dataUrl);
      void ctx.actions.loadOppsett(company, true);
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
      orgLogoUploadBtn.disabled = false;
      orgLogoDeleteBtn.disabled = false;
      orgLogoEmptyDrop.disabled = false;
    }
  }

  function openOrgLogoPicker(): void {
    if (!ctx.mayWrite() || orgLogoUploadBtn.disabled) return;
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
    if (!ctx.mayWrite()) return;
    event.preventDefault();
    orgLogoDropzone.dataset.dragover = 'true';
  });
  orgLogoDropzone.addEventListener('dragleave', (event) => {
    if (!orgLogoDropzone.contains(event.relatedTarget as Node | null)) {
      delete orgLogoDropzone.dataset.dragover;
    }
  });
  orgLogoDropzone.addEventListener('drop', (event) => {
    if (!ctx.mayWrite()) return;
    event.preventDefault();
    delete orgLogoDropzone.dataset.dragover;
    const dropped = event.dataTransfer?.files?.[0];
    if (dropped !== undefined) {
      void doUploadOrgLogo(dropped);
    }
  });

  orgLogoDeleteBtn.addEventListener('click', () => {
    const company = ctx.bokene();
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
    orgLogoDeleteBtn.disabled = true;
    orgLogoUploadBtn.disabled = true;
    orgLogoEmptyDrop.disabled = true;
    setStatus(orgLogoStatus, '');
    void deleteFakturaLogo(company.id)
      .then(() => {
        company.has_logo = false;
        company.logo_version = null;
        ctx.state.companies = ctx.state.companies.map((item) =>
          item.id === company.id ? { ...item, has_logo: false, logo_version: null } : item,
        );
        syncUploadedCompanyLogo(company, null, null);
        paintOrgLogo(company, null);
        void ctx.actions.loadOppsett(company, true);
        setStatus(orgLogoStatus, t('Firmalogoen er fjernet.', 'The company logo has been removed.'), 'ok');
      })
      .catch((error: unknown) => {
        setStatus(
          orgLogoStatus,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke fjerne logoen.', 'Could not remove the logo.'),
        );
      })
      .finally(() => {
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
    const kidHost = el<HTMLElement>('#org-kid-editor');
    if (ctx.state.orgKidController === null) {
      ctx.state.orgKidController = mountKidSettingsEditor(kidHost, {
        company,
        nextDocumentNumber: ctx.state.orgCurrentSeries?.next_document_number ?? null,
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
