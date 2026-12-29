/**
 * In-page feedback dialog controller mounted from BaseLayout.
 *
 * Lets any visitor or signed-in user send a bug report, improvement or feature
 * wish from any page without leaving what they are working on. Opened by the
 * floating bottom-right «Tilbakemelding» button, the «Gi tilbakemelding» button
 * inside the Help drawer (#hjelp-skuff), or «Gi tilbakemelding» in the Ctrl+K /
 * Cmd+K quick-jump palette.
 *
 * Sends directly to the public anonymous endpoint `POST /api/v1/tilbakemeldinger`
 * (docs/feedback.md). Zero network requests happen on page load. The returned
 * reference link is cleared on the dialog's `close` event because a reference
 * is a credential that can withdraw the item (docs/frontend-conventions.md).
 */

import { ApiError, attachFeedbackScreenshot, sendFeedback } from './api';
import { closeMenus } from './chrome';
import { reportUnexpectedError } from './clienterrors';
import { setStatus, show } from './dom';
import { currentFeedbackPage, feedbackPageWithContext, type FeedbackKind } from './feedback';
import { FeedbackScreenshotError, mountFeedbackScreenshot } from './feedback_screenshot';
import { t } from './i18n';
import { safePortalLinkUrl } from './links';

const DIALOG_ID = 'tilbakemelding-dialog';

/** Hidden debugging context (such as an analysis run id) attached on submit without showing in the UI. */
const hiddenContextByDialog = new WeakMap<HTMLDialogElement, string | null>();

function findDialog(): HTMLDialogElement | null {
  return document.getElementById(DIALOG_ID) as HTMLDialogElement | null;
}

function closeOtherDialogs(keep: HTMLDialogElement): void {
  for (const open of document.querySelectorAll<HTMLDialogElement>('dialog[open]')) {
    if (open !== keep) open.close();
  }
}

/**
 * Open the global in-page feedback dialog if mounted on this page.
 *
 * Returns `true` when the dialog was opened in place, or `false` when no
 * dialog is mounted (for example on minimal-chrome pages), so callers can fall
 * back to navigating to `/tilbakemelding/`.
 */
export function openFeedbackDialog(options?: {
  kind?: FeedbackKind;
  text?: string;
  context?: string | null;
}): boolean {
  const dialog = findDialog();
  if (dialog === null) return false;

  closeMenus();
  closeOtherDialogs(dialog);

  const hiddenContext = options?.context?.trim() ?? '';
  hiddenContextByDialog.set(dialog, hiddenContext === '' ? null : hiddenContext);

  if (options?.kind !== undefined) {
    const radio = dialog.querySelector<HTMLInputElement>(
      `input[name="kind"][value="${options.kind}"]`,
    );
    if (radio !== null) radio.checked = true;
  }

  const pageInput = dialog.querySelector<HTMLInputElement>('input[name="page"]');
  if (pageInput !== null && pageInput.dataset.touched !== '1') {
    pageInput.value = currentFeedbackPage(window.location.pathname) ?? '';
  }

  if (!dialog.open) dialog.showModal();

  const sentBox = dialog.querySelector<HTMLElement>('[data-fb-sent]');
  const textArea = dialog.querySelector<HTMLTextAreaElement>('textarea[name="text"]');
  // Never over something the person has begun to write.
  if (options?.text !== undefined && textArea !== null && textArea.value.trim() === '') {
    textArea.value = options.text;
  }
  if (sentBox !== null && !sentBox.hidden) {
    dialog.querySelector<HTMLButtonElement>('[data-fb-copy]')?.focus();
  } else {
    textArea?.focus();
  }
  return true;
}

