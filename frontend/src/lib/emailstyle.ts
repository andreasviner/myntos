/**
 * Shared controller and live «Vis eksempel» modal preview for outbound invoice,
 * quote, and reminder email styling (`invoice_email_style`) and email logo
 * placement (`email_logo_layout`).
 *
 * Used in `/faktura/#epost-utseende` and `/organisasjon/#epost-utseende`.
 */

import {
  ApiError,
  fetchFakturaEmailStyleExample,
  updateFakturaEmailStyle,
  type EmailLogoLayout,
  type EmailStylePreview,
  type PdfStyle,
} from './api';
import { setInputsDisabled, setStatus, show } from './dom';
import { currentLanguage, t } from './i18n';
import {
  EMAIL_LOGO_LAYOUT_VALUES,
  emailLogoLayoutLabel,
  mountLogoLayoutPicker,
  normalizeEmailLogoLayout,
  type LogoLayoutPickerHandle,
} from './logolayout';
import { DEFAULT_PDF_STYLE, normalizePdfStyle, PDF_STYLE_VALUES, pdfStyleLabel } from './pdfstyle';

const EMAIL_PREVIEW_DIALOG_ID = 'myntos-email-style-preview-dialog';
let activeSampleEmailCleanup: (() => void) | null = null;

interface EmailExampleDialogVariant<T extends string> {
  title: string;
  subtitle: string;
  switcherAriaLabel: string;
  values: readonly T[];
  initialValue: T;
  activeValue: T;
  labelOf: (value: T) => string;
  fetchPreview: (value: T) => Promise<EmailStylePreview>;
  frameTitle: (value: T) => string;
  onApply?: (value: T) => void;
  applyLabel?: (value: T) => string;
}

function openSampleEmailDialog<T extends string>(variant: EmailExampleDialogVariant<T>): void {
  activeSampleEmailCleanup?.();

  let existing = document.getElementById(EMAIL_PREVIEW_DIALOG_ID) as HTMLDialogElement | null;
  if (existing === null) {
    existing = document.createElement('dialog');
    existing.id = EMAIL_PREVIEW_DIALOG_ID;
    existing.className = 'pdf-style-preview-dialog';
    existing.setAttribute('aria-labelledby', `${EMAIL_PREVIEW_DIALOG_ID}-title`);
    const created = existing;
    created.addEventListener('click', (event) => {
      if (event.target === created) created.close();
    });
    document.body.append(created);
  }
  const dialog = existing;

  let currentValue: T = variant.initialValue;
  const activeValue: T = variant.activeValue;
  let ticket = 0;
  let frameRef: HTMLIFrameElement | null = null;

  const cleanup = (): void => {
    ticket += 1;
    if (frameRef !== null) {
      frameRef.srcdoc = '';
    }
    dialog.removeEventListener('close', cleanup);
    if (activeSampleEmailCleanup === cleanup) {
      activeSampleEmailCleanup = null;
    }
  };
  activeSampleEmailCleanup = cleanup;
  dialog.addEventListener('close', cleanup);

  // --- Header ---
  const head = document.createElement('div');
  head.className = 'pdf-style-preview-head';

  const titleWrap = document.createElement('div');
  const title = document.createElement('h2');
  title.id = `${EMAIL_PREVIEW_DIALOG_ID}-title`;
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

  const metaBar = document.createElement('div');
  metaBar.className = 'email-style-preview-meta';
  metaBar.hidden = true;
  const subjectSpan = document.createElement('span');
  const subjectStrong = document.createElement('strong');
  subjectStrong.setAttribute('data-no-translate', '');
  const replySpan = document.createElement('span');
  replySpan.setAttribute('data-no-translate', '');
  metaBar.append(subjectSpan, replySpan);

  const statusText = document.createElement('p');
  statusText.className = 'pdf-style-preview-state';

  const frame = document.createElement('iframe');
  frame.className = 'pdf-style-preview-frame';
  frame.setAttribute('sandbox', '');
  frame.setAttribute('referrerpolicy', 'no-referrer');
  frame.hidden = true;
  frameRef = frame;

  stage.append(metaBar, statusText, frame);

  // --- Footer ---
  const footer = document.createElement('div');
  footer.className = 'pdf-style-preview-footer';

  const footerNote = document.createElement('span');
  footerNote.className = 'card-hint';
  footerNote.style.margin = '0';
  footerNote.textContent = t(
    'Ingen e-post sendes fra forhåndsvisningen.',
    'No email is sent from this preview.',
  );

  const applyBtn = document.createElement('button');
  applyBtn.type = 'button';
  applyBtn.className = 'btn btn-primary btn-small';
  applyBtn.hidden = true;
  applyBtn.addEventListener('click', () => {
    variant.onApply?.(currentValue);
    dialog.close();
  });

  footer.append(footerNote, applyBtn);
  dialog.replaceChildren(head, tabs, stage, footer);

  const syncControls = (): void => {
    for (const [val, btn] of pillButtons) {
      btn.setAttribute('aria-pressed', String(val === currentValue));
    }
    const canApply = variant.onApply !== undefined && currentValue !== activeValue;
    show(applyBtn, canApply);
    if (canApply) {
      applyBtn.textContent = variant.applyLabel
        ? variant.applyLabel(currentValue)
        : t(`Bruk «${variant.labelOf(currentValue)}»`, `Use "${variant.labelOf(currentValue)}"`);
    }
  };

  const loadSample = async (val: T): Promise<void> => {
    const mine = ++ticket;
    const reloading = !frame.hidden;
    if (reloading) {
      frame.classList.add('is-reloading');
    } else {
      show(frame, false);
      show(metaBar, false);
      statusText.textContent = t('Lager eksempel-e-post …', 'Generating sample email …');
      show(statusText, true);
    }

    try {
      const preview = await variant.fetchPreview(val);
      if (mine !== ticket || !dialog.open) return;
      subjectStrong.textContent = preview.subject;
      subjectSpan.replaceChildren(
        document.createTextNode(t('Emne: ', 'Subject: ')),
        subjectStrong,
      );
      replySpan.textContent = preview.reply_to
        ? t(`Svar til: ${preview.reply_to}`, `Reply-To: ${preview.reply_to}`)
        : '';
      show(replySpan, Boolean(preview.reply_to));
      show(metaBar, true);
      frame.title = variant.frameTitle(val);
      frame.srcdoc = preview.html_body;
      frame.classList.remove('is-reloading');
      show(statusText, false);
      show(frame, true);
    } catch (error: unknown) {
      if (mine !== ticket || !dialog.open) return;
      frame.classList.remove('is-reloading');
      frame.srcdoc = '';
      show(frame, false);
      show(metaBar, false);
      statusText.textContent =
        error instanceof ApiError
          ? error.message
          : t('Vi fikk ikke laget eksempel-e-posten.', 'Could not generate the sample email.');
      show(statusText, true);
    }
  };

  syncControls();
  if (!dialog.open) {
    dialog.showModal();
  }
  void loadSample(currentValue);
}

