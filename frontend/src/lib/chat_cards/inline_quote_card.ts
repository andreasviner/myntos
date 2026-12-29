/**
 * Collapsed inline chat preview & lifecycle card for quotes (`tilbud`) and
 * order confirmations (`ordrebekreftelse`) across `/ki/`, `/`, and help chat.
 *
 * Matches the `.compact-card` language of `inline_invoice_compact.ts`:
 * shows only the essential summary (buyer, lines, total, validity/delivery)
 * while folding secondary details under collapsed `<details class="compact-more">`.
 * Never auto-POSTs on mount; creation waits for explicit user confirmation.
 */
import {
  ApiError,
  convertQuoteToInvoice,
  deleteQuote,
  getQuote,
  updateQuoteStatus,
  type Company,
  type QuoteResponse,
} from '../api';
import { executeKiChatAction, type ChatActionProposal } from '../api_autopost';
import { counterpartyInitials } from '../compact_card';
import { setStatus, show } from '../dom';
import {
  buildClarificationFollowUpPrompt,
  getChatActionClarifications,
} from '../faktura/clarifications';
import { createDownloadButton } from '../faktura/downloads';
import {
  makeCheckCircleSvg,
  makePencilSvg,
  renderDraftClarificationCard,
  renderLoadingState,
} from '../faktura/inline_invoice_views';
import { decimalSign } from '../faktura/labels';
import { formatDecimalDisplay, isoDate, kroner, orgnummer } from '../format';
import { t } from '../i18n';
import { canInCompany } from '../session';
import { renderPendingQuoteCard } from './inline_quote_pending';
import {
  buildCollapsedDetails,
  buildCompactLinesList,
  buildCompactRowsList,
  downloadQuotePdf,
  openInlineQuotePdfDialog,
  type CompactPreviewLine,
  type CompactPreviewRow,
} from './preview_card_types';
import {
  isProposalExecuting,
  releaseProposalExecution,
  tryAcquireProposalExecution,
} from './proposal_math';
import {
  buildExecuteActionBase,
  openProposalPreviewDialog,
  openProposalQuickEditDialog,
} from './proposal_preview_edit';

export interface InlineQuoteHost {
  getCompany: () => Company | null | undefined;
  getActiveThreadId: () => number | null;
  ensureThread?: () => Promise<number | null>;
  onExecuted?: (proposal: ChatActionProposal) => void;
  onProposalEdited?: (proposal: ChatActionProposal) => void;
  onClarificationReply?: (replyText: string) => void;
}

function quoteStatusInfo(quote: QuoteResponse): { label: string; tone: 'muted' | 'ok' | 'warn' } {
  if (quote.status === 'fakturert') {
    return { label: t('Fakturert', 'Invoiced'), tone: 'ok' };
  }
  if (quote.status === 'akseptert') {
    return { label: t('Akseptert', 'Accepted'), tone: 'ok' };
  }
  if (quote.status === 'sendt') {
    return { label: t('Sendt', 'Sent'), tone: 'ok' };
  }
  if (quote.status === 'avslatt') {
    return { label: t('Avslått', 'Declined'), tone: 'warn' };
  }
  if (quote.is_expired || quote.status === 'utlopt') {
    return { label: t('Utløpt', 'Expired'), tone: 'warn' };
  }
  return { label: t('Utkast', 'Draft'), tone: 'muted' };
}

