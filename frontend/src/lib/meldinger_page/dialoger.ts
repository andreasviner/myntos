/** The letters and receipts from Altinn Dialogporten on `/meldinger/`. */

import { ApiError, getAltinnDialog, type DialogDetail, type DialogSummary } from '../api';
import { isoDate } from '../format';
import { createLoaderElement } from '../mascot';
import {
  dialogStatusLabel,
  dialogStatusTone,
  formatDialogResource,
  isSafeExternalUrl,
} from '../meldinger';
import { formatOsloDateTime } from '../perioder';
import { externalLink, textEl } from './dom';

function renderDialogDetail(container: HTMLDivElement, detail: DialogDetail): void {
  container.replaceChildren();

  if (detail.additional_info !== null) {
    container.append(textEl('p', detail.additional_info, 'dialog-extra-info'));
  }

  if (detail.transmissions.length > 0) {
    const heading = textEl('strong', 'Meldinger i saken');
    const list = document.createElement('ul');
    list.className = 'tx-list';
    for (const tx of detail.transmissions) {
      const li = document.createElement('li');
      li.className = 'tx-item';
      const head = document.createElement('div');
      head.className = 'tx-head';
      head.append(
        textEl('span', tx.sender_name ?? detail.sender_name),
        textEl('span', tx.created_at !== null ? formatOsloDateTime(tx.created_at) : ''),
      );
      li.append(head, textEl('p', tx.title, 'tx-title'));
      if (tx.summary !== null) {
        li.append(textEl('p', tx.summary, 'tx-summary'));
      }
      if (tx.attachments.length > 0) {
        const attWrap = document.createElement('div');
        attWrap.className = 'att-list';
        for (const att of tx.attachments) {
          if (isSafeExternalUrl(att.url)) {
            attWrap.append(
              externalLink(att.url!, `${att.display_name} ↗`, 'btn btn-ghost btn-small'),
            );
          } else {
            attWrap.append(textEl('span', att.display_name, 'badge'));
          }
        }
        li.append(attWrap);
      }
      list.append(li);
    }
    container.append(heading, list);
  }

  if (detail.attachments.length > 0) {
    const attWrap = document.createElement('div');
    attWrap.className = 'att-list';
    for (const att of detail.attachments) {
      if (isSafeExternalUrl(att.url)) {
        attWrap.append(externalLink(att.url!, `${att.display_name} ↗`, 'btn btn-ghost btn-small'));
      } else {
        attWrap.append(textEl('span', att.display_name, 'badge'));
      }
    }
    container.append(attWrap);
  }

  if (detail.gui_actions.length > 0) {
    const actionsWrap = document.createElement('div');
    actionsWrap.className = 'att-list';
    for (const action of detail.gui_actions) {
      if (isSafeExternalUrl(action.url)) {
        actionsWrap.append(
          externalLink(action.url, `${action.title} ↗`, 'btn btn-ghost btn-small'),
        );
      }
    }
    if (actionsWrap.childElementCount > 0) container.append(actionsWrap);
  }

  if (container.childElementCount === 0) {
    container.append(
      textEl(
        'p',
        'Ingen ekstra detaljer registrert i Dialogporten. Åpne meldingen i Altinn for full visning.',
        'muted',
      ),
    );
  }
}

/** One dialog, with its details fetched the first time they are opened. */
export function dialogCard(companyId: number, item: DialogSummary): HTMLElement {
  const article = document.createElement('article');
  article.className = 'dialog-item';
  article.dataset.unread = String(item.is_unread || item.has_unopened_content);

  const top = document.createElement('div');
  top.className = 'dialog-top';

  const left = document.createElement('div');
  const title = textEl('h3', item.title, 'dialog-title');
  const meta = document.createElement('div');
  meta.className = 'dialog-meta';
  const metaParts: string[] = [item.sender_name, formatDialogResource(item.service_resource)];
  const when = item.updated_at ?? item.created_at;
  if (when !== null) metaParts.push(formatOsloDateTime(when));
  if (item.due_at !== null) metaParts.push(`Frist ${isoDate(item.due_at.slice(0, 10))}`);
  meta.textContent = metaParts.join(' · ');
  left.append(title, meta);

  const badges = document.createElement('div');
  badges.className = 'dialog-badges';
  if (item.is_unread || item.has_unopened_content) {
    const unread = textEl('span', 'Ulest', 'badge');
    unread.dataset.tone = 'unread';
    badges.append(unread);
  }
  const statusBadge = textEl('span', dialogStatusLabel(item.status), 'badge');
  statusBadge.dataset.tone = dialogStatusTone(item.status, item.is_unread);
  badges.append(statusBadge);

  top.append(left, badges);
  article.append(top);

  if (item.summary !== null) {
    article.append(textEl('p', item.summary, 'dialog-summary'));
  }

  const actions = document.createElement('div');
  actions.className = 'dialog-actions-row';

  const detailBox = document.createElement('div');
  detailBox.className = 'dialog-detail';
  detailBox.hidden = true;

  const toggleBtn = document.createElement('button');
  toggleBtn.type = 'button';
  toggleBtn.className = 'btn btn-ghost btn-small';
  toggleBtn.textContent = 'Vis detaljer';
  toggleBtn.setAttribute('aria-expanded', 'false');

  let detailLoaded = false;
  toggleBtn.addEventListener('click', () => {
    if (!detailBox.hidden) {
      detailBox.hidden = true;
      toggleBtn.textContent = 'Vis detaljer';
      toggleBtn.setAttribute('aria-expanded', 'false');
      return;
    }
    detailBox.hidden = false;
    toggleBtn.textContent = 'Skjul detaljer';
    toggleBtn.setAttribute('aria-expanded', 'true');
    if (detailLoaded) return;
    toggleBtn.disabled = true;
    detailBox.replaceChildren(
      createLoaderElement({
        variant: 'inline',
        size: 28,
        shadow: false,
        label: 'Henter detaljer fra Altinn …',
      }),
    );
    void getAltinnDialog(companyId, item.dialog_id)
      .then((detail) => {
        detailLoaded = true;
        renderDialogDetail(detailBox, detail);
      })
      .catch((error: unknown) => {
        const msg =
          error instanceof ApiError ? error.message : 'Klarte ikke å hente detaljer for meldingen.';
        detailBox.replaceChildren(textEl('p', msg, 'muted'));
      })
      .finally(() => {
        toggleBtn.disabled = false;
      });
  });

  actions.append(toggleBtn);
  if (isSafeExternalUrl(item.altinn_url)) {
    actions.append(externalLink(item.altinn_url, 'Åpne i Altinn ↗'));
  }

  article.append(actions, detailBox);
  return article;
}
