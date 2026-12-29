/**
 * Anonymous feedback triage & thank-you mail controller for `/drift/`.
 *
 * Extracted from `pages/drift.astro`. Renders all stranger-authored content
 * strictly via `textContent`, revokes screenshot object URLs on re-render or
 * lock, and guards every async mutation against stale lock transitions.
 */

import {
  listOperatorFeedback,
  sendOperatorFeedbackEmail,
  setOperatorFeedbackStatus,
  type OperatorFeedback,
} from '../../lib/api';
import { createStyledNode as node, el, setStatus, show } from '../../lib/dom';
import {
  FEEDBACK_MAIL_MAX_LENGTH,
  SOURCE_LABELS,
  defaultThankYouMessage,
  earlierFeedbackButtonLabel,
  feedbackMailButtonLabel,
  feedbackMailHint,
  feedbackMailSentLabel,
  feedbackTallyLabel,
  isSettledFeedback,
  moment,
  sendsMailOnStatusChange,
  splitFeedbackByDone,
} from '../../lib/drift';
import { createDriftScreenshotRegistry } from '../../lib/drift_feedback_screenshot';
import type { DriftKiHost } from '../../lib/drift_ki_controller';
import { KIND_LABELS, STATUS_LABELS, type FeedbackStatus } from '../../lib/feedback';
import { t } from '../../lib/i18n';

export interface DriftFeedbackHost extends DriftKiHost {
  refused: (error: unknown) => boolean;
}

export interface DriftFeedbackController {
  load(): void;
  reset(): void;
}

interface FeedbackMailBox {
  box: HTMLDetailsElement;
  draft: () => string;
  send: (markDone: boolean) => void;
  sync: () => void;
}

function line(label: string, value: string): HTMLParagraphElement {
  const row = node('p', 'row-line');
  row.append(node('span', 'label', `${label}: `), document.createTextNode(value));
  return row;
}

