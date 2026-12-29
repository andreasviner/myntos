/**
 * Pending `.compact-card` renderer for unexecuted `utkast_tilbud` (quotes and
 * order confirmations) chat proposals with `Rediger` and `Forhåndsvis` actions.
 */

import { ApiError, type Company } from '../api';
import type { ChatActionProposal } from '../api_autopost';
import { counterpartyInitials } from '../compact_card';
import { setStatus, show } from '../dom';
import { makeCheckCircleSvg, makePencilSvg } from '../faktura/inline_invoice_views';
import { formatDecimalDisplay, isoDate } from '../format';
import { t } from '../i18n';
import { canInCompany } from '../session';
import {
  buildCollapsedDetails,
  buildCompactLinesList,
  buildCompactRowsList,
  extractPreviewCard,
  type CompactPreviewCard,
  type CompactPreviewLine,
  type CompactPreviewRow,
} from './preview_card_types';
import {
  formatProposalAmount,
  isProposalExecuting,
  proposalCurrencyCode,
  readValidDays,
  strVal,
} from './proposal_math';

function fallbackPreviewCardFromProposal(proposal: ChatActionProposal): CompactPreviewCard {
  const payload = proposal.payload ?? {};
  const isOrder = payload.kind === 'ordrebekreftelse';
  const currency = proposalCurrencyCode(proposal);
  const buyer =
    typeof payload.buyer_name === 'string' && payload.buyer_name.trim() !== ''
      ? payload.buyer_name.trim()
      : proposal.title;
  const rawLines = Array.isArray(payload.lines) ? payload.lines : [];
  const lines: CompactPreviewLine[] = rawLines
    .filter((item): item is Record<string, unknown> => typeof item === 'object' && item !== null)
    .map((ln) => {
      const desc = typeof ln.description === 'string' ? ln.description : t('Linje', 'Line');
      const qty = formatDecimalDisplay(String(ln.quantity ?? '1'));
      const unit = typeof ln.unit === 'string' && ln.unit.trim() !== '' ? ln.unit.trim() : t('stk', 'pcs');
      const unitPrice = formatProposalAmount(String(ln.unit_price ?? '0'), currency);
      return {
        description: desc,
        meta: t(`${qty} ${unit} à ${unitPrice}`, `${qty} ${unit} × ${unitPrice}`),
        amount: '',
      };
    });
  const validDays = readValidDays(payload.valid_days, 30);
  const deliveryDate = strVal(payload.delivery_date);
  const primaryRows: CompactPreviewRow[] = [];
  if (isOrder) {
    if (deliveryDate !== '') {
      primaryRows.push({ label: t('Leveringsdato', 'Delivery date'), value: isoDate(deliveryDate) });
    }
  } else {
    primaryRows.push({
      label: t('Gyldighet', 'Validity'),
      value: t(`${validDays} dager`, `${validDays} days`),
    });
  }
  return {
    entity_kind: isOrder ? 'ordrebekreftelse' : 'tilbud',
    badge: isOrder ? t('Ordrebekreftelse', 'Order confirmation') : t('Tilbud', 'Quote'),
    title: buyer,
    subtitle: isOrder
      ? t('Utkast · ikke lagret', 'Draft · not saved yet')
      : t(`Utkast · gyldig i ${validDays} dager`, `Draft · valid for ${validDays} days`),
    amount:
      proposal.preview_total !== null
        ? formatProposalAmount(proposal.preview_total, currency)
        : null,
    amount_caption: proposal.preview_total !== null ? t('inkl. mva', 'incl. VAT') : null,
    initials: counterpartyInitials(buyer, isOrder ? 'OR' : 'TI'),
    lines,
    primary_rows: primaryRows,
    detail_rows: [],
    callout: t(
      'Endrer ingenting i regnskapet før et utkast eventuelt gjøres om til faktura.',
      'Changes nothing in the ledger until a draft is later converted into an invoice.',
    ),
    confirm_label: isOrder
      ? t('Opprett ordrebekreftelse', 'Create order confirmation')
      : t('Opprett tilbudsutkast', 'Create quote draft'),
    open_label: t('Åpne i Tilbud og ordre', 'Open in Quotes & orders'),
  };
}

export interface PendingQuoteCardOptions {
  onConfirm: () => Promise<void>;
  onPreview: () => void;
  onEdit?: () => void;
}