export function initFeedbackWidget(): void {
  const dialog = findDialog();
  if (dialog === null || dialog.dataset.fbBound === '1') return;
  dialog.dataset.fbBound = '1';

  const form = dialog.querySelector<HTMLFormElement>('[data-fb-form]');
  const statusEl = dialog.querySelector<HTMLParagraphElement>('[data-fb-status]');
  const sendBtn = dialog.querySelector<HTMLButtonElement>('[data-fb-send]');
  const textArea = dialog.querySelector<HTMLTextAreaElement>('textarea[name="text"]');
  const emailInput = dialog.querySelector<HTMLInputElement>('input[name="contact_email"]');
  const pageInput = dialog.querySelector<HTMLInputElement>('input[name="page"]');
  const sentBox = dialog.querySelector<HTMLElement>('[data-fb-sent]');
  const sentNoteAnon = dialog.querySelector<HTMLElement>('[data-fb-note-anon]');
  const sentNoteEmail = dialog.querySelector<HTMLElement>('[data-fb-note-email]');
  const sentLink = dialog.querySelector<HTMLAnchorElement>('[data-fb-link]');
  const copyBtn = dialog.querySelector<HTMLButtonElement>('[data-fb-copy]');
  const anotherBtn = dialog.querySelector<HTMLButtonElement>('[data-fb-another]');

  if (
    form === null ||
    statusEl === null ||
    sendBtn === null ||
    textArea === null ||
    emailInput === null ||
    pageInput === null ||
    sentBox === null ||
    sentNoteAnon === null ||
    sentNoteEmail === null ||
    sentLink === null ||
    copyBtn === null ||
    anotherBtn === null
  ) {
    return;
  }

  const screenshot = mountFeedbackScreenshot({
    container: form,
    pasteTarget: dialog,
  });

  function chosenKind(): FeedbackKind {
    const checked = form!.querySelector<HTMLInputElement>('input[name="kind"]:checked');
    return (checked?.value ?? 'improvement') as FeedbackKind;
  }

  function resetToEmptyForm(): void {
    form!.reset();
    screenshot?.reset();
    hiddenContextByDialog.delete(dialog!);
    delete pageInput!.dataset.touched;
    pageInput!.value = currentFeedbackPage(window.location.pathname) ?? '';
    setStatus(statusEl!, '');
    // Clear the one-time reference link whenever leaving the receipt state.
    sentLink!.href = '/tilbakemelding/';
    sentLink!.textContent = '';
    show(sentBox!, false);
    show(form!, true);
  }

  pageInput.addEventListener('input', () => {
    pageInput.dataset.touched = '1';
  });

  // Delegated so triggers hydrated late from `<template data-auth-inn-template>`
  // (such as «Gi tilbakemelding» inside the contextual help drawer) work too.
  document.addEventListener('click', (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    if (target.closest('[data-feedback-trigger]') === null) return;
    event.preventDefault();
    event.stopPropagation();
    openFeedbackDialog();
  });

  for (const closeBtn of dialog.querySelectorAll<HTMLButtonElement>('[data-fb-close]')) {
    closeBtn.addEventListener('click', () => dialog.close());
  }

  // Backdrop click closes the dialog.
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });

  // Emptying the shown reference on close keeps the credential out of the DOM
  // once dismissed (Escape, backdrop, or «Lukk»), while preserving an unsent
  // draft in case the user closed the dialog by mistake.
  dialog.addEventListener('close', () => {
    if (!sentBox.hidden) resetToEmptyForm();
  });

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (sendBtn.disabled) return;
    const message = textArea.value.trim();
    if (message.length < 10) {
      setStatus(statusEl, 'Skriv litt mer, minst 10 tegn, så vi forstår hva det gjelder.');
      textArea.focus();
      statusEl.scrollIntoView?.({ block: 'nearest' });
      return;
    }
    const contactEmail = emailInput.value.trim() || null;
    sendBtn.disabled = true;
    sendBtn.textContent = t('Sender …', 'Sending …');
    setStatus(statusEl, '');
    void (async () => {
      try {
        const imagePayload = screenshot ? await screenshot.exportFile() : null;
        const answer = await sendFeedback({
          kind: chosenKind(),
          text: message,
          page: feedbackPageWithContext(
            pageInput.value.trim() || null,
            hiddenContextByDialog.get(dialog) ?? null,
          ),
          contact_email: contactEmail,
        });
        hiddenContextByDialog.delete(dialog);
        let screenshotError: string | null = null;
        if (imagePayload !== null) {
          try {
            await attachFeedbackScreenshot(answer.reference, imagePayload.blob, imagePayload.filename);
          } catch (uploadError: unknown) {
            if (!(uploadError instanceof ApiError)) {
              reportUnexpectedError(uploadError);
            }
            screenshotError =
              uploadError instanceof ApiError
                ? uploadError.message
                : t(
                    'Tilbakemeldingen ble sendt, men skjermbildet kunne ikke lastes opp.',
                    'The feedback was sent, but the screenshot could not be uploaded.',
                  );
          }
        }
        const safeUrl = safePortalLinkUrl(answer.url) ?? '/tilbakemelding/';
        sentLink.href = safeUrl;
        sentLink.textContent = safeUrl;
        show(sentNoteEmail, contactEmail !== null);
        show(sentNoteAnon, contactEmail === null);
        screenshot?.reset();
        show(form, false);
        show(sentBox, true);
        if (screenshotError !== null) {
          setStatus(statusEl, screenshotError);
        }
        copyBtn.focus();
      } catch (error: unknown) {
        if (!(error instanceof ApiError) && !(error instanceof FeedbackScreenshotError)) {
          reportUnexpectedError(error);
        }
        setStatus(
          statusEl,
          error instanceof ApiError || error instanceof FeedbackScreenshotError
            ? error.message
            : t(
                'Vi fikk ikke sendt tilbakemeldingen. Prøv en gang til.',
                'We could not send your feedback. Please try again.',
              ),
        );
        if (error instanceof ApiError && /e-?post|email/i.test(error.message)) {
          emailInput.focus();
        }
        statusEl.scrollIntoView?.({ block: 'nearest' });
      } finally {
        sendBtn.disabled = false;
        sendBtn.textContent = t('Send tilbakemelding', 'Send feedback');
      }
    })();
  });

  copyBtn.addEventListener('click', () => {
    if (!navigator.clipboard?.writeText) {
      window.getSelection()?.selectAllChildren(sentLink);
      return;
    }
    void navigator.clipboard.writeText(sentLink.href).then(
      () => setStatus(statusEl, 'Lenken er kopiert.', 'ok'),
      () => window.getSelection()?.selectAllChildren(sentLink),
    );
  });

  anotherBtn.addEventListener('click', () => {
    resetToEmptyForm();
    textArea.focus();
  });
}
