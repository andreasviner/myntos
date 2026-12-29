/**
 * Unified `.compact-card` renderer for an unexecuted `utkast_faktura` chat
 * action proposal across `/ki/`, `/`, Help Drawer, `/kontohjelp/`, and `/analyse/`.
 *
 * Opening an old KI chat thread must never create unused invoice drafts
 * automatically; creation waits for explicit confirmation while giving users
 * immediate `Rediger` and `Forhåndsvis` controls.
 */

import type { ChatActionProposal } from '../api_autopost';
import {
  buildCollapsedDetails,
  buildCompactLinesList,
  buildCompactRowsList,
  type CompactPreviewLine,
  type CompactPreviewRow,
} from '../chat_cards/preview_card_types';
import {
  calculateDocumentTotals,
  formatProposalAmount,
  proposalCurrencyCode,
  strVal,
} from '../chat_cards/proposal_math';
import { counterpartyInitials } from '../compact_card';
import { formatDecimalDisplay, isoDate, orgnummer } from '../format';
import { t } from '../i18n';
import { makePencilSvg } from './inline_invoice_views';
import { decimalSign } from './labels';

export interface PendingChatInvoiceOptions {
  mayWrite: boolean;
  onConfirm: () => void;
  onPreview: () => void;
  onEdit?: () => void;
}