export interface OpenEmailStyleExampleOptions {
  companyId: number;
  initialStyle: PdfStyle;
  activeStyle?: PdfStyle;
  logoLayout?: EmailLogoLayout;
  onChooseStyle?: (style: PdfStyle) => void;
}

/** Open a native `<dialog>` comparing all five outbound email styles with the company's branding. */
export function openEmailStyleExampleDialog(options: OpenEmailStyleExampleOptions): void {
  const initialStyle = normalizePdfStyle(options.initialStyle);
  const activeStyle = normalizePdfStyle(options.activeStyle ?? options.initialStyle);
  openSampleEmailDialog<PdfStyle>({
    title: t('Eksempel på faktura-e-post', 'Sample invoice email'),
    subtitle: t(
      'Viser hvordan faktura-, tilbuds- og purrings-e-poster ser ut for mottakeren med selskapets opplysninger og logo.',
      'Shows how invoice, quote, and reminder emails look to recipients with your company details and logo.',
    ),
    switcherAriaLabel: t('Velg e-poststil å forhåndsvise', 'Choose email style to preview'),
    values: PDF_STYLE_VALUES,
    initialValue: initialStyle,
    activeValue: activeStyle,
    labelOf: pdfStyleLabel,
    fetchPreview: (style) =>
      fetchFakturaEmailStyleExample(options.companyId, {
        style,
        logoLayout: options.logoLayout,
        language: currentLanguage(),
      }),
    frameTitle: (style) =>
      t(`Eksempel-e-post (${pdfStyleLabel(style)})`, `Sample email (${pdfStyleLabel(style)})`),
    onApply: options.onChooseStyle,
    applyLabel: (chosen) =>
      t(
        `Bruk «${pdfStyleLabel(chosen)}» for e-post`,
        `Use "${pdfStyleLabel(chosen)}" for email`,
      ),
  });
}

export interface OpenEmailLogoLayoutExampleOptions {
  companyId: number;
  style: PdfStyle;
  initialLayout: EmailLogoLayout;
  activeLayout?: EmailLogoLayout;
  onChooseLayout?: (layout: EmailLogoLayout) => void;
}

