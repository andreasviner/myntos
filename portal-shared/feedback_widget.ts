/**
 * Shared client interaction controller for the portal FeedbackWidget modal
 * (`ansatt.myntos.no`, `timelister.myntos.no`).
 */

import type { FeedbackKind, FeedbackPayload, FeedbackReceipt } from './api_core';

export interface FeedbackWidgetDeps {
  sendFeedback: (payload: FeedbackPayload) => Promise<FeedbackReceipt>;
  isApiError: (error: unknown) => error is Error;
}

/** Validate a receipt URL returned by the API so it stays on the trusted feedback origin. */
export function safeFeedbackUrl(raw: string | null | undefined, defaultUrl: string): string {
  if (!raw) return defaultUrl;
  if (/[\u0000-\u001f\u007f]/.test(raw)) return defaultUrl;
  const trimmed = raw.trim();
  if (!trimmed || trimmed.includes('\\') || /%5c/i.test(trimmed)) return defaultUrl;
  try {
    const base = new URL(defaultUrl);
    const parsed = new URL(trimmed, base);
    if (
      (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') ||
      parsed.origin !== base.origin ||
      parsed.username !== '' ||
      parsed.password !== '' ||
      parsed.pathname.startsWith('//') ||
      parsed.pathname.includes('\\')
    ) {
      return defaultUrl;
    }
    return parsed.href;
  } catch {
    return defaultUrl;
  }
}

export function initFeedbackWidget(deps: FeedbackWidgetDeps): void {
  const dialog = document.getElementById('tilbakemelding-dialog') as HTMLDialogElement | null;
  if (dialog === null || dialog.dataset.fbBound === '1') return;
  dialog.dataset.fbBound = '1';

  const portalHost = (dialog.dataset.portalHost ?? '').replace(/\/+$/, '');
  const defaultUrl = dialog.dataset.feedbackUrl ?? 'https://myntos.no/tilbakemelding/';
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

  const currentPage = (): string => {
    const p = window.location.pathname || '/';
    return portalHost ? `${portalHost}${p.startsWith('/') ? p : `/${p}`}` : p;
  };

  const setNotice = (message: string, tone: 'err' | 'ok' = 'err'): void => {
    statusEl.textContent = message;
    statusEl.className = tone === 'ok' ? 'notice notice-ok' : 'notice notice-err';
    statusEl.hidden = message === '';
  };

  const chosenKind = (): FeedbackKind => {
    const checked = form.querySelector<HTMLInputElement>('input[name="kind"]:checked');
    return (checked?.value ?? 'improvement') as FeedbackKind;
  };

  const resetToForm = (): void => {
    form.reset();
    delete pageInput.dataset.touched;
    pageInput.value = currentPage();
    setNotice('');
    sentLink.href = defaultUrl;
    sentLink.textContent = '';
    sentNoteAnon.hidden = true;
    sentNoteEmail.hidden = true;
    sentBox.hidden = true;
    form.hidden = false;
  };

  pageInput.addEventListener('input', () => {
    pageInput.dataset.touched = '1';
  });

  const openDialog = (): void => {
    if (pageInput.dataset.touched !== '1') pageInput.value = currentPage();
    if (!dialog.open) dialog.showModal();
    if (sentBox.hidden) textArea.focus();
    else copyBtn.focus();
  };

  for (const trigger of document.querySelectorAll<HTMLElement>('[data-feedback-trigger]')) {
    trigger.addEventListener('click', (event) => {
      event.preventDefault();
      openDialog();
    });
  }

  for (const closeBtn of dialog.querySelectorAll<HTMLButtonElement>('[data-fb-close]')) {
    closeBtn.addEventListener('click', () => dialog.close());
  }

  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });

  dialog.addEventListener('close', () => {
    if (!sentBox.hidden) resetToForm();
  });

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (sendBtn.disabled) return;
    const message = textArea.value.trim();
    if (message.length < 10) {
      setNotice('Skriv litt mer, minst 10 tegn, så vi forstår hva det gjelder.');
      textArea.focus();
      statusEl.scrollIntoView?.({ block: 'nearest' });
      return;
    }
    const contactEmail = emailInput.value.trim() || null;
    sendBtn.disabled = true;
    sendBtn.textContent = 'Sender …';
    setNotice('');
    void deps
      .sendFeedback({
        kind: chosenKind(),
        text: message,
        page: pageInput.value.trim() || null,
        contact_email: contactEmail,
      })
      .then((answer) => {
        const safeUrl = safeFeedbackUrl(answer.url, defaultUrl);
        sentLink.href = safeUrl;
        sentLink.textContent = safeUrl;
        sentNoteEmail.hidden = contactEmail === null;
        sentNoteAnon.hidden = contactEmail !== null;
        form.hidden = true;
        sentBox.hidden = false;
        copyBtn.focus();
      })
      .catch((error: unknown) => {
        setNotice(
          deps.isApiError(error)
            ? error.message
            : 'Vi fikk ikke sendt tilbakemeldingen. Prøv en gang til.',
        );
        if (deps.isApiError(error) && /e-?post|email/i.test(error.message)) {
          emailInput.focus();
        }
        statusEl.scrollIntoView?.({ block: 'nearest' });
      })
      .finally(() => {
        sendBtn.disabled = false;
        sendBtn.textContent = 'Send tilbakemelding';
      });
  });

  copyBtn.addEventListener('click', () => {
    if (!navigator.clipboard?.writeText) {
      window.getSelection()?.selectAllChildren(sentLink);
      return;
    }
    void navigator.clipboard.writeText(sentLink.href).then(
      () => setNotice('Lenken er kopiert.', 'ok'),
      () => window.getSelection()?.selectAllChildren(sentLink),
    );
  });

  anotherBtn.addEventListener('click', () => {
    resetToForm();
    textArea.focus();
  });
}
