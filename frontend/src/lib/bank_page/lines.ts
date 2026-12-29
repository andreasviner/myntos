import { applyBankRulesBatch, listBankLines, removeBankMatch, type BankLine } from '../api';
import { refreshFailedNotice } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { isoDate } from '../format';
import { t, translateText } from '../i18n';
import { createActionControls, type LineActionControls } from './line_create_form';
import {
  computeVisibleCount,
  formatLineDisplay,
  resolveSuggestionVisibility,
} from './line_display';
import {
  invoiceNote,
  invoiceSettle,
  psd2BookingRow,
  ruleSuggestionRow,
  subledgerSuggestionList,
  suggestionList,
  supplierInvoiceSuggestionList,
} from './line_suggestions';
import {
  LINES_INITIAL_VISIBLE,
  LINES_PAGE_SIZE,
  LINES_VISIBLE_STEP,
  activeLineFilterOptions,
  hasActiveLineFilters,
  isLineMatched,
  lockLineAction,
  mayRead,
  mayWrite,
  message,
  node,
  signed,
  unlockLineAction,
  type BankPageContext,
} from './state';
import {
  bankAccountPill,
  createTriagePanelController,
  internalTransferRow,
  kiProposalRow,
  refundHintRow,
  smartSuggestionRow,
} from './triage';
import { filterLinesForTriage } from './triage_logic';

export interface LinesController {
  refreshLines(options?: {
    append?: boolean;
    resetVisible?: boolean;
    preserveStatus?: boolean;
  }): Promise<void>;
  rerenderLinesOnLangChange(): void;
  updateBatchRulesBar(): void;
  updateLinesPager(): void;
}