export function renderPendingChatInvoiceProposalCard(
  container: HTMLElement,
  proposal: ChatActionProposal,
  options: PendingChatInvoiceOptions,
): void {
  const payload = proposal.payload ?? {};
  const currency = proposalCurrencyCode(proposal);
  const buyerName =
    strVal(payload.buyer_name) ||
    proposal.title.trim() ||
    t('Forslag til fakturautkast', 'Proposed invoice draft');
  const buyerOrgnr = strVal(payload.buyer_orgnr);
  const dueDate = strVal(payload.due_date);
  const issueDate = strVal(payload.issue_date);
  const dueDays = Number(payload.due_days ?? 14) || 14;

  const rawLines = Array.isArray(payload.lines)
    ? payload.lines.filter(
        (item): item is Record<string, unknown> => typeof item === 'object' && item !== null,
      )
    : [];
  const totals = calculateDocumentTotals(rawLines);
  const grossStr =
    rawLines.length > 0
      ? totals.totalInklMva
      : proposal.preview_total !== null && proposal.preview_total.trim() !== ''
        ? proposal.preview_total
        : null;

  const article = document.createElement('article');
  article.className = 'compact-card';
  article.dataset.pending = 'true';

  const badgeRow = document.createElement('div');
  badgeRow.className = 'compact-card__badge-row';

  const aiBadge = document.createElement('span');
  aiBadge.className = 'compact-badge';
  aiBadge.textContent = t('Fylt ut med KI', 'Filled with AI');

  const kindBadge = document.createElement('span');
  kindBadge.className = 'compact-badge compact-badge--muted';
  kindBadge.textContent = t('Faktura · utkast', 'Invoice · draft');

  badgeRow.append(aiBadge, kindBadge);

  const head = document.createElement('header');
  head.className = 'compact-card__head';
  const identity = document.createElement('div');
  identity.className = 'compact-card__identity';

  const avatar = document.createElement('span');
  avatar.className = 'compact-avatar';
  avatar.setAttribute('aria-hidden', 'true');
  avatar.textContent = counterpartyInitials(buyerName, 'FA');

  const titles = document.createElement('div');
  titles.className = 'compact-card__titles';
  const titleEl = document.createElement('h3');
  titleEl.className = 'compact-card__title';
  titleEl.textContent = buyerName;
  titleEl.setAttribute('data-no-translate', '');

  const subBits = [t('Utkast · ikke lagret', 'Draft · not saved')];
  if (buyerOrgnr !== '') {
    subBits.push(t(`Org.nr. ${orgnummer(buyerOrgnr)}`, `Org. no. ${orgnummer(buyerOrgnr)}`));
  }
  if (dueDate !== '') {
    subBits.push(t(`Forfall ${isoDate(dueDate)}`, `Due ${isoDate(dueDate)}`));
  } else {
    subBits.push(t(`Forfall om ${dueDays} dager`, `Due in ${dueDays} days`));
  }
  const subEl = document.createElement('p');
  subEl.className = 'compact-card__sub';
  subEl.textContent = subBits.join(' · ');

  titles.append(titleEl, subEl);
  identity.append(avatar, titles);
  head.append(identity);

  if (grossStr !== null) {
    const amountStack = document.createElement('div');
    amountStack.className = 'compact-card__amount-stack';
    const amt = document.createElement('div');
    amt.className = 'compact-card__amount';
    amt.textContent = formatProposalAmount(grossStr, currency);
    const cap = document.createElement('span');
    cap.className = 'compact-card__amount-sub';
    cap.textContent = t('inkl. mva', 'incl. VAT');
    amountStack.append(amt, cap);
    head.append(amountStack);
  }

  const body = document.createElement('div');
  body.className = 'compact-card__body';

  if (totals.lines.length > 0) {
    const compactLines: CompactPreviewLine[] = totals.lines.map((ln) => {
      const metaBits = [
        `${formatDecimalDisplay(ln.quantity)} ${ln.unitLabel} à ${formatProposalAmount(ln.unitPrice, currency)}`,
      ];
      if (decimalSign(ln.discountPercent) > 0) {
        metaBits.push(
          t(
            `${formatDecimalDisplay(ln.discountPercent)} % rabatt`,
            `${formatDecimalDisplay(ln.discountPercent)}% discount`,
          ),
        );
      }
      metaBits.push(t(`${ln.ratePercent} % mva`, `${ln.ratePercent}% VAT`));
      return {
        description: ln.description,
        meta: metaBits.join(' · '),
        amount: formatProposalAmount(ln.net, currency),
      };
    });
    body.append(buildCompactLinesList(compactLines, t('Fakturalinjer', 'Invoice lines')));

    const primaryRows: CompactPreviewRow[] = [
      {
        label: t('Sum eks. mva', 'Excl. VAT'),
        value: formatProposalAmount(totals.totalEksMva, currency),
        numeric: true,
      },
      {
        label: t('Mva', 'VAT'),
        value: formatProposalAmount(totals.totalMva, currency),
        numeric: true,
      },
    ];
    if (issueDate !== '') {
      primaryRows.push({ label: t('Fakturadato', 'Invoice date'), value: isoDate(issueDate) });
    }
    body.append(buildCompactRowsList(primaryRows));
  } else if (proposal.summary.trim() !== '') {
    const summaryP = document.createElement('p');
    summaryP.className = 'compact-card__sub';
    summaryP.textContent = proposal.summary.trim();
    body.append(summaryP);
  }

  if (proposal.warnings.length > 0) {
    const findings = document.createElement('div');
    findings.className = 'compact-findings';
    findings.dataset.tone = 'warn';
    const ul = document.createElement('ul');
    ul.className = 'violations';
    for (const warning of proposal.warnings) {
      const li = document.createElement('li');
      li.dataset.severity = 'advarsel';
      li.textContent = warning;
      ul.append(li);
    }
    findings.append(ul);
    body.append(findings);
  }

  const detailRows: CompactPreviewRow[] = [];
  if (buyerOrgnr !== '') {
    detailRows.push({ label: t('Org.nr.', 'Org. no.'), value: orgnummer(buyerOrgnr) });
  }
  const addr = [
    strVal(payload.buyer_address_line),
    [strVal(payload.buyer_postal_code), strVal(payload.buyer_city)].filter(Boolean).join(' '),
  ]
    .filter(Boolean)
    .join(', ');
  if (addr !== '') detailRows.push({ label: t('Adresse', 'Address'), value: addr });
  const deliveryDate = strVal(payload.delivery_date);
  if (deliveryDate !== '') {
    detailRows.push({ label: t('Leveringsdato', 'Delivery date'), value: isoDate(deliveryDate) });
  }
  const deliveryPlace = strVal(payload.delivery_place);
  if (deliveryPlace !== '') {
    detailRows.push({ label: t('Leveringssted', 'Delivery place'), value: deliveryPlace });
  }
  const buyerRef = strVal(payload.buyer_reference);
  if (buyerRef !== '') {
    detailRows.push({ label: t('Deres referanse', 'Your reference'), value: buyerRef });
  }
  const orderRef = strVal(payload.order_reference);
  if (orderRef !== '') {
    detailRows.push({ label: t('Ordrenummer', 'Order ref.'), value: orderRef });
  }
  const bankAcc = strVal(payload.bank_account);
  if (bankAcc !== '') {
    detailRows.push({ label: t('Betales til', 'Pay to'), value: bankAcc });
  }
  const noteVal = strVal(payload.note);
  if (noteVal !== '') {
    detailRows.push({ label: t('Merknad', 'Note'), value: noteVal, stacked: true });
  }
  const moreDetails = buildCollapsedDetails(detailRows);

  const footer = document.createElement('footer');
  footer.className = 'compact-card__footer';
  const footLeft = document.createElement('div');
  footLeft.className = 'compact-card__footer-left';
  const footRight = document.createElement('div');
  footRight.className = 'compact-card__footer-right';

  if (options.mayWrite && options.onEdit !== undefined) {
    const editBtn = document.createElement('button');
    editBtn.type = 'button';
    editBtn.className = 'compact-edit-btn';
    editBtn.dataset.role = 'edit-proposal';
    editBtn.append(makePencilSvg());
    const editSpan = document.createElement('span');
    editSpan.textContent = t('Rediger', 'Edit');
    editBtn.append(editSpan);
    editBtn.addEventListener('click', () => options.onEdit?.());
    footLeft.append(editBtn);
  }

  const previewBtn = document.createElement('button');
  previewBtn.type = 'button';
  previewBtn.className = 'btn btn-ghost btn-small';
  previewBtn.dataset.role = 'preview-proposal';
  previewBtn.textContent = t('Forhåndsvis', 'Preview');
  previewBtn.addEventListener('click', () => options.onPreview());
  footLeft.append(previewBtn);

  if (options.mayWrite) {
    const confirmBtn = document.createElement('button');
    confirmBtn.type = 'button';
    confirmBtn.className = 'btn btn-primary btn-small';
    confirmBtn.dataset.role = 'create-inline-draft';
    confirmBtn.textContent = payload.draft_id
      ? t('Oppdater fakturautkast', 'Update invoice draft')
      : t('Opprett fakturautkast', 'Create invoice draft');
    confirmBtn.addEventListener('click', () => {
      confirmBtn.disabled = true;
      options.onConfirm();
    });
    footRight.append(confirmBtn);
  } else {
    const ro = document.createElement('span');
    ro.className = 'compact-card__sub';
    ro.textContent = t('Kun lesetilgang i dette selskapet.', 'Read-only access in this company.');
    footRight.append(ro);
  }
  footer.append(footLeft, footRight);

  article.append(badgeRow, head, body);
  if (moreDetails !== null) article.append(moreDetails);
  article.append(footer);
  container.replaceChildren(article);
}