function renderSavedQuoteCard(
  container: HTMLElement,
  company: Company,
  quote: QuoteResponse,
  options: {
    banner?: string;
    onUpdated?: (fresh: QuoteResponse) => void;
    getCompany?: () => Company | null | undefined;
  } = {},
): void {
  const isOrder = quote.kind === 'ordrebekreftelse';
  const mayWrite = canInCompany(company, 'quotes:write');
  const mayConvert =
    canInCompany(company, 'invoices:write') || canInCompany(company, 'ledger:write');
  const statusMeta = quoteStatusInfo(quote);
  const editHref = `/tilbud/#tilbud-${quote.id}`;
  const kindLabel = isOrder
    ? t('Ordrebekreftelse', 'Order confirmation')
    : t('Tilbud', 'Quote');

  const isSameCompany = (): boolean => {
    if (options.getCompany === undefined) return true;
    return options.getCompany()?.id === company.id;
  };
  let actionInFlight = false;
  const mutatingButtons: HTMLButtonElement[] = [];
  const setMutatingDisabled = (disabled: boolean): void => {
    for (const btn of mutatingButtons) btn.disabled = disabled;
  };

  const article = document.createElement('article');
  article.className = 'compact-card';

  const statusBanner = document.createElement('p');
  statusBanner.className = 'status compact-card__status';
  if (options.banner) {
    setStatus(statusBanner, options.banner, 'ok');
  } else {
    statusBanner.hidden = true;
  }

  const badgeRow = document.createElement('div');
  badgeRow.className = 'compact-card__badge-row';

  const aiBadge = document.createElement('span');
  aiBadge.className = 'compact-badge';
  aiBadge.textContent = t('Fylt ut med KI', 'Filled with AI');

  const numBadge = document.createElement('span');
  numBadge.className = 'compact-badge compact-badge--muted';
  numBadge.textContent = `${kindLabel} ${quote.quote_number}`;

  const statusBadge = document.createElement('span');
  statusBadge.className =
    statusMeta.tone === 'ok'
      ? 'compact-badge compact-badge--ok'
      : statusMeta.tone === 'warn'
        ? 'compact-badge compact-badge--warn'
        : 'compact-badge compact-badge--muted';
  statusBadge.textContent = statusMeta.label;

  badgeRow.append(aiBadge, numBadge, statusBadge);

  const head = document.createElement('header');
  head.className = 'compact-card__head';
  const identity = document.createElement('div');
  identity.className = 'compact-card__identity';
  const buyerName = quote.buyer_name.trim() || t('Uten kunde', 'No customer');
  const avatar = document.createElement('span');
  avatar.className = 'compact-avatar';
  avatar.setAttribute('aria-hidden', 'true');
  avatar.textContent = counterpartyInitials(buyerName, isOrder ? 'OR' : 'TI');

  const titles = document.createElement('div');
  titles.className = 'compact-card__titles';
  const h2 = document.createElement('h3');
  h2.className = 'compact-card__title';
  h2.textContent = buyerName;
  h2.setAttribute('data-no-translate', '');
  const subParts: string[] = [];
  if (quote.buyer_orgnr) {
    subParts.push(
      t(`Org.nr. ${orgnummer(quote.buyer_orgnr)}`, `Org. no. ${orgnummer(quote.buyer_orgnr)}`),
    );
  }
  if (isOrder && quote.delivery_date) {
    subParts.push(
      t(`Levering ${isoDate(quote.delivery_date)}`, `Delivery ${isoDate(quote.delivery_date)}`),
    );
  } else if (quote.valid_until) {
    subParts.push(
      t(`Gyldig til ${isoDate(quote.valid_until)}`, `Valid until ${isoDate(quote.valid_until)}`),
    );
  }
  const sub = document.createElement('p');
  sub.className = 'compact-card__sub';
  sub.textContent = subParts.join(' · ') || isoDate(quote.issue_date);
  titles.append(h2, sub);
  identity.append(avatar, titles);

  const amountStack = document.createElement('div');
  amountStack.className = 'compact-card__amount-stack';
  const totalEl = document.createElement('div');
  totalEl.className = 'compact-card__amount';
  totalEl.textContent = kroner(quote.gross_total);
  const totalSub = document.createElement('span');
  totalSub.className = 'compact-card__amount-sub';
  totalSub.textContent = t('inkl. mva', 'incl. VAT');
  amountStack.append(totalEl, totalSub);
  head.append(identity, amountStack);

  const body = document.createElement('div');
  body.className = 'compact-card__body';

  const compactLines: CompactPreviewLine[] = quote.lines.map((ln) => {
    const qty = formatDecimalDisplay(ln.quantity);
    const qtyLabel = `${qty} ${ln.unit}`;
    const priceLabel = kroner(ln.unit_price);
    const metaBits = [t(`${qtyLabel} à ${priceLabel}`, `${qtyLabel} × ${priceLabel}`)];
    if (decimalSign(ln.discount_percent) > 0) {
      metaBits.push(
        t(
          `${formatDecimalDisplay(ln.discount_percent)} % rabatt`,
          `${formatDecimalDisplay(ln.discount_percent)}% discount`,
        ),
      );
    }
    metaBits.push(
      t(
        `${formatDecimalDisplay(ln.tax_rate_percent)} % mva`,
        `${formatDecimalDisplay(ln.tax_rate_percent)}% VAT`,
      ),
    );
    return {
      description: ln.description,
      meta: metaBits.join(' · '),
      amount: kroner(ln.net_amount),
    };
  });
  if (compactLines.length > 0) {
    body.append(buildCompactLinesList(compactLines, t('Linjer', 'Lines')));
  }

  const primaryRows: CompactPreviewRow[] = [
    { label: t('Sum eks. mva', 'Excl. VAT'), value: kroner(quote.net_total), numeric: true },
    { label: t('Mva', 'VAT'), value: kroner(quote.vat_total), numeric: true },
  ];
  if (isOrder && quote.delivery_date) {
    primaryRows.push({ label: t('Leveringsdato', 'Delivery date'), value: isoDate(quote.delivery_date) });
  } else if (quote.valid_until) {
    primaryRows.push({ label: t('Gyldig til', 'Valid until'), value: isoDate(quote.valid_until) });
  }
  body.append(buildCompactRowsList(primaryRows));

  const callout = document.createElement('div');
  callout.className = 'compact-callout compact-callout--ok';
  callout.append(makeCheckCircleSvg());
  const calloutSpan = document.createElement('span');
  calloutSpan.textContent =
    quote.converted_invoice_id !== null
      ? t(
          'Gjort om til fakturautkast i Faktura.',
          'Converted into an invoice draft in Invoices.',
        )
      : t(
          'Endrer ingenting i regnskapet før du eventuelt gjør om til faktura.',
          'Changes nothing in the ledger until you convert it into an invoice.',
        );
  callout.append(calloutSpan);
  body.append(callout);

  const detailRows: CompactPreviewRow[] = [
    { label: t('Dokumenttype', 'Document type'), value: kindLabel },
    { label: t('Dato', 'Issue date'), value: isoDate(quote.issue_date) },
  ];
  if (quote.valid_until) {
    detailRows.push({ label: t('Gyldig til', 'Valid until'), value: isoDate(quote.valid_until) });
  }
  if (quote.delivery_date) {
    detailRows.push({ label: t('Leveringsdato', 'Delivery date'), value: isoDate(quote.delivery_date) });
  }
  if (quote.buyer_orgnr) {
    detailRows.push({ label: t('Org.nr.', 'Org. no.'), value: orgnummer(quote.buyer_orgnr) });
  }
  const addr = [
    quote.buyer_address_line,
    [quote.buyer_postal_code, quote.buyer_city].filter(Boolean).join(' '),
  ]
    .filter(Boolean)
    .join(', ');
  if (addr !== '') {
    detailRows.push({ label: t('Adresse', 'Address'), value: addr, noTranslate: true });
  }
  if (quote.buyer_reference) {
    detailRows.push({
      label: t('Deres referanse', 'Your reference'),
      value: quote.buyer_reference,
      noTranslate: true,
    });
  }
  if (decimalSign(quote.allowance_total) > 0) {
    detailRows.push({
      label: t('Samlerabatt', 'Document discount'),
      value: kroner(quote.allowance_total),
      numeric: true,
    });
  }
  if (quote.intro_text) {
    detailRows.push({
      label: t('Innledning', 'Introduction'),
      value: quote.intro_text,
      stacked: true,
      noTranslate: true,
    });
  }
  if (quote.terms_text) {
    detailRows.push({
      label: t('Betingelser', 'Terms'),
      value: quote.terms_text,
      stacked: true,
      noTranslate: true,
    });
  }
  const moreDetails = buildCollapsedDetails(detailRows);

  const footer = document.createElement('footer');
  footer.className = 'compact-card__footer';
  const footLeft = document.createElement('div');
  footLeft.className = 'compact-card__footer-left';

  const editLink = document.createElement('a');
  editLink.className = 'compact-edit-btn';
  editLink.href = editHref;
  editLink.append(makePencilSvg());
  const editSpan = document.createElement('span');
  editSpan.textContent = t('Rediger', 'Edit');
  editLink.append(editSpan);

  const previewBtn = document.createElement('button');
  previewBtn.type = 'button';
  previewBtn.className = 'btn btn-ghost btn-small';
  previewBtn.textContent = t('Forhåndsvis', 'Preview');
  previewBtn.addEventListener('click', () => {
    if (!isSameCompany()) return;
    openInlineQuotePdfDialog({
      companyId: company.id,
      quoteId: quote.id,
      title: `${kindLabel} ${quote.quote_number} · ${buyerName}`,
      editHref,
      quoteNumber: quote.quote_number,
      kind: quote.kind,
    });
  });
  footLeft.append(editLink, previewBtn);

  const footRight = document.createElement('div');
  footRight.className = 'compact-card__footer-right';
  if (quote.converted_invoice_id !== null) {
    const invLink = document.createElement('a');
    invLink.className = 'btn btn-primary btn-small';
    invLink.href = `/faktura/#utkast-${quote.converted_invoice_id}`;
    invLink.textContent = t('Åpne fakturautkast →', 'Open invoice draft →');
    footRight.append(invLink);
  } else if (mayConvert && quote.status !== 'avslatt') {
    const convertBtn = document.createElement('button');
    convertBtn.type = 'button';
    convertBtn.className = 'btn btn-primary btn-small';
    convertBtn.textContent = t('Lag fakturautkast', 'Create invoice draft');
    mutatingButtons.push(convertBtn);
    convertBtn.addEventListener('click', async () => {
      if (actionInFlight || !isSameCompany()) return;
      actionInFlight = true;
      setMutatingDisabled(true);
      show(statusBanner, false);
      try {
        const res = await convertQuoteToInvoice(company.id, quote.id);
        if (!isSameCompany()) return;
        options.onUpdated?.(res.quote);
        renderSavedQuoteCard(container, company, res.quote, {
          banner: t(
            `Opprettet fakturautkast #${res.invoice_id}. Åpne i Faktura for å sende.`,
            `Created invoice draft #${res.invoice_id}. Open in Invoices to issue.`,
          ),
          onUpdated: options.onUpdated,
          getCompany: options.getCompany,
        });
      } catch (err: unknown) {
        if (!isSameCompany()) return;
        actionInFlight = false;
        setMutatingDisabled(false);
        setStatus(
          statusBanner,
          err instanceof ApiError
            ? err.message
            : t('Kunne ikke lage fakturautkast.', 'Could not create invoice draft.'),
        );
      }
    });
    footRight.append(convertBtn);
  }
  footer.append(footLeft, footRight);

  const secondaryRow = document.createElement('div');
  secondaryRow.className = 'compact-card__secondary-row';

  const pdfBtn = createDownloadButton(
    t('Last ned PDF', 'Download PDF'),
    'btn btn-ghost btn-small',
    (btn) => {
      if (!isSameCompany()) return Promise.resolve();
      return downloadQuotePdf(company.id, quote, btn, statusBanner);
    },
  );
  pdfBtn.dataset.role = 'quote-download-pdf';
  secondaryRow.append(pdfBtn);

  if (mayWrite && quote.status === 'utkast') {
    const sentBtn = document.createElement('button');
    sentBtn.type = 'button';
    sentBtn.className = 'btn btn-ghost btn-small';
    sentBtn.textContent = t('Marker som sendt', 'Mark as sent');
    mutatingButtons.push(sentBtn);
    sentBtn.addEventListener('click', async () => {
      if (actionInFlight || !isSameCompany()) return;
      actionInFlight = true;
      setMutatingDisabled(true);
      show(statusBanner, false);
      try {
        const fresh = await updateQuoteStatus(
          company.id,
          quote.id,
          'sendt',
          undefined,
          quote.content_fingerprint ?? null,
        );
        if (!isSameCompany()) return;
        options.onUpdated?.(fresh);
        renderSavedQuoteCard(container, company, fresh, {
          banner: t('Markert som sendt.', 'Marked as sent.'),
          onUpdated: options.onUpdated,
          getCompany: options.getCompany,
        });
      } catch (err: unknown) {
        if (!isSameCompany()) return;
        actionInFlight = false;
        setMutatingDisabled(false);
        setStatus(
          statusBanner,
          err instanceof ApiError
            ? err.message
            : t('Kunne ikke oppdatere status.', 'Could not update status.'),
        );
      }
    });
    secondaryRow.append(sentBtn);
  }

  if (mayWrite && !isOrder && (quote.status === 'utkast' || quote.status === 'sendt')) {
    const orderBtn = document.createElement('button');
    orderBtn.type = 'button';
    orderBtn.className = 'btn btn-ghost btn-small';
    orderBtn.textContent = t('Gjør om til ordrebekreftelse', 'Convert to order confirmation');
    mutatingButtons.push(orderBtn);
    orderBtn.addEventListener('click', async () => {
      if (actionInFlight || !isSameCompany()) return;
      actionInFlight = true;
      setMutatingDisabled(true);
      show(statusBanner, false);
      try {
        const fresh = await updateQuoteStatus(
          company.id,
          quote.id,
          'ordrebekreftelse',
          undefined,
          quote.content_fingerprint ?? null,
        );
        if (!isSameCompany()) return;
        options.onUpdated?.(fresh);
        renderSavedQuoteCard(container, company, fresh, {
          banner: t('Gjort om til ordrebekreftelse.', 'Converted to order confirmation.'),
          onUpdated: options.onUpdated,
          getCompany: options.getCompany,
        });
      } catch (err: unknown) {
        if (!isSameCompany()) return;
        actionInFlight = false;
        setMutatingDisabled(false);
        setStatus(
          statusBanner,
          err instanceof ApiError
            ? err.message
            : t('Kunne ikke gjøre om til ordrebekreftelse.', 'Could not convert to order confirmation.'),
        );
      }
    });
    secondaryRow.append(orderBtn);
  }

  if (mayWrite && quote.status === 'utkast') {
    const discardBtn = document.createElement('button');
    discardBtn.type = 'button';
    discardBtn.className = 'btn btn-ghost btn-small';
    discardBtn.textContent = t('Forkast utkast', 'Discard draft');
    mutatingButtons.push(discardBtn);
    discardBtn.addEventListener('click', async () => {
      if (actionInFlight || !isSameCompany()) return;
      const ok = window.confirm(
        t(
          `Vil du slette ${kindLabel.toLowerCase()} ${quote.quote_number}?`,
          `Delete ${kindLabel.toLowerCase()} ${quote.quote_number}?`,
        ),
      );
      if (!ok || actionInFlight || !isSameCompany()) return;
      actionInFlight = true;
      setMutatingDisabled(true);
      show(statusBanner, false);
      try {
        await deleteQuote(company.id, quote.id);
        if (!isSameCompany()) return;
        const pill = document.createElement('p');
        pill.className = 'inline-inv-muted-pill';
        pill.textContent = t('Utkastet er slettet.', 'Draft has been deleted.');
        container.replaceChildren(pill);
      } catch (err: unknown) {
        if (!isSameCompany()) return;
        actionInFlight = false;
        setMutatingDisabled(false);
        setStatus(
          statusBanner,
          err instanceof ApiError
            ? err.message
            : t('Kunne ikke slette utkastet.', 'Could not delete draft.'),
        );
      }
    });
    secondaryRow.append(discardBtn);
  }

  article.append(statusBanner, badgeRow, head, body);
  if (moreDetails !== null) article.append(moreDetails);
  article.append(footer, secondaryRow);
  container.replaceChildren(article);
}

