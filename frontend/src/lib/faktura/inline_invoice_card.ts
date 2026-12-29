/**
 * Lifecycle mounts for the inline invoice review card on `/` (front page) and
 * `/ki/` (AI chat). Steps generically through any `DraftClarification` queue
 * returned by `myntos-ki`, creates or revises the draft, and delegates compact
 * card rendering to `inline_invoice_compact.ts`.
 */
import {
  ApiError,
  createFaktura,
  getFaktura,
  lookupUnit,
  updateFaktura,
  type FakturaDraft,
} from '../api';
import { executeKiChatAction, type ChatActionProposal } from '../api_autopost';
import {
  buildExecuteActionBase,
  openProposalPreviewDialog,
  openProposalQuickEditDialog,
} from '../chat_cards/proposal_preview_edit';
import { t } from '../i18n';
import { buildFakturaDraftPrefillHandoff, storeKiHandoff } from '../kirouter';
import { delivery } from '../peppol';
import { canInCompany } from '../session';
import {
  applyClarificationOptionToDraft,
  buildClarificationFollowUpPrompt,
  getChatActionClarifications,
  getDraftClarifications,
} from './clarifications';
import { renderCompactDraftCard, type InlineInvoiceHost } from './inline_invoice_compact';
import {
  buildFakturaPayloadFromDraft,
  canSaveInlineDraft,
  loadInlineInvoiceEnv,
} from './inline_invoice_payload';
import {
  renderDraftClarificationCard,
  renderIncompleteDraftCard,
  renderIssuedReceiptCard,
  renderLoadingState,
  renderPendingChatInvoiceProposalCard,
} from './inline_invoice_views';

/**
 * Mount the unified inline invoice card from a front-page `FakturaDraft`
 * (including multi-turn revisions carrying `edit_draft_id`).
 */
export function mountInlineInvoiceFromDraft(
  initialProposal: FakturaDraft,
  host: InlineInvoiceHost,
): HTMLElement {
  const container = document.createElement('div');
  container.className = 'inline-invoice-host';

  const company = host.getCompany();
  if (company === null || company === undefined) return container;

  if (!canInCompany(company, 'invoices:write') && !canInCompany(company, 'ledger:write')) {
    renderIncompleteDraftCard(container, company, initialProposal, host.promptText);
    return container;
  }

  const finalizeAndRender = async (proposal: FakturaDraft): Promise<void> => {
    const active = host.getCompany();
    if (active === null || active === undefined || active.id !== company.id) return;
    if (!canSaveInlineDraft(proposal)) {
      renderIncompleteDraftCard(container, active, proposal, host.promptText);
      return;
    }
    renderLoadingState(
      container,
      proposal.edit_draft_id
        ? t('Oppdaterer fakturautkast …', 'Updating invoice draft …')
        : t('Klargjør fakturautkast …', 'Preparing invoice draft …'),
    );
    try {
      const [env, existingDraft] = await Promise.all([
        loadInlineInvoiceEnv(active.id),
        proposal.edit_draft_id !== null && proposal.edit_draft_id !== undefined
          ? getFaktura(active.id, proposal.edit_draft_id).catch(() => null)
          : Promise.resolve(null),
      ]);
      if (host.getCompany()?.id !== active.id) return;

      const hasTextAddr = Boolean(
        proposal.buyer_address_line?.trim() ||
          proposal.buyer_postal_code?.trim() ||
          proposal.buyer_city?.trim(),
      );
      const registeredUnit =
        proposal.party_id === null && proposal.buyer_orgnr && !hasTextAddr
          ? await lookupUnit(proposal.buyer_orgnr).catch(() => null)
          : null;

      const payload = buildFakturaPayloadFromDraft(proposal, {
        company: active,
        catalogue: env.catalogue,
        parties: env.parties,
        registeredUnit,
        existingDraft,
      });

      const saved =
        proposal.edit_draft_id !== null && proposal.edit_draft_id !== undefined
          ? await updateFaktura(active.id, proposal.edit_draft_id, payload)
          : await createFaktura(active.id, payload);
      if (host.getCompany()?.id !== active.id) return;

      host.onDraftReady?.(saved);
      renderCompactDraftCard(container, active, saved, env, host, {
        warnings: proposal.warnings,
        invoiceEmail: proposal.invoice_email,
      });
    } catch {
      renderIncompleteDraftCard(container, active, proposal, host.promptText);
    }
  };

  const initialClarifications = getDraftClarifications(initialProposal);
  const totalSteps = initialClarifications.length;

  const presentDraftClarifications = (proposal: FakturaDraft, answeredCount: number): void => {
    const pending = getDraftClarifications(proposal);
    const current = pending[0];
    if (current === undefined) {
      void finalizeAndRender(proposal);
      return;
    }
    renderDraftClarificationCard(container, current, {
      stepIndex: answeredCount,
      stepTotal: Math.max(totalSteps, answeredCount + pending.length),
      onOption: (opt) => {
        if (opt.reply_text && !opt.patch && host.onClarificationReply !== undefined) {
          host.onClarificationReply(opt.reply_text);
          return;
        }
        void loadInlineInvoiceEnv(company.id)
          .then((env) => {
            if (host.getCompany()?.id !== company.id || !container.isConnected) return;
            const nextProposal = applyClarificationOptionToDraft(
              proposal,
              current,
              opt,
              env.parties,
            );
            presentDraftClarifications(nextProposal, answeredCount + 1);
          })
          .catch(() => {
            if (host.getCompany()?.id !== company.id || !container.isConnected) return;
            const nextProposal = applyClarificationOptionToDraft(proposal, current, opt, []);
            presentDraftClarifications(nextProposal, answeredCount + 1);
          });
      },
      onFreeText:
        host.onClarificationReply !== undefined
          ? (reply) => {
              const combined = buildClarificationFollowUpPrompt(host.promptText, current, reply);
              host.onClarificationReply?.(combined);
            }
          : undefined,
      onSkipToManual: !canSaveInlineDraft(proposal)
        ? () => {
            const handoff = buildFakturaDraftPrefillHandoff(
              company.id,
              proposal,
              host.promptText,
            );
            storeKiHandoff(handoff);
            window.location.href = '/faktura/';
          }
        : undefined,
      skipLabel: t('Rediger og fullfør i Faktura →', 'Edit and complete in Invoices →'),
    });
  };

  presentDraftClarifications(initialProposal, 0);

  return container;
}

