import {
  bookSmartBankLines,
  reconcileInternalTransfer,
  reconcileInternalTransfersBatch,
  triageBankLinesWithKi,
  type BankLine,
  type BankLineKiProposal,
} from '../api';
import { el, setStatus, show } from '../dom';
import { isoDate, kontonummer, kroner } from '../format';
import { t, translateText } from '../i18n';
import { mayWrite, message, node, signedFromDecimal, type BankPageContext } from './state';
import {
  compactBankAccountLabel,
  formatOreAsDecimal,
  shortTransferAccountName,
  summarizeSelectedSmartLines,
  summarizeTriageLines,
  transferPairKey,
  type BankTriageFilter,
} from './triage_logic';
import { buildSmartReviewDrawer, buildTransferReviewDrawer } from './triage_review';

const MAX_KI_TRIAGE_BATCH = 25;

/** Subtle bank-account badge on a row when the company holds 2+ bank accounts. */
export function bankAccountPill(ctx: BankPageContext, line: BankLine): HTMLSpanElement | null {
  const accounts = ctx.company?.bank_accounts ?? [];
  if (accounts.length <= 1) return null;
  const acct = accounts.find((item) => item.id === line.bank_account_id);
  if (!acct) return null;
  const pill = node('span', compactBankAccountLabel(acct), 'bank-acct-pill');
  const gl = acct.ledger_account_number || '1920';
  pill.title = `${kontonummer(acct.account)} · ${t(`konto ${gl}`, `account ${gl}`)}`;
  return pill;
}

/** Inline card for a detected internal transfer pair between two own bank accounts. */
export function internalTransferRow(ctx: BankPageContext, line: BankLine): HTMLElement | null {
  const transfer = line.internal_transfer_suggestion ?? null;
  if (transfer === null) return null;
  const box = node('div', undefined, 'transfer-proposal');
  const info = node('div', undefined, 'suggestion-body');

  const fromName = shortTransferAccountName(transfer.from_account_label, transfer.from_account);
  const toName = shortTransferAccountName(transfer.to_account_label, transfer.to_account);
  const head = node('div', undefined, 'proposal-head');
  head.append(
    node('span', t('Intern overføring', 'Internal transfer'), 'transfer-badge'),
    node(
      'strong',
      t(`${fromName} til ${toName}`, `${fromName} to ${toName}`),
    ),
  );

  const metaParts: string[] = [];
  if (transfer.same_ledger_account) {
    metaParts.push(
      t(
        `Begge på konto ${transfer.from_ledger_account} · ingen endring i hovedboken`,
        `Both on account ${transfer.from_ledger_account} · no general ledger entry needed`,
      ),
    );
  } else {
    metaParts.push(
      t(
        `Føres fra ${transfer.from_ledger_account} til ${transfer.to_ledger_account} uten mva`,
        `Posts from ${transfer.from_ledger_account} to ${transfer.to_ledger_account} without VAT`,
      ),
    );
  }
  const counterpartSign = line.direction === 'ut' ? '+' : '−';
  metaParts.push(
    t(
      `Matcher ${counterpartSign}${kroner(transfer.amount)} (${isoDate(transfer.paired_booking_date)})`,
      `Matches ${counterpartSign}${kroner(transfer.amount)} (${isoDate(transfer.paired_booking_date)})`,
    ),
  );
  info.append(head, node('div', metaParts.join(' · '), 'muted suggestion-reasons'));
  box.append(info);

  if (mayWrite(ctx)) {
    const btn = node(
      'button',
      t('Avstem overføring', 'Reconcile transfer'),
      'btn btn-primary btn-tiny',
    );
    btn.type = 'button';
    btn.addEventListener('click', () => {
      btn.disabled = true;
      btn.textContent = t('Avstemmer …', 'Reconciling …');
      setStatus(ctx.linesStatus, '');
      reconcileInternalTransfer(ctx.company.id, {
        from_line_id: transfer.from_line_id,
        to_line_id: transfer.to_line_id,
      })
        .then(async (res) => {
          setStatus(
            ctx.linesStatus,
            res.voucher_no
              ? t(
                  `Avstemte intern overføring som bilag ${res.voucher_no} (2 linjer).`,
                  `Reconciled internal transfer as voucher ${res.voucher_no} (2 lines).`,
                )
              : t(
                  'Avstemte intern overføring mellom egne kontoer (2 linjer).',
                  'Reconciled internal transfer between own accounts (2 lines).',
                ),
            'ok',
          );
          await ctx.actions.refreshLines();
        })
        .catch((error: unknown) => {
          btn.disabled = false;
          btn.textContent = t('Avstem overføring', 'Reconcile transfer');
          setStatus(
            ctx.linesStatus,
            message(
              error,
              t('Vi fikk ikke avstemt overføringen.', 'Could not reconcile the transfer.'),
            ),
          );
        });
    });
    box.append(btn);
  }

  return box;
}

