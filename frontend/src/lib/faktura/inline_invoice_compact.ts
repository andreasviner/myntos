/**
 * Compact interactive draft review card shared by `/` (front page) and `/ki/`
 * (AI chat) mounts in `inline_invoice_card.ts`.
 *
 * Mirrors `/faktura/` (`FakturaReviewCard.astro` + `review.ts` +
 * `delivery_ehf.ts`) using the same pure helpers (`compact_review.ts`,
 * `peppol.ts`) and `compact-cards.css`, while gating every irreversible
 * issue/EHF send behind `openInlineInvoiceConfirmDialog`.
 */
import {
  ApiError,
  checkFaktura,
  deleteFaktura,
  getPeppolRecipient,
  type Company,
  type EhfSending,
  type Faktura,
} from '../api';
import type { ChatActionProposal } from '../api_autopost';
import { bankAccountDisplayName, resolveInvoiceBankAccount } from '../bank_account_kinds';
import { counterpartyInitials } from '../compact_card';
import { setStatus, show } from '../dom';
import { activateCompanyEhf, startConfirmAndActivateEhf } from '../ehf-setup';
import { t } from '../i18n';
import { delivery, type Delivery } from '../peppol';
import { canInCompany, isTestCompany, setActiveCompany } from '../session';
import {
  compactDeliveryLabel,
  compactInvoiceLines,
  compactInvoiceSubtitle,
  compactInvoiceSummaryRows,
  compactPaymentMeta,
} from './compact_review';
import { createDownloadButton, downloadFakturaPdf } from './downloads';
import {
  openInlineInvoiceConfirmDialog,
  openInlineInvoicePdfDialog,
} from './inline_invoice_dialog';
import { invalidateInlineInvoiceEnv, type InlineInvoiceEnv } from './inline_invoice_payload';
import {
  buildAllDetailsDisclosure,
  makeCheckCircleSvg,
  makePencilSvg,
  renderIssuedReceiptCard,
} from './inline_invoice_views';
import {
  formatMoney,
  localizedActivateSendOnlyLabel,
  localizedConfirmAndActivateLabel,
  localizedIssueAndSendLabel,
  localizedIssueLabel,
  localizedIssueOnlyLabel,
} from './labels';

export interface InlineInvoiceHost {
  surface: 'frontpage' | 'chat';
  getCompany: () => Company | null | undefined;
  getActiveThreadId?: () => number | null;
  ensureThread?: () => Promise<number | null>;
  promptText?: string;
  onDraftReady?: (draft: Faktura) => void;
  onDraftIssued?: (issued: Faktura, delivery: Delivery, sending: EhfSending | null) => void;
  onDraftDiscarded?: (draftId: number) => void;
  onActionUpdated?: (updated: ChatActionProposal) => void;
  onProposalEdited?: (updated: ChatActionProposal) => void;
  onClarificationReply?: (replyText: string) => void;
}

