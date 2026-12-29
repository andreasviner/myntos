import {
  bookSmartBankLines,
  reconcileInternalTransfersBatch,
  triageBankLinesWithKi,
} from '../api';
import { el, setStatus, show } from '../dom';
import { isKiAvailable } from '../features';
import { t } from '../i18n';
import {
  isLineMatched,
  mayWrite,
  message,
  node,
  signedFromDecimal,
  type BankPageContext,
} from './state';
import {
  formatOreAsDecimal,
  summarizeSelectedSmartLines,
  summarizeTriageLines,
  transferPairKey,
  type BankTriageFilter,
} from './triage_logic';
import { buildSmartReviewDrawer, buildTransferReviewDrawer } from './triage_review';

export {
  bankAccountPill,
  internalTransferRow,
  kiProposalRow,
  refundHintRow,
  smartSuggestionRow,
} from './triage_rows';

const MAX_KI_TRIAGE_BATCH = 25;

export interface TriagePanelController {
  updateTriagePanel(): void;
}

export function createTriagePanelController(
  ctx: BankPageContext,
  onFilterChanged: (resetVisible?: boolean) => void,
): TriagePanelController {
  const panelEl = el<HTMLDivElement>('#triage-panel');
  const chipsEl = el<HTMLDivElement>('#triage-chips');
  const actionsEl = el<HTMLDivElement>('#triage-actions');

  let reviewTransfersOpen = false;
  let reviewSmartOpen = false;
  let transferBatchBusy = false;
  let smartBatchBusy = false;
  const excludedTransferKeys = new Set<string>();
  const excludedSmartLineIds = new Set<number>();

  function rerenderPreservingFocus(selector?: string): void {
    updateTriagePanel();
    if (!selector) return;
    const focusTarget = actionsEl.querySelector(selector);
    if (focusTarget instanceof HTMLElement) {
      focusTarget.focus({ preventScroll: true });
    }
  }

  function showBucketInList(mode: BankTriageFilter): void {
    ctx.triageFilter = mode;
    onFilterChanged();
    const listEl = document.querySelector('#lines');
    if (listEl instanceof HTMLElement) {
      listEl.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }

  function makeChip(
    mode: BankTriageFilter,
    label: string,
    count: number,
  ): HTMLButtonElement {
    const btn = node('button', undefined, 'triage-chip');
    btn.type = 'button';
    const active = ctx.triageFilter === mode;
    btn.setAttribute('aria-pressed', String(active));
    if (active) btn.dataset.active = 'true';
    btn.append(
      node('span', label),
      node('span', String(count), 'triage-chip-count'),
    );
    btn.addEventListener('click', () => {
      if (ctx.triageFilter === mode) return;
      ctx.triageFilter = mode;
      onFilterChanged();
    });
    return btn;
  }

  function updateTriagePanel(): void {
    const isUnmatchedView = ctx.filter.value === 'uavstemt';
    if (!isUnmatchedView || ctx.currentLines.length === 0) {
      show(panelEl, false);
      return;
    }
    const summary = summarizeTriageLines(ctx.currentLines);
    if (summary.total === 0) {
      show(panelEl, false);
      return;
    }

    // Reset filter if the active bucket just became empty after a booking.
    if (
      (ctx.triageFilter === 'overforinger' && summary.transferLineCount === 0) ||
      (ctx.triageFilter === 'gebyr' && summary.smartLines.length === 0) ||
      (ctx.triageFilter === 'klar' && summary.readyCount === 0) ||
      (ctx.triageFilter === 'bilag' && summary.needsReviewLines.length === 0)
    ) {
      ctx.triageFilter = 'alle';
    }

    const chips: HTMLButtonElement[] = [
      makeChip('alle', t('Alle', 'All'), summary.total),
    ];
    if (summary.readyCount > 0) {
      chips.push(makeChip('klar', t('Klar til 1-klikk', 'Ready in 1 click'), summary.readyCount));
    }
    if (summary.transferLineCount > 0) {
      chips.push(
        makeChip('overforinger', t('Overføringer', 'Transfers'), summary.transferLineCount),
      );
    }
    if (summary.smartLines.length > 0) {
      chips.push(
        makeChip('gebyr', t('Gebyr og renter', 'Fees & interest'), summary.smartLines.length),
      );
    }
    if (summary.needsReviewLines.length > 0) {
      chips.push(
        makeChip(
          'bilag',
          t('Trenger bilag', 'Needs receipt'),
          summary.needsReviewLines.length,
        ),
      );
    }
    chipsEl.replaceChildren(...chips);

    const actionNodes: HTMLElement[] = [];
    if (mayWrite(ctx)) {
      // Prune stale exclusions so newly loaded lines default to selected.
      const validTransferKeys = new Set(summary.transferPairs.map(transferPairKey));
      for (const key of Array.from(excludedTransferKeys)) {
        if (!validTransferKeys.has(key)) excludedTransferKeys.delete(key);
      }
      const validSmartIds = new Set(summary.smartLines.map((ln) => ln.id));
      for (const id of Array.from(excludedSmartLineIds)) {
        if (!validSmartIds.has(id)) excludedSmartLineIds.delete(id);
      }
      if (summary.transferPairs.length === 0) reviewTransfersOpen = false;
      if (summary.smartLines.length === 0) reviewSmartOpen = false;

      if (summary.transferPairs.length > 0) {
        const pairCount = summary.transferPairs.length;
        const lineCount = pairCount * 2;
        const selectedPairs = summary.transferPairs.filter(
          (pair) => !excludedTransferKeys.has(transferPairKey(pair)),
        );
        const selectedCount = selectedPairs.length;
        const allSelected = selectedCount === pairCount;

        const block = node('div', undefined, 'triage-action-block');
        const row = node('div', undefined, 'triage-action-item');
        const label = node(
          'span',
          pairCount === 1
            ? t(
                '1 intern overføring mellom egne kontoer (2 linjer)',
                '1 internal transfer between own accounts (2 lines)',
              )
            : t(
                `${pairCount} interne overføringer mellom egne kontoer (${lineCount} linjer)`,
                `${pairCount} internal transfers between own accounts (${lineCount} lines)`,
              ),
          'triage-action-text',
        );

        const buttons = node('div', undefined, 'triage-action-buttons');
        const reviewBtn = node(
          'button',
          reviewTransfersOpen
            ? t('Skjul oversikt', 'Hide overview')
            : t('Gå gjennom', 'Review'),
          'btn btn-ghost btn-tiny',
        );
        reviewBtn.type = 'button';
        reviewBtn.id = 'triage-review-transfers-btn';
        reviewBtn.disabled = ctx.batchActionBusy;
        reviewBtn.setAttribute('aria-expanded', String(reviewTransfersOpen));
        reviewBtn.setAttribute('aria-controls', 'triage-review-transfers');
        reviewBtn.addEventListener('click', () => {
          if (ctx.batchActionBusy) return;
          reviewTransfersOpen = !reviewTransfersOpen;
          rerenderPreservingFocus('#triage-review-transfers-btn');
        });

        const confirmLabel = transferBatchBusy
          ? t('Avstemmer …', 'Reconciling …')
          : pairCount === 1
            ? t('Avstem overføring', 'Reconcile transfer')
            : allSelected
              ? t(`Avstem alle (${pairCount})`, `Reconcile all (${pairCount})`)
              : t(`Avstem valgte (${selectedCount})`, `Reconcile selected (${selectedCount})`);

        const btn = node('button', confirmLabel, 'btn btn-primary btn-tiny');
        btn.type = 'button';
        btn.disabled = selectedCount === 0 || ctx.batchActionBusy;
        btn.addEventListener('click', () => {
          if (
            selectedPairs.length === 0 ||
            !mayWrite(ctx) ||
            ctx.batchActionBusy ||
            ctx.busyLineIds.size > 0
          ) {
            return;
          }
          const companyId = ctx.company.id;
          ctx.batchActionBusy = true;
          transferBatchBusy = true;
          updateTriagePanel();
          setStatus(ctx.linesStatus, '');
          reconcileInternalTransfersBatch(
            companyId,
            selectedPairs.map((pair) => ({
              from_line_id: pair.from_line_id,
              to_line_id: pair.to_line_id,
            })),
          )
            .then(async (res) => {
              if (ctx.company?.id !== companyId) return;
              const suffix =
                res.vouchers_created > 0
                  ? t(
                      ` (${res.vouchers_created} kontooverføringsbilag ført)`,
                      ` (${res.vouchers_created} transfer vouchers posted)`,
                    )
                  : '';
              setStatus(
                ctx.linesStatus,
                t(
                  `Avstemte ${res.reconciled_pairs} interne overføringer (${res.reconciled_pairs * 2} linjer)${suffix}.`,
                  `Reconciled ${res.reconciled_pairs} internal transfers (${res.reconciled_pairs * 2} lines)${suffix}.`,
                ),
                'ok',
              );
              await ctx.actions.refreshLines({ preserveStatus: true });
            })
            .catch((error: unknown) => {
              if (ctx.company?.id !== companyId) return;
              setStatus(
                ctx.linesStatus,
                message(
                  error,
                  t(
                    'Vi fikk ikke avstemt overføringene.',
                    'Could not reconcile the internal transfers.',
                  ),
                ),
              );
            })
            .finally(() => {
              ctx.batchActionBusy = false;
              transferBatchBusy = false;
              updateTriagePanel();
            });
        });

        buttons.append(reviewBtn, btn);
        row.append(label, buttons);
        block.append(row);

        if (reviewTransfersOpen) {
          block.append(
            buildTransferReviewDrawer({
              id: 'triage-review-transfers',
              pairs: summary.transferPairs,
              excludedKeys: excludedTransferKeys,
              onToggleKey: (key, checked) => {
                if (checked) excludedTransferKeys.delete(key);
                else excludedTransferKeys.add(key);
                rerenderPreservingFocus(`[data-review-key="transfer:${key}"]`);
              },
              onToggleAll: (checked) => {
                if (checked) {
                  excludedTransferKeys.clear();
                } else {
                  for (const pair of summary.transferPairs) {
                    excludedTransferKeys.add(transferPairKey(pair));
                  }
                }
                updateTriagePanel();
              },
              onShowInList: () => showBucketInList('overforinger'),
            }),
          );
        }
        actionNodes.push(block);
      }

      if (summary.smartLines.length > 0) {
        const smartCount = summary.smartLines.length;
        const smartSelection = summarizeSelectedSmartLines(
          summary.smartLines,
          excludedSmartLineIds,
        );
        const selectedCount = smartSelection.selectedLines.length;
        const allSelected = selectedCount === smartCount;
        const displayCount = allSelected ? smartCount : selectedCount;
        const displayVouchers = allSelected
          ? summary.smartGroupedVoucherCount
          : smartSelection.voucherCount;
        const signedTotal = signedFromDecimal(
          formatOreAsDecimal(allSelected ? summary.smartTotalOre : smartSelection.totalOre),
        );

        const block = node('div', undefined, 'triage-action-block');
        const row = node('div', undefined, 'triage-action-item');
        const label = node(
          'span',
          smartCount === 1
            ? t(
                `1 bankgebyr/rente (${signedTotal}) · krever ikke eget vedlegg`,
                `1 bank fee/interest (${signedTotal}) · no receipt required`,
              )
            : !allSelected && selectedCount === 0
              ? t(
                  `${smartCount} gebyr-/rentelinjer · ingen linjer valgt`,
                  `${smartCount} fee/interest lines · no lines selected`,
                )
              : displayVouchers < displayCount
                ? t(
                    `${displayCount} gebyr-/rentelinjer (${signedTotal}) samles i ${displayVouchers} bilag`,
                    `${displayCount} fee/interest lines (${signedTotal}) grouped into ${displayVouchers} ${displayVouchers === 1 ? 'voucher' : 'vouchers'}`,
                  )
                : t(
                    `${displayCount} gebyr-/rentelinjer (${signedTotal}) · krever ikke eget vedlegg`,
                    `${displayCount} fee/interest lines (${signedTotal}) · no receipt required`,
                  ),
          'triage-action-text',
        );

        const buttons = node('div', undefined, 'triage-action-buttons');
        const reviewBtn = node(
          'button',
          reviewSmartOpen
            ? t('Skjul oversikt', 'Hide overview')
            : t('Gå gjennom', 'Review'),
          'btn btn-ghost btn-tiny',
        );
        reviewBtn.type = 'button';
        reviewBtn.id = 'triage-review-smart-btn';
        reviewBtn.disabled = ctx.batchActionBusy;
        reviewBtn.setAttribute('aria-expanded', String(reviewSmartOpen));
        reviewBtn.setAttribute('aria-controls', 'triage-review-smart');
        reviewBtn.addEventListener('click', () => {
          if (ctx.batchActionBusy) return;
          reviewSmartOpen = !reviewSmartOpen;
          rerenderPreservingFocus('#triage-review-smart-btn');
        });

        const confirmLabel = smartBatchBusy
          ? t('Bokfører …', 'Posting …')
          : smartCount === 1
            ? t('Bokfør gebyr/rente', 'Post fee/interest')
            : allSelected
              ? t(`Bokfør alle (${smartCount})`, `Post all (${smartCount})`)
              : t(`Bokfør valgte (${selectedCount})`, `Post selected (${selectedCount})`);

        const btn = node('button', confirmLabel, 'btn btn-primary btn-tiny');
        btn.type = 'button';
        btn.disabled = selectedCount === 0 || ctx.batchActionBusy;
        btn.addEventListener('click', () => {
          if (
            smartSelection.selectedLines.length === 0 ||
            !mayWrite(ctx) ||
            ctx.batchActionBusy ||
            ctx.busyLineIds.size > 0
          ) {
            return;
          }
          const companyId = ctx.company.id;
          ctx.batchActionBusy = true;
          smartBatchBusy = true;
          updateTriagePanel();
          setStatus(ctx.linesStatus, '');
          bookSmartBankLines(
            companyId,
            smartSelection.selectedLines.map((ln) => ln.id),
            true,
          )
            .then(async (res) => {
              if (ctx.company?.id !== companyId) return;
              setStatus(
                ctx.linesStatus,
                t(
                  `Bokførte ${res.lines_reconciled} linjer i ${res.vouchers_created} bilag.`,
                  `Posted ${res.lines_reconciled} lines in ${res.vouchers_created} vouchers.`,
                ),
                'ok',
              );
              await ctx.actions.refreshLines({ preserveStatus: true });
            })
            .catch((error: unknown) => {
              if (ctx.company?.id !== companyId) return;
              setStatus(
                ctx.linesStatus,
                message(
                  error,
                  t('Vi fikk ikke bokført gebyrene.', 'Could not post the fees/interest.'),
                ),
              );
            })
            .finally(() => {
              ctx.batchActionBusy = false;
              smartBatchBusy = false;
              updateTriagePanel();
            });
        });

        buttons.append(reviewBtn, btn);
        row.append(label, buttons);
        block.append(row);

        if (reviewSmartOpen) {
          block.append(
            buildSmartReviewDrawer({
              id: 'triage-review-smart',
              ctx,
              lines: summary.smartLines,
              excludedIds: excludedSmartLineIds,
              onToggleId: (lineId, checked) => {
                if (checked) excludedSmartLineIds.delete(lineId);
                else excludedSmartLineIds.add(lineId);
                rerenderPreservingFocus(`[data-review-key="smart:${lineId}"]`);
              },
              onToggleAll: (checked) => {
                if (checked) {
                  excludedSmartLineIds.clear();
                } else {
                  for (const ln of summary.smartLines) {
                    excludedSmartLineIds.add(ln.id);
                  }
                }
                updateTriagePanel();
              },
              onShowInList: () => showBucketInList('gebyr'),
            }),
          );
        }
        actionNodes.push(block);
      }

      if (isKiAvailable() && ctx.company.ki_enabled && summary.needsReviewLines.length > 0) {
        const unanalyzed = summary.needsReviewLines.filter(
          (ln) => !ctx.kiProposals.has(ln.id),
        );
        const targets = (unanalyzed.length > 0 ? unanalyzed : summary.needsReviewLines).slice(
          0,
          MAX_KI_TRIAGE_BATCH,
        );
        const block = node('div', undefined, 'triage-action-block');
        const row = node('div', undefined, 'triage-action-item triage-action-ki');
        const label = node(
          'span',
          unanalyzed.length === 0
            ? t(
                `KI-forslag er klare for ${summary.needsReviewLines.length} linjer.`,
                `AI suggestions are ready for ${summary.needsReviewLines.length} lines.`,
              )
            : t(
                `${summary.needsReviewLines.length} linjer mangler forslag · KI kan foreslå kategori og mva`,
                `${summary.needsReviewLines.length} lines lack suggestions · AI can propose category and VAT`,
              ),
          'triage-action-text',
        );
        const btn = node(
          'button',
          ctx.kiTriageBusy
            ? t('Analyserer med KI …', 'Analyzing with AI …')
            : unanalyzed.length === 0
              ? t('Analyser på nytt med KI', 'Re-analyze with AI')
              : t(`Foreslå ${targets.length} med KI`, `Suggest ${targets.length} with AI`),
          'btn btn-soft btn-tiny',
        );
        btn.type = 'button';
        btn.disabled = ctx.kiTriageBusy;
        btn.addEventListener('click', () => {
          if (ctx.kiTriageBusy || !mayWrite(ctx)) return;
          const companyId = ctx.company.id;
          ctx.kiTriageBusy = true;
          updateTriagePanel();
          setStatus(ctx.linesStatus, '');
          triageBankLinesWithKi(
            companyId,
            targets.map((ln) => ln.id),
            'free',
          )
            .then((res) => {
              if (ctx.company?.id !== companyId) return;
              const openIds = new Set(
                ctx.currentLines.filter((ln) => !isLineMatched(ln)).map((ln) => ln.id),
              );
              let appliedCount = 0;
              for (const item of res.items) {
                if (openIds.has(item.line_id)) {
                  ctx.kiProposals.set(item.line_id, item);
                  appliedCount += 1;
                }
              }
              if (res.warnings.length > 0 && appliedCount === 0) {
                setStatus(ctx.linesStatus, res.warnings.join(' '));
              } else if (appliedCount > 0) {
                setStatus(
                  ctx.linesStatus,
                  t(
                    `KI laget forslag for ${appliedCount} banklinjer. Klikk «Bruk forslag» på en linje for å kontrollere og bokføre.`,
                    `AI prepared suggestions for ${appliedCount} bank lines. Click "Apply suggestion" on a line to review and book.`,
                  ),
                  'ok',
                );
              }
            })
            .catch((error: unknown) => {
              if (ctx.company?.id !== companyId) return;
              setStatus(
                ctx.linesStatus,
                message(
                  error,
                  t(
                    'Vi fikk ikke hentet KI-forslag for banklinjene nå.',
                    'Could not fetch AI suggestions for the bank lines right now.',
                  ),
                ),
              );
            })
            .finally(() => {
              ctx.kiTriageBusy = false;
              if (ctx.company?.id === companyId) onFilterChanged(false);
            });
        });
        row.append(label, btn);
        block.append(row);
        actionNodes.push(block);
      }
    }

    actionsEl.replaceChildren(...actionNodes);
    show(actionsEl, actionNodes.length > 0);
    show(panelEl, chips.length > 1 || actionNodes.length > 0);
  }

  return { updateTriagePanel };
}