/** Inline card for a built-in deterministic bank fee or bank interest suggestion. */
export function smartSuggestionRow(ctx: BankPageContext, line: BankLine): HTMLElement | null {
  const smart = line.smart_suggestion ?? null;
  if (smart === null) return null;
  const box = node('div', undefined, 'smart-proposal');
  const info = node('div', undefined, 'suggestion-body');

  const badgeText =
    smart.kind === 'bankgebyr'
      ? t('Bankgebyr', 'Bank fee')
      : smart.kind === 'renteinntekt'
        ? t('Renteinntekt', 'Interest income')
        : t('Rentekostnad', 'Interest expense');
  const head = node('div', undefined, 'proposal-head');
  head.append(
    node('span', badgeText, 'smart-badge'),
    node('strong', translateText(smart.type_label)),
    document.createTextNode(
      ` · ${t(`mva-kode ${smart.tax_code}`, `VAT code ${smart.tax_code}`)}`,
    ),
  );
  info.append(head, node('div', translateText(smart.reason), 'muted suggestion-reasons'));
  box.append(info);

  if (mayWrite(ctx)) {
    const btn = node('button', t('Bokfør', 'Post'), 'btn btn-primary btn-tiny');
    btn.type = 'button';
    btn.addEventListener('click', () => {
      btn.disabled = true;
      btn.textContent = t('Bokfører …', 'Posting …');
      setStatus(ctx.linesStatus, '');
      bookSmartBankLines(ctx.company.id, [line.id], false)
        .then(async () => {
          setStatus(
            ctx.linesStatus,
            t('Bokførte og avstemte banklinjen.', 'Posted and reconciled the bank line.'),
            'ok',
          );
          await ctx.actions.refreshLines();
        })
        .catch((error: unknown) => {
          btn.disabled = false;
          btn.textContent = t('Bokfør', 'Post');
          setStatus(
            ctx.linesStatus,
            message(error, t('Vi fikk ikke bokført banklinjen.', 'Could not post the bank line.')),
          );
        });
    });
    box.append(btn);
  }

  return box;
}

/** Quiet advisory note when a card purchase and refund cancel on the same bank account. */
export function refundHintRow(line: BankLine): HTMLElement | null {
  const hint = line.refund_hint ?? null;
  if (hint === null) return null;
  const text =
    hint.role === 'refusjon'
      ? t(
          `Mulig refusjon av kjøp ${isoDate(hint.paired_booking_date)} (−${kroner(line.amount)})`,
          `Possible refund of purchase on ${isoDate(hint.paired_booking_date)} (−${kroner(line.amount)})`,
        )
      : t(
          `Mulig refundert ${isoDate(hint.paired_booking_date)} (+${kroner(line.amount)})`,
          `Possibly refunded on ${isoDate(hint.paired_booking_date)} (+${kroner(line.amount)})`,
        );
  return node('div', text, 'muted line-meta refund-hint-note');
}

/** Inline card showing an on-demand KI triage suggestion for an unexplained bank line. */
export function kiProposalRow(
  ctx: BankPageContext,
  line: BankLine,
  onApply: (proposal: BankLineKiProposal) => void,
): HTMLElement | null {
  const proposal = ctx.kiProposals.get(line.id);
  if (!proposal) return null;
  const box = node('div', undefined, 'ki-proposal-card');
  const info = node('div', undefined, 'suggestion-body');

  const head = node('div', undefined, 'proposal-head');
  head.append(node('span', t('KI-forslag', 'AI suggestion'), 'ki-badge'));
  if (proposal.type_label) {
    head.append(node('strong', translateText(proposal.type_label)));
  } else if (proposal.action === 'sjekk_faktura') {
    head.append(node('strong', t('Sjekk faktura eller bilag', 'Check invoice or voucher')));
  } else {
    head.append(node('strong', t('Trenger vurdering', 'Needs review')));
  }
  if (proposal.tax_code) {
    head.append(
      document.createTextNode(
        ` · ${t(`mva-kode ${proposal.tax_code}`, `VAT code ${proposal.tax_code}`)}`,
      ),
    );
  }
  if (proposal.needs_receipt) {
    head.append(node('span', t('Krever kvittering', 'Receipt required'), 'ki-receipt-pill'));
  } else {
    head.append(node('span', t('Uten vedlegg', 'No receipt needed'), 'ki-noreceipt-pill'));
  }

  info.append(head, node('div', proposal.explanation, 'muted suggestion-reasons'));
  box.append(info);

  if (mayWrite(ctx)) {
    const useBtn = node(
      'button',
      proposal.suggested_ehf_id !== null || proposal.suggested_mail_id !== null
        ? t('Åpne med forslag', 'Open with suggestion')
        : t('Bruk forslag', 'Apply suggestion'),
      'btn btn-soft btn-tiny',
    );
    useBtn.type = 'button';
    useBtn.addEventListener('click', () => onApply(proposal));
    box.append(useBtn);
  }

  return box;
}

export interface TriagePanelController {
  updateTriagePanel(): void;
}