export function renderPendingQuoteCard(
  container: HTMLElement,
  proposal: ChatActionProposal,
  company: Company,
  options: PendingQuoteCardOptions,
): void {
  const card = extractPreviewCard(proposal) ?? fallbackPreviewCardFromProposal(proposal);
  const mayWrite = canInCompany(company, 'quotes:write');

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
  kindBadge.textContent = `${card.badge} · ${t('utkast', 'draft')}`;

  badgeRow.append(aiBadge, kindBadge);

  const head = document.createElement('header');
  head.className = 'compact-card__head';
  const identity = document.createElement('div');
  identity.className = 'compact-card__identity';
  const avatar = document.createElement('span');
  avatar.className = 'compact-avatar';
  avatar.setAttribute('aria-hidden', 'true');
  avatar.textContent = card.initials;
  const titles = document.createElement('div');
  titles.className = 'compact-card__titles';
  const h2 = document.createElement('h3');
  h2.className = 'compact-card__title';
  h2.textContent = card.title;
  h2.setAttribute('data-no-translate', '');
  const sub = document.createElement('p');
  sub.className = 'compact-card__sub';
  sub.textContent = card.subtitle;
  titles.append(h2, sub);
  identity.append(avatar, titles);
  head.append(identity);

  if (card.amount !== null) {
    const amountStack = document.createElement('div');
    amountStack.className = 'compact-card__amount-stack';
    const amt = document.createElement('div');
    amt.className = 'compact-card__amount';
    amt.textContent = card.amount;
    amountStack.append(amt);
    if (card.amount_caption !== null) {
      const cap = document.createElement('span');
      cap.className = 'compact-card__amount-sub';
      cap.textContent = card.amount_caption;
      amountStack.append(cap);
    }
    head.append(amountStack);
  }

  const body = document.createElement('div');
  body.className = 'compact-card__body';

  if (card.lines.length > 0) {
    body.append(buildCompactLinesList(card.lines, t('Linjer', 'Lines')));
  }
  if (card.primary_rows.length > 0) {
    body.append(buildCompactRowsList(card.primary_rows));
  }
  if (card.callout !== null) {
    const callout = document.createElement('div');
    callout.className = 'compact-callout compact-callout--ok';
    callout.append(makeCheckCircleSvg());
    const span = document.createElement('span');
    span.textContent = card.callout;
    callout.append(span);
    body.append(callout);
  }
  if (proposal.warnings.length > 0) {
    const findings = document.createElement('div');
    findings.className = 'compact-findings';
    findings.dataset.tone = 'warn';
    const ul = document.createElement('ul');
    ul.className = 'violations';
    for (const w of proposal.warnings) {
      const li = document.createElement('li');
      li.dataset.severity = 'advarsel';
      li.textContent = w;
      ul.append(li);
    }
    findings.append(ul);
    body.append(findings);
  }

  const errStatus = document.createElement('p');
  errStatus.className = 'status compact-card__status';
  errStatus.hidden = true;

  const moreDetails = buildCollapsedDetails(card.detail_rows);

  const footer = document.createElement('footer');
  footer.className = 'compact-card__footer';
  const footLeft = document.createElement('div');
  footLeft.className = 'compact-card__footer-left';
  const footRight = document.createElement('div');
  footRight.className = 'compact-card__footer-right';

  let editBtn: HTMLButtonElement | null = null;
  if (mayWrite && options.onEdit !== undefined) {
    editBtn = document.createElement('button');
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

  if (mayWrite) {
    let submitting = false;
    const confirmBtn = document.createElement('button');
    confirmBtn.type = 'button';
    confirmBtn.className = 'btn btn-primary btn-small';
    confirmBtn.dataset.role = 'confirm-quote-draft';
    confirmBtn.textContent = card.confirm_label;
    confirmBtn.addEventListener('click', () => {
      if (submitting || proposal.executed || isProposalExecuting(proposal)) return;
      submitting = true;
      confirmBtn.disabled = true;
      if (editBtn !== null) editBtn.disabled = true;
      show(errStatus, false);
      void options
        .onConfirm()
        .catch((err: unknown) => {
          setStatus(
            errStatus,
            err instanceof ApiError
              ? err.message
              : t('Kunne ikke opprette utkastet.', 'Could not create the draft.'),
          );
        })
        .finally(() => {
          submitting = false;
          if (!proposal.executed && confirmBtn.isConnected) {
            confirmBtn.disabled = false;
            if (editBtn !== null) editBtn.disabled = false;
          }
        });
    });
    footRight.append(confirmBtn);
  } else {
    const ro = document.createElement('span');
    ro.className = 'compact-card__sub';
    ro.textContent = t('Kun lesetilgang i dette selskapet.', 'Read-only access in this company.');
    footRight.append(ro);
  }
  footer.append(footLeft, footRight);

  article.append(errStatus, badgeRow, head, body);
  if (moreDetails !== null) article.append(moreDetails);
  article.append(footer);
  container.replaceChildren(article);
}