/**
 * Mount the unified inline invoice card for a `utkast_faktura` chat action
 * proposal in `/ki/` chat (and `/` inline answers).
 */
export function mountInlineInvoiceFromChatAction(
  proposal: ChatActionProposal,
  host: InlineInvoiceHost,
): HTMLElement {
  const container = document.createElement('div');
  container.className = 'inline-invoice-host';

  const company = host.getCompany();
  if (company === null || company === undefined) return container;

  const hydrateSavedDocument = async (
    documentId: number,
    warnings: readonly string[] = [],
  ): Promise<void> => {
    const active = host.getCompany();
    if (active === null || active === undefined || active.id !== company.id) return;
    renderLoadingState(container, t('Henter fakturautkast …', 'Loading invoice draft …'));
    try {
      const [doc, env] = await Promise.all([
        getFaktura(active.id, documentId),
        loadInlineInvoiceEnv(active.id),
      ]);
      if (host.getCompany()?.id !== active.id) return;
      if (doc.status === 'utstedt') {
        const how = delivery(doc, env.peppol, null);
        renderIssuedReceiptCard(container, active, doc, how, env);
        return;
      }
      host.onDraftReady?.(doc);
      renderCompactDraftCard(container, active, doc, env, host, { warnings });
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 404) {
        const pill = document.createElement('p');
        pill.className = 'inline-inv-muted-pill';
        pill.textContent = t('Fakturautkastet er slettet.', 'Invoice draft has been deleted.');
        container.replaceChildren(pill);
        return;
      }
      const card = document.createElement('div');
      card.className = 'inline-inv-state-card';
      const p = document.createElement('p');
      p.className = 'inline-inv-state-card__sub';
      p.textContent =
        err instanceof ApiError
          ? err.message
          : t('Fikk ikke hentet fakturautkastet.', 'Could not load the invoice draft.');
      card.append(p);
      container.replaceChildren(card);
    }
  };

  const executeAndHydrate = async (
    clarificationAnswers?: Record<string, string>,
  ): Promise<void> => {
    const active = host.getCompany();
    if (active === null || active === undefined || active.id !== company.id) return;
    renderLoadingState(
      container,
      proposal.payload.draft_id
        ? t('Oppdaterer fakturautkast …', 'Updating invoice draft …')
        : t('Klargjør fakturautkast …', 'Preparing invoice draft …'),
    );
    try {
      let threadId = host.getActiveThreadId?.() ?? null;
      if (threadId === null && host.ensureThread !== undefined) {
        threadId = await host.ensureThread();
      }
      if (threadId === null) {
        throw new Error('no_thread');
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
      if (host.getCompany()?.id !== active.id) return;
      proposal.executed = true;
      proposal.result_kind = res.result_kind;
      proposal.result_id = res.result_id;
      proposal.result_label = res.result_label;
      proposal.result_url = res.result_url;
      host.onActionUpdated?.(proposal);
      await hydrateSavedDocument(res.result_id, proposal.warnings);
    } catch (err: unknown) {
      const card = document.createElement('div');
      card.className = 'inline-inv-state-card';
      const p = document.createElement('p');
      p.className = 'inline-inv-state-card__sub';
      p.textContent =
        err instanceof ApiError
          ? err.message
          : t(
              'Fikk ikke klargjort fakturautkastet akkurat nå. Prøv igjen.',
              'Could not prepare the invoice draft right now. Please try again.',
            );
      const retryBtn = document.createElement('button');
      retryBtn.type = 'button';
      retryBtn.className = 'btn btn-primary btn-small';
      retryBtn.textContent = t('Prøv igjen', 'Try again');
      retryBtn.addEventListener('click', () => void executeAndHydrate(clarificationAnswers));
      const actions = document.createElement('div');
      actions.className = 'inline-inv-state-card__actions';
      actions.append(retryBtn);
      card.append(p, actions);
      container.replaceChildren(card);
    }
  };

  if (
    proposal.executed &&
    proposal.result_kind === 'faktura_utkast' &&
    proposal.result_id !== null
  ) {
    void hydrateSavedDocument(proposal.result_id, proposal.warnings);
    return container;
  }

  const mayWrite = canInCompany(company, 'invoices:write') || canInCompany(company, 'ledger:write');

  const openEdit = (): void => {
    const active = host.getCompany();
    if (active === null || active === undefined || !mayWrite) return;
    openProposalQuickEditDialog(proposal, active, {
      onUpdated: () => {
        renderPending();
        host.onProposalEdited?.(proposal);
      },
    });
  };

  const renderPending = (): void => {
    renderPendingChatInvoiceProposalCard(container, proposal, {
      mayWrite,
      onConfirm: () => {
        void executeAndHydrate();
      },
      onPreview: () => {
        const active = host.getCompany();
        if (active === null || active === undefined) return;
        openProposalPreviewDialog(proposal, active, {
          mayWrite,
          onEdit: mayWrite ? openEdit : undefined,
        });
      },
      onEdit: mayWrite ? openEdit : undefined,
    });
  };

  const chatClarifications = getChatActionClarifications(proposal);
  if (chatClarifications.length > 0 && mayWrite) {
    const collected: Record<string, string> = {};
    const stepClarification = (index: number): void => {
      const current = chatClarifications[index];
      if (current === undefined) {
        void executeAndHydrate(collected);
        return;
      }
      renderDraftClarificationCard(container, current, {
        stepIndex: index,
        stepTotal: chatClarifications.length,
        onOption: (opt) => {
          if (opt.reply_text && !opt.patch && host.onClarificationReply !== undefined) {
            host.onClarificationReply(opt.reply_text);
            return;
          }
          collected[current.key] = opt.id;
          stepClarification(index + 1);
        },
        onFreeText:
          host.onClarificationReply !== undefined
            ? (reply) => host.onClarificationReply?.(reply)
            : undefined,
      });
    };
    stepClarification(0);
    return container;
  }

  // Never auto-POST/create a backend draft simply from rendering or hydrating
  // an unexecuted chat proposal (e.g. when opening an older KI chat thread).
  // Creating or updating the draft must happen only on explicit user action.
  renderPending();
  return container;
}