export function createLinesController(ctx: BankPageContext): LinesController {
  const linesListEl = el<HTMLUListElement>('#lines');
  const triagePanel = createTriagePanelController(ctx, (resetVisible = true) =>
    renderCurrentLines(resetVisible),
  );

  function filteredLines(): BankLine[] {
    if (ctx.filter.value !== 'uavstemt') return ctx.currentLines;
    return filterLinesForTriage(ctx.currentLines, ctx.triageFilter);
  }

  function renderCurrentLines(resetVisible = false): void {
    triagePanel.updateTriagePanel();
    const pool = filteredLines();
    if (resetVisible) {
      ctx.linesVisibleCount = computeVisibleCount(
        ctx.linesVisibleCount,
        pool.length,
        LINES_INITIAL_VISIBLE,
        LINES_VISIBLE_STEP,
        'reset',
      );
    }
    const visible = pool.slice(0, ctx.linesVisibleCount);
    // Abort per-row document listeners before replacing DOM rows so repeated refreshes cannot leak.
    ctx.renderAbort.abort();
    ctx.renderAbort = new AbortController();
    linesListEl.replaceChildren(...visible.map(lineItem));
    updateBatchRulesBar();
    updateLinesPager();
    const empty = el<HTMLDivElement>('#lines-empty');
    const filtered = hasActiveLineFilters(ctx) || ctx.triageFilter !== 'alle';
    el('#lines-empty-text').textContent = filtered
      ? t('Ingen bevegelser passer med valgt filter.', 'No transactions match the selected filter.')
      : ctx.filter.value === 'uavstemt'
        ? t('Alt som er importert, er avstemt.', 'Everything imported has been reconciled.')
        : t(
            'Ingen bevegelser å vise. Importer en kontoutskrift først.',
            'No transactions to display. Import a bank statement first.',
          );
    show(empty, pool.length === 0);
  }

  function closeOtherMenus(except?: HTMLDetailsElement): void {
    for (const openMenu of linesListEl.querySelectorAll<HTMLDetailsElement>(
      'details.line-menu[open]',
    )) {
      if (openMenu !== except) openMenu.open = false;
    }
  }

  // Lukk åpne radmenyer ved klikk utenfor eller Escape, uten å feste lyttere per rad.
  document.addEventListener('click', (event) => {
    const target = event.target as Node | null;
    for (const openMenu of linesListEl.querySelectorAll<HTMLDetailsElement>(
      'details.line-menu[open]',
    )) {
      if (target === null || !openMenu.contains(target)) {
        openMenu.open = false;
      }
    }
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') closeOtherMenus();
  });

  function matchedLabel(line: BankLine): string {
    if (line.match_kind === 'overforing') {
      if (line.voucher_no) {
        return t(
          `Intern overføring · bilag ${line.voucher_no}`,
          `Internal transfer · voucher ${line.voucher_no}`,
        );
      }
      return t(
        'Intern overføring (samme hovedbokskonto)',
        'Internal transfer (same ledger account)',
      );
    }
    if (line.match_kind === 'splittet_bilag') {
      const no = line.voucher_no ?? '';
      if (line.split_line_count && line.split_line_count > 1) {
        return t(
          `Ført samlet i bilag ${no} (${line.split_line_count} linjer)`,
          `Posted together in voucher ${no} (${line.split_line_count} lines)`,
        ).trim();
      }
      return t(`Avstemt mot bilag ${no}`, `Reconciled against voucher ${no}`).trim();
    }
    if (line.match_kind === 'flere_bilag' || line.matched_vouchers.length > 1) {
      const numbers = line.matched_vouchers.map((v) => v.voucher_no).join(', ');
      return t(
        `Avstemt mot ${line.matched_vouchers.length} bilag: ${numbers}`,
        `Reconciled against ${line.matched_vouchers.length} vouchers: ${numbers}`,
      );
    }
    const no = line.voucher_no ?? '';
    return line.match_kind === 'opprettet'
      ? t(
          `Ført fra denne linjen som bilag ${no}`,
          `Posted from this line as voucher ${no}`,
        ).trim()
      : t(`Avstemt mot bilag ${no}`, `Reconciled against voucher ${no}`).trim();
  }

  function bankDetailsButton(line: BankLine): HTMLButtonElement | null {
    if (!line.connected_account_id || !line.bank_reference) return null;
    const btn = node('button', t('Bankdetaljer', 'Bank details'), 'btn btn-ghost btn-tiny');
    btn.type = 'button';
    btn.addEventListener('click', () => {
      void ctx.actions.openEntryDetailsDialog(line);
    });
    return btn;
  }

  function lineItem(line: BankLine): HTMLLIElement {
    const item = node('li', undefined, 'line');
    const matched = isLineMatched(line);
    const display = formatLineDisplay(
      line,
      ctx.company?.name,
      t('Uten tekst fra banken', 'No description from bank'),
    );

    const top = node('div', undefined, 'line-top');
    const dateEl = node('span', isoDate(line.booking_date), 'line-date');

    const what = node('div', undefined, 'line-what');
    const titleRow = node('div', undefined, 'line-title-row');
    titleRow.append(node('span', display.title, 'line-title'));
    const acctPill = bankAccountPill(ctx, line);
    if (acctPill !== null) titleRow.append(acctPill);
    if (line.psd2_payment) {
      titleRow.append(node('span', t('Betalt via PSD2', 'Paid via PSD2'), 'psd2-pill'));
    }
    if (matched) {
      titleRow.append(node('span', matchedLabel(line), 'matched-pill'));
    }
    what.append(titleRow);

    if (display.metaParts.length > 0) {
      what.append(node('div', display.metaParts.join(' · '), 'muted line-meta'));
    }
    const refundNote = matched ? null : refundHintRow(line);
    if (refundNote !== null) what.append(refundNote);

    const invoiceStrip = matched ? null : invoiceSettle(ctx, line);
    if (line.invoice !== null && invoiceStrip === null) {
      what.append(node('div', invoiceNote(line), 'muted line-meta'));
    }
    if (matched && line.voucher_reversed) {
      // Lenken står, men minst ett bilag er reversert: linjen er ikke lenger forklart.
      what.append(
        node(
          'div',
          line.matched_vouchers.length > 1
            ? t(
                'Minst ett av bilagene er reversert, så bevegelsen er ikke forklart lenger.',
                'At least one of the vouchers has been reversed, so the transaction is no longer explained.',
              )
            : t(
                'Bilaget er reversert, så bevegelsen er ikke forklart lenger.',
                'The voucher has been reversed, so the transaction is no longer explained.',
              ),
          'warning line-matched-warning',
        ),
      );
    }

    const amount = node(
      'span',
      signed(line),
      `line-amount ${line.direction === 'inn' ? 'amount-in' : 'amount-out'}`,
    );

    const rowActions = node('div', undefined, 'line-row-actions');
    let createForm: HTMLFormElement | null = null;
    let controls: LineActionControls | null = null;

    if (matched) {
      if (mayWrite(ctx)) {
        const undo = node(
          'button',
          t('Fjern avstemmingen', 'Remove reconciliation'),
          'btn btn-ghost btn-tiny',
        );
        undo.type = 'button';
        undo.addEventListener('click', () => {
          if (undo.disabled || !lockLineAction(ctx, [line.id])) return;
          const companyId = ctx.company.id;
          undo.disabled = true;
          undo.textContent = t('Fjerner …', 'Removing …');
          removeBankMatch(companyId, line.id)
            .then(() => {
              if (ctx.company?.id !== companyId) return;
              return refreshLines();
            })
            .catch((error: unknown) => {
              if (ctx.company?.id !== companyId) return;
              undo.disabled = false;
              undo.textContent = t('Fjern avstemmingen', 'Remove reconciliation');
              setStatus(
                ctx.linesStatus,
                message(
                  error,
                  t('Vi fikk ikke fjernet avstemmingen.', 'Could not remove the reconciliation.'),
                ),
              );
            })
            .finally(() => {
              unlockLineAction(ctx, [line.id]);
            });
        });
        rowActions.append(undo);
      }
      const detailsBtn = bankDetailsButton(line);
      if (detailsBtn !== null) rowActions.append(detailsBtn);
    } else if (mayWrite(ctx)) {
      controls = createActionControls(ctx, line);
      const activeControls = controls;
      activeControls.menu.addEventListener('toggle', () => {
        if (activeControls.menu.open) closeOtherMenus(activeControls.menu);
      });
      rowActions.append(activeControls.toggleBtn, activeControls.menu);
      createForm = activeControls.form;
    } else {
      const detailsBtn = bankDetailsButton(line);
      if (detailsBtn !== null) rowActions.append(detailsBtn);
    }

    top.append(dateEl, what, amount, rowActions);
    item.append(top);

    if (matched) return item;

    const extras: HTMLElement[] = [];
    const secondaryExtras: HTMLElement[] = [];
    let secondaryCount = 0;

    const psd2BookBar = psd2BookingRow(ctx, line);
    if (psd2BookBar !== null) extras.push(psd2BookBar);
    if (invoiceStrip !== null) extras.push(invoiceStrip);

    const strongSuppliers = line.supplier_invoice_suggestions.filter(
      (s) => s.confidence === 'sterk',
    );
    const weakSuppliers = line.supplier_invoice_suggestions.filter((s) => s.confidence !== 'sterk');
    const subledgerItems = line.subledger_suggestions ?? [];
    const strongSubledger = subledgerItems.filter((s) => s.confidence === 'sterk');
    const weakSubledger = subledgerItems.filter((s) => s.confidence !== 'sterk');
    const strongVouchers = line.suggestions.filter((s) => s.confidence === 'sterk');
    const weakVouchers = line.suggestions.filter((s) => s.confidence !== 'sterk');
    const strongEhfs = line.incoming_ehf_suggestions.filter((s) => s.confidence === 'sterk');
    const weakEhfs = line.incoming_ehf_suggestions.filter((s) => s.confidence !== 'sterk');
    const strongMails = line.incoming_mail_suggestions.filter((s) => s.confidence === 'sterk');
    const weakMails = line.incoming_mail_suggestions.filter((s) => s.confidence !== 'sterk');

    const vis = resolveSuggestionVisibility({
      hasPsd2Bookable: psd2BookBar !== null,
      hasKidInvoiceSettle: invoiceStrip !== null,
      strongVoucherCount: strongVouchers.length,
      weakVoucherCount: weakVouchers.length,
      strongSupplierCount: line.direction === 'ut' ? strongSuppliers.length : 0,
      weakSupplierCount: line.direction === 'ut' ? weakSuppliers.length : 0,
      strongSubledgerCount: strongSubledger.length,
      strongMottakCount: strongEhfs.length + strongMails.length,
      weakMottakCount: weakEhfs.length + weakMails.length,
    });

    if (vis.foldAllSecondaryUnderPsd2) {
      const suppAll = supplierInvoiceSuggestionList(ctx, line);
      if (suppAll !== null) {
        secondaryExtras.push(suppAll);
        secondaryCount += line.supplier_invoice_suggestions.length;
      }
      const subAll = subledgerSuggestionList(ctx, line, subledgerItems);
      if (subAll !== null) {
        secondaryExtras.push(subAll);
        secondaryCount += subledgerItems.length;
      }
      const vouchAll = suggestionList(ctx, line);
      if (vouchAll !== null) {
        secondaryExtras.push(vouchAll);
        secondaryCount += line.suggestions.length;
      }
      const ehfAll = ctx.actions.incomingEhfSuggestionList(
        line,
        line.incoming_ehf_suggestions,
        false,
      );
      if (ehfAll !== null) {
        secondaryExtras.push(ehfAll);
        secondaryCount += line.incoming_ehf_suggestions.length;
      }
      const mailAll = ctx.actions.incomingMailSuggestionList(
        line,
        line.incoming_mail_suggestions,
        false,
      );
      if (mailAll !== null) {
        secondaryExtras.push(mailAll);
        secondaryCount += line.incoming_mail_suggestions.length;
      }
    } else if (vis.foldWeakSuggestions) {
      const suppPrimary = supplierInvoiceSuggestionList(ctx, line, strongSuppliers);
      if (suppPrimary !== null) extras.push(suppPrimary);
      const subPrimary = subledgerSuggestionList(ctx, line, strongSubledger);
      if (subPrimary !== null) extras.push(subPrimary);
      const vouchPrimary = suggestionList(ctx, line, strongVouchers);
      if (vouchPrimary !== null) extras.push(vouchPrimary);
      const ehfPrimary = ctx.actions.incomingEhfSuggestionList(line, strongEhfs, true);
      if (ehfPrimary !== null) extras.push(ehfPrimary);
      const mailPrimary = ctx.actions.incomingMailSuggestionList(line, strongMails, true);
      if (mailPrimary !== null) extras.push(mailPrimary);

      const suppWeak = supplierInvoiceSuggestionList(ctx, line, weakSuppliers);
      if (suppWeak !== null) {
        secondaryExtras.push(suppWeak);
        secondaryCount += weakSuppliers.length;
      }
      const subWeak = subledgerSuggestionList(ctx, line, weakSubledger);
      if (subWeak !== null) {
        secondaryExtras.push(subWeak);
        secondaryCount += weakSubledger.length;
      }
      const vouchWeak = suggestionList(ctx, line, weakVouchers);
      if (vouchWeak !== null) {
        secondaryExtras.push(vouchWeak);
        secondaryCount += weakVouchers.length;
      }
      const ehfWeak = ctx.actions.incomingEhfSuggestionList(line, weakEhfs, false);
      if (ehfWeak !== null) {
        secondaryExtras.push(ehfWeak);
        secondaryCount += weakEhfs.length;
      }
      const mailWeak = ctx.actions.incomingMailSuggestionList(line, weakMails, false);
      if (mailWeak !== null) {
        secondaryExtras.push(mailWeak);
        secondaryCount += weakMails.length;
      }
    } else {
      const suppAll = supplierInvoiceSuggestionList(ctx, line);
      if (suppAll !== null) extras.push(suppAll);
      const subAll = subledgerSuggestionList(ctx, line, subledgerItems);
      if (subAll !== null) extras.push(subAll);
      const vouchAll = suggestionList(ctx, line);
      if (vouchAll !== null) extras.push(vouchAll);
      const ehfAll = ctx.actions.incomingEhfSuggestionList(line);
      if (ehfAll !== null) extras.push(ehfAll);
      const mailAll = ctx.actions.incomingMailSuggestionList(line);
      if (mailAll !== null) extras.push(mailAll);
    }

    const transferProposal = internalTransferRow(ctx, line);
    if (transferProposal !== null) extras.push(transferProposal);

    const ruleProposal = ruleSuggestionRow(ctx, line);
    if (ruleProposal !== null) extras.push(ruleProposal);

    const smartProposal = smartSuggestionRow(ctx, line);
    if (smartProposal !== null) extras.push(smartProposal);

    const kiProposal = kiProposalRow(ctx, line, (proposal) => {
      controls?.openWithKiProposal(proposal);
    });
    if (kiProposal !== null) extras.push(kiProposal);

    if (secondaryExtras.length > 0) {
      const more = node('details', undefined, 'line-other-suggestions');
      const summary = node(
        'summary',
        secondaryCount === 1
          ? t('Vis 1 annet forslag', 'Show 1 other suggestion')
          : t(`Vis ${secondaryCount} andre forslag`, `Show ${secondaryCount} other suggestions`),
        'mottak-more-summary',
      );
      const body = node('div', undefined, 'line-other-suggestions-body');
      body.append(...secondaryExtras);
      more.append(summary, body);
      extras.push(more);
    }

    if (extras.length > 0) {
      const extrasWrap = node('div', undefined, 'line-extras');
      extrasWrap.append(...extras);
      item.append(extrasWrap);
    }

    if (createForm !== null) item.append(createForm);
    return item;
  }

  function updateBatchRulesBar(): void {
    const proposed = ctx.currentLines.filter(
      (line) => !isLineMatched(line) && line.rule_suggestion !== null,
    );
    const bar = el('#batch-rules-bar');
    if (!mayWrite(ctx) || proposed.length === 0) {
      show(bar, false);
      return;
    }
    el('#batch-rules-summary').textContent =
      proposed.length === 1
        ? t(
            '1 uavstemt linje har regelforslag klar til bekreftelse.',
            '1 unreconciled line has a rule suggestion ready for confirmation.',
          )
        : t(
            `${proposed.length} uavstemte linjer har regelforslag klare til bekreftelse.`,
            `${proposed.length} unreconciled lines have rule suggestions ready for confirmation.`,
          );
    show(bar, true);
  }

  function updateLinesCountPill(): void {
    const count = ctx.currentLines.length;
    if (count === 0) {
      show(ctx.linesCountPill, false);
      return;
    }
    const plus = ctx.linesHasMore ? '+' : '';
    const status = ctx.filter.value;
    let label: string;
    if (status === 'uavstemt') {
      label =
        count === 1 && !ctx.linesHasMore
          ? t('1 uavstemt', '1 unreconciled')
          : t(`${count}${plus} uavstemte`, `${count}${plus} unreconciled`);
      ctx.linesCountPill.dataset.tone = 'active';
    } else if (status === 'avstemt') {
      label =
        count === 1 && !ctx.linesHasMore
          ? t('1 avstemt', '1 reconciled')
          : t(`${count}${plus} avstemte`, `${count}${plus} reconciled`);
      delete ctx.linesCountPill.dataset.tone;
    } else {
      label =
        count === 1 && !ctx.linesHasMore
          ? t('1 bevegelse', '1 transaction')
          : t(`${count}${plus} bevegelser`, `${count}${plus} transactions`);
      delete ctx.linesCountPill.dataset.tone;
    }
    ctx.linesCountPill.textContent = label;
    show(ctx.linesCountPill, true);
  }

  function updateLinesPager(): void {
    updateLinesCountPill();
    const pool = filteredLines();
    const totalLoaded = pool.length;
    const shown = Math.min(ctx.linesVisibleCount, totalLoaded);
    const remainingLoaded = totalLoaded - shown;
    const hasMore = remainingLoaded > 0 || (ctx.triageFilter === 'alle' && ctx.linesHasMore);
    show(ctx.linesPager, hasMore && totalLoaded > 0);
    if (!hasMore || totalLoaded === 0) return;

    ctx.linesPagerInfo.textContent =
      ctx.triageFilter === 'alle' && ctx.linesHasMore
        ? t(
            `Viser ${shown} av ${totalLoaded}+ bevegelser`,
            `Showing ${shown} of ${totalLoaded}+ transactions`,
          )
        : t(
            `Viser ${shown} av ${totalLoaded} bevegelser`,
            `Showing ${shown} of ${totalLoaded} transactions`,
          );

    const canShowAll = !(ctx.triageFilter === 'alle' && ctx.linesHasMore) && remainingLoaded > 0;
    show(ctx.linesAllBtn, canShowAll);
    if (canShowAll) {
      ctx.linesAllBtn.textContent = t(`Vis alle (${totalLoaded})`, `Show all (${totalLoaded})`);
    }
  }

  el<HTMLButtonElement>('#batch-rules-submit').addEventListener('click', () => {
    const btn = el<HTMLButtonElement>('#batch-rules-submit');
    if (!mayWrite(ctx) || btn.disabled || ctx.batchActionBusy || ctx.busyLineIds.size > 0) return;
    const proposed = ctx.currentLines.filter(
      (line): line is BankLine & { rule_suggestion: NonNullable<BankLine['rule_suggestion']> } =>
        !isLineMatched(line) && line.rule_suggestion !== null,
    );
    if (proposed.length === 0) return;
    const preview = proposed
      .slice(0, 8)
      .map(
        (line) =>
          `• ${isoDate(line.booking_date)} ${signed(line)}: ${translateText(line.rule_suggestion.type_label)} (${line.rule_suggestion.rule_name})`,
      )
      .join('\n');
    const extra =
      proposed.length > 8
        ? t(`\n… og ${proposed.length - 8} flere.`, `\n… and ${proposed.length - 8} more.`)
        : '';
    const confirmed = window.confirm(
      t(
        `Bokføre ${proposed.length} banklinjer etter regelforslagene?\n\n` +
          `${preview}${extra}\n\n` +
          'Hver linje føres som eget bilag på bankens dato og beløp, og avstemmes automatisk. ' +
          'Hvis en linje feiler, avbrytes hele gruppen.',
        `Post ${proposed.length} bank lines using the suggested rules?\n\n` +
          `${preview}${extra}\n\n` +
          'Each line will be posted as its own voucher with the bank date and amount, and reconciled automatically. ' +
          'If any line fails, the entire batch is cancelled.',
      ),
    );
    if (!confirmed) return;
    if (!mayWrite(ctx) || ctx.batchActionBusy || ctx.busyLineIds.size > 0) return;
    ctx.batchActionBusy = true;
    btn.disabled = true;
    btn.textContent = t('Bokfører …', 'Posting …');
    setStatus(ctx.linesStatus, '');
    const companyId = ctx.company.id;
    applyBankRulesBatch(
      companyId,
      proposed.map((line) => ({ line_id: line.id, rule_id: line.rule_suggestion.rule_id })),
    )
      .then(async (posted) => {
        if (ctx.company?.id !== companyId) return;
        setStatus(
          ctx.linesStatus,
          t(
            `Bokførte ${posted.length} banklinjer etter bankreglene.`,
            `Posted ${posted.length} bank lines using bank rules.`,
          ),
          'ok',
        );
        await refreshLines({ preserveStatus: true });
      })
      .catch((error: unknown) => {
        if (ctx.company?.id !== companyId) return;
        setStatus(
          ctx.linesStatus,
          message(error, t('Vi fikk ikke bokført forslagene.', 'Could not post the suggestions.')),
        );
      })
      .finally(() => {
        ctx.batchActionBusy = false;
        btn.disabled = false;
        btn.textContent = t('Bokfør alle forslag', 'Post all suggestions');
      });
  });

  async function refreshLines(options?: {
    append?: boolean;
    resetVisible?: boolean;
    preserveStatus?: boolean;
  }): Promise<void> {
    if (!ctx.company || !mayRead(ctx)) return;
    const append = options?.append === true;
    const resetVisible = options?.resetVisible === true;
    const preserveStatus = options?.preserveStatus === true;
    if (!preserveStatus) setStatus(ctx.linesStatus, '');
    const opts = activeLineFilterOptions(ctx);
    const companyId = ctx.company.id;
    const requestSeq = ++ctx.linesRequestSeq;
    const nextOffset = append ? ctx.linesOffset : 0;
    if (append) {
      ctx.linesMoreBtn.disabled = true;
      ctx.linesMoreBtn.textContent = t('Laster …', 'Loading …');
    }
    try {
      const page = await listBankLines(companyId, {
        ...opts,
        limit: LINES_PAGE_SIZE,
        offset: nextOffset,
      });
      if (requestSeq !== ctx.linesRequestSeq || ctx.company?.id !== companyId) return;
      if (append) {
        const seen = new Set(ctx.currentLines.map((item) => item.id));
        const fresh = page.filter((item) => !seen.has(item.id));
        ctx.currentLines = [...ctx.currentLines, ...fresh];
        ctx.linesOffset = nextOffset + page.length;
        ctx.linesHasMore = page.length === LINES_PAGE_SIZE;
        renderCurrentLines(false);
      } else {
        ctx.currentLines = page;
        ctx.linesOffset = page.length;
        ctx.linesHasMore = page.length === LINES_PAGE_SIZE;
        // Prune stale KI proposals for lines that are now matched or gone.
        const openIds = new Set(page.filter((ln) => !isLineMatched(ln)).map((ln) => ln.id));
        for (const id of Array.from(ctx.kiProposals.keys())) {
          if (!openIds.has(id)) ctx.kiProposals.delete(id);
        }
        renderCurrentLines(resetVisible);
      }
      ctx.actions.syncImportDisclosureDefault();
    } catch (error: unknown) {
      if (requestSeq !== ctx.linesRequestSeq || ctx.company?.id !== companyId) return;
      const existing = preserveStatus ? (ctx.linesStatus.textContent?.trim() ?? '') : '';
      if (existing !== '') {
        setStatus(ctx.linesStatus, refreshFailedNotice(existing), 'ok');
      } else {
        setStatus(
          ctx.linesStatus,
          message(error, t('Vi fikk ikke hentet bevegelsene.', 'Could not load the transactions.')),
        );
      }
    } finally {
      if (requestSeq === ctx.linesRequestSeq) {
        ctx.linesMoreBtn.disabled = false;
        ctx.linesMoreBtn.textContent = t('Vis flere', 'Show more');
      }
    }
  }

  function showMoreLines(): void {
    const pool = filteredLines();
    const prevRendered = linesListEl.childElementCount;
    ctx.linesVisibleCount = computeVisibleCount(
      ctx.linesVisibleCount,
      pool.length,
      LINES_INITIAL_VISIBLE,
      LINES_VISIBLE_STEP,
      'more',
    );
    if (prevRendered < pool.length) {
      const nextSlice = pool.slice(prevRendered, ctx.linesVisibleCount);
      linesListEl.append(...nextSlice.map(lineItem));
      updateLinesPager();
    }
    if (ctx.triageFilter === 'alle' && ctx.linesVisibleCount > pool.length && ctx.linesHasMore) {
      void refreshLines({ append: true });
    }
  }

  function showAllLines(): void {
    const pool = filteredLines();
    const prevRendered = linesListEl.childElementCount;
    ctx.linesVisibleCount = computeVisibleCount(
      ctx.linesVisibleCount,
      pool.length,
      LINES_INITIAL_VISIBLE,
      LINES_VISIBLE_STEP,
      'all',
    );
    if (prevRendered < pool.length) {
      const nextSlice = pool.slice(prevRendered, ctx.linesVisibleCount);
      linesListEl.append(...nextSlice.map(lineItem));
    }
    updateLinesPager();
  }

  function rerenderLinesOnLangChange(): void {
    if (ctx.currentLines.length > 0) {
      renderCurrentLines(false);
    } else {
      triagePanel.updateTriagePanel();
      updateLinesPager();
    }
  }

  ctx.filter.addEventListener('change', () => void refreshLines({ resetVisible: true }));
  ctx.linesFromInput.addEventListener('change', () => void refreshLines({ resetVisible: true }));
  ctx.linesToInput.addEventListener('change', () => void refreshLines({ resetVisible: true }));
  ctx.linesAccountSelect.addEventListener('change', () => void refreshLines({ resetVisible: true }));
  ctx.linesSearchInput.addEventListener('input', () => {
    if (ctx.linesSearchTimer !== null) window.clearTimeout(ctx.linesSearchTimer);
    ctx.linesSearchTimer = window.setTimeout(() => {
      ctx.linesSearchTimer = null;
      void refreshLines({ resetVisible: true });
    }, 250);
  });
  ctx.linesSearchInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      if (ctx.linesSearchTimer !== null) {
        window.clearTimeout(ctx.linesSearchTimer);
        ctx.linesSearchTimer = null;
      }
      void refreshLines({ resetVisible: true });
    }
  });
  ctx.linesFilterResetBtn.addEventListener('click', () => {
    ctx.linesSearchInput.value = '';
    ctx.linesFromInput.value = '';
    ctx.linesToInput.value = '';
    ctx.linesAccountSelect.value = '';
    ctx.triageFilter = 'alle';
    void refreshLines({ resetVisible: true });
  });
  ctx.linesMoreBtn.addEventListener('click', () => showMoreLines());
  ctx.linesAllBtn.addEventListener('click', () => showAllLines());

  return {
    refreshLines,
    rerenderLinesOnLangChange,
    updateBatchRulesBar,
    updateLinesPager,
  };
}