/** Open a native `<dialog>` comparing the five logo placements in the company's outbound email header. */
export function openEmailLogoLayoutExampleDialog(
  options: OpenEmailLogoLayoutExampleOptions,
): void {
  const style = normalizePdfStyle(options.style);
  const initialLayout = normalizeEmailLogoLayout(options.initialLayout);
  const activeLayout = normalizeEmailLogoLayout(options.activeLayout ?? initialLayout);
  openSampleEmailDialog<EmailLogoLayout>({
    title: t('Eksempel på firmalogo i e-post', 'Sample company logo in email'),
    subtitle: t(
      'Sammenlign plasseringen av logo og selskapsnavn øverst i utgående e-poster. Ingenting lagres eller sendes.',
      'Compare logo and company name placement at the top of outgoing emails. Nothing is saved or sent.',
    ),
    switcherAriaLabel: t(
      'Velg logoplassering i e-post å forhåndsvise',
      'Choose email logo placement to preview',
    ),
    values: EMAIL_LOGO_LAYOUT_VALUES,
    initialValue: initialLayout,
    activeValue: activeLayout,
    labelOf: emailLogoLayoutLabel,
    fetchPreview: (layout) =>
      fetchFakturaEmailStyleExample(options.companyId, {
        style,
        logoLayout: layout,
        language: currentLanguage(),
      }),
    frameTitle: (layout) =>
      t(
        `Eksempel-e-post (${emailLogoLayoutLabel(layout)})`,
        `Sample email (${emailLogoLayoutLabel(layout)})`,
      ),
    onApply: options.onChooseLayout,
  });
}

export interface EmailStyleSyncState {
  companyId: number;
  style: PdfStyle | string | null | undefined;
  logoLayout?: EmailLogoLayout | string | null | undefined;
  writable: boolean;
}

export interface CompanyEmailStylePickerHandle {
  sync: (state: EmailStyleSyncState) => void;
}

export function mountCompanyEmailStylePicker(
  root: HTMLElement,
  onSaved: (style: PdfStyle) => void,
): CompanyEmailStylePickerHandle {
  const radios = [...root.querySelectorAll<HTMLInputElement>('input[type="radio"][data-email-style]')];
  const statusEl = root.querySelector<HTMLElement>('[data-email-style-status]');
  const previewBtn = root.querySelector<HTMLButtonElement>('[data-email-style-preview]');

  let currentCompanyId: number | null = null;
  let currentStyle: PdfStyle = DEFAULT_PDF_STYLE;
  let currentLogoLayout: EmailLogoLayout = 'side_by_side';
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

    void updateFakturaEmailStyle(companyId, { invoice_email_style: nextStyle })
      .then((res) => {
        if (seq !== saveSeq || currentCompanyId !== companyId) return;
        currentStyle = normalizePdfStyle(res.invoice_email_style ?? nextStyle);
        applyChecked(currentStyle);
        onSaved(currentStyle);
        if (statusEl !== null) {
          setStatus(
            statusEl,
            t('Utseende på e-post er lagret.', 'Email style saved.'),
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
                  'Kunne ikke lagre utseende på e-post.',
                  'Could not save the email style.',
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

  if (previewBtn !== null) {
    previewBtn.addEventListener('click', () => {
      if (currentCompanyId === null || isSaving()) return;
      const openedCompanyId = currentCompanyId;
      openEmailStyleExampleDialog({
        companyId: openedCompanyId,
        initialStyle: currentStyle,
        activeStyle: currentStyle,
        logoLayout: currentLogoLayout,
        onChooseStyle: currentWritable
          ? (chosen) => {
              if (currentCompanyId === openedCompanyId) saveStyle(chosen);
            }
          : undefined,
      });
    });
  }

  function sync(state: EmailStyleSyncState): void {
    const companyChanged = currentCompanyId !== state.companyId;
    currentCompanyId = state.companyId;
    currentStyle = normalizePdfStyle(state.style);
    if (state.logoLayout !== undefined) {
      currentLogoLayout = normalizeEmailLogoLayout(state.logoLayout);
    }
    currentWritable = state.writable;
    if (companyChanged) {
      saveSeq += 1;
      inFlightSeq = null;
      if (statusEl !== null) setStatus(statusEl, '');
    }
    applyChecked(currentStyle);
    syncBusyState();
    if (previewBtn !== null) show(previewBtn, true);
  }

  for (const radio of radios) {
    radio.addEventListener('change', () => {
      if (!radio.checked) return;
      saveStyle(normalizePdfStyle(radio.value));
    });
  }

  return { sync };
}

/** Mount a `<LogoLayoutPicker />` configured for outbound email headers (`email_logo_layout`). */
export function mountCompanyEmailLogoPicker(
  root: HTMLElement,
  onSaved: (layout: EmailLogoLayout) => void,
  options?: { getPreviewStyle?: () => PdfStyle },
): LogoLayoutPickerHandle {
  return mountLogoLayoutPicker<EmailLogoLayout>(root, onSaved, {
    getPreviewStyle: options?.getPreviewStyle,
    normalize: normalizeEmailLogoLayout,
    labelOf: emailLogoLayoutLabel,
    saveLayout: async (companyId, layout) => {
      const res = await updateFakturaEmailStyle(companyId, { email_logo_layout: layout });
      return normalizeEmailLogoLayout(res.email_logo_layout ?? layout);
    },
    savedMessage: () => t('Logoplassering i e-post er lagret.', 'Email logo placement saved.'),
    onPreview: ({ companyId, style, currentLayout, onChooseLayout }) => {
      openEmailLogoLayoutExampleDialog({
        companyId,
        style,
        initialLayout: currentLayout,
        activeLayout: currentLayout,
        onChooseLayout,
      });
    },
  });
}