export function createDriftFeedbackController(
  host: DriftFeedbackHost,
  onChanged: () => void,
): DriftFeedbackController {
  const feedbackFilter = el<HTMLSelectElement>('#feedback-filter');
  const feedbackList = el<HTMLUListElement>('#feedback');
  const feedbackAllDone = el<HTMLParagraphElement>('#feedback-all-done');
  const feedbackDoneWrap = el<HTMLDivElement>('#feedback-done-wrap');
  const feedbackDoneToggle = el<HTMLButtonElement>('#feedback-done-toggle');
  const feedbackDoneList = el<HTMLUListElement>('#feedback-done');
  const feedbackStatus = el<HTMLParagraphElement>('#feedback-status');
  const screenshotRegistry = createDriftScreenshotRegistry();

  let feedbackSeq = 0;
  let loadedFeedback: OperatorFeedback[] = [];
  let showDoneFeedback = false;
  // Draft replies kept in tab memory only so status changes on another item do
  // not discard an unsent thank-you; never persisted on the server or storage.
  const feedbackDrafts = new Map<number, string>();

  // En takk til avsenderen. Bare avsenderens egen adresse kan nås, teksten
  // sendes og lagres ikke, og uten tekst sendes ingenting (docs/feedback.md).
  function feedbackMailBox(
    item: OperatorFeedback,
    email: string,
    select: HTMLSelectElement,
    rowStatus: HTMLParagraphElement,
  ): FeedbackMailBox {
    const box = node('details', 'mail-box');
    box.open = !isSettledFeedback(item.status);
    box.append(node('summary', '', t('E-post til avsenderen', 'Email to the sender')));

    const text = node('textarea', 'mail-text');
    text.rows = 4;
    text.maxLength = FEEDBACK_MAIL_MAX_LENGTH;
    text.placeholder = t('Skriv en kort melding …', 'Write a short message …');
    text.setAttribute('aria-label', t('Melding til avsenderen', 'Message to the sender'));
    text.value = feedbackDrafts.get(item.number) ?? '';
    const hint = node('p', 'mail-hint', feedbackMailHint(email, item.status));
    hint.id = `feedback-mail-hint-${item.number}`;
    text.setAttribute('aria-describedby', hint.id);

    const fill = node('button', 'btn btn-ghost btn-small', t('Fyll inn takkemelding', 'Fill in a thank-you'));
    fill.type = 'button';
    const sendButton = node('button', 'btn btn-primary btn-small', feedbackMailButtonLabel(item.status));
    sendButton.type = 'button';
    const buttons = node('div', 'mail-actions');
    buttons.append(fill, sendButton);
    box.append(text, hint, buttons);

    let sending = false;
    const sync = (): void => {
      text.readOnly = sending;
      sendButton.disabled = sending;
      fill.disabled = sending || text.value.trim() !== '';
      sendButton.textContent = sending
        ? t('Sender …', 'Sending …')
        : feedbackMailButtonLabel(item.status);
      hint.textContent = feedbackMailHint(email, item.status);
    };
    const remember = (): void => {
      if (text.value === '') feedbackDrafts.delete(item.number);
      else feedbackDrafts.set(item.number, text.value);
    };
    sync();

    text.addEventListener('input', () => {
      remember();
      sync();
    });
    fill.addEventListener('click', () => {
      text.value = defaultThankYouMessage(item.kind);
      remember();
      sync();
      text.focus();
    });

    function send(markDone: boolean): void {
      const key = host.getKey();
      if (key === null || sending) return;
      if (text.value.trim() === '') {
        select.value = item.status;
        setStatus(
          rowStatus,
          t('Skriv en melding før du sender e-post.', 'Write a message before sending an email.'),
        );
        text.focus();
        return;
      }
      const seq = feedbackSeq;
      const wasDone = item.status === 'done';
      sending = true;
      select.disabled = true;
      sync();
      setStatus(rowStatus, '');
      setStatus(feedbackStatus, '');
      void sendOperatorFeedbackEmail(key, item.number, text.value, markDone)
        .then((result) => {
          if (seq !== feedbackSeq || host.getKey() === null) return;
          sending = false;
          select.disabled = false;
          item.status = result.feedback.status;
          item.changed_at = result.feedback.changed_at;
          item.resolved_at = result.feedback.resolved_at;
          select.value = item.status;
          if (!result.email_sent) {
            sync();
            setStatus(rowStatus, result.error ?? t('Fikk ikke sendt e-posten.', 'Could not send the email.'));
            return;
          }
          text.value = '';
          remember();
          const nowDone = item.status === 'done';
          if (wasDone !== nowDone) onChanged();
          const message = feedbackMailSentLabel(item.number, email, result.sender, nowDone && !wasDone);
          if (wasDone !== nowDone) {
            renderFeedback();
            setStatus(feedbackStatus, message, 'ok');
            return;
          }
          sync();
          setStatus(rowStatus, message, 'ok');
        })
        .catch((error: unknown) => {
          if (seq !== feedbackSeq || host.getKey() === null) return;
          sending = false;
          select.disabled = false;
          select.value = item.status;
          sync();
          host.failed(rowStatus, error, t('Fikk ikke sendt e-posten.', 'Could not send the email.'));
        });
    }

    sendButton.addEventListener('click', () => send(!isSettledFeedback(item.status)));
    return { box, draft: () => text.value, send, sync };
  }

  function feedbackRow(item: OperatorFeedback): HTMLLIElement {
    const row = document.createElement('li');
    const head = node('div', 'row-head');
    head.append(node('span', 'row-title', `#${item.number} ${KIND_LABELS[item.kind]}`));
    const from =
      item.source === 'agent' && item.agent_name
        ? `${SOURCE_LABELS.agent}: ${item.agent_name}`
        : SOURCE_LABELS[item.source];
    head.append(node('span', 'badge', from));
    if (item.has_screenshot) {
      head.append(node('span', 'badge', t('Skjermbilde', 'Screenshot')));
    }
    head.append(node('span', 'row-when', t(`Sendt ${moment(item.created_at)}`, `Sent ${moment(item.created_at)}`)));
    row.append(head);

    // Written by a stranger: textContent only, never markup.
    row.append(node('p', 'quote', item.text));
    if (item.page !== null) row.append(line(t('Side', 'Page'), item.page));
    if (item.contact_email !== null) row.append(line(t('Kontakt', 'Contact'), item.contact_email));
    if (item.reply !== null) row.append(line(t('Svar', 'Reply'), item.reply));
    if (item.resolved_at !== null) row.append(line(t('Løst', 'Resolved'), moment(item.resolved_at)));
    if (item.has_screenshot) {
      row.append(
        screenshotRegistry.buildBox({
          itemNumber: item.number,
          getKey: host.getKey,
          onAuthError: host.refused,
        }),
      );
    }

    const actions = node('div', 'row-actions');
    const label = node('label', 'filter');
    label.append(node('span', '', t('Status', 'Status')));
    const select = document.createElement('select');
    for (const [value, text] of Object.entries(STATUS_LABELS)) {
      const option = node('option', '', text);
      option.value = value;
      option.selected = value === item.status;
      select.append(option);
    }
    label.append(select);
    const rowStatus = node('p', 'status row-status');
    rowStatus.setAttribute('role', 'status');
    rowStatus.hidden = true;
    const mail =
      item.contact_email !== null
        ? feedbackMailBox(item, item.contact_email, select, rowStatus)
        : null;
    if (mail !== null) row.append(mail.box);
    select.addEventListener('change', () => {
      const key = host.getKey();
      if (key === null) return;
      if (mail !== null && sendsMailOnStatusChange(select.value, mail.draft())) {
        mail.send(true);
        return;
      }
      const seq = feedbackSeq;
      const previousStatus = item.status;
      select.disabled = true;
      void setOperatorFeedbackStatus(key, item.number, select.value as FeedbackStatus)
        .then((changed) => {
          if (seq !== feedbackSeq || host.getKey() === null) return;
          item.status = changed.status;
          item.changed_at = changed.changed_at;
          item.resolved_at = changed.resolved_at;
          onChanged();
          if ((previousStatus === 'done') !== (changed.status === 'done')) {
            renderFeedback();
            return;
          }
          mail?.sync();
          setStatus(rowStatus, t('Lagret.', 'Saved.'), 'ok');
        })
        .catch((error: unknown) => {
          if (seq !== feedbackSeq || host.getKey() === null) return;
          select.value = item.status;
          host.failed(rowStatus, error, t('Fikk ikke endret statusen.', 'Could not update status.'));
        })
        .finally(() => {
          if (seq === feedbackSeq) select.disabled = false;
        });
    });
    actions.append(label);
    if (item.contact_email !== null) {
      const email = item.contact_email;
      const copyEmail = node('button', 'btn btn-ghost btn-small', t('Kopier e-post', 'Copy email'));
      copyEmail.type = 'button';
      copyEmail.addEventListener('click', () => {
        if (!navigator.clipboard?.writeText) {
          setStatus(rowStatus, t('Klarte ikke å kopiere e-postadressen.', 'Could not copy the email address.'));
          return;
        }
        void navigator.clipboard.writeText(email).then(
          () => setStatus(rowStatus, t('E-postadressen er kopiert.', 'Email address copied.'), 'ok'),
          () => setStatus(rowStatus, t('Klarte ikke å kopiere e-postadressen.', 'Could not copy the email address.')),
        );
      });
      actions.append(copyEmail);
    }
    actions.append(rowStatus);
    row.append(actions);
    return row;
  }

  function syncDoneFeedbackVisibility(doneCount: number): void {
    feedbackDoneToggle.textContent = earlierFeedbackButtonLabel(doneCount, showDoneFeedback);
    feedbackDoneToggle.setAttribute('aria-expanded', String(showDoneFeedback));
    show(feedbackDoneList, showDoneFeedback && doneCount > 0);
  }

  function renderFeedback(): void {
    screenshotRegistry.revokeAll();
    const filter = feedbackFilter.value as FeedbackStatus | 'all';
    const { active, done } = splitFeedbackByDone(loadedFeedback, filter);
    feedbackList.replaceChildren(...active.map(feedbackRow));
    show(feedbackList, active.length > 0);
    el('#feedback-tally').textContent = feedbackTallyLabel(active.length, done.length);
    show(feedbackAllDone, active.length === 0 && done.length > 0);
    show(el('#feedback-empty'), active.length === 0 && done.length === 0);

    if (done.length > 0) {
      feedbackDoneList.replaceChildren(...done.map(feedbackRow));
      show(feedbackDoneWrap, true);
      syncDoneFeedbackVisibility(done.length);
    } else {
      showDoneFeedback = false;
      feedbackDoneList.replaceChildren();
      feedbackDoneToggle.setAttribute('aria-expanded', 'false');
      show(feedbackDoneWrap, false);
      show(feedbackDoneList, false);
    }
  }

  function load(): void {
    const key = host.getKey();
    if (key === null) return;
    const seq = ++feedbackSeq;
    const status = feedbackFilter.value as FeedbackStatus | 'all';
    void listOperatorFeedback(key, status)
      .then((items) => {
        if (seq !== feedbackSeq || host.getKey() === null) return;
        setStatus(feedbackStatus, '');
        loadedFeedback = items;
        renderFeedback();
      })
      .catch((error: unknown) => {
        if (seq !== feedbackSeq || host.getKey() === null) return;
        host.failed(feedbackStatus, error, t('Fikk ikke hentet tilbakemeldingene.', 'Could not load feedback.'));
      });
  }

  function reset(): void {
    feedbackSeq += 1;
    loadedFeedback = [];
    showDoneFeedback = false;
    feedbackDrafts.clear();
    feedbackList.replaceChildren();
    feedbackDoneList.replaceChildren();
    el('#feedback-tally').textContent = '';
    show(el('#feedback-empty'), false);
    screenshotRegistry.revokeAll();
    setStatus(feedbackStatus, '');
    show(feedbackAllDone, false);
    show(feedbackDoneWrap, false);
    show(feedbackDoneList, false);
  }

  feedbackFilter.addEventListener('change', () => {
    showDoneFeedback = false;
    load();
  });

  feedbackDoneToggle.addEventListener('click', () => {
    showDoneFeedback = !showDoneFeedback;
    const { done } = splitFeedbackByDone(loadedFeedback, feedbackFilter.value);
    syncDoneFeedbackVisibility(done.length);
  });

  return { load, reset };
}