/**
 * Mount the collapsed inline quote / order confirmation card for `utkast_tilbud`.
 */
export function mountInlineQuoteFromChatAction(
  proposal: ChatActionProposal,
  host: InlineQuoteHost,
): HTMLElement {
  const container = document.createElement('div');
  container.className = 'inline-invoice-host';

  const company = host.getCompany();
  if (company === null || company === undefined) return container;

  let hydrateTicket = 0;

  const hydrateQuote = async (quoteId: number, banner?: string): Promise<void> => {
    const active = host.getCompany();
    if (active === null || active === undefined || active.id !== company.id) return;
    const ticket = ++hydrateTicket;
    renderLoadingState(container, t('Henter dokument …', 'Loading document …'));
    try {
      const quote = await getQuote(active.id, quoteId);
      if (ticket !== hydrateTicket || host.getCompany()?.id !== active.id) return;
      renderSavedQuoteCard(container, active, quote, {
        banner,
        getCompany: host.getCompany,
      });
    } catch (err: unknown) {
      if (ticket !== hydrateTicket || host.getCompany()?.id !== active.id) return;
      if (err instanceof ApiError && err.status === 404) {
        const pill = document.createElement('p');
        pill.className = 'inline-inv-muted-pill';
        pill.textContent = t('Utkastet er slettet.', 'Draft has been deleted.');
        container.replaceChildren(pill);
        return;
      }
      const box = document.createElement('div');
      box.className = 'inline-inv-state-card';
      const p = document.createElement('p');
      p.className = 'inline-inv-state-card__sub';
      p.textContent =
        err instanceof ApiError
          ? err.message
          : t('Fikk ikke hentet dokumentet.', 'Could not load the document.');
      box.append(p);
      container.replaceChildren(box);
    }
  };

  const executeAndHydrate = async (
    clarificationAnswers?: Record<string, string>,
  ): Promise<void> => {
    const active = host.getCompany();
    if (
      active === null ||
      active === undefined ||
      active.id !== company.id ||
      !canInCompany(active, 'quotes:write') ||
      proposal.executed
    ) {
      return;
    }
    if (!tryAcquireProposalExecution(proposal)) return;
    try {
      let threadId = host.getActiveThreadId();
      if (threadId === null && host.ensureThread !== undefined) {
        threadId = await host.ensureThread();
      }
      if (host.getCompany()?.id !== active.id) return;
      if (threadId === null) {
        throw new ApiError(
          400,
          t('Ingen aktiv samtale.', 'No active conversation.'),
          'no_thread',
        );
      }
      const buyerChoice = clarificationAnswers?.buyer_register_confirm;
      const legacyChoice: 'accept' | 'dismiss' | undefined =
        buyerChoice === 'accept' || buyerChoice === 'dismiss' ? buyerChoice : undefined;
      const hasAnswers =
        clarificationAnswers !== undefined && Object.keys(clarificationAnswers).length > 0;
      const res = await executeKiChatAction(active.id, threadId, {
        ...buildExecuteActionBase(proposal),
        ...(legacyChoice !== undefined ? { buyer_suggestion_choice: legacyChoice } : {}),
        ...(hasAnswers ? { clarification_answers: clarificationAnswers } : {}),
      });
      proposal.executed = true;
      proposal.result_kind = res.result_kind;
      proposal.result_id = res.result_id;
      proposal.result_label = res.result_label;
      proposal.result_url = res.result_url;
      if (host.getCompany()?.id !== active.id) return;
      host.onExecuted?.(proposal);
      await hydrateQuote(res.result_id, res.summary);
    } finally {
      releaseProposalExecution(proposal);
    }
  };

  if (proposal.executed) {
    if (proposal.result_id !== null && proposal.result_id > 0) {
      void hydrateQuote(proposal.result_id);
    } else {
      const pill = document.createElement('p');
      pill.className = 'inline-inv-muted-pill';
      pill.textContent = proposal.result_label?.trim() || t('Utkastet er opprettet.', 'Draft has been created.');
      container.replaceChildren(pill);
    }
    return container;
  }

  const mountPending = (answers?: Record<string, string>): void => {
    const active = host.getCompany();
    if (active === null || active === undefined || active.id !== company.id) return;
    const mayWrite = canInCompany(active, 'quotes:write');
    const openEdit = (): void => {
      const current = host.getCompany();
      if (
        current === null ||
        current === undefined ||
        current.id !== company.id ||
        !canInCompany(current, 'quotes:write') ||
        proposal.executed ||
        isProposalExecuting(proposal)
      ) {
        return;
      }
      openProposalQuickEditDialog(proposal, current, {
        onUpdated: () => {
          mountPending(answers);
          host.onProposalEdited?.(proposal);
        },
      });
    };
    renderPendingQuoteCard(container, proposal, active, {
      onConfirm: () => executeAndHydrate(answers),
      onPreview: () => {
        const current = host.getCompany();
        if (current === null || current === undefined || current.id !== company.id) return;
        const canEditNow =
          canInCompany(current, 'quotes:write') && !proposal.executed && !isProposalExecuting(proposal);
        openProposalPreviewDialog(proposal, current, {
          mayWrite: canEditNow,
          onEdit: canEditNow ? openEdit : undefined,
        });
      },
      onEdit: mayWrite ? openEdit : undefined,
    });
  };

  const queue = getChatActionClarifications(proposal);
  if (queue.length > 0 && canInCompany(company, 'quotes:write')) {
    const answers: Record<string, string> = {};
    const stepThrough = (index: number): void => {
      const current = queue[index];
      if (current === undefined) {
        mountPending(answers);
        return;
      }
      renderDraftClarificationCard(container, current, {
        stepIndex: index,
        stepTotal: queue.length,
        onOption: (opt) => {
          if (host.getCompany()?.id !== company.id) return;
          if (opt.reply_text && !opt.patch && host.onClarificationReply !== undefined) {
            host.onClarificationReply(opt.reply_text);
            return;
          }
          answers[current.key] = opt.id;
          stepThrough(index + 1);
        },
        onFreeText:
          host.onClarificationReply !== undefined
            ? (reply) => {
                if (host.getCompany()?.id !== company.id) return;
                host.onClarificationReply?.(
                  buildClarificationFollowUpPrompt(undefined, current, reply),
                );
              }
            : undefined,
      });
    };
    stepThrough(0);
    return container;
  }

  mountPending();
  return container;
}