export function createTriagePanelController(
  ctx: BankPageContext,
  onFilterChanged: () => void,
): TriagePanelController {
  const panelEl = el<HTMLDivElement>('#triage-panel');
  const chipsEl = el<HTMLDivElement>('#triage-chips');
  const actionsEl = el<HTMLDivElement>('#triage-actions');

  let reviewTransfersOpen = false;
  let reviewSmartOpen = false;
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
        reviewBtn.setAttribute('aria-expanded', String(reviewTransfersOpen));
        reviewBtn.setAttribute('aria-controls', 'triage-review-transfers');
        reviewBtn.addEventListener('click', () => {
          reviewTransfersOpen = !reviewTransfersOpen;
          rerenderPreservingFocus('#triage-review-transfers-btn');
        });

        const confirmLabel =
          pairCount === 1
            ? t('Avstem overføring', 'Reconcile transfer')
            : allSelected
              ? t(`Avstem alle (${pairCount})`, `Reconcile all (${pairCount})`)
              : t(`Avstem valgte (${selectedCount})`, `Reconcile selected (${selectedCount})`);

        const btn = node('button', confirmLabel, 'btn btn-primary btn-tiny');
        btn.type = 'button';
        btn.disabled = selectedCount === 0;
        btn.addEventListener('click', () => {
          if (selectedPairs.length === 0) return;
          btn.disabled = true;
          reviewBtn.disabled = true;
          btn.textContent = t('Avstemmer …', 'Reconciling …');
          setStatus(ctx.linesStatus, '');
          reconcileInternalTransfersBatch(
            ctx.company.id,
            selectedPairs.map((pair) => ({
              from_line_id: pair.from_line_id,
              to_line_id: pair.to_line_id,
            })),
          )
            .then(async (res) => {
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
              await ctx.actions.refreshLines();
            })
            .catch((error: unknown) => {
              btn.disabled = false;
              reviewBtn.disabled = false;
              btn.textContent = confirmLabel;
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
        reviewBtn.setAttribute('aria-expanded', String(reviewSmartOpen));
        reviewBtn.setAttribute('aria-controls', 'triage-review-smart');
        reviewBtn.addEventListener('click', () => {
          reviewSmartOpen = !reviewSmartOpen;
          rerenderPreservingFocus('#triage-review-smart-btn');
        });

        const confirmLabel =
          smartCount === 1
            ? t('Bokfør gebyr/rente', 'Post fee/interest')
            : allSelected
              ? t(`Bokfør alle (${smartCount})`, `Post all (${smartCount})`)
              : t(`Bokfør valgte (${selectedCount})`, `Post selected (${selectedCount})`);

        const btn = node('button', confirmLabel, 'btn btn-primary btn-tiny');
        btn.type = 'button';
        btn.disabled = selectedCount === 0;
        btn.addEventListener('click', () => {
          if (smartSelection.selectedLines.length === 0) return;
          btn.disabled = true;
          reviewBtn.disabled = true;
          btn.textContent = t('Bokfører …', 'Posting …');
          setStatus(ctx.linesStatus, '');
          bookSmartBankLines(
            ctx.company.id,
            smartSelection.selectedLines.map((ln) => ln.id),
            true,
          )
            .then(async (res) => {
              setStatus(
                ctx.linesStatus,
                t(
                  `Bokførte ${res.lines_reconciled} linjer i ${res.vouchers_created} bilag.`,
                  `Posted ${res.lines_reconciled} lines in ${res.vouchers_created} vouchers.`,
                ),
                'ok',
              );
              await ctx.actions.refreshLines();
            })
            .catch((error: unknown) => {
              btn.disabled = false;
              reviewBtn.disabled = false;
              btn.textContent = confirmLabel;
              setStatus(
                ctx.linesStatus,
                message(
                  error,
                  t('Vi fikk ikke bokført gebyrene.', 'Could not post the fees/interest.'),
                ),
              );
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

      if (ctx.company.ki_enabled && summary.needsReviewLines.length > 0) {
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
          ctx.kiTriageBusy = true;
          updateTriagePanel();
          setStatus(ctx.linesStatus, '');
          triageBankLinesWithKi(
            ctx.company.id,
            targets.map((ln) => ln.id),
            'free',
          )
            .then((res) => {
              for (const item of res.items) {
                ctx.kiProposals.set(item.line_id, item);
              }
              if (res.warnings.length > 0 && res.items.length === 0) {
                setStatus(ctx.linesStatus, res.warnings.join(' '));
              } else if (res.items.length > 0) {
                setStatus(
                  ctx.linesStatus,
                  t(
                    `KI laget forslag for ${res.items.length} banklinjer. Klikk «Bruk forslag» på en linje for å kontrollere og bokføre.`,
                    `AI prepared suggestions for ${res.items.length} bank lines. Click "Apply suggestion" on a line to review and book.`,
                  ),
                  'ok',
                );
              }
            })
            .catch((error: unknown) => {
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
              onFilterChanged();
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