export function renderCompactDraftCard(
  container: HTMLElement,
  company: Company,
  saved: Faktura,
  env: InlineInvoiceEnv,
  host: InlineInvoiceHost,
  options: { warnings?: readonly string[]; invoiceEmail?: string | null } = {},
): void {
  const isTest = isTestCompany(company);
  const mayWrite =
    canInCompany(company, 'invoices:write') || canInCompany(company, 'ledger:write');
  const mayRegister = canInCompany(company, 'organization:manage');
  let currentDraft = saved;
  let currentEnv = env;
  let currentDelivery: Delivery = delivery(saved, env.peppol, null);
  let deliveryAskGen = 0;

  const article = document.createElement('article');
  article.className = 'compact-card';

  const statusBanner = document.createElement('p');
  statusBanner.className = 'status compact-card__status';
  const bannerWarnings = [...(options.warnings ?? [])];
  if (options.invoiceEmail?.trim()) {
    bannerWarnings.push(
      t(
        `Faktura-e-post: ${options.invoiceEmail.trim()} (brukes ved e-postutsending).`,
        `Invoice email: ${options.invoiceEmail.trim()} (used when sending by email).`,
      ),
    );
  }
  if (bannerWarnings.length > 0) {
    setStatus(statusBanner, bannerWarnings.join(' '), 'ok');
  } else {
    statusBanner.hidden = true;
  }

  const badgeRow = document.createElement('div');
  badgeRow.className = 'compact-card__badge-row';
  const badge = document.createElement('span');
  badge.className = 'compact-badge';
  badge.textContent = t('Fylt ut med KI', 'Filled with AI');
  badgeRow.append(badge);

  const head = document.createElement('header');
  head.className = 'compact-card__head';
  const identity = document.createElement('div');
  identity.className = 'compact-card__identity';
  const buyerName = saved.buyer_name.trim() || t('Uten kjøper', 'No buyer');
  const avatar = document.createElement('span');
  avatar.className = 'compact-avatar';
  avatar.setAttribute('aria-hidden', 'true');
  avatar.textContent = counterpartyInitials(buyerName, 'F');
  const titles = document.createElement('div');
  titles.className = 'compact-card__titles';
  const h2 = document.createElement('h2');
  h2.className = 'compact-card__title';
  h2.textContent = buyerName;
  if (saved.buyer_name.trim() !== '') h2.setAttribute('data-no-translate', '');
  const sub = document.createElement('p');
  sub.className = 'compact-card__sub';
  sub.textContent = compactInvoiceSubtitle(saved, {
    nextDocNumber: env.nextNumber?.document_number,
    isTest,
  });
  titles.append(h2, sub);
  identity.append(avatar, titles);

  const totalEl = document.createElement('div');
  totalEl.className = 'compact-card__amount';
  totalEl.textContent = formatMoney(saved.gross_total, saved.currency_code);
  head.append(identity, totalEl);

  const body = document.createElement('div');
  body.className = 'compact-card__body';

  const linesUl = document.createElement('ul');
  linesUl.className = 'compact-lines';
  linesUl.setAttribute('aria-label', t('Fakturalinjer', 'Invoice lines'));
  const unitLabelOf = (code: string): string =>
    env.catalogue.units.find((entry) => entry.code === code)?.label ?? code;
  const lineItems = compactInvoiceLines(saved.lines, saved.currency_code, unitLabelOf);
  for (const item of lineItems) {
    const li = document.createElement('li');
    li.className = 'compact-line';
    const main = document.createElement('div');
    main.className = 'compact-line__main';
    const desc = document.createElement('span');
    desc.className = 'compact-line__desc';
    desc.textContent = item.description;
    desc.setAttribute('data-no-translate', '');
    const meta = document.createElement('span');
    meta.className = 'compact-line__meta';
    meta.textContent = item.meta;
    main.append(desc, meta);
    const amount = document.createElement('span');
    amount.className = 'compact-row__value compact-row__value--num';
    amount.textContent = item.amount;
    li.append(main, amount);
    linesUl.append(li);
  }
  show(linesUl, lineItems.length > 0);

  const rowsDl = document.createElement('dl');
  rowsDl.className = 'compact-rows';
  let deliveryValueEl: HTMLElement | null = null;
  const summaryRows = compactInvoiceSummaryRows(saved, {
    delivery: currentDelivery,
    waiting: true,
    isTest,
    companyCity: company.city,
  });
  for (const item of summaryRows) {
    const row = document.createElement('div');
    row.className = item.stacked ? 'compact-row compact-row--stack' : 'compact-row';
    const dt = document.createElement('dt');
    dt.className = 'compact-row__label';
    dt.textContent = item.label;
    const dd = document.createElement('dd');
    dd.className = item.numeric
      ? 'compact-row__value compact-row__value--num'
      : 'compact-row__value';
    dd.textContent = item.value;
    if (item.valueId === 'review-compact-delivery') {
      deliveryValueEl = dd;
    }
    row.append(dt, dd);
    rowsDl.append(row);
  }

  const accountName = bankAccountDisplayName(
    resolveInvoiceBankAccount(saved, company.bank_accounts),
  );
  const paymentMeta = compactPaymentMeta(saved, {
    nextKid: env.nextNumber?.payment_reference,
    isTest,
    accountName,
  });
  const callout = document.createElement('div');
  callout.className = isTest
    ? 'compact-callout compact-callout--warn'
    : 'compact-callout compact-callout--ok';
  callout.append(makeCheckCircleSvg());
  const calloutSpan = document.createElement('span');
  calloutSpan.textContent = paymentMeta ?? '';
  callout.append(calloutSpan);
  show(callout, paymentMeta !== null);

  // § 5-1 compliance findings
  const violations = saved.violations ?? [];
  const orderedViolations = [
    ...violations.filter((v) => v.severity === 'blokkerende'),
    ...violations.filter((v) => v.severity !== 'blokkerende'),
  ];
  const blockingCount = orderedViolations.filter((v) => v.severity === 'blokkerende').length;
  const warningCount = orderedViolations.length - blockingCount;
  const findingsBox = document.createElement('div');
  findingsBox.className = 'compact-findings';
  show(findingsBox, orderedViolations.length > 0);
  if (blockingCount > 0) findingsBox.dataset.tone = 'error';
  else if (warningCount > 0) findingsBox.dataset.tone = 'warn';

  const findingsTitle = document.createElement('h3');
  findingsTitle.className = 'findings-title';
  findingsTitle.textContent =
    blockingCount > 0
      ? t(
          `${blockingCount} ting må rettes først`,
          blockingCount === 1
            ? '1 item must be fixed first'
            : `${blockingCount} items must be fixed first`,
        )
      : t(
          `${warningCount} ting er verdt å vite`,
          warningCount === 1 ? '1 thing worth knowing' : `${warningCount} things worth knowing`,
        );
  const violationsUl = document.createElement('ul');
  violationsUl.className = 'violations';
  for (const v of orderedViolations) {
    const li = document.createElement('li');
    li.dataset.severity = v.severity;
    const msgSpan = document.createElement('span');
    msgSpan.textContent = v.message;
    const ruleSpan = document.createElement('span');
    ruleSpan.className = 'rule';
    ruleSpan.textContent = v.rule;
    li.append(msgSpan, ruleSpan);
    if (v.field === 'vat_threshold') {
      const link = document.createElement('a');
      link.className = 'btn btn-ghost btn-small';
      link.href = '/mva-registrering/';
      link.textContent = t('Åpne mva-registrering →', 'Open VAT registration →');
      li.append(link);
    }
    violationsUl.append(li);
  }
  findingsBox.append(findingsTitle, violationsUl);

  // Inline EHF setup box when B2B invoice requires Peppol activation
  const ehfBox = document.createElement('div');
  ehfBox.className = 'compact-efaktura-box review-efaktura';
  ehfBox.hidden = true;
  const ehfStep = document.createElement('p');
  ehfStep.className = 'card-hint';
  const ehfStatus = document.createElement('p');
  ehfStatus.className = 'status';
  ehfStatus.hidden = true;
  const ehfBtns = document.createElement('div');
  ehfBtns.className = 'form-actions';
  const ehfConfirmBtn = document.createElement('button');
  ehfConfirmBtn.type = 'button';
  ehfConfirmBtn.className = 'btn btn-primary btn-small';
  ehfConfirmBtn.textContent = localizedConfirmAndActivateLabel();
  const ehfActivateBtn = document.createElement('button');
  ehfActivateBtn.type = 'button';
  ehfActivateBtn.className = 'btn btn-primary btn-small';
  ehfActivateBtn.textContent = localizedActivateSendOnlyLabel();
  ehfBtns.append(ehfConfirmBtn, ehfActivateBtn);
  ehfBox.append(ehfStep, ehfStatus, ehfBtns);

  body.append(linesUl, rowsDl, callout, findingsBox, ehfBox);

  const moreDetails = buildAllDetailsDisclosure(company, saved, env);

  // Footer controls: Rediger | Forhåndsvis | Utsted og send som EHF
  const footer = document.createElement('footer');
  footer.className = 'compact-card__footer';
  const footLeft = document.createElement('div');
  footLeft.className = 'compact-card__footer-left';
  const editBtn = document.createElement('button');
  editBtn.type = 'button';
  editBtn.className = 'compact-edit-btn';
  editBtn.append(makePencilSvg());
  const editLabel = document.createElement('span');
  editLabel.textContent = t('Rediger', 'Edit');
  editBtn.append(editLabel);
  const goToEdit = (): void => {
    window.location.href = `/faktura/#utkast-${currentDraft.id}`;
  };
  editBtn.addEventListener('click', goToEdit);
  footLeft.append(editBtn);

  const footRight = document.createElement('div');
  footRight.className = 'compact-card__footer-right';

  const previewBtn = document.createElement('button');
  previewBtn.type = 'button';
  previewBtn.className = 'btn btn-ghost';
  previewBtn.textContent = t('Forhåndsvis', 'Preview');
  previewBtn.addEventListener('click', () => {
    openInlineInvoicePdfDialog({
      companyId: company.id,
      documentId: currentDraft.id,
      onEdit: goToEdit,
    });
  });

  const issueBtn = document.createElement('button');
  issueBtn.type = 'button';
  issueBtn.className = 'btn btn-primary';
  issueBtn.textContent = localizedIssueLabel();
  issueBtn.disabled = !mayWrite || blockingCount > 0;
  footRight.append(previewBtn, issueBtn);
  footer.append(footLeft, footRight);

  // Secondary row: Utsted uten å sende | Last ned PDF-utkast | Forkast utkast
  const secondaryRow = document.createElement('div');
  secondaryRow.className = 'compact-card__secondary-row';

  const issueOnlyBtn = document.createElement('button');
  issueOnlyBtn.type = 'button';
  issueOnlyBtn.className = 'btn-link';
  issueOnlyBtn.textContent = localizedIssueOnlyLabel();
  issueOnlyBtn.hidden = true;

  const pdfDraftBtn = createDownloadButton(
    t('Last ned PDF-utkast', 'Download PDF draft'),
    'btn-link',
    (btn) => downloadFakturaPdf(company.id, currentDraft, btn, statusBanner),
  );

  const discardBtn = document.createElement('button');
  discardBtn.type = 'button';
  discardBtn.className = 'btn-link';
  discardBtn.textContent = t('Forkast utkast', 'Discard draft');
  show(discardBtn, mayWrite);
  discardBtn.addEventListener('click', async () => {
    if (discardBtn.disabled) return;
    if (
      !window.confirm(
        t(
          `Slette fakturautkastet til ${buyerName}?`,
          `Delete the invoice draft for ${buyerName}?`,
        ),
      )
    ) {
      return;
    }
    discardBtn.disabled = true;
    try {
      await deleteFaktura(company.id, currentDraft.id);
      if (!article.isConnected) return;
      const pill = document.createElement('p');
      pill.className = 'inline-inv-muted-pill';
      pill.textContent = t('Fakturautkastet er forkastet.', 'Invoice draft discarded.');
      container.replaceChildren(pill);
      host.onDraftDiscarded?.(currentDraft.id);
    } catch (err: unknown) {
      discardBtn.disabled = false;
      if (!article.isConnected) return;
      setStatus(
        statusBanner,
        err instanceof ApiError ? err.message : t('Sletting feilet.', 'Deletion failed.'),
      );
    }
  });

  secondaryRow.append(issueOnlyBtn, pdfDraftBtn, discardBtn);
  article.append(statusBanner, badgeRow, head, body, moreDetails, footer, secondaryRow);
  container.replaceChildren(article);

  const openConfirm = (sendEhf: boolean): void => {
    openInlineInvoiceConfirmDialog({
      company,
      draft: currentDraft,
      delivery: currentDelivery,
      sendEhf,
      onIssued: (issued, deliv, sending) => {
        invalidateInlineInvoiceEnv(company.id);
        renderIssuedReceiptCard(container, company, issued, deliv, currentEnv);
        host.onDraftIssued?.(issued, deliv, sending);
      },
    });
  };
  issueBtn.addEventListener('click', () => openConfirm(currentDelivery === 'ehf'));
  issueOnlyBtn.addEventListener('click', () => openConfirm(false));

  const applyDelivery = (how: Delivery, waiting: boolean): void => {
    currentDelivery = how;
    const sends = how === 'ehf';
    const setupBlocked = how === 'not-registered';
    issueBtn.textContent = sends ? localizedIssueAndSendLabel() : localizedIssueLabel();
    issueBtn.disabled = !mayWrite || blockingCount > 0 || waiting || setupBlocked;
    issueOnlyBtn.disabled = waiting;
    show(issueOnlyBtn, mayWrite && sends && blockingCount === 0 && !setupBlocked);
    if (deliveryValueEl !== null) {
      deliveryValueEl.textContent = compactDeliveryLabel(how, { waiting, isTest });
    }
    const confirmed = currentEnv.peppol?.company_confirmed === true;
    show(ehfBox, setupBlocked);
    if (setupBlocked) {
      ehfStep.textContent = !confirmed && mayRegister
        ? t(
            'Bekreft selskapet med ID-porten og aktiver e-faktura (EHF) før du utsteder til bedrifter.',
            'Confirm the company with ID-porten and activate e-invoicing (EHF) before issuing to businesses.',
          )
        : confirmed && mayRegister
          ? t(
              'Aktiver e-faktura (EHF) for selskapet før du utsteder fakturaen.',
              'Activate e-invoicing (EHF) for the company before issuing the invoice.',
            )
          : t(
              'En eier eller administrator må aktivere e-faktura under Innstillinger for selskapet → Tilkoblinger.',
              'An owner or administrator must activate e-invoicing under Company settings → Connections.',
            );
      show(ehfConfirmBtn, !confirmed && mayRegister);
      show(ehfActivateBtn, confirmed && mayRegister);
    }
  };

  ehfConfirmBtn.addEventListener('click', async () => {
    if (ehfConfirmBtn.disabled) return;
    ehfConfirmBtn.disabled = true;
    setStatus(
      ehfStatus,
      t('Åpner ID-porten for å aktivere e-faktura …', 'Opening ID-porten to activate e-invoicing …'),
      'ok',
    );
    try {
      const res = await startConfirmAndActivateEhf(
        company,
        'send_and_receive',
        `/faktura/#utkast-${currentDraft.id}`,
        {
          fallbackToSendOnly: true,
          onCompanyConfirmed: (updatedCompany) => setActiveCompany(updatedCompany),
        },
      );
      if (!article.isConnected) return;
      if (res.status === 'done' && res.activation) {
        invalidateInlineInvoiceEnv(company.id);
        currentEnv = { ...currentEnv, peppol: res.activation.standing };
        const freshViolations = await checkFaktura(company.id, currentDraft.id);
        if (!article.isConnected) return;
        currentDraft = { ...currentDraft, violations: freshViolations };
        renderCompactDraftCard(container, company, currentDraft, currentEnv, host, options);
      } else if (res.status === 'cancelled') {
        ehfConfirmBtn.disabled = false;
        setStatus(
          ehfStatus,
          t('Bekreftelsen ble avbrutt.', 'Confirmation was cancelled.'),
        );
      }
    } catch (err: unknown) {
      ehfConfirmBtn.disabled = false;
      if (!article.isConnected) return;
      setStatus(
        ehfStatus,
        err instanceof ApiError
          ? err.message
          : t('Fikk ikke aktivert e-faktura.', 'Could not activate e-invoicing.'),
      );
    }
  });

  ehfActivateBtn.addEventListener('click', async () => {
    if (ehfActivateBtn.disabled) return;
    ehfActivateBtn.disabled = true;
    setStatus(ehfStatus, t('Aktiverer e-faktura …', 'Activating e-invoicing …'), 'ok');
    try {
      const activation = await activateCompanyEhf(company.id, 'send_only', {
        fallbackToSendOnly: true,
      });
      if (!article.isConnected) return;
      invalidateInlineInvoiceEnv(company.id);
      currentEnv = { ...currentEnv, peppol: activation.standing };
      const freshViolations = await checkFaktura(company.id, currentDraft.id);
      if (!article.isConnected) return;
      currentDraft = { ...currentDraft, violations: freshViolations };
      renderCompactDraftCard(container, company, currentDraft, currentEnv, host, options);
    } catch (err: unknown) {
      ehfActivateBtn.disabled = false;
      if (!article.isConnected) return;
      setStatus(
        ehfStatus,
        err instanceof ApiError
          ? err.message
          : t('Fikk ikke aktivert e-faktura.', 'Could not activate e-invoicing.'),
      );
    }
  });

  const orgnr = saved.buyer_orgnr;
  const askingPeppol = blockingCount === 0 && env.peppol?.can_send === true && Boolean(orgnr);
  applyDelivery(delivery(saved, env.peppol, null), askingPeppol);
  if (askingPeppol && orgnr) {
    const gen = ++deliveryAskGen;
    void getPeppolRecipient(company.id, orgnr)
      .then((res) => {
        if (gen !== deliveryAskGen || !article.isConnected) return;
        applyDelivery(delivery(currentDraft, currentEnv.peppol, res.can_receive), false);
      })
      .catch(() => {
        if (gen !== deliveryAskGen || !article.isConnected) return;
        applyDelivery(delivery(currentDraft, currentEnv.peppol, null), false);
      });
  }
}
